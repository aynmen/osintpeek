"""Collects small sites for the widest search: servers of the fediverse, wikis and forums.

    python packaging/collect_sites.py FOLDER ask      # which servers answer, and with what software
    python packaging/collect_sites.py FOLDER check    # does the program tell a real account from a made-up one?
    python packaging/collect_sites.py FOLDER write    # osintpeek/data/widest.json

A number after the first two steps says how many servers are asked at once.

Every step continues where it stopped. The names of the accounts used for the check stay in FOLDER.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from osintpeek.engine import CROWDED_PAUSE, Scanner, by_server, random_username  # noqa: E402
from osintpeek.models import Confidence, Status  # noqa: E402
from osintpeek.net import HttpFetcher  # noqa: E402
from osintpeek.photos import public_host  # noqa: E402
from osintpeek.sites import load_sites, widest_site  # noqa: E402

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; osintpeek)"}
AT_ONCE = int(sys.argv[3]) if len(sys.argv) > 3 else 150  # few, if all are at one company
MASTODON = {"mastodon", "hometown", "glitchcafe", "ecko", "fedibird", "kmyblue"}
OTHERS = {"pleroma": "pleroma", "akkoma": "pleroma", "gotosocial": "gotosocial", "pixelfed": "pixelfed",
          "friendica": "friendica", "peertube": "peertube", "lemmy": "lemmy", "forgejo": "git", "gitea": "git",
          "writefreely": "writefreely"}
MISSKEY = {"misskey", "sharkey", "firefish", "calckey", "iceshrimp", "foundkey", "cherrypick", "catodon",
           "iceshrimp.net"}
# One account works on every wiki of these, so more of them would only repeat a site.
FARMS = re.compile(r"(^|\.)(fandom\.com|wikia\.\w+|wiki[mp]edia\.org|wiktionary\.org|miraheze\.org|wiki\.gg"
                   r"|wiki(books|news|quote|source|versity|voyage|data)\.org|shoutwiki\.com|wikidot\.com"
                   r"|telepedia\.net|wikitide\.org)$")
ADULT = re.compile(r"porn|nsfw|sex|hentai|lewd|kink|fetish|erotic|xxx|yiff|boob|dick|cum\b|bdsm|futa", re.I)


def rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text("utf-8").splitlines()] if path.exists() else []


async def many(items: list, work, path: Path, at_once: int = AT_ONCE) -> None:
    """Runs `work` for every item and adds each answer to the file at once. Sites that share a crowded server
    are asked one after the other: it shuts out whoever is in a hurry."""
    crowded = {x["host"]: x for x in items if "ucoz" in (x["kind"], x.get("software"))}
    waiting, done = iter([x for x in items if x["host"] not in crowded]), 0
    servers = await by_server(list(crowded)) if crowded else {}
    if crowded:
        (path.parent / "servers.json").write_text(json.dumps(servers), "utf-8")
    print(len(crowded), "sites on", len(servers), "crowded servers", flush=True)
    with path.open("a", encoding="utf-8") as out:
        async def worker(waiting, pause: float = 0):
            nonlocal done
            for item in waiting:
                for patience in range(8 if pause else 1):
                    await asyncio.sleep(pause)
                    try:
                        found = await asyncio.wait_for(work(item), 45)
                    except Exception as exc:  # any fault of a strange server only leaves that server out
                        found = {"why": type(exc).__name__}
                    if not pause or "imeout" not in (found or {}).get("why", ""):
                        break
                    if patience:  # twice in a row: shut out for a while
                        await asyncio.sleep(150)
                out.write(json.dumps({**item, **(found or {"why": "nothing"})}, ensure_ascii=False) + "\n")
                done += 1
                if done % 500 == 0:
                    out.flush()
                    print(done, "of", len(items), flush=True)
        await asyncio.gather(*(worker(waiting) for _ in range(at_once)), *(
            worker([crowded[h] for h in hosts], CROWDED_PAUSE) for hosts in servers.values()))


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(headers=HEADERS, timeout=9, follow_redirects=True, max_redirects=3,
                             limits=httpx.Limits(max_connections=AT_ONCE * 2, max_keepalive_connections=0))


async def discourse(web) -> set[str]:
    found = set()
    for words in (
            "order:latest", "order:featured", "#locale-en order:latest", "#locale-de", "#locale-fr",
            "#locale-es", "#locale-ru", "#locale-ja", "#locale-pt", "#locale-zh", "#locale-it", "#locale-nl",
            "#locale-pl", "#technology", "#gaming", "#education", "#finance", "#health", "#open-source",
            "#ai", "#other", "#international", "#hobby", "#travel", "#media", "#science"):
        for page in range(1, 11):
            reply = await web.get("https://discover.discourse.com/search.json", params={"q": words, "page": page})
            topics = reply.json().get("topics") or [] if reply.status_code == 200 else []
            found |= {urlsplit(x.get("featured_link") or "").netloc.lower() for x in topics}
            await asyncio.sleep(0.5)
            if not topics:
                break
    return found - {""}


async def with_threads(work) -> None:
    """Looking up names blocks a thread each, and the usual few would hold everything up."""
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(AT_ONCE))
    await work


UCOZ = ("ucoz.ru", "ucoz.com", "ucoz.net", "ucoz.ua", "ucoz.org", "ucoz.kz", "ucoz.lv", "ucoz.de", "ucoz.es",
        "ucoz.pl", "ucoz.ro", "ucoz.co.uk", "ucoz.ae", "ucoz.hu", "at.ua", "3dn.ru", "my1.ru", "clan.su", "moy.su",
        "do.am")
HOSTED = {"discourse.group": "discourse", "freeflarum.com": "flarum", "flarum.cloud": "flarum",
          **dict.fromkeys(UCOZ, "ucoz")}
PEERS = ("mastodon.social", "mstdn.social", "mas.to", "mastodon.online", "fosstodon.org", "hachyderm.io",
         "pawoo.net", "mstdn.jp", "techhub.social", "infosec.exchange", "social.vivaldi.net", "mastodon.world",
         "aus.social")
MEMBERS = 20  # a uCoz site with fewer is hardly a community
PER_SERVER = 15  # sites of one crowded server in the list


async def hosted(web) -> dict[str, str]:
    """Sites under one roof, each with members of its own, from a public list of subdomains."""
    found = {}
    for domain, kind in HOSTED.items():
        reply = await web.get("https://ip.thc.org/api/v1/subdomains/download",
                              params={"domain": domain, "limit": 50000, "hide_header": "true"})
        for line in reply.text.splitlines() if reply.status_code == 200 else []:
            host = line.strip().strip('"').lower().removeprefix("www.")
            if re.fullmatch(r"[a-z0-9][a-z0-9-]*\." + re.escape(domain), host):
                found[host] = kind
        await asyncio.sleep(1.5)
    return found


async def candidates(folder: Path) -> list[dict]:
    path = folder / "candidates.json"
    if path.exists():
        return json.loads(path.read_text("utf-8"))
    have = {urlsplit(s.url).netloc.lower().removeprefix("www.") for s in load_sites()}
    out: dict[str, dict] = {}
    async with httpx.AsyncClient(headers=HEADERS, timeout=60, follow_redirects=True) as web:
        for host in (await web.get("https://nodes.fediverse.party/nodes.json")).json():
            out.setdefault(host.lower(), {"host": host.lower(), "kind": "fediverse"})
        table = (await web.get("https://wikistats.wmcloud.org/api.php?action=dump&table=mediawikis&format=csv")).text
        for row in csv.DictReader(io.StringIO(table)):
            parts = urlsplit((row["statsurl"] or "").strip())
            host = parts.netloc.lower()
            if parts.path.endswith("api.php") and not FARMS.search(host):
                out.setdefault(host, {"host": host, "kind": "wiki", "api": parts.path})
        for host in await discourse(web):
            out.setdefault(host, {"host": host, "kind": "discourse"})
        for host, kind in (await hosted(web)).items():
            out.setdefault(host, {"host": host, "kind": kind})
        for server in PEERS:  # last: most of the servers that these have met are gone
            for host in (await web.get(f"https://{server}/api/v1/instance/peers")).json():
                out.setdefault(host.lower(), {"host": host.lower(), "kind": "fediverse"})
    good = [x for h, x in out.items() if re.fullmatch(r"([a-z0-9-]+\.)+[a-z][a-z0-9-]+", h)
            and not h.endswith((".onion", ".i2p", ".local", ".test", ".example"))
            and h.removeprefix("www.") not in have]
    path.write_text(json.dumps(good), "utf-8")
    return good


async def ask(folder: Path) -> None:
    items, path = await candidates(folder), folder / "asked.jsonl"
    print(Counter(x["kind"] for x in items))
    done = {x["host"] for x in rows(path)}

    async with client() as web:
        async def one(item: dict) -> dict | None:
            host = item["host"]
            if not await asyncio.to_thread(public_host, host):
                return {"why": "no such host"}
            if item["kind"] == "discourse":
                return {"software": "discourse", "names": ["system"]}
            if item["kind"] == "flarum":
                data = (await web.get(f"https://{host}/api/discussions?include=user")).json()
                people = [x["attributes"]["username"] for x in data.get("included", []) if x["type"] == "users"]
                return {"software": "flarum", "names": people[:5]}
            if item["kind"] == "ucoz":
                member = (await web.get(f"https://{host}/index/8-{MEMBERS}")).text
                if "8-0-" not in member and len(member) < 1000:
                    return {"why": "few members"}
                return {"software": "ucoz", "names": ucoz_names(member) or ucoz_names(
                    (await web.get(f"https://{host}/index/8-1")).text)}
            if item["kind"] == "wiki":
                reply = await web.get(f"https://{host}{item['api']}", params={
                    "action": "query", "format": "json", "list": "allusers", "aulimit": 5, "auwitheditsonly": 1,
                    "meta": "siteinfo", "siprop": "general|statistics"})
                data = reply.json()["query"]
                return {"software": "mediawiki", "users": data["statistics"]["users"],
                        "article": data["general"]["articlepath"], "names": [u["name"] for u in data["allusers"]]}
            links = (await web.get(f"https://{host}/.well-known/nodeinfo")).json()["links"]
            info = (await web.get(links[-1]["href"])).json()
            software = info["software"]["name"].lower()
            found = {"software": software, "title": str((info.get("metadata") or {}).get("nodeName") or "")[:80],
                     "users": ((info.get("usage") or {}).get("users") or {}).get("total") or 0}
            known = software in MASTODON or software in MISSKEY or software in OTHERS
            if found["users"] >= 2 and known:
                found["names"] = await names(web, host, software, info)
            return found

        await many([x for x in items if x["host"] not in done], one, path)


def ucoz_names(page: str) -> list[str]:
    found = re.findall(r"(?:Пользователь|Користувач|User)[^<]{0,12}</(?:div|b|td|span)>\s*(?:<[^>]+>\s*){0,3}"
                       r"([^<]{1,40})", page)
    return [n.strip() for n in found if re.fullmatch(r"[\w.\-]{2,40}", n.strip())][:2]


async def names(web, host: str, software: str, info: dict) -> list[str]:
    """Some real accounts of a server, from what it shows to everybody."""
    async def get(path: str, **options):
        try:
            reply = await web.request(options.pop("method", "GET"), f"https://{host}{path}", **options)
            return reply.json() if reply.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None

    if software in MISSKEY:
        found = [u.get("username") for u in await get("/api/users", method="POST", json={
            "limit": 5, "origin": "local", "sort": "+createdAt"}) or []]
    elif OTHERS.get(software) == "peertube":
        data = await get("/api/v1/accounts?count=20&sort=createdAt") or {}
        found = [a["name"] for a in data.get("data", []) if a.get("host") == host]
    elif software == "lemmy":
        found = [a["person"]["name"] for a in (await get("/api/v3/site") or {}).get("admins", [])]
    elif software == "writefreely":  # the page with the newest posts, if the server has one
        page = await web.get(f"https://{host}/read")
        found = re.findall(rf'href="(?:https://{re.escape(host)})?/([a-z0-9-]+)/[\w-]*"', page.text)
        found = [n for n in dict.fromkeys(found)
                 if n not in ("read", "css", "js", "img", "fonts", "about", "login")]
    elif OTHERS.get(software) == "git":
        found = [u["login"] for u in (await get("/api/v1/users/search?limit=5") or {}).get("data", [])]
    else:
        found = [a["acct"] for a in await get("/api/v1/directory?local=true&limit=5&order=active") or []]
        if not found:
            about = await get("/api/v1/instance") or await get("/api/v2/instance") or {}
            person = about.get("contact_account") or (about.get("contact") or {}).get("account") or {}
            found = [person.get("acct")]
    if not any(found):
        found = [str(u).rstrip("/").rpartition("/")[2].lstrip("@")
                 for u in (info.get("metadata") or {}).get("staffAccounts") or []]
    return [n for n in found if n and re.fullmatch(r"[\w.\-]{2,40}", n)][:5]


def rules(row: dict) -> list[str]:
    """The ways of asking this software, best first. They stand in the program: sites.WIDEST_RULES."""
    software = row["software"]
    if software in MASTODON:
        return ["mastodon", "mastodon-webfinger"]
    if software in MISSKEY:
        return ["misskey"]
    if software == "mediawiki":
        article = row.get("article") or ""
        return [f"mediawiki {row['api']} {article}"] if article.endswith("$1") else []
    return [OTHERS.get(software, software)]


async def check(folder: Path) -> None:
    path = folder / "checked.jsonl"
    done = {x["host"] for x in rows(path)}
    items = [x for x in rows(folder / "asked.jsonl") if (x.get("names") or x.get("software") == "writefreely")
             and x["host"] not in done and (x.get("users") or 9) >= 2]
    web = client()
    http = HttpFetcher(retries=0, interval=0.3)
    scanner = Scanner(http, concurrency=AT_ONCE)

    async def one(row: dict) -> dict:
        why = "no names"
        row["names"] = row.get("names") or await names(web, row["host"], row["software"], {})
        for rule in rules(row):
            site = widest_site(rule, row["host"])
            for name in row["names"][:3]:
                if not site.accepts(name):
                    continue
                real = await scanner.check(site, name)
                if real.status is not Status.FOUND:
                    why = f"real one: {real.status.value} {','.join(real.reasons)}"[:90]
                    if real.status is Status.NOT_FOUND:
                        continue
                    break
                made_up = await scanner.check(site, random_username(site, name))
                if made_up.status is Status.NOT_FOUND:
                    if real.confidence is Confidence.REVIEW:
                        why = "weak"
                        break
                    return {"rule": rule, "score": real.score}
                why = f"made-up one: {made_up.status.value}"
                break
        return {"why": why}

    try:
        await many(items, one, path)
    finally:
        await http.aclose()
        await web.aclose()


def write(folder: Path) -> None:
    groups: dict[str, list[str]] = {}
    shared = json.loads((folder / "servers.json").read_text("utf-8")) if (folder / "servers.json").exists() else {}
    server = {host: address for address, group in shared.items() for host in group}
    crowd = Counter()
    adult, seen = [], set()
    for row in sorted(rows(folder / "checked.jsonl"), key=lambda r: r["host"]):
        same = row["host"].removeprefix("www.")
        if row.get("rule") and same not in seen:
            seen.add(same)
            if row["rule"] == "ucoz":  # more than this and the server shuts out whoever searches
                address = server.get(row["host"], "")
                crowd[address] += 1
                if address and crowd[address] > PER_SERVER:
                    continue
            groups.setdefault(row["rule"], []).append(row["host"])
            if ADULT.search(row["host"] + " " + row.get("title", "")):
                adult.append(row["host"])
    data = {"adult": adult, "sites": dict(sorted(groups.items()))}
    text = json.dumps(data, ensure_ascii=False, indent=0) + "\n"
    (ROOT / "osintpeek/data/widest.json").write_text(text, "utf-8")
    print({k: len(v) for k, v in groups.items() if len(v) > 20})
    print("sites", sum(map(len, groups.values())), "adult", len(adult))


if __name__ == "__main__":
    place = Path(sys.argv[1])
    place.mkdir(parents=True, exist_ok=True)
    if sys.argv[2] == "write":
        write(place)
    else:
        asyncio.run(with_threads({"ask": ask, "check": check}[sys.argv[2]](place)))
