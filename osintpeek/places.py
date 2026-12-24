"""Puts the places that profiles state on a map, without asking any service.

A place is what the owner wrote, not where the person is. Only names that are
recognised completely count: "Earth" or "on the road" are left out, not guessed.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from . import i18n
from .models import Confidence, Result

_ALIASES = {"usa": "US", "us": "US", "u s": "US", "u s a": "US", "america": "US", "uk": "GB", "u k": "GB",
            "england": "GB", "scotland": "GB", "wales": "GB", "great britain": "GB", "uae": "AE",
            "emirates": "AE", "الامارات": "AE", "ksa": "SA", "السعوديه": "SA", "holland": "NL",
            "czech republic": "CZ", "turkey": "TR", "türkiye": "TR", "امريكا": "US", "بريطانيا": "GB"}
# Small towns whose names are ordinary words.
_WORDS = {
    "asia", "city", "earth", "everywhere", "female", "god", "heaven", "hell", "here", "home",
    "internet", "life", "love", "male", "man", "mars", "mobile", "moon", "nowhere", "of", "online",
    "reading", "remote", "same", "space", "web", "world", "ارض", "الارض", "الانترنت", "البيت",
    "الجنه", "العالم", "القمر", "المنزل", "انترنت", "بيت", "جنه", "عالم", "قمر", "منزل",
}
# Short forms of states and provinces, as in "Portland, OR".
_SHORT = dict(s.split(" ", 1) for s in (
    "AL Alabama,AK Alaska,AZ Arizona,AR Arkansas,CA California,CO Colorado,CT Connecticut,DE Delaware,DC "
    "District of Columbia,FL Florida,GA Georgia,HI Hawaii,ID Idaho,IL Illinois,IN Indiana,IA Iowa,KS "
    "Kansas,KY Kentucky,LA Louisiana,ME Maine,MD Maryland,MA Massachusetts,MI Michigan,MN Minnesota,MS "
    "Mississippi,MO Missouri,MT Montana,NE Nebraska,NV Nevada,NH New Hampshire,NJ New Jersey,NM New "
    "Mexico,NY New York,NC North Carolina,ND North Dakota,OH Ohio,OK Oklahoma,OR Oregon,PA "
    "Pennsylvania,RI Rhode Island,SC South Carolina,SD South Dakota,TN Tennessee,TX Texas,UT Utah,VT "
    "Vermont,VA Virginia,WA Washington,WV West Virginia,WI Wisconsin,WY Wyoming,ON Ontario,QC Quebec,BC "
    "British Columbia,AB Alberta,MB Manitoba,SK Saskatchewan,NS Nova Scotia,NB New Brunswick,NL "
    "Newfoundland and Labrador,PE Prince Edward Island").split(","))
_CITIES = {"nyc": "new york", "sf": "san francisco", "la": "los angeles", "bombay": "mumbai",
           "مكه": "makkah", "mecca": "makkah", "جده": "jeddah"}


@dataclass(frozen=True)
class Place:
    kind: str     # country, state or city
    country: str  # two letters
    region: str
    lat: float
    lon: float
    names: tuple[str, ...]  # English, Arabic, French, Spanish, then other spellings
    big: bool = True        # well known, so that its name inside a sentence means the place

    def label(self) -> str:
        if self.kind == "country" and (name := country_names().get(i18n.language(), {}).get(self.country)):
            return name
        return self.names[{"ar": 1, "fr": 2, "es": 3}.get(i18n.language(), 0)]


def _plain(text: str) -> str:
    text = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    text = text.translate(str.maketrans("أإآىة", "ااايه"))
    return re.sub(r"[\W_]+", " ", text).strip()


@lru_cache(maxsize=1)
def country_names() -> dict[str, dict[str, str]]:
    """In the languages that places.json does not have."""
    return json.loads(resources.files("osintpeek").joinpath("data/countries.json").read_text("utf-8"))["countries"]


@lru_cache(maxsize=1)
def _table() -> dict[str, list[Place]]:
    data = json.loads(resources.files("osintpeek").joinpath("data/places.json").read_text("utf-8"))
    table: dict[str, list[Place]] = defaultdict(list)
    for kind, country, region, lat, lon, names in data["places"]:
        place = Place(kind, country, region, lat, lon, tuple(names))
        for key in {_plain(n) for n in names} | {_plain(n).removeprefix("ال") for n in names}:
            if key:
                table[key].append(place)
    # Smaller cities come after the well-known ones, the largest first.
    more = json.loads(resources.files("osintpeek").joinpath("data/cities.json").read_text("utf-8"))
    for country, region, lat, lon, big, arabic, names in more["cities"]:
        keys = {k for n in (*names, *arabic) for k in (_plain(n), _plain(n).removeprefix("ال")) if k}
        known = next((p for k in (_plain(names[0]), _plain(names[-1])) for p in table.get(k, ())
                      if p.kind == "city" and p.country == country
                      and abs(p.lat - lat) + abs(p.lon - lon) < 1), None)
        place = known or Place("city", country, region, lat, lon,
                               (names[0], (arabic or names)[0], names[0], names[0]), bool(big))
        for key in keys:
            if key not in _WORDS and place not in table[key]:
                table[key].append(place)
    countries = {p.country: p for places in table.values() for p in places if p.kind == "country"}
    for alias, code in _ALIASES.items():
        if code in countries and countries[code] not in table[_plain(alias)]:
            table[_plain(alias)].insert(0, countries[code])
    for names in country_names().values():
        for code, name in names.items():
            if code in countries and _plain(name) and not table.get(_plain(name)):
                table[_plain(name)].append(countries[code])
    for alias, city in _CITIES.items():
        table[_plain(alias)] += [p for p in table.get(_plain(city), []) if p not in table[_plain(alias)]]
    return dict(table)


def _country(code: str) -> Place | None:
    return next((p for places in _table().values() for p in places
                 if p.kind == "country" and p.country == code), None)


_CODE_IN_LINK = re.compile(r"https?://\S+/country/([A-Za-z]{2})/?")


def tidy_location(text: str) -> str:
    """What a site gives as a location, for people: some give a link or a number instead."""
    link = _CODE_IN_LINK.fullmatch(text.strip())
    place = _country(link[1].upper()) if link else None
    return place.names[0] if place else "" if link or re.fullmatch(r"[\d\W_]*\d[\d\W_]*", text) else text


_STATED = re.compile(  # with the name that follows
    r"(?:(?P<sure>\U0001f4cd|\U0001f4cc|\U0001f3e0|"
    r"\b(?:based|living|live|lives|located|residing|reside) in\b|"
    r"(?<!\w)(?:مقيم|مقيمه|مقيمة|اعيش|أعيش|ساكن|ساكنة|عايش|عايشة|اسكن|أسكن) (?:في\b|ب)|"
    r"(?:الموقع|المدينة|البلد|location|city|country)\s*:)|(?:\bfrom\b|(?<!\w)من\b))"
    r"\s*(?P<rest>[^\n.!?|•·;]{2,60})", re.I)
_BASED = re.compile(r"\b([A-Z][\w.]+(?:[ -][A-Z][\w.]+){0,2})-based\b")


def place_in_text(text: str) -> tuple[Place, str] | None:
    """The place that somebody states in a description of themselves, with the words that say so.
    Only after words such as "based in", "from" or a pin; any other name may mean anything."""
    for match in _BASED.finditer(text):
        place = find_place(match[1])
        if place and place.big:
            return place, match[0]
    for match in sorted(_STATED.finditer(text), key=lambda m: not m["sure"]):
        words = match["rest"].split()
        for n in range(min(5, len(words)), 0, -1):
            part = " ".join(words[:n]).strip(" ,،:-")
            if not part or not (part[0].isupper() or not part[0].isascii()):
                continue
            place = find_place(part)
            if place and (match["sure"] or place.big):
                return place, f"{match[0][:match.start('rest') - match.start()].strip()} {part}"
    return None


def _flags(text: str) -> str:
    """A flag is two letters of its own alphabet; written as the country's name."""
    def name(match: re.Match) -> str:
        code = "".join(chr(ord(c) - 0x1F1E6 + 65) for c in match[0])
        place = next((p for places in _table().values() for p in places
                      if p.kind == "country" and p.country == code), None)
        return f", {place.names[0]}, " if place else " "

    return re.sub("[\U0001f1e6-\U0001f1ff]{2}", name, text)


def find_place(text: str) -> Place | None:
    """The most precise place that a text names, or None."""
    text = tidy_location(text)
    if re.fullmatch(r"[A-Z]{2}", text) and not _table().get(text.lower()):
        return None if text in _SHORT else _country(text)  # "CA" may be Canada or California
    if short := re.fullmatch(r"(.+?)[,،]\s*([A-Z]{2})\.?", text.strip()):
        country = _country(short[2])
        wider = [n for n in (_SHORT.get(short[2]), country and country.names[0]) if n]
        exact = [p for p in (find_place(f"{short[1]}, {n}") for n in wider) if p]
        if exact:
            return next((p for p in exact if p.kind == "city"), exact[0])
    parts = [p for p in map(_plain, re.split(r"[,،/|•·;()\[\]\n]| - | – |—", _flags(text)[:200])) if p]
    known = [_table().get(p) or _table().get(p.removeprefix("ال")) or [] for p in parts]
    countries = {p.country for places in known for p in places if p.kind == "country"}
    states = {(p.country, p.region) for places in known for p in places if p.kind == "state"}
    for places in known:  # "Paris, France": the country decides between cities of one name
        cities = [p for p in places if p.kind == "city"]
        if len(parts) > 1:
            named = {p.country for p in places if p.kind == "country"}
            others = countries - named or countries  # "Singapore, Singapore"
            regions = [q for q in parts if known[parts.index(q)] is not places]
            fitting = [p for p in cities if _plain(p.region) in regions] \
                or [p for p in cities if p.country in others or (p.country, p.region) in states]
            if fitting:
                return fitting[0]
            if others or states:  # it names a city of another country, unknown here
                continue
        # The first is the largest. "Georgia" or "Luxembourg" alone means the country.
        if cities and not any(p.kind == "country" for p in places):
            return cities[0]
    everything = [p for places in known for p in places]
    return next((p for p in everything if p.kind == "state" and (len(countries) == 0 or p.country in countries
                                                                 and len(parts) > 1)), None) \
        or next((p for p in everything if p.kind == "country"), None)


def map_places(results: list[Result]) -> dict:
    """Places with the accounts that state them, the most frequent first, and texts without a place."""
    found: dict[Place, list[dict]] = {}
    unknown: list[dict] = []
    for r in results:
        if r.confidence not in (Confidence.CONFIRMED, Confidence.PROBABLE):
            continue
        text = tidy_location(r.facts.get("location", ""))
        place = find_place(text) if text else None
        if not place and (stated := place_in_text(r.facts.get("bio", ""))):
            place, text = stated
        if not text:
            continue
        account = {"id": f"account:{r.site}: {r.username}".lower(),
                   "site": r.site, "username": r.username, "url": r.url, "text": text,
                   "name": r.facts.get("name", ""), "bio": r.facts.get("bio", "")}
        if place:
            found.setdefault(place, []).append(account)
        else:
            unknown.append(account)
    ordered = sorted(found.items(), key=lambda item: -len(item[1]))
    return {"places": [{"name": p.label(), "kind": p.kind, "country": p.country, "lat": p.lat, "lon": p.lon,
                        "accounts": accounts} for p, accounts in ordered], "unknown": unknown}
