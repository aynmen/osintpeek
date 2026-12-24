"""Commands that work on saved scans and on the configuration, plus validation."""

from __future__ import annotations

import json
import time
from datetime import datetime
from importlib import resources
from pathlib import Path

import yaml
from rich.markup import escape

from . import __version__, common, i18n
from .changes import compare_accounts, compare_domains
from .cli_domain import print_changes
from .common import UsageError, console
from .domains import Subdomain
from .evidence import remove as remove_evidence
from .i18n import LANGUAGES, t
from .identity import group_accounts, indicators
from .models import Result
from .privacy import redact_data
from .providers import catalogue, disabled_sources, find_source
from .report import FILES, write_domain_reports, write_reports
from .sites import SiteError, load_file
from .store import Store


def open_scan(folder: Path) -> tuple[dict, Store]:
    try:
        run = json.loads((folder / "run.json").read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise UsageError(t("no saved scan in {path}", path=folder)) from exc
    if not isinstance(run, dict) or not (folder / "scan.db").exists():
        raise UsageError(t("no saved scan in {path}", path=folder))
    return run, Store(folder / "scan.db")


def saved_meta(folder: Path) -> dict:
    """What a scan learned besides its table: packages, e-mail checks, DNS records."""
    try:
        meta = json.loads((folder / "report.json").read_text("utf-8"))["meta"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return meta if isinstance(meta, dict) else {}


def _subdomains(store: Store) -> list[Subdomain]:
    return [Subdomain(**m) for m in store.metas("subdomain")]


def compare_folders(first: Path, second: Path) -> tuple[list[dict], int]:
    """What changed between two saved scans, and how much could not be compared."""
    old_run, old = open_scan(first)
    with old:
        new_run, new = open_scan(second)
        with new:
            if ("domain" in old_run) != ("domain" in new_run):
                raise UsageError(t("the two folders hold different kinds of scans"))
            if old_run.get("domain") != new_run.get("domain"):
                raise UsageError(t("the two scans are about different domains"))
            if "domain" in old_run:
                changes = compare_domains({s.name: s.to_dict() for s in _subdomains(old)},
                                          [s.to_dict() for s in _subdomains(new)])
                unknown = 0
            else:
                changes, unknown = compare_accounts(list(old.load().values()), list(new.load().values()))
    return changes, unknown


def cmd_diff(args) -> int:
    changes, unknown = compare_folders(args.old, args.new)
    print_changes(changes)
    if unknown:
        console.print("[yellow]" + t("Could not be compared (blocked in one of the scans): {n}", n=unknown)
                          + "[/]")
    return 0


def cmd_export(args) -> int:
    """Write the reports again, without the raw data (scan.db)."""
    if args.output.resolve() == args.folder.resolve() or (args.output / "run.json").exists():
        raise UsageError(t("choose another folder for the copy"))
    common.check_formats(args.format)
    run, store = open_scan(args.folder)
    clean = redact_data if args.redact else lambda data: data
    meta = {"tool": f"osintpeek {__version__}", "language": i18n.language(), "redacted": args.redact,
            "finished": datetime.now().isoformat(timespec="seconds")}
    with store:
        subdomains, history, results = _subdomains(store), store.history(), list(store.load().values())
    if "domain" in run:
        found = [Subdomain(**clean(s.to_dict())) for s in subdomains]
        kept = {k: v for k, v in saved_meta(args.folder).items()
                if k in ("registration", "records", "advice", "leaks", "readme_mentions", "related_accounts")}
        meta |= {**clean(kept), "domain": run["domain"], "scope": run["scope"],
                 "changes": clean(history)}
        common.save_reports(write_domain_reports, found, meta, args.output, args.format)
    else:
        # Linking needs the full data; only its outcome is redacted.
        kept = {k: v for k, v in saved_meta(args.folder).items()
                if k in ("packages", "emails", "manual_links", "trail", "owners", "recent_posts", "companies")}
        if args.redact:  # a list of removed addresses would be of no use
            for key in ("emails", "trail", "owners", "recent_posts", "companies"):
                kept.pop(key, None)
        meta |= clean({**kept, "usernames": run["usernames"], "full_name": run["full_name"],
                       "identities": group_accounts(results), "indicators": indicators(results)})
        common.save_reports(write_reports, [Result.from_dict({**clean(r.to_dict()), "username": r.username})
                                         for r in results], meta, args.output, args.format)
    return 0


def cmd_sources(args) -> int:
    disabled = disabled_sources()
    try:
        disabled |= {find_source(n) for n in args.disable}
        disabled -= {find_source(n) for n in args.enable}
    except KeyError as exc:
        raise UsageError(t("unknown source: {name}", name=exc.args[0])) from exc
    if args.disable or args.enable:
        i18n.save_config(disabled_sources=sorted(disabled))
    kind = ""
    for name, group in catalogue().items():
        if group != kind:
            kind = group
            console.print(f"[bold]{t(kind)}[/]")
        console.print(f"  {'[red]✗[/]' if name in disabled else '[green]✓[/]'} {escape(name)}",
                          highlight=False)
    return 0


def cmd_validate(args) -> int:
    """Check site files against the JSON Schema and by loading them."""
    from jsonschema import Draft202012Validator

    package = resources.files("osintpeek")
    schema = json.loads(package.joinpath("data/site.schema.json").read_text("utf-8"))
    # Validating entry by entry names the broken site instead of the whole file.
    entry = Draft202012Validator({"$ref": "#/$defs/site", "$defs": schema["$defs"]})
    failed = False
    for path in args.files or [Path(str(package.joinpath("data/sites.json")))]:
        problems = []
        try:
            data = yaml.safe_load(path.read_text("utf-8")) if path.suffix.lower() in (".yml", ".yaml") \
                else json.loads(path.read_text("utf-8"))
            sites = data.get("sites") if isinstance(data, dict) else data
            if not isinstance(sites, list):
                problems.append(t("the file has no list of sites"))
                sites = []
            for number, site in enumerate(sites, 1):
                name = site.get("name", f"#{number}") if isinstance(site, dict) else f"#{number}"
                problems += [f"{name}: {'/'.join(map(str, e.absolute_path))} {e.message[:150]}"
                             for e in entry.iter_errors(site)]
            if not problems:
                for site in load_file(path):  # things a schema cannot express, such as a bad regex
                    problems += [f"{site.name}: known {k!r} does not match username_regex"
                                 for k in site.known if not site.accepts(k)]
        except (OSError, ValueError, yaml.YAMLError, SiteError) as exc:
            problems.append(str(exc))
        console.print(f"{escape(str(path))}: " + (f"[red]{t('errors: {n}', n=len(problems))}[/]" if problems
                          else f"[green]{t('valid')}[/] ({t('Sites: {n}', n=len(sites))})"),
                          highlight=False, soft_wrap=True)
        for problem in problems[:20]:
            console.print(f"  {escape(problem)}", highlight=False, soft_wrap=True)
        failed = failed or bool(problems)
    return 1 if failed else 0


# Everything a scan can write. Purging removes nothing else, so files that the
# user added to a results folder survive.
_OWN_FILES = ("run.json", "scan.db", "scan.db-wal", "scan.db-shm", "checkpoint.jsonl", "report.json",
              "graph.json", "graph.dot", "graph-edited.json", *(f for f in FILES.values() if f != "report.json"))


def cmd_purge(args) -> int:
    folders = args.folders or sorted(Path("results").glob("*"))
    folders = [f for f in folders if (f / "run.json").exists()]
    if args.older_than:
        limit = time.time() - args.older_than * 86_400
        folders = [f for f in folders
                   if max(p.stat().st_mtime for p in (f / n for n in _OWN_FILES) if p.exists()) < limit]
    if not folders:
        console.print(t("No saved results were found."))
        return 0
    for folder in folders:
        console.print(f"  {escape(str(folder))}", highlight=False)
    if not args.yes and not (common.is_interactive() and common.ask(t("Delete these results permanently?"))):
        console.print(t("Nothing was deleted."))
        return 0
    for folder in folders:
        photos, shots = folder / "photos", folder / "screenshots"
        for path in [*(folder / name for name in _OWN_FILES), *photos.glob("*.*"), *shots.glob("*.png")]:
            path.unlink(missing_ok=True)
        remove_evidence(folder)
        for directory in (photos, shots, folder):
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
    console.print(t("Deleted: {n}", n=len(folders)))
    return 0


def cmd_lang(args) -> int:
    if not args.code and not common.is_interactive():
        console.print(LANGUAGES[i18n.language()])
        return 0
    code = args.code or common.choose_language()
    i18n.save_language(code)
    i18n.set_language(code)
    console.print(t("Language: {name}", name=LANGUAGES[code]))
    return 0
