"""URL helpers that never fail. Pages contain anything, also "http://[oops",
for which the standard functions raise ValueError."""

from __future__ import annotations

from urllib.parse import SplitResult, urljoin, urlsplit


def split(url: str) -> SplitResult:
    try:
        parts = urlsplit(url)
        _ = parts.hostname
        return parts
    except ValueError:
        return SplitResult("", "", "", "", "")


def host(url: str) -> str:
    return split(url).hostname or ""


def join(base: str, url: str) -> str:
    """Empty when the result would not be a usable web address."""
    try:
        full = urljoin(base, url)
    except ValueError:
        return ""
    return full if split(full).scheme in ("http", "https") and host(full) else ""
