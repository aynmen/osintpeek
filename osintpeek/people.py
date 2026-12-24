"""Searches for a real name through public people-search APIs that need no key.

Unlike guessing usernames, this finds accounts whose handle has nothing to do
with the name. A hit proves only that an account displays this name, so it is
never rated higher than "probable".
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from html import unescape
from urllib.parse import quote, unquote

from . import i18n
from .engine import Fetcher
from .models import Confidence, Result, Status
from .names import every_part, is_name_of, mentions_name, only_scripts, same_name, script, split_name
from .net import FetchError
from .sites import Site

log = logging.getLogger("osintpeek")

# handle, displayed name, profile URL, description and, where the API has it, the picture
Person = tuple[str, ...]


ACCOUNTS, MENTIONS = 25, 8  # results of one site


@dataclass
class Provider:
    name: str
    url: str  # {username} is replaced by the name being searched
    parse: Callable[[dict], Iterable[Person]]
    category: str = "social"
    load: Callable[[str], dict] = json.loads
    mentions: bool = False  # finds pages whose title has the name in it, not accounts


# The edition of Wikipedia and the language of Wikidata for a script. "{lang}" in an address is replaced by it.
_LANGUAGES = {"ARABIC": "ar", "CYRILLIC": "ru", "GREEK": "el", "HEBREW": "he", "CJK": "zh", "HANGUL": "ko",
              "DEVANAGARI": "hi", "THAI": "th", "ARMENIAN": "hy", "GEORGIAN": "ka", "BENGALI": "bn", "TAMIL": "ta"}
_KANA = re.compile("[\u3040-\u30ff]")


def _s(value) -> str:
    return value if isinstance(value, str) else ""


def _youtube(page: str) -> dict:
    """The channels and videos in a page of search results."""
    start = page.index("var ytInitialData = ") + len("var ytInitialData = ")
    data, out = json.JSONDecoder().raw_decode(page[start:])[0], {"channelRenderer": [], "videoRenderer": []}
    todo = [data]
    while todo:
        item = todo.pop()
        if isinstance(item, dict):
            for key, value in item.items():
                if key in out:
                    out[key].append(value)
                else:
                    todo.append(value)
        elif isinstance(item, list):
            todo += item
    return out


def _runs(value) -> str:
    value = value if isinstance(value, dict) else {}
    return _s(value.get("simpleText")) or "".join(_s(r.get("text")) for r in value.get("runs") or [])


def _channel(c: dict) -> Person:
    path = c["navigationEndpoint"]["browseEndpoint"].get("canonicalBaseUrl") or "/channel/" + c["channelId"]
    path = unquote(path)
    picture = _s((c.get("thumbnail") or {}).get("thumbnails", [{}])[-1].get("url"))
    return (path.rsplit("/", 1)[-1].removeprefix("@"), _runs(c["title"]),
            "https://www.youtube.com" + quote(path, safe="/@"),
            _runs(c.get("descriptionSnippet")), "https:" + picture if picture.startswith("//") else picture)


def _video(v: dict) -> Person:
    title = _runs(v["title"])
    return title[:120], title, "https://www.youtube.com/watch?v=" + v["videoId"], _runs(v.get("ownerText"))


PROVIDERS = [
    # GitHub's search omits the display name, but in:name guarantees it matches.
    Provider("GitHub", "https://api.github.com/search/users?q=%22{username}%22+in:name&per_page=100",
             lambda d: ((u["login"], "", u["html_url"], "", u.get("avatar_url")) for u in d["items"]), "coding"),
    Provider("Mastodon", "https://mastodon.social/api/v2/search?type=accounts&limit=40&q={username}",
             lambda d: ((u["acct"], u["display_name"], u["url"], "", u.get("avatar_static"))
                        for u in d["accounts"])),
    Provider("Bluesky", "https://public.api.bsky.app/xrpc/app.bsky.actor.searchActors"
             "?limit=100&q={username}",
             lambda d: ((u["handle"], _s(u.get("displayName")),
                         f"https://bsky.app/profile/{u['handle']}", _s(u.get("description")),
                         u.get("avatar")) for u in d["actors"])),
    Provider("Substack", "https://substack.com/api/v1/profile/search?query={username}&page=0",
             lambda d: ((u["handle"], u["name"], f"https://substack.com/@{u['handle']}",
                         _s(u.get("bio")), u.get("photo_url")) for u in d["results"] if u.get("handle")), "blog"),
    Provider("Stack Overflow", "https://api.stackexchange.com/2.3/users?site=stackoverflow"
             "&pagesize=100&order=desc&sort=reputation&inname={username}",
             lambda d: ((str(u["user_id"]), u["display_name"], u["link"], _s(u.get("location")),
                         u.get("profile_image")) for u in d["items"]), "coding"),
    Provider("Hugging Face", "https://huggingface.co/api/quicksearch?type=user&limit=20&q={username}",
             lambda d: ((u["user"], _s(u.get("fullname")), f"https://huggingface.co/{u['user']}", "",
                         u.get("avatarUrl")) for u in d["users"]), "coding"),
    Provider("Codeberg", "https://codeberg.org/api/v1/users/search?limit=50&q={username}",
             lambda d: ((u["login"], _s(u.get("full_name")), u["html_url"], "", u.get("avatar_url"))
                        for u in d["data"]), "coding"),
    Provider("Roblox", "https://users.roblox.com/v1/users/search?limit=100&keyword={username}",
             lambda d: ((u["name"], u["displayName"],
                         f"https://www.roblox.com/users/{u['id']}/profile", "") for u in d["data"]),
             "gaming"),
    Provider("Mixcloud", "https://api.mixcloud.com/search/?type=user&limit=100&q={username}",
             lambda d: ((u["username"], u["name"], u["url"], "", (u.get("pictures") or {}).get("large"))
                        for u in d["data"]), "music"),
    Provider("Deezer", "https://api.deezer.com/search/user?limit=100&q={username}",
             lambda d: ((str(u["id"]), u["name"], u["link"], "", u.get("picture_medium"))
                        for u in d["data"]), "music"),
    Provider("Dailymotion", "https://api.dailymotion.com/users?limit=100"
             "&fields=username,screenname,url,description,avatar_240_url&search={username}",
             lambda d: ((u["username"], u["screenname"], u["url"], _s(u.get("description")),
                         u.get("avatar_240_url")) for u in d["list"]), "video"),
    Provider("ORCID", "https://pub.orcid.org/v3.0/expanded-search/?rows=100"
             "&q=given-and-family-names:%22{username}%22",
             lambda d: ((u["orcid-id"],
                         f"{_s(u.get('given-names'))} {_s(u.get('family-names'))}",
                         f"https://orcid.org/{u['orcid-id']}",
                         ", ".join(u.get("institution-name") or [])[:200])
                        for u in d.get("expanded-result") or []), "academic"),
    Provider("OpenAlex", "https://api.openalex.org/authors?per-page=100&search={username}",
             lambda d: ((u["id"].rsplit("/", 1)[-1], u["display_name"], u["id"],
                         ", ".join(i["display_name"] for i in
                                   u.get("last_known_institutions") or [])[:200])
                        for u in d["results"]), "academic"),
    Provider("Semantic Scholar", "https://api.semanticscholar.org/graph/v1/author/search"
             "?limit=100&fields=name,url,affiliations&query={username}",
             lambda d: ((u["authorId"], u["name"], u["url"], ", ".join(u.get("affiliations") or []))
                        for u in d["data"]), "academic"),
    Provider("Open Library", "https://openlibrary.org/search/authors.json?limit=100&q={username}",
             lambda d: ((u["key"], u["name"], f"https://openlibrary.org/authors/{u['key']}",
                         _s(u.get("top_work"))) for u in d["docs"]), "books"),
    Provider("Wikidata", "https://www.wikidata.org/w/api.php?action=wbsearchentities&format=json"
             "&language={lang}&uselang={lang}&limit=50&search={username}",
             lambda d: ((u["id"], _s(u.get("label")), f"https://www.wikidata.org/wiki/{u['id']}",
                         _s(u.get("description"))) for u in d["search"]), "reference"),
    Provider("MusicBrainz", "https://musicbrainz.org/ws/2/artist?fmt=json&limit=100&query={username}",
             lambda d: ((u["id"], u["name"], f"https://musicbrainz.org/artist/{u['id']}",
                         _s(u.get("disambiguation"))) for u in d["artists"]), "music"),
    Provider("YouTube", "https://www.youtube.com/results?sp=EgIQAg%253D%253D&search_query={username}",
             lambda d: map(_channel, d["channelRenderer"]), "video", _youtube),
    Provider("Wattpad", "https://www.wattpad.com/v4/search/users?limit=50&query={username}",
             lambda d: ((u["username"], _s(u.get("name")), "https://www.wattpad.com/user/" + quote(u["username"]),
                         _s(u.get("description")), u.get("avatar")) for u in d), "books"),
    Provider("Apple Podcasts", "https://itunes.apple.com/search?media=podcast&limit=100&term={username}",
             lambda d: ((str(u["collectionId"]), _s(u.get("artistName")), u["collectionViewUrl"],
                         _s(u.get("collectionName")), u.get("artworkUrl100")) for u in d["results"]), "music"),
    Provider("YouTube videos", "https://www.youtube.com/results?sp=EgIQAQ%253D%253D&search_query=%22{username}%22",
             lambda d: map(_video, d["videoRenderer"]), "video", _youtube, True),
    Provider("Wikipedia", "https://{lang}.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=50"
             "&srsearch=%22{username}%22",
             lambda d: ((a["title"], a["title"], "", unescape(re.sub("<[^>]+>", "", _s(a.get("snippet")))))
                        for a in d["query"]["search"]), "reference", mentions=True),
    Provider("Internet Archive", "https://archive.org/advancedsearch.php?q=%22{username}%22&fl[]=identifier"
             "&fl[]=title&fl[]=creator&rows=100&output=json",
             lambda d: ((a["identifier"], " / ".join(map(str, [a.get("title", ""), *(
                 c if isinstance(c := a.get("creator") or [], list) else [c])])),
                         "https://archive.org/details/" + a["identifier"], "")
                        for a in d["response"]["docs"]), "reference", mentions=True),
]


def _site(provider: Provider, language: str = "en") -> Site:
    # These are public searches, so the client identifies itself plainly.
    return Site(name=f"{provider.name} (name search)", url=provider.url.replace("{lang}", language),
                category=provider.category,
                headers={"User-Agent": "osintpeek", "Accept": "application/json"})


async def search_people(fetcher: Fetcher, full_name: str,
                        on_result: Callable[[Result], None],
                        on_done: Callable[[], None] = lambda: None,
                        skip: set[str] = frozenset(), spellings: list[str] = ()) -> int:
    """`spellings` are what the sites are asked for, else the name as it is. Only what shows the
    whole name counts, and only in a script that was asked for. A site that answers without
    any match is reported as well, so that everybody sees that it was asked.

    A common name has hundreds of owners and is mentioned on thousands of pages. Of each site only
    the best matches are kept, in the order of the site itself; the number of the others is returned."""
    queries = list(spellings) or [full_name]
    scripts = {script(q) for q in queries}

    left_out = 0

    async def one(provider: Provider) -> None:
        nonlocal left_out
        seen, answered, kept = set(), None, []
        for query in queries:
            language = _LANGUAGES.get(script(query), "en")
            if language == "zh" and (_KANA.search(query) or i18n.language() == "ja"):
                language = "ja"  # Japanese names are often written with Chinese characters only
            site = _site(provider, language)
            try:
                response = await fetcher.fetch(site, query)
                if response.status != 200:
                    raise FetchError(f"http_{response.status}")
                people = list(provider.parse(provider.load(response.text)))
            except (FetchError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
                log.debug("%s: %r", site.name, exc)
                if not seen:
                    answered = Result(query, site.name, site.request_url(query), Status.ERROR,
                                      category=site.category,
                                      reasons=[str(exc) if isinstance(exc, FetchError)
                                               else "unexpected_reply"])
                break
            answered = Result(query, site.name, site.request_url(query), Status.NOT_FOUND, category=site.category,
                              http_status=200, reasons=["name_search"])
            for handle, shown, url, about, *picture in people:
                if provider.name == "Wikipedia":
                    url = f"https://{language}.wikipedia.org/wiki/" + quote(handle.replace(" ", "_"))
                if handle in seen or not url.startswith("https://"):
                    continue
                # GitHub does not say the name, so there the whole name must have been asked for.
                whole_asked = len(split_name(query)) >= len(split_name(full_name))
                if not shown and not (provider.name == "GitHub" and whole_asked):
                    continue
                text = only_scripts(shown, scripts)
                person = is_name_of(full_name, text)
                mentioned = provider.mentions and not (person and provider.name == "Wikipedia")
                video = provider.name == "YouTube videos"  # `about` is the name of its channel
                if mentioned:
                    person = mentions_name(full_name, text) or (is_name_of if video else mentions_name)(
                        full_name, only_scripts(about, scripts))
                if shown and not person:
                    continue
                shown = f"{shown} · {about}" if video else shown
                seen.add(handle)
                avatar = next((p for p in map(_s, picture) if p.startswith("https://")), "")
                complete = not shown or every_part(full_name, text)
                whole = same_name(full_name, text) or full_name.count(" ") > 1 and shown and complete
                kept.append(Result(
                    handle, site.name, url, Status.FOUND, category=site.category,
                    confidence=Confidence.REVIEW if mentioned else Confidence.PROBABLE,
                    score=30 if mentioned else 65 if whole else 50, http_status=200,
                    reasons=["name_search", "name_mentioned" if mentioned else
                             "full_name_equal" if whole else
                             "name_contained" if complete else "first_and_last_name"],
                    metadata={k: v for k, v in (("name", shown[:300]), ("description", about[:300]),
                                                ("avatar", avatar)) if v},
                    facts={"location": about} if provider.name == "Stack Overflow" and about else {},
                    name_match=True))
        limit = MENTIONS if provider.mentions else ACCOUNTS
        kept.sort(key=lambda r: -r.score)
        for result in kept[:limit]:
            on_result(result)
        left_out += len(kept[limit:])
        if answered and not seen:
            on_result(answered)
        on_done()

    await asyncio.gather(*(one(p) for p in PROVIDERS if f"{p.name} (name search)" not in skip))
    return left_out


ENGINES = {"Google": "https://www.google.com/search?q=", "Bing": "https://www.bing.com/search?q=",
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

    def engines(query: str, names=tuple(ENGINES)) -> dict[str, str]:
        return {name: ENGINES[name] + quote(query, safe="") for name in names}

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
