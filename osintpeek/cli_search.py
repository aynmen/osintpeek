"""The `osintpeek search` command."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import importlib.util
import json
import sys
import time
import webbrowser
from collections import Counter
from datetime import datetime
from pathlib import Path

from rich.markup import escape

from . import __version__, common, i18n
from .browser import BrowserUnavailable, take_screenshots
from .chain import Chain
from .changes import compare_accounts
from .cli_domain import print_changes
from .cli_lookup import check_addresses, print_mail
from .cli_show import (
    TerminalProgress,
    identities,
    print_hidden,
    print_indicators,
    print_trail,
    print_usernames,
    summary,
)
from .cli_sites import pick_sites
from .cli_tools import saved_meta
from .common import UsageError, console
from .i18n import site_label, t
from .identity import group_accounts, indicators
from .mail import find_addresses
from .models import CHECK, NOT_SEEN, SEEN, Confidence, Result, Status
from .names import (
    decode_list,
    expand_wildcard,
    generate_usernames,
    normalise,
    permute,
    read_names,
    script,
    separator_variants,
    split_name,
)
from .net import first
from .noise import is_noise
from .notify import notify
from .open_records import find_companies, find_posts
from .overview import UNREACHABLE, by_username, unreachable
from .people import manual_links, username_links
from .photos import download, find_pictures, for_children, hash_pictures, profile_pictures, public_host
from .providers import ARCHIVE, find_archived, find_packages
from .report import sort_results, write_reports
from .scan import Jobs, Options, Plan, Scan
from .sites import (
    QUICK,
    list_age,
    load_sites,
    network_of,
    read_id,
    user_sites_dir,
    with_widest,
)
from .store import DONE, Store
from .urls import host
from .variations import LIMIT, TOTAL, name_queries, name_variations, native_queries, username_variations


def _few(names: list[str], limit: int = 8) -> str:
    return ", ".join(names[:limit]) + (f" +{len(names) - limit}" if len(names) > limit else "")


def _clean_usernames(raw: list[str]) -> list[str]:
    out = []
    for name in (normalise(n).removeprefix("@") for n in raw):
        if not name or name.startswith("#"):
            continue
        if len(name) > 100 or any(c.isspace() or not c.isprintable() for c in name):
            raise UsageError(t("not a username: {name} (for a full name use --name)", name=name))
        out.append(name)
    return list(dict.fromkeys(out))


def _load_plan(args) -> Plan:
    if args.usernames or args.file or args.name or args.output or args.only or args.category or args.country \
            or args.no_save or args.id_type:
        raise UsageError(t("--resume takes its usernames, sites and folder from the saved scan"))
    try:
        run = json.loads((args.resume / "run.json").read_text(encoding="utf-8"))
        wanted, files, builtin = set(run["sites"]), run["site_files"], run["builtin"]
        usernames, full_name = run["usernames"], run["full_name"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise UsageError(t("cannot resume from {path}", path=args.resume)) from exc
    database = load_sites([*args.sites, *map(Path, files)], builtin=builtin)
    if builtin and wanted - {s.name for s in database}:  # it may have been the widest search
        database = with_widest(database)
    excluded = {n.lower() for n in args.exclude}
    gone = wanted - {s.name for s in database}
    if gone:
        console.print("[yellow]" + t("Saved sites no longer in the database: {n}", n=len(gone)) + "[/]")
    return Plan(usernames, full_name,
                [s for s in database if s.name in wanted and s.name.lower() not in excluded],
                files, builtin, run.get("derived", []), run.get("keywords", []),
                run.get("emails", []), run.get("chain", 0), run.get("name_queries", []), run.get("id_type", ""))


def _id_plan(args) -> Plan:
    """A search for account numbers. Nothing that changes or guesses names makes sense here."""
    if args.name or args.permute or args.variants or args.smart or args.deep or args.chain:
        raise UsageError(t("--id-type cannot be combined with --name, --permute, --variants, --smart, --deep "
                           "or --chain"))
    raw = list(args.usernames)
    if args.file:
        raw += (sys.stdin.read() if str(args.file) == "-" else decode_list(args.file.read_bytes())).split()
    numbers = [read_id(args.id_type, n) for n in raw]
    if not all(numbers):
        raise UsageError(t("not an account number of the kind {kind}: {name}", kind=args.id_type,
                           name=raw[numbers.index("")][:100]))
    if not numbers:
        raise UsageError(t("give at least one account number"))
    args.depth = args.depth or "normal"
    return Plan(list(dict.fromkeys(numbers)), None, pick_sites(args, args.id_type, common.networks_from(args)),
                [str(p.resolve()) for p in args.sites], not args.no_builtin, keywords=args.keywords,
                id_type=args.id_type)


def _new_plan(args) -> Plan:
    if args.id_type:
        return _id_plan(args)
    raw = list(args.usernames)
    if not raw and not args.file and not args.name and common.is_interactive():
        try:
            raw = [input(t("Username or full name") + ": ").strip()]
        except EOFError:
            console.print()
    # "Jane Doe" cannot be a username, so treat it as a name.
    names = [n for n in ([args.name] if args.name else []) + raw if " " in n.strip() or n == args.name]
    raw = [n for n in raw if n not in names]
    if len(names) > 1:
        raise UsageError(t("search for one full name at a time"))
    full_name = normalise(names[0]) if names else None
    variants: list[str] = []
    if args.file:
        listed, bad = read_names(sys.stdin.read() if str(args.file) == "-" else
                                 decode_list(args.file.read_bytes()))
        raw += listed
        if bad:
            console.print("[yellow]" + t("Left out, because these cannot be usernames: {names}",
                                         names=escape(_few(bad))) + "[/]", highlight=False)
    if full_name:
        variants = generate_usernames(full_name, args.max_variants)
        if not split_name(full_name):
            raise UsageError(t("cannot generate usernames from that name"))
        # A name is searched in the language in which it was typed. Usernames in Latin letters
        # would be a translation, so other scripts need --smart.
        variants = [] if args.name_only or script(full_name) != "LATIN" and not args.smart else variants
    emails = list(dict.fromkeys(n.strip() for n in raw if find_addresses(n.strip()) == [n.strip()]))
    raw = [n for n in raw if n.strip() not in emails]
    typed = _clean_usernames([v for n in raw for v in expand_wildcard(n)])
    if args.permute:
        if not 2 <= len(typed) <= 4:
            raise UsageError(t("--permute needs two to four words"))
        variants += permute(typed)
        typed = []
    if args.variants:
        variants += [v for u in typed for v in separator_variants(u)[1:]]
    queries = (name_queries if args.smart else native_queries)(full_name) if full_name else []
    if args.smart:
        room = max(2, min(LIMIT, TOTAL // max(1, len(typed))))
        smart = [v for u in typed for v in username_variations(u, args.year or "", room)]
        if full_name:
            smart += [] if args.name_only else name_variations(full_name, args.year or "")
        known = {n.casefold() for n in (*typed, *variants)}
        variants += [v for v in smart if v.casefold() not in known][:TOTAL]
    usernames = _clean_usernames([*typed, *variants])
    if not usernames and not full_name and not emails:
        raise UsageError(t("give at least one username, --file or --name"))
    if args.depth is None:
        # Guessed usernames multiply the work, so a name starts with fewer sites.
        args.depth = "quick" if full_name else "normal"
    if not args.no_builtin and not user_sites_dir().is_dir():
        console.print("[yellow]" + t("Only the built-in sites are installed. To add thousands "
                                            "more, run: osintpeek sites update") + "[/]")
    age = list_age()
    if age is not None and age > 60 and not args.no_builtin:
        console.print("[yellow]" + t("The site list is {n} days old. To renew it: osintpeek sites update",
                                     n=age) + "[/]")
    return Plan(usernames, full_name, pick_sites(args, networks=common.networks_from(args)),
                [str(p.resolve()) for p in args.sites], not args.no_builtin,
                [u for u in usernames if u not in typed], args.keywords,
                emails, args.chain or bool(emails) * 1, queries)


def cmd_search(args) -> int:
    if args.recheck and not args.resume:
        raise UsageError(t("--recheck needs --resume DIR"))
    if not args.watch:
        return _search(args, recheck=args.recheck)
    if args.no_save or not (args.output or args.resume or args.save):
        raise UsageError(t("--watch needs a folder to compare with: -o DIR, --save or --resume DIR"))
    directory = args.output or args.resume or Path("results") / datetime.now().strftime("%Y%m%d-%H%M%S")
    if args.resume:
        code = _search(args, recheck=True)
    else:
        first = copy.copy(args)
        first.output = directory
        code = _search(first)
    # Later rounds read everything from the folder; what chose the first scan must not be repeated.
    later = copy.copy(args)
    later.resume, later.output, later.save, later.file, later.name = directory, None, False, None, None
    later.id_type, later.usernames, later.only, later.category, later.country = None, [], [], [], []
    later.no_photos, later.photos, later.open, later.screenshots = True, False, False, False
    while code == 0 and not args.dry_run:
        console.print("[dim]" + t("Next check in {n} hours. Press Ctrl+C to stop.", n=f"{args.watch:g}") + "[/]")
        try:
            time.sleep(args.watch * 3600)
        except KeyboardInterrupt:
            console.print()
            return 0
        code = _search(later, recheck=True)
    return code


def _search(args, recheck: bool = False) -> int:
    plan = _load_plan(args) if args.resume else _new_plan(args)
    directory = args.resume or args.output or \
        Path("results") / datetime.now().strftime("%Y%m%d-%H%M%S")
    if not args.resume and (directory / "run.json").exists():
        raise UsageError(t("{path} already holds a scan; use --resume or another folder", path=directory))
    if plan.full_name:
        console.print(f"{t('name')}: {escape(plan.full_name)}", highlight=False)
    if plan.emails:
        console.print(f"{t('E-mail addresses')}: {escape(', '.join(plan.emails))}", highlight=False)
    if plan.usernames:
        console.print(t("Account numbers: {n} · Sites: {m}" if plan.id_type else "Usernames: {n} · Sites: {m}",
                        n=len(plan.usernames), m=len(plan.sites))
                      + f"\n{escape(', '.join(plan.usernames) if args.dry_run else _few(plan.usernames, 40))}",
                      highlight=False)
    if args.dry_run:
        return 0
    # Everything that can be wrong is checked now, not after a long scan.
    options = Options(concurrency=args.concurrency, timeout=args.timeout, control=not args.no_control,
                      branch=not args.no_branch, deep=args.deep, browser=args.browser, by_hand=args.by_hand,
                      proxies=common.proxies_from(args), skip=common.skipped_sources(args))
    proxies = options.proxies
    if args.compare_photos and not importlib.util.find_spec("PIL"):
        raise UsageError(t("Pillow is not installed. Run: {command}", command="pip install Pillow"))
    common.check_formats(args.format)
    if args.browser or args.screenshots:
        common.need_browser()

    # With consent given up front, results go to disk as they arrive.
    save_now = bool(args.resume or args.output or args.save) and not args.no_save
    if save_now and not args.resume:
        plan.save(directory)
    chain = Chain([*plan.usernames], [*plan.emails]) if plan.chain else None
    started, interrupted = datetime.now(), False
    with Store(directory / "scan.db" if save_now else None) as store:
        results = _load_results(store, directory) if args.resume else {}
        before = copy.deepcopy(results) if recheck else {}
        jobs = _jobs(args, plan, store, results, recheck)
        scan = Scan(plan, options, common.http_from(args, proxies), results, store, TerminalProgress(),
                    chain=chain, before=before)
        try:
            asyncio.run(scan.run(jobs))
        except KeyboardInterrupt:
            interrupted = True
        for result in _always_shown(plan, results):
            store.add(result)

    ordered, hidden = sort_results(list(results.values())), []
    if args.strict:
        hidden = [r for r in ordered
                  if r.status in (Status.FOUND, Status.BLOCKED, Status.NEEDS_BROWSER)
                  and r.confidence is not Confidence.CONFIRMED]
        ordered = [r for r in ordered if r.confidence is Confidence.CONFIRMED]
    saved_in = directory if save_now else None
    watching = (args.watch or recheck) and bool(importlib.util.find_spec("PIL"))
    if (args.compare_photos or watching) and not interrupted:
        _compare_pictures(ordered, saved_in, proxies)
    if args.archive and not interrupted and ARCHIVE.name not in options.skip:
        _look_up_archive(ordered, saved_in, proxies)
    typed = [u for u in plan.usernames if u not in plan.derived]
    names = [] if plan.id_type else typed  # nobody looks for a number in a web search or among packages
    links = manual_links(plan.full_name) if plan.full_name else username_links(names[0]) if names else {}
    meta = {"tool": f"osintpeek {__version__}", "usernames": plan.usernames,
            "full_name": plan.full_name, "sites": len(plan.sites), "manual_links": links,
            "identities": group_accounts(ordered), "indicators": indicators(ordered),
            "language": i18n.language(), "started": started.isoformat(timespec="seconds"),
            "finished": datetime.now().isoformat(timespec="seconds"), "complete": not interrupted}
    if chain:
        meta |= {"trail": chain.steps, "owners": chain.owners}
        print_trail(chain.steps)
    if recheck and not interrupted:
        _note_changes(plan, directory, before, results, meta["finished"])
    if save_now:
        with Store(directory / "scan.db") as store:
            meta["changes"] = store.history()[-200:]
    if recheck:  # the rest was shown after the first round
        meta = {**{k: v for k, v in saved_meta(directory).items()
                   if k in ("packages", "emails", "companies", "recent_posts")}, **meta}
        common.save_reports(write_reports, ordered, meta, directory, args.format)
        return 130 if interrupted else 0
    identities(ordered, meta["identities"])
    print_indicators(meta["indicators"])
    summary(ordered, links)
    if results and unreachable(Counter(r.status.value for r in results.values())):
        console.print("[red]" + t(UNREACHABLE) + "[/]")
    noise = sum(map(is_noise, results.values()))
    if noise:
        console.print(t("Filtered out, because the page says nothing about a person: {n}", n=noise))
    if len(typed) > 1:
        print_usernames(by_username(typed, list(results.values())))
    if args.strict:
        print_hidden(hidden, {s.name for s in plan.sites if s.tier == QUICK})

    if not interrupted:
        with contextlib.suppress(KeyboardInterrupt):  # the results are complete and still get saved
            meta["packages"] = _packages(names[:5], options.skip, proxies)
            meta["recent_posts"] = _posts(ordered, plan.usernames, options.skip, proxies)
            meta["companies"] = _companies(plan.full_name, options.skip, proxies)
            mail = asyncio.run(check_addresses(
                list(dict.fromkeys(r.facts["email"] for r in ordered if r.facts.get("email"))), proxies))
            if mail:
                print_mail(mail)
                meta["emails"] = [vars(m) for m in mail]

    if not save_now and not args.no_save:
        if not common.is_interactive():
            console.print(t("Not saved. Use --save or -o DIR to keep the results."))
        elif common.ask(t("Save the results?")):
            save_now = True
            plan.save(directory)
            with Store(directory / "scan.db") as store:
                for result in ordered:
                    store.add(result)
        else:
            console.print(t("Not saved."))
    if save_now:
        common.save_reports(write_reports, ordered, meta, directory, args.format)
    if interrupted:
        console.print("[yellow]" + t("Interrupted.") + "[/]")
        if save_now and not i18n.IN_WINDOW:
            console.print(t("To continue, run:") + f" osintpeek search --resume "
                          f"{escape(str(directory))}", highlight=False, soft_wrap=True)
        return 130
    _offer_pictures(args, ordered, directory, proxies)
    if args.screenshots:
        _picture_pages(ordered, directory, proxies)
    if args.open:
        confirmed = [r.url for r in ordered if r.confidence is Confidence.CONFIRMED]
        for url in confirmed[:20]:
            webbrowser.open(url)
        if len(confirmed) > 20:
            console.print(t("Only the first 20 pages were opened."))
    return 0


def _load_results(store: Store, directory: Path) -> dict[tuple[str, str], Result]:
    old = directory / "checkpoint.jsonl"
    results = store.load()
    if not results and old.exists():
        store.import_jsonl(old)
        results = store.load()
    return results


def _always_shown(plan: Plan, results: dict) -> list[Result]:
    """Sites whose answer a person should check: listed for each name that was typed, always as "review"."""
    out, guessed = [], set(plan.derived)
    for site in plan.sites:
        for name in plan.usernames if site.always_show else ():
            result = results.get((name, site.name))
            if name in guessed or not result or result.status is Status.INVALID or _by_hand(result):
                continue
            result.status, result.confidence, result.score = Status.UNCERTAIN, Confidence.REVIEW, 35
            result.reasons = [CHECK, *(r for r in result.reasons if r != CHECK)]
            out.append(result)
    return out


def _by_hand(result: Result | None) -> bool:
    return bool(result) and bool({SEEN, NOT_SEEN} & set(result.reasons))


def _jobs(args, plan: Plan, store: Store, results: dict, recheck: bool) -> Jobs:
    """What is still to be looked up; with `recheck` everything."""
    waiting = set() if args.retry_now or recheck or not args.resume else store.waiting("account")
    jobs = [(s, u) for u in plan.usernames for s in plan.sites if (u, s.name) not in waiting
            and not _by_hand(results.get((u, s.name)))
            and (recheck or (u, s.name) not in results or results[u, s.name].status not in DONE)]
    # A guessed username proves nothing without the name on the page, so in a quick search it is
    # looked up only where the pages show one.
    if plan.full_name and len(plan.sites) > 100 and all(s.tier == QUICK for s in plan.sites):
        guessed, before = set(plan.derived), len(jobs)
        jobs = [(s, u) for s, u in jobs if u not in guessed or s.shows_names]
        if len(jobs) < before:
            console.print(t("Guessed usernames are looked up only on the sites that show names: {n}",
                            n=sum(s.shows_names for s in plan.sites)))
    if recheck:  # and the accounts that links led to
        planned = {(u, s.name) for s, u in jobs}
        by_name = {s.name: s for s in load_sites([*args.sites, *map(Path, plan.site_files)], builtin=plan.builtin)}
        jobs += [(by_name[site], u) for (u, site), r in results.items()
                 if r.status is Status.FOUND and (u, site) not in planned and site in by_name]
    if waiting:
        console.print(t("Still waiting for their retry time: {n} (--retry-now to skip the wait)",
                        n=len(waiting)))
    if args.resume and not recheck:
        console.print(t("Resuming. Checks left: {n}", n=len(jobs)))
    return jobs


def _compare_pictures(results: list[Result], directory: Path | None, proxies: list[str]) -> None:
    known = {id(r): r.picture_hash for r in results}
    asyncio.run(hash_pictures(results, proxy=first(proxies)))
    for r in results:  # a picture that did not load today is no reason to forget the old one
        r.picture_hash = r.picture_hash or known[id(r)]
    _update(directory, [r for r in results if r.picture_hash and r.picture_hash != known[id(r)]])


def _update(directory: Path | None, results: list[Result]) -> None:
    """The scan is already on disk, without what was learned about these since."""
    if directory:
        with Store(directory / "scan.db") as store:
            for r in results:
                store.add(r)


def _note_changes(plan: Plan, directory: Path, before: dict, results: dict, at: str) -> None:
    changes, _ = compare_accounts(list(before.values()), list(results.values()), all_new=True)
    with Store(directory / "scan.db") as store:
        store.add_changes(at, changes)
    print_changes(changes)
    if changes:
        title = plan.full_name or ", ".join([*plan.usernames, *plan.emails][:3])
        notify(t("{name}: {n} changes", name=title, n=len(changes)),
               "\n".join(f"{c['target']}: {t(c['change'])}" for c in changes[:4]))


def _confirmed(results: list[Result], limit: int) -> list[Result]:
    found = [r for r in results if r.confidence is Confidence.CONFIRMED and not for_children(r.site)]
    return found[:limit]


def _look_up_archive(ordered: list[Result], directory: Path | None, proxies: list[str]) -> None:
    wanted = [r for r in _confirmed(ordered, 60) if not network_of(host(r.url))]
    if not wanted:
        return
    # Ctrl+C here gives up the dates, not the finished scan.
    with contextlib.suppress(KeyboardInterrupt), common.progress_bar() as progress:
        task = progress.add_task(t("Internet Archive"), total=len(wanted))
        asyncio.run(find_archived(wanted, proxy=first(proxies),
                                  on_done=lambda: progress.advance(task)))
    count = sum("first archived" in r.facts for r in wanted)
    console.print(t("Profiles with an archived copy: {n} of {m}", n=count, m=len(wanted)))
    _update(directory, wanted)


def _picture_pages(results: list[Result], directory: Path, proxies: list[str]) -> None:
    targets = [(f"{r.site}_{r.username}", r.url) for r in _confirmed(results, 60)]
    if not targets:
        return
    try:
        with common.progress_bar() as progress:
            task = progress.add_task(t("Screenshots"), total=len(targets))
            saved = asyncio.run(take_screenshots(targets, directory / "screenshots", public_host,
                                                 proxies=proxies, on_done=lambda: progress.advance(task)))
    except BrowserUnavailable as exc:
        console.print(f"[yellow]{t('Browser step skipped')}:[/] {escape(str(exc))}")
        return
    console.print(t("Screenshots saved: {n} of {m}", n=len(saved), m=len(targets)))
    if saved:
        common.print_saved(directory / "screenshots")


def _packages(typed: list[str], skip: set[str], proxies: list[str]) -> list[dict]:
    if not typed:
        return []
    with common.status(t("Looking for public packages")):
        found = asyncio.run(find_packages(typed, skip, proxy=first(proxies)))
    if any(f["items"] for f in found):
        console.print("\n[bold]" + t("Public packages under this username") + "[/]")
        for f in found:
            names = ", ".join(i["name"] for i in f["items"][:8])
            if names:
                count = f"{len(f['items'])}{'+' if len(f['items']) == 50 else ''}"  # one page of results
                console.print(f"  {f['source']} ({count}): {escape(names)}", highlight=False)
    return found


def _posts(results: list[Result], usernames: list[str], skip: set[str], proxies: list[str]) -> list[dict]:
    # A profile may link to friends, whose posts say nothing about the person.
    asked = {u.lower() for u in usernames}
    own = [r for r in _confirmed(results, 1000) if r.username.lower() in asked or r.name_match]
    with common.status(t("Looking for recent public posts")):
        found = asyncio.run(find_posts(own, skip, proxy=first(proxies)))
    if found:
        console.print("\n[bold]" + t("Recent public posts") + "[/]")
        for f in found:
            console.print(f"  {escape(site_label(f['site']))}: {escape(f['username'])}", highlight=False)
            for post in f["posts"][:3]:
                console.print(f"    {post['date']}  {escape(post['text'][:100])}", highlight=False)
    return found


def _companies(full_name: str | None, skip: set[str], proxies: list[str]) -> list[dict]:
    if not full_name:
        return []
    with common.status(t("Looking for companies")):
        found = asyncio.run(find_companies(full_name, skip, proxy=first(proxies)))
    if any(f["items"] for f in found):
        console.print("\n[bold]" + t("Companies under this name") + "[/]\n  "
                      + t("Somebody else may have the same name, so check each entry."))
        for f in found:
            for item in f["items"][:8]:
                former = t("former") if item["current"] is False else ""
                about = ", ".join(filter(None, [item["role"], item["place"], former]))
                console.print(f"  {escape(item['company'])}" + (f" ({escape(about)})" if about else "")
                              + f"  [dim]{escape(f['source'])}[/]", highlight=False)
    return found


def _offer_pictures(args, results: list[Result], directory: Path, proxies: list[str]) -> None:
    if args.no_photos or not (args.photos or common.is_interactive()):
        return
    asyncio.run(find_pictures([r for r in results if r.confidence is Confidence.CONFIRMED],
                              proxy=first(proxies)))
    pictures = profile_pictures(results)
    if not pictures:
        return
    if not args.photos:
        console.print("\n[bold]" + t("Public profile pictures found: {n}", n=len(pictures)) + "[/]")
        for result, _ in pictures:
            console.print(f"  {escape(site_label(result.site))}: {escape(result.username)}",
                          highlight=False)
        if not common.ask(t("Download these pictures?")):
            console.print(t("No pictures were downloaded."))
            return
    saved = asyncio.run(download(pictures, directory / "photos",
                                 proxy=first(proxies)))
    for path in saved:
        common.print_saved(path)
    if len(saved) < len(pictures):
        console.print("[yellow]" + t("Pictures that could not be downloaded: {n}",
                                     n=len(pictures) - len(saved)) + "[/]")
