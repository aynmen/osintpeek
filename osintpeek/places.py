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

    def label(self) -> str:
        return self.names[{"ar": 1, "fr": 2, "es": 3}.get(i18n.language(), 0)]


def _plain(text: str) -> str:
    text = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    text = text.translate(str.maketrans("أإآىة", "ااايه"))
    return re.sub(r"[\W_]+", " ", text).strip()


@lru_cache(maxsize=1)
def _table() -> dict[str, list[Place]]:
    data = json.loads(resources.files("osintpeek").joinpath("data/places.json").read_text("utf-8"))
    table: dict[str, list[Place]] = defaultdict(list)
    for kind, country, region, lat, lon, names in data["places"]:
        place = Place(kind, country, region, lat, lon, tuple(names))
        for key in {_plain(n) for n in names} | {_plain(n).removeprefix("ال") for n in names}:
            if key:
                table[key].append(place)
    countries = {p.country: p for places in table.values() for p in places if p.kind == "country"}
    for alias, code in _ALIASES.items():
        if code in countries and countries[code] not in table[_plain(alias)]:
            table[_plain(alias)].insert(0, countries[code])
    for alias, city in _CITIES.items():
        table[_plain(alias)] += [p for p in table.get(_plain(city), []) if p not in table[_plain(alias)]]
    return dict(table)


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
    parts = [p for p in map(_plain, re.split(r"[,،/|•·;()\[\]\n]| - | – |—", _flags(text)[:200])) if p]
    known = [_table().get(p) or _table().get(p.removeprefix("ال")) or [] for p in parts]
    countries = {p.country for places in known for p in places if p.kind == "country"}
    states = {(p.country, p.region) for places in known for p in places if p.kind == "state"}
    for places in known:  # "Paris, France": the country decides between cities of one name
        cities = [p for p in places if p.kind == "city"]
        if len(parts) > 1:
            named = {p.country for p in places if p.kind == "country"}
            others = countries - named or countries  # "Singapore, Singapore"
            fitting = [p for p in cities if p.country in others or (p.country, p.region) in states]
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
        text = r.facts.get("location", "")
        if not text or r.confidence not in (Confidence.CONFIRMED, Confidence.PROBABLE):
            continue
        account = {"site": r.site, "username": r.username, "url": r.url, "text": text}
        place = find_place(text)
        if place:
            found.setdefault(place, []).append(account)
        else:
            unknown.append(account)
    ordered = sorted(found.items(), key=lambda item: -len(item[1]))
    return {"places": [{"name": p.label(), "kind": p.kind, "country": p.country, "lat": p.lat, "lon": p.lon,
                        "accounts": accounts} for p, accounts in ordered], "unknown": unknown}
