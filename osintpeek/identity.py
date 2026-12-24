"""Scores how likely it is that accounts belong to the same person (0-100).

This is a different question from whether an account exists. The same username
on two sites is weak evidence: common names are taken by different people
everywhere. Every signal is listed with its points so a person can check them.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from itertools import combinations, product

from .i18n import site_label, t
from .models import Result, Status
from .names import name_tokens
from .pictures import same_picture
from .urls import split

FIELDS = ("name", "bio", "location", "occupation", "company", "website", "email", "public id", "joined")
SIGNALS = {"mutual link": 75, "one-way link": 45, "same e-mail": 60, "same website": 45,
           "same picture": 45, "same full name": 25, "similar bio": 25, "same location": 10,
           "same username": 10, "same language": 5}
CONFIRMED_AT, LIKELY_AT, JOIN_AT = 70, 45, 35


def level(score: int) -> str:
    return "confirmed" if score >= CONFIRMED_AT else "likely" if score >= LIKELY_AT else "review"


def same_full_name(a: str, b: str) -> bool:
    x, y = ([set(p) for p in name_tokens(n)] for n in (a, b))
    return len(x) == len(y) >= 2 and all(p & q for p, q in zip(x, y, strict=True))


def _website(url: str) -> str:
    parts = split(url.lower())
    return (parts.hostname or "").removeprefix("www.") + parts.path.rstrip("/")


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) > 3}


def _trigrams(text: str) -> Counter:
    text = " ".join(re.findall(r"\w+", text.lower()))
    return Counter(text[i:i + 3] for i in range(len(text) - 2))


def similar_bio(a: str, b: str) -> bool:
    """Nearly the same text, reworded or shortened. Short bios are full of stock
    phrases, so both need several longer words. Writing style is not analysed: a
    bio is far too short to recognise its author by."""
    x, y = _words(a), _words(b)
    if len(x) < 4 or len(y) < 4:
        return False
    if len(x & y) / len(x | y) >= 0.5:
        return True
    p, q = _trigrams(a), _trigrams(b)
    size = math.sqrt(sum(n * n for n in p.values()) * sum(n * n for n in q.values()))
    return len(x & y) >= 3 and sum(n * q[k] for k, n in p.items()) / size >= 0.7


def _script(text: str) -> str:
    """The writing system, as a cheap stand-in for the language."""
    for name, pattern in (("arabic", "[\u0600-\u06ff]"), ("cyrillic", "[\u0400-\u04ff]"),
                          ("cjk", "[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]")):
        if len(re.findall(pattern, text)) > 5:
            return name
    return ""  # Latin is too widespread to mean anything


def compare(a: Result, b: Result, links: set[tuple[str, str]] = frozenset()) -> list[str]:
    """The signals that two accounts share an owner."""
    key = {id(r): (r.site, r.username.lower()) for r in (a, b)}
    a_to_b, b_to_a = ((key[id(x)], key[id(y)]) in links for x, y in ((a, b), (b, a)))
    f, g = a.facts, b.facts
    signals = []
    if a_to_b and b_to_a:
        signals.append("mutual link")
    elif a_to_b or b_to_a:
        signals.append("one-way link")
    if f.get("email") and f["email"].lower() == g.get("email", "").lower():
        signals.append("same e-mail")
    if f.get("website") and _website(f["website"]) == _website(g.get("website", "")):
        signals.append("same website")
    if a.picture_hash and b.picture_hash and same_picture(int(a.picture_hash, 16), int(b.picture_hash, 16)):
        signals.append("same picture")
    if f.get("name") and g.get("name") and same_full_name(f["name"], g["name"]):
        signals.append("same full name")
    if similar_bio(f.get("bio", ""), g.get("bio", "")):
        signals.append("similar bio")
    if f.get("location") and f["location"].lower() == g.get("location", "").lower():
        signals.append("same location")
    if a.username.lower() == b.username.lower():
        signals.append("same username")
    script = _script(f.get("name", "") + f.get("bio", ""))
    if script and script == _script(g.get("name", "") + g.get("bio", "")):
        signals.append("same language")
    return signals


def pair_score(signals: list[str]) -> int:
    return min(100, sum(SIGNALS[s] for s in signals))


def _candidates(nodes: list[Result], links: set) -> list[tuple[int, int]]:
    """The pairs whose signals can add up to JOIN_AT, in order. Comparing every pair
    of a long list of usernames would take minutes. A similar bio is not enough
    alone, so it only matters where the name, username or location agrees too."""
    same, pairs, hashes, place = defaultdict(list), set(), [], defaultdict(list)
    for i, r in enumerate(nodes):
        f = r.facts
        place[r.site, r.username.lower()].append(i)
        same["username", r.username.lower()].append(i)
        for key in ("email", "location"):
            if f.get(key):
                same[key, f[key].lower()].append(i)
        if f.get("website"):
            same["website", _website(f["website"])].append(i)
        name = name_tokens(f.get("name", ""))
        if len(name) >= 2:
            for ends in set(product(name[0], name[-1])):
                same["name", ends].append(i)
        if r.picture_hash:
            hashes.append((i, int(r.picture_hash, 16)))
    for members in same.values():
        pairs.update(combinations(members, 2))
    for one, other in links:
        pairs.update((min(a, b), max(a, b)) for a in place[one] for b in place[other] if a != b)
    pairs.update((a, b) for (a, x), (b, y) in combinations(hashes, 2) if same_picture(x, y))
    return sorted(pairs)


def group_accounts(results: list[Result]) -> list[dict]:
    """Groups of at least two accounts, largest first, each with its evidence."""
    nodes = [r for r in results if r.status is Status.FOUND and "name_search" not in r.reasons]
    present = {(r.site, r.username.lower()) for r in nodes}
    links = {((r.site, r.username.lower()), (x["site"], x["username"].lower()))
             for r in nodes for x in r.links if (x["site"], x["username"].lower()) in present}
    parent = list(range(len(nodes)))
    pairs: list[tuple[int, int, int, list[str]]] = []

    def root(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    for a, b in _candidates(nodes, links):
        signals = compare(nodes[a], nodes[b], links)
        score = pair_score(signals)
        if score >= JOIN_AT:
            parent[root(b)] = root(a)
            pairs.append((score, a, b, signals))

    members = defaultdict(list)
    for i in range(len(nodes)):
        members[root(i)].append(i)
    groups = []
    for key, ids in members.items():
        if len(ids) < 2:
            continue
        own = sorted((p for p in pairs if root(p[1]) == key), key=lambda p: -p[0])
        # An account is as certain as its best connection to the rest.
        best = {i: max(p[0] for p in own if i in p[1:3]) for i in ids}
        groups.append({
            "score": max(best.values()), "level": level(max(best.values())),
            "accounts": sorted(({"site": nodes[i].site, "username": nodes[i].username,
                                 "url": nodes[i].url, "score": best[i], "level": level(best[i])}
                                for i in ids), key=lambda a: -a["score"]),
            "evidence": [{"a": _label(nodes[a]), "b": _label(nodes[b]), "score": score,
                          "signals": signals} for score, a, b, signals in own],
            "facts": collect_facts([nodes[i] for i in ids]),
        })
    return sorted(groups, key=lambda g: -len(g["accounts"]))


def _label(result: Result) -> str:
    return f"{result.site}: {result.username}"


def evidence_text(item: dict) -> str:
    signals = ", ".join(f"{t(s)} +{SIGNALS[s]}" for s in item["signals"])
    return site_label(f"{item['a']} ↔ {item['b']} = {item['score']} ({signals})")


def collect_facts(results: list[Result]) -> dict[str, list[dict]]:
    """Every distinct value of every field, with the sites that state it."""
    out: dict[str, list[dict]] = {}
    for name in FIELDS:
        values: dict[str, dict] = {}
        for r in results:
            value = r.facts.get(name)
            if value:
                key = _website(value) if name == "website" else re.sub(r"[\W_]+", "", value.lower())
                values.setdefault(key, {"value": value, "sites": []})["sites"].append(r.site)
        if values:
            out[name] = sorted(values.values(), key=lambda v: v["value"] if name == "joined"
                               else -len(v["sites"]))
    return out


def indicators(results: list[Result]) -> list[dict]:
    """What found profiles state publicly, each with the pages that state it."""
    found: dict[tuple[str, str], dict] = {}

    def add(kind: str, value: str, source: Result) -> None:
        entry = found.setdefault((kind, value.lower()), {"type": kind, "value": value, "sources": []})
        if source.url not in entry["sources"]:
            entry["sources"].append(source.url)

    aliases = defaultdict(set)
    for r in results:
        if r.status is not Status.FOUND:
            continue
        for kind in ("email", "website", "public id"):
            if r.facts.get(kind):
                add(kind, f"{r.site}: {r.facts[kind]}" if kind == "public id" else r.facts[kind], r)
        for link in r.links:
            add("account", f"{link['site']}: {link['username']}", r)
            if link["username"].lower() != r.username.lower():
                aliases[link["username"].lower()].add((r.site, r.username))
    for r in results:
        for link in r.links:
            if len(aliases[link["username"].lower()]) > 1:  # repeated, so not a one-off mention
                add("alias", link["username"], r)
    return sorted(found.values(), key=lambda e: (e["type"], -len(e["sources"]), e["value"]))
