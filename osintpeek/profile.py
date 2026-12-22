"""Reads one public page and says what it states about its owner."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import unquote

from .extract import extract_profile, is_generic_name
from .i18n import t
from .links import LinkResolver, lists_many_people
from .net import FetchError, HttpFetcher
from .photos import for_children, public_host
from .sites import Site, load_sites
from .urls import host, join, split
from .verifier import extract_metadata, is_challenge


@dataclass
class Page:
    url: str
    site: str
    username: str
    title: str = ""
    facts: dict[str, str] = field(default_factory=dict)
    accounts: list[dict[str, str]] = field(default_factory=list)  # {"site", "username", "url"}
    links: list[str] = field(default_factory=list)                # the owner's other links


def _guess(url: str) -> str:
    """The part of an unknown address that looks like a username."""
    parts = split(url)
    for segment in reversed([unquote(s) for s in parts.path.split("/") if s]):
        name = segment.removeprefix("@").removeprefix("~")
        if re.fullmatch(r"[\w.\-]{2,60}", name) and not re.search(r"\.(html?|php|aspx?)$", name, re.I):
            return name
    return (parts.hostname or "").removeprefix("www.").split(".")[0]


async def read_page(http: HttpFetcher, url: str, sites: list[Site] | None = None) -> Page:
    """Raises ValueError for an unusable address and FetchError if it cannot be read."""
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    if split(url).scheme not in ("http", "https") or not public_host(host(url)):
        raise ValueError(t("not a public web address: {url}", url=url[:200]))
    resolver = LinkResolver(sites if sites is not None else [s for s in load_sites() if not s.disabled])
    known = next(resolver.candidates(url), None)
    username, site = known if known else (_guess(url), None)
    # A page of its own, so that nothing in the address is taken for a placeholder.
    target = Site(name=site.name if site else host(url).removeprefix("www."), url=url,
                  body="{username}", method="GET")
    target.body, target.follow_redirects = None, False
    reply = await http.fetch(target, username)
    for _ in range(5):  # followed by hand, so that no request goes to a private address
        if reply.status not in (301, 302, 303, 307, 308) or not reply.headers.get("location"):
            break
        target.url = target.probe_url = join(reply.url, reply.headers["location"])
        if split(target.url).scheme not in ("http", "https") or not public_host(host(target.url)):
            raise FetchError(t("the page leads to a private address"))
        reply = await http.fetch(target, username)
    if is_challenge(reply):
        raise FetchError(t("the site asks for a browser or a login"))
    if reply.status >= 400:
        raise FetchError(f"HTTP {reply.status}")
    profile, meta = extract_profile(reply, username), extract_metadata(reply)
    if is_generic_name(profile.facts.get("name", ""), target.name):
        profile.facts.pop("name", None)
    if for_children(target.name) or for_children(host(url)):
        profile.facts.pop("email", None)
    accounts = [] if lists_many_people(target) else [
        a for a in resolver.resolve(profile.links, target) if a["username"].lower() != username.lower()
        or a["site"] != target.name]
    taken = {(a["site"], a["username"].lower()) for a in accounts}

    def shown_above(link: str) -> bool:
        return any((s.name, u.lower()) in taken for u, s in resolver.candidates(link))

    return Page(url, target.name, username, meta.get("title", ""), profile.facts, accounts,
                [u for u in profile.links if not shown_above(u)][:25])
