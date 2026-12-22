"""A desktop notification, where the system offers one."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from .setup import NO_CONSOLE

PROGRAM = "notify-send"


def notify(title: str, text: str) -> bool:
    if sys.platform == "win32":
        return _windows(title[:100], text[:300])
    program = shutil.which(PROGRAM)
    if not program:
        return False
    try:
        # "--" and the escaping matter: the text quotes strangers' pages.
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return subprocess.run([program, "--app-name=OsintPeek", "--", title[:100], text[:300]], timeout=5,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# Windows shows a message only for a program that it knows: the installer makes this one known, and
# without it PowerShell has to do. The texts quote strangers' pages, so they are handed over as
# variables and never become part of the script.
_TOAST = """
$t = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$x = $t::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$n = $x.GetElementsByTagName('text')
[void]$n.Item(0).AppendChild($x.CreateTextNode($env:OSINTPEEK_TITLE))
[void]$n.Item(1).AppendChild($x.CreateTextNode($env:OSINTPEEK_TEXT))
$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'
if (Test-Path HKCU:\\Software\\Classes\\AppUserModelId\\osintpeek) { $id = 'osintpeek' }
$t::CreateToastNotifier($id).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


def _windows(title: str, text: str) -> bool:
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        return subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", _TOAST], timeout=20,
                              env={**os.environ, "OSINTPEEK_TITLE": title, "OSINTPEEK_TEXT": text},
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=NO_CONSOLE).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
