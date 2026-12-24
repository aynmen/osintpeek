"""Interface languages. English text is the key; each locale file translates it.

JSON and CSV reports keep their English field names and codes, so that other
programs can read them whatever the language.
"""

from __future__ import annotations

import json
import os
import re
import threading
from importlib import resources
from pathlib import Path

from .files import config_dir, write_file

LANGUAGES = {"en": "English", "ar": "العربية", "es": "Español", "fr": "Français", "de": "Deutsch",
             "pt": "Português", "ru": "Русский", "zh-Hans": "简体中文", "zh-Hant": "繁體中文",
             "ja": "日本語", "ko": "한국어"}
_YES = {"en": ("y", "yes"), "ar": ("نعم", "ن"), "es": ("s", "si", "sí"), "fr": ("o", "oui"), "de": ("j", "ja"),
        "pt": ("s", "sim"), "ru": ("д", "да"), "zh-Hans": ("是",), "zh-Hant": ("是",),
        "ja": ("はい",), "ko": ("예", "네")}
_NO = {"en": ("n", "no"), "ar": ("لا", "ل"), "es": ("n", "no"), "fr": ("n", "non"), "de": ("n", "nein"),
       "pt": ("n", "não", "nao"), "ru": ("н", "нет"), "zh-Hans": ("否",), "zh-Hant": ("否",),
       "ja": ("いいえ",), "ko": ("아니요", "아니오")}
_current = "en"
# The window shows what a search prints. Advice about commands and keys means nothing there.
IN_WINDOW = bool(os.environ.get("OSINTPEEK_PROGRESS"))
_WITHOUT_COMMANDS = {
    "Could not be checked (try --browser)": "Could not be checked",
    "Needs a browser (try --browser)": "Needs a browser",
    "Hidden by --strict, probably exist": "Hidden, probably exist",
    "Next check in {n} hours. Press Ctrl+C to stop.": "Next check in {n} hours.",
    "Direct requests to the target: no (add --probe)": "Direct requests to the target: no",
    "Still waiting for their retry time: {n} (--retry-now to skip the wait)":
        "Still waiting for their retry time: {n}",
    "The site list is {n} days old. To renew it: osintpeek sites update":
        "The site list is {n} days old. Update it for better results.",
    "Only the built-in sites are installed. To add thousands more, run: osintpeek sites update":
        "Only the built-in sites are installed. Update the site list to add thousands more.",
    "The disk is full. Free some space, then continue with: osintpeek search --resume DIR": "The disk is full.",
    "not a username: {name} (for a full name use --name)": "this value cannot be used: {name}",
    "unknown site(s): {names} (see `osintpeek sites list`)": "Unknown sites: {names}",
}
_table: dict[str, str] = {}


def load_table(code: str) -> dict[str, str]:
    if code == "en":
        return {}
    return json.loads(resources.files("osintpeek").joinpath(f"locale/{code}.json").read_text("utf-8"))


def set_language(code: str) -> None:
    global _current, _table
    _table, _current = load_table(code), code


def language() -> str:
    return _current


def t(text: str, **values) -> str:
    if IN_WINDOW:
        text = _WITHOUT_COMMANDS.get(text, text)
    text = _table.get(text, text)
    return text.format(**values) if values else text


def yes_no(answer: str) -> bool | None:
    answer = answer.strip().lower()
    if answer in (*_YES[_current], *_YES["en"]):
        return True
    return False if answer in (*_NO[_current], *_NO["en"]) else None


def yes_no_hint() -> str:
    return f"{_YES[_current][0]}/{_NO[_current][0]}"


def config_file() -> Path:
    return config_dir() / "config.json"


def load_config() -> dict:
    try:
        config = json.loads(config_file().read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return config if isinstance(config, dict) else {}


_saving = threading.Lock()


def save_config(**values) -> None:
    with _saving:  # else one of two changes at the same moment would be lost
        write_file(config_file(), json.dumps({**load_config(), **values}, ensure_ascii=False), private=False)


def saved_language() -> str | None:
    code = load_config().get("language")
    return code if code in LANGUAGES else None


def save_language(code: str) -> None:
    save_config(language=code)


def interface_language() -> str:
    """The graph interface has its own setting and starts in English."""
    code = load_config().get("ui_language")
    return code if code in LANGUAGES else "en"


def system_language() -> str:
    name = (os.environ.get("LC_ALL") or os.environ.get("LANG") or "en").lower()
    if name.startswith("zh"):
        return "zh-Hant" if re.match(r"zh[_-](tw|hk|mo|hant)", name) else "zh-Hans"
    return name[:2] if name[:2] in LANGUAGES else "en"


def reason(code: str) -> str:
    """A result's reason code in words."""
    how, _, rest = code.partition(": ")
    if how in ("browser", "by_hand"):
        return t(how.replace("_", " ")) + ": " + ", ".join(map(reason, rest.split(", ")))
    match = re.fullmatch(r"(unexpected_)?http_(\d+)", code)
    if match:
        return (t("unexpected reply") + " " if match[1] else "") + f"HTTP {match[2]}"
    if re.fullmatch(r"[a-z0-9_]+", code):
        return t(code) if code in _table else code.replace("_", " ")
    # Anything else is a low-level network message, which only exists in English.
    return code if _current == "en" else t("connection failed")


def http_failure(status: int) -> str:
    """Why a page could not be read, for somebody who does not know the numbers."""
    if status in (404, 410):
        return t("The page does not exist (HTTP {n})", n=status)
    if status >= 500 and status != 999:
        return t("The site does not work at the moment (HTTP {n})", n=status)
    return t("The site refuses automatic requests (HTTP {n})", n=status) if status in (
        401, 403, 405, 406, 407, 418, 429, 451, 999) else f"HTTP {status}"


def failure(text: str) -> str:
    """Why something could not be read: one of the codes of net.py, or already a sentence."""
    return reason(text) if re.fullmatch(r"[a-z_]+", text) else text


def site_label(name: str) -> str:
    return name.replace("(name search)", t("(name search)")).replace("(number)", t("(number)"))
