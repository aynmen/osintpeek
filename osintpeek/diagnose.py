"""Explains the answer of one site: which rule applied, and what to do about it."""

from __future__ import annotations

from .engine import Scanner
from .models import Result, Status
from .net import HttpFetcher
from .sites import Site

_ADVICE = {
    "fine": "The rule works: it finds a known account and rejects a made-up name.",
    "blocked": "The site refuses automatic requests from here. Try --browser, a proxy, or later.",
    "browser": "The site shows its pages only to a browser. Try --browser.",
    "same": "The site gives the same answer for any name, so it cannot be used for now.",
    "gone": "The server is gone or cannot be reached from here.",
    "lost": "The known test account was not found: the account was deleted or the site has changed.",
    "unsure": "The site answered, but nothing in the page proves the account.",
    "unknown": "No test account is known for this site. Give one with --username.",
}


def verdict(result: Result | None) -> str:
    if result is None:
        return "unknown"
    if result.status is Status.FOUND:
        return "fine" if "control_absent" in result.reasons else "unsure"
    if {"same_as_control", "control_also_matched"} & set(result.reasons):
        return "same"
    return {Status.BLOCKED: "blocked", Status.NEEDS_BROWSER: "browser", Status.ERROR: "gone",
            Status.NOT_FOUND: "lost"}.get(result.status, "unsure")


async def explain(site: Site, http: HttpFetcher, username: str = "") -> dict:
    """Checks the site's known accounts, until one works, and the given name."""
    scanner = Scanner(http, concurrency=1)
    known = None
    for name in site.known[:3]:
        known = await scanner.check(site, name)
        if known.status is Status.FOUND:
            break
    own = await scanner.check(site, username) if username else None
    result = verdict(known if known else own)
    rule = {"exists if HTTP": ", ".join(map(str, site.present_status)),
            "exists if the page contains": " / ".join(site.present_text),
            "missing if HTTP": ", ".join(map(str, site.absent_status)),
            "missing if the page contains": " / ".join(site.absent_text)}
    return {"site": site.name, "url": site.url, "asked": site.probe_url, "disabled": site.disabled,
            "rule": {k: v for k, v in rule.items() if v}, "verdict": result, "advice": _ADVICE[result],
            "known": known, "own": own}
