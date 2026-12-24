"""Reads one public page and says what it states about its owner."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from urllib.parse import unquote

from .browser import BrowserFetcher, BrowserUnavailable
from .extract import extract_profile, is_generic_name
from .i18n import http_failure, t
from .links import LinkResolver, lists_many_people
from .models import Response
from .net import FetchError, HttpFetcher
from .photos import for_children, public_host
from .sites import Site, load_sites
from .urls import host, join, split
from .verifier import BLOCK_STATUS, extract_metadata, is_challenge

log = logging.getLogger("osintpeek")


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


async def _in_browser(target: Site, username: str, proxies: list[str]) -> Response | None:
    """The same page as a browser shows it. Some sites refuse everything else."""
    try:
        async with BrowserFetcher(proxies=proxies, public_only=True) as browser:
            return await browser.fetch(target, username)
    except (BrowserUnavailable, FetchError) as exc:
        log.debug("%s: not in the browser either: %s", target.name, exc)
        return None


def _own_words(meta: dict[str, str], username: str, site: str) -> dict[str, str]:
    """The name and the text with which a page introduces itself, unless they are the site's own."""
    name, bio = meta.get("name", ""), meta.get("description", "")
    if name.lower() == username.lower() or re.search(r"[|@()•–—]| - ", name) or site.lower() in name.lower() \
            or is_generic_name(name, site):
        return {}
    others = not bio or "@" + username.lower() in bio.lower() or site != "Telegram" and site.lower() in bio.lower()
    return {"name": name} if others else {"name": name, "bio": bio}


async def read_page(http: HttpFetcher, url: str, sites: list[Site] | None = None,
                    proxies: list[str] = ()) -> Page:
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
    if is_challenge(reply) or reply.status in BLOCK_STATUS:
        shown = await _in_browser(target, username, list(proxies))
        if shown and public_host(host(shown.url)):
            reply = shown
    if is_challenge(reply):
        raise FetchError(t("the site asks for a browser or a login"))
    if reply.status >= 400:
        raise FetchError(http_failure(reply.status))
    profile, meta = extract_profile(reply, username), extract_metadata(reply)
    if is_generic_name(profile.facts.get("name", ""), target.name):
        profile.facts.pop("name", None)
    profile.facts = {**_own_words(meta, username, target.name), **profile.facts}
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
