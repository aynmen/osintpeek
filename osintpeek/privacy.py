"""Removes personal details from copies that will be shared, and from logs."""

from __future__ import annotations

import logging
import re

from .mail import _ADDRESS

_PHONE = re.compile(r"(?<![\w/=.\-])\+?\(?\d[\d ().\-]{7,20}\d(?![\w/])")
_DROP = {"location", "public id", "avatar", "picture_hash", "joined", "occupation", "company",
         "first archived", "last archived", "archive", "keywords", "last active", "pages"}


def redact_text(text: str) -> str:
    text = _ADDRESS.sub("[e-mail]", text)
    if text.startswith(("http://", "https://")):
        return text  # long numbers in a URL are identifiers of pages

    def phone(match: re.Match) -> str:
        digits = sum(c.isdigit() for c in match[0])
        return "[phone]" if (match[0].startswith("+") and digits >= 8) or 10 <= digits <= 15 else match[0]

    return _PHONE.sub(phone, text)


def redact_data(data):
    """A copy of JSON-like data without e-mail addresses, phone numbers, places,
    work details, identifiers and pictures. Usernames and profile URLs stay: without
    them a report of accounts would say nothing."""
    if isinstance(data, dict):
        return {k: redact_data(v) for k, v in data.items() if k not in _DROP}
    if isinstance(data, (list, tuple)):
        return [redact_data(v) for v in data if not (isinstance(v, dict) and v.get("type") in _DROP)]
    return redact_text(data) if isinstance(data, str) else data


class RedactingFilter(logging.Filter):
    """Keeps e-mail addresses and phone numbers out of --debug output."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = redact_text(record.getMessage()), ()
        return True
