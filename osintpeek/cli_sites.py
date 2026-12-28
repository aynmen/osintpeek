"""The `osintpeek sites` commands: list, update and test the site database."""

from __future__ import annotations

import asyncio
import json
import time

import httpx
from rich.markup import escape
from rich.table import Table

from . import common
from .common import UsageError, console
from .engine import Scanner
from .files import write_file
from .i18n import reason, t
from .importers import SOURCES
from .models import Result, Status
from .net import describe, first
from .report import sort_results, words
from .sites import (
    DEPTHS,
    Site,
    broken_file,
    broken_names,
    least_recent,
    load_sites,
    load_widest,
    note_checked,
    read_names,
    select_sites,
    user_sites_dir,
    with_widest,
    working_file,
    write_names,
)


def pick_sites(args, id_type: str | None = "", networks: set[str] | None = frozenset()) -> list[Site]:
    if args.no_builtin and not args.sites:
        raise UsageError(t("--no-builtin needs --sites"))
    sites = load_sites(args.sites, builtin=not args.no_builtin)
    if args.depth == "widest" and not args.no_builtin:
        sites = with_widest(sites)
    chosen = select_sites(sites, args.only, args.exclude, args.category, args.nsfw,
                          DEPTHS[args.depth or "normal"], args.country, id_type, networks)
    if not chosen:
        raise UsageError(t("no sites match the selection"))
    return chosen


def cmd_list(args) -> int:
    sites = pick_sites(args, None, None)
    table = Table(box=None)
    for column in ("Site", "Category", "Profile URL", "Notes"):
        table.add_column(t(column), overflow="fold")
    for s in sorted(sites, key=lambda s: s.name.lower()):
        table.add_row(escape(s.name), escape(t(s.category)), escape(s.url),
                      t("browser") if s.requires_browser else "")
    console.print(table)
    console.print(t("Sites: {n}", n=len(sites)))
    return 0


def _download(url: str, proxy: str | None, attempts: int = 3) -> httpx.Response:
    for attempt in range(1, attempts + 1):
        try:
            reply = httpx.get(url, timeout=60, follow_redirects=True, proxy=proxy)
            if reply.status_code < 500 or attempt == attempts:
                return reply.raise_for_status()
        except httpx.TransportError:
            if attempt == attempts:
                raise
        time.sleep(attempt)
    raise AssertionError("unreachable")


def cmd_update(args) -> int:
    failed, proxies = False, common.proxies_from(args)
    for name, (url, licence, convert) in SOURCES.items():
        try:
            sites = convert(_download(url, first(proxies)).json())  # convert before replacing the old copy
            if not sites:
                raise ValueError("no usable sites")
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            why = reason(describe(exc)) if isinstance(exc, httpx.TransportError) else str(exc)
            console.print(f"[red]{name.removeprefix('z-')}: {escape(why)}[/]", highlight=False)
            failed = True
            continue
        # Complete or not at all: a half-written list would stop every later search.
        write_file(user_sites_dir() / f"{name}.json", json.dumps(
            {"source": url, "license": licence, "sites": [s.to_dict() for s in sites]}, ensure_ascii=False),
            private=False)
        console.print(f"{name.removeprefix('z-')}: {t('Sites: {n}', n=len(sites))} ({licence})", highlight=False)
    sites = load_sites()
    sites = [s for s in sites + load_widest(sites) if not s.disabled]
    # The same numbers as a search has: without adult sites, account numbers and hidden services.
    counts = {name: len(select_sites(sites, depth=tier)) for name, tier in DEPTHS.items()}
    console.print(t("Quick: {quick} sites. Normal: {normal}. Full: {full}. Widest: {widest}.", **counts),
                  highlight=False)
    return 1 if failed else 0


def _is_broken(result: Result) -> bool:
    """Blocked and slow sites are not broken: they may work later or elsewhere."""
    if "control_inconclusive" in result.reasons:  # found, but the second answer was a refusal
        return False
    if {"same_as_control", "control_also_matched"} & set(result.reasons):
        return True
    if result.status is Status.ERROR:
        return "no_such_host" in result.reasons
    return result.status in (Status.NOT_FOUND, Status.UNCERTAIN)


def cmd_check(args) -> int:
    sites = [s for s in pick_sites(args, None, common.networks_from(args)) if s.known]
    if args.prune:  # sites that failed earlier get another chance
        have, broken = {s.name for s in sites}, broken_names()
        sites += [s for s in load_sites(args.sites, builtin=not args.no_builtin)
                  if s.name in broken - have and s.known and s.tier <= DEPTHS[args.depth or "normal"]
                  and not (args.only or args.category or args.country)]
    if args.rotate:
        sites = least_recent(sites)[:args.rotate]
    by_name = {s.name: s for s in sites}
    results: list[Result] = []

    async def run() -> None:
        http = common.http_from(args, common.proxies_from(args))
        try:
            with common.progress_bar() as progress:
                task = progress.add_task(t("Testing"), total=len(sites))

                def record(result: Result) -> None:
                    results.append(result)
                    progress.advance(task)
                    common.tell_window(t("Testing"), len(results), len(sites))
                    if not console.is_terminal and len(results) % 100 == 0:  # no bar in a log
                        console.print(f"{t('Testing')}: {len(results)}/{len(sites)}", highlight=False)

                await Scanner(http, concurrency=args.concurrency).scan(
                    [(s, s.known[0]) for s in sites], record)
            # One failure may be the test account's fault (deleted, renamed, or
            # breaking a newer rule), so try the others before blaming the site.
            for number in range(1, 3):
                retry = [(by_name[r.site], by_name[r.site].known[number]) for r in results
                         if _is_broken(r) and len(by_name[r.site].known) > number]
                again: list[Result] = []
                if retry:
                    await Scanner(http, concurrency=args.concurrency).scan(retry, again.append)
                better = {r.site: r for r in again if not _is_broken(r)}
                results[:] = [better.get(r.site, r) for r in results]
        finally:
            await http.aclose()

    asyncio.run(run())
    # The rule works only if it finds the known account AND rejects a random one.
    passed = [r for r in results if r.status is Status.FOUND and "control_absent" in r.reasons]
    failed = [r for r in results if r not in passed]
    if failed and len(failed) <= 100:
        table = Table(box=None)
        for column in ("Site", "Result", "Why"):
            table.add_column(t(column), overflow="fold")
        for r in sort_results(failed):
            table.add_row(escape(r.site), words(r.status.value),
                          escape(", ".join(map(reason, r.reasons))))
        console.print(table)
    console.print(t("Sites that passed: {n} of {m}", n=len(passed), m=len(results)))
    broken = {r.site for r in failed if _is_broken(r)}
    if failed:
        console.print(t("Refuse automatic checks or did not answer: {n}. Do not work any more: {m}",
                        n=len(failed) - len(broken), m=len(broken)))
    # Without a connection every site looks dead. That must not empty the list.
    offline = bool(results) and all(r.status is Status.ERROR for r in results) \
        or len(results) >= 10 and len(broken) > len(results) / 2
    if args.rotate and not offline:
        note_checked([r.site for r in results])
    if args.prune:
        if offline:
            console.print("[yellow]" + t("Too many failures at once: this is more likely the connection than the "
                                         "sites. The list was not changed.") + "[/]")
            return 1
        path, previous = broken_file(), broken_names()
        back = previous & {r.site for r in passed}
        write_names(path, (read_names(path) | broken) - back)
        write_names(working_file(), (read_names(working_file()) | back) - broken)
        console.print(t("Sites no longer used: {n}. List: {path}", n=len(broken - previous),
                        path=escape(str(path))), highlight=False, soft_wrap=True)
        if back:
            console.print(t("Sites that work again: {names}", names=escape(", ".join(sorted(back)[:30]))),
                          highlight=False)
    if args.export:
        write_file(args.export, json.dumps(
            {"sites": [by_name[r.site].to_dict() for r in passed]}, ensure_ascii=False, indent=2), private=False)
        common.print_saved(args.export)
    return 0
