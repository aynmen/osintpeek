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
from .i18n import load_table, t

# How widely to search. Each level includes the ones before it.
QUICK, NORMAL, FULL, WIDEST = 1, 2, 3, 4
ENOUGH = 30  # sites of one country, before those of the full search are added
DEPTHS = {"quick": QUICK, "normal": NORMAL, "full": FULL, "widest": WIDEST}
PLACEHOLDER = "{username}"
# Kinds of account numbers that can be searched for, and what each one looks like.
ID_TYPES = {
    "steam": r"7656119\d{10}", "vk": r"[1-9]\d{0,11}", "ok": r"[1-9]\d{5,14}", "github": r"[1-9]\d{0,11}",
    "stackoverflow": r"[1-9]\d{0,9}", "osu": r"[1-9]\d{0,9}", "deezer": r"[1-9]\d{0,13}",
    "bilibili": r"[1-9]\d{0,14}", "blogger": r"\d{15,21}", "yelp": r"[\w-]{22}", "yandex": r"[a-z0-9]{26}",
    "orcid": r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]",
}
# Networks that only their own gateway can reach.
NETWORKS = {"onion": "tor", "i2p": "i2p"}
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
    try_browser: bool = False             # refuses ordinary requests at times, but shows a browser its pages
    nsfw: bool = False
    disabled: bool = False
    countries: list[str] = field(default_factory=list)  # two-letter codes; empty: international
    tier: int = QUICK                     # smallest search depth that includes the site
    known: list[str] = field(default_factory=list)  # real accounts, for `sites check`
    id_type: str = ""                     # one of ID_TYPES: the site is asked for a number, not a username
    unused: list[str] = field(default_factory=list)  # numbers that nobody has, to compare a hit with
    shows_names: bool = False             # its profiles show the name of the owner
    marker_decides: bool = False          # a profile always shows present_text: without it nobody has the name
    login_decides: bool = False           # shows the login page for a name that nobody has, and only then
    always_show: bool = False             # listed for a person to check, whatever the program saw
    absent_unsure: bool = False           # says the same of a name that nobody has and of a restricted profile
    absent_wins: bool = False             # its marker of a profile is also on the page that says "no such user"
    crowded: bool = False                 # shares its server with thousands: those are asked one by one
    leads_to: list[str] = field(default_factory=list)  # [profile URL, pattern of the username in the page]

    def __post_init__(self) -> None:
        self.probe_url = self.probe_url or self.url
        self.method = self.method.upper()
        for key in ("present_status", "absent_status", "present_text", "absent_text",
                    "absent_body", "block_text", "known", "countries", "unused", "leads_to"):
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
        if self.id_type and (self.id_type not in ID_TYPES or not self.unused):
            raise SiteError(f"{self.name}: id_type needs one of {', '.join(ID_TYPES)}, and `unused`")
        if self.leads_to and (len(self.leads_to) != 2 or PLACEHOLDER not in self.leads_to[0]):
            raise SiteError(f"{self.name}: leads_to needs a URL with {PLACEHOLDER} and a pattern")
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
        data.pop("shows_names", None)  # from a list of the program, not a part of the rule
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

    @property
    def network(self) -> str:
        """"tor", "i2p", or "" for the ordinary internet."""
        return network_of(urlsplit(self.probe_url).hostname or "")


def network_of(host: str) -> str:
    return NETWORKS.get(host.rstrip(".").rpartition(".")[2].lower(), "")


def read_id(kind: str, text: str) -> str:
    """One spelling for an account number, or "" if it is none of this kind."""
    text = text.strip()
    if kind == "steam":  # the older ways to write the same number
        old = re.fullmatch(r"STEAM_[0-5]:([01]):(\d+)", text, re.I)
        new = re.fullmatch(r"\[?U:1:(\d+)\]?", text, re.I)
        if old or new:
            text = str(76561197960265728 + (int(old[2]) * 2 + int(old[1]) if old else int(new[1])))
    if kind == "orcid":
        text = re.sub(r"^https?://orcid\.org/", "", text, flags=re.I).upper()
    return text if re.fullmatch(ID_TYPES[kind], text, re.A) else ""


def user_sites_dir() -> Path:
    return data_dir() / "sites.d"


def broken_file() -> Path:
    """Names of sites whose rules failed `sites check --prune`."""
    return data_dir() / "broken.json"


def working_file() -> Path:
    """Names from the program's list of dead sites that passed a test on this computer."""
    return data_dir() / "working.json"


def read_names(path) -> set[str]:
    try:
        return set(json.loads(path.read_text("utf-8")))
    except (OSError, ValueError, TypeError):
        return set()


def broken_names() -> set[str]:
    """The list that comes with the program, corrected by the user's own tests. Both count, because
    a new version brings a newer list."""
    packaged = read_names(resources.files("osintpeek").joinpath("data/broken.json"))
    return packaged - read_names(working_file()) | read_names(broken_file())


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


def well_known() -> dict[str, int]:
    """The built-in sites and their order: first those that show their pages only to a browser."""
    entries = sorted(_data("sites.json")["sites"], key=lambda e: not e.get("requires_browser"))
    return {e["name"]: number for number, e in enumerate(entries)}


def load_file(path: Path) -> list[Site]:
    try:
        text = path.read_text(encoding="utf-8")
        return parse_sites(text, is_yaml=path.suffix.lower() in (".yml", ".yaml"))
    except SiteError as exc:
        raise SiteError(f"{path}: {exc}") from exc
    except OSError as exc:
        raise SiteError(f"{path}: {exc.strerror or exc}") from exc


def _data(name: str):
    return json.loads(resources.files("osintpeek").joinpath("data", name).read_text("utf-8"))


def understand(site: Site, answers: list[dict], moved: dict[str, str]) -> None:
    """The downloaded rules know the answers of common forum software in two or three languages only, and some
    addresses that have changed since."""
    if site.name in moved:
        parts = urlsplit(site.probe_url)
        host = parts.netloc.removeprefix("www.")
        there = {"www": f"https://www.{host}", "bare": f"https://{host}", "http": f"http://{parts.netloc}",
                 "http-www": f"http://www.{host}", "http-bare": f"http://{host}"}[moved[site.name]]
        here = f"{parts.scheme}://{parts.netloc}"
        site.probe_url = site.probe_url.replace(here, there, 1)
        site.url = site.url.replace(here, there, 1)
    for answer in answers:
        if answer["match"] in site.probe_url:
            for key in ("present_text", "absent_text", "block_text", "absent_status"):
                setattr(site, key, list(dict.fromkeys(getattr(site, key) + answer.get(key, []))))
            site.absent_wins = answer.get("absent_wins", False)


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
    helped, with_names = set(_data("browser.json")), set(_data("names.json"))
    answers, moved, decided = _data("answers.json"), _data("moved.json"), set(_data("decides.json"))
    asks_login = set(_data("login.json"))
    kinds = load_table("ar")  # every kind of site that the program has a word for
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
            site.try_browser = site.try_browser or site.name in helped
            site.shows_names = site.name in with_names
            site.crowded = site.crowded or "/index/8-0-" in site.probe_url  # at uCoz
            if number >= prunable:
                understand(site, answers, moved)
                site.marker_decides = site.name in decided
                site.login_decides = site.name in asks_login
                if site.category.lower() not in kinds:
                    site.category = "other"
            merged.append(site)
        seen |= keys
    return merged


# How the software of small servers is asked: (page of the profile, request, more of the rule).
_FINGER = "/.well-known/webfinger?resource=acct:{username}@{host}"
_HANDLE = {"username_regex": r"[A-Za-z0-9_]([A-Za-z0-9_.\-]{0,62}[A-Za-z0-9_])?", "absent_status": [400, 404, 410],
           "present_text": ['"subject"'], "headers": {"Accept": "application/jrd+json, application/json"}}
WIDEST_RULES = {
    "mastodon": ("/@{username}", "/api/v1/accounts/lookup?acct={username}",
                 {"username_regex": "[A-Za-z0-9_]{1,30}"}),
    "mastodon-webfinger": ("/@{username}", _FINGER, {**_HANDLE, "username_regex": "[A-Za-z0-9_]{1,30}"}),
    "misskey": ("/@{username}", _FINGER, {**_HANDLE, "username_regex": "[A-Za-z0-9_]{1,20}"}),
    "pleroma": ("/users/{username}", _FINGER, _HANDLE),
    "gotosocial": ("/@{username}", _FINGER, _HANDLE),
    "pixelfed": ("/{username}", _FINGER, _HANDLE),
    "friendica": ("/profile/{username}", _FINGER, _HANDLE),
    "peertube": ("/accounts/{username}", "/api/v1/accounts/{username}", {}),
    "lemmy": ("/u/{username}", _FINGER, _HANDLE),
    "writefreely": ("/{username}/", "/{username}/", {"category": "blog",
                                                       "username_regex": r"[A-Za-z0-9\-]{3,60}"}),
    "git": ("/{username}", "/api/v1/users/{username}", {"username_regex": r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,39}"}),
    "flarum": ("/u/{username}", "/u/{username}",
               {"category": "forum", "present_text": ['"attributes":{"username"'],
                "username_regex": r"[\w\-]{3,30}"}),
    "ucoz": ("/index/8-0-{username}", "/index/8-0-{username}",
             {"present_text": ["Информация о пользователе", "User's profile", "Інформація про користувача"],
              "absent_text": ["Пользователь не найден", "User not found", "Користувача не знайдено"],
              "crowded": True}),
    "discourse": ("/u/{username}/summary", "/u/{username}.json",
                  {"category": "forum", "username_regex": r"[\w.\-]{2,60}"}),
}


def widest_site(rule: str, host: str, nsfw: bool = False) -> Site:
    """One of the small servers. A wiki also says where its interface and its pages are."""
    kind, _, places = rule.partition(" ")
    if kind == "mediawiki":
        api, _, article = places.partition(" ")
        page = article.replace("$1", "User:{username}")
        ask = f"{api}?action=query&list=users&usprop=registration&format=json&ususers={{username}}"
        more = {"category": "reference", "present_text": ['"userid":'],
                "absent_text": ['"missing":', '"invalid":'],
                "username_regex": r"[^#<>\[\]|{}/@:%&?=+\s]{2,85}"}
    else:
        page, ask, more = WIDEST_RULES[kind]
    return Site(name=host, url=f"https://{host}{page}", probe_url=f"https://{host}{ask.replace('{host}', host)}",
                **{"category": "social", **more}, tier=WIDEST, nsfw=nsfw)


def load_widest(sites: list[Site]) -> list[Site]:
    """The small servers that only the widest search asks, without those that `sites` already has.
    They are kept apart, so that the other searches stay exactly as they are."""
    data = _data("widest.json")
    names, adult = {s.name.lower() for s in sites}, set(data["adult"])
    hosts = {urlsplit(s.url).netloc.lower().removeprefix("www.") for s in sites}
    return [widest_site(rule, host, host in adult) for rule, group in data["sites"].items() for host in group
            if host not in names and host.removeprefix("www.") not in hosts]


def with_widest(sites: list[Site]) -> list[Site]:
    """All sites of the widest search."""
    return sites + load_widest(sites)


def select_sites(
    sites: list[Site],
    only: list[str] = (),
    exclude: list[str] = (),
    categories: list[str] = (),
    nsfw: bool = False,
    depth: int = FULL,
    countries: list[str] = (),
    id_type: str | None = "",
    networks: set[str] | None = frozenset(),
) -> list[Site]:
    """`id_type`: only the sites that are asked for this kind of number; "" for usernames, None for both.
    `networks`: which of Tor and I2P can be reached; None if it does not matter."""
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
    if lands and not only_l:  # few sites belong to a country, and none of the well-known ones says so
        depth = max(depth, NORMAL)
        if sum(s.tier <= depth and bool(lands & {c.lower() for c in s.countries}) for s in sites) < ENOUGH:
            depth = max(depth, FULL)
    chosen = []
    for site in sites:
        name = site.name.lower()
        if id_type is not None and site.id_type != id_type \
                or networks is not None and site.network and site.network not in networks:
            continue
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
