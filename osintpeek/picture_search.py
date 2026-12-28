"""Finds other places where a picture of a confirmed account was published.

The pictures are the profile picture and those in the latest posts that everybody may see. Nothing
behind a login is read. A search engine for pictures answers with look-alikes too, so every hit is
compared with the original here, and only copies of the same picture stay: resized, compressed
again or cut to a square. Faces are not recognised, and other photos of a person are dropped.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit

from .browser import BrowserFetcher, BrowserUnavailable
from .i18n import t
from .links import LinkResolver
from .models import Confidence, Result, Status
from .net import random_headers
from .photos import _client, _extension, _fetch_all, for_children, shows_figure
from .pictures import is_drawn_by_site, picture_hash, same_picture, smaller, square
from .providers import _json, ask

ENGINE = "Yandex (picture search)"
START = "https://yandex.com/images/"
POSTS = 6       # pictures from the posts of one account
HITS = 60       # of the engine's answers, best first, are compared
SHOWN = 30      # copies that are listed
PATIENCE = 20_000  # milliseconds for each step
WHOLE = 40       # seconds for one question to the engine


class Refused(ValueError):
    """The engine wants to see a person first. It is not asked again and not tricked."""


# Pictures in public posts: (address of the picture, address of the post), newest first

async def _bluesky(client, name):
    data = await _json(client, "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed", actor=name,
                       limit=50, filter="posts_with_media")
    found = []
    for post in (x["post"] for x in data["feed"] if not x.get("reason")):  # not what it only shared
        embed = post.get("embed") or {}
        images = embed.get("images") or (embed.get("media") or {}).get("images") or []
        page = f"https://bsky.app/profile/{name}/post/{post['uri'].rpartition('/')[2]}"
        found += [(i["fullsize"], page) for i in images]
    return found


async def _mastodon(client, name):
    api = "https://mastodon.social/api/v1/accounts"
    account = await _json(client, f"{api}/lookup", acct=name)
    posts = await _json(client, f"{api}/{int(account['id'])}/statuses", limit=20, only_media="true",
                        exclude_reblogs="true")
    return [(m.get("preview_url") or m["url"], p["url"]) for p in posts if not p.get("sensitive")
            for m in p["media_attachments"] if m["type"] == "image"]


async def _page(client, url):
    reply = await client.get(url, headers=random_headers())
    reply.raise_for_status()
    return reply.text


async def _telegram(client, name):
    text = await _page(client, f"https://t.me/s/{quote(name)}")
    found = re.findall(r'<a class="tgme_widget_message_photo_wrap[^>]*?href="(https://t\.me/[^"]+)"[^>]*?'
                       r"background-image:url\('(https://[^']+)'\)", text)
    return [(html.unescape(picture), page) for page, picture in reversed(found)]  # the oldest stands first


async def _tiktok(client, name):
    text = await _page(client, f"https://www.tiktok.com/embed/@{quote(name)}")
    found = []
    for m in re.finditer(r'"id":"(\d+)"[^{}]*?"coverUrl":("https:[^"]+")', text):
        found.append((json.loads(m[2]), f"https://www.tiktok.com/@{name}/video/{m[1]}"))
    return found


async def _flickr(client, name):
    text = await _page(client, f"https://www.flickr.com/photos/{quote(name)}/")
    found = {}
    for path, number in re.findall(r"live\.staticflickr\.com/(\d+/(\d+)_[0-9a-f]+)", text):
        found.setdefault(number, (f"https://live.staticflickr.com/{path}.jpg",
                                  f"https://www.flickr.com/photos/{name}/{number}/"))
    return list(found.values())


async def _deviantart(client, name):
    text = await _page(client, f"https://backend.deviantart.com/rss.xml?q=gallery:{quote(name)}")
    found = []
    for item in re.findall(r"<item>(.*?)</item>", text, re.S):
        page, picture = re.search(r"<link>(.*?)</link>", item), re.search(r'<media:content url="([^"]+)"', item)
        if page and picture and "nonadult" in item:
            found.append((html.unescape(picture[1]), html.unescape(page[1])))
    return found


_READERS = {"bsky.app": _bluesky, "mastodon.social": _mastodon, "t.me": _telegram, "tiktok.com": _tiktok,
            "flickr.com": _flickr, "deviantart.com": _deviantart}
# These show the latest posts of open accounts to a browser only.
_IN_BROWSER = {"instagram.com": re.compile(r"/{name}/(p|reel)/", re.I)}


def _where(result: Result) -> tuple[str, str]:
    """(host, name as in the address of the profile)"""
    parts = urlsplit(result.url)
    host = (parts.hostname or "").removeprefix("www.")
    return host, unquote(parts.path).rstrip("/").rpartition("/")[2].lstrip("@") or result.username


def usable(result: Result) -> bool:
    return result.status is Status.FOUND and result.confidence is Confidence.CONFIRMED \
        and "name_search" not in result.reasons and not for_children(result.site) \
        and not shows_figure(result)


def shows_posts(result: Result) -> bool:
    host, _ = _where(result)
    return host in _READERS or host in _IN_BROWSER


async def _posts_in_browser(result: Result, proxies: list[str]) -> list[tuple[str, str]]:
    host, name = _where(result)
    own = re.compile(_IN_BROWSER[host].pattern.replace("{name}", re.escape(name)), re.I)
    async with BrowserFetcher(proxies=proxies) as browser:
        context, page = await browser.open_page()
        try:
            await page.goto(result.url, wait_until="domcontentloaded", timeout=PATIENCE)
            await page.wait_for_timeout(5000)
            images = await page.eval_on_selector_all(
                "a[href] img", "e => e.filter(i => i.naturalWidth >= 150).map(i => [i.currentSrc || i.src, "
                               "i.closest('a').href])")
        finally:
            await context.close()
    # Pictures of other accounts, which the page also shows, have another name in their address.
    return [(src, link) for src, link in images if own.match(urlsplit(link).path) and src.startswith("https://")]


async def post_pictures(result: Result, *, proxies: list[str] = (), transport=None) -> list[dict]:
    """[{"page", "data"}] of the latest public posts. Private accounts have none."""
    host, name = _where(result)
    if host in _READERS:
        async with _client(next(iter(proxies), None), transport) as client:
            found = await ask(client, name, _READERS[host], 20)
        if isinstance(found, str):
            return []
    elif host in _IN_BROWSER:
        try:
            found = await _posts_in_browser(result, list(proxies))
        except Exception as exc:  # playwright's own errors: the page did not open
            if isinstance(exc, RuntimeError):  # no browser on this computer
                raise
            return []
    else:
        return []
    wanted, data = list(dict.fromkeys(found))[:POSTS], {}

    async def keep(key, content: bytes) -> None:
        data[key] = content

    await _fetch_all([(link, link[0]) for link in wanted], keep, next(iter(proxies), None), transport)
    return [{"page": link[1], "data": data[link]} for link in wanted if link in data]


# The search

def hashes(data: bytes) -> list[int]:
    """Of the whole picture and of its middle: sites cut profile pictures to a square."""
    if is_drawn_by_site(data):
        return []
    whole = picture_hash(data)
    middle = square(data)
    return [h for h in dict.fromkeys((whole, middle and picture_hash(middle))) if h is not None]


def is_copy(first: list[int], second: list[int]) -> bool:
    return any(same_picture(a, b) for a in first for b in second)


def read_answer(text: str) -> list[dict]:
    """The pages with their small pictures, from the JSON inside the engine's page."""
    text = html.unescape(text)
    start = re.search(r'"cbirSites":\s*', text)
    if not start:
        return []
    try:
        data = json.JSONDecoder().raw_decode(text, start.end())[0]
        sites = data.get("sites") or []
    except (ValueError, AttributeError):
        return []
    out, seen = [], set()
    for x in sites:
        url, thumb = clean(str(x.get("url") or "")), str((x.get("thumb") or {}).get("url") or "")
        if not url or not thumb or url in seen:
            continue
        seen.add(url)
        thumb = re.sub(r"&[wh]=\d+", "", urljoin("https://yandex.com/", thumb))  # else it is cut to shape
        out.append({"url": url, "title": " ".join(str(x.get("title") or "").split())[:160], "thumb": thumb,
                    "site": (urlsplit(url).hostname or "").removeprefix("www.")})
    return out


def clean(url: str) -> str:
    """Without the marks that the engine adds."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.startswith("utm_")]
    return parts._replace(query=urlencode(query), fragment="").geturl()


def _page_name(url: str) -> str:
    """The same for one page on "www.", "m." and the hosts of single countries, such as "br."."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host.count(".") > 1:
        host = re.sub(r"^(www|m|mobile|[a-z]{2})\.", "", host)
    return host + parts.path.rstrip("/")


async def check_accounts(copies: list[dict], check) -> None:
    """An engine remembers old pages: an account that is gone is only listed as a page."""
    async def one(copy: dict) -> None:
        result = await check(copy["account"]["site"], copy["account"]["username"])
        if result.status is Status.NOT_FOUND:
            copy["account"] = None
        else:
            copy["account"]["level"] = result.confidence.value if result.status is Status.FOUND else ""

    await asyncio.gather(*(one(c) for c in copies if c["account"] and not c["account"].get("known")))


async def _ask_engine(data: bytes, proxies: list[str]) -> str:
    kind = {"jpg": "jpeg"}.get(_extension(data), _extension(data))
    async with BrowserFetcher(proxies=proxies) as browser:
        context, page = await browser.open_page()
        try:
            await page.goto(START, wait_until="domcontentloaded", timeout=PATIENCE)
            if "captcha" in page.url:
                raise Refused(t("The picture search asks for a check. Try again later."))
            await page.locator("input[type=file]").first.set_input_files(
                {"name": f"picture.{kind}", "mimeType": f"image/{kind}", "buffer": data}, timeout=PATIENCE)
            await page.wait_for_url(re.compile("cbir_id=|captcha"), timeout=PATIENCE)
            if "captcha" in page.url:
                raise Refused(t("The picture search asks for a check. Try again later."))
            await page.wait_for_timeout(1500)
            return await page.content()
        except Refused:
            raise
        except Exception as exc:  # playwright's own errors
            raise ValueError(t("The picture search did not answer.")) from exc
        finally:
            await context.close()


async def find_copies(data: bytes, resolver: LinkResolver, *, proxies: list[str] = (), engine=_ask_engine,
                      transport=None) -> dict:
    """{"copies", "compared"}: pages with the same picture, those of known sites first."""
    original = hashes(data)
    if not original:
        return {"copies": [], "compared": 0}  # a plain picture or the site's own: strangers would match
    data = await asyncio.to_thread(smaller, data)
    text = ""
    for last in (False, True):  # now and then the first answer hangs or comes without its list
        try:
            text = await asyncio.wait_for(engine(data, list(proxies)), WHOLE)
        except (Refused, BrowserUnavailable):
            raise
        except (ValueError, TimeoutError, asyncio.TimeoutError):
            if last and not text:
                raise ValueError(t("The picture search did not answer.")) from None
            continue
        if hits := read_answer(text)[:HITS]:
            break
    if not hits and "cbir" not in text:
        raise ValueError(t("The picture search did not answer."))
    same: set[str] = set()

    async def compare(hit, content: bytes) -> None:
        if is_copy(original, await asyncio.to_thread(hashes, content)):
            same.add(hit)

    thumbs = {h["thumb"] for h in hits}
    await _fetch_all([(x, x) for x in thumbs], compare, next(iter(proxies), None), transport)
    copies, listed = [], set()
    for hit in (h for h in hits if h["thumb"] in same):
        account = next(((n, s) for n, s in resolver.candidates(hit["url"])
                        if s.accepts(n) and re.fullmatch(r"[\w.\-]{2,60}", n)), None)
        about = {"username": account[0], "site": account[1].name,
                 "url": account[1].profile_url(account[0])} if account else None
        name = (about["site"], about["username"].lower()) if about else _page_name(hit["url"])
        if name not in listed:  # one page has many addresses
            listed.add(name)
            copies.append({**hit, "account": about})
    copies.sort(key=lambda c: c["account"] is None)
    return {"copies": copies[:SHOWN], "compared": len(hits)}
