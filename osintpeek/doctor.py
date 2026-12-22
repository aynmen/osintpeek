"""`osintpeek doctor`: whether everything that the program needs works on this computer."""

from __future__ import annotations

import importlib.metadata
import json
import os
import platform
import shutil
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx
from rich.markup import escape

from . import __version__, common, setup
from .common import console
from .files import config_dir, data_dir, write_file
from .i18n import reason, t
from .net import describe, first
from .sites import SiteError, list_age, load_sites, user_sites_dir

LIBRARIES = ("httpx", "h2", "socksio", "rich", "PyYAML", "jsonschema", "phonenumbers", "pypdf")
CONNECTIONS = {"site lists": "https://raw.githubusercontent.com/", "DNS over HTTPS": "https://dns.google/"}
_MARK = {"ok": "[green]✓[/]", "warning": "[yellow]![/]", "error": "[red]✗[/]"}


@dataclass
class Check:
    """`name`, `detail` and `solution` are English; the terminal shows them translated."""

    name: str
    status: str  # ok; warning: something optional is missing; error: searches do not work
    detail: str = ""
    solution: str = ""


def _python() -> Check:
    version = f"{platform.python_version()} ({platform.system()} {platform.release()}, {platform.machine()})"
    return Check("Python", "ok", version) if sys.version_info >= (3, 10) else \
        Check("Python", "error", version, "Install Python 3.10 or newer.")


def _libraries() -> Check:
    found, missing = [], []
    for name in LIBRARIES:
        try:
            found.append(f"{name} {importlib.metadata.version(name)}")
        except importlib.metadata.PackageNotFoundError:
            missing.append(name)
    if missing:
        return Check("Libraries", "error", "missing: " + ", ".join(missing), "Install OsintPeek again.")
    return Check("Libraries", "ok", ", ".join(found))


def _folder(name: str, folder: Path) -> Check:
    probe = folder / ".osintpeek-test"
    there = folder.exists()
    try:
        write_file(probe, "")
        probe.unlink()
        if not there:
            folder.rmdir()
    except OSError as exc:
        return Check(name, "error", f"{folder}: {exc.strerror or exc}",
                     "Give yourself permission to write to this folder, or free some disk space.")
    if shutil.disk_usage(folder if there else folder.parent).free < 200_000_000:
        return Check(name, "warning", str(folder), "This disk is almost full.")
    return Check(name, "ok", str(folder))


def _working_folder() -> Check:
    check = _folder("Working folder", Path.cwd())
    if check.status == "error":  # a search works all the same
        check.status = "warning"
        check.solution = "Saving needs a folder of yours: start OsintPeek in one, or choose it with -o."
    return check


def _window() -> Check:
    from .ui_window import window_works

    screen = sys.platform in ("win32", "darwin") or any(map(os.environ.get, ("DISPLAY", "WAYLAND_DISPLAY",
                                                                            "QT_QPA_PLATFORM")))
    return _part("Program window", window_works(), "Without it the interface opens in the web browser. "
                 "To install it: pip install \"osintpeek[app]\"" if screen else
                 "This session has no screen. "
                 "Start OsintPeek from the desktop, or use: osintpeek ui --browser")


def _sites() -> Check:
    try:
        count = sum(not s.disabled for s in load_sites())
    except SiteError as exc:
        return Check("Site list", "error", str(exc), "Download the lists again: osintpeek sites update")
    if not user_sites_dir().is_dir():
        return Check("Site list", "warning", str(count), "Only the built-in sites. For thousands more, run: "
                     "osintpeek sites update")
    age = list_age() or 0
    return Check("Site list", "warning" if age > 60 else "ok", f"{count} ({age} d)",
                 "The list is old. To renew it, run: osintpeek sites update" if age > 60 else "")


def _connection(name: str, url: str, proxy: str | None) -> Check:
    started = time.monotonic()
    try:
        httpx.head(url, timeout=10, proxy=proxy)
    except httpx.HTTPError as exc:
        return Check(f"Connection: {name}", "error", describe(exc, proxy),
                     "Check the connection, the firewall and the proxy (--proxy).")
    return Check(f"Connection: {name}", "ok", f"{(time.monotonic() - started) * 1000:.0f} ms")


def _part(name: str, works: bool, solution: str) -> Check:
    return Check(name, "ok") if works else Check(name, "warning", "", solution)


def examine(offline: bool = False, proxy: str | None = None) -> list[Check]:
    checks = [_python(), _libraries(), _folder("Settings folder", config_dir()),
              _folder("Data folder", data_dir()), _working_folder(), _sites()]
    if not offline:
        checks += [_connection(name, url, proxy) for name, url in CONNECTIONS.items()]
    return [*checks,
            _window(),
            _part("Pictures", setup.pictures_work(), "To compare pictures, run: osintpeek setup pictures"),
            _part("Browser for blocked sites and screenshots", setup.browser_works(),
                  "To install it, run: osintpeek setup browser")]


def cmd_doctor(args) -> int:
    proxy = first(common.proxies_from(args))
    if args.json:
        checks = examine(args.offline, proxy)
    else:
        with console.status(t("Testing")):
            checks = examine(args.offline, proxy)
    failed = any(c.status == "error" for c in checks)
    if args.json:
        print(json.dumps({"tool": f"osintpeek {__version__}", "ok": not failed,
                          "checks": [asdict(c) for c in checks]}, ensure_ascii=False, indent=2))
        return int(failed)
    console.print(f"[bold]OsintPeek {__version__}[/]", highlight=False)
    for c in checks:
        name, _, rest = c.name.partition(": ")
        label = t(name) + (f": {t(rest)}" if rest else "")
        detail = reason(c.detail) if name == "Connection" and c.status == "error" else c.detail
        console.print(f"{_MARK[c.status]} {escape(label)}" + (f"  [dim]{escape(detail)}[/]" if detail else ""),
                      highlight=False, soft_wrap=True)
        if c.solution:
            console.print("    " + escape(t(c.solution)), highlight=False, soft_wrap=True)
    console.print("[bold red]" + t("Something that OsintPeek needs does not work.") + "[/]" if failed else
                  "[bold green]" + t("OsintPeek is ready.") + "[/]")
    return int(failed)
