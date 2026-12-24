"""Runs the checks concurrently and records progress so a scan can resume."""

from __future__ import annotations

import asyncio
import logging
import random
import re
import string
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Protocol

from .extract import extract_profile, is_generic_name
from .links import LinkResolver, lists_many_people
from .models import Confidence, Response, Result, Status
from .names import shows_name
from .net import FetchError
from .noise import filter_noise
from .photos import for_children
from .pivots import stated_links
from .sites import Site
from .verifier import (
    apply_control,
    apply_second_look,
    is_challenge,
    verify,
    visible_text,
    without_control,
)

log = logging.getLogger("osintpeek")

class Fetcher(Protocol):
    async def fetch(self, site: Site, username: str) -> Response: ...


def random_username(site: Site, like: str = "") -> str | None:
    """A name that almost certainly has no account but that the site would accept.

    It copies the pattern of `like`: some sites treat "abc12" and "john.doe"
    differently, and then only a name of the same kind is a fair comparison."""
    letters, digits = string.ascii_lowercase, string.digits
    if like:
        shape = "".join(random.choice(digits) if c.isdigit() else random.choice(letters)
                        if c.isalpha() else c for c in like)
        padding = "".join(random.choices(letters, k=max(0, 12 - len(shape))))
        for name in (padding + shape, shape if len(shape) >= 8 else ""):
            if name[:1].isalpha():
                name = random.choice("qxz") + name[1:]
            if name and site.accepts(name):
                return name
    for alphabet, length in ((letters + digits, 14), (letters, 12), (letters, 8), (digits, 10)):
        name = "".join(random.choices(alphabet, k=length))
        if alphabet != digits:
            name = random.choice("qxz") + name[1:]
        if site.accepts(name):
            return name
    return None


class Scanner:
    def __init__(self, fetcher: Fetcher, *, concurrency: int = 40, control: bool = True,
                 full_name: str | None = None, block_limit: int = 3, via_browser: bool = False,
                 resolver: LinkResolver | None = None, keywords: list[str] = ()):
        self._fetcher, self._concurrency, self._use_control = fetcher, concurrency, control
        self._full_name, self._block_limit, self._via_browser = full_name, block_limit, via_browser
        self._resolver = resolver
        self._keywords = {k: re.compile(rf"(?<!\w){re.escape(k)}(?!\w)", re.I) for k in keywords}
        self._pending: Counter[str] = Counter()
        self._controls: dict[str, tuple[str, Response] | None] = {}
        self._control_locks = defaultdict(asyncio.Lock)
        self._blocked_in_a_row: dict[str, int] = defaultdict(int)
        self._failed_in_a_row: dict[str, int] = defaultdict(int)

    async def scan(self, jobs: list[tuple[Site, str]],
                   on_result: Callable[[Result], None]) -> None:
        self._pending = Counter(site.name for site, _ in jobs)
        # DNS lookups use the default thread pool, which is small and would
        # otherwise limit a scan of thousands of different hosts.
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(64))
        # Pressing Ctrl+C twice kills tasks mid-flight; that is not worth a traceback.
        loop.set_exception_handler(lambda lp, ctx: None if isinstance(
            ctx.get("exception"), KeyboardInterrupt) else lp.default_exception_handler(ctx))

        # One queue per host, so a slow or limited site delays only its own jobs.
        queues: dict[str, list[tuple[Site, str]]] = defaultdict(list)
        for site, username in jobs:
            queues[site.host].append((site, username))
        # Hosts that are merely waiting must not use up the places of busy ones,
        # hence more places than connections. The limit bounds memory use.
        places = asyncio.Semaphore(self._concurrency * 4)

        async def host(queue: list[tuple[Site, str]]) -> None:
            async with places:
                for site, username in queue:
                    on_result(await self.check(site, username))
                    self._pending[site.name] -= 1
                    if not self._pending[site.name]:  # pages are large: free them early
                        self._controls.pop(site.name, None)

        async with asyncio.TaskGroup() if hasattr(asyncio, "TaskGroup") else _Gather() as group:
            for queue in queues.values():
                group.create_task(host(queue))

    async def check(self, site: Site, username: str) -> Result:
        def simple(status: Status, reason: str) -> Result:
            return Result(username, site.name, site.profile_url(username), status,
                          category=site.category, reasons=[reason], via_browser=self._via_browser)

        if not site.accepts(username):
            return simple(Status.INVALID, "username_not_allowed")
        if site.requires_browser and not self._via_browser:
            return simple(Status.NEEDS_BROWSER, "requires_browser")
        if self._blocked_in_a_row[site.host] >= self._block_limit:
            return simple(Status.BLOCKED, "skipped_after_repeated_blocks")
        if self._failed_in_a_row[site.host] >= self._block_limit:  # each attempt costs a long timeout
            return simple(Status.ERROR, "skipped_after_repeated_failures")
        try:
            response = await self._fetcher.fetch(site, username)
            self._failed_in_a_row[site.host] = 0
            result = verify(site, username, response, self._full_name)
            if self._use_control and result.status in (Status.FOUND, Status.UNCERTAIN):
                control = await self._control(site, username)
                if control:
                    result = apply_control(site, result, response, *control)
                    if result.status is Status.FOUND:
                        result = await self._look_again(site, result)
                else:
                    result = without_control(result)
            result = filter_noise(result, response)
            if result.status is Status.FOUND:
                await self._read_profile(site, result, response)
        except FetchError as exc:
            self._failed_in_a_row[site.host] += 1
            return simple(Status.ERROR, str(exc)[:200])
        except Exception as exc:  # one broken site must not end the whole scan
            log.debug("%s: unexpected failure", site.name, exc_info=True)
            return simple(Status.ERROR, f"internal: {exc!r}"[:200])
        result.via_browser = self._via_browser
        blocked = result.status in (Status.BLOCKED, Status.NEEDS_BROWSER)
        self._blocked_in_a_row[site.host] = self._blocked_in_a_row[site.host] + 1 if blocked else 0
        return result

    async def _try_fetch(self, site: Site, username: str) -> Response | None:
        try:
            return await self._fetcher.fetch(site, username)
        except FetchError as exc:
            log.debug("%s: extra request failed: %s", site.name, exc)
            return None

    async def _look_again(self, site: Site, result: Result) -> Result:
        """Every hit is measured twice, with a different made-up name."""
        name = random_username(site, result.username) or ""
        again = await self._try_fetch(site, result.username)
        control = await self._try_fetch(site, name) if name else None
        return apply_second_look(site, result, again, name, control)

    async def _read_profile(self, site: Site, result: Result, response: Response) -> None:
        """Collect what the profile states about its owner."""
        if lists_many_people(site):
            return
        name = result.username
        pages = [response]
        if site.probe_url != site.url and not site.requires_browser:
            # The check used an API; the public page usually says more.
            page_site = replace(site, probe_url=site.url, method="GET", body=None, headers={})
            page = await self._try_fetch(page_site, name)
            if page and page.status == 200 and not is_challenge(page) \
                    and name.lower() in page.text.lower():
                pages.append(page)
        urls: list[str] = []
        own: list[str] = []
        for page in pages:
            profile = extract_profile(page, name)
            if is_generic_name(profile.facts.get("name", ""), site.name):
                profile.facts.pop("name", None)
            if result.confidence is not Confidence.CONFIRMED or for_children(site.name):
                profile.facts.pop("email", None)
            if profile.avatar:
                result.metadata["avatar"] = profile.avatar
            for key, value in profile.facts.items():
                result.facts.setdefault(key, value)
            urls += [*profile.links, *stated_links(profile.facts.get("bio", ""))]
            own += profile.me
        if self._resolver:
            result.links = [x for x in self._resolver.resolve(urls, site)
                            if (x["site"], x["username"].lower()) != (site.name, name.lower())]
            if not for_children(site.name):
                accounts = {(x["site"], x["username"].lower()) for x in result.links} | {(site.name, name.lower())}
                result.pages = [u for u in dict.fromkeys(urls) if not any(
                    (s.name, n.lower()) in accounts for n, s in self._resolver.candidates(u))][:10]
            website = next(filter(self._resolver.is_personal_site, own), None)
            if website:
                result.facts.setdefault("website", website)
        if self._keywords:
            seen = "\n".join(visible_text(p.text) for p in pages)
            result.keywords = [k for k, pattern in self._keywords.items() if pattern.search(seen)]
        if self._full_name:
            result.name_match = shows_name(self._full_name, [
                *result.facts.values(), *(v for k, v in result.metadata.items() if k != "avatar")])

    async def _control(self, site: Site, like: str) -> tuple[str, Response] | None:
        """The site's answer for a nonexistent user; fetched once per scan."""
        async with self._control_locks[site.name]:
            if site.name not in self._controls:
                self._controls[site.name] = None
                name = random_username(site, like)
                if name:
                    try:
                        self._controls[site.name] = (name, await self._fetcher.fetch(site, name))
                    except FetchError as exc:
                        log.debug("%s: control request failed: %s", site.name, exc)
            return self._controls[site.name]


class _Gather:
    """Minimal TaskGroup for Python 3.10."""

    async def __aenter__(self):
        self._tasks: list[asyncio.Task] = []
        return self

    def create_task(self, coro) -> None:
        self._tasks.append(asyncio.create_task(coro))

    async def __aexit__(self, *_exc) -> None:
        try:
            await asyncio.gather(*self._tasks)
        finally:
            for task in self._tasks:
                task.cancel()
