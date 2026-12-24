"""Where the program keeps its files, and how it writes them."""

from __future__ import annotations

import contextlib
import os
import sys
import threading
import time
from pathlib import Path

WINDOWS = sys.platform == "win32"


def _own(base: Path, mark: str) -> Path:
    """Until version 0.15 the program was called usertrace. Whoever used it keeps that folder:
    nothing is moved, so an older version still finds it."""
    old, new = base / "usertrace", base / "osintpeek"
    return old if (old / mark).exists() and not (new / mark).exists() else new


def config_dir() -> Path:
    return _own(Path(os.environ.get("XDG_CONFIG_HOME") or (WINDOWS and os.environ.get("APPDATA"))
                     or Path.home() / ".config"), "config.json")


def data_dir() -> Path:
    return _own(Path(os.environ.get("XDG_DATA_HOME") or (WINDOWS and os.environ.get("LOCALAPPDATA"))
                     or Path.home() / ".local/share"), "sites.d")


def make_private(path: Path) -> None:
    """Results are personal data: readable by their owner only."""
    try:
        os.chmod(path, 0o700 if path.is_dir() else 0o600)
    except OSError:
        pass  # a file system without permissions


def write_file(path: Path, content: str | bytes, private: bool = True) -> Path:
    """Complete or not at all, and the same bytes on every system: UTF-8, lines end with \\n.

    An interrupted run leaves the earlier file as it was. Half a character pair, which cannot be
    written, becomes a question mark."""
    data = content.encode("utf-8", "replace") if isinstance(content, str) else content
    target = Path(os.path.realpath(path))  # a link, as for settings kept elsewhere, stays a link
    target.parent.mkdir(parents=True, exist_ok=True)
    # two requests of the window may write the same file at the same moment
    part = target.with_name(f".{target.name}.{os.getpid()}-{threading.get_ident()}.part")
    try:
        with open(part, "wb") as file:
            if private:
                make_private(part)
            file.write(data)
        _replace(part, target)
    except BaseException:
        with contextlib.suppress(OSError):
            part.unlink()
        raise
    return path


def _replace(part: Path, target: Path) -> None:
    """Windows refuses while another program has the file open: a virus scanner for a moment,
    a spreadsheet until it is closed."""
    for attempt in range(6):
        try:
            return os.replace(part, target)
        except PermissionError as exc:
            if not WINDOWS:
                raise
            if attempt == 5:
                from .i18n import t  # which reads its settings with this module

                raise PermissionError(t("{path} is open in another program. Close it there, then try again.",
                                        path=target)) from exc
            time.sleep(0.1 * 2**attempt)
