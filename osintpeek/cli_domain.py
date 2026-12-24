"""The `osintpeek domain` command."""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from rich.markup import escape
from rich.table import Table

from . import __version__, common, i18n
from .browser import BrowserUnavailable, take_screenshots
from .changes import compare_domains
from .cli_show import TerminalProgress
from .common import UsageError, console
from .domain_scan import FINAL, DomainOptions, scan_domain
from .domains import (
    SOURCES,
    WILDCARD,
    Subdomain,
    best_first,
    clean_domain,
    in_scope,
    mail_advice,
    shown_state,
)
from .files import write_file
from .i18n import t
from .models import Status
from .notify import notify
from .report import write_domain_reports
from .store import Store
from .urls import host as host_of

_STYLE = {"live": "green", "parked": "yellow", "soft 404": "yellow", "needs browser": "magenta"}


def cmd_domain(args) -> int:
    domain = clean_domain(args.domain)
    if not domain:
        raise UsageError(t("not a domain: {name}", name=args.domain))
    scope = []
    for entry in args.scope or [domain]:
        cleaned = clean_domain(entry.removeprefix("="))
        if not cleaned or not in_scope(cleaned, [domain]):
            raise UsageError(t("the scope must lie inside {domain}: {name}", domain=domain, name=entry))
        scope.append("=" + cleaned if entry.startswith("=") else cleaned)
    skip = common.skipped_sources(args)
    console.print(f"{t('Domain')}: {domain}\n{t('Scope')}: {', '.join(s.removeprefix('=') for s in scope)}\n"
                  f"{t('Sources')}: {', '.join(s for s in SOURCES if s not in skip)}", highlight=False)
    console.print(t("Direct requests to the target: yes") if args.probe
                  else t("Direct requests to the target: no (add --probe)"))
    if args.screenshots and not args.probe:
        raise UsageError(t("--screenshots needs --probe"))
    if args.screenshots:
        common.need_browser()
    if args.watch and not (args.output or args.resume):
        raise UsageError(t("--watch needs -o DIR or --resume DIR, to compare with the last scan"))
    if args.dry_run:
        return 0
    common.check_formats(args.format)
    known, complete = _load_known(args, domain)
    if args.probe and not args.authorized:
        if not common.is_interactive():
            raise UsageError(t("--probe needs --authorized: confirm that you may test the target"))
        if not common.ask(t("Do you own these hosts or have permission to test them?")):
            return 2

    options = DomainOptions(args.probe, args.concurrency, args.rate, common.proxies_from(args), skip)
    directory = args.resume or args.output or \
        Path("results") / f"{domain}-{datetime.now():%Y%m%d-%H%M%S}"
    accounts, usernames = _people(args)
    related = [a for a in accounts if in_scope(a["host"], [domain])]
    while True:
        state = {"subdomains": [], "mentions": [], "counts": {}, "registration": {}, "records": {}, "leaks": [],
                 "interrupted": False}
        try:
            # After a finished scan everything is looked at again, to find changes;
            # after an interrupted one only what is missing.
            asyncio.run(scan_domain(domain, scope, options, state, known, usernames, TerminalProgress(), complete))
        except KeyboardInterrupt:
            state["interrupted"] = True
        found: list[Subdomain] = state["subdomains"]
        rows = [s.to_dict() for s in found]
        changes = compare_domains(known, rows) if known and not state["interrupted"] else []
        if not (known and args.watch):
            _show_leaks(state["leaks"])
        _show(found, related, state["mentions"], state["registration"], state["records"],
              bool(known) and args.watch)
        if known and not state["interrupted"]:
            print_changes(changes)
            if args.watch and changes:
                notify(t("{name}: {n} changes", name=domain, n=len(changes)),
                       "\n".join(f"{c['target']}: {t(c['change'])}" for c in changes[:4]))
        saved = _save(args, domain, scope, directory, state, changes, related)
        if state["interrupted"]:
            console.print("[yellow]" + t("Interrupted.") + "[/]")
            return 130
        if not args.watch:
            return 0
        if not saved:
            return 1
        known, complete = {r["name"]: r for r in rows}, True
        console.print("[dim]" + t("Next check in {n} hours. Press Ctrl+C to stop.", n=f"{args.watch:g}") + "[/]")
        try:
            time.sleep(args.watch * 3600)
        except KeyboardInterrupt:
            console.print()
            return 0


def _load_known(args, domain: str) -> tuple[dict[str, dict], bool]:
    """The subdomains of the scan being resumed, and whether that scan finished."""
    directory = args.resume or args.output
    if not args.resume:
        if directory and (directory / "run.json").exists():
            raise UsageError(t("{path} already holds a scan; use --resume or another folder",
                                   path=directory))
        return {}, True
    try:
        run = json.loads((directory / "run.json").read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise UsageError(t("cannot resume from {path}", path=directory)) from exc
    if not isinstance(run, dict) or run.get("domain") != domain:
        raise UsageError(t("{path} holds a scan of something else", path=directory))
    with Store(directory / "scan.db") as store:
        # Filling in the defaults makes scans of older versions comparable.
        return {m["name"]: Subdomain(**m).to_dict() for m in store.metas("subdomain")}, run.get("complete", True)


def _save(args, domain, scope, directory: Path, state, changes, related) -> bool:
    found = state["subdomains"]
    if not found:
        return False
    if not (args.resume or args.output or args.save):
        if args.no_save or not common.is_interactive() or not common.ask(t("Save the results?")):
            console.print(t("Not saved."))
            return False
    now = datetime.now().isoformat(timespec="seconds")
    with Store(directory / "scan.db") as store:
        for s in found:
            store.put(s.name, "subdomain", domain, s.state, s.state in FINAL, s.to_dict())
        store.add_changes(now, changes)
        history = store.history()
    write_file(directory / "run.json", json.dumps(
        {"domain": domain, "scope": scope, "complete": not state["interrupted"]}))
    if args.screenshots and not state["interrupted"]:
        _screenshots(args, scope, directory, found)
    meta = {"tool": f"osintpeek {__version__}", "domain": domain, "scope": scope, "probed": args.probe,
            "sources": state["counts"], "registration": state["registration"],
            "records": state["records"], "leaks": state["leaks"],
            "advice": mail_advice(state["records"]), "changes": history[-200:],
            "related_accounts": related, "readme_mentions": state["mentions"], "language": i18n.language(),
            "finished": now, "complete": not state["interrupted"]}
    common.save_reports(write_domain_reports, found, meta, directory, args.format)
    return True


def _screenshots(args, scope, directory: Path, found: list[Subdomain]) -> None:
    targets = [(s.name, s.url) for s in found if s.url and s.state in ("live", "soft 404", "parked")]
    if not targets:
        return
    try:
        with common.progress_bar() as progress:
            task = progress.add_task(t("Screenshots"), total=len(targets))
            saved = asyncio.run(take_screenshots(
                targets, directory / "screenshots", lambda host: in_scope(host, scope),
                proxies=common.proxies_from(args), on_done=lambda: progress.advance(task)))
    except BrowserUnavailable as exc:
        console.print(f"[yellow]{t('Browser step skipped')}:[/] {escape(str(exc))}")
        return
    console.print(t("Screenshots saved: {n} of {m}", n=len(saved), m=len(targets)))


def _people(args) -> tuple[list[dict], list[str]]:
    """Accounts from a saved search, by the domains they mention."""
    usernames, accounts = list(args.username), []
    if args.people:
        if not (args.people / "scan.db").exists():
            raise UsageError(t("cannot resume from {path}", path=args.people))
        with Store(args.people / "scan.db") as store:
            people = store.load()
        for r in people.values():
            if r.status is not Status.FOUND:
                continue
            usernames.append(r.username)
            hosts = [host_of(r.facts["website"])] if r.facts.get("website") else []
            hosts += [r.facts["email"].rpartition("@")[2]] if r.facts.get("email") else []
            accounts += [{"host": h, "url": r.url, "label": f"{r.site}: {r.username}"} for h in hosts]
    return accounts, list(dict.fromkeys(usernames))


def print_changes(changes: list[dict]) -> None:
    console.print("\n[bold]" + t("Changes since the last scan") + f"[/]: {len(changes)}", highlight=False)
    for c in changes[:50]:
        values = " → ".join(filter(None, [c["old"], c["new"]]))
        console.print(f"  {escape(c['target'])}: [yellow]{t(c['change'])}[/] {escape(values)}",
                      highlight=False, soft_wrap=True)
    if len(changes) > 50:
        console.print("  … " + t("more in the report: {n}", n=len(changes) - 50))


def _show_leaks(leaks: list[dict]) -> None:
    if leaks:
        console.print("\n[bold]" + t("Known leaks of this site") + "[/]")
    for x in leaks[:20]:
        console.print(f"  {x['date']}  {escape(x['name'])}: {x['accounts']:,}  "
                      f"[dim]{escape(', '.join(x['data'][:5]))}[/]", highlight=False)


def _show(found: list[Subdomain], related: list[dict], mentions: list[dict],
          registration: dict, records: dict, short: bool = False) -> None:
    if short:  # later rounds of --watch only show what changed
        return
    if registration:
        console.print(f"\n[bold]{t('Registration')}[/]")
        for key, value in registration.items():
            console.print(f"  {t(key)}: {escape(value)}", highlight=False, soft_wrap=True)
        console.print()
    if any(records.values()):
        console.print(f"[bold]{t('DNS records')}[/]")
        for kind, values in records.items():
            for value in values[:8]:
                console.print(f"  {kind}: {escape(value[:200])}", highlight=False, soft_wrap=True)
        for line in mail_advice(records):
            console.print(f"  [yellow]! {escape(t(line))}[/]", highlight=False, soft_wrap=True)
        console.print()
    shown = [s for s in best_first(found) if s.state != "not resolved" or s.potential_takeover]
    if wild := sum(shown_state(s) == "wildcard DNS" for s in found):
        console.print("[yellow]" + t(WILDCARD, n=wild) + "[/]", highlight=False)
    if shown:
        table = Table(box=None)
        for column in ("Subdomain", "Result", "Details", "Sources"):
            table.add_column(t(column), overflow="fold")
        for s in shown[:100]:
            detail = " · ".join(filter(None, [str(s.status_code or ""), s.title,
                                              ", ".join(s.technologies) or s.server,
                                              t("wildcard DNS") if s.wildcard and s.state != "not probed" else ""
                                              ]))
            table.add_row(escape(s.name), f"[{_STYLE.get(s.state, 'default')}]{t(shown_state(s))}[/]",
                          escape(detail or " · ".join(filter(None, [", ".join(s.cname or s.addresses[:2]),
                                                             s.network]))),
                          escape(", ".join(s.sources)))
        console.print(table)
        if len(shown) > 100:
            console.print("  … " + t("more in the report: {n}", n=len(shown) - 100))
    hints = [s for s in found if s.potential_takeover]
    if hints:
        console.print("\n[bold red]" + t("Potential takeover: review these DNS records") + "[/]")
        for s in hints:
            console.print(f"  {escape(s.name)} → {escape(s.cname[-1])} ({s.potential_takeover})",
                          highlight=False, soft_wrap=True)
        console.print("  [dim]" + t("A takeover hint is a reason to check a record, not proof. "
                                    "Nothing was claimed.") + "[/]")
    panels = [f"{s.name}: {t(s.panel)}  {s.url}" for s in found if s.panel]
    if panels:
        console.print("\n[bold yellow]" + t("Login pages and panels open to everybody") + "[/]")
        for line in panels[:30]:
            console.print("  " + escape(line), highlight=False, soft_wrap=True)
    people = [f"{s.name}: {', '.join(s.related)}" for s in found if s.related]
    for title, lines in (
            (t("Subdomains containing a username"), people),
            (t("Accounts that mention this domain"), [f"{a['label']}  {a['url']}" for a in related]),
            (t("Public README files that mention this domain"), [m["url"] for m in mentions])):
        if lines:
            console.print(f"\n[bold]{title}[/]")
            for line in lines[:15]:
                console.print("  " + escape(line), highlight=False, soft_wrap=True)
    counts = Counter(s.state for s in found)
    console.print("\n" + "  ".join(f"{t(k)}: {n}" for k, n in counts.items()), highlight=False)
