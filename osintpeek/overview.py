"""What a search found, in numbers: kinds of sites, and when accounts were made."""

from __future__ import annotations

import re
from collections import Counter

from .extract import ACTIVITY
from .models import Confidence, Result, Status

UNREACHABLE = "No site could be reached. Check the internet connection, and the proxy if you use one."


def unreachable(statuses: Counter) -> bool:
    """Whether nothing answered at all, which says nothing about the accounts."""
    return statuses["error"] > 0 and not set(statuses) - {"error", "needs_browser", "needs browser", "invalid"}


def timeline(results: list[Result]) -> list[dict]:
    """Dates that the profiles state, oldest first. Only confirmed accounts found
    under a username: a name search finds namesakes."""
    out = []
    for r in results:
        if r.confidence is not Confidence.CONFIRMED:
            continue
        for key in ("joined", "first archived"):
            match = re.search(r"\b(19[89]\d|20\d\d)(-\d\d-\d\d)?\b", r.facts.get(key, ""))
            if match:
                out.append({"date": match[0], "event": key, "site": r.site, "username": r.username,
                            "url": r.url})
    return sorted(out, key=lambda e: e["date"])


def activity(results: list[Result]) -> list[dict]:
    """Size and last sign of life of the accounts that state them, the largest first."""
    out = []
    for r in results:
        numbers = {k: r.facts[k] for k in ACTIVITY if r.facts.get(k)}
        if r.confidence is Confidence.CONFIRMED and numbers:
            out.append({"site": r.site, "username": r.username, "url": r.url, **numbers})
    return sorted(out, key=lambda a: (-int(a.get("followers", 0)), a["site"].lower()))


def by_username(names: list[str], results: list[Result], refused: Counter | None = None) -> list[dict]:
    """What a list of usernames led to, one entry for each, also for those without accounts."""
    if refused is None:
        refused = Counter(r.username for r in results
                          if r.status in (Status.BLOCKED, Status.NEEDS_BROWSER, Status.ERROR))
    found = Counter((r.username, r.confidence) for r in results if r.confidence)
    out = [{"username": n, "refused": refused[n], **{c.value: found[n, c] for c in Confidence}} for n in names]
    return sorted(out, key=lambda x: (-x["confirmed"], -x["probable"], -x["review"]))


def overview(results: list[Result]) -> dict:
    found = [r for r in results if r.status is Status.FOUND]
    kinds = Counter(r.category.lower() for r in found)
    return {"confirmed": sum(r.confidence is Confidence.CONFIRMED for r in found),
            "probable": sum(r.confidence is Confidence.PROBABLE for r in found),
            "review": sum(r.confidence is Confidence.REVIEW for r in results),
            "checked": len(results),
            "categories": [{"name": k, "count": n} for k, n in kinds.most_common()],
            "timeline": timeline(results), "activity": activity(results)}
