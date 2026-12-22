"""Interface languages. English text is the key; each locale file translates it.

JSON and CSV reports keep their English field names and codes, so that other
programs can read them whatever the language.
"""

from __future__ import annotations

import json
import os
import re
from importlib import resources
from pathlib import Path

from .files import config_dir, write_file

LANGUAGES = {"ar": "العربية", "en": "English", "fr": "Français", "es": "Español"}
_YES = {"ar": ("نعم", "ن"), "en": ("y", "yes"), "fr": ("o", "oui"), "es": ("s", "si", "sí")}
_NO = {"ar": ("لا", "ل"), "en": ("n", "no"), "fr": ("n", "non"), "es": ("n", "no")}
_current = "en"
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


def save_config(**values) -> None:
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
    code = (os.environ.get("LC_ALL") or os.environ.get("LANG") or "en")[:2].lower()
    return code if code in LANGUAGES else "en"


def reason(code: str) -> str:
    """A result's reason code in words."""
    if code.startswith("browser: "):
        return t("browser") + ": " + ", ".join(map(reason, code[9:].split(", ")))
    match = re.fullmatch(r"(unexpected_)?http_(\d+)", code)
    if match:
        return (t("unexpected reply") + " " if match[1] else "") + f"HTTP {match[2]}"
    if re.fullmatch(r"[a-z0-9_]+", code):
        return t(code) if code in _table else code.replace("_", " ")
    # Anything else is a low-level network message, which only exists in English.
    return code if _current == "en" else t("connection failed")


def failure(text: str) -> str:
    """Why something could not be read: one of the codes of net.py, or already a sentence."""
    return reason(text) if re.fullmatch(r"[a-z_]+", text) else text


def site_label(name: str) -> str:
    return name.replace("(name search)", t("(name search)"))
