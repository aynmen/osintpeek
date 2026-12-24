"""Leads that a profile itself gives: handles, links and distinctive phrases of its bio.

A handle in a bio is often a friend, an employer or a project. So only what names its
platform ("ig: jane") is checked by itself, and only on that platform. Everything else
is offered to a person, who decides with one click.
"""

from __future__ import annotations

import re
from collections import defaultdict

from .mail import find_addresses
from .models import Result
from .urls import host, split

_PLATFORMS = {
    "https://www.instagram.com/{}": "instagram|insta|ig|انستقرام|انستجرام|انستا",
    "https://x.com/{}": "twitter|x|تويتر", "https://t.me/{}": "telegram|tg|تليجرام|تلجرام|تيليجرام",
    "https://github.com/{}": "github|gh", "https://www.tiktok.com/@{}": "tiktok|tt|تيك توك",
    "https://www.youtube.com/@{}": "youtube|yt|يوتيوب",
    "https://www.snapchat.com/add/{}": "snapchat|snap|سناب شات|سناب",
    "https://www.reddit.com/user/{}": "reddit", "https://www.twitch.tv/{}": "twitch",
    "https://www.facebook.com/{}": "facebook|fb|فيسبوك", "https://www.linkedin.com/in/{}": "linkedin",
    "https://www.pinterest.com/{}": "pinterest", "https://medium.com/@{}": "medium",
}
_NAME = r"([A-Za-z0-9_][A-Za-z0-9_.\-]{1,38}[A-Za-z0-9_])"
# The platform needs a colon or an @ behind it: "github stars" names nobody.
_STATED = [(re.compile(rf"(?<![\w@./])(?:{names})\s*(?:[:：]\s*@?|@|\s@){_NAME}(?![\w/]|://|\.\w)", re.I), url)
           for url, names in _PLATFORMS.items()]
_HANDLE = re.compile(rf"(?<![\w@./:])@{_NAME}(?![\w@/]|\.\w)")
_URL = re.compile(r"https?://[^\s\"'<>\\،]+|(?<![\w@./])(?:[a-z0-9\-]+\.)+"
                  r"(?:com|net|org|io|dev|me|co|app|xyz|info|tv|gg|ee|bio|link|page|blog|social|ai|sa|ae|eg)"
                  r"(?:/[^\s\"'<>\\،]*)?(?![\w@])", re.I)
_PHONE_LINK = re.compile(r"^(tel:|sms:)|^https?://(www\.)?(wa\.me|api\.whatsapp\.com|chat\.whatsapp\.com)/", re.I)
_STOP = set("""a about all am an and are as at be but by for from good have hello her here hey hi his i in is it
just life like living love lover me more my not of on one only or our she so that the their them they this to
too up us we welcome what when who will with you your official account page follow contact business inquiries dm
new videos every day people world best link below check out user profile member since joined
في من على عن الى إلى أنا انا هذا هذه مع او أو ما لا يا كل حساب الرسمي للتواصل""".split())


def _clean_link(url: str) -> str:
    url = url.rstrip(".,;:!?)]}")
    url = url if "://" in url else "https://" + url
    return url if host(url) and split(url).scheme in ("http", "https") and not _PHONE_LINK.match(url) else ""


def stated_links(text: str) -> list[str]:
    """Web addresses in a text, also for accounts written as "platform: name"."""
    out = [_clean_link(m[0]) for m in _URL.finditer(text)]
    out += [url.format(m[1]) for pattern, url in _STATED for m in pattern.finditer(text)]
    return list(dict.fromkeys(u for u in out if u))[:10]


def handles(text: str, own: str = "") -> list[str]:
    """@names in a text, without its owner's."""
    found: dict[str, str] = {}
    for match in _HANDLE.finditer(text):
        if match[1].lower() != own.lower():
            found.setdefault(match[1].lower(), match[1])
    return list(found.values())[:8]


def phrases(text: str, limit: int = 2) -> list[str]:
    """Parts of a bio that few other people would write the same way."""
    for pattern in (_URL, *(p for p, _ in _STATED), _HANDLE):
        text = pattern.sub("|", text)
    for address in find_addresses(text):
        text = text.replace(address, "|")
    ranked = []
    for part in re.split(r"[\n|•·,،;؛!?؟()\[\]{}<>\"“”«»/\\]+|\.(?:\s|$)|\s[-–—]\s", text):
        words = re.findall(r"[\w'’+#&-]+", part)
        telling = [w for w in words if len(w) > 2 and w.lower() not in _STOP and not w.isdigit()]
        if 3 <= len(words) and len(telling) >= 3 and len(telling) * 2 >= len(words):
            words = words[:9]
            while words[-1].lower() in _STOP:
                words.pop()
            ranked.append((-sum(map(len, telling)), " ".join(words)))
    return list(dict.fromkeys(p for _, p in sorted(ranked, key=lambda r: r[0])))[:limit]


def bio_of(result: Result) -> str:
    """What the owner wrote. The description of a web page is mostly the site's own text."""
    about = result.metadata.get("description", "") if "name_search" in result.reasons else ""
    return result.facts.get("bio") or about


def _same(url: str) -> str:
    """One spelling for addresses that lead to the same page."""
    return re.sub(r"^https?://(www\.)?", "", url.lower()).rstrip("/")


def leads_of(result: Result) -> list[dict[str, str]]:
    """{"kind": "account" | "username" | "link" | "phrase", "value", "url"}, each once."""
    out, bio = [], bio_of(result)
    taken = {x["username"].lower() for x in result.links} | {result.username.lower()}
    known = {_same(x["url"]) for x in result.links}
    # The same username elsewhere is part of the search already.
    out += [{"kind": "account", "value": x["username"], "url": x["url"], "site": x["site"]} for x in result.links
            if x["username"].lower() != result.username.lower()]
    for name in handles(bio, result.username):
        if name.lower() not in taken:
            out.append({"kind": "username", "value": name, "url": ""})
    for url in dict.fromkeys(filter(None, [*result.pages, *stated_links(bio), result.facts.get("website")])):
        if _same(url) not in known and not _PHONE_LINK.match(url):
            known.add(_same(url))
            out.append({"kind": "link", "value": url, "url": url})
    out += [{"kind": "phrase", "value": p, "url": ""} for p in phrases(bio)]
    return out


def all_leads(results: list[Result]) -> list[dict]:
    """The leads of a whole search. What several profiles share comes first. Hits of a
    search by name belong to many different people, so their leads stay with each profile."""
    found: dict[tuple[str, str], dict] = {}
    sources: dict[tuple[str, str], list[str]] = defaultdict(list)
    for result in results:
        for lead in leads_of(result) if "name_search" not in result.reasons else ():
            key = (lead["kind"], _same(lead["url"] or lead["value"]))
            found.setdefault(key, lead)
            source = f"{result.site}: {result.username}"
            if source not in sources[key]:
                sources[key].append(source)
    return sorted(({**lead, "sources": sources[key]} for key, lead in found.items()),
                  key=lambda x: (-len(x["sources"]), ("account", "username", "link", "phrase").index(x["kind"])))
