"""In which known data leaks the user's own address appears.

Without a key XposedOrNot and LeakCheck are asked, which are free. With a key, which is
bought there, Have I Been Pwned is asked instead. All of them only name the leaks and the
kinds of data in them; the leaked data itself is never fetched.
"""

from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from urllib.parse import quote

import httpx

from .i18n import t
from .mail import find_addresses

KEY_VARIABLE = "HIBP_API_KEY"
KEY_PAGE = "https://haveibeenpwned.com/API/Key"


def saved_key() -> str:
    return os.environ.get(KEY_VARIABLE, "").strip()


def _exposed(client: httpx.Client, address: str) -> list[dict]:
    """XposedOrNot. It names the leaks; what was in them stands in its public list."""
    reply = client.get(f"https://api.xposedornot.com/v1/check-email/{quote(address, safe='@')}")
    if reply.status_code == 404:
        return []
    reply.raise_for_status()
    names = [n for group in reply.json().get("breaches") or [] for n in group if isinstance(n, str)]
    if not names:
        return []
    about = {}
    try:
        listed = client.get("https://api.xposedornot.com/v1/breaches").raise_for_status().json()
        about = {b["breachID"]: b for b in listed["exposedBreaches"]}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        pass  # the names alone are an answer
    return [{"name": n, "date": str(b.get("breachedDate") or "")[:10], "domain": str(b.get("domain") or ""),
             "data": [str(d) for d in b.get("exposedData") or []],
             "about": str(b.get("exposureDescription") or "")[:600], "unverified": b.get("verified") is False}
            for n in names for b in [about.get(n, {})]]


def _leakcheck(client: httpx.Client, address: str) -> list[dict]:
    reply = client.get("https://leakcheck.io/api/public", params={"check": address})
    reply.raise_for_status()
    data = reply.json()
    if data.get("success") is not True:
        if data.get("error") == "Not found":
            return []
        raise ValueError("unexpected answer")
    out = []
    for source in data.get("sources") or []:
        date = str(source.get("date") or "")
        out.append({"name": str(source["name"]), "date": date if re.match(r"\d{4}", date) else "", "domain": "",
                    "data": [], "about": "", "unverified": False})
    return out


def _year(leak: dict) -> int:
    return int(leak["date"][:4]) if re.match(r"[0-9]{4}", leak["date"]) else 0


def _free(address: str, options: dict) -> list[dict]:
    """Both free services together; one answer is enough."""
    def ask(service) -> list[dict] | None:
        try:
            with httpx.Client(timeout=20, headers={"User-Agent": "osintpeek"}, follow_redirects=True,
                              **options) as client:
                return service(client, address)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return None

    with ThreadPoolExecutor(2) as pool:
        answers = [a for a in pool.map(ask, (_exposed, _leakcheck)) if a is not None]
    if not answers:
        raise ValueError(t("The free services do not answer now. Try again in a minute."))

    def base(leak: dict) -> str:
        return re.sub(r"\.(com|net|org)$|-(19|20)\d\d$|[^\w.-]|_", "", leak["name"].lower())

    out: list[dict] = []
    for answer in answers:
        # The services date the same leak a little differently, but one site may have leaked twice.
        known = [(base(k), _year(k)) for k in out]
        out += [leak for leak in answer if not any(
            name == base(leak) and (not year or not _year(leak) or abs(year - _year(leak)) < 2)
            for name, year in known)]
    return sorted(out, key=lambda e: e["date"], reverse=True)


def check_breaches(address: str, key: str, *, proxy: str | None = None, transport=None) -> list[dict]:
    """The leaks, the newest first. Raises ValueError with an explanation."""
    address = address.strip()
    if find_addresses(address) != [address]:
        raise ValueError(t("invalid spelling"))
    if not key:
        return _free(address, {"transport": transport} if transport else {"proxy": proxy})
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
