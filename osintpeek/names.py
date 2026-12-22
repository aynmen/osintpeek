"""Turns a full name (Latin or Arabic script) into likely usernames."""

from __future__ import annotations

import re
import unicodedata
from itertools import permutations, product

# Unvowelled Arabic cannot be romanised by letter mapping alone, so common names
# are listed explicitly, most frequent spelling first.
_ARABIC_NAMES = {
    "محمد": ["mohamed", "mohammed", "muhammad"], "احمد": ["ahmed", "ahmad"],
    "محمود": ["mahmoud", "mahmood"], "مصطفى": ["mostafa", "mustafa"],
    "علي": ["ali"], "على": ["ali"], "حسن": ["hassan", "hasan"], "حسين": ["hussein", "hussain"],
    "عمر": ["omar", "umar"], "عمرو": ["amr"], "خالد": ["khaled", "khalid"],
    "يوسف": ["youssef", "yousef", "yusuf"], "ابراهيم": ["ibrahim"], "اسماعيل": ["ismail"],
    "عبدالله": ["abdullah", "abdallah"], "عبدالرحمن": ["abdulrahman", "abdelrahman"],
    "عبدالعزيز": ["abdulaziz", "abdelaziz"], "كريم": ["karim", "kareem"], "طارق": ["tarek", "tariq"],
    "سعيد": ["saeed", "said"], "سعد": ["saad"], "سالم": ["salem"], "سامي": ["sami"],
    "سلمان": ["salman"], "فهد": ["fahad", "fahd"], "فيصل": ["faisal"], "ناصر": ["nasser"],
    "ياسر": ["yasser"], "وليد": ["waleed", "walid"], "زياد": ["ziad", "zeyad"], "بلال": ["bilal"],
    "حمزة": ["hamza"], "انس": ["anas"], "ماجد": ["majed", "majid"], "رامي": ["rami"],
    "فاطمة": ["fatima", "fatma"], "عائشة": ["aisha"], "مريم": ["mariam", "maryam"],
    "سارة": ["sara", "sarah"], "نور": ["nour", "noor"], "ليلى": ["layla", "laila"],
    "زينب": ["zainab", "zeinab"], "هدى": ["huda", "hoda"], "منى": ["mona"], "ريم": ["reem"],
    "ديالا": ["diyala", "diala"], "رانيا": ["rania", "ranya"], "رانية": ["rania", "ranya"],
    "هند": ["hind"], "لينا": ["lina", "leena"], "عبدالكريم": ["abdulkarim", "abdelkarim"],
    "امل": ["amal"], "امينة": ["amina"], "خديجة": ["khadija"],
}
_ARABIC_LETTERS = dict(zip(
    "ابتثجحخدذرزسشصضطظعغفقكلمنهويىةءئؤ",
    ["a", "b", "t", "th", "j", "h", "kh", "d", "th", "r", "z", "s", "sh", "s", "d", "t", "z",
     "a", "gh", "f", "q", "k", "l", "m", "n", "h", "w", "y", "a", "a", "", "e", "o"],
    strict=True))
_LATIN_SPECIAL = str.maketrans({"ß": "ss", "ø": "o", "ł": "l", "đ": "d", "æ": "ae", "œ": "oe", "ı": "i"})


def normalise(text: str) -> str:
    """One spelling for text that looks the same: Unicode forms, Arabic-Indic
    digits, vowel marks, invisible characters and repeated spaces."""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub("[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]", "", text)
    text = "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() else c for c in text)
    return " ".join(re.sub("[\u064b-\u0652\u0640]", "", text).split())


def separator_variants(username: str) -> list[str]:
    """john_doe -> john.doe, john-doe, johndoe. The original comes first."""
    parts = [p for p in re.split(r"[._\-]+", username) if p]
    if len(parts) < 2:
        return [username]
    return list(dict.fromkeys([username, *(s.join(parts) for s in ("_", ".", "-", ""))]))


def expand_wildcard(username: str) -> list[str]:
    """john{?}doe -> john_doe, john-doe, john.doe"""
    return [username.replace("{?}", c) for c in "_-."] if "{?}" in username else [username]


def permute(words: list[str], limit: int = 60) -> list[str]:
    """Every order of two to four words, joined in the usual ways."""
    words = list(dict.fromkeys(w.lower() for w in words))[:4]
    out = []
    for size in range(len(words), 1, -1):
        for order in permutations(words, size):
            out += [s.join(order) for s in ("", "_", "-", ".")]
            out += ["_" + "".join(order), "".join(order) + "_"]
    return list(dict.fromkeys(out))[:limit]


def _normalise_arabic(text: str) -> str:
    text = re.sub("ئ", "ي", re.sub("ؤ", "و", normalise(text)))
    return re.sub("[أإآٱ]", "ا", text)


def _fold_arabic(token: str) -> str:
    """Merge letters that people use interchangeably at the end of a word."""
    return re.sub("ة$", "ه", re.sub("ى$", "ي", token))


_FOLDED_NAMES = {_fold_arabic(k): v for k, v in _ARABIC_NAMES.items()}


def _split(text: str) -> list[str]:
    text = re.sub(r"\bعبد\s+(?=ال)", "عبد", _normalise_arabic(text))
    text = re.sub(r"\b(al|el)[-\s]+(?=\w)", r"\1", text, flags=re.I)  # Al-Hazmi -> AlHazmi
    return [t for t in re.split(r"[^\w']+|_", text) if t]


def _spellings(token: str) -> list[str]:
    if not re.search(r"[\u0600-\u06ff]", token):
        folded = unicodedata.normalize("NFKD", token.lower().translate(_LATIN_SPECIAL))
        clean = re.sub(r"[^a-z0-9]", "", folded)
        return [clean] if clean else []
    if _fold_arabic(token) in _FOLDED_NAMES:
        return _FOLDED_NAMES[_fold_arabic(token)]
    if token.startswith("ال") and len(token) > 4:
        return ["al" + s for s in _spellings(token[2:])]
    token = re.sub("ي$", "i", token)
    romanised = "".join(c if c == "i" else _ARABIC_LETTERS.get(c, "") for c in token)
    return [romanised] if romanised else []


def decode_list(data: bytes) -> str:
    """The text of a list, also when Windows programs wrote it."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1256", "replace")


def read_names(text: str) -> tuple[list[str], list[str]]:
    """The usernames of a list, each once, and the entries that cannot be usernames.
    They stand on separate lines or have spaces or commas between them."""
    names, bad = {}, []
    for line in text.splitlines():
        if line.strip().startswith("#"):
            continue
        for word in re.split(r"[\s,;،؛]+", line):
            name = normalise(word).removeprefix("@")
            if not name:
                continue
            if len(name) > 100 or name.startswith("-") or "/" in name or not name.isprintable():
                bad.append(word[:100])
            else:
                names.setdefault(name.casefold(), name)
    return list(names.values()), bad


def name_tokens(full_name: str) -> list[list[str]]:
    """Every part of the name, each with its possible Latin spellings."""
    return [s for s in map(_spellings, _split(full_name)) if s]


def latin_queries(full_name: str, limit: int = 3) -> list[str]:
    """The name as typed, plus likely Latin spellings of an Arabic name."""
    queries = [" ".join(full_name.split())]
    if re.search(r"[\u0600-\u06ff]", full_name):
        queries += [" ".join(p).title() for p in product(*name_tokens(full_name))]
    return list(dict.fromkeys(q for q in queries if q))[:limit]


def _patterns(parts: tuple[str, ...]) -> list[str]:
    if len(parts) == 1:
        return [parts[0]]
    first, last, middle = parts[0], parts[-1], parts[1:-1]
    out = [first + last, f"{first}.{last}", f"{first}_{last}", f"{first}-{last}",
           first[0] + last, first + last[0], last + first, f"{last}.{first}", f"{first[0]}.{last}",
           f"{last}_{first}", last + first[0]]
    if middle:
        initials = "".join(m[0] for m in middle)
        out[3:3] = ["".join(parts), first + initials + last, ".".join(parts)]
    return out


def generate_usernames(full_name: str, limit: int = 12) -> list[str]:
    """Most likely usernames first."""
    ranked = []
    for i, parts in enumerate(product(*name_tokens(full_name))):
        if i >= 6 or not parts:
            break
        # Alternative spellings are interleaved so a low limit still covers them.
        ranked += [(j + 2 * i, name) for j, name in enumerate(_patterns(parts))]
    ranked.sort(key=lambda item: item[0])
    return list(dict.fromkeys(name for _, name in ranked))[:limit]


def mentions_name(full_name: str, text: str) -> bool:
    """True if the text contains the first and last name as whole words."""
    words = _split(text.lower())
    folded = {_fold_arabic(w) for w in words}
    latin = {s for w in words for s in _spellings(w)}
    tokens = [t for t in _split(full_name.lower()) if _spellings(t)]
    return bool(tokens) and all(
        _fold_arabic(t) in folded or set(_spellings(t)) & latin for t in (tokens[0], tokens[-1]))
