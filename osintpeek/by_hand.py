"""Lets a person complete the check that a site asks for, and goes on with the page behind it.

Nothing is solved or disguised here. The page opens in an ordinary window, which appears only
while the site is asking for something, and somebody at the computer answers.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import i18n, setup
from .browser import BrowserUnavailable
from .i18n import t
from .models import Response
from .net import FetchError, first
from .sites import Site
from .verifier import is_challenge

log = logging.getLogger("osintpeek")
PATIENCE = 180  # seconds for one check, then the site is left out
ANSWER = 20     # seconds until a window that says nothing counts as broken
LOADING = 30    # seconds for a page that asks for nothing
SETTLE = 2      # a page often draws its check only after it has loaded


class HandFetcher:
    def __init__(self, *, proxies: list[str] = (), patience: float = PATIENCE):
        self._proxy, self._patience = first(list(proxies)), patience
        self._window: subprocess.Popen | None = None
        self._turn = asyncio.Lock()
        self._skipped: set[str] = set()
        self._stopped = False

    async def __aenter__(self) -> HandFetcher:
        parts = urlsplit(self._proxy or "")
        if parts.scheme.startswith("socks") and parts.username:
            raise BrowserUnavailable(t("The window does not support SOCKS5 proxies with a password."))
        start = json.dumps({"proxy": self._proxy or "", "right_to_left": i18n.language() == "ar",
                            "skip": t("Skip this site"), "stop": t("Stop checking by hand")})
        self._window = await asyncio.to_thread(_open, start)
        if not self._window:
            raise BrowserUnavailable(t("the program window (PySide6) does not work on this computer"))
        return self

    async def __aexit__(self, *_exc) -> None:
        with contextlib.suppress(OSError):
            self._window.stdin.close()  # asks it to end
        try:
            await asyncio.to_thread(self._window.wait, 5)
        except subprocess.TimeoutExpired:
            self._window.kill()
            self._window.wait()
        self._window.stdout.close()

    def _ask(self, order: dict) -> dict:
        try:
            self._window.stdin.write(json.dumps(order) + "\n")
            self._window.stdin.flush()
            return json.loads(self._window.stdout.readline())
        except (OSError, ValueError):  # the window has ended
            return {"stopped": True}

    async def _tell(self, order: dict) -> dict:
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._ask, order), ANSWER)
        except asyncio.TimeoutError:  # its page has crashed; the search must not wait for ever
            log.debug("the window does not answer")
            self._window.kill()
            return {"stopped": True}

    async def fetch(self, site: Site, username: str) -> Response:
        async with self._turn:  # one page at a time: there is one person
            return await self._page(site, site.request_url(username))

    async def _page(self, site: Site, url: str) -> Response:
        if self._stopped or site.host in self._skipped:
            raise FetchError("skipped_by_hand")
        message = f"{site.name}: " + t("Complete the check on this page. The search then goes on by itself.")
        started, calm, asked = time.monotonic(), None, False
        answer = await self._tell({"open": url, "site": site.host})
        while not answer.get("stopped"):
            if answer.get("skipped"):
                self._skipped.add(site.host)
                raise FetchError("skipped_by_hand")
            if answer.get("failed"):
                raise FetchError("connection_failed")
            now = time.monotonic()
            response = Response(answer.get("status") or 200, answer.get("url") or url, url, answer.get("html", ""))
            waiting = bool(answer.get("ready")) and is_challenge(response)
            if answer.get("ready") and not waiting:
                calm = calm or now
                if now - calm >= SETTLE:
                    if asked:
                        await self._tell({"hide": True})
                    return response
            else:
                calm = None
            if now - started > (self._patience if asked else LOADING):
                self._skipped.add(site.host)
                await self._tell({"hide": True})
                raise FetchError("not_completed_by_hand" if asked else "timeout")
            show = waiting and not asked and now - started > 2 * SETTLE  # some checks pass without anybody
            if show:
                asked, started = True, now
                log.debug("%s: waiting for a person", site.name)
            await asyncio.sleep(0.5)
            answer = await self._tell({"show": message} if show else {})
        self._stopped = True
        raise FetchError("skipped_by_hand")


def _open(start: str) -> subprocess.Popen | None:
    # As for the program window: PySide6 may be installed for the system's Python only.
    for python in dict.fromkeys([sys.executable, *(p for p in ("/usr/bin/python3",) if Path(p).exists())]):
        try:
            window = subprocess.Popen([python, "-I", str(Path(__file__).with_name("hand_window.py"))], text=True,
                                      encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, creationflags=setup.NO_CONSOLE)
        except OSError:
            continue
        with contextlib.suppress(OSError):
            window.stdin.write(start + "\n")
            window.stdin.flush()
            if window.stdout.readline() == "ready\n":
                return window
        window.kill()
        window.wait()
        window.stdin.close()
        window.stdout.close()
    return None
