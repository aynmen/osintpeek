"""Searches for a real name through public people-search APIs that need no key.

Unlike guessing usernames, this finds accounts whose handle has nothing to do
with the name. A hit proves only that an account displays this name, so it is
never rated higher than "probable".
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import quote

from .engine import Fetcher
from .models import Confidence, Result, Status
from .names import latin_queries, mentions_name, name_tokens
from .net import FetchError
from .sites import Site

log = logging.getLogger("osintpeek")

# handle, displayed name, profile URL, description and, where the API has it, the picture
Person = tuple[str, ...]


@dataclass
class Provider:
    name: str
    url: str  # {username} is replaced by the name being searched
    parse: Callable[[dict], Iterable[Person]]
    category: str = "social"


def _s(value) -> str:
    return value if isinstance(value, str) else ""


PROVIDERS = [
    # GitHub's search omits the display name, but in:name guarantees it matches.
    Provider("GitHub", "https://api.github.com/search/users?q={username}+in:name&per_page=20",
             lambda d: ((u["login"], "", u["html_url"], "", u.get("avatar_url")) for u in d["items"]), "coding"),
    Provider("Mastodon", "https://mastodon.social/api/v2/search?type=accounts&limit=20&q={username}",
             lambda d: ((u["acct"], u["display_name"], u["url"], "", u.get("avatar_static"))
                        for u in d["accounts"])),
    Provider("Bluesky", "https://public.api.bsky.app/xrpc/app.bsky.actor.searchActors"
             "?limit=25&q={username}",
             lambda d: ((u["handle"], _s(u.get("displayName")),
                         f"https://bsky.app/profile/{u['handle']}", _s(u.get("description")),
                         u.get("avatar")) for u in d["actors"])),
    Provider("Substack", "https://substack.com/api/v1/profile/search?query={username}&page=0",
             lambda d: ((u["handle"], u["name"], f"https://substack.com/@{u['handle']}",
                         _s(u.get("bio")), u.get("photo_url")) for u in d["results"] if u.get("handle")), "blog"),
    Provider("Stack Overflow", "https://api.stackexchange.com/2.3/users?site=stackoverflow"
             "&pagesize=20&order=desc&sort=reputation&inname={username}",
             lambda d: ((str(u["user_id"]), u["display_name"], u["link"], _s(u.get("location")),
                         u.get("profile_image")) for u in d["items"]), "coding"),
    Provider("Hugging Face", "https://huggingface.co/api/quicksearch?type=user&limit=20&q={username}",
             lambda d: ((u["user"], _s(u.get("fullname")), f"https://huggingface.co/{u['user']}", "",
                         u.get("avatarUrl")) for u in d["users"]), "coding"),
    Provider("Codeberg", "https://codeberg.org/api/v1/users/search?limit=20&q={username}",
             lambda d: ((u["login"], _s(u.get("full_name")), u["html_url"], "", u.get("avatar_url"))
                        for u in d["data"]), "coding"),
    Provider("Roblox", "https://users.roblox.com/v1/users/search?limit=25&keyword={username}",
             lambda d: ((u["name"], u["displayName"],
                         f"https://www.roblox.com/users/{u['id']}/profile", "") for u in d["data"]),
             "gaming"),
    Provider("Mixcloud", "https://api.mixcloud.com/search/?type=user&limit=20&q={username}",
             lambda d: ((u["username"], u["name"], u["url"], "", (u.get("pictures") or {}).get("large"))
                        for u in d["data"]), "music"),
    Provider("Deezer", "https://api.deezer.com/search/user?limit=20&q={username}",
             lambda d: ((str(u["id"]), u["name"], u["link"], "", u.get("picture_medium"))
                        for u in d["data"]), "music"),
    Provider("Dailymotion", "https://api.dailymotion.com/users?limit=20"
             "&fields=username,screenname,url,description,avatar_240_url&search={username}",
             lambda d: ((u["username"], u["screenname"], u["url"], _s(u.get("description")),
                         u.get("avatar_240_url")) for u in d["list"]), "video"),
    Provider("ORCID", "https://pub.orcid.org/v3.0/expanded-search/?rows=20&q={username}",
             lambda d: ((u["orcid-id"],
                         f"{_s(u.get('given-names'))} {_s(u.get('family-names'))}",
                         f"https://orcid.org/{u['orcid-id']}",
                         ", ".join(u.get("institution-name") or [])[:200])
                        for u in d.get("expanded-result") or []), "academic"),
    Provider("OpenAlex", "https://api.openalex.org/authors?per-page=20&search={username}",
             lambda d: ((u["id"].rsplit("/", 1)[-1], u["display_name"], u["id"],
                         ", ".join(i["display_name"] for i in
                                   u.get("last_known_institutions") or [])[:200])
                        for u in d["results"]), "academic"),
    Provider("Semantic Scholar", "https://api.semanticscholar.org/graph/v1/author/search"
             "?limit=20&fields=name,url,affiliations&query={username}",
             lambda d: ((u["authorId"], u["name"], u["url"], ", ".join(u.get("affiliations") or []))
                        for u in d["data"]), "academic"),
    Provider("Open Library", "https://openlibrary.org/search/authors.json?limit=20&q={username}",
             lambda d: ((u["key"], u["name"], f"https://openlibrary.org/authors/{u['key']}",
                         _s(u.get("top_work"))) for u in d["docs"]), "books"),
    Provider("Wikidata", "https://www.wikidata.org/w/api.php?action=wbsearchentities&format=json"
             "&language=en&uselang=en&limit=20&search={username}",
             lambda d: ((u["id"], _s(u.get("label")), f"https://www.wikidata.org/wiki/{u['id']}",
                         _s(u.get("description"))) for u in d["search"]), "reference"),
    Provider("MusicBrainz", "https://musicbrainz.org/ws/2/artist?fmt=json&limit=20&query={username}",
             lambda d: ((u["id"], u["name"], f"https://musicbrainz.org/artist/{u['id']}",
                         _s(u.get("disambiguation"))) for u in d["artists"]), "music"),
]


def _site(provider: Provider) -> Site:
    # These are documented APIs, so the client identifies itself plainly.
    return Site(name=f"{provider.name} (name search)", url=provider.url, category=provider.category,
                headers={"User-Agent": "osintpeek", "Accept": "application/json"})


async def search_people(fetcher: Fetcher, full_name: str,
                        on_result: Callable[[Result], None],
                        on_done: Callable[[], None] = lambda: None,
                        skip: set[str] = frozenset()) -> None:
    queries = latin_queries(full_name)
    exact = [set(t) for t in name_tokens(full_name)]

    async def one(provider: Provider) -> None:
        site, seen = _site(provider), set()
        for query in queries:
            try:
                response = await fetcher.fetch(site, query)
                if response.status != 200:
                    raise FetchError(f"http_{response.status}")
                people = list(provider.parse(json.loads(response.text)))
            except (FetchError, ValueError, KeyError, TypeError, AttributeError) as exc:
                log.debug("%s: %r", site.name, exc)
                if not seen:
                    on_result(Result(query, site.name, site.request_url(query), Status.ERROR,
                                     category=site.category,
                                     reasons=[str(exc) if isinstance(exc, FetchError)
                                              else "unexpected_reply"]))
                break
            for handle, shown, url, about, *picture in people:
                if handle in seen or not url.startswith("https://"):
                    continue
                if shown and not mentions_name(full_name, shown):
                    continue
                if not shown and provider.name != "GitHub":
                    continue
                seen.add(handle)
                avatar = next((p for p in map(_s, picture) if p.startswith("https://")), "")
                words = [set(t) for t in name_tokens(shown)]
                whole = len(words) == len(exact) and all(a & b for a, b in zip(words, exact, strict=True))
                on_result(Result(
                    handle, site.name, url, Status.FOUND, category=site.category,
                    confidence=Confidence.PROBABLE, score=65 if whole else 50, http_status=200,
                    reasons=["name_search", "full_name_equal" if whole else "name_contained"],
                    metadata={k: v for k, v in (("name", shown[:300]), ("description", about[:300]),
                                                ("avatar", avatar)) if v},
                    name_match=True))
        on_done()

    await asyncio.gather(*(one(p) for p in PROVIDERS if f"{p.name} (name search)" not in skip))


_ENGINES = {"Google": "https://www.google.com/search?q=", "Bing": "https://www.bing.com/search?q=",
            "DuckDuckGo": "https://duckduckgo.com/?q=", "Yandex": "https://yandex.com/search/?text="}
_PLACES = {
    "Social networks": ("facebook.com", "instagram.com", "x.com", "tiktok.com", "linkedin.com", "threads.com"),
    "Forums and questions": ("reddit.com", "quora.com", "stackoverflow.com", "medium.com"),
    "Published texts": ("pastebin.com", "gist.github.com", "rentry.co", "justpaste.it"),
    "Shared files": ("docs.google.com", "drive.google.com", "scribd.com", "slideshare.net")}


def search_links(texts: list[str]) -> dict[str, dict[str, str]]:
    """Ready searches for any text, by topic. `texts` are spellings of one thing.
    Nothing is sent before somebody opens a link."""
    words = " OR ".join(f'"{text}"' for text in texts)
    words = f"({words})" if len(texts) > 1 else words

    def engines(query: str, names=tuple(_ENGINES)) -> dict[str, str]:
        return {name: _ENGINES[name] + quote(query, safe="") for name in names}

    out = {"The whole web": engines(words)}
    for topic, hosts in _PLACES.items():
        out[topic] = engines(f"{words} ({' OR '.join('site:' + h for h in hosts)})", ("Google", "DuckDuckGo"))
    kinds = " OR ".join("filetype:" + k for k in ("pdf", "docx", "xlsx", "pptx", "txt"))
    out["Documents"] = engines(f"{words} ({kinds})", ("Google", "Bing"))
    return out


def username_links(username: str) -> dict[str, str]:
    """Searches for mentions of a username, ready to open by hand."""
    quoted = quote(f'"{username}"')
    return {
        "Google": "https://www.google.com/search?q=" + quoted,
        "Bing": "https://www.bing.com/search?q=" + quoted,
        "DuckDuckGo": "https://duckduckgo.com/?q=" + quoted,
        "Yandex": "https://yandex.com/search/?text=" + quoted,
        "Reddit": "https://www.reddit.com/search/?q=" + quoted,
        "GitHub": f"https://github.com/search?type=code&q={quoted}",
    }


def manual_links(full_name: str) -> dict[str, str]:
    """Searches that need a login or a browser, ready to open by hand."""
    plain, quoted = quote(full_name), quote(f'"{full_name}"')
    google = "https://www.google.com/search?q="
    return {
        "Google": google + quoted,
        "Bing": "https://www.bing.com/search?q=" + quoted,
        "DuckDuckGo": "https://duckduckgo.com/?q=" + quoted,
        "Facebook": "https://www.facebook.com/search/people/?q=" + plain,
        "LinkedIn": "https://www.linkedin.com/search/results/people/?keywords=" + plain,
        "X": f"https://x.com/search?f=user&q={plain}",
        "Instagram": google + quoted + "+site:instagram.com",
        "TikTok": "https://www.tiktok.com/search/user?q=" + plain,
        "Snapchat": google + quoted + "+site:snapchat.com",
        "YouTube": f"https://www.youtube.com/results?sp=EgIQAg%253D%253D&search_query={plain}",
    }
