"""One interface for every outside data source, so that each can be switched off.

To add a source, subclass BaseProvider and add an instance to `PACKAGES`,
`REGISTRATION` or `NETWORK`; subdomain sources are listed in domains.py,
name-search sources in people.py, posts and registers in open_records.py. All of
them ask public, documented or openly readable pages, without an account.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from abc import ABC, abstractmethod
from urllib.parse import quote

import httpx

from . import i18n
from .net import parse_retry_after
from .verifier import used_up

log = logging.getLogger("osintpeek")
SOURCE_DEADLINE = 45.0  # seconds for one source, all attempts together
RETRY_DELAY = 2.0


class BaseProvider(ABC):
    name: str
    kind: str  # "packages", "registration", "network", "subdomains" or "name search"

    @abstractmethod
    async def query(self, client: httpx.AsyncClient, target: str):
        """Ask about one target. Raise httpx or value errors freely; `ask` handles them."""


async def ask(client: httpx.AsyncClient, target: str, query, deadline: float | None = None):
    """The answer, or a string that says why there is none. Overloaded sources
    usually recover within seconds, so they are asked again, ever more slowly."""
    deadline = SOURCE_DEADLINE if deadline is None else min(deadline, SOURCE_DEADLINE)
    end = time.monotonic() + deadline
    delay, why = RETRY_DELAY, "timeout"
    while (left := end - time.monotonic()) > 0:
        try:
            return await asyncio.wait_for(query(client, target), left)
        except (httpx.TimeoutException, asyncio.TimeoutError):
            why = "timeout"
        except httpx.HTTPStatusError as exc:
            why = "limit reached" if exc.response.status_code in (403, 429) and used_up(exc.response.headers) \
                else f"HTTP {exc.response.status_code}"
            asked = parse_retry_after(exc.response.headers.get("retry-after")) or 0
            if exc.response.status_code < 500 and exc.response.status_code != 429 or asked > deadline:
                return why  # asking again would not help
            delay = max(delay, asked)
        except httpx.HTTPError:
            why = "no connection"
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            log.debug("unexpected answer: %r", exc)
            return "unexpected answer"
        pause = delay * random.uniform(1, 1.5)
        if time.monotonic() + pause >= end:
            break
        await asyncio.sleep(pause)
        delay *= 2
    return why


async def _json(client: httpx.AsyncClient, url: str, **params):
    reply = await client.get(url, params=params or None, follow_redirects=True)
    reply.raise_for_status()
    return reply.json()


# Software packages published under a username. The indexes also return e-mail
# addresses of maintainers; those are never read.

class _Packages(BaseProvider):
    kind = "packages"


class Npm(_Packages):
    name = "npm"

    async def query(self, client, target):
        data = await _json(client, "https://registry.npmjs.org/-/v1/search",
                           text=f"maintainer:{target}", size=50)
        return [(o["package"]["name"], f"https://www.npmjs.com/package/{o['package']['name']}")
                for o in data["objects"]
                if any(m.get("username", "").lower() == target.lower()
                       for m in o["package"].get("maintainers", []))]


class PyPI(_Packages):
    name = "PyPI"

    async def query(self, client, target):
        reply = await client.get(f"https://pypi.org/user/{quote(target, safe='')}/", follow_redirects=True)
        if reply.status_code == 404:
            return []
        reply.raise_for_status()
        if "Profile of" not in reply.text:
            raise ValueError("not a profile page")
        names = re.findall(r'<a class="package-snippet" href="/project/([^/"]+)/"', reply.text)
        return [(n, f"https://pypi.org/project/{n}/") for n in names]


class RubyGems(_Packages):
    name = "RubyGems"

    async def query(self, client, target):
        reply = await client.get(f"https://rubygems.org/api/v1/owners/{quote(target, safe='')}/gems.json")
        if reply.status_code == 404:
            return []
        reply.raise_for_status()
        return [(g["name"], f"https://rubygems.org/gems/{g['name']}") for g in reply.json()]


class Crates(_Packages):
    name = "crates.io"

    async def query(self, client, target):
        reply = await client.get(f"https://crates.io/api/v1/users/{quote(target, safe='')}")
        if reply.status_code == 404:
            return []
        reply.raise_for_status()
        data = await _json(client, "https://crates.io/api/v1/crates",
                           user_id=reply.json()["user"]["id"], per_page=50, sort="downloads")
        return [(c["name"], f"https://crates.io/crates/{c['name']}") for c in data["crates"]]


class GitHubRepositories(_Packages):
    name = "GitHub repositories"

    async def query(self, client, target):
        reply = await client.get(f"https://api.github.com/users/{quote(target, safe='')}/repos",
                                 params={"per_page": 100, "type": "owner", "sort": "pushed"})
        if reply.status_code == 404:
            return []
        reply.raise_for_status()
        own = [r for r in reply.json() if not r["fork"]]
        return [(r["full_name"], r["html_url"]) for r in sorted(own, key=lambda r: -r["stargazers_count"])]


class GitLabProjects(_Packages):
    name = "GitLab projects"

    async def query(self, client, target):
        reply = await client.get(f"https://gitlab.com/api/v4/users/{quote(target, safe='')}/projects",
                                 params={"per_page": 50, "simple": "true"})
        if reply.status_code == 404:
            return []
        reply.raise_for_status()
        return [(p["path_with_namespace"], p["web_url"]) for p in reply.json()]


# Domains

class Rdap(BaseProvider):
    """Domain registration (the successor of WHOIS). Contact details are not kept."""

    name, kind = "RDAP", "registration"

    async def query(self, client, target):
        name = target
        while True:
            try:
                data = await _json(client, f"https://rdap.org/domain/{name}")
                break
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (400, 404):
                    raise
                if name.count(".") < 2:
                    return {}  # not registered, or its registry does not tell
                name = name.partition(".")[2]  # only the domain above a host is registered
        dates = {e.get("eventAction"): (e.get("eventDate") or "")[:10] for e in data.get("events", [])}
        registrar = next((v[3] for entity in data.get("entities", []) if "registrar" in entity.get("roles", [])
                          for v in entity.get("vcardArray", [None, []])[1] if v[0] == "fn"), "")
        out = {"registered domain": name if name != target else "", "registrar": registrar,
               "registered": dates.get("registration", ""),
               "expires": dates.get("expiration", ""), "updated": dates.get("last changed", ""),
               "name servers": ", ".join(sorted(n["ldhName"].lower().rstrip(".")
                                                for n in data.get("nameservers", []) if n.get("ldhName")))}
        return {k: v for k, v in out.items() if v}


class RipeStat(BaseProvider):
    """The network (autonomous system) that announces an IP address."""

    name, kind = "RIPEstat", "network"

    async def query(self, client, target):
        data = await _json(client, "https://stat.ripe.net/data/network-info/data.json", resource=target)
        numbers = data["data"]["asns"]
        if not numbers:
            return ""
        about = await _json(client, "https://stat.ripe.net/data/as-overview/data.json", resource=numbers[0])
        return f"AS{numbers[0]} {about['data'].get('holder') or ''}".strip()


class ProfileArchive(BaseProvider):
    """When the Internet Archive first and last saved a public page. For accounts
    this shows how old they are at least. Pages of missing accounts are not looked up."""

    name, kind = "Internet Archive (profiles)", "archive"

    async def query(self, client, target):
        async def stamp(limit: int) -> str:
            reply = await client.get("https://web.archive.org/cdx/search/cdx", params={
                "url": target, "limit": limit, "fl": "timestamp", "filter": "statuscode:200"})
            reply.raise_for_status()
            digits = reply.text.strip()
            return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}" if re.fullmatch(r"\d{14}", digits) else ""

        first = await stamp(1)
        return (first, await stamp(-1)) if first else ("", "")


PACKAGES = [Npm(), PyPI(), RubyGems(), Crates(), GitHubRepositories(), GitLabProjects()]
REGISTRATION, NETWORK, ARCHIVE = Rdap(), RipeStat(), ProfileArchive()


def catalogue() -> dict[str, str]:
    """Every source that can be switched off, with its kind."""
    from .domains import SOURCES
    from .open_records import FEEDS, LEAKS, REGISTERS
    from .owner import OWNER_SOURCES
    from .people import PROVIDERS
    from .picture_search import ENGINE

    return {**dict.fromkeys(SOURCES, "subdomains"),
            **{p.name: p.kind for p in (REGISTRATION, NETWORK, *PACKAGES, ARCHIVE, *FEEDS, *REGISTERS, LEAKS,
                                        *OWNER_SOURCES)},
            ENGINE: "picture search",
            **{f"{p.name} (name search)": "name search" for p in PROVIDERS}}


def find_source(text: str) -> str:
    """The exact name of a source. Raises KeyError."""
    names = {n.lower(): n for n in catalogue()}
    if text.strip().lower() not in names:
        raise KeyError(text.strip())
    return names[text.strip().lower()]


def disabled_sources() -> set[str]:
    saved = i18n.load_config().get("disabled_sources")
    return set(saved) if isinstance(saved, list) else set()


async def find_packages(usernames: list[str], skip: set[str], *, proxy: str | None = None,
                        transport: httpx.AsyncBaseTransport | None = None) -> list[dict]:
    options = {"transport": transport} if transport else {"proxy": proxy}
    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "osintpeek"}, **options) as client:
        async def one(provider: BaseProvider, username: str) -> dict:
            answer = await ask(client, username, provider.query, 15)
            failed = isinstance(answer, str)
            items = [] if failed else [{"name": n, "url": u} for n, u in answer]
            return {"source": provider.name, "username": username, "items": items,
                    "error": answer if failed else ""}

        found = await asyncio.gather(*(one(p, u) for u in usernames for p in PACKAGES if p.name not in skip))
    return [f for f in found if f["items"] or f["error"]]


async def find_archived(results: list, *, proxy: str | None = None, on_done=lambda: None,
                        transport: httpx.AsyncBaseTransport | None = None) -> int:
    """Adds the archive's dates to these accounts and returns how many have one."""
    slots = asyncio.Semaphore(3)  # the archive is slow and refuses busy clients
    options = {"transport": transport} if transport else {"proxy": proxy}
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "osintpeek"}, **options) as client:
        async def one(result) -> bool:
            async with slots:
                answer = await ask(client, result.url, ARCHIVE.query, 40)
            on_done()
            if isinstance(answer, str) or not answer[0]:
                return False
            result.facts["first archived"], result.facts["last archived"] = answer
            result.metadata["archive"] = f"https://web.archive.org/web/{answer[0].replace('-', '')}/{result.url}"
            return True

        return sum(await asyncio.gather(*map(one, results)))


async def find_networks(client: httpx.AsyncClient, addresses: list[str], limit: int = 40) -> dict[str, str]:
    """IP address -> network. Many hosts share few addresses, so this stays small."""
    slots = asyncio.Semaphore(6)

    async def one(address: str) -> tuple[str, str]:
        async with slots:
            answer = await ask(client, address, _network_or_blank, 15)
        return address, answer[0] if isinstance(answer, tuple) else ""

    return dict(await asyncio.gather(*(one(a) for a in list(dict.fromkeys(addresses))[:limit])))


async def _network_or_blank(client: httpx.AsyncClient, address: str) -> tuple[str]:
    return (await NETWORK.query(client, address),)  # a tuple, as `ask` returns errors as text
