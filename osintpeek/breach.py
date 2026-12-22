"""Asks Have I Been Pwned in which known data leaks the user's own address appears.

The service needs a personal key, which is bought there. It only names the leaks and
the kinds of data in them; the leaked data itself is never fetched.
"""

from __future__ import annotations

import os
import re
from html import unescape
from urllib.parse import quote

import httpx

from .i18n import t
from .mail import find_addresses

KEY_VARIABLE = "HIBP_API_KEY"
KEY_PAGE = "https://haveibeenpwned.com/API/Key"


def saved_key() -> str:
    return os.environ.get(KEY_VARIABLE, "").strip()


def check_breaches(address: str, key: str, *, proxy: str | None = None, transport=None) -> list[dict]:
    """The leaks, the newest first. Raises ValueError with an explanation."""
    address = address.strip()
    if find_addresses(address) != [address]:
        raise ValueError(t("invalid spelling"))
    if not re.fullmatch(r"[0-9A-Za-z]{16,64}", key):
        raise ValueError(t("This needs a key from {url}", url=KEY_PAGE))
    options = {"transport": transport} if transport else {"proxy": proxy}
    headers = {"User-Agent": "osintpeek", "hibp-api-key": key}
    try:
        with httpx.Client(timeout=20, headers=headers, **options) as client:
            reply = client.get(f"https://haveibeenpwned.com/api/v3/breachedaccount/{quote(address, safe='')}",
                               params={"truncateResponse": "false"})
    except httpx.HTTPError as exc:
        raise ValueError(t("no connection")) from exc
    if reply.status_code == 404:
        return []
    if reply.status_code in (401, 403):
        raise ValueError(t("The service did not accept the key"))
    if reply.status_code == 429:
        raise ValueError(t("Too many requests. Try again in a minute."))
    try:
        reply.raise_for_status()
        entries = [e for e in reply.json() if isinstance(e, dict)]
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise ValueError(t("unexpected answer")) from exc
    def plain(html: object) -> str:
        return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", str(html or ""))))[:600]

    found = [{"name": str(e.get("Title") or e.get("Name") or "?"), "date": str(e.get("BreachDate") or ""),
              "domain": str(e.get("Domain") or ""), "data": [str(d) for d in e.get("DataClasses") or []],
              "about": plain(e.get("Description")),
              "unverified": e.get("IsVerified") is False} for e in entries]
    return sorted(found, key=lambda e: e["date"], reverse=True)
