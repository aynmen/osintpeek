"""What osintpeek can add to itself, and whether it was installed by the installer of packaging/."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

from .i18n import language, t

PARTS = ("pictures", "browser")
WINDOWS = sys.platform == "win32"
NO_CONSOLE = subprocess.CREATE_NO_WINDOW if WINDOWS else 0  # else a black window would open with every program
UNINSTALLER = "uninstall.exe" if WINDOWS else "osintpeek-linux.run"


def use_own_browser() -> None:
    """The Windows installer brings Chromium along, next to its Python."""
    folder = Path(sys.prefix).parent / "browsers"
    if WINDOWS and folder.is_dir():
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(folder))


def installed_folder() -> Path | None:
    """The folder that the installer made, if this program runs from there."""
    folder = Path(sys.prefix).parent
    return folder if (folder / ".osintpeek-app").is_file() and (folder / UNINSTALLER).is_file() else None


def browser_works() -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    try:
        with sync_playwright() as p:
            p.chromium.launch(headless=True).close()
    except Exception:  # Playwright's own program may be unable to start at all
        return False
    return True


def pictures_work() -> bool:
    return bool(importlib.util.find_spec("PIL"))


def cmd_setup(args) -> int:
    pip = [sys.executable, "-m", "pip", "--disable-pip-version-check", "install", "--upgrade"]
    steps = {"pictures": [[*pip, "Pillow>=10,<14"]],
             "browser": [[*pip, "playwright>=1.49,<2"],
                         [sys.executable, "-m", "playwright", "install", "--only-shell", "chromium"]]}
    for part in args.parts or PARTS:
        for step in steps[part]:
            if code := subprocess.run(step).returncode:
                return code
    if "browser" in (args.parts or PARTS) and not browser_works():
        print(t("The browser was downloaded but does not start. This system lacks some of its libraries."))
        return 1
    return 0


def remove() -> None:
    """Starts the installer, in the language of the page, which has asked already. It outlives this program."""
    if WINDOWS:
        # It needs no administrator. `/sure` skips its question and waits until this program has ended.
        subprocess.Popen([str(installed_folder() / UNINSTALLER), "/sure"], cwd=Path.home(), close_fds=True)
        return
    subprocess.Popen(["sh", str(installed_folder() / UNINSTALLER), "--uninstall", "--gui",
                      "--sure", "--lang", language()],
                     cwd=Path.home(), start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
