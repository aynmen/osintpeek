"""Smart variations of a username or a full name: separators, digits and years, other
Latin spellings of a name, and the same name in Arabic or Latin script.

Nobody knows that these belong to the person. They are guesses, so they are few, the
most likely come first, and everything found under them is marked as derived.
"""

from __future__ import annotations

import re
from itertools import zip_longest

from .names import (
    ARABIC_NAMES,
    generate_usernames,
    latin_queries,
    name_tokens,
    separator_variants,
    short_name,
    split_name,
)

LIMIT = 12        # variations of one name
TOTAL = 60        # variations in one search
_ARABIC = re.compile("[\u0600-\u06ff]")
_COMMON_DIGITS = ("1", "123", "01")
_TO_ARABIC: dict[str, str] = {}
_SPELLINGS: dict[str, list[str]] = {}
for _name, _latin in ARABIC_NAMES.items():
    for _one in _latin:
        _TO_ARABIC.setdefault(_one, _name)
        _SPELLINGS.setdefault(_one, _latin)
# For the parts of a name that are not in the list. Longer groups first.
_LETTERS = (("sh", "ش"), ("kh", "خ"), ("gh", "غ"), ("th", "ث"), ("dh", "ذ"), ("ch", "تش"), ("ou", "و"),
            ("oo", "و"), ("ee", "ي"), ("ei", "ي"), ("ai", "اي"), ("a", "ا"), ("b", "ب"), ("c", "ك"), ("d", "د"),
            ("e", ""), ("f", "ف"), ("g", "ج"), ("h", "ه"), ("i", "ي"), ("j", "ج"), ("k", "ك"), ("l", "ل"),
            ("m", "م"), ("n", "ن"), ("o", "و"), ("p", "ب"), ("q", "ق"), ("r", "ر"), ("s", "س"), ("t", "ت"),
            ("u", "و"), ("v", "ف"), ("w", "و"), ("x", "كس"), ("y", "ي"), ("z", "ز"))


def _letters_to_arabic(word: str) -> str:
    word, out = re.sub(r"(.)\1", r"\1", word) if not re.search("oo|ee", word) else word, ""
    while word:
        latin, arabic = next(((a, b) for a, b in _LETTERS if word.startswith(a)), (word[0], ""))
        out, word = out + arabic, word[len(latin):]
    return out


def to_arabic(words: list[str]) -> str:
    """The name in Arabic script, or nothing if no part of it is a known Arabic name:
    "John Smith" has no Arabic spelling worth searching for."""
    words = [w.lower() for w in words]
    if not any(w in _TO_ARABIC for w in words) or not all(re.fullmatch("[a-z]+", w) for w in words):
        return ""
    out = []
    for word in words:
        article = word.startswith(("al", "el")) and len(word) > 5 and word not in _TO_ARABIC
        rest = word[2:] if article else word
        out.append(("ال" if article else "") + (_TO_ARABIC.get(rest) or _letters_to_arabic(rest)))
    return " ".join(out)


def respell(words: list[str]) -> list[list[str]]:
    """The same words with one of them in another usual Latin spelling."""
    words = [w.lower() for w in words]
    return [[*words[:i], other, *words[i + 1:]] for i, word in enumerate(words)
            for other in _SPELLINGS.get(word, []) if other != word]


def _year_forms(stem: str, year: str) -> list[str]:
    return [stem + year, stem + year[2:], f"{stem}_{year}"]


def _whole_year(digits: str) -> str:
    """1990 for "1990" and "90"; nothing for a number that is no year."""
    if re.fullmatch(r"(19[4-9]|20[0-3])\d", digits):
        return digits
    if re.fullmatch(r"\d\d", digits):
        return ("19" if int(digits) >= 40 else "20") + digits if int(digits) >= 40 or int(digits) <= 15 else ""
    return ""


def _new(names: list[str], known: str, limit: int) -> list[str]:
    out: dict[str, str] = {}
    for name in names:
        if len(name) >= 3 and name.casefold() != known.casefold():
            out.setdefault(name.casefold(), name)
    return list(out.values())[:limit]


def username_variations(username: str, year: str = "", limit: int = LIMIT) -> list[str]:
    """Likely other usernames of the same person, without the given one."""
    if _ARABIC.search(username):
        words = [w for w in re.split(r"[._\-\d]+", username) if w]
        return _new(generate_usernames(" ".join(words), limit), username, limit)
    stem, digits = re.fullmatch(r"(.*?)[._\-]*(\d{0,4})", username, re.S).groups()
    if len(re.sub(r"[\W\d_]", "", stem)) < 2:  # numbers only, or next to nothing
        return _new(separator_variants(username)[1:], username, limit)
    words = [w for w in re.split(r"[._\-]+", re.sub(r"(?<=[a-z])(?=[A-Z])", "_", stem)) if w]
    joined = [s.join(words) for s in ("_", ".", "", "-")] if len(words) > 1 else [stem]
    out = [name + digits for name in joined]
    if digits:
        out += joined[:3]
        found = _whole_year(digits)
        out += _year_forms(stem, found) if found else []
    if re.fullmatch(r"\d{4}", year):
        out += [f for name in joined[:2] for f in _year_forms(name, year)[:2]]
    separator = next((c for c in stem if c in "._-"), "")
    out += [separator.join(w) + digits for w in respell(words)][:4]
    arabic = to_arabic(words)
    if arabic:
        out.append(arabic.replace(" ", "_"))
    if not digits:
        out += [stem + d for d in _COMMON_DIGITS]
    return _new(out, username, limit)


def name_variations(full_name: str, year: str = "", limit: int = LIMIT) -> list[str]:
    """Likely usernames for a full name, with other spellings, digits and years."""
    base = generate_usernames(full_name, 5)
    if not base:
        return []
    out = list(base)
    if re.fullmatch(r"\d{4}", year):
        out += [f for name in base[:2] for f in _year_forms(name, year)[:2]]
    if not _ARABIC.search(full_name):  # generate_usernames() does this for Arabic names itself
        words = [s[0] for s in name_tokens(full_name)]
        out += [name for other in respell(words)[:2] for name in generate_usernames(" ".join(other), 2)]
    out += [base[0] + d for d in _COMMON_DIGITS]
    return _new(out, "", limit)


# How these names are usually written. Many people leave the hamza out, and sites compare letter by letter.
_HAMZA = {re.sub("[أإآ]", "ا", n): n for n in (
    "أحمد أيمن أسامة أشرف أمين أنس أسماء أمل أميرة أمينة أكرم أمجد أنور أيوب أسعد أديب أسيل أروى أبو أم "
    "إبراهيم إسماعيل "
    "إيمان إيهاب إسلام إسراء إياد إدريس إلياس إحسان إلهام آلاء آية آدم آمنة").split()}


def native_queries(full_name: str) -> list[str]:
    """The name in the script in which it was typed, never translated: as typed, with and without
    the hamza of an Arabic name, and for three or more parts also the first with the last."""
    out = []
    for name in (full_name, short_name(full_name)):
        plain = re.sub("[أإآ]", "ا", name)
        usual = " ".join(_HAMZA.get(w, w) for w in plain.split())
        out += [name, usual, plain] if _ARABIC.search(name) else [name]
    return list(dict.fromkeys(q for q in out if q))


def name_queries(full_name: str, limit: int = 6) -> list[str]:
    """The name in the spellings that a search by name should ask for. A name of three or
    four parts is also asked for as its first and last part: sites find only what is
    written, and whoever shows another middle name is left out afterwards."""
    long, short = _spelled(full_name), _spelled(short_name(full_name))
    # Both forms take turns, so that the limit leaves some of each.
    out = [q for pair in zip_longest(long, short) for q in pair if q]
    return list(dict.fromkeys(out))[:limit]


def _spelled(full_name: str) -> list[str]:
    if not full_name:
        return []
    out = latin_queries(full_name)
    if not _ARABIC.search(full_name):
        words = split_name(full_name)
        arabic = to_arabic(words)
        out += [arabic] if arabic else []
        out += [" ".join(w).title() for w in respell(words)]
    return out[:4]
