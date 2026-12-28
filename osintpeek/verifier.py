"""Decides whether a response proves that an account exists.

Pure logic with no network access. `verify` runs the layers in order: block and
challenge pages, "no such user" markers, status codes, redirects, then a score
for whatever is left. `apply_control` then compares a hit with the same site's
answer for a random username that should not exist.
"""

from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from html import unescape
from html.parser import HTMLParser
from urllib.parse import unquote

from .models import Confidence, Response, Result, Status
from .names import shows_name
from .sites import PLACEHOLDER, Site
from .urls import join, split

CONFIRMED_AT, PROBABLE_AT = 70, 45

UNREADABLE = (Status.BLOCKED, Status.NEEDS_BROWSER, Status.ERROR)
BLOCK_STATUS = {401, 403, 405, 406, 407, 418, 429, 451, 503, 999}
CHALLENGE_TITLE = re.compile(
    r"just a moment|attention required|are you (a )?(human|robot)|verify (that )?you are|"
    r"security (check|verification)|access (to this page has been )?denied|captcha|"
    r"checking your browser|one more step|pardon our interruption|unusual traffic|"
    r"client challenge|bot verification|security measure|making sure you.{1,6}re not a bot|validating browser|"
    r"checking if you are a bot|human verification|one moment, please", re.I)
LOGIN_HOST = re.compile(r"^(sso|login|signin|auth|passport|accounts?)\.", re.I)
# Only strings that belong to interstitials. Ordinary pages embed reCAPTCHA too.
CHALLENGE_BODY = (
    "/cdn-cgi/challenge-platform/h/", "cf-chl-", "_cf_chl_opt", "px-captcha",
    "geo.captcha-delivery.com", "awswafcaptcha", "_incapsula_resource", "sgcaptcha",
    "/_fs-ch-", 'data-template="public:andy_human_verification"',
)
LOGIN_PATH = re.compile(
    r"/(log[-_]?in|sign[-_]?in|sign[-_]?up|auth|register|accounts?/login|authwall|"
    r"session/new|checkpoint)(/|\.|$)", re.I)
SOFT_404 = re.compile(
    r"\b404\b|(page|user|profile|account|member|channel|blog)( was| is|'s)? ?"
    r"(not found|doesn.t exist|does not exist|could not be found|unavailable|not available)|"
    r"\bnot found\b|no such (user|page|account)|"
    r"(can.t|cannot|couldn.t|could not) (find|be found)|nothing (here|found)|"
    r"page (isn.t|is not) available|الصفحة غير موجودة|page introuvable|"
    r"seite nicht gefunden|página no encontrada|страница не найдена|\A\s*error( page)?\s*$", re.I | re.M)

_AVATAR_KEYS = ("avatar_url", "avatar", "profile_image", "profile_image_url", "icon_img", "picture")
_NAME_KEYS = ("display_name", "displayName", "name", "full_name", "fullname")
_BIO_KEYS = ("bio", "about", "description", "summary")


class _PageParser(HTMLParser):
    """Collects title, meta tags, canonical URL, h1 and the amount of text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title, self.h1, self.canonical = "", "", ""
        self.meta: dict[str, str] = {}
        self.text_length, self.scripts = 0, 0
        self._open: str | None = None

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag in ("title", "h1", "script", "style"):
            # SVG icons have their own <title>; only the first one is the page's.
            self._open = None if tag == "title" and self.title else tag
            self.scripts += tag == "script"
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and a.get("content"):
                self.meta.setdefault(key, a["content"].strip())
        elif tag == "link" and "canonical" in a.get("rel", "").lower().split():
            self.canonical = self.canonical or a.get("href", "")

    def handle_endtag(self, tag):
        if tag == self._open:
            self._open = None

    def handle_data(self, data):
        if self._open == "title":
            self.title += data
        elif self._open not in ("script", "style"):
            self.text_length += len(data.strip())
            if self._open == "h1":
                self.h1 += data


def page_facts(text: str) -> _PageParser:
    parser = _PageParser()
    try:
        parser.feed(text[:400_000])
    except (AssertionError, ValueError):  # malformed markup: keep what was read
        pass
    return parser


def _first_string(data: dict, keys: tuple[str, ...]) -> str:
    return next((data[k] for k in keys if isinstance(data.get(k), str) and data[k]), "")


def _find_profile_object(data: object) -> dict:
    """The first object, at most three levels down, that has a profile-like key."""
    level = [data]
    for _ in range(4):
        following: list = []
        for item in level:
            if isinstance(item, dict):
                if any(_first_string(item, k) for k in (_AVATAR_KEYS, _NAME_KEYS, _BIO_KEYS)):
                    return item
                following += item.values()
            elif isinstance(item, list):
                following += item[:3]
        level = following
    return {}


def extract_metadata(response: Response) -> dict[str, str]:
    text = response.text.lstrip()
    raw: dict[str, str] = {}
    if text[:1] in ("{", "["):
        try:
            profile = _find_profile_object(json.loads(text))
        except (ValueError, RecursionError):
            profile = {}
        raw = {"name": _first_string(profile, _NAME_KEYS),
               "description": _first_string(profile, _BIO_KEYS),
               "avatar": _first_string(profile, _AVATAR_KEYS)}
    elif "<" in text:
        page = page_facts(text)
        raw = {"title": page.title or page.meta.get("og:title", ""),
               "name": page.meta.get("og:title", ""),
               "description": page.meta.get("og:description") or page.meta.get("description", ""),
               "avatar": page.meta.get("og:image") or page.meta.get("twitter:image", "")}
    out = {k: re.sub(r"\s+", " ", v).strip()[:300] for k, v in raw.items() if k != "avatar"}
    if raw.get("avatar"):
        avatar = join(response.url, raw["avatar"].strip())
        if avatar:
            out["avatar"] = avatar
    return {k: v for k, v in out.items() if v}


def visible_text(html: str) -> str:
    """Roughly what a reader sees, with the entities decoded."""
    text = html[:1_000_000]
    if text.lstrip()[:1] == "<":
        text = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1\s*>|<!--.*?-->|<[^>]*>", " ", text)
    return unescape(text)


def used_up(headers) -> bool:
    """The site counts requests, as GitHub does by the hour, and this computer has none left."""
    return str(headers.get("x-ratelimit-remaining", "")).strip() == "0"


def is_challenge(response: Response) -> bool:
    if "challenge" in response.headers.get("cf-mitigated", ""):
        return True
    if response.headers.get("x-amzn-waf-action") in ("challenge", "captcha"):
        return True
    head = response.text[:200_000]
    title = re.search(r"<title[^>]*>(.*?)</title>", head, re.I | re.S)
    if title and CHALLENGE_TITLE.search(title.group(1)):
        return True
    if response.status == 200 and len(response.text) > 60_000:
        return False  # a full page that merely loads a bot-detection script
    lowered = head.lower()
    return any(marker in lowered for marker in CHALLENGE_BODY)


def _redirect_kind(response: Response, username: str) -> str | None:
    """"login", "home", "custom_domain", "elsewhere", or None if not redirected."""
    target = response.url
    if 300 <= response.status < 400:
        target = join(response.url, response.headers.get("location", "")) or response.url
    old, new = split(response.requested_url), split(target)
    old_path, new_path = (unquote(p.path).lower().rstrip("/") for p in (old, new))
    old_host, new_host = ((p.hostname or "").removeprefix("www.") for p in (old, new))
    if (old_host, old_path) == (new_host, new_path):
        return None  # http->https, www, or trailing slash
    if LOGIN_PATH.search(new.path) and not LOGIN_PATH.search(old.path) \
            or LOGIN_HOST.search(new_host) and not LOGIN_HOST.search(old_host):
        return "login"
    if re.fullmatch(r"(/[a-z]{2}([-_][a-z]{2})?)?(/(home|index)(\.\w+)?)?", new_path):
        # user.example.com -> user.com is a blog with its own domain, while
        # user.example.com -> example.com is the platform's front page.
        if not old_path and not old_host.endswith("." + new_host):
            return "custom_domain"
        # medium.com/@user -> user.medium.com is the profile, not a front page.
        if _mentions(username, new_host):
            return None
        same_site = old_host.split(".")[-2:] == new_host.split(".")[-2:]
        return "home" if same_site else "elsewhere"
    return "elsewhere"


def _mentions(username: str, text: str) -> bool:
    return bool(re.search(rf"(?<![\w-]){re.escape(username)}(?![\w-])", unquote(text), re.I))


def _set_score(result: Result, score: int) -> None:
    if "control_absent" not in result.reasons or "username_not_in_page" in result.reasons:
        # "Confirmed" needs both: the site rejects a made-up name, and the page
        # really is about this username.
        score = min(score, CONFIRMED_AT - 1)
    result.score = max(0, min(100, score))
    if result.score >= CONFIRMED_AT:
        result.status, result.confidence = Status.FOUND, Confidence.CONFIRMED
    elif result.score >= PROBABLE_AT:
        result.status, result.confidence = Status.FOUND, Confidence.PROBABLE
    else:
        result.status, result.confidence = Status.UNCERTAIN, Confidence.REVIEW


def _any_in(markers: list[str], site: Site, username: str, page: str) -> bool:
    """Is one of these in the page? A marker can name the user: '"id":"{username}"'."""
    name = site._clean(username)
    return any(marker.replace(PLACEHOLDER, spelling).lower() in page for marker in markers
               for spelling in ({name, json.dumps(name)[1:-1]} if PLACEHOLDER in marker else {""}))


def _is_list(body: str) -> bool:
    try:
        return isinstance(json.loads(body), list)
    except (ValueError, RecursionError):
        return False


def verify(site: Site, username: str, response: Response, full_name: str | None = None) -> Result:
    result = Result(username, site.name, site.profile_url(username), Status.UNCERTAIN,
                    category=site.category, http_status=response.status)

    def done(status: Status, reason: str) -> Result:
        result.status = status
        result.reasons.append(reason)
        return result

    status, body = response.status, response.text
    lowered = body.lower()
    present = _any_in(site.present_text, site, username, lowered)
    absent = (_any_in(site.absent_text, site, username, lowered)
              or body.strip() in site.absent_body
              # a list of the names that begin like this one, without this one
              or not present and any(PLACEHOLDER in t for t in site.present_text) and _is_list(body))
    if absent and site.absent_wins:
        present = False
    status_present = status in site.present_status
    status_absent = status in site.absent_status
    refused = "limit_reached" if status in (403, 429) and used_up(response.headers) else f"http_{status}"

    # Layer 1: a page that says nothing about the account either way.
    if not present and not absent and is_challenge(response):
        return done(Status.NEEDS_BROWSER, "challenge_page")

    # Layer 2: the site's own "no such user" marker (soft 404).
    if absent and not present:
        return done(Status.NOT_FOUND, "absent_text")

    if not present and any(t.lower() in lowered for t in site.block_text):
        return done(Status.BLOCKED, "search_unavailable")
    if not present and site.present_text and status in BLOCK_STATUS and not status_absent:
        return done(Status.BLOCKED, refused)

    # Layer 3: status codes.
    if status_absent and not status_present:
        if status in BLOCK_STATUS and site.absent_text:
            return done(Status.BLOCKED, refused)  # expected marker is missing
        return done(Status.NOT_FOUND, f"http_{status}")
    if not status_present:
        if status in (404, 410):
            return done(Status.NOT_FOUND, f"http_{status}")
        if status in BLOCK_STATUS:
            return done(Status.BLOCKED, refused)
        if status >= 500:
            return done(Status.ERROR, f"http_{status}")

    # Layer 4: redirects.
    redirect = _redirect_kind(response, username)
    if not present and redirect == "login":
        return done(Status.NOT_FOUND, "redirect_login") if site.login_decides else \
            done(Status.BLOCKED, "login_wall")
    if not present and redirect == "home":
        return done(Status.NOT_FOUND, "redirect_home")

    if site.marker_decides and status_present and not present:
        return done(Status.NOT_FOUND, "present_text_missing")

    # Layer 5: score the remaining evidence.
    score = 0

    def add(points: int, reason: str) -> None:
        nonlocal score
        score += points
        result.reasons.append(reason)

    if status_present:
        add(20, f"http_{status}")
    else:
        add(-20, f"unexpected_http_{status}")
    if present:
        add(35, "present_text")
    elif site.present_text:
        add(-15, "present_text_missing")
    if absent:
        add(-30, "conflicting_markers")
    elif site.absent_text or site.absent_body:
        add(10, "no_absent_text")

    if redirect == "elsewhere" and not present and not _mentions(username, response.url):
        add(-25, "redirect_elsewhere")
    elif redirect == "custom_domain":
        add(-5, "custom_domain")

    result.metadata = extract_metadata(response)
    is_html = lowered.lstrip()[:1] == "<"
    if is_html:
        page = page_facts(body)
        if not present and SOFT_404.search(f"{page.title}\n{page.h1}"):
            add(-40, "soft_404_heading")
        # Not og:url/canonical: many sites echo the requested URL even on errors.
        identity = " ".join([page.title, page.h1, page.meta.get("og:title", "")])
    else:
        identity = body[:20_000]
    if _mentions(username, identity):
        add(15, "username_on_page")
    elif not _mentions(site._clean(username), body):
        result.reasons.append("username_not_in_page")

    if full_name:
        result.name_match = shows_name(full_name, [v for k, v in result.metadata.items() if k != "avatar"])
    _set_score(result, score)
    return result


def _normalised(response: Response, username: str) -> str:
    text = re.sub(re.escape(username), "\0", response.text[:200_000], flags=re.I)
    return re.sub(r"\s+|[0-9a-f]{16,}|\d+", " ", text)  # drop tokens and counters


def _same_page(a: Response, a_user: str, b: Response, b_user: str) -> bool:
    if a.status != b.status:
        return False
    x, y = _normalised(a, a_user), _normalised(b, b_user)
    if x == y:
        return True
    if not x or not y or min(len(x), len(y)) / max(len(x), len(y)) < 0.95:
        return False
    # Line-level comparison: character-level would be quadratic on real pages.
    matcher = SequenceMatcher(None, re.split(r"[<>]", x), re.split(r"[<>]", y), autojunk=False) \
        if len(x) < 60_000 else None
    return matcher is not None and matcher.quick_ratio() > 0.985 and matcher.ratio() > 0.985


def apply_second_look(site: Site, result: Result, again: Response | None,
                      control_name: str, control: Response | None) -> Result:
    """Keep a hit only if repeating the requests gives the same answers."""
    if again is None or verify(site, result.username, again).status in UNREADABLE:
        result.reasons.append("repeat_failed")
        _set_score(result, min(result.score, CONFIRMED_AT - 1))
        return result
    stable = verify(site, result.username, again).status in (Status.FOUND, Status.UNCERTAIN)
    if control is not None and "control_absent" in result.reasons:
        stable = stable and verify(site, control_name, control).status in (
            Status.NOT_FOUND, *UNREADABLE)
    result.reasons.append("repeat_agrees" if stable else "unstable_answer")
    _set_score(result, result.score if stable else min(result.score, PROBABLE_AT - 1))
    return result


def without_control(result: Result) -> Result:
    """The comparison request failed, so an unusual page may just be a site that
    answers everybody alike."""
    result.reasons.append("control_unavailable")
    trusted = "username_on_page" in result.reasons
    _set_score(result, result.score if trusted else min(result.score, PROBABLE_AT - 1))
    return result


def _no_answer(result: Result) -> None:
    """The site treats a made-up name just like this one. That is no weak sign of an
    account but no sign at all, so there is nothing for a person to review."""
    result.status, result.confidence, result.score = Status.ERROR, None, 0


def apply_control(
    site: Site, result: Result, response: Response,
    control_name: str, control: Response,
) -> Result:
    """Adjust a hit using the site's answer for a username that should not exist."""
    if result.status not in (Status.FOUND, Status.UNCERTAIN):
        return result
    verdict = verify(site, control_name, control)
    # Whatever the site also shows for a nonexistent user is not about this user.
    for key, value in extract_metadata(control).items():
        if result.metadata.get(key) == value:
            del result.metadata[key]

    if verdict.status is Status.NOT_FOUND:
        result.reasons.append("control_absent")
        score = result.score + 35
        if "present_text_missing" in result.reasons:
            # Without the site's own proof of existence, a differing answer may
            # just mean the site is flaky.
            score = min(score, PROBABLE_AT - 1)
        _set_score(result, score)
    elif verdict.status in UNREADABLE:
        result.reasons.append("control_inconclusive")
        if "username_on_page" not in result.reasons:
            _set_score(result, min(result.score, PROBABLE_AT - 1))
    elif _same_page(response, result.username, control, control_name):
        page = page_facts(response.text)
        if site.requires_browser and response.status == control.status == 400:
            # It turns everybody away, also from pages that exist.
            result.status, result.confidence, result.score = Status.BLOCKED, None, 0
            result.reasons = ["refuses_everybody"]
        elif page.scripts and page.text_length < 400:
            # An empty application shell: the content only exists after JavaScript.
            result.status, result.confidence, result.score = Status.NEEDS_BROWSER, None, 0
            result.reasons.append("javascript_required")
        else:
            result.reasons.append("same_as_control")
            _no_answer(result)
    elif verdict.score >= result.score:
        # The site "finds" anybody, so its rule proves nothing.
        result.reasons.append("control_also_matched")
        if {"username_on_page", "present_text"} & set(result.reasons):
            _set_score(result, min(result.score, 30))
        else:
            _no_answer(result)
    else:
        result.reasons.append("control_differs")
        _set_score(result, result.score + 15)
    return result
