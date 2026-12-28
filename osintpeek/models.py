"""Data types shared by every module."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum


class Status(str, Enum):
    FOUND = "found"          # confidence is confirmed or probable
    UNCERTAIN = "uncertain"  # confidence is review
    NOT_FOUND = "not_found"
    BLOCKED = "blocked"      # refused: rate limit, ban or login wall; NOT "absent"
    NEEDS_BROWSER = "needs_browser"  # CAPTCHA or JavaScript page; NOT "absent" either
    ERROR = "error"
    INVALID = "invalid"      # the site cannot have a user with this name


# The person opened the page and said so. A later check by the program does not overrule it.
CHECK = "open_and_refresh"  # shown in every search, for a person to check
SEEN, NOT_SEEN = "seen_by_hand", "not_seen_by_hand"


class Confidence(str, Enum):
    CONFIRMED = "confirmed"
    PROBABLE = "probable"
    REVIEW = "review"


@dataclass
class Response:
    """What the verifier needs to know about an HTTP exchange."""

    status: int
    url: str                 # final URL, after any redirects
    requested_url: str
    text: str = ""
    headers: dict[str, str] = field(default_factory=dict)  # lower-case keys
    raw: bytes = b""         # only kept for pages of a domain scan


@dataclass
class Result:
    username: str
    site: str
    url: str
    status: Status
    category: str = "other"
    confidence: Confidence | None = None
    score: int = 0
    http_status: int | None = None
    reasons: list[str] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)
    # True/False only for --name scans: does the profile text mention the name?
    name_match: bool | None = None
    via_browser: bool = False
    # What the profile says about its owner: name, bio, location, ...
    facts: dict[str, str] = field(default_factory=dict)
    # Accounts the owner lists on the profile: {"site", "username", "url"}.
    links: list[dict[str, str]] = field(default_factory=list)
    derived: bool = False       # the username was derived, not typed by the user
    picture_hash: str = ""      # hexadecimal, see pictures.py
    keywords: list[str] = field(default_factory=list)  # --keywords that the page contains
    found_via: str = ""  # the profile whose link led here
    pages: list[str] = field(default_factory=list)  # links of the owner that lead to no known site

    def to_dict(self) -> dict:
        data = asdict(self)
        data["status"] = self.status.value
        data["confidence"] = self.confidence.value if self.confidence else None
        if not self.pages:  # reports and saved scans look as before where there is nothing to add
            del data["pages"]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> Result:
        data = dict(data)
        data["status"] = Status(data["status"])
        if data.get("confidence"):
            data["confidence"] = Confidence(data["confidence"])
        return cls(**data)
