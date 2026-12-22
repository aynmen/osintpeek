"""Loads and validates site definitions (JSON/YAML)."""

from __future__ import annotations

import json
import re
import time
from dataclasses import MISSING, asdict, dataclass, field, fields
from importlib import resources
from pathlib import Path
from urllib.parse import quote, urlsplit

import yaml

from .files import data_dir, write_file
from .i18n import t

# How widely to search. Each level includes the ones before it.
QUICK, NORMAL, FULL = 1, 2, 3
DEPTHS = {"quick": QUICK, "normal": NORMAL, "full": FULL}
PLACEHOLDER = "{username}"
_HOST_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", re.I)


class SiteError(ValueError):
    """A site definition is unusable."""


@dataclass
class Site:
    name: str
    url: str                              # public profile URL
    probe_url: str = ""                   # URL to request, if different (e.g. API)
    category: str = "other"
    method: str = "GET"
    body: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    username_regex: str | None = None
    strip_chars: str = ""                 # characters the site drops from names
    present_status: list[int] = field(default_factory=lambda: [200])
    absent_status: list[int] = field(default_factory=lambda: [404, 410])
    present_text: list[str] = field(default_factory=list)
    absent_text: list[str] = field(default_factory=list)
    absent_body: list[str] = field(default_factory=list)  # the entire body, e.g. "[]"
    block_text: list[str] = field(default_factory=list)   # "search is disabled" and the like
    follow_redirects: bool = True
    requires_browser: bool = False
    nsfw: bool = False
    disabled: bool = False
    countries: list[str] = field(default_factory=list)  # two-letter codes; empty: international
    tier: int = QUICK                     # smallest search depth that includes the site
    known: list[str] = field(default_factory=list)  # real accounts, for `sites check`

    def __post_init__(self) -> None:
        self.probe_url = self.probe_url or self.url
        self.method = self.method.upper()
        for key in ("present_status", "absent_status", "present_text", "absent_text",
                    "absent_body", "block_text", "known", "countries"):
            value = getattr(self, key)
            if not isinstance(value, list):
                setattr(self, key, [value])
        # An empty marker would match every page.
        self.present_text = [t for t in self.present_text if t]
        self.absent_text = [t for t in self.absent_text if t]
        self.block_text = [t for t in self.block_text if t]
        if not self.name:
            raise SiteError("site without a name")
        for url in (self.url, self.probe_url):
            if urlsplit(url).scheme not in ("http", "https"):
                raise SiteError(f"{self.name}: not an http(s) URL: {url!r}")
        if PLACEHOLDER not in self.probe_url + (self.body or ""):
            raise SiteError(f"{self.name}: no {PLACEHOLDER} in the URL or body")
        if self.username_regex:
            try:
                re.compile(self.username_regex)
            except re.error as exc:
                raise SiteError(f"{self.name}: bad username_regex: {exc}") from exc

    @classmethod
    def from_dict(cls, data: dict) -> Site:
        if not isinstance(data, dict):
            raise SiteError(f"site entry is not an object: {data!r}")
        unknown = set(data) - {f.name for f in fields(cls)}
        if unknown:
            raise SiteError(f"{data.get('name')}: unknown keys {sorted(unknown)}")
        try:
            return cls(**data)
        except TypeError as exc:
            raise SiteError(f"{data.get('name')}: {exc}") from exc

    def to_dict(self) -> dict:
        """Only the values that differ from the defaults."""
        defaults = {f.name: f.default if f.default is not MISSING else
                    f.default_factory() if f.default_factory is not MISSING else MISSING
                    for f in fields(self)}
        data = {k: v for k, v in asdict(self).items() if v != defaults[k]}
        if data.get("probe_url") == self.url:
            del data["probe_url"]
        return data

    def _clean(self, username: str) -> str:
        return "".join(c for c in username if c not in self.strip_chars)

    def accepts(self, username: str) -> bool:
        name = self._clean(username)
        if not name:
            return False
        if self.username_regex and not re.fullmatch(self.username_regex, name):
            return False
        if PLACEHOLDER in urlsplit(self.probe_url).netloc:
            return bool(_HOST_LABEL.fullmatch(name))
        return True

    def profile_url(self, username: str) -> str:
        return self.url.replace(PLACEHOLDER, quote(self._clean(username), safe=""))

    def request_url(self, username: str) -> str:
        return self.probe_url.replace(PLACEHOLDER, quote(self._clean(username), safe=""))

    def request_body(self, username: str) -> str | None:
        if self.body is None:
            return None
        name = self._clean(username)
        is_json = self.body.lstrip()[:1] in ("{", "[")
        escaped = json.dumps(name)[1:-1] if is_json else quote(name, safe="")
        return self.body.replace(PLACEHOLDER, escaped)

    @property
    def host(self) -> str:
        """Rate-limiting key; shared by every username on the site."""
        return urlsplit(self.probe_url).netloc.replace(PLACEHOLDER + ".", "").lower()


def user_sites_dir() -> Path:
    return data_dir() / "sites.d"


def broken_file() -> Path:
    """Names of sites whose rules failed `sites check --prune`."""
    return data_dir() / "broken.json"


def broken_names() -> set[str]:
    try:
        return set(json.loads(broken_file().read_text("utf-8")))
    except (OSError, ValueError, TypeError):
        return set()


def list_age() -> int | None:
    """Days since the last `sites update`."""
    files = list(user_sites_dir().glob("*.json"))
    # never negative: a clock can be set back
    return max(0, int((time.time() - max(f.stat().st_mtime for f in files)) // 86_400)) if files else None


def write_names(path: Path, names: set[str]) -> None:
    write_file(path, json.dumps(sorted(names), ensure_ascii=False), private=False)


def _checked() -> dict[str, float]:
    try:
        times = json.loads((data_dir() / "checked.json").read_text("utf-8"))
        return {k: v for k, v in times.items() if isinstance(v, (int, float))}
    except (OSError, ValueError, AttributeError):
        return {}


def last_check() -> float:
    """When `sites check --rotate` last ran, or 0."""
    return max(_checked().values(), default=0)


def note_checked(names: list[str]) -> None:
    write_file(data_dir() / "checked.json", json.dumps(
        {**_checked(), **dict.fromkeys(names, time.time())}, ensure_ascii=False), private=False)


def least_recent(sites: list[Site]) -> list[Site]:
    """Never tested first, and among those the well-known ones."""
    times = _checked()
    return sorted(sites, key=lambda s: (times.get(s.name, 0), s.tier, s.name.lower()))


def parse_sites(text: str, *, is_yaml: bool = False) -> list[Site]:
    try:
        data = yaml.safe_load(text) if is_yaml else json.loads(text)
    except (ValueError, yaml.YAMLError) as exc:
        raise SiteError(f"cannot parse site database: {exc}") from exc
    entries = data.get("sites") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise SiteError("site database must be a list, or an object with a 'sites' list")
    return [Site.from_dict(e) for e in entries]


def load_file(path: Path) -> list[Site]:
    try:
        text = path.read_text(encoding="utf-8")
        return parse_sites(text, is_yaml=path.suffix.lower() in (".yml", ".yaml"))
    except SiteError as exc:
        raise SiteError(f"{path}: {exc}") from exc
    except OSError as exc:
        raise SiteError(f"{path}: {exc.strerror or exc}") from exc


def load_sites(extra: list[Path] = (), *, builtin: bool = True) -> list[Site]:
    """Merge databases. Explicit files win over built-in, built-in over sites.d."""
    groups = [load_file(Path(p)) for p in extra]
    prunable = len(groups) + 1  # index of the first downloaded database
    if builtin:
        text = resources.files("osintpeek").joinpath("data/sites.json").read_text("utf-8")
        groups.append(parse_sites(text))
        directory = user_sites_dir()
        if directory.is_dir():
            for path in sorted(directory.iterdir()):
                if path.suffix.lower() in (".json", ".yml", ".yaml"):
                    groups.append(load_file(path))

    broken = broken_names() if builtin else set()
    merged: list[Site] = []
    seen: set[str] = set()
    for number, site in ((i, s) for i, group in enumerate(groups) for s in group):
        parts = urlsplit(site.url.lower())
        keys = {
            "name:" + (re.sub(r"[\W_]", "", site.name.lower()) or site.name),
            "url:" + parts.netloc.removeprefix("www.") + parts.path.rstrip("/")
            # "?lang=en" does not make it another site, but "?user={username}" does.
            + (parts.query if PLACEHOLDER in parts.query else ""),
        }
        if not keys & seen:
            # The built-in sites are the ones people look for: never drop them silently.
            site.disabled = site.disabled or (number >= prunable and site.name in broken)
            merged.append(site)
        seen |= keys
    return merged


def select_sites(
    sites: list[Site],
    only: list[str] = (),
    exclude: list[str] = (),
    categories: list[str] = (),
    nsfw: bool = False,
    depth: int = FULL,
    countries: list[str] = (),
) -> list[Site]:
    known = {s.name.lower() for s in sites}
    missing = [n for n in [*only, *exclude] if n.lower() not in known]
    if missing:
        raise SiteError(t("unknown site(s): {names} (see `osintpeek sites list`)",
                          names=", ".join(missing)))
    only_l, exclude_l = {n.lower() for n in only}, {n.lower() for n in exclude}
    cats = {c.lower() for c in categories}
    codes = {"gb" if c == "uk" else "!gb" if c == "!uk" else c for c in map(str.lower, countries)}
    without = {c[1:] for c in codes if c.startswith("!")}  # "!ru": every country but this one
    lands = {c for c in codes if not c.startswith("!")}
    chosen = []
    for site in sites:
        name = site.name.lower()
        if name in exclude_l or (cats and site.category.lower() not in cats) \
                or (lands and not lands & {c.lower() for c in site.countries}) \
                or without & {c.lower() for c in site.countries}:
            continue
        if only_l:
            if name in only_l:  # naming a site overrides the disabled/nsfw filters
                chosen.append(site)
        elif not site.disabled and (nsfw or not site.nsfw) and site.tier <= depth:
            chosen.append(site)
    return chosen
