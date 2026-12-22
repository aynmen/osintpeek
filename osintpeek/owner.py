"""What the owner of an e-mail address publishes under it.

Asks three public directories in which people list their address themselves. Whether an
address is registered with some service is never tested: sign-up and password forms
would reveal accounts that their owner has not made public.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import unquote

import httpx

from .names import separator_variants
from .providers import BaseProvider, ask

_SHARED = {"admin", "billing", "contact", "help", "hello", "hr", "info", "jobs", "mail", "marketing",
           "me", "news", "noreply", "no-reply", "office", "press", "privacy", "sales", "security",
           "service", "support", "team", "webmaster"}


@dataclass
class Finding:
    names: list[str] = field(default_factory=list)
    accounts: list[dict[str, str]] = field(default_factory=list)  # {"site", "username", "url"}
    facts: dict[str, str] = field(default_factory=dict)
    picture: str = ""


@dataclass
class Owner:
    address: str
    found: dict[str, Finding] = field(default_factory=dict)  # by source; empty findings are left out
    failed: dict[str, str] = field(default_factory=dict)     # source: why it gave no answer
    guesses: list[str] = field(default_factory=list)         # usernames made from the address


def _text(value) -> str:
    return re.sub(r"\s+", " ", value).strip()[:300] if isinstance(value, str) else ""


async def _get(client: httpx.AsyncClient, url: str, **params) -> httpx.Response | None:
    reply = await client.get(url, params=params or None, follow_redirects=True)
    if reply.status_code == 404:
        return None
    reply.raise_for_status()
    return reply


class Gravatar(BaseProvider):
    """The profile that its owner made public. Only a hash of the address is sent."""

    name, kind = "Gravatar", "e-mail owner"

    async def query(self, client, target):
        digest = hashlib.sha256(target.lower().encode()).hexdigest()
        reply = await _get(client, f"https://api.gravatar.com/v3/profiles/{digest}")
        if reply is None:
            return Finding()
        data = reply.json()
        out = Finding([n for n in [_text(data.get("display_name"))] if n], picture=_text(data.get("avatar_url")))
        out.facts = {name: value for name, key in (
            ("bio", "description"), ("location", "location"), ("company", "company"), ("occupation", "job_title"))
            if (value := _text(data.get(key)))}
        links = [("Gravatar", data.get("profile_url"))]
        links += [(a.get("service_label"), a.get("url")) for a in data.get("verified_accounts") or []
                  if a.get("is_hidden") is not True]
        for site, url in links:
            if _text(site) and _text(url).startswith("https://"):
                name = unquote(url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]).removeprefix("@")
                out.accounts.append({"site": _text(site), "username": name, "url": url})
        return out


class KeyServer(BaseProvider):
    """Names in PGP keys. Anybody can upload a key, so a name here proves little."""

    name, kind = "PGP keys", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://keyserver.ubuntu.com/pks/lookup", op="index", options="mr",
                           exact="on", search=target)
        out = Finding()
        for line in reply.text.splitlines() if reply else []:
            match = re.fullmatch(r"(.*?)\s*<([^<>]+)>", unquote(line.split(":")[1])) \
                if line.startswith("uid:") else None
            if match and match[2].lower() == target.lower() and _text(match[1]):
                name = re.sub(r"\s*\([^)]*\)$", "", _text(match[1]))  # a comment such as "(work)"
                if name.lower() not in map(str.lower, out.names):
                    out.names.append(name)
        return out


class GitHubOwner(BaseProvider):
    """GitHub accounts that show the address, and authors of public commits with it."""

    name, kind = "GitHub e-mail", "e-mail owner"

    async def query(self, client, target):
        out, seen = Finding(), set()

        def add(login: str, name: str) -> None:
            if login and login.lower() not in seen:
                seen.add(login.lower())
                out.accounts.append({"site": "GitHub", "username": login, "url": f"https://github.com/{login}"})
            if name and name.lower() not in map(str.lower, out.names):
                out.names.append(name)

        api = "https://api.github.com"
        # Both searches also return near matches, so every hit is compared with the address.
        reply = await _get(client, f"{api}/search/users", q=f'"{target}" in:email', per_page=3)
        for user in reply.json()["items"] if reply else []:
            record = await _get(client, f"{api}/users/{user['login']}")
            data = record.json() if record else {}
            if _text(data.get("email")).lower() == target.lower():
                add(data["login"], _text(data.get("name")))
        reply = await _get(client, f"{api}/search/commits", q=f"author-email:{target}", per_page=20)
        for commit in reply.json()["items"] if reply else []:
            author = commit["commit"]["author"]
            if _text(author.get("email")).lower() == target.lower():
                add(_text((commit.get("author") or {}).get("login")), _text(author.get("name")))
        return out


OWNER_SOURCES = [Gravatar(), KeyServer(), GitHubOwner()]


def guesses(address: str) -> list[str]:
    """Usernames that the address suggests, the most likely first."""
    local = address.rpartition("@")[0].split("+")[0].lower()
    if local in _SHARED or len(local) < 3 or local.isdigit():
        return []
    return list(dict.fromkeys([local, *separator_variants(local)]))[:6]


async def find_owner(address: str, skip: set[str] = frozenset(), *, proxy: str | None = None,
                     transport: httpx.AsyncBaseTransport | None = None) -> Owner:
    owner = Owner(address, guesses=guesses(address))
    options = {"transport": transport} if transport else {"proxy": proxy}

    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "osintpeek"}, **options) as client:
        async def one(source: BaseProvider) -> tuple[str, Finding | str]:
            return source.name, await ask(client, address, source.query, 20)

        for name, answer in await asyncio.gather(*(one(s) for s in OWNER_SOURCES if s.name not in skip)):
            if isinstance(answer, str):
                owner.failed[name] = answer
            elif answer.names or answer.accounts or answer.facts:
                owner.found[name] = answer
    return owner
