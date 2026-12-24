"""The window of the graphical interface and its entry in the menu."""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
from importlib import resources
from pathlib import Path

from . import i18n, setup
from .files import write_file
from .i18n import t


def open_window(link: str, check: bool = False) -> subprocess.Popen | None:
    """The interface in its own window, or None where PySide6 or a screen is missing."""
    start = json.dumps({"link": link, "settings": str(i18n.config_file().with_name("window.ini")), "check": check})
    # Distributions package PySide6 for their own Python, which a virtual environment does not see.
    pythons = [sys.executable, *(p for p in ("/usr/bin/python3",) if Path(p).exists())]
    for python in dict.fromkeys(pythons):
        try:
            window = subprocess.Popen([python, "-I", str(Path(__file__).with_name("window.py"))], text=True,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      creationflags=setup.NO_CONSOLE)
        except OSError:
            continue
        try:
            window.stdin.write(start + "\n")  # not an argument: other users can see those
            window.stdin.flush()
            if window.stdout.readline() == "ready\n":
                return window
        except OSError:  # it has already ended
            pass
        close_window(window)
    return None


def window_works() -> bool:
    window = open_window("", check=True)
    if window:
        close_window(window)
    return bool(window)


def close_window(window: subprocess.Popen) -> None:
    with contextlib.suppress(OSError):
        window.stdin.close()  # asks it to end
    try:
        window.wait(5)
    except subprocess.TimeoutExpired:
        window.kill()
        window.wait()
    window.stdout.close()


def install_shortcut(base: Path) -> Path:
    """An entry in the applications menu (Linux desktops)."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    icon = data / "icons/hicolor/scalable/apps/osintpeek.svg"
    write_file(icon, resources.files("osintpeek").joinpath("webui", "icon.svg").read_bytes(), private=False)
    path = data / "applications/osintpeek.desktop"
    # Exec has its own quoting rules; inside double quotes these need a backslash.

    def quoted(path: str | Path) -> str:
        return re.sub(r'(["`$\\])', r"\\\1", str(path)).replace("%", "%%")

    own = setup.installed_folder()  # its `start` repairs the program when the system's Python has changed
    command = f'sh "{quoted(own / "start")}"' if own else f'"{quoted(sys.executable)}" -m osintpeek ui'
    # The entry of the time when the program was called usertrace would show it twice.
    old = path.with_name("usertrace.desktop")
    if old.is_file() and re.search(r"^Exec=.*(-m usertrace ui|usertrace-app/start)", old.read_text("utf-8"), re.M):
        old.unlink()
        (icon.parent / "usertrace.svg").unlink(missing_ok=True)
    return write_file(path, f'[Desktop Entry]\nType=Application\nName=OsintPeek\nComment={t("Graph interface")}\n'
                      f'Exec={command}\nPath={base}\nIcon=osintpeek\n'
                      "Terminal=false\nCategories=Network;Utility;\n", private=False)
