"""The command line: reads the options and starts the command."""

from __future__ import annotations

import argparse
import logging
import platform
import sqlite3
import sys

import httpx
from rich.logging import RichHandler

from . import __version__, common, i18n, setup
from .cli_parser import build_parser
from .common import UsageError, console
from .files import make_private
from .i18n import LANGUAGES, reason, t
from .net import ProxyError, describe
from .privacy import RedactingFilter
from .sites import (
    SiteError,
)


def _start_log(args) -> None:
    """--debug and --log-file. Only this tool's logger: httpx would log proxy credentials."""
    handlers: list[logging.Handler] = []
    if getattr(args, "debug", False):
        # Beside a progress bar both have to use the same console.
        handlers.append(RichHandler(console=console if console.is_terminal else common.errors, show_path=False))
    if getattr(args, "log_file", None):
        args.log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(args.log_file, encoding="utf-8", errors="replace"))
        handlers[-1].setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        make_private(args.log_file)
    log = logging.getLogger("osintpeek")
    for old in log.handlers[:]:  # of an earlier call in the same process
        log.removeHandler(old)
        old.close()
    for handler in handlers:
        handler.addFilter(RedactingFilter())
        log.addHandler(handler)
    log.setLevel(logging.DEBUG if handlers else logging.NOTSET)
    if handlers:
        log.debug("osintpeek %s, Python %s, %s: %s", __version__, platform.python_version(),
                  platform.platform(), args.command)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    for stream in (sys.stdout, sys.stderr):  # names of people do not fit into every encoding
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace", **({"encoding": "utf-8"} if setup.WINDOWS and not stream.isatty()
                                                    else {}))
    pre = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    pre.add_argument("--lang", choices=LANGUAGES)
    chosen, argv = pre.parse_known_args(argv)  # accepted anywhere on the line
    code = chosen.lang or i18n.saved_language()
    if not code and common.is_interactive() and not {"-h", "--help", "--version", "lang"} & set(argv):
        try:
            code = common.choose_language()
        except (EOFError, KeyboardInterrupt):
            return 130
        i18n.save_language(code)
    i18n.set_language(code or i18n.system_language())
    argparse._ = t  # argparse has no public way to translate its own messages
    if argv[:1] == ["--doctor"]:
        argv = ["doctor", *argv[1:]]
    args = build_parser().parse_args(argv or ["search"])  # plain `osintpeek` asks for a name
    setup.use_own_browser()
    try:
        _start_log(args)
        return args.run(args)
    except (UsageError, SiteError, ProxyError, OSError, UnicodeDecodeError, sqlite3.Error) as exc:
        text = f"{exc.strerror}: {exc.filename}" if isinstance(exc, OSError) and exc.filename else str(exc)
        common.show_error(text, common.solution(exc))
        return 2
    except httpx.HTTPError as exc:
        common.show_error(reason(describe(exc)), t("Check the connection, then try again. To find the cause, "
                                                   "run: osintpeek doctor"))
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
