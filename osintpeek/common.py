"""What the commands share: the terminal, questions, saving, and the network options."""

from __future__ import annotations

import contextlib
import errno
import importlib.util
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn

from . import i18n, setup
from .browser import INSTALL, BrowserUnavailable
from .i18n import LANGUAGES, t
from .net import HttpFetcher, ProxyError, check_proxy, find_gateway, load_proxies
from .providers import disabled_sources, find_source


class _Console(Console):
    def on_broken_pipe(self) -> None:
        """The reader has gone, as in `osintpeek ... | head`: end like after Ctrl+C."""
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        raise KeyboardInterrupt

    def _check_buffer(self) -> None:
        try:
            super()._check_buffer()
        except OSError as exc:
            if not setup.WINDOWS or exc.errno != errno.EINVAL:
                raise
            self.on_broken_pipe()  # what Windows says instead


console = _Console(emoji=False)  # ":100:" in an IPv6 address is not a picture
errors = Console(emoji=False, stderr=True)  # so that `osintpeek ... > file` still shows them

STYLE = {"confirmed": "bold green", "probable": "cyan", "review": "yellow", "needs_browser": "magenta",
         "blocked": "magenta",
         "error": "red", "not_found": "dim", "invalid": "dim"}


class UsageError(ValueError):
    pass


def show_error(cause: str, solution: str = "") -> None:
    errors.print(f"[red]{t('error')}:[/] {escape(cause)}", highlight=False, soft_wrap=True)
    if solution:
        errors.print("  " + escape(solution), highlight=False, soft_wrap=True)


def solution(exc: Exception) -> str:
    """What can be done about an error that the computer reports, not this program."""
    if isinstance(exc.__cause__, OSError):
        exc = exc.__cause__
    text = str(exc)
    if isinstance(exc, sqlite3.OperationalError) and "locked" in text:
        return t("Another run is using this scan. Wait until it has finished, or choose another folder.")
    if isinstance(exc, sqlite3.DatabaseError):
        return t("The file scan.db of this scan is damaged. Start again in another folder.")
    if isinstance(exc, ProxyError):
        return t("A proxy looks like http://host:8080 or socks5://name:password@host:1080")
    if isinstance(exc, UnicodeDecodeError):
        return t("Save the file as UTF-8 text, then try again.")
    if isinstance(exc, FileNotFoundError):
        return t("Check the path. In a terminal, a path with spaces needs quotation marks.")
    if isinstance(exc, PermissionError):
        return t("Choose a folder that you may write to, with -o DIR, and close programs that use the file.")
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return t("The disk is full. Free some space, then continue with: osintpeek search --resume DIR")
    return ""


def proxies_from(args) -> list[str]:
    proxies = [check_proxy(p) for p in args.proxy]
    return proxies + (load_proxies(args.proxy_file) if args.proxy_file else [])


def skipped_sources(args) -> set[str]:
    try:
        return disabled_sources() | {find_source(n) for n in args.no_source}
    except KeyError as exc:
        raise UsageError(t("unknown source: {name}", name=exc.args[0])) from exc


def networks_from(args) -> set[str]:
    return {n for n in ("tor", "i2p") if getattr(args, n, False) or getattr(args, f"{n}_proxy", None)}


def http_from(args, proxies: list[str]) -> HttpFetcher:
    gateways = {n: find_gateway(n, getattr(args, f"{n}_proxy") or "") for n in networks_from(args)}
    if gateways.get("tor") == "":
        raise UsageError(t("Tor is not running. Start the Tor service or open the Tor Browser, then try again."))
    if gateways.get("i2p") == "":
        raise UsageError(t("I2P is not running. Start the I2P router, then try again."))
    return HttpFetcher(proxies=proxies, gateways=gateways, timeout=args.timeout, retries=args.retries,
                       per_host=args.per_host, http2=args.http2, concurrency=args.concurrency,
                       interval=1 / args.rate)


def tell_window(stage: str, done: int = 0, total: int = 0) -> None:
    """The program window reads from this file how far a search is."""
    path = os.environ.get("OSINTPEEK_PROGRESS")
    now = time.monotonic()
    if path and (done in (0, total) or now - tell_window.last > 0.4):
        tell_window.last = now
        with contextlib.suppress(OSError):
            Path(path).write_text(json.dumps([stage, done, total]), "utf-8")


tell_window.last = 0.0


def status(label: str):
    tell_window(label)
    return console.status(escape(label))


def progress_bar() -> Progress:
    return Progress(TextColumn("{task.description}"), BarColumn(), MofNCompleteColumn(),
                    TimeElapsedColumn(), console=console, transient=True)


def is_interactive() -> bool:
    return sys.stdin.isatty() and console.is_terminal


def ask(question: str) -> bool:
    """Nothing is written to disk unless the user says yes."""
    while True:
        try:
            answer = i18n.yes_no(input(f"{question} [{i18n.yes_no_hint()}]: "))
        except (EOFError, KeyboardInterrupt):
            console.print()
            return False
        if answer is not None:
            return answer


def print_saved(path: Path) -> None:
    console.print(f"{t('Saved')}: {escape(str(path))}", highlight=False, soft_wrap=True)


def need_browser() -> None:
    if not importlib.util.find_spec("playwright"):
        raise UsageError(t("Playwright is not installed. Run: {command}", command=INSTALL))


def check_formats(formats: list[str]) -> None:
    """Find out before a long scan that a report cannot be written."""
    if "pdf" in formats:
        need_browser()


def save_reports(write, items: list, meta: dict, directory: Path, formats: list[str]) -> None:
    for path in write(items, meta, directory, [f for f in formats if f != "pdf"]):
        print_saved(path)
    if "pdf" in formats:
        try:
            for path in write(items, meta, directory, ["pdf"]):
                print_saved(path)
        except BrowserUnavailable as exc:
            console.print(f"[yellow]{t('Browser step skipped')}:[/] {escape(str(exc))}")


def choose_language() -> str:
    codes = list(LANGUAGES)
    for number, code in enumerate(codes, 1):
        console.print(f"  {number}. {LANGUAGES[code]}", highlight=False)
    while True:
        answer = input("> ").strip().lower()
        named = next((code for code in codes if code.lower() == answer), None)
        if named:
            return named
        if answer.isdecimal() and 1 <= int(answer) <= len(codes):
            return codes[int(answer) - 1]
