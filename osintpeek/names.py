"""Full names in any script: their spellings in other scripts, likely usernames, and
whether a text shows the whole name and not just one part of it."""

from __future__ import annotations

import re
import unicodedata
from itertools import permutations, product

# Unvowelled Arabic cannot be romanised by letter mapping alone, so common names
# are listed explicitly, most frequent spelling first.
ARABIC_NAMES = {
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
    "ايمن": ["ayman", "aiman", "aymen"], "اشرف": ["ashraf"], "هاني": ["hani", "hany"],
    "هشام": ["hisham", "hesham"],
    "وائل": ["wael"], "تامر": ["tamer"], "شريف": ["sherif", "sharif"], "جمال": ["gamal", "jamal"],
    "كمال": ["kamal"], "عادل": ["adel", "adil"], "صلاح": ["salah"], "عماد": ["emad", "imad"],
    "اسامة": ["osama", "usama"], "باسم": ["bassem", "basem"], "حسام": ["hossam", "husam"],
    "ايهاب": ["ihab", "ehab"],
    "جابر": ["jaber", "gaber"], "حاتم": ["hatem"], "رائد": ["raed"], "سمير": ["samir", "sameer"],
    "عصام": ["essam", "issam"], "علاء": ["alaa"], "فادي": ["fadi", "fady"], "فارس": ["fares", "faris"],
    "مازن": ["mazen"], "ماهر": ["maher"], "مروان": ["marwan"], "معاذ": ["moaz", "muath"],
    "منصور": ["mansour", "mansoor"],
    "نبيل": ["nabil", "nabeel"], "نادر": ["nader"], "هيثم": ["haitham"], "يحيى": ["yahya", "yehia"],
    "ياسين": ["yassin", "yaseen"],
    "ايمان": ["eman", "iman"], "اسماء": ["asmaa", "asma"], "دينا": ["dina"], "سلمى": ["salma"],
    "شيماء": ["shaimaa"],
    "عبير": ["abeer"], "غادة": ["ghada"], "نهى": ["noha", "nuha"], "هبة": ["heba", "hiba"],
    "ياسمين": ["yasmin", "yasmine"],
}
_ARABIC_LETTERS = dict(zip(
    "ابتثجحخدذرزسشصضطظعغفقكلمنهويىةءئؤ",
    ["a", "b", "t", "th", "j", "h", "kh", "d", "th", "r", "z", "s", "sh", "s", "d", "t", "z",
     "a", "gh", "f", "q", "k", "l", "m", "n", "h", "w", "y", "a", "a", "", "e", "o"],
    strict=True))
_LATIN_SPECIAL = str.maketrans({"ß": "ss", "ø": "o", "ł": "l", "đ": "d", "æ": "ae", "œ": "oe", "ı": "i"})


_SOUNDS = {

    "ب": "[bp]{1,2}", "ت": "t{1,2}", "ث": "(?:th|s|t)", "ج": "(?:dj|[jg]{1,2})", "ح": "[h7]{1,2}",
    "خ": "(?:kh|k|5)",

    "د": "d{1,2}", "ذ": "(?:th|dh|z|d)", "ر": "r{1,2}", "ز": "z{1,2}", "س": "(?:ss?|c)", "ش": "(?:sh|ch)",
    "ص": "s{1,2}",

    "ض": "(?:dh|dd?)", "ط": "t{1,2}", "ظ": "(?:dh|th|z)", "ع": "(?:[aeiou3]{1,2})?", "غ": "(?:gh|g)",
    "ف": "(?:ff?|ph|v)",
    "ق": "(?:[qkgc])", "ك": "(?:kk?|c|q)", "ل": "l{1,2}", "م": "m{1,2}", "ن": "n{1,2}", "ه": "h", "ى": "[aiy]",
    "و": "(?:w{1,2}|v|oo|ou|ow|aw|u|o)", "ي": "(?:y{1,2}|ee|ei|ai|ay|ey|ie|i|e)", "ء": "", "ة": "[aeht]{1,2}"}
# Cyrillic and Greek have usual Latin letters. Other scripts are searched for as they are written.
_ROMAN = str.maketrans(dict(zip(

    "абвгдеёжзийклмнопрстуфхцчшщъыьэюяіїєґў", ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y",
    "k", "l", "m",

    "n", "o", "p", "r", "s", "t", "u", "f", "kh", "ts", "ch", "sh", "shch", "", "y", "", "e", "yu", "ya",
    "i", "yi",
    "ye", "g", "u"], strict=True)) | dict(zip(

    "αβγδεζηθικλμνξοπρσςτυφχψωάέήίόύώϊϋ", ["a", "v", "g", "d", "e", "z", "i", "th", "i", "k", "l", "m",
    "n", "x", "o",

    "p", "r", "s", "s", "t", "y", "f", "ch", "ps", "o", "a", "e", "i", "i", "o", "y", "o", "i",
    "y"], strict=True)))
_OTHER_SCRIPT = re.compile("[\u0370-\u052f]")
_UNSPACED = re.compile("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")  # Japanese, Chinese, Korean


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


_FOLDED_NAMES = {_fold_arabic(k): v for k, v in ARABIC_NAMES.items()}


# Latin spelling: the Arabic names that it may stand for.
_KNOWN: dict[str, set[str]] = {}
for _name, _latin in _FOLDED_NAMES.items():
    for _one in _latin:
        _KNOWN.setdefault(_one, set()).add(_name)
_PARTICLES = {"bin", "ibn", "ben", "bint", "abu", "de", "da", "del", "la", "van", "von", "der", "den",
    "di", "al", "el",
              "بن", "ابن", "بنت", "ابو", "آل", "ال"}


_TITLES = {"dr", "prof", "eng", "mr", "mrs", "ms", "miss", "sir", "sheikh", "captain", "coach", "the",
    "real", "official",
           "د", "دكتور", "الدكتور", "م", "مهندس", "المهندس", "ا", "استاذ", "الاستاذ", "الشيخ", "شيخ",
           "السيد", "المحامي",
           "الكابتن", "كابتن", "المستشار"}


def split_name(text: str) -> list[str]:
    text = re.sub(r"\bعبد\s+(?=ال)", "عبد", _normalise_arabic(text))
    text = re.sub(r"\b(al|el)[-\s]+(?=\w)", r"\1", text, flags=re.I)  # Al-Hazmi -> AlHazmi
    text = re.sub(r"\b(abd|abd[aeu]l)[-\s]+(?=\w)", r"\1", text, flags=re.I)  # Abdul Rahman -> AbdulRahman
    # Vowel signs of Indian and other scripts belong to the word, although they are no letters.
    return "".join(c if c.isalnum() or c == "'" or unicodedata.category(c)[0] == "M" else " "
                   for c in text).split()


def _romanise(token: str) -> str:
    """A readable Latin spelling: the short vowels, which Arabic does not write, are put
    where they usually are (غول: ghoul, سمعان: samaan)."""
    out: list[tuple[str, bool]] = []  # the sound, and whether it is a vowel
    for i, letter in enumerate(token):
        first, last = i == 0, i == len(token) - 1
        after_vowel = bool(out) and out[-1][1]
        before_long = not last and token[i + 1] in "اويى"
        if letter in "وي" and not first and not after_vowel and not before_long:
            out.append(("ou" if letter == "و" and not last else "o" if letter == "و" else "i", True))
        elif sound := _ARABIC_LETTERS.get(letter, ""):
            out.append((sound, letter in "اعىةأؤئ"))
    text = ""
    for i, (sound, vowel) in enumerate(out):
        text += sound
        if not vowel and i + 1 < len(out) and not out[i + 1][1]:
            closing = i == len(out) - 2 and i > 0 and (len(out) > 3 or out[0][1])
            text += "a" if i == 0 or closing else ""
    return text


def _spellings(token: str) -> list[str]:
    if not re.search(r"[\u0600-\u06ff]", token):
        if _OTHER_SCRIPT.search(token):
            token = unicodedata.normalize("NFC", token.lower()).translate(_ROMAN)
            if _OTHER_SCRIPT.search(token):
                return []
        folded = unicodedata.normalize("NFKD", token.lower().translate(_LATIN_SPECIAL))
        clean = re.sub(r"[^a-z0-9]", "", folded)
        # A word in a script without a table here has no Latin spelling that could be guessed.
        return [clean] if clean and not re.search(r"[^\W\d_a-z]", folded) else []
    if _fold_arabic(token) in _FOLDED_NAMES:
        return _FOLDED_NAMES[_fold_arabic(token)]
    if token.startswith("ال") and len(token) > 4:
        rest = _spellings(token[2:])
        return [a + s for s in rest for a in ("al", "el")]
    romanised = _romanise(token)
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
    return [s for s in map(_spellings, split_name(full_name)) if s]


def _all_spelled(full_name: str) -> bool:
    """Every part has a Latin spelling. Otherwise a guess would be made of one part only."""
    words = split_name(full_name)
    return bool(words) and len(name_tokens(full_name)) == len(words)


def latin_queries(full_name: str, limit: int = 3) -> list[str]:
    """The name as typed, plus likely Latin spellings of an Arabic, Cyrillic or Greek name."""
    queries = [" ".join(full_name.split())]
    if re.search(r"[\u0370-\u06ff]", full_name) and _all_spelled(full_name):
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
    if not _all_spelled(full_name):
        return []
    ranked = []
    for i, parts in enumerate(product(*name_tokens(full_name))):
        if i >= 6 or not parts:
            break
        # Alternative spellings are interleaved so a low limit still covers them.
        ranked += [(j + 2 * i, name) for j, name in enumerate(_patterns(parts))]
    ranked.sort(key=lambda item: item[0])
    return list(dict.fromkeys(name for _, name in ranked))[:limit]


def _sounds(token: str) -> re.Pattern:
    """Every usual Latin spelling of an Arabic word. Short vowels may stand between the letters."""
    article = token.startswith("ال") and len(token) > 4
    token = token[2:] if article else token
    parts = []
    for i, letter in enumerate(token):
        if letter == "ا":
            parts.append("[aeiou]" if i == 0 else "[aeu]{1,2}")
        elif i == len(token) - 1 and letter in "ةه":
            parts.append("(?:[ae]?[ht]?)")
        else:
            parts.append(_SOUNDS.get(letter, re.escape(letter)))
    return re.compile(("(?:[aeu]l)?" if article else "") + "[aeiou]?".join(parts))


def _plain_latin(word: str) -> str:
    """One form for spellings of the same sound: Elghoul and Alghool, Aiman and Ayman."""
    word = re.sub("^el(?=.{4})", "al", word)
    for pattern, to in (("^abd[aeu]l+", "abdul"), ("ph", "f"), ("ou|oo", "u"), ("ee|y", "i"), (r"(.)\1", r"\1")):
        word = re.sub(pattern, to, word)
    return word


def same_word(a: str, b: str) -> bool:
    """The same part of a name, also in another script or another usual spelling."""
    a, b = (_fold_arabic(_normalise_arabic(w.casefold())) for w in (a, b))
    if a == b:
        return True
    arabic = [bool(re.search("[\u0600-\u06ff]", w)) for w in (a, b)]
    if all(arabic):
        return a.removeprefix("ال") == b.removeprefix("ال") and min(len(a), len(b)) > 2
    x, y = _spellings(a), _spellings(b)
    if {k for w in x for k in _KNOWN.get(w, ())} & {k for w in y for k in _KNOWN.get(w, ())}:
        return True
    if {_plain_latin(w) for w in x} & {_plain_latin(w) for w in y}:
        return True
    if any(arabic):
        word, latin = (a, y) if arabic[0] else (b, x)
        return word not in _FOLDED_NAMES and any(_sounds(word).fullmatch(w) for w in latin)
    return False


def _may_turn(tokens: list[str], text: str) -> bool:
    """Whether "Doe Jane" is Jane Doe. Not for "Ali Mohamed": both parts are first names, so
    that is another person, unless a comma says that the family name comes first."""
    return bool(re.search("[,،]", text)) or not any(k in _KNOWN or _fold_arabic(k) in _FOLDED_NAMES for k in (
        _normalise_arabic(tokens[-1].casefold()),))


def same_name(a: str, b: str) -> bool:
    """The whole name: as many parts, in the same order or with the family name first."""
    x, y = split_name(a), split_name(b)

    def equal(p: list[str], q: list[str]) -> bool:
        return len(p) == len(q) and all(map(same_word, p, q))

    return bool(x) and (equal(x, y) or len(x) > 1 and _may_turn(x, b) and equal([x[-1], *x[:-1]], y))


def is_name_of(full_name: str, shown: str) -> bool:
    """`shown` is the name of an account, so it must also begin with the first name (or the
    family name): "Iman Mohamed Ali" is not Mohamed Ali."""
    if not mentions_name(full_name, shown):
        return False
    tokens, words = split_name(full_name), split_name(shown)
    while len(words) > 1 and words[0].casefold() in _TITLES:
        words = words[1:]
    if _UNSPACED.search(full_name) or len(tokens) == 1:
        return True
    if not same_word(tokens[0], words[0]):
        if not (same_word(tokens[-1], words[0]) and _may_turn(tokens, shown)):
            return False
        words = [*words[1:], words[0]]
    # A name with a part left out must end as it was given: Mohamed Ali Hassan is not Mohamed Ahmed Ali.
    if not every_part(full_name, shown) and not same_word(tokens[-1], words[-1]):
        return False
    # The parts that are shown must keep their order: Mohamed Ali Ahmed is not Mohamed Ahmed Ali.
    rest = iter(words)
    return all(any(same_word(part, w) for w in rest) for part in tokens if any(same_word(part, w) for w in words))


def _middle_fits(between: list[str], middle: list[str]) -> bool:
    """The words between the first and the last name. Another middle name is another person;
    a missing one, or only its first letter, is usual."""
    between = [w for w in between if w.casefold() not in _PARTICLES]
    if not middle:
        return len(between) <= 2  # the name was given in two parts, and people have up to four
    return all(any(same_word(w, m) or len(w) == 1 and any(s[0] == w.casefold() for s in [m, *_spellings(m)])
                   for m in middle) for w in between)


def mentions_name(full_name: str, text: str) -> bool:
    """True if the text shows the name: its first and its last part, close to each other
    and without another middle name. One part alone is somebody else's name."""
    tokens, words = split_name(full_name), split_name(text)
    if not tokens:
        return False
    if _UNSPACED.search(full_name):  # written without spaces, with or without one after the family name
        whole = "".join(tokens).casefold()
        if len(whole) > 1 and whole in "".join(words).casefold():
            return True
    first = [i for i, w in enumerate(words) if same_word(tokens[0], w)]
    if len(tokens) == 1:
        return bool(first)
    last = [i for i, w in enumerate(words) if same_word(tokens[-1], w)]
    turned = _may_turn(tokens, text)
    middle = [w for w in tokens[1:-1] if w.casefold() not in _PARTICLES]
    return any(i < j <= i + 6 and _middle_fits(words[i + 1:j], middle)
               or i == j + 1 and turned  # Doe, Jane
               for i in first for j in last)


def every_part(full_name: str, text: str) -> bool:
    """The text shows every part of the name."""
    words = split_name(text)
    return mentions_name(full_name, text) and all(
        any(same_word(p, w) for w in words) for p in split_name(full_name))


def short_name(full_name: str) -> str:
    """The first and the last part of a name of three or more, as many people write it."""
    parts = split_name(full_name)
    return f"{parts[0]} {parts[-1]}" if len(parts) > 2 and not _UNSPACED.search(full_name) else ""


def script(text: str) -> str:
    """The script of a text, by its first letter: ARABIC, LATIN, CYRILLIC, ..."""
    letter = next((c for c in text if c.isalpha()), " ")
    name = unicodedata.name(letter, "").split(" ")[0].split("-")[0]
    if name == "SPACE":  # no letter at all
        return ""
    return "CJK" if name in ("HIRAGANA", "KATAKANA") else name


def only_scripts(text: str, scripts: set[str]) -> str:
    """The text without the words in other scripts."""
    return " ".join(w for w in re.split(r"[\s/|()\[\]]+", text) if not script(w) or script(w) in scripts)


def shows_name(full_name: str, texts) -> bool:
    """The same for several separate texts: the parts must stand in one of them together."""
    return any(mentions_name(full_name, text) for text in texts if text)
