"""Finds a domain's subdomains from public records and, on request, checks them.

Collection is passive: only public databases are asked, never the target, and
names are never guessed. Resolving uses a public DNS service. Only `probe`
contacts the target, with ordinary read-only GET requests inside the scope.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import random
import re
import string
from dataclasses import asdict, dataclass, field
from html import unescape

import httpx

from .fingerprint import favicon_hash, icon_path, panel, technologies
from .i18n import t
from .models import Response
from .names import separator_variants
from .net import HostGate, parse_retry_after
from .noise import PARKED
from .providers import ask
from .urls import host as host_of
from .urls import join
from .verifier import is_challenge

log = logging.getLogger("osintpeek")
_NAME = re.compile(r"(?=.{1,253}$)([a-z0-9_]([a-z0-9_\-]{0,61}[a-z0-9_])?\.)+[a-z][a-z0-9\-]{1,62}")

# Service, CNAME ending, and the text it serves for an address nobody claimed.
# An empty text means the sign is that the CNAME target no longer resolves.
TAKEOVER = [
    ("GitHub Pages", ".github.io", "There isn't a GitHub Pages site here"),
    ("Heroku", ".herokuapp.com", "No such app"), ("Heroku", ".herokudns.com", "No such app"),
    ("Amazon S3", ".amazonaws.com", "NoSuchBucket"),
    ("Fastly", ".fastly.net", "Fastly error: unknown domain"),
    ("Shopify", ".myshopify.com", "Sorry, this shop is currently unavailable"),
    ("Pantheon", ".pantheonsite.io", "404 error unknown site"),
    ("Surge", ".surge.sh", "project not found"),
    ("Bitbucket", ".bitbucket.io", "Repository not found"),
    ("Read the Docs", ".readthedocs.io", "is unknown to Read the Docs"),
    ("Tumblr", "domains.tumblr.com", "Whatever you were looking for doesn't currently exist"),
    ("WordPress.com", ".wordpress.com", "Do you want to register"),
    ("Ghost", ".ghost.io", "Domain error"),
    ("Zendesk", ".zendesk.com", "Help Center Closed"),
    ("Netlify", ".netlify.app", "Not Found - Request ID"),
    ("Vercel", ".vercel-dns.com", "DEPLOYMENT_NOT_FOUND"), ("Vercel", ".vercel.app", "DEPLOYMENT_NOT_FOUND"),
    *(("Microsoft Azure", ending, "") for ending in (
        ".azurewebsites.net", ".cloudapp.net", ".cloudapp.azure.com", ".trafficmanager.net",
        ".blob.core.windows.net", ".azureedge.net", ".azure-api.net")),
    ("AWS Elastic Beanstalk", ".elasticbeanstalk.com", ""),
]


@dataclass
class Subdomain:
    name: str
    sources: list[str] = field(default_factory=list)
    addresses: list[str] = field(default_factory=list)
    cname: list[str] = field(default_factory=list)
    dangling: bool = False       # has a CNAME whose target does not exist
    # not resolved | dns error | not probed | live | http error | parked | soft 404 |
    # needs browser | internal | out of scope | no reply
    state: str = "not resolved"
    url: str = ""
    status_code: int | None = None
    title: str = ""
    server: str = ""
    length: int = 0
    body_hash: str = ""
    wildcard: bool = False
    potential_takeover: str = ""
    network: str = ""            # e.g. "AS54113 FASTLY"
    technologies: list[str] = field(default_factory=list)
    panel: str = ""              # a login page or a known management interface
    favicon_hash: int | None = None
    related: list[str] = field(default_factory=list)  # usernames appearing in the name

    def to_dict(self) -> dict:
        return asdict(self)


def clean_domain(text: str) -> str | None:
    text = text.strip().lower().removeprefix("*.").rstrip(".")
    if "://" in text:
        text = host_of(text)
    try:
        text = text.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return text if _NAME.fullmatch(text) else None


def in_scope(host: str, scope: list[str]) -> bool:
    """A name covers what is below it, "=name" only itself."""
    host = host.lower().rstrip(".")
    return any(host == s.removeprefix("=") or not s.startswith("=") and host.endswith("." + s) for s in scope)


# Passive collection

async def _crtsh(client, domain):
    reply = await client.get("https://crt.sh/", params={"q": f"%.{domain}", "output": "json"})
    reply.raise_for_status()
    return [n for row in reply.json() for n in row["name_value"].split("\n")]


async def _certspotter(client, domain):
    reply = await client.get("https://api.certspotter.com/v1/issuances", params={
        "domain": domain, "include_subdomains": "true", "expand": "dns_names"})
    reply.raise_for_status()
    return [n for row in reply.json() for n in row["dns_names"]]


async def _wayback(client, domain):
    reply = await client.get("https://web.archive.org/cdx/search/cdx", params={
        "url": domain, "matchType": "domain", "fl": "original", "limit": "20000",
        # Keys look like "org,example,www)/page". Comparing only their start gives
        # a few rows per subdomain instead of every archived page.
        "collapse": f"urlkey:{len(domain) + 6}"})
    reply.raise_for_status()
    return [host_of(line) for line in reply.text.splitlines()]


async def _anubis(client, domain):
    reply = await client.get(f"https://anubisdb.com/anubis/subdomains/{domain}")
    if reply.status_code == 404:  # its way of saying that it knows none
        return []
    reply.raise_for_status()
    return [n for n in reply.json() if isinstance(n, str)]


async def _rapiddns(client, domain):
    reply = await client.get(f"https://rapiddns.io/subdomain/{domain}", params={"full": "1"})
    reply.raise_for_status()
    return re.findall(r"<td>\s*([\w.\-]+)\s*</td>", reply.text)


async def _subdomain_center(client, domain):
    reply = await client.get("https://api.subdomain.center/", params={"domain": domain})
    reply.raise_for_status()
    return [n for n in reply.json() if isinstance(n, str)]


async def _urlscan(client, domain):
    reply = await client.get("https://urlscan.io/api/v1/search/",
                             params={"q": f"page.domain:{domain}", "size": "100"})
    reply.raise_for_status()
    return [row["page"]["domain"] for row in reply.json()["results"] if "domain" in row.get("page", {})]


async def _hackertarget(client, domain):
    reply = await client.get("https://api.hackertarget.com/hostsearch/", params={"q": domain})
    reply.raise_for_status()
    if "," not in reply.text:  # quota messages arrive with status 200
        raise ValueError(reply.text[:80])
    return [line.split(",")[0] for line in reply.text.splitlines()]


async def _thc(client, domain):
    reply = await client.get("https://ip.thc.org/api/v1/subdomains/download",
                             params={"domain": domain, "limit": "5000", "hide_header": "true"})
    reply.raise_for_status()
    return reply.text.split()


SOURCES = {"crt.sh": _crtsh, "Cert Spotter": _certspotter, "Wayback Machine": _wayback,
           "HackerTarget": _hackertarget, "Anubis": _anubis, "RapidDNS": _rapiddns,
           "Subdomain Center": _subdomain_center, "urlscan.io": _urlscan,
           "THC": _thc}


async def collect(client: httpx.AsyncClient, domain: str, on_source=lambda name, outcome: None,
                  skip: set[str] = frozenset()) -> tuple[list[Subdomain], dict[str, int | str]]:
    """Subdomains with the sources that list them, and per source the number of
    names or the reason it failed, so that silence is not read as "nothing"."""
    found: dict[str, Subdomain] = {domain: Subdomain(domain)}
    outcomes: dict[str, int | str] = {}

    async def one(source: str, query) -> None:
        names = await ask(client, domain, query)
        if isinstance(names, str):
            outcomes[source] = names
        else:
            names = {n for n in map(clean_domain, names) if n and in_scope(n, [domain])}
            outcomes[source] = len(names)
            for name in names:
                found.setdefault(name, Subdomain(name)).sources.append(source)
        on_source(source, outcomes[source])

    await asyncio.gather(*(one(*item) for item in SOURCES.items() if item[0] not in skip))
    for s in found.values():
        s.sources.sort()
    return sorted(found.values(), key=lambda s: s.name.split(".")[::-1]), outcomes


# DNS

async def _resolve(client: httpx.AsyncClient, name: str) -> tuple[list[str], list[str], bool]:
    status, answers = await dns_query(client, name, "A")
    cname = [a["data"].rstrip(".").lower() for a in answers if a["type"] == 5]
    addresses = sorted(a["data"] for a in answers if a["type"] == 1)
    if status == 0 and not addresses:  # some hosts only have an IPv6 address
        _, six = await dns_query(client, name, "AAAA")
        addresses = sorted(a["data"] for a in six if a["type"] == 28)
    return addresses, cname, bool(cname) and status == 3


async def dns_query(client: httpx.AsyncClient, name: str, kind: str) -> tuple[int, list[dict]]:
    """The status (0: exists, 3: does not) and the answers."""
    reply = await client.get("https://dns.google/resolve", params={"name": name, "type": kind})
    reply.raise_for_status()
    data = reply.json()
    if data["Status"] not in (0, 3):  # e.g. SERVFAIL: neither "exists" nor "does not"
        raise ValueError(f"DNS status {data['Status']}")
    return data["Status"], data.get("Answer", [])


class NoSuchDomain(ValueError):
    pass


async def dns_records(client: httpx.AsyncClient, domain: str) -> dict[str, list[str]]:
    """The domain's own records: who handles its mail, names and verification.
    A kind that could not be looked up is left out, unlike one that is empty.
    Raises NoSuchDomain if the name itself does not exist."""
    missing = set()

    async def one(kind: str, name: str, number: int) -> list[str] | None:
        for pause in (1, 0):
            try:
                status, answers = await dns_query(client, name, kind)
                if status == 3 and name == domain:
                    missing.add(kind)
                # Long TXT records arrive as several quoted pieces.
                return [re.sub(r'"\s*"', "", a["data"]).replace('"', "").rstrip(".")
                        for a in answers if a["type"] == number]
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                log.debug("%s %s: %r", kind, name, exc)
                await asyncio.sleep(pause)
        return None

    wanted = {"MX": ("MX", domain, 15), "NS": ("NS", domain, 2), "SOA": ("SOA", domain, 6),
              "CAA": ("CAA", domain, 257), "TXT": ("TXT", domain, 16), "DMARC": ("TXT", "_dmarc." + domain, 16)}
    answers = await asyncio.gather(*(one(*w) for w in wanted.values()))
    if missing and not any(answers):
        raise NoSuchDomain(t("The domain {name} does not exist", name=domain))
    out = {k: sorted(a) for k, a in zip(wanted, answers, strict=True) if a is not None}
    if "TXT" in out:
        out["SPF"] = [r for r in out["TXT"] if r.lower().startswith("v=spf1")]
        out["TXT"] = [r for r in out["TXT"] if r not in out["SPF"]]
    if "DMARC" in out:
        parent = domain
        while not (kept := [r for r in out["DMARC"] if r.lower().startswith("v=dmarc1")]) \
                and parent.count(".") > 1:  # a subdomain follows the policy of the domain above it
            parent = parent.partition(".")[2]
            above = await one("TXT", "_dmarc." + parent, 16)
            if above is None:
                del out["DMARC"]
                return out
            out["DMARC"] = above
        out["DMARC"] = kept
    return out


def mail_advice(records: dict[str, list[str]]) -> list[str]:
    """What lets others send mail in the domain's name."""
    out = []
    if any(re.search(r"\bp\s*=\s*(reject|quarantine)\b", r, re.I) for r in records.get("DMARC", [])):
        return out  # mail that fails the checks is refused, also when there is no SPF record
    if records.get("SPF") == []:
        out.append("no SPF record: anybody can claim to send mail from this domain")
    if records.get("DMARC") == []:
        out.append("no DMARC record: receivers are not told to reject forged mail")
    elif any(re.search(r"\bp\s*=\s*none\b", r, re.I) for r in records.get("DMARC", [])):
        out.append("DMARC only observes (p=none): forged mail is still delivered")
    return out


async def _resolve_twice(client: httpx.AsyncClient, name: str):
    try:
        return await _resolve(client, name)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        await asyncio.sleep(random.uniform(0.5, 1.5))
        return await _resolve(client, name)


async def resolve_all(client: httpx.AsyncClient, domain: str, subdomains: list[Subdomain],
                      on_done=lambda: None) -> None:
    slots = asyncio.Semaphore(20)

    async def one(s: Subdomain) -> None:
        try:
            await look_up(s)
        finally:
            on_done()

    async def look_up(s: Subdomain) -> None:
        async with slots:
            try:
                s.addresses, s.cname, s.dangling = await _resolve_twice(client, s.name)
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                log.debug("%s: %r", s.name, exc)
                s.state = "dns error"  # says nothing about whether the name exists
                return
        if s.addresses:
            s.state = "not probed"
        _check_takeover(s, "")

    # If a made-up name resolves, resolving proves nothing about the others.
    made_up = Subdomain("".join(random.choices(string.ascii_lowercase, k=14)) + "." + domain)
    await asyncio.gather(one(made_up), *(one(s) for s in subdomains))
    for s in subdomains:
        s.wildcard = bool(made_up.addresses) and s.name != domain and (
            set(s.addresses) <= set(made_up.addresses) and s.addresses != [])


WILDCARD = ("This domain answers for every name, also for made-up ones (wildcard DNS). These names prove "
            "nothing by themselves: {n}")


def shown_state(s: Subdomain) -> str:
    """A name that only the wildcard record answers was not found anywhere: any other would do as well."""
    return "wildcard DNS" if s.wildcard and s.state == "not probed" else s.state


def best_first(subdomains: list[Subdomain]) -> list[Subdomain]:
    last = {"wildcard DNS": 1, "dns error": 2, "not resolved": 3}
    return sorted(subdomains, key=lambda s: last.get(shown_state(s), 0))


def _check_takeover(s: Subdomain, body: str) -> None:
    """Only a hint for the owner. Nothing is ever claimed or registered."""
    for service, ending, text in TAKEOVER:
        # Many other Amazon services share the ending of S3 names.
        if any(c.endswith(ending) and (service != "Amazon S3" or re.search(r"\.s3[.-]", c))
               for c in s.cname):
            if s.dangling or text and text.lower() in body.lower():
                s.potential_takeover = service
                return


# Probing

def _public(addresses: list[str]) -> bool:
    return bool(addresses) and all(ipaddress.ip_address(a).is_global for a in addresses)


class Prober:
    def __init__(self, client: httpx.AsyncClient, scope: list[str], *, concurrency: int = 10,
                 interval: float = 0.5):
        self._client, self._scope = client, scope
        self._slots = asyncio.Semaphore(concurrency)
        self._gates: dict[str, HostGate] = {}
        self._interval = interval

    async def _get(self, url: str) -> tuple[Response, bool]:
        """Follows at most three redirects, and none that leaves the scope."""
        start = url
        for _ in range(4):
            host = host_of(url)
            gate = self._gates.setdefault(host, HostGate(1, self._interval))
            async with gate.slots:
                await gate.wait()
                async with self._slots, self._client.stream("GET", url) as r:
                    body = b""
                    async for chunk in r.aiter_bytes():
                        body += chunk
                        if len(body) > 500_000:
                            break
                if r.status_code in (429, 503):
                    gate.penalise(parse_retry_after(r.headers.get("retry-after")))
            response = Response(r.status_code, url, start, body.decode("utf-8", "replace"),
                                {k.lower(): v for k, v in r.headers.items()}, body)
            if not 300 <= r.status_code < 400 or not r.headers.get("location"):
                return response, False
            target = join(url, r.headers["location"])  # empty: not a web address
            if target == url:
                return response, False
            if not target or not in_scope(host_of(target), self._scope):
                return response, True
            url = target
        return response, False

    async def probe(self, s: Subdomain) -> None:
        if not s.addresses:
            return
        if not in_scope(s.name, self._scope):
            s.state = "out of scope"
            return
        if not _public(s.addresses):
            s.state = "internal"  # a public record that points into a private network
            return
        for scheme in ("https", "http"):
            try:
                response, left_scope = await self._get(f"{scheme}://{s.name}/")
                break
            except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
                log.debug("%s: %r", s.name, exc)
        else:
            s.state = "no reply"
            return
        title = re.search(r"<title[^>]*>(.*?)</title>", response.text, re.I | re.S)
        s.url, s.status_code = response.url, response.status
        s.title = re.sub(r"\s+", " ", unescape(title.group(1))).strip()[:200] if title else ""
        s.server = response.headers.get("server", "")[:100]
        s.length, s.body_hash = len(response.text), _body_hash(response.text)
        s.technologies, s.panel = technologies(response), panel(response)
        _check_takeover(s, response.text)
        if is_challenge(response):
            s.state = "needs browser"
        elif s.status_code >= 400:
            s.state = "http error"
        elif PARKED.search(response.text[:50_000]):
            s.state = "parked"
        else:
            s.state = "live"
            if s.status_code == 200 and not left_scope:
                await self._soft_404(s)
                await self._icon(s, response.text)

    async def _icon(self, s: Subdomain, html: str) -> None:
        url = join(s.url, icon_path(html))
        if not in_scope(host_of(url), self._scope):
            return
        try:
            response, _ = await self._get(url)
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            return
        if response.status == 200 and response.raw and not response.raw.lstrip()[:1] == b"<":
            s.favicon_hash = favicon_hash(response.raw)

    async def _soft_404(self, s: Subdomain) -> None:
        """A site that answers a made-up path with its start page shows the same
        page for everything, so its "200 OK" means little."""
        path = "".join(random.choices(string.ascii_lowercase, k=16))
        try:
            other, _ = await self._get(join(s.url, "/" + path))
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            return
        if other.status == 200 and _body_hash(other.text.replace(path, "")) == s.body_hash:
            s.state = "soft 404"


def _body_hash(text: str) -> str:
    """Ignores numbers and tokens, which change on every request."""
    text = re.sub(r"[0-9a-f]{16,}|\d+|nonce=\S+|\s+", "", text, flags=re.I)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# Correlation with people

def relate(domain: str, subdomains: list[Subdomain], usernames: list[str]) -> None:
    """Mark names like alice.example.com. A label can be a coincidence."""
    for s in subdomains:
        # Under alice.dev every name contains "alice", so only the domain itself counts.
        labels = set((s.name if s.name == domain else s.name.removesuffix(domain)).split("."))
        s.related = [u for u in usernames if labels & {v.lower() for v in separator_variants(u)}]


async def readme_mentions(client: httpx.AsyncClient, domain: str) -> list[dict]:
    """Public GitHub repositories whose README mentions the domain. Commit data
    is not read: it exposes e-mail addresses that people did not mean to publish."""
    try:
        reply = await client.get("https://api.github.com/search/repositories",
                                 params={"q": f'"{domain}" in:readme', "per_page": 20})
        reply.raise_for_status()
        return [{"owner": r["owner"]["login"], "repository": r["full_name"], "url": r["html_url"]}
                for r in reply.json()["items"]]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        log.debug("GitHub: %r", exc)
        return []
