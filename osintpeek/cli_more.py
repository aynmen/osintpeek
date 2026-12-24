"""Commands around a scan: evidence, places, documents, summaries, and AI programs."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

from rich.markup import escape

from . import common
from .common import UsageError, console
from .i18n import failure, reason, t
from .identity import group_accounts
from .models import Result
from .net import first
from .report import label_of, words


def add_commands(commands, proxy) -> None:
    m = commands.add_parser("evidence", parents=[proxy],
                            help="keep the confirmed profiles of a saved scan as evidence, "
                            "with times and checksums")
    m.add_argument("folder", type=Path, help="folder of a saved scan")
    m.add_argument("--check", action="store_true", help="check that nothing was changed since the capture")
    m.add_argument("--no-screenshots", action="store_true", help="only pages and pictures, without a browser")
    m.set_defaults(run=cmd_evidence)
    m = commands.add_parser("places", help="list the places that the profiles of a saved scan state")
    m.add_argument("folder", type=Path, help="folder of a saved scan")
    m.set_defaults(run=cmd_places)
    m = commands.add_parser("document", parents=[proxy],
                            help="read author, software and dates from a PDF or Office document")
    m.add_argument("source", help="a file, or the web address of one")
    m.set_defaults(run=cmd_document)
    m = commands.add_parser("summary", help="let an AI model on this computer summarise a saved scan")
    m.add_argument("folder", type=Path, help="folder of a saved scan")
    m.add_argument("--model", default="", help="without it, the installed models are listed")
    m.add_argument("--server", default="", help="address of the model on this computer "
                   "(default: Ollama, http://127.0.0.1:11434)")
    m.set_defaults(run=cmd_summary)
    m = commands.add_parser("breach", parents=[proxy],
                            help="in which known data leaks your own e-mail address appears")
    m.add_argument("address", help="your own address")
    m.add_argument("--mine", action="store_true", help="confirm that the address is yours")
    m.set_defaults(run=cmd_breach)
    m = commands.add_parser("mcp", help="let AI programs on this computer use OsintPeek (Model Context Protocol)")
    m.add_argument("--results", type=Path, default=Path("results"), help="folder of the saved scans")
    m.add_argument("--config", action="store_true", help="print the settings for the AI program, then exit")
    m.set_defaults(run=cmd_mcp)


def _results(folder: Path) -> tuple[dict, list[Result]]:
    from .cli_tools import open_scan

    run, store = open_scan(folder)
    with store:
        if "domain" in run:
            raise UsageError(t("this works only with searches for people"))
        return run, list(store.load().values())


def _line(text: str) -> None:
    console.print(text, highlight=False, markup=False, soft_wrap=True)


def cmd_evidence(args) -> int:
    from .evidence import accounts, capture, captures, seal

    if args.check:
        found = captures(args.folder)
        if not found:
            raise UsageError(t("no evidence was captured in {path}", path=args.folder))
        for c in found:
            _line(f"{c['name']}: " + (t("changed since the capture") if c["problems"] else
                                      t("unchanged, files: {n}", n=c["files"])))
            for p in c["problems"][:20]:
                _line(f"  {p['file']}: {t(p['problem'])}")
            _line(f"  {t('Seal')}: {c['seal']}")
        return 1 if any(c["problems"] for c in found) else 0
    _, results = _results(args.folder)
    wanted = accounts(results)
    if not wanted:
        raise UsageError(t("the scan has no confirmed accounts"))
    shots = not args.no_screenshots and bool(importlib.util.find_spec("playwright"))
    with common.progress_bar() as progress:
        task = progress.add_task(t("Capturing"), total=len(wanted))
        folder = asyncio.run(capture(results, args.folder / "evidence", proxies=common.proxies_from(args),
                                     screenshots=shots, on_done=lambda: progress.advance(task)))
    manifest = json.loads((folder / "manifest.json").read_text("utf-8"))
    kept = sum(bool(a["files"]) for a in manifest["accounts"])
    _line(t("Profiles captured: {n} of {m}", n=kept, m=len(wanted)))
    for a in manifest["accounts"]:
        if not a["files"]:
            _line(f"  {a['site']}: " + (f"HTTP {a['status']}" if "status" in a else t("no connection")))
    if manifest.get("screenshots"):
        _line(f"{t('Browser step skipped')}: {manifest['screenshots']}")
    common.print_saved(folder)
    _line(f"{t('Seal')}: {seal(folder)}")
    _line(t("Send this seal to yourself or somebody you trust now. It later proves that the folder "
            "was not changed after this moment."))
    return 0


def cmd_places(args) -> int:
    from .places import map_places

    found = map_places(_results(args.folder)[1])
    for p in found["places"]:
        _line(f"{p['name']} ({p['lat']}, {p['lon']})")
        for a in p["accounts"]:
            _line(f"  {a['site']}: {a['username']} — {a['text']}")
    if found["unknown"]:
        _line(t("Not recognised as a place"))
        for a in found["unknown"]:
            _line(f"  {a['site']}: {a['username']} — {a['text']}")
    if not found["places"] and not found["unknown"]:
        _line(t("No profile states a place."))
    return 0


def cmd_document(args) -> int:
    from .documents import MAX_BYTES, fetch_document, read_document
    from .net import FetchError

    path = Path(args.source)
    try:
        if path.is_file():
            with path.open("rb") as f:
                data = f.read(MAX_BYTES + 1)
        elif "/" in args.source and "." in args.source.split("/")[0] or "://" in args.source:
            data = fetch_document(args.source, proxy=first(common.proxies_from(args)))
        else:
            raise UsageError(t("no such file: {path}", path=args.source))
        facts = read_document(data)
    except FetchError as exc:
        common.show_error(failure(str(exc)))
        return 1
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    for key, value in facts.items():
        _line(f"{t(key)}: {value}")
    if not facts:
        _line(t("The document says nothing about itself."))
    return 0


def cmd_summary(args) -> int:
    from .summary import facts_text, list_models, summarise

    run, results = _results(args.folder)
    try:
        if not args.model:
            models = list_models(args.server)  # or says that none answers
            _line(t("Installed models:"))
            for name in models:
                _line("  " + name)
            return 0
        names = [*filter(None, [run.get("full_name")]), *run.get("usernames", []), *run.get("emails", [])]
        with console.status(t("The model is writing")):
            text = summarise(facts_text(results, group_accounts(results), names), args.model, args.server)
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    _line(text)
    _line("\n" + t("Written by an AI model. It can be wrong: check it against the accounts."))
    return 0


def cmd_breach(args) -> int:
    from .breach import check_breaches, saved_key

    if not args.mine and not (common.is_interactive() and common.ask(t("Is this your own address?"))):
        raise UsageError(t("Only your own address may be checked: confirm with --mine"))
    try:
        found = check_breaches(args.address, saved_key(), proxy=first(common.proxies_from(args)))
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    for b in found:
        _line(f"{b['date'] or '?'}  {b['name']}" + (f": {', '.join(b['data'])}" if b["data"] else ""))
    _line(t("Known leaks with this address: {n}", n=len(found)))
    return 0


def cmd_mcp(args) -> int:
    from .assistant import configuration, serve

    if args.config:
        _line(json.dumps(configuration(args.results), indent=2, ensure_ascii=False))
        return 0
    asyncio.run(serve(args.results))
    return 0


def _show_result(label: str, r: Result) -> None:

    _line(f"{label}: {r.username} → {words(label_of(r))}" + (f" (HTTP {r.http_status})" if r.http_status
                                                                    else ""))
    _line("  " + ", ".join(map(reason, r.reasons)))


def cmd_explain(args) -> int:
    from .diagnose import explain
    from .sites import load_sites

    site = next((s for s in load_sites() if s.name.lower() == args.site.lower()), None)
    if not site:
        raise UsageError(t("unknown site(s): {names} (see `osintpeek sites list`)", names=args.site))

    async def run() -> dict:
        http = common.http_from(args, common.proxies_from(args))
        try:
            return await explain(site, http, args.username or "")
        finally:
            await http.aclose()

    found = asyncio.run(run())
    console.print(f"[bold]{escape(site.name)}[/]  {escape(site.url)}", highlight=False)
    if found["asked"] != site.url:
        _line(f"  {t('Asked address')}: {found['asked']}")
    for key, value in found["rule"].items():
        _line(f"  {t(key)}: {value}")
    if site.disabled:
        _line("  " + t("This site is switched off in the list."))
    if found["known"]:
        _show_result(t("Known account"), found["known"])
    if found["own"]:
        _show_result(t("Your username"), found["own"])
    console.print(f"[bold]{t(found['advice'])}[/]", highlight=False)
    return 0 if found["verdict"] == "fine" else 1

