"""Reads what a profile page says about its owner, and nothing about anyone else.

Pages are full of other people: followers, comments, suggestions. So only data
tied to the username is used: JSON objects that name the user, schema.org
"Person" entries, the profile's own label/value lists, and rel="me" links, which
sites emit only for links the owner added. An e-mail address is kept only if the
owner published it there; addresses are never guessed. Phone numbers and street
addresses are deliberately not collected.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
from urllib.parse import unquote

from .mail import find_addresses
from .models import Response
from .urls import host, join, split

# Field name -> keys used by JSON APIs and schema.org.
_KEYS = {
    "name": ("display_name", "displayname", "full_name", "fullname", "realname", "real_name",
             "author_name", "screenname", "nickname", "name"),
    "bio": ("bio", "biography", "about", "about_me", "aboutme", "note", "summary", "tagline",
            "description"),
    "location": ("location", "homelocation", "city", "country", "country_name"),
    "website": ("website", "blog", "homepage", "website_url", "url_external", "external_url"),
    "occupation": ("occupation", "jobtitle", "job_title", "headline"),
    "company": ("company", "organization", "worksfor"),
    "joined": ("created_at", "createdat", "date_joined", "joined", "datecreated", "created",
               "registered", "registration", "member_since"),
}
# How large and how alive an account is. Kept apart from what describes its owner.
_COUNTS = {
    "followers": ("followers", "followers_count", "follower_count", "followerscount", "followercount",
                  "num_followers", "subscribers", "subscriber_count", "subscribercount"),
    "following": ("following", "following_count", "followingcount", "followings_count", "friends_count",
                  "follows_count", "followscount"),
    "posts": ("posts_count", "post_count", "postcount", "postscount", "statuses_count", "media_count",
              "tweet_count", "video_count", "videocount", "articles_count"),
}
_LAST_ACTIVE = ("last_status_at", "last_active", "lastactive", "last_seen", "lastseen", "last_online",
                "last_activity", "last_activity_at", "last_login", "lastlogin", "last_post_at")
ACTIVITY = (*_COUNTS, "last active")
_COUNT_WORDS = {
    "followers": "followers|subscribers|abonn[ée]s|seguidores|متابع(?:ون|ين|ًا|ا)?|من المتابعين",
    "following": "following|suivis|seguidos|يتابع|أتابعهم",
    "posts": "posts|publications|publicaciones|videos|منشور(?:ات|ًا|ا)?|من المنشورات",
}
_NUMBER = r"(\d[\d.,\u00a0\u202f]*)\s*([KMB]?)"
_LABELS = {
    "name": ("name", "real name", "full name", "الاسم"),
    "location": ("location", "from", "country", "city", "الموقع", "البلد", "الدولة", "المدينة"),
    "website": ("website", "homepage", "web site", "home page"),
    "occupation": ("occupation", "job", "profession", "المهنة", "الوظيفة"),
    "company": ("company", "organization", "employer"),
    "joined": ("joined", "member since", "registered", "join date", "registration date",
               "date joined", "تاريخ التسجيل", "عضو منذ"),
    "bio": ("about", "bio", "about me", "biography", "interests", "نبذة"),
}
_LABEL_FIELD = {label: name for name, labels in _LABELS.items() for label in labels}
_ITEMPROP = {"homelocation": "location", "worksfor": "company", "jobtitle": "occupation"}
_IMAGE_KEY = re.compile(r"avatar|image|picture|photo|thumb|icon|banner|cover|background|logo", re.I)
_AVATAR = ("avatar_url", "avatar", "avatarurl", "profile_image_url", "profile_image", "photo_url",
           "picture", "image")
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}


@dataclass
class Profile:
    facts: dict[str, str] = field(default_factory=dict)
    links: list[str] = field(default_factory=list)  # URLs the owner put on the profile
    me: list[str] = field(default_factory=list)     # the part marked as the owner's own pages
    avatar: str = ""


class _FactParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.json_ld: list[str] = []
        self.me: list[str] = []
        self.pairs: list[tuple[str, str]] = []
        self.titles: list[str] = []
        self.descriptions: list[str] = []
        self._capture: tuple[str, str] | None = None  # (closing tag, kind)
        self._text: list[str] = []
        self._label = ""

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag in ("a", "link") and "me" in a.get("rel", "").lower().split():
            self.me.append(a.get("href", ""))
        if tag == "meta" and (a.get("property") or a.get("name")) in ("og:title", "twitter:title"):
            self.titles.append(a.get("content", ""))
        if tag == "meta" and (a.get("property") or a.get("name")) in ("og:description", "description"):
            self.descriptions.append(a.get("content", ""))
        if tag in _VOID or self._capture and self._capture[1] in ("ld", "title"):
            return
        prop = _ITEMPROP.get(a.get("itemprop", "").lower())
        if tag == "script":
            if a.get("type", "").lower() == "application/ld+json":
                self._start(tag, "ld")
        elif tag == "title" and not self.titles:
            self._start(tag, "title")
        elif tag in ("dt", "th"):
            self._start(tag, "label")
        elif tag in ("dd", "td") and self._label:
            self._start(tag, "value")
        elif prop:
            self._start(tag, "prop:" + prop)

    def _start(self, tag: str, kind: str) -> None:
        self._capture, self._text = (tag, kind), []

    def handle_endtag(self, tag):
        if not self._capture or tag != self._capture[0]:
            return
        kind, text = self._capture[1], "".join(self._text)
        self._capture = None
        if kind == "ld":
            self.json_ld.append(text)
        elif kind == "title":
            self.titles.append(text)
        elif kind == "label":
            self._label = _LABEL_FIELD.get(_tidy(text).rstrip(":").strip().lower(), "")
        elif kind == "value":
            self.pairs.append((self._label, text))
            self._label = ""
        else:
            self.pairs.append((kind[5:], text))

    def handle_data(self, data):
        if self._capture:
            self._text.append(data)


_INLINE = re.compile(r"</?(?:a|abbr|b|bdi|em|font|i|mark|small|span|strong|u|wbr)\b[^>]*>", re.I)


def without_tags(text: str) -> str:
    """Only what separates lines leaves a space: "@<span>jane</span>" is one word."""
    return re.sub(r"<[^>]*>", " ", _INLINE.sub("", text))


def _tidy(value: object, limit: int = 300) -> str:
    text = without_tags(str(value))
    return re.sub(r"\s+", " ", unescape(text)).strip()[:limit]


def read_count(text: object) -> str:
    """"12.3K", "1,234" or 1234 as plain digits; empty if it is no number."""
    if isinstance(text, bool):
        return ""
    match = re.fullmatch(_NUMBER, str(text).strip(), re.I)
    if not match:
        return ""
    digits, unit = match[1], match[2].upper()
    if unit:
        try:
            value = float(re.sub(r"[\u00a0\u202f]", "", digits).replace(",", "."))
        except ValueError:
            return ""
        return str(round(value * {"K": 1e3, "M": 1e6, "B": 1e9}[unit]))
    plain = re.sub(r"\D", "", digits)
    # A dot or comma must separate thousands; "4.5" is a rating.
    if plain != digits and not re.fullmatch(r"\d{1,3}([.,\u00a0\u202f]\d{3})+", digits):
        return ""
    return str(int(plain)) if len(plain) <= 12 else ""


def _add_activity(profile: Profile, lowered: dict) -> None:
    for name, keys in _COUNTS.items():
        value = next(filter(None, (read_count(lowered[k]) for k in keys if k in lowered)), "")
        if value:
            profile.facts.setdefault(name, value)
    for key in _LAST_ACTIVE:
        date = _date(_scalar(lowered.get(key, "")))
        if date:
            profile.facts.setdefault("last active", date)
            break


def _is_user(value: object, username: str) -> bool:
    """The value is the username itself, or a URL that ends in it."""
    if not isinstance(value, str):
        return False
    tail = unquote(value).rstrip("/").rsplit("/", 1)[-1] if "://" in value else value
    return tail.removeprefix("@").lower() == username.lower()


def _objects(data: object, depth: int = 6):
    if depth < 0:
        return
    if isinstance(data, dict):
        yield data
        for value in data.values():
            yield from _objects(value, depth - 1)
    elif isinstance(data, list):
        for value in data[:50]:
            yield from _objects(value, depth - 1)


def _scalar(value: object) -> str:
    """Readable text from a value; schema.org often nests it as {"name": ...}."""
    if isinstance(value, dict):
        value = value.get("name") or value.get("addressLocality") or ""
    if isinstance(value, list):
        value = value[0] if value and isinstance(value[0], str) else ""
    return _tidy(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""


def _date(text: str) -> str:
    match = re.match(r"\d{4}-\d{2}-\d{2}", text)
    if match:
        return match.group()
    if re.fullmatch(r"\d{10}(\d{3})?", text):  # Unix time, in seconds or milliseconds
        from datetime import datetime, timezone
        return datetime.fromtimestamp(int(text[:10]), timezone.utc).strftime("%Y-%m-%d")
    return text if re.search(r"\b(19|20)\d{2}\b", text) else ""


# What sites print when the owner wrote nothing.
_PLACEHOLDER = re.compile(
    r"(404 )?(bio|description|about|location|name) (was )?not (found|set|provided|available)\.?|"
    r"no (bio|description|information)( yet| provided| available)?\.?|n/?a|none|null|unknown|undefined", re.I)


def _add(profile: Profile, name: str, value: str, username: str) -> None:
    if _PLACEHOLDER.fullmatch(value.strip()):
        return
    if name == "joined":
        value = _date(value)
    elif name == "location":
        from .places import tidy_location

        value = tidy_location(value)
    elif name == "website":
        if re.fullmatch(r"[\w\-]+(\.[\w\-]+)+(/\S*)?", value):
            value = "https://" + value
        if split(value).scheme not in ("http", "https") or not host(value):
            return
        profile.links.append(value)
    elif name == "name" and value.lstrip("@").lower() == username.lower():
        return  # says nothing new
    if value and value.lower() not in ("none", "null", "n/a", "-", "unknown"):
        profile.facts.setdefault(name, value)


def _urls_in(data: object, depth: int = 3) -> list[str]:
    """Links inside the user's own object, images aside."""
    out: list[str] = []
    if depth < 0:
        return out
    if isinstance(data, dict):
        for key, value in data.items():
            if not _IMAGE_KEY.search(str(key)):
                out += _urls_in(value, depth - 1)
    elif isinstance(data, list):
        for value in data[:20]:
            out += _urls_in(value, depth - 1)
    elif isinstance(data, str) and "http" in data:
        out += re.findall(r"https?://[^\s\"'<>\\]+", data)[:10]
    return out


def _from_object(profile: Profile, obj: dict, username: str) -> None:
    lowered = {str(k).lower(): v for k, v in obj.items()}
    for name, keys in _KEYS.items():
        for key in keys:
            value = _scalar(lowered.get(key, ""))
            if value:
                _add(profile, name, value, username)
                if name in profile.facts:
                    break
    _add_activity(profile, lowered)
    for nested in ("public_metrics", "stats", "counts", "statistics", "legacy", "edge_followed_by"):
        if isinstance(lowered.get(nested), dict):
            _add_activity(profile, {str(k).lower(): v for k, v in lowered[nested].items()})
    interactions = lowered.get("interactionstatistic") or []
    # schema.org: {"interactionType": ".../FollowAction", "userInteractionCount": 5}
    for entry in interactions if isinstance(interactions, list) else [interactions]:
        if isinstance(entry, dict):
            kind, number = entry.get("interactionType"), read_count(entry.get("userInteractionCount", ""))
            kind = str(kind.get("@type") if isinstance(kind, dict) else kind).rsplit("/", 1)[-1]
            name = {"FollowAction": "followers", "SubscribeAction": "followers", "WriteAction": "posts"}.get(kind)
            if name and number:
                profile.facts.setdefault(name, number)
    for key in ("id", "user_id", "uid", "account_id"):
        value = lowered.get(key)
        if isinstance(value, (int, str)) and re.fullmatch(r"[\w:\-]{2,64}", str(value)) \
                and str(value).lower() != username.lower():
            profile.facts.setdefault("public id", str(value))
            break
    for source in ("email", "public_email", "publicemail", *_KEYS["bio"]):
        addresses = find_addresses(str(lowered.get(source) or ""))
        if addresses:
            profile.facts.setdefault("email", addresses[0].removeprefix("mailto:"))
            break
    for key in _AVATAR:
        value = lowered.get(key)
        value = value[0] if isinstance(value, list) and value else value
        if isinstance(value, dict):
            value = value.get("contentUrl") or value.get("url")
        if isinstance(value, str) and value.startswith("https://"):
            profile.avatar = profile.avatar or unescape(value)


def _is_type(obj: dict, *names: str) -> bool:
    kind = obj.get("@type")
    return any(k in names for k in (kind if isinstance(kind, list) else [kind]))


def extract_profile(response: Response, username: str) -> Profile:
    profile = Profile()
    text = response.text.lstrip()
    if text[:1] in ("{", "["):
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            return profile
        owner = next((o for o in _objects(data)
                      if any(_is_user(v, username) for v in o.values())), None)
        if owner:
            _from_object(profile, owner, username)
            profile.links += _urls_in(owner)
    elif "<" in text:
        _from_html(profile, text[:1_500_000], username)
    profile.links = _own_links(profile.links, response)
    profile.me = [u for u in _own_links(profile.me, response) if u in profile.links]
    return profile


def _from_html(profile: Profile, text: str, username: str) -> None:
    parser = _FactParser()
    try:
        parser.feed(text)
    except (AssertionError, ValueError):  # malformed markup: keep what was read
        pass
    for block in parser.json_ld:
        try:
            data = json.loads(block, strict=False)
        except (ValueError, RecursionError):
            continue
        for obj in _objects(data):
            person = obj
            if _is_type(obj, "ProfilePage") and isinstance(obj.get("mainEntity"), dict):
                person = obj["mainEntity"]
                if isinstance(obj.get("dateCreated"), str):
                    _add(profile, "joined", obj["dateCreated"], username)
            elif not _is_type(obj, "Person"):
                continue
            # An article page also has a Person (its author), who may be anybody.
            if any(_is_user(v, username) for v in [*person.values(), obj.get("url"), obj.get("@id")]):
                _from_object(profile, person, username)
                same = person.get("sameAs") or []
                profile.me += [u for u in ([same] if isinstance(same, str) else same)
                               if isinstance(u, str)]
    for title in parser.titles:
        # "Jane Doe (@jane) | Site". Looser patterns pick up the site's own name.
        match = re.match(rf"\s*(.+?)\s*[(\[]\s*@?{re.escape(username)}\s*[)\]]", title, re.I)
        if match:
            _add(profile, "name", _tidy(match.group(1), 80), username)
    # "1,234 Followers, 56 Following, 78 Posts - See photos from Jane (@jane)". Only a list of
    # numbers at the start is the site's own; a bio may say "10K followers on another site".
    for text in parser.descriptions:
        number = _NUMBER.replace("(", "(?:")
        words = "|".join(_COUNT_WORDS.values())
        head = re.match(rf"\s*(?:{number}\s+(?:{words})\b[\s,·.;|،-]*){{2,}}", text, re.I)
        for name, pattern in _COUNT_WORDS.items() if head else ():
            match = re.search(rf"{_NUMBER}\s+(?:{pattern})\b", head[0], re.I)
            if match and (count := read_count(match[1].rstrip(".,") + match[2])):
                profile.facts.setdefault(name, count)
    for name, value in parser.pairs:
        _add(profile, name, _tidy(value), username)
    profile.me += parser.me
    profile.links += profile.me


def _own_links(links: list[str], response: Response) -> list[str]:
    own = {_base_host(response.url), _base_host(response.requested_url)}
    out = []
    for link in links:
        link = join(response.url, unescape(link).strip()).rstrip(".,;)")
        if link and _base_host(link) not in own | {""}:
            out.append(link)
    out = list(dict.fromkeys(out))
    return out if len(out) <= 25 else []  # more than that is a directory


def is_generic_name(name: str, site_name: str) -> bool:
    """Placeholders such as "Untitled" or "Example profile" are not people."""
    plain, site = (re.sub(r"[\W_]", "", s.lower()) for s in (name, site_name))
    return bool(len(plain) < 2 or plain == site or re.search(
        r"\b(profiles?|untitled|user|account|home ?page|members?|channel)\b", name, re.I))


def _base_host(url: str) -> str:
    return ".".join(host(url).split(".")[-2:])
