"""Answers that look like a page but say nothing about a person: parked domains, empty
pages, bare login forms and "not found" pages with status 200.

They are taken out of the results, not forgotten: the reason stays with the check, and
the interface lists what was filtered. A confirmed account is never touched, because
there the site itself has told a real name from a made-up one.
"""

from __future__ import annotations

import re

from .models import Confidence, Response, Result, Status
from .urls import host
from .verifier import page_facts

PARKED = re.compile(
    r"domain (is|may be) for sale|buy this domain|this domain is parked|parked (free|domain)|"
    r"sedoparking|parkingcrew|hugedomains\.com|\bdan\.com|bodis\.com|afternic\.com|domain has expired|"
    r"default web (site )?page|welcome to nginx|apache2? (ubuntu |debian )?default page|<h1>\s*it works!", re.I)
_PARKING_HOST = re.compile(r"(^|\.)(sedoparking|sedo|parkingcrew|hugedomains|dan|bodis|afternic|parklogic|"
                           r"above|undeveloped)\.com$")
_LOGIN = re.compile(r"\b(log|sign)[ -]?(in|on|up)\b|\bregister\b|create (an )?account|authentication required|"
                    r"تسجيل الدخول|se connecter|connexion|iniciar sesión|anmelden|войти", re.I)
_PASSWORD = re.compile(r"<input\b[^>]*\btype\s*=\s*[\"']?password", re.I)

REASONS = ("parked_domain", "empty_page", "login_form", "soft_404_page", "name_not_shown")
SHORT = 4000  # characters of text. A long page that mentions a parking service is no parked domain


def find_noise(result: Result, response: Response) -> str:
    """Why this answer is noise, or an empty text."""
    text, reasons = response.text, set(result.reasons)
    if _PARKING_HOST.search(host(response.url)):
        return "parked_domain"
    if "present_text" in reasons:  # the site's own proof of an account
        return ""
    # A site that says "no" to a made-up name and "yes" to this one has answered, however bare its page.
    answered = "control_absent" in reasons
    if not answered and (not text.strip() or re.fullmatch(r"\s*(\{\s*\}|\[\s*\]|null)\s*", text)):
        return "empty_page"
    if text.lstrip()[:1] != "<":
        return ""
    page = page_facts(text)
    if page.text_length < SHORT and PARKED.search(text[:50_000]):
        return "parked_domain"
    if "soft_404_heading" in reasons and result.status is Status.UNCERTAIN:
        return "soft_404_page"
    if answered or "username_on_page" in reasons:
        return ""
    # Some sites ask for the name first and show no password field yet.
    if _PASSWORD.search(text) and _LOGIN.search(f"{page.title}\n{page.h1}") or _LOGIN.fullmatch(page.h1.strip()):
        return "login_form"
    described = any(page.meta.get(k) for k in ("og:title", "og:description", "description"))
    if page.text_length < 40 and not described and not page.scripts:
        return "empty_page"
    return ""


def filter_noise(result: Result, response: Response) -> Result:
    """Takes a doubtful hit out of the results if its page is noise."""
    if result.status not in (Status.FOUND, Status.UNCERTAIN) or result.confidence is Confidence.CONFIRMED:
        return result
    why = find_noise(result, response)
    if why:
        # A login form hides the answer; the others are no answer at all.
        _drop(result, Status.BLOCKED if why == "login_form" else Status.ERROR, why)
        result.metadata = {}
    return result


def _drop(result: Result, status: Status, why: str) -> None:
    result.status, result.confidence, result.score, result.name_match = status, None, 0, None
    result.reasons.append(why)


def require_name(result: Result) -> Result:
    """In a search for a full name a guessed username proves nothing. Its account counts
    only if the page shows the whole name."""
    if result.confidence is not None and result.name_match is not True:
        _drop(result, Status.NOT_FOUND, "name_not_shown")
    return result


def is_noise(result: Result) -> bool:
    return result.confidence is None and any(r in REASONS for r in result.reasons)


def why_noise(result: Result) -> str:
    return next((r for r in reversed(result.reasons) if r in REASONS), "")
