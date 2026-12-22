"""Keeps confirmed profiles as evidence: the pages as they were sent, their pictures,
when each was fetched, and a SHA-256 checksum of every file.

Checksums show that nothing changed since the capture, but whoever holds the folder
could also write new checksums. So one "seal" covers all of them; noted elsewhere at
the time, for example in a message, it ties the folder to that moment.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx

from . import __version__
from .browser import BrowserUnavailable, take_screenshots
from .files import make_private, write_file
from .models import Confidence, Result
from .net import random_headers
from .photos import _client, _extension, file_stem, find_pictures, for_children, public_host

LIMIT = 60
MAX_PAGE = 5_000_000
_KEPT_HEADERS = ("date", "last-modified", "etag", "content-type", "server")
MANIFEST, SUMS = "manifest.json", "SHA256SUMS"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sum(path: Path) -> str:
    with path.open("rb") as f:
        digest = hashlib.sha256()
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    make_private(path.parent)
    write_file(path, data)


async def _download(client: httpx.AsyncClient, url: str) -> tuple[httpx.Response, bytes, bool]:
    data = b""
    async with client.stream("GET", url, headers=random_headers()) as reply:
        async for chunk in reply.aiter_bytes():
            data += chunk
            if len(data) > MAX_PAGE:
                return reply, data[:MAX_PAGE], True
    return reply, data, False


async def capture(results: list[Result], base: Path, *, proxies: list[str] = (), screenshots: bool = False,
                  on_done=lambda: None, transport=None) -> Path:
    """Write one capture to a new folder in `base` and return it."""
    wanted = accounts(results)
    folder = base / datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    folder.mkdir(parents=True)  # never an existing one: a capture is not changed afterwards
    make_private(base)
    make_private(folder)
    items = [{"site": r.site, "username": r.username, "url": r.url, "score": r.score, "files": []}
             for r in wanted]
    proxy = proxies[0] if proxies else None
    await find_pictures(wanted, proxy=proxy, transport=transport)
    slots = asyncio.Semaphore(6)

    async def one(client: httpx.AsyncClient, number: int, r: Result, item: dict) -> None:
        stem = f"{number:02}_{file_stem(r)}"
        async with slots:
            try:
                item["captured"] = _now()
                reply, data, cut = await _download(client, r.url)
                item |= {"status": reply.status_code, "final_url": str(reply.url),
                         "headers": {k: reply.headers[k] for k in _KEPT_HEADERS if k in reply.headers}}
                if cut:
                    item["cut_at_bytes"] = MAX_PAGE
                if reply.status_code < 400 and data:
                    name = f"pages/{stem}.html"
                    _write(folder / name, data)
                    item["files"].append(name)
            except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
                item["error"] = type(exc).__name__
            if url := r.metadata.get("avatar"):
                try:
                    reply, data, cut = await _download(client, url)
                    ending = None if cut or reply.status_code != 200 else _extension(data)
                    if ending:
                        name = f"pictures/{stem}.{ending}"
                        _write(folder / name, data)
                        item["files"].append(name)
                        item["picture_url"] = url
                except (httpx.HTTPError, httpx.InvalidURL, ValueError):
                    pass
        on_done()

    async with _client(proxy, transport) as client:
        await asyncio.gather(*(one(client, n, r, i) for n, (r, i) in
                               enumerate(zip(wanted, items, strict=True), 1)))
    note = ""
    if screenshots and wanted:
        targets = {f"{n:02}_{file_stem(r)}": (r, i) for n, (r, i) in
                   enumerate(zip(wanted, items, strict=True), 1)}
        try:
            for path in await take_screenshots([(k, r.url) for k, (r, _) in targets.items()],
                                               folder / "screenshots", public_host, proxies=proxies):
                if path.stem in targets:
                    targets[path.stem][1]["files"].append(f"screenshots/{path.name}")
        except BrowserUnavailable as exc:
            note = str(exc)
    files = {}
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        files[path.relative_to(folder).as_posix()] = {"sha256": _sum(path), "bytes": path.stat().st_size}
    manifest = {"tool": f"osintpeek {__version__}", "finished": _now(), "accounts": items, "files": files}
    if note:
        manifest["screenshots"] = note
    _write(folder / MANIFEST, (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode())
    sums = {**{k: v["sha256"] for k, v in files.items()}, MANIFEST: _sum(folder / MANIFEST)}
    _write(folder / SUMS, "".join(f"{v}  {k}\n" for k, v in sorted(sums.items())).encode())
    return folder


def accounts(results: list[Result]) -> list[Result]:
    return sorted((r for r in results if r.confidence is Confidence.CONFIRMED and not for_children(r.site)),
                  key=lambda r: (-r.score, r.site.lower(), r.username))[:LIMIT]


def seal(folder: Path) -> str:
    """One checksum over all the others."""
    return _sum(folder / SUMS)


def _listed(folder: Path) -> dict[str, str]:
    try:
        lines = (folder / SUMS).read_text("utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return {}
    pairs = [m.groups() for line in lines if (m := re.fullmatch(r"([0-9a-f]{64})  ([\w./\-]+)", line))]
    return {name: digest for digest, name in pairs if ".." not in name.split("/") and not name.startswith("/")}


def check(folder: Path) -> list[tuple[str, str]]:
    """(file, problem) for everything that differs from the time of the capture."""
    listed = _listed(folder)
    if not listed:
        return [(SUMS, "missing")]
    out = []
    for name, digest in listed.items():
        path = folder / name
        if not path.is_file():
            out.append((name, "missing"))
        elif _sum(path) != digest:
            out.append((name, "changed"))
    present = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    return out + [(name, "added") for name in sorted(present - set(listed) - {SUMS})]


def captures(scan: Path) -> list[dict]:
    """The captures of a saved scan, the newest first."""
    out = []
    for folder in sorted((scan / "evidence").glob("*Z"), reverse=True):
        if (folder / SUMS).is_file():
            problems = check(folder)
            out.append({"name": folder.name, "seal": seal(folder), "files": len(_listed(folder)) - 1,
                        "problems": [{"file": f, "problem": p} for f, p in problems]})
    return out


def remove(scan: Path) -> None:
    """Delete what `capture` wrote; files that somebody added stay."""
    for folder in (scan / "evidence").glob("*Z"):
        for name in [*_listed(folder), SUMS]:
            (folder / name).unlink(missing_ok=True)
        for directory in (*(folder / d for d in ("pages", "pictures", "screenshots")), folder):
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
    if (scan / "evidence").is_dir() and not any((scan / "evidence").iterdir()):
        (scan / "evidence").rmdir()
