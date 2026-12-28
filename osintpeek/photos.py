"""Downloads the public profile pictures of confirmed accounts, when asked to."""

from __future__ import annotations

import asyncio
import ipaddress
import re
from pathlib import Path
from urllib.parse import quote

import httpx

from .files import make_private, write_file
from .models import Confidence, Result
from .net import random_headers
from .pictures import picture_hash
from .sites import network_of

MAX_BYTES = 10_000_000
# Sites whose normal answer leaves out the picture, with the page that has it. The first
# three are what these sites publish for showing a profile on other websites.
_PICTURE_PAGES = {
    "tiktok": "https://www.tiktok.com/embed/@{}",
    "instagram": "https://www.instagram.com/{}/embed/",
    "x (twitter)": "https://syndication.twitter.com/srv/timeline-profile/screen-name/{}",
    "pinterest": "https://www.pinterest.com/{}/"}
_PICTURE = re.compile(r'"(?:profile_pic_url|profile_image_url_https|image_medium_url)":"(https://[^"]+)"')
# Built for children: neither pictures nor e-mail addresses are collected there.
_CHILDREN = re.compile(r"\b(roblox|scratch|animal ?jam|neopets|webkinz|club ?penguin|kahoot|tinkercad)\b",
                       re.I)


# What a site shows for every account without a picture, or draws itself as a card for links.
_SITES_OWN = re.compile(r"//l-stat\.livejournal\.net/|/member/default\.\w+$|/opengraph-image|/og/player/|"
                        r"/(default|no|empty|blank)[_-]?(profile|avatar|user|userpic|photo|pic|picture)"
                        r"([_-]?(pic|picture|photo|image|icon))?\.\w+$", re.I)
# Heads of game figures: thousands of players have the same ones.
_FIGURES = re.compile(r"//([\w-]+\.)*(crafthead\.net|crafatar\.com|minotar\.net|mc-heads\.net|"
                      r"visage\.surgeplay\.com|textures\.minecraft\.net)/", re.I)


def avatar_of(result: Result) -> str:
    """The address of the account's picture, or "" if it only has one that the site gives to everybody."""
    url = result.metadata.get("avatar", "")
    return "" if _SITES_OWN.search(url.partition("?")[0]) else url


def shows_figure(result: Result) -> bool:
    return bool(_FIGURES.search(result.metadata.get("avatar", "")))


def for_children(site_name: str) -> bool:
    return bool(_CHILDREN.search(site_name))


def profile_pictures(results: list[Result], levels=(Confidence.CONFIRMED,)) -> list[tuple[Result, str]]:
    """One entry per picture. Normally only confirmed accounts: others may be strangers."""
    seen, out = set(), []
    for r in results:
        url = avatar_of(r)
        if r.confidence in levels and url and url not in seen \
                and not for_children(r.site):
            seen.add(url)
            out.append((r, url))
    return out


def may_have_picture(result: Result) -> bool:
    return not for_children(result.site) and bool(
        avatar_of(result) or result.site.lower() in _PICTURE_PAGES)


def picture_in_page(text: str, username: str) -> str:
    """The address of the owner's picture in the JSON inside a page, or ""."""
    text = re.sub(r'\\+(["/])', r"\1", re.sub(r"\\+u0026", "&", text))
    # Pages also hold other people's pictures: the username must be in the same JSON object.
    name = re.compile(rf'"(?:username|screen_name)":"{re.escape(username)}"', re.I)
    for m in _PICTURE.finditer(text):
        before = re.split(r"[{}]", text[max(0, m.start() - 3000):m.start()])[-1]
        after = re.split(r"[{}]", text[m.end():m.end() + 3000])[0]
        if name.search(before) or name.search(after):
            # The larger sizes of Pinterest and X
            return re.sub(r"_normal(?=\.\w+$)", "_400x400", m[1].replace("/75x75_RS/", "/280x280_RS/"))
    # TikTok's page has one picture and names the owner only in its address.
    found = re.search(r'"avatarThumbUrl":"(https://[^"]+)"', text)
    return found[1] if found else ""


async def find_pictures(results: list[Result], *, proxy: str | None = None, transport=None) -> None:
    """Fills in missing picture addresses. Done late, because some addresses expire."""
    slots = asyncio.Semaphore(4)

    async def one(client: httpx.AsyncClient, result: Result) -> None:
        page = _PICTURE_PAGES[result.site.lower()].format(quote(result.username, safe=""))
        try:
            async with slots:
                reply = await client.get(page, headers=random_headers())
            reply.raise_for_status()
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            return
        if url := picture_in_page(reply.text, result.username):
            result.metadata["avatar"] = url

    missing = [r for r in results if may_have_picture(r) and not avatar_of(r)]
    if missing:
        async with _client(proxy, transport) as client:
            await asyncio.gather(*(one(client, r) for r in missing))


def picture_of(result: Result, proxy: str | None = None, transport=None) -> tuple[str, bytes] | None:
    """One account's picture as (file ending, content), in memory only."""
    found = []

    async def keep(_: Result, data: bytes) -> None:
        found.append((_extension(data), data))

    async def run() -> None:
        await find_pictures([result], proxy=proxy, transport=transport)
        if url := avatar_of(result):
            await _fetch_all([(result, url)], keep, proxy, transport)

    asyncio.run(run())
    return found[0] if found else None


def file_stem(result: Result) -> str:
    return re.sub(r"[^\w.\-]+", "_", f"{result.site}_{result.username}").strip("._")[:100]


def _extension(data: bytes) -> str | None:
    """From the content itself: names and headers are chosen by the server."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return "avif" if data[4:12] in (b"ftypavif", b"ftypavis") else None


def public_host(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return "." in host and not network_of(host) and \
            not host.endswith((".local", ".internal", ".localhost", ".lan", ".home.arpa"))


async def _only_public_hosts(request: httpx.Request) -> None:
    """Picture URLs come from untrusted pages; keep them off the local network."""
    host = request.url.host
    if not public_host(host):
        raise httpx.RequestError(f"not a public host: {host}")


async def hash_pictures(results: list[Result], *, proxy: str | None = None, transport=None) -> None:
    """Fetch pictures into memory only, to compare them. Nothing is saved."""
    async def keep(result: Result, data: bytes) -> None:
        value = picture_hash(data)
        result.picture_hash = f"{value:032x}" if value is not None else ""

    await _fetch_all(profile_pictures(results), keep, proxy, transport)


def save_picture(result: Result, ending: str, data: bytes, directory: Path) -> Path:
    path = directory / f"{file_stem(result)}.{ending}"
    directory.mkdir(parents=True, exist_ok=True)
    make_private(directory)
    return write_file(path, data)


async def download(pictures: list[tuple[Result, str]], directory: Path, *,
                   proxy: str | None = None, transport=None) -> list[Path]:
    saved = []

    async def keep(result: Result, data: bytes) -> None:
        saved.append(save_picture(result, _extension(data), data, directory))

    await _fetch_all(pictures, keep, proxy, transport)
    return sorted(saved)


def _client(proxy: str | None, transport) -> httpx.AsyncClient:
    options = {"transport": transport} if transport else {"proxy": proxy}
    return httpx.AsyncClient(timeout=20, follow_redirects=True, max_redirects=5,
                             event_hooks={"request": [_only_public_hosts]}, **options)


async def _fetch_all(pictures, keep, proxy, transport) -> None:
    slots = asyncio.Semaphore(6)

    async def one(client: httpx.AsyncClient, result: Result, url: str) -> None:
        data = b""
        try:
            async with slots, client.stream("GET", url, headers=random_headers()) as reply:
                reply.raise_for_status()
                async for chunk in reply.aiter_bytes():
                    data += chunk
                    if len(data) > MAX_BYTES:
                        return
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            return
        if _extension(data):
            await keep(result, data)

    async with _client(proxy, transport) as client:
        await asyncio.gather(*(one(client, r, u) for r, u in pictures))
