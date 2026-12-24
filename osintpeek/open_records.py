"""What people publish and public registers hold: the latest public posts of an account, the companies
in which somebody has a post, and the known leaks of a site. Free sources, without an account or a key.
"""

from __future__ import annotations

import asyncio
import html
import re
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlsplit

import httpx

from .extract import without_tags
from .names import is_name_of, script, split_name
from .providers import BaseProvider, _json, ask

POSTS = 5       # of each account
ACCOUNTS = 12   # that are asked for their posts
COMPANIES = 25  # of each register


def _short(text: object, limit: int = 160) -> str:
    text = " ".join(html.unescape(without_tags(str(text or ""))).split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


def _post(date: object, text: object, url: str) -> dict:
    return {"date": str(date or "")[:10], "text": _short(text), "url": url}


class _Posts(BaseProvider):
    kind = "public posts"
    host = ""  # accounts on this host are asked


class BlueskyFeed(_Posts):
    name, host = "Bluesky (posts)", "bsky.app"

    async def query(self, client, target):
        data = await _json(client, "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed", actor=target,
                           limit=20, filter="posts_no_replies")
        own = [x["post"] for x in data["feed"] if not x.get("reason")]  # without what the account only shared
        return [_post(p["record"].get("createdAt"), html.escape(p["record"].get("text") or ""),
                      f"https://bsky.app/profile/{target}/post/{p['uri'].rpartition('/')[2]}") for p in own]


class MastodonPosts(_Posts):
    name, host = "Mastodon (posts)", "mastodon.social"

    async def query(self, client, target):
        api = "https://mastodon.social/api/v1/accounts"
        account = await _json(client, f"{api}/lookup", acct=target)
        posts = await _json(client, f"{api}/{int(account['id'])}/statuses", limit=POSTS, exclude_reblogs="true",
                            exclude_replies="true")
        return [_post(p["created_at"], p["content"], p["url"]) for p in posts]


class HackerNewsPosts(_Posts):
    name, host = "Hacker News (posts)", "news.ycombinator.com"

    async def query(self, client, target):
        data = await _json(client, "https://hn.algolia.com/api/v1/search_by_date", tags=f"author_{target}",
                           hitsPerPage=POSTS)
        return [_post(x["created_at"], x.get("comment_text") or html.escape(x.get("title") or ""),
                      f"https://news.ycombinator.com/item?id={x['objectID']}") for x in data["hits"]]


class DevPosts(_Posts):
    name, host = "DEV Community (posts)", "dev.to"

    async def query(self, client, target):
        data = await _json(client, "https://dev.to/api/articles", username=target, per_page=POSTS)
        return [_post(x["published_at"], html.escape(x["title"]), x["url"]) for x in data]


class MediumPosts(_Posts):
    name, host = "Medium (posts)", "medium.com"

    async def query(self, client, target):
        reply = await client.get(f"https://medium.com/feed/@{quote(target)}", follow_redirects=True)
        reply.raise_for_status()
        found = []
        for item in re.findall(r"<item>(.*?)</item>", reply.text, re.S):
            title, link, date = (re.search(rf"<{tag}>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</{tag}>", item, re.S)
                                 for tag in ("title", "link", "pubDate"))
            if title and link and date:
                found.append(_post(parsedate_to_datetime(date[1]).date(), title[1],
                                   html.unescape(link[1]).partition("?")[0]))
        return found


class LemmyActivity(_Posts):
    name, host = "Lemmy (posts)", "lemmy.world"

    async def query(self, client, target):
        data = await _json(client, "https://lemmy.world/api/v3/user", username=target, limit=POSTS, sort="New")
        return [*(_post(x["post"]["published"], html.escape(x["post"]["name"]), x["post"]["ap_id"])
                  for x in data["posts"]),
                *(_post(x["comment"]["published"], html.escape(x["comment"]["content"]), x["comment"]["ap_id"])
                  for x in data["comments"])]


class TelegramChannel(_Posts):
    """Public channels only. The page of a person has no posts."""

    name, host = "Telegram (channel posts)", "t.me"

    async def query(self, client, target):
        reply = await client.get(f"https://t.me/s/{quote(target)}", follow_redirects=True)
        reply.raise_for_status()
        found = []
        for part in re.split(r'(?=data-post=")', reply.text)[1:]:
            number = re.match(r'data-post="[\w]+/(\d+)"', part)
            date = re.search(r'<time[^>]*datetime="([^"]+)"', part)
            text = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', part, re.S)
            if number and date and text:
                found.append(_post(date[1], text[1], f"https://t.me/{target}/{number[1]}"))
        return found


class LittleSis(BaseProvider):
    """Who has which post in companies and organisations (CC BY-SA 4.0)."""

    name, kind = "LittleSis", "companies"

    async def query(self, client, target):
        api = "https://littlesis.org/api/entities"
        found = []
        people = [x for x in (await _json(client, f"{api}/search", q=target))["data"]
                  if "Person" in (x["attributes"].get("types") or [])
                  and is_name_of(target, x["attributes"]["name"])]
        for person in people[:3]:
            data = await _json(client, f"{api}/{int(person['id'])}/relationships", category_id=1)
            for x in data["data"]:
                about = x["attributes"]
                company = re.search(r" at\s+(.+?)\s*$", about["description"] or "")
                if company:
                    found.append({"company": company[1], "role": about["description1"] or "",
                                  "person": person["attributes"]["name"], "place": "",
                                  "current": about["is_current"], "url": x["self"]})
        return found


class FrenchRegister(BaseProvider):
    """The official register of companies in France and their directors."""

    name, kind = "Annuaire des Entreprises (France)", "companies"

    async def query(self, client, target):
        words = split_name(target)
        if len(words) < 2:
            return []
        data = await _json(client, "https://recherche-entreprises.api.gouv.fr/search", nom_personne=words[-1],
                           prenoms_personne=" ".join(words[:-1]), type_personne="dirigeant", per_page=25)
        found = []
        for company in data["results"]:
            for person in company.get("dirigeants") or []:
                name = f"{person.get('prenoms') or ''} {person.get('nom') or ''}".strip()
                if is_name_of(target, name):  # the date of birth, which it also gives, is not kept
                    page = f"https://annuaire-entreprises.data.gouv.fr/entreprise/{company['siren']}"
                    found.append({"company": company["nom_complet"], "role": person.get("qualite") or "",
                                  "person": name.title(), "current": company.get("etat_administratif") == "A",
                                  "place": ((company.get("siege") or {}).get("libelle_commune") or "").title(),
                                  "url": page})
                    break
        return found


class SiteLeaks(BaseProvider):
    """Leaks of a whole site, not of a person (CC BY 4.0)."""

    name, kind = "Have I Been Pwned (sites)", "leaks"

    async def query(self, client, target):
        data = await _json(client, "https://haveibeenpwned.com/api/v3/breaches", domain=target)
        return [{"name": x["Title"], "date": x["BreachDate"], "accounts": x["PwnCount"], "data": x["DataClasses"],
                 "url": f"https://haveibeenpwned.com/Breach/{quote(x['Name'])}"} for x in data]


FEEDS = [BlueskyFeed(), MastodonPosts(), HackerNewsPosts(), DevPosts(), MediumPosts(), LemmyActivity(),
         TelegramChannel()]
REGISTERS, LEAKS = [LittleSis(), FrenchRegister()], SiteLeaks()


def _feeds(results: list, skip: set[str]) -> list[tuple[_Posts, str, object]]:
    by_host = {p.host: p for p in FEEDS if p.name not in skip}
    found = {}
    for r in results:
        provider = by_host.get((urlsplit(r.url).hostname or "").removeprefix("www."))
        if not provider:
            continue
        address = urlsplit(r.url)
        name = r.username if address.query else address.path.rstrip("/").rpartition("/")[2].lstrip("@")
        if re.fullmatch(r"[\w.\-]+", name):
            found.setdefault((provider.name, name.lower()), (provider, name, r))
    return list(found.values())[:ACCOUNTS]


async def find_posts(results: list, skip: set[str], *, proxy: str | None = None,
                     transport: httpx.AsyncBaseTransport | None = None) -> list[dict]:
    """The latest public posts of these accounts, newest first."""
    wanted = _feeds(results, skip)
    if not wanted:
        return []
    options = {"transport": transport} if transport else {"proxy": proxy}
    turns = {p.name: asyncio.Lock() for p in FEEDS}
    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "osintpeek"}, **options) as client:
        async def one(provider: _Posts, name: str, result) -> dict:
            async with turns[provider.name]:  # several names at once look like an attack to a site
                answer = await ask(client, name, provider.query, 15)
            posts = [] if isinstance(answer, str) else sorted(answer, key=lambda p: p["date"], reverse=True)
            return {"site": result.site, "username": result.username, "url": result.url,
                    "posts": [p for p in posts if p["text"]][:POSTS]}

        found = await asyncio.gather(*(one(*w) for w in wanted))
    return sorted((f for f in found if f["posts"]), key=lambda f: f["posts"][0]["date"], reverse=True)


def _by_company(items: list[dict]) -> list[dict]:
    """One entry for each person and company, with all the posts."""
    out: dict[tuple[str, str], dict] = {}
    for item in items:
        same = out.setdefault((item["person"].casefold(), item["company"].casefold()), {**item, "role": ""})
        same["role"] = ", ".join(dict.fromkeys(filter(None, [*same["role"].split(", "), item["role"]])))
        if item["current"] and not same["current"]:
            same |= {"current": True, "url": item["url"]}
    return list(out.values())


async def find_companies(full_name: str, skip: set[str], *, proxy: str | None = None,
                         transport: httpx.AsyncBaseTransport | None = None) -> list[dict]:
    """Posts in companies of people with exactly this name. The registers know Latin names only,
    and a name is never translated."""
    if script(full_name) != "LATIN" or len(split_name(full_name)) < 2:
        return []
    options = {"transport": transport} if transport else {"proxy": proxy}
    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "osintpeek"}, **options) as client:
        async def one(provider: BaseProvider) -> dict:
            answer = await ask(client, full_name, provider.query, 20)
            failed = isinstance(answer, str)
            return {"source": provider.name, "items": [] if failed else _by_company(answer)[:COMPANIES],
                    "error": answer if failed else ""}

        found = await asyncio.gather(*(one(p) for p in REGISTERS if p.name not in skip))
    return [f for f in found if f["items"] or f["error"]]
