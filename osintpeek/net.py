"""HTTP layer: browser-like headers, proxy rotation, backoff, per-host limits."""

from __future__ import annotations

import asyncio
import logging
import random
import re
import socket
import ssl
import time
from collections import OrderedDict, defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from h2.exceptions import H2Error

from .i18n import t
from .models import Response
from .sites import Site, network_of

log = logging.getLogger("osintpeek")

RETRY_STATUS = {429, 502, 503, 504}
_LONE_SURROGATE = re.compile(r"(?<!\\)\\u(?:d[89ab][0-9a-f]{2}(?!\\ud[c-f][0-9a-f]{2})"
                             r"|(?<!\\ud[89ab][0-9a-f]{2}\\u)d[c-f][0-9a-f]{2})", re.I)
MAX_BODY = 2_000_000
GATEWAY_TIMEOUT = 60       # seconds; Tor and I2P are slow
MAX_SESSIONS = 200         # open at once; idle ones are closed first
REQUESTS_PER_SESSION = 100  # then a site gets a new connection and an empty cookie jar
_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
_CH = '"Chromium";v="{0}", "Google Chrome";v="{0}", "Not_A Brand";v="99"'
_CHROME = "Mozilla/5.0 ({0}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{1}.0.0.0 Safari/537.36"

# Whole profiles, not loose values: a Chrome UA with Firefox headers looks odder
# than any fixed UA would.
PROFILES = [
    {"User-Agent": _CHROME.format("Windows NT 10.0; Win64; x64", 142),
     "sec-ch-ua": _CH.format(142), "sec-ch-ua-mobile": "?0", "sec-ch-ua-platform": '"Windows"'},
    {"User-Agent": _CHROME.format("Macintosh; Intel Mac OS X 10_15_7", 141),
     "sec-ch-ua": _CH.format(141), "sec-ch-ua-mobile": "?0", "sec-ch-ua-platform": '"macOS"'},
    {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:145.0) Gecko/20100101 Firefox/145.0"},
    {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:144.0) Gecko/20100101 Firefox/144.0"},
    {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
                   "(KHTML, like Gecko) Version/18.5 Safari/605.1.15"},
]
# English first in all of them, because text markers in the database are English.
LANGUAGES = ["en-US,en;q=0.9", "en-GB,en;q=0.9,en-US;q=0.8", "en-US,en;q=0.8,fr;q=0.5"]


class FetchError(Exception):
    """No usable HTTP response could be obtained."""


class ProxyError(ValueError):
    """The proxy configuration is unusable."""


# Every system words its network errors differently. These codes are the same everywhere, so reports
# can be compared; --debug shows the original message.
_NO_HOST = {getattr(socket, n) for n in ("EAI_NONAME", "EAI_NODATA") if hasattr(socket, n)} | {11001, 11004}
_FINAL = {"no_such_host", "bad_certificate", "bad_address"}  # asking again cannot help


def _causes(exc: BaseException | None):
    seen: set[int] = set()
    todo = [exc]
    while todo:
        exc = todo.pop()
        if exc is not None and id(exc) not in seen:
            seen.add(id(exc))
            yield exc
            todo += [exc.__cause__, exc.__context__, *getattr(exc, "exceptions", ())]


def find_gateway(network: str, address: str = "") -> str:
    """The proxy that leads into Tor or I2P. "" if it does not run.

    The Tor service and the Tor Browser use different ports."""
    usual = {"tor": ["socks5://127.0.0.1:9050", "socks5://127.0.0.1:9150"], "i2p": ["http://127.0.0.1:4444"]}
    if address and "://" not in address and network == "tor":
        address = "socks5://" + address  # Tor speaks nothing else at its usual port
    for proxy in [check_proxy(address)] if address else usual[network]:
        parts = urlsplit(proxy)
        port = parts.port or (1080 if parts.scheme.startswith("socks") else 80)
        try:
            socket.create_connection((parts.hostname, port), timeout=5).close()
            return proxy
        except OSError:
            continue
    return ""


async def _stay_out(request: httpx.Request) -> None:
    """The name of a hidden service must never reach the ordinary DNS, not even through a redirect."""
    if network := network_of(request.url.host):
        raise httpx.UnsupportedProtocol(f"needs_{network}")


def describe(exc: BaseException, proxy: str | None = None) -> str:
    """The reason of a failed request, as a code that i18n.reason() puts into words."""
    causes = list(_causes(exc))

    def has(*kinds: type) -> bool:
        return any(isinstance(c, kinds) for c in causes)

    if has(httpx.TimeoutException, asyncio.TimeoutError, TimeoutError):
        return "timeout"
    if has(ssl.SSLCertVerificationError):
        return "bad_certificate"
    if has(ssl.SSLError):
        return "tls_failed"
    if has(httpx.ProxyError) or proxy and has(httpx.ConnectError):
        return "proxy_failed"
    if has(socket.gaierror):
        return "no_such_host" if any(isinstance(c, socket.gaierror) and c.errno in _NO_HOST for c in causes) \
            else "dns_failed"
    if has(httpx.TooManyRedirects):
        return "too_many_redirects"
    if has(httpx.InvalidURL, httpx.UnsupportedProtocol):
        return "bad_address"
    if has(ConnectionRefusedError):
        return "connection_refused"
    if has(httpx.ConnectError):
        return "connection_failed"
    return "connection_lost" if has(httpx.TransportError, H2Error, OSError) else "bad_answer"


def random_headers() -> dict[str, str]:
    return {
        "Accept": _ACCEPT,
        "Accept-Language": random.choice(LANGUAGES),
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        **random.choice(PROFILES),
    }


def check_proxy(url: str) -> str:
    url = url.strip()
    if "://" not in url:
        url = "http://" + url
    try:
        parts = urlsplit(url)
        _ = parts.port  # raises for "host:abc"
    except ValueError as exc:
        raise ProxyError(t("unsupported proxy: {proxy}", proxy=redact(url))) from exc
    host = parts.hostname or ""
    plain = parts.port or "." in host or ":" in host or host == "localhost"  # any word is a valid host name
    if parts.scheme not in ("http", "https", "socks5", "socks5h") or not plain or re.search(r"\s", url):
        raise ProxyError(t("unsupported proxy: {proxy}", proxy=redact(url)))
    return url


def proxy_answers(url: str, timeout: float = 6) -> bool:
    """Whether anything listens at the address. What it can do shows only with a request."""
    parts = urlsplit(url)
    port = parts.port or {"http": 80, "https": 443}.get(parts.scheme, 1080)
    try:
        with socket.create_connection((parts.hostname, port), timeout):
            return True
    except (OSError, UnicodeError):
        return False


def load_proxies(path: Path) -> list[str]:
    try:
        lines = [ln.strip() for ln in Path(path).read_text(encoding="utf-8").splitlines()]
    except OSError as exc:
        raise ProxyError(t("cannot read the proxy file: {path}", path=path)) from exc
    proxies = [check_proxy(ln) for ln in lines if ln and not ln.startswith("#")]
    if not proxies:
        raise ProxyError(t("no proxies in {path}", path=path))
    return proxies


def first(proxies: list[str]) -> str | None:
    """For the few requests that need no rotation."""
    return proxies[0] if proxies else None


def _via(proxy: str | None) -> str:
    return f" via {redact(proxy)}" if proxy else ""


def redact(url: str) -> str:
    """Drop credentials so they never reach logs."""
    scheme, sep, rest = url.partition("://")
    return f"{scheme}{sep}{rest.rpartition('@')[2]}"


class ProxyPool:
    """Round-robin rotation that rests a proxy after repeated failures."""

    def __init__(self, proxies: list[str], max_failures: int = 3, rest: float = 60):
        self._proxies = list(proxies)
        self._failures: dict[str, int] = defaultdict(int)
        self._resting: dict[str, float] = {}
        self._max_failures, self._rest, self._next = max_failures, rest, 0

    @property
    def used(self) -> bool:
        return bool(self._proxies)

    def pick(self) -> str | None:
        """None means "no proxies configured". Never falls back to a direct
        connection when all proxies are down: that would expose the user's IP."""
        if not self._proxies:
            return None
        now = time.monotonic()
        for _ in self._proxies:
            proxy = self._proxies[self._next % len(self._proxies)]
            self._next += 1
            if self._resting.get(proxy, 0) <= now:
                return proxy
        raise FetchError("all_proxies_failing")

    def report(self, proxy: str | None, ok: bool) -> None:
        if proxy is None:
            return
        if ok:
            self._failures[proxy] = 0
            return
        self._failures[proxy] += 1
        if self._failures[proxy] >= self._max_failures:
            log.debug("resting proxy %s", redact(proxy))
            self._failures[proxy] = 0
            self._resting[proxy] = time.monotonic() + self._rest


def backoff_delay(attempt: int, base: float = 1.0, cap: float = 20.0) -> float:
    """Exponential backoff with equal jitter: between half and all of base*2^n."""
    ceiling = min(cap, base * 2**attempt)
    return random.uniform(ceiling / 2, ceiling)


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError):
        return None


class HostGate:
    """Pace of one host. Hosts never wait for each other: a site that answers
    429 slows down only itself."""

    def __init__(self, per_host: int = 1, interval: float = 0.0, backoff_base: float = 1.0):
        self.slots = asyncio.Semaphore(per_host)
        self._interval, self._base = interval, backoff_base
        self._next = 0.0     # earliest time of the next request
        self._strikes = 0    # refusals not yet made up for by good answers

    async def wait(self) -> None:
        while (delay := self._next - time.monotonic()) > 0:
            await asyncio.sleep(delay)
        self._next = time.monotonic() + self._interval

    def penalise(self, asked: float | None = None) -> None:
        delay = backoff_delay(self._strikes, self._base)
        if asked is not None:
            delay = max(asked + random.uniform(0, self._base), delay)
        self._strikes += 1
        self._next = max(self._next, time.monotonic() + delay)

    def reward(self) -> None:
        self._strikes = max(0, self._strikes - 1)


@dataclass
class _Session:
    client: httpx.AsyncClient
    uses: int = 0
    active: int = 0
    retired: bool = False


class HttpFetcher:
    def __init__(
        self,
        *,
        proxies: list[str] = (),
        gateways: dict[str, str] | None = None,
        timeout: float = 15,
        retries: int = 2,
        per_host: int = 2,
        concurrency: int = 50,
        interval: float = 0.0,
        max_wait: float = 30,
        backoff_base: float = 1.0,
        http2: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._pool, self._gateways = ProxyPool(list(proxies)), gateways or {}
        self._timeout, self._retries, self._max_wait = timeout, retries, max_wait
        self._backoff_base, self._transport = backoff_base, transport
        self._http2 = http2
        # Every site has its own connections and cookies, so none of them sees what
        # another one set. Loading the certificates is slow, hence one shared context.
        self._sessions: OrderedDict[tuple[str, str | None], _Session] = OrderedDict()
        self._tls = None if transport else httpx.create_ssl_context()
        self._gates = defaultdict(lambda: HostGate(per_host, interval, backoff_base))
        # Held only while a request is running, never while waiting for a host.
        self._slots = asyncio.Semaphore(concurrency)

    @property
    def proxied(self) -> bool:
        return self._pool.used

    @asynccontextmanager
    async def _session(self, host: str, proxy: str | None) -> AsyncIterator[httpx.AsyncClient]:
        key, inside = (host, proxy), proxy in self._gateways.values()
        session = self._sessions.get(key)
        if session and session.uses >= REQUESTS_PER_SESSION:
            session.retired = True
            if not session.active:
                await session.client.aclose()
            session = None
        if session is None:
            options = {"transport": self._transport} if self._transport else \
                {"http2": self._http2, "verify": self._tls}
            session = _Session(httpx.AsyncClient(
                proxy=proxy, timeout=max(self._timeout, GATEWAY_TIMEOUT) if inside else self._timeout,
                max_redirects=8, event_hooks={"request": [] if inside else [_stay_out]}, **options))
            self._sessions[key] = session
        self._sessions.move_to_end(key)
        session.uses += 1
        session.active += 1
        try:
            yield session.client
        finally:
            session.active -= 1
            if session.retired and not session.active:
                await session.client.aclose()
            if len(self._sessions) > MAX_SESSIONS:
                idle = next((k for k, s in self._sessions.items() if not s.active), None)
                if idle:
                    await self._sessions.pop(idle).client.aclose()

    async def aclose(self) -> None:
        """Closes all of them, also when closing one of them fails."""
        sessions, self._sessions = list(self._sessions.values()), OrderedDict()
        await asyncio.gather(*(s.client.aclose() for s in sessions), return_exceptions=True)

    async def fetch(self, site: Site, username: str) -> Response:
        gate, gateway = self._gates[site.host], self._gateways.get(site.network)
        if site.network and not gateway:
            raise FetchError(f"needs_{site.network}")
        limit = max(self._timeout, GATEWAY_TIMEOUT) if gateway else self._timeout * 2
        async with gate.slots:
            for attempt in range(self._retries + 1):
                await gate.wait()
                last = attempt == self._retries
                proxy = gateway or self._pool.pick()
                started = time.monotonic()
                try:
                    # wait_for bounds servers that trickle bytes forever.
                    async with self._slots:
                        response = await asyncio.wait_for(
                            self._once(site, username, proxy), limit)
                except (httpx.HTTPError, httpx.InvalidURL, asyncio.TimeoutError, ValueError,
                        H2Error) as exc:
                    self._pool.report(proxy, ok=False)
                    why = describe(exc, proxy)
                    if gateway and isinstance(exc, httpx.ProxyError):
                        why = "connection_failed"  # the gateway works, the site behind it does not
                    log.debug("%s: attempt %d of %d failed after %.1f s%s: %s (%r)", site.name, attempt + 1,
                              self._retries + 1, time.monotonic() - started, _via(proxy), why, exc)
                    if last or why in _FINAL and not proxy:
                        raise FetchError(why) from exc
                    await asyncio.sleep(backoff_delay(attempt, self._backoff_base))
                    continue
                self._pool.report(proxy, ok=True)
                log.debug("%s: HTTP %d in %.1f s%s %s", site.name, response.status,
                          time.monotonic() - started, _via(proxy), response.url)
                expected = response.status in site.present_status + site.absent_status
                challenged = "cf-mitigated" in response.headers  # retrying cannot help
                if response.status not in RETRY_STATUS or expected or challenged:
                    gate.reward()
                    return response
                asked = parse_retry_after(response.headers.get("retry-after"))
                if asked is not None and asked > self._max_wait:
                    return response
                gate.penalise(asked)
                if last:
                    return response
        raise AssertionError("unreachable")

    async def _once(self, site: Site, username: str, proxy: str | None) -> Response:
        url = site.request_url(username)
        body = site.request_body(username)
        headers = random_headers()
        if body is not None:
            is_json = body.lstrip()[:1] in ("{", "[")
            headers["Content-Type"] = (
                "application/json" if is_json else "application/x-www-form-urlencoded")
        lowered = {k.lower() for k in site.headers}
        headers = {k: v for k, v in headers.items() if k.lower() not in lowered} | site.headers
        async with self._session(site.host, proxy) as client, client.stream(
            site.method, url, headers=headers, content=body,
            follow_redirects=site.follow_redirects,
        ) as r:
            chunks, size = [], 0
            async for chunk in r.aiter_bytes():
                chunks.append(chunk)
                size += len(chunk)
                if size >= MAX_BODY:
                    break
            try:
                text = b"".join(chunks).decode(r.charset_encoding or "utf-8", "replace")
            except LookupError:  # the server named an unknown charset
                text = b"".join(chunks).decode("utf-8", "replace")
            # Half of a character pair, which JSON can spell out, could not be written to any file.
            text = _LONE_SURROGATE.sub(r"\\ufffd", text)
            return Response(r.status_code, str(r.url), url, text,
                            {k.lower(): v for k, v in r.headers.items()})
