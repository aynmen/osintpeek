"""A search for accounts from beginning to end, without a terminal.

What happens meanwhile is told to a Progress, which the command line shows and tests can ignore.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from .browser import BrowserFetcher, BrowserUnavailable
from .by_hand import HandFetcher
from .chain import Chain
from .engine import Scanner
from .files import write_file
from .i18n import t
from .links import LinkResolver
from .models import Confidence, Result, Status
from .net import HttpFetcher, first
from .noise import require_name
from .owner import find_owner
from .people import PROVIDERS, search_people
from .pivots import bio_of, handles
from .sites import QUICK, Site, load_sites
from .store import DONE, Store

BROWSER_NAMES = 5   # usernames that are looked up in the browser without being asked to
BY_HAND_LIMIT = 15  # sites; nobody wants to sit through more

Jobs = list[tuple[Site, str]]


@dataclass
class Plan:
    """Everything needed to run a scan, and to resume it later."""

    usernames: list[str]
    full_name: str | None
    sites: list[Site]
    site_files: list[str]
    builtin: bool
    derived: list[str] = field(default_factory=list)  # usernames the user did not type
    keywords: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    chain: int = 0
    name_queries: list[str] = field(default_factory=list)  # spellings of the full name to search for
    id_type: str = ""  # the "usernames" are account numbers of this kind

    def save(self, directory: Path) -> None:
        write_file(directory / "run.json", json.dumps(
            {**vars(self), "sites": [s.name for s in self.sites]}, ensure_ascii=False, indent=2))


@dataclass
class Options:
    """How this run works. Unlike the plan it is not saved."""

    concurrency: int = 50
    timeout: float = 15
    control: bool = True
    branch: bool = True
    deep: bool = False
    browser: bool = False
    by_hand: bool = False
    proxies: list[str] = field(default_factory=list)
    skip: set[str] = field(default_factory=set)  # outside sources


class Progress:
    """Silent. The command line has one that prints."""

    def stage(self, label: str, total: int):
        """A context that gives a function to call after each finished step."""
        return nullcontext(lambda: None)

    def busy(self, label: str):
        return nullcontext()

    def found(self, result: Result) -> None: ...

    def note(self, text: str) -> None: ...

    def warn(self, text: str) -> None: ...


def merge(old: Result | None, new: Result) -> Result:
    """What a second look at an account leaves in the table. A site that refuses today says
    nothing about the account, and a page that loads without some detail has not lost it."""
    definite = (Status.FOUND, Status.NOT_FOUND)
    if old is None or old.status not in definite:
        return new
    if new.status not in definite:
        return old
    if old.status is new.status is Status.FOUND:
        new.facts = {**old.facts, **new.facts}
        urls = {x["url"] for x in new.links}
        new.links += [x for x in old.links if x["url"] not in urls]
        new.pages = list(dict.fromkeys([*new.pages, *old.pages]))[:10]
        new.picture_hash = new.picture_hash or old.picture_hash
        new.found_via, new.derived = new.found_via or old.found_via, new.derived or old.derived
    return new


class Scan:
    """One run of a plan. `results` and `store` are filled as the answers arrive."""

    def __init__(self, plan: Plan, options: Options, http: HttpFetcher, results: dict[tuple[str, str], Result],
                 store: Store, progress: Progress | None = None, *, chain: Chain | None = None,
                 before: dict[tuple[str, str], Result] | None = None):
        self.plan, self.options, self.http, self.results, self.store = plan, options, http, results, store
        self.progress, self.chain, self.before = progress or Progress(), chain, before or {}
        # Links are matched against the well-known sites only.
        self.resolver = LinkResolver([s for s in load_sites() if s.tier == QUICK and not s.nsfw])
        # Taken now, because following the trail adds names that are no guesses.
        self._guessed = {u.lower() for u in plan.derived} if plan.full_name else set()
        self._asked: Jobs = []
        self._refused: set[tuple[str, str]] = set()  # what an ordinary request was not told in this run
        self._learned: list[str] = []  # usernames that the trail led to
        self._in_browser: set[tuple[str, str]] = set()  # looked up there without being asked to
        self._checks = {"control": options.control, "full_name": plan.full_name, "resolver": self.resolver,
                        "keywords": plan.keywords}

    async def run(self, jobs: Jobs) -> None:
        """Closes the connections in every case."""
        try:
            if self.plan.full_name and (self.before or not any(
                    r.site.endswith("(name search)") for r in self.results.values())):
                await self._search_name()
            if jobs:
                await self._check(t("Checking"), jobs)
                await self._need_browser()  # before the links are followed, because these profiles have links too
            if self.before:
                # One wrong answer must not raise an alarm, so a missing account is looked up again.
                gone = [(s, u) for s, u in jobs if self.results[u, s.name].status is Status.NOT_FOUND
                        and (u, s.name) in self.before and self.before[u, s.name].status is Status.FOUND]
                seen = [(s, u) for s, u in gone if self.results[u, s.name].via_browser]
                if plain := [job for job in gone if job not in seen]:
                    await self._check(t("Checking"), plain)
                await self._second_try(seen, t("browser"), "browser",
                                       self._browser, 4, quiet=True, every=True)
            if self.options.branch:
                await self._follow_links()
            if self.options.deep:
                follow = linked_jobs(self.results, self.plan)
                if follow:
                    names = list(dict.fromkeys(u for _, u in follow))
                    self.progress.note(f"{t('Following linked usernames')}: {', '.join(names)}")
                    await self._check(t("Following links"), follow)
            if self.chain:
                await self._chase()
        finally:
            await self.http.aclose()
        if self.options.browser:
            await self._second_try(self._asked, t("browser"), "browser", self._browser, 4)
        else:
            await self._need_browser()  # what the links led to
        if self.options.by_hand:
            await self._second_try(self._asked, t("by hand"), "by_hand",
                                   lambda: HandFetcher(proxies=self.options.proxies), 1, BY_HAND_LIMIT)

    def _browser(self) -> BrowserFetcher:
        return BrowserFetcher(proxies=self.options.proxies, timeout=max(30, self.options.timeout), concurrency=4)

    async def _need_browser(self) -> None:
        """Instagram, Snapchat and others show their pages only to a browser. Without this step they
        would never be searched. Long lists take too long for it: they need --browser."""
        # Of guesses only the likeliest: a browser needs several seconds for each page.
        typed = [u for u in self.plan.usernames if u.lower() not in self._guessed]
        first_names = {*(typed[:BROWSER_NAMES] or self.plan.usernames[:1]), *self._learned[:BROWSER_NAMES]}
        jobs = [(s, u) for s, u in self._asked if (s.requires_browser or s.try_browser)
                and (s.name, u) in self._refused - self._in_browser
                and (u in first_names or self.results[u, s.name].found_via)]
        self._in_browser |= {(s.name, u) for s, u in jobs}
        await self._second_try(jobs, t("browser"), "browser", self._browser, 4, quiet=True, every=True)

    def _keep(self, result: Result) -> None:
        if result.status in (Status.BLOCKED, Status.NEEDS_BROWSER):
            self._refused.add((result.site, result.username))
        result.derived = result.username in self.plan.derived
        if result.username.lower() in self._guessed and "name_search" not in result.reasons:
            require_name(result)
        old = self.before.get((result.username, result.site))
        result = merge(old, result) if self.before else result
        self.results[result.username, result.site] = result
        self.store.add(result)
        if result.status is Status.FOUND and not (old and old.status is Status.FOUND):
            self.progress.found(result)

    async def _check(self, label: str, jobs: Jobs, via: dict[tuple[str, str], str] | None = None) -> None:
        with self.progress.stage(label, len(jobs)) as advance:
            def record(result: Result) -> None:
                advance()
                result.found_via = (via or {}).get((result.site, result.username.lower()), "")
                self._keep(result)

            self._asked += jobs
            await Scanner(self.http, concurrency=self.options.concurrency, **self._checks).scan(jobs, record)

    async def _search_name(self) -> None:
        total = len({f"{p.name} (name search)" for p in PROVIDERS} - self.options.skip)
        with self.progress.stage(t("Searching by name"), total) as advance:
            left_out = await search_people(self.http, self.plan.full_name, self._keep, advance, self.options.skip,
                                           self.plan.name_queries)
        if left_out:
            self.progress.note(t("Weaker matches of the name that were left out: {n}", n=left_out))

    async def _follow_links(self, rounds: int = 2, limit: int = 40) -> None:
        """Check the exact accounts that found profiles list as their own.

        Unlike --deep this never searches a name anywhere else, so it cannot drift to
        a stranger who happens to use the same name."""
        trusted = {u.lower() for u in self.plan.usernames}
        sources = [r for r in self.results.values()
                   if r.confidence is Confidence.CONFIRMED and r.username.lower() in trusted]
        for _ in range(rounds):
            known = {(r.site, r.username.lower()) for r in self.results.values()}
            via: dict[tuple[str, str], str] = {}
            jobs = []
            for source in sources:
                for link in source.links:
                    key = (link["site"], link["username"].lower())
                    if key not in known and key not in via and len(jobs) < limit:
                        via[key] = f"{source.site}: {source.username}"
                        jobs.append((self.resolver.sites[link["site"]], link["username"]))
            if not jobs:
                return
            self.progress.note(t("Accounts found through links on the profiles: {n}", n=len(jobs)))
            await self._check(t("Following links"), jobs, via)
            sources = [r for r in self.results.values() if r.confidence is Confidence.CONFIRMED
                       and (r.site, r.username.lower()) in via]

    async def _chase(self) -> None:
        """The steps of --chain. Names found on the way are searched on the well-known sites only."""
        chain, plan = self.chain, self.plan
        sites = [s for s in plan.sites if s.tier == QUICK]
        emails = [*chain.emails, *chain.next_emails(list(self.results.values()))]
        for step in range(1, plan.chain + 1):
            names, exact = [], []
            for address in emails:
                with self.progress.busy(f"{t('Looking for the owner')}: {address}"):
                    owner = await find_owner(address, self.options.skip,
                                             proxy=first(self.options.proxies))
                for source, why in owner.failed.items():
                    self.progress.warn(f"{source}: {t(why)}")
                found, accounts = chain.learn_owner(owner, self.resolver)
                names += found
                exact += accounts
            names += chain.next_names(list(self.results.values()))
            plan.derived += [n for n in names if n not in plan.derived]
            self._learned += [n for n in names if n not in self._learned]
            done = {(r.site, r.username.lower()) for r in self.results.values() if r.status in DONE}
            via = {(s.name, u.lower()): source for s, u, source in exact}
            jobs = {(s.name, u.lower()): (s, u) for s, u in [*((s, u) for s, u, _ in exact),
                                                             *((s, u) for u in names for s in sites)]
                    if (s.name, u.lower()) not in done}
            if names:
                self.progress.note(f"{t('Step {n}', n=step)}: {', '.join(names)}")
            if jobs:
                await self._check(t("Following the trail"), list(jobs.values()), via)
                await self._need_browser()  # its pages may lead to the next step
            emails = chain.next_emails(list(self.results.values())) if step < plan.chain else []
            if not (names or jobs or emails):
                return

    async def _second_try(self, jobs: Jobs, label: str, how: str, open_fetcher: Callable, concurrency: int,
                          limit: int | None = None, quiet: bool = False, every: bool = False) -> None:
        """Asks the sites that refused once more, with something that can show their pages. With `every` also
        those that answered in an earlier round of a watch, which may have changed since."""
        # Thousands of blocked forums would take hours; keep to well-known sites and those a browser can read.
        refused = (Status.BLOCKED, Status.NEEDS_BROWSER)
        unique = {(s.name, u): (s, u) for s, u in jobs}.values()
        retry = [(s, u) for s, u in unique if (s.tier == QUICK or s.try_browser)
                 and s.method == "GET" and not s.network and (every or self.results[u, s.name].status in refused)
                 and not (limit and "login_wall" in self.results[u, s.name].reasons)]
        if limit and len(retry) > limit:  # first the sites that are known to show a check
            retry.sort(key=lambda job: self.results[job[1], job[0].name].status is not Status.NEEDS_BROWSER)
            self.progress.note(t("Only the first {n} of {m} sites that refused are opened by hand.",
                                 n=limit, m=len(retry)))
            retry = retry[:limit]
        if not retry:
            return
        try:
            async with open_fetcher() as fetcher:
                with self.progress.stage(label, len(retry)) as advance:
                    def record(result: Result) -> None:
                        advance()
                        old = self.results[result.username, result.site]
                        result.found_via, result.derived = old.found_via, old.derived
                        if result.status in (*refused, Status.ERROR):  # keep the first diagnosis
                            if old.status in refused:
                                old.reasons.append(f"{how}: " + ", ".join(result.reasons))
                            result = old
                        elif result.username.lower() in self._guessed:
                            require_name(result)
                        if self.before:
                            result = merge(self.before.get((result.username, result.site)), result)
                        self.results[result.username, result.site] = result
                        self.store.add(result)
                        if result.status is Status.FOUND is not old.status:
                            self.progress.found(result)

                    scanner = Scanner(fetcher, concurrency=concurrency, via_browser=True, **self._checks)
                    if concurrency > 1:
                        await scanner.scan(retry, record)
                    else:  # a check that is complete counts until the next site is opened, so finish each one
                        for site, username in sorted(retry, key=lambda job: job[0].name):
                            record(await scanner.check(site, username))
        except BrowserUnavailable as exc:
            if not quiet:
                self.progress.warn(f"{t('Browser step skipped')}: {exc}")


def linked_jobs(results: dict, plan: Plan, limit: int = 5) -> Jobs:
    """New usernames that at least two separate profiles link to.

    A single link is often a friend, a project or an employer, and searching for
    those would attribute strangers' accounts to this person. For the same reason
    there is one round only."""
    searched = {u.lower() for u in plan.usernames}
    names: dict[str, str] = {}
    sources: dict[str, set[str]] = defaultdict(set)
    for result in results.values():
        # A name-search hit may be anybody with that name, so only follow
        # profiles found under a username the user gave.
        if result.username.lower() in searched:
            for name in [*(x["username"] for x in result.links), *handles(bio_of(result), result.username)]:
                if name.lower() not in searched:
                    names.setdefault(name.lower(), name)
                    sources[name.lower()].add(result.site)
    sites = [s for s in plan.sites if s.tier == QUICK]
    return [(s, name) for name in [n for k, n in names.items() if len(sources[k]) > 1][:limit]
            for s in sites]
