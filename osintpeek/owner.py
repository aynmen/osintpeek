"""What the owner of an e-mail address publishes under it.

Asks public directories and archives for the whole address, and keeps only what contains
exactly that address: the part before the @ belongs to many people. Whether an
address is registered with some service is never tested: sign-up and password forms
would reveal accounts that their owner has not made public.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from dataclasses import dataclass, field
from html import unescape
from urllib.parse import quote, unquote

import httpx

from .names import separator_variants
from .providers import BaseProvider, ask

_SHARED = {"admin", "billing", "contact", "help", "hello", "hr", "info", "jobs", "mail", "marketing",
           "me", "news", "noreply", "no-reply", "office", "press", "privacy", "sales", "security",
           "service", "support", "team", "webmaster"}


@dataclass
class Finding:
    names: list[str] = field(default_factory=list)
    accounts: list[dict[str, str]] = field(default_factory=list)  # {"site", "username", "url"}
    facts: dict[str, str] = field(default_factory=dict)
    picture: str = ""
    mentions: list[dict[str, str]] = field(default_factory=list)  # {"title", "url"}: pages with the address


@dataclass
class Owner:
    address: str
    found: dict[str, Finding] = field(default_factory=dict)  # by source; empty findings are left out
    failed: dict[str, str] = field(default_factory=dict)     # source: why it gave no answer
    guesses: list[str] = field(default_factory=list)         # usernames made from the address
    empty: list[str] = field(default_factory=list)           # sources that answered, but do not have it


def _text(value) -> str:
    return re.sub(r"\s+", " ", value).strip()[:300] if isinstance(value, str) else ""


async def _get(client: httpx.AsyncClient, url: str, **params) -> httpx.Response | None:
    reply = await client.get(url, params=params or None, follow_redirects=True)
    if reply.status_code == 404:
        return None
    reply.raise_for_status()
    return reply


class Gravatar(BaseProvider):
    """The profile that its owner made public. Only a hash of the address is sent."""

    name, kind = "Gravatar", "e-mail owner"

    async def query(self, client, target):
        digest = hashlib.sha256(target.lower().encode()).hexdigest()
        reply = await _get(client, f"https://api.gravatar.com/v3/profiles/{digest}")
        if reply is None:
            return Finding()
        data = reply.json()
        out = Finding([n for n in [_text(data.get("display_name"))] if n], picture=_text(data.get("avatar_url")))
        out.facts = {name: value for name, key in (
            ("bio", "description"), ("location", "location"), ("company", "company"), ("occupation", "job_title"))
            if (value := _text(data.get(key)))}
        links = [("Gravatar", data.get("profile_url"))]
        links += [(a.get("service_label"), a.get("url")) for a in data.get("verified_accounts") or []
                  if a.get("is_hidden") is not True]
        for site, url in links:
            if _text(site) and _text(url).startswith("https://"):
                name = unquote(url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]).removeprefix("@")
                out.accounts.append({"site": _text(site), "username": name, "url": url})
        return out


class KeyServer(BaseProvider):
    """Names in PGP keys. Anybody can upload a key, so a name here proves little."""

    name, kind = "PGP keys", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://keyserver.ubuntu.com/pks/lookup", op="index", options="mr",
                           exact="on", search=target)
        out = Finding()
        for line in reply.text.splitlines() if reply else []:
            match = re.fullmatch(r"(.*?)\s*<([^<>]+)>", unquote(line.split(":")[1])) \
                if line.startswith("uid:") else None
            if match and match[2].lower() == target.lower() and _text(match[1]):
                name = re.sub(r"\s*\([^)]*\)$", "", _text(match[1]))  # a comment such as "(work)"
                if name.lower() not in map(str.lower, out.names):
                    out.names.append(name)
        return out


class GitHubOwner(BaseProvider):
    """GitHub accounts that show the address, and authors of public commits with it."""

    name, kind = "GitHub e-mail", "e-mail owner"

    async def query(self, client, target):
        out, seen = Finding(), set()

        def add(login: str, name: str) -> None:
            if login and login.lower() not in seen:
                seen.add(login.lower())
                out.accounts.append({"site": "GitHub", "username": login, "url": f"https://github.com/{login}"})
            if name and name.lower() not in map(str.lower, out.names):
                out.names.append(name)

        api = "https://api.github.com"
        # Both searches also return near matches, so every hit is compared with the address.
        reply = await _get(client, f"{api}/search/users", q=f'"{target}" in:email', per_page=3)
        for user in reply.json()["items"] if reply else []:
            record = await _get(client, f"{api}/users/{user['login']}")
            data = record.json() if record else {}
            if _text(data.get("email")).lower() == target.lower():
                add(data["login"], _text(data.get("name")))
        reply = await _get(client, f"{api}/search/commits", q=f"author-email:{target}", per_page=20)
        for commit in reply.json()["items"] if reply else []:
            author = commit["commit"]["author"]
            if _text(author.get("email")).lower() == target.lower():
                add(_text((commit.get("author") or {}).get("login")), _text(author.get("name")))
        return out


def _contains(address: str, *texts) -> bool:
    """The whole address, not the end or the beginning of a longer one."""
    pattern = re.compile(rf"(?<![\w.+\-]){re.escape(address)}(?![\w\-]|\.\w)", re.I)
    return any(pattern.search(re.sub(r"</?(?:em|mark|b|span)\b[^>]*>", "", unescape(x)))
               for x in texts if isinstance(x, str))


class GitHubMentions(BaseProvider):
    """Public issues and pull requests whose text contains the address."""

    name, kind = "GitHub discussions", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://api.github.com/search/issues", q=f'"{target}"', per_page=30)
        out = Finding()
        for item in (reply.json().get("items") or []) if reply else []:
            if _contains(target, item.get("title"), item.get("body")) and _text(item.get("html_url")):
                out.mentions.append({"title": _text(item.get("title")), "url": item["html_url"]})
        out.mentions = out.mentions[:MENTIONS]
        return out


class Npm(BaseProvider):
    """npm accounts that publish packages with the address."""

    name, kind = "npm e-mail", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://registry.npmjs.org/-/v1/search", text=target, size=50)
        out, seen = Finding(), set()
        for entry in (reply.json().get("objects") or []) if reply else []:
            package = entry.get("package") or {}
            for person in [package.get("publisher") or {}, *(package.get("maintainers") or [])]:
                name = _text(person.get("username"))
                if _text(person.get("email")).lower() == target.lower() and name and name not in seen:
                    seen.add(name)
                    out.accounts.append({"site": "npm", "username": name, "url": f"https://www.npmjs.com/~{name}"})
        return out


class Orcid(BaseProvider):
    """Researchers who show the address in their public record."""

    name, kind = "ORCID e-mail", "e-mail owner"

    async def query(self, client, target):
        reply = await client.get("https://pub.orcid.org/v3.0/expanded-search/",
                                 headers={"Accept": "application/json"},
                                 params={"q": f'email:"{target}"', "rows": 5},
                                 follow_redirects=True)
        reply.raise_for_status()
        out = Finding()
        for person in reply.json().get("expanded-result") or []:
            if target.lower() in [_text(m).lower() for m in person.get("email") or []]:
                number = _text(person.get("orcid-id"))
                out.accounts.append({"site": "ORCID", "username": number, "url": f"https://orcid.org/{number}"})
                name = _text(f"{person.get('given-names') or ''} {person.get('family-names') or ''}")
                out.names += [name] if name else []
                places = ", ".join(_text(p) for p in person.get("institution-name") or [])
                if places:
                    out.facts.setdefault("company", places[:300])
        return out


class HackerNews(BaseProvider):
    """Stories and comments on Hacker News that contain the address."""

    name, kind = "Hacker News", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://hn.algolia.com/api/v1/search", query=f'"{target}"', hitsPerPage=30,
                           advancedSyntax="true", typoTolerance="false")
        out = Finding()
        for hit in (reply.json().get("hits") or []) if reply else []:
            if _contains(target, hit.get("comment_text"), hit.get("story_text"), hit.get("title"), hit.get("url")):
                title = _text(hit.get("title") or hit.get("story_title")) or "Hacker News"
                out.mentions.append({"title": f"{title} ({_text(hit.get('author'))})",
                                     "url": f"https://news.ycombinator.com/item?id={hit.get('objectID')}"})
        out.mentions = out.mentions[:MENTIONS]
        return out


def _pages(target: str, entries) -> Finding:
    """What of (title, address, texts...) contains the whole address. One entry for each page."""
    out = Finding()
    for title, url, *texts in entries:
        if _contains(target, title, *texts) and _text(url).startswith(("https://", "http://")) \
                and all(m["url"] != url for m in out.mentions):
            out.mentions.append({"title": _text(title) or _text(url), "url": url})
    out.mentions = out.mentions[:MENTIONS]
    return out


class WebPages(BaseProvider):
    """Marginalia, a search engine with a public interface."""

    name, kind = "Marginalia (web)", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://api.marginalia.nu/public/search/" + quote(f'"{target}"', safe=""))
        return _pages(target, ((r.get("title"), r.get("url"), r.get("description"))
                               for r in ((reply.json().get("results") or []) if reply else [])))


class Mwmbl(BaseProvider):
    """An open search engine kept by its users."""

    name, kind = "Mwmbl (web)", "e-mail owner"

    async def query(self, client, target):
        def joined(parts) -> str:
            return "".join(p.get("value") or "" for p in parts or [])

        reply = await _get(client, "https://mwmbl.org/api/v1/search/", s=target)
        return _pages(target, ((joined(r.get("title")), r.get("url"), joined(r.get("extract")))
                               for r in (reply.json() if reply else [])))


class PublicCode(BaseProvider):
    """Files in public repositories, through grep.app."""

    name, kind = "Public code", "e-mail owner"
    patience = 10  # seconds; it is often busy, and then stays so for a while

    async def query(self, client, target):
        reply = await _get(client, "https://grep.app/api/search", q=target)
        hits = ((reply.json().get("hits") or {}).get("hits") or []) if reply else []
        return _pages(target, ((f"{h['repo']}: {h['path']}", f"https://github.com/{h['repo']}/blob/{h['branch']}/"
                                + quote(h["path"]),
                                re.sub("<[^>]+>", "", (h.get("content") or {}).get("snippet") or ""))
                               for h in hits))


class Gists(BaseProvider):
    """Texts that people publish on GitHub Gist."""

    name, kind = "GitHub Gist", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://gist.github.com/search", q=f'"{target}"')
        entries = []
        for block in reply.text.split('class="gist-snippet"')[1:] if reply else []:
            path = re.search(r'href="(/[\w-]+/[0-9a-f]{20,})"', block)
            if path:
                user = path[1].split("/")[1]
                entries.append((user, "https://gist.github.com" + path[1], re.sub("<[^>]+>", " ", block)))
        return _pages(target, entries)


class Papers(BaseProvider):
    """Scientific papers in Europe PMC. Authors give an address together with their name."""

    name, kind = "Scientific papers", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                           query=f'"{target}"', format="json", resultType="core", pageSize=25)
        papers = ((reply.json().get("resultList") or {}).get("result") or []) if reply else []
        out, entries = Finding(), []
        for paper in papers:
            places = []
            for author in (paper.get("authorList") or {}).get("author") or []:
                own = [_text(a.get("affiliation")) for a in
                       (author.get("authorAffiliationDetailsList") or {}).get("authorAffiliation") or []]
                places += own
                name = _text(f"{author.get('firstName') or ''} {author.get('lastName') or ''}")
                # One affiliation may list the addresses of all authors, so only a sole address names its owner.
                if name and name not in out.names and any(_contains(target, o) and o.count("@") == 1 for o in own):
                    out.names.append(name)
            url = f"https://europepmc.org/article/{paper.get('source')}/{paper.get('id')}"
            entries.append((paper.get("title"), url, *places))
        out.mentions, out.names = _pages(target, entries).mentions, out.names[:3]
        return out


class BlueskyPosts(BaseProvider):
    name, kind = "Bluesky posts", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://api.bsky.app/xrpc/app.bsky.feed.searchPosts",
                           q=f'"{target}"', limit=50)
        posts = (reply.json().get("posts") or []) if reply else []
        return _pages(target, ((f"{p['author']['handle']}: {_text(p['record'].get('text'))[:120]}",
                                f"https://bsky.app/profile/{p['author']['handle']}/post/"
                                + p["uri"].rsplit("/", 1)[-1],
                                p["record"].get("text")) for p in posts))


class LemmyPosts(BaseProvider):
    name, kind = "Lemmy", "e-mail owner"

    async def query(self, client, target):
        async def entries(host: str) -> list[tuple]:
            reply = await _get(client, f"https://{host}/api/v3/search", q=target, type_="All", limit=50)
            data = reply.json() if reply else {}
            return [*((p["post"].get("name"), p["post"].get("ap_id"), p["post"].get("body"))
                      for p in data.get("posts") or []),
                    *((c["post"].get("name"), c["comment"].get("ap_id"), c["comment"].get("content"))
                      for c in data.get("comments") or [])]

        return _pages(target, await _any([entries("lemmy.world"), entries("lemmy.ml")]))


class YouTubeTexts(BaseProvider):
    """Channels and videos that show the address in their description."""

    name, kind = "YouTube descriptions", "e-mail owner"

    async def query(self, client, target):
        from .people import _channel, _runs, _video, _youtube

        data: dict[str, list] = {"channelRenderer": [], "videoRenderer": []}
        for kind in ({}, {"sp": "EgIQAg=="}):  # everything, then channels only
            reply = await _get(client, "https://www.youtube.com/results", search_query=f'"{target}"', **kind)
            for key, values in (_youtube(reply.text) if reply else {}).items():
                data[key] += values
        out = Finding()
        for channel in data["channelRenderer"]:
            handle, name, url, about, *_ = _channel(channel)
            if _contains(target, about) and all(a["url"] != url for a in out.accounts):
                out.accounts.append({"site": "YouTube", "username": handle, "url": url})
                out.names.append(name)
        out.mentions = _pages(target, ((v[1], v[2], *(_runs(d.get("snippetText")) for d in
                                                      x.get("detailedMetadataSnippets") or []))
                                       for x in data["videoRenderer"] for v in [_video(x)])).mentions
        return out


async def _any(questions: list) -> list[tuple]:
    """What the parts of one source answer. Fails only if none of them answers."""
    answers = await asyncio.gather(*questions, return_exceptions=True)
    good = [a for a in answers if not isinstance(a, BaseException)]
    if not good:
        raise answers[0]
    return [entry for answer in good for entry in answer]


class VerifiedKeys(BaseProvider):
    """keys.openpgp.org shows a name only after its owner has confirmed the address there."""

    name, kind = "Verified PGP keys", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://keys.openpgp.org/pks/lookup", op="index", options="mr", search=target)
        out = Finding()
        for line in reply.text.splitlines() if reply else []:
            match = re.fullmatch(r"(.*?)\s*<([^<>]+)>", unquote(line.split(":")[1])) \
                if line.startswith("uid:") else None
            if match and match[2].lower() == target.lower() and _text(match[1]) not in ("", *out.names):
                out.names.append(_text(match[1]))
        return out


class Readmes(BaseProvider):
    """Projects on GitHub whose front page shows the address."""

    name, kind = "GitHub projects", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://api.github.com/search/repositories",
                           q=f'"{target}" in:readme', per_page=10)
        # GitHub compares the whole phrase, but does not show the place.
        return Finding(mentions=[{"title": _text(r["full_name"]), "url": r["html_url"]}
                                 for r in ((reply.json().get("items") or []) if reply else [])])


class Wikis(BaseProvider):
    """Articles, talk pages and pages of users in Wikipedia and its sister sites."""

    name, kind = "Wikipedia", "e-mail owner"
    hosts = ("en.wikipedia.org", "ar.wikipedia.org", "fr.wikipedia.org", "es.wikipedia.org", "de.wikipedia.org",
             "ru.wikipedia.org", "tr.wikipedia.org", "commons.wikimedia.org", "meta.wikimedia.org")

    async def query(self, client, target):
        slots = asyncio.Semaphore(2)  # they share one limit

        async def entries(host: str) -> list[tuple]:
            async with slots:
                reply = await _get(client, f"https://{host}/w/api.php", action="query", list="search",
                                   format="json", srnamespace="*", srlimit=20, srsearch=f'"{target}"')
            pages = (reply.json().get("query") or {}).get("search") or [] if reply else []
            return [(p["title"], f"https://{host}/wiki/" + quote(p["title"].replace(" ", "_")), p.get("snippet"))
                    for p in pages]

        return _pages(target, await _any([entries(h) for h in self.hosts]))


class StackExchange(BaseProvider):
    name, kind = "Stack Exchange", "e-mail owner"
    hosts = {"stackoverflow": "stackoverflow.com", "superuser": "superuser.com", "askubuntu": "askubuntu.com"}

    async def query(self, client, target):
        async def entries(site: str) -> list[tuple]:
            reply = await _get(client, "https://api.stackexchange.com/2.3/search/excerpts", site=site, q=target,
                               pagesize=50)
            return [(unescape(i.get("title") or ""), f"https://{self.hosts[site]}/questions/{i['question_id']}",
                     i.get("excerpt"), i.get("body"))
                    for i in ((reply.json().get("items") or []) if reply else [])]

        return _pages(target, await _any([entries(s) for s in self.hosts]))


class DebianLists(BaseProvider):
    """The public mailing lists of Debian, since 1994."""

    name, kind = "Debian mailing lists", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://lists.debian.org/cgi-bin/search", P=f'"{target}"', DEFAULTOP="and",
                           HITSPERPAGE=50)
        entries = []
        for part in reply.text.split("relevant, matching")[:-1] if reply else []:
            paths = re.findall(r'href="(/[\w-]+/\d{4}/[\w./-]+\.html)"', part)
            if paths:
                plain = unescape(re.sub("<[^>]+>", "", part.rpartition("<table")[2] if "<table" in part else part))
                title = re.search(r'<b><a href="/[^"]+">([^<]+)</a></b>', part)
                entries.append((unescape(title[1]) if title else paths[-1].strip("/"),
                                "https://lists.debian.org" + paths[-1], plain))
        return _pages(target, entries)


class FederalRegister(BaseProvider):
    """Notices of the United States government, with the addresses of contacts."""

    name, kind = "Federal Register", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://www.federalregister.gov/api/v1/documents.json",
                           **{"conditions[term]": f'"{target}"', "per_page": 20})
        return _pages(target, ((d.get("title"), d.get("html_url"), re.sub("<[^>]+>", "", d.get("excerpts") or ""),
                                d.get("abstract"))
                               for d in ((reply.json().get("results") or []) if reply else [])))


class HuggingFace(BaseProvider):
    """Texts of public models, data sets and apps."""

    name, kind = "Hugging Face", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://huggingface.co/api/search/full-text", q=f'"{target}"',
                           type=["model", "dataset", "space"])
        folder = {"space": "spaces/", "dataset": "datasets/"}
        return _pages(target, (
            (h["name"], "https://huggingface.co/" + folder.get(h.get("type"), "") + h["name"],
             "".join(x.get("text") or "" for x in (h.get("formatted") or {}).get("fileContent") or []))
            for h in ((reply.json().get("hits") or []) if reply else [])))


class ArchiveItems(BaseProvider):
    """Uploads to the Internet Archive that name the address in their description."""

    name, kind = "Internet Archive (uploads)", "e-mail owner"

    async def query(self, client, target):
        reply = await _get(client, "https://archive.org/advancedsearch.php", q=f'"{target}"', rows=50,
                           output="json", **{"fl[]": ["identifier", "title", "description", "creator"]})
        items = (reply.json().get("response") or {}).get("docs") or [] if reply else []
        return _pages(target, ((str(i.get("title") or ""), "https://archive.org/details/" + i["identifier"],
                                str(i.get("description")), str(i.get("creator"))) for i in items))


class Forum(BaseProvider):
    """A public forum that runs on Discourse."""

    kind, patience = "e-mail owner", 12

    def __init__(self, host: str):
        self.host, self.name = host, f"Forum: {host}"

    async def query(self, client, target):
        reply = await _get(client, f"https://{self.host}/search.json", q=f'"{target}"')
        data = reply.json() if reply else {}
        topics = {topic["id"]: topic.get("title") for topic in data.get("topics") or []}
        return _pages(target, ((f"{topics.get(p['topic_id']) or self.host} (@{p.get('username')})",
                                f"https://{self.host}/t/{p['topic_id']}/{p['post_number']}", p.get("blurb"))
                               for p in data.get("posts") or []))


# Each of these was seen to find addresses inside its posts.
FORUMS = """
    answers.netlify.com community.ankihub.net community.auth0.com community.bitwarden.com community.brave.com
    community.cartalk.com community.fly.io community.frame.work community.freepbx.org community.getpostman.com
    community.glideapps.com community.grafana.com community.home-assistant.io community.letsencrypt.org
    community.make.com community.n8n.io community.openai.com community.openstreetmap.org community.plotly.com
    community.retool.com community.signalusers.org community.smartthings.com community.spiceworks.com
    community.weweb.io devforum.roblox.com discourse.aosus.org discourse.gnome.org discourse.mozilla.org
    discourse.nixos.org discourse.ubuntu.com discuss.ai.google.dev discuss.elastic.co discuss.ens.domains
    discuss.huggingface.co discuss.kde.org discuss.kubernetes.io discuss.privacyguides.net discuss.python.org
    discuss.streamlit.io forum.arduino.cc forum.asana.com forum.bubble.io forum.cursor.com forum.djangoproject.com
    forum.endeavouros.com forum.freecodecamp.org forum.gitlab.com forum.ionicframework.com forum.level1techs.com
    forum.manjaro.org forum.obsidian.md forum.qubes-os.org forum.rclone.org forum.seafile.com forum.snapcraft.io
    forum.syncthing.net forum.uipath.com forums.ankiweb.net forums.docker.com forums.fast.ai
    forums.unrealengine.com help.nextcloud.com meta.discourse.org talk.collegeconfidential.com
    users.rust-lang.org""".split()
MENTIONS = 10  # of one source
OWNER_SOURCES = [Gravatar(), KeyServer(), GitHubOwner(), GitHubMentions(), Npm(), Orcid(), HackerNews(),
                 WebPages(), Mwmbl(), PublicCode(), Gists(), Papers(), BlueskyPosts(), LemmyPosts(),
                 YouTubeTexts(), VerifiedKeys(), Readmes(), Wikis(), StackExchange(), DebianLists(), HuggingFace(),
                 ArchiveItems(), FederalRegister(), *map(Forum, FORUMS)]


def guesses(address: str) -> list[str]:
    """Usernames that the address suggests, the most likely first."""
    local = address.rpartition("@")[0].split("+")[0].lower()
    if local in _SHARED or len(local) < 3 or local.isdigit():
        return []
    return list(dict.fromkeys([local, *separator_variants(local)]))[:6]


def owner_sources(skip: set[str] = frozenset()) -> list[str]:
    return [s.name for s in OWNER_SOURCES if s.name not in skip]


async def find_owner(address: str, skip: set[str] = frozenset(), *, proxy: str | None = None,
                     transport: httpx.AsyncBaseTransport | None = None) -> Owner:
    owner = Owner(address, guesses=guesses(address))
    options = {"transport": transport} if transport else {"proxy": proxy}

    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "osintpeek"}, **options) as client:
        async def one(source: BaseProvider) -> tuple[str, Finding | str]:
            return source.name, await ask(client, address, source.query, getattr(source, "patience", 20))

        for name, answer in await asyncio.gather(*(one(s) for s in OWNER_SOURCES if s.name not in skip)):
            if isinstance(answer, str):
                owner.failed[name] = answer
            elif answer.names or answer.accounts or answer.facts or answer.mentions:
                owner.found[name] = answer
            else:
                owner.empty.append(name)
    return owner
