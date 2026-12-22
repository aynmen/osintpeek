"""Optional headless browser, used only for sites that plain HTTP cannot read.

It renders JavaScript. It does not solve CAPTCHAs or disguise itself; a page
that still shows a challenge stays marked for a manual check.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .files import make_private
from .i18n import t
from .models import Response
from .net import FetchError, ProxyPool
from .sites import Site

log = logging.getLogger("osintpeek")
INSTALL = "pip install 'osintpeek[browser]' && playwright install chromium"


class BrowserUnavailable(RuntimeError):
    pass


class BrowserFetcher:
    def __init__(self, *, proxies: list[str] = (), timeout: float = 30, concurrency: int = 2,
                 settle: float = 2.5):
        self._pool = ProxyPool(list(proxies))
        self._timeout, self._settle = timeout * 1000, settle * 1000
        self._slots = asyncio.Semaphore(concurrency)
        self._playwright = self._browser = None

    async def __aenter__(self) -> BrowserFetcher:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise BrowserUnavailable(
                t("Playwright is not installed. Run: {command}", command=INSTALL)) from exc
        self._playwright = await async_playwright().start()
        try:
            self._browser = await self._playwright.chromium.launch(headless=True)
        except Exception as exc:
            await self._playwright.stop()
            raise BrowserUnavailable(
                t("Chromium is not installed. Run: {command}", command="playwright install chromium")) from exc
        return self

    async def __aexit__(self, *_exc) -> None:
        await self._browser.close()
        await self._playwright.stop()

    async def fetch(self, site: Site, username: str) -> Response:
        if site.method != "GET":
            raise FetchError("the browser only supports GET sites")
        from playwright.async_api import Error

        url = site.request_url(username)
        proxy = self._pool.pick()
        options: dict = {"locale": "en-US"}
        if proxy:
            options["proxy"] = _playwright_proxy(proxy)
        async with self._slots:
            context = None
            try:
                # A fresh context per page: no cookies shared between sites.
                context = await self._browser.new_context(**options)
                page = await context.new_page()
                reply = await page.goto(url, wait_until="domcontentloaded", timeout=self._timeout)
                await page.wait_for_timeout(self._settle)
                response = Response(reply.status if reply else 200, page.url, url,
                                    await page.content(), dict(reply.headers) if reply else {})
            except Error as exc:
                self._pool.report(proxy, ok=False)
                raise FetchError(f"browser: {exc.message.splitlines()[0]}") from exc
            finally:
                if context:
                    await context.close()
        self._pool.report(proxy, ok=True)
        return response


async def take_screenshots(targets: list[tuple[str, str]], directory: Path, allowed, *,
                           proxies: list[str] = (), on_done=lambda: None) -> list[Path]:
    """Save a small picture of each (name, URL). A page that leads to a host for
    which `allowed(host)` is false is left before it loads."""
    from playwright.async_api import Error

    from .photos import public_host

    try:
        for proxy in proxies:
            _playwright_proxy(proxy)
    except FetchError as exc:  # known before the first page, and the same for all of them
        raise BrowserUnavailable(str(exc)) from exc

    saved = []
    async with BrowserFetcher(proxies=proxies) as browser:
        async def one(name: str, url: str) -> None:
            options: dict = {"viewport": {"width": 1024, "height": 640}, "ignore_https_errors": True}
            proxy = browser._pool.pick()
            if proxy:
                options["proxy"] = _playwright_proxy(proxy)
            async with browser._slots:
                context = await browser._browser.new_context(**options)

                async def guard(route) -> None:
                    request = route.request
                    host = urlsplit(request.url).hostname or ""
                    # Pages may load parts from other sites, but not from this network.
                    if not allowed(host) and (request.is_navigation_request() or not public_host(host)):
                        await route.abort()
                    else:
                        await route.continue_()

                try:
                    page = await context.new_page()
                    await page.route("**/*", guard)
                    await page.goto(url, wait_until="domcontentloaded", timeout=20_000)
                    await page.wait_for_timeout(1500)
                    if allowed(urlsplit(page.url).hostname or ""):
                        directory.mkdir(parents=True, exist_ok=True)
                        make_private(directory)
                        stem = re.sub(r"[^\w.\-]+", "_", name).strip("._")[:120]
                        path = directory / f"{stem}.png"
                        await page.screenshot(path=path)
                        make_private(path)
                        saved.append(path)
                except Error as exc:
                    log.debug("%s: no screenshot: %s", name, exc.message.splitlines()[0])
                finally:
                    await context.close()
                    on_done()

        await asyncio.gather(*(one(*target) for target in targets))
    return sorted(saved)


def _playwright_proxy(url: str) -> dict[str, str]:
    parts = urlsplit(url)
    if parts.scheme.startswith("socks") and parts.username:
        raise FetchError("Chromium does not support SOCKS5 proxies with a password")
    scheme = "socks5" if parts.scheme.startswith("socks") else parts.scheme
    proxy = {"server": f"{scheme}://{parts.netloc.rpartition('@')[2]}"}
    if parts.username:
        proxy |= {"username": unquote(parts.username), "password": unquote(parts.password or "")}
    return proxy
