"""Recognises links to profiles, to discover accounts a person lists themselves."""

from __future__ import annotations

import re
from collections import defaultdict
from urllib.parse import unquote, urlsplit

from .sites import PLACEHOLDER, Site
from .urls import split

_ALIASES = {"twitter.com": "x.com", "threads.net": "threads.com", "vk.ru": "vk.com",
            "m.facebook.com": "facebook.com", "m.youtube.com": "youtube.com",
            "telegram.me": "t.me"}
# Other addresses of the same profile.
_OTHER_PATHS = {"snapchat.com": [("^/@", "/add/")], "t.me": [("^/s/", "/")]}
# First path segments that are pages of the site, not people.
_RESERVED = set("""about account accounts ads api app apps blog business careers channel company
contact cookies developers discover docs download explore features feed groups hashtag help home
i intent join jobs legal login logout marketplace media messages news p pages policies premium press
pricing privacy register search security settings share sharer signup status store support terms
tos user users video videos watch www""".split())


def _host(url_host: str) -> str:
    host = url_host.lower().removeprefix("www.")
    return _ALIASES.get(host, host)


def lists_many_people(site: Site) -> bool:
    """Search and archive pages mention others, not just the profile's owner."""
    return bool(re.search(r"search|mentions|archive\.org/(web|advanced|wayback)",
                          f"{site.name} {site.url} {site.probe_url}", re.I))


def _plain(text: str) -> str:
    return re.sub(r"[\W_]", "", text.lower())


def _brands(site: Site) -> set[str]:
    """What the site calls itself: in its name and in its address."""
    return {_plain(site.name), _plain(_host(site.host).split(".")[-2:][0])}


_FILE = re.compile(r"\.(png|jpe?g|gif|webp|svg|avif|ico|css|js)$", re.I)
_STORE = re.compile(r"(textures?|static|cdn|img|images?|avatars?|assets|thumbs?)(\d*\.|-)", re.I)


def says_nothing(url: str, source: Site) -> bool:
    """Links on a profile that its owner did not choose: a picture or another file of the site, and
    the site's own account elsewhere, as WordPress names its Mastodon on every profile."""
    parts, brands = split(url), {b for b in _brands(source) if len(b) > 3}
    host = _host(parts.hostname or "")
    if _FILE.search(parts.path) or _STORE.match(host):
        return True
    return any(b == _plain(label) for b in brands for label in host.split(".")[:-1]) \
        or any(b in _plain(parts.path.rstrip("/").rsplit("/", 1)[-1]) for b in brands)


class LinkResolver:
    """Maps a URL back to (site, username) using the profile URL templates."""

    def __init__(self, sites: list[Site]):
        self.sites = {site.name: site for site in sites}
        self._by_suffix: dict[str, Site] = {}
        self._by_host: dict[str, list[tuple[re.Pattern, Site]]] = defaultdict(list)
        for site in sites:
            if site.id_type or site.network:  # a number is no name to follow, and a link must not lead into Tor
                continue
            parts = urlsplit(site.url)
            whole = parts.path.rstrip("/") + ("?" + parts.query if parts.query else "")
            if whole.count(PLACEHOLDER) == 1:
                pattern = re.escape(whole).replace(re.escape(PLACEHOLDER), r"([^/?#&]+)")
                self._by_host[_host(parts.netloc)].append((re.compile(pattern, re.I), site))
            elif parts.netloc.startswith(PLACEHOLDER + ".") and not whole:
                self._by_suffix.setdefault(parts.netloc.removeprefix(PLACEHOLDER).lower(), site)

    def candidates(self, url: str):
        """(username, site) for every template that the URL fits."""
        parts = split(url)
        host = _host(parts.hostname or "")
        path = parts.path.rstrip("/")
        for start, usual in _OTHER_PATHS.get(host, ()):
            path = re.sub(start, usual, path)
        for pattern, site in self._by_host.get(host, ()):
            match = pattern.fullmatch(path) or pattern.fullmatch(f"{path}?{parts.query}")
            if match:
                yield unquote(match.group(1)).removeprefix("@"), site
        label, _, rest = host.partition(".")
        if "." + rest in self._by_suffix and not path:
            yield label, self._by_suffix["." + rest]

    def is_personal_site(self, url: str) -> bool:
        """The owner's own site, as opposed to a page on a shared platform."""
        parts = split(url)
        host = _host(parts.hostname or "")
        return "." in host and host not in self._by_host and "@" not in parts.path \
            and parts.path.strip("/").count("/") == 0 and "." + host.partition(".")[2] not in self._by_suffix

    def resolve(self, urls: list[str], source: Site) -> list[dict[str, str]]:
        if lists_many_people(source):
            return []
        brands = _brands(source)
        found = {}
        for url in urls:
            for name, site in self.candidates(url):
                if name and name.lower() not in _RESERVED and site.accepts(name) \
                        and re.fullmatch(r"[\w.\-]{2,60}", name) \
                        and not re.search(r"\.(php|html?|aspx?)$|^[0-9a-f]{32,}$", name, re.I) \
                        and not any(len(b) > 2 and b in _plain(name) for b in brands):
                    found.setdefault((site.name, name.lower()), {
                        "site": site.name, "username": name, "url": site.profile_url(name)})
                    break
        # A profile with dozens of links is a directory, not one person's page.
        return list(found.values()) if len(found) <= 15 else []
