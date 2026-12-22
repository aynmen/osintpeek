"""Reads what a document says about itself: author, software, dates.

PDF, Word, Excel, PowerPoint and OpenDocument files. The text of the document is
not read, and nothing is sent anywhere.
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
import zipfile
from xml.etree import ElementTree

import httpx

from .i18n import t
from .net import FetchError, describe, random_headers
from .photos import _client, public_host
from .urls import host, split

MAX_BYTES = 30_000_000
_MAX_XML = 2_000_000
_OFFICE = {"creator": "author", "initial-creator": "author", "lastModifiedBy": "last edited by",
           "created": "created", "creation-date": "created", "modified": "changed", "date": "changed",
           "title": "title", "subject": "subject", "keywords": "keywords", "keyword": "keywords",
           "description": "comment", "Company": "company", "Manager": "manager",
           "Application": "software", "generator": "software", "Template": "template"}
_PDF = {"/Author": "author", "/Title": "title", "/Subject": "subject", "/Keywords": "keywords",
        "/Creator": "software", "/Producer": "PDF software", "/CreationDate": "created", "/ModDate": "changed",
        "/Company": "company", "/Manager": "manager", "/SourceModified": "source changed"}
FIELDS = tuple(dict.fromkeys([*_OFFICE.values(), *_PDF.values()]))


def read_document(data: bytes) -> dict[str, str]:
    """Raises ValueError if this is not a document of a known kind."""
    if len(data) > MAX_BYTES:
        raise ValueError(t("the file is larger than {n} MB", n=MAX_BYTES // 1_000_000))
    if b"%PDF-" in data[:1024]:
        facts = _pdf(data)
    elif data[:4] == b"PK\x03\x04":
        facts = _office(data)
    else:
        raise ValueError(t("not a PDF, Word, Excel, PowerPoint or OpenDocument file"))
    return {k: facts[k] for k in FIELDS if facts.get(k)}


def _tidy(value: object) -> str:
    text = "".join(c if c.isprintable() else " " for c in str(value or ""))
    return re.sub(r"\s+", " ", text).strip()[:300]


def _pdf(data: bytes) -> dict[str, str]:
    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError(t("the file needs a password"))
        info = reader.metadata or {}
        facts = {name: _tidy(info.get(key)) for key, name in _PDF.items()}
    except ValueError:
        raise
    except Exception as exc:  # damaged files fail inside pypdf in many ways
        raise ValueError(t("the file is damaged")) from exc
    for key in ("created", "changed", "source changed"):
        match = re.match(r"(?:D:)?(\d{4})(\d\d)?(\d\d)?(\d\d)?(\d\d)?", facts[key])
        if match:
            y, m, d, hh, mm = match.groups()
            facts[key] = "-".join(filter(None, (y, m, d))) + (f" {hh}:{mm}" if mm else "")
    return facts


def _office(data: bytes) -> dict[str, str]:
    facts: dict[str, str] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = [n for n in ("docProps/core.xml", "docProps/app.xml", "meta.xml") if n in archive.namelist()]
            if not names:
                raise ValueError(t("not a PDF, Word, Excel, PowerPoint or OpenDocument file"))
            for name in names:
                with archive.open(name) as f:
                    text = f.read(_MAX_XML + 1)
                # Office programs never write a DTD. In one, a few bytes can expand to gigabytes.
                if len(text) > _MAX_XML or b"<!" in text.replace(b"<!--", b""):
                    raise ValueError(t("the file is damaged"))
                for element in ElementTree.fromstring(text).iter():
                    tag = element.tag.rpartition("}")[2] if isinstance(element.tag, str) else ""
                    if name == "meta.xml" and tag == "creator":
                        field = "last edited by"  # OpenDocument uses the word for the last author
                    else:
                        field = _OFFICE.get(tag, "")
                    if field and _tidy(element.text):
                        facts.setdefault(field, _tidy(element.text))
    except (zipfile.BadZipFile, ElementTree.ParseError, RuntimeError, NotImplementedError, EOFError, KeyError,
            zipfile.LargeZipFile, OSError) as exc:
        raise ValueError(t("the file is damaged")) from exc
    except Exception as exc:
        if isinstance(exc, ValueError):
            raise
        raise ValueError(t("the file is damaged")) from exc  # such as zlib.error
    for key in ("created", "changed"):
        if match := re.match(r"(\d{4}-\d\d-\d\d)T(\d\d:\d\d)", facts.get(key, "")):
            facts[key] = " ".join(match.groups())
    return facts


def fetch_document(url: str, *, proxy: str | None = None, transport=None) -> bytes:
    if "://" not in url:
        url = "https://" + url
    if split(url).scheme not in ("http", "https") or not public_host(host(url)):
        raise ValueError(t("not a public web address: {url}", url=url[:200]))

    async def run() -> bytes:
        data = bytearray()
        async with _client(proxy, transport) as client, client.stream("GET", url, headers=random_headers()) as r:
            if r.status_code >= 400:
                raise FetchError(f"HTTP {r.status_code}")
            async for chunk in r.aiter_bytes():
                data.extend(chunk)
                if len(data) > MAX_BYTES:
                    break
        return bytes(data)

    try:
        return asyncio.run(run())
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise FetchError(describe(exc)) from exc
