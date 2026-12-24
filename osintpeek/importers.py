"""Converts the community databases to this tool's format.

WhatsMyName: CC BY-SA 4.0. Sherlock and Maigret: MIT.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from .sites import FULL, NORMAL, PLACEHOLDER, Site, SiteError

# ISO 3166 codes. Maigret mixes them with topics such as "3d" and "ai".
COUNTRIES = set("""ad ae af al am ar at au az ba bd be bg bh bo br by ca ch cl cn co cr cu cy cz de dk do dz ec
ee eg es et fi fr gb ge gh gr gt hk hn hr hu id ie il in iq ir is it jo jp ke kg kh kr kw kz lb lk lt lu lv ly ma
md me mk mm mn mt mx my ng ni nl no np nz om pa pe ph pk pl ps pt py qa ro rs ru sa sd se sg si sk sn sv sy th tj
tm tn tr tw tz ua ug us uy uz ve vn ye za""".split())
_ADULT_TAGS = {"porn", "erotic", "webcam", "nsfw", "xxx"}


def _list(value) -> list:
    return [] if value is None else list(value) if isinstance(value, (list, tuple)) else [value]


def convert_wmn(entries: list[dict]) -> list[Site]:
    """Convert WhatsMyName entries, skipping the ones that cannot be used."""
    sites = []
    for e in entries:
        try:
            probe = e["uri_check"].replace("{account}", PLACEHOLDER)
            codes = (e["e_code"], e["m_code"])
            sites.append(Site(
                name=e["name"],
                url=(e.get("uri_pretty") or e["uri_check"]).replace("{account}", PLACEHOLDER),
                probe_url=probe,
                category=e.get("cat", "other"),
                method="POST" if e.get("post_body") else "GET",
                body=(e.get("post_body") or "").replace("{account}", PLACEHOLDER) or None,
                headers=e.get("headers") or {},
                strip_chars=e.get("strip_bad_char") or "",
                present_status=[e["e_code"]],
                absent_status=[e["m_code"]],
                present_text=[e.get("e_string") or ""],
                absent_text=[e.get("m_string") or ""],
                # WhatsMyName codes describe the first response, not the last.
                follow_redirects=not any(300 <= c < 400 for c in codes),
                nsfw=e.get("cat") == "xx NSFW xx",
                disabled=e.get("valid") is False,
                known=e.get("known") or [],
            ))
        except (KeyError, TypeError, AttributeError, SiteError):
            continue
    return sites


def convert_sherlock(data: dict) -> list[Site]:
    sites = []
    for name, e in data.items():
        try:
            def fill(text: str) -> str:
                return text.replace("{}", PLACEHOLDER)

            payload = e.get("request_payload")
            sites.append(Site(
                name=name, url=fill(e["url"]), probe_url=fill(e.get("urlProbe") or ""),
                method="POST" if payload else "GET",
                body=fill(json.dumps(payload)) if payload else None,
                headers=e.get("headers") or {},
                username_regex=e.get("regexCheck"),
                absent_status=[404, 410, *_list(e.get("errorCode"))],
                absent_text=_list(e.get("errorMsg")),
                nsfw=bool(e.get("isNSFW")),
                known=_list(e.get("username_claimed")),
            ))
        except (KeyError, TypeError, AttributeError, SiteError):
            continue
    return sites


def convert_maigret(data: dict) -> list[Site]:
    engines = data.get("engines") or {}
    sites = []
    for name, entry in data["sites"].items():
        try:
            engine = entry.get("engine")
            e = {**(engines[engine].get("site") or {}), **entry} if engine else entry
            # Only usernames can be searched, not numeric IDs and the like.
            if e.get("type", "username") != "username" \
                    or e.get("protocol", "http") not in ("http", "", "tor", "i2p"):
                continue
            if e.get("activation") or e.get("requestPayload"):
                continue  # needs a session token or a special request

            def fill(text: str, e: dict = e) -> str:
                return (text.replace("{urlMain}", (e.get("urlMain") or "").rstrip("/"))
                        .replace("{urlSubpath}", e.get("urlSubpath") or ""))

            if re.search(r"//[^/]*\b[a-z2-7]{16}\.onion", fill(e["url"])):
                continue  # the short addresses stopped working in 2021
            tags = _list(e.get("tags"))
            by_text = e.get("checkType") == "message"
            sites.append(Site(
                name=name, url=fill(e["url"]), probe_url=fill(e.get("urlProbe") or ""),
                category=next((t for t in tags if len(t) > 2), "forum" if engine else "other"),
                countries=[t for t in tags if t in COUNTRIES],
                headers=e.get("headers") or {},
                username_regex=e.get("regexCheck"),
                present_status=[200, 403] if e.get("ignore403") and by_text else [200],
                present_text=_list(e.get("presenseStrs")) if by_text else [],
                absent_text=_list(e.get("absenceStrs")) if by_text else [],
                block_text=list(e.get("errors") or {}),
                nsfw=bool(_ADULT_TAGS & set(tags)),
                disabled=bool(e.get("disabled")),
                # Thousands of small forums share an engine; only "full" visits them.
                tier=FULL if engine and not e.get("alexaRank") else NORMAL,
                known=_list(e.get("usernameClaimed")),
            ))
        except (KeyError, TypeError, AttributeError, SiteError):
            continue
    return sites


_RAW = "https://raw.githubusercontent.com/"
SOURCES: dict[str, tuple[str, str, Callable[[dict], list[Site]]]] = {
    "whatsmyname": (_RAW + "WebBreacher/WhatsMyName/main/wmn-data.json", "CC BY-SA 4.0",
                    lambda data: convert_wmn(data["sites"])),
    "sherlock": (_RAW + "sherlock-project/sherlock/master/sherlock_project/resources/data.json",
                 "MIT", convert_sherlock),
    # sites.d is read in file-name order, so "z-" lets the more precise rules win.
    "z-maigret": (_RAW + "soxoj/maigret/main/maigret/resources/data.json", "MIT", convert_maigret),
}
