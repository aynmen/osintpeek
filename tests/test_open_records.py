"""Public posts, company registers and leaks of a site. Nothing here uses the network."""

import asyncio

import httpx

from osintpeek import cli_search, providers
from osintpeek.models import Confidence, Result, Status
from osintpeek.open_records import LEAKS, find_companies, find_posts
from osintpeek.report import write_domain_reports, write_reports

FRENCH = {"results": [
    {"nom_complet": "ACME", "siren": "1", "etat_administratif": "C", "siege": {"libelle_commune": "LYON"},
     "dirigeants": [{"nom": "DOE", "prenoms": "JANE", "date_de_naissance": "1970-01", "qualite": "Gérant"}]},
    {"nom_complet": "OTHER", "siren": "2", "dirigeants": [{"nom": "DOE", "prenoms": "JOHN"}, {"nom": None}]}]}
SIS = {"search": {"data": [
    {"id": 7, "attributes": {"name": "Jane Doe", "types": ["Person"]}},
    {"id": 8, "attributes": {"name": "Jane Doe Foundation", "types": ["Organization"]}}]},
    "relationships": {"data": [{"self": "https://littlesis.org/relationships/1", "attributes": {
        "description": "Jane Doe  has a position (CEO) at  Acme, Inc. ", "description1": "CEO",
        "is_current": True}}]}}


def account(site, url, name="bob"):
    return Result(name, site, url, Status.FOUND, score=100)


def answer(request):
    host, path = request.url.host, request.url.path
    if host == "t.me":
        return httpx.Response(200, text='''<div data-post="bob/1"><div class="tgme_widget_message_text">Old</div>
            <time datetime="2026-01-01T00:00:00+00:00"></time></div><div data-post="bob/2">
            <div class="tgme_widget_message_text">One<br/>two &amp; <b>x</b></div>
            <time datetime="2026-02-01T00:00:00+00:00"></time></div>''')
    if host == "dev.to":
        return httpx.Response(200, json=[
            {"published_at": "2026-03-01T1", "title": "a < b", "url": "https://dev.to/x"}])
    if host == "medium.com":
        return httpx.Response(200, text="<item><title><![CDATA[Hi]]></title><link>https://m.com/a?source=rss</link>"
                                        "<pubDate>Thu, 12 Dec 2024 10:00:00 GMT</pubDate></item><item></item>")
    if host == "littlesis.org":
        return httpx.Response(200, json=SIS[path.rpartition("/")[2]])
    if host == "recherche-entreprises.api.gouv.fr":
        assert request.url.params["nom_personne"] == "Doe" and request.url.params["prenoms_personne"] == "Jane"
        return httpx.Response(200, json=FRENCH)
    return httpx.Response(404)


def posts(accounts, skip=frozenset()):
    return asyncio.run(find_posts(accounts, skip, transport=httpx.MockTransport(answer)))


def companies(name, skip=frozenset(), handler=answer):
    return asyncio.run(find_companies(name, skip, transport=httpx.MockTransport(handler)))


def test_posts_are_plain_text_and_newest_first():
    found = posts([account("Telegram", "https://t.me/bob"), account("DEV", "https://dev.to/bob"),
                   account("Medium", "https://medium.com/@bob"), account("GitHub", "https://github.com/bob"),
                   account("Mastodon", "https://mastodon.social/@bob")])  # this one does not answer
    assert [f["site"] for f in found] == ["DEV", "Telegram", "Medium"]
    assert found[0]["posts"][0]["text"] == "a < b"
    assert [p["text"] for p in found[1]["posts"]] == ["One two & x", "Old"]
    assert found[2]["posts"] == [{"date": "2024-12-12", "text": "Hi", "url": "https://m.com/a"}]


def test_an_account_is_asked_once_and_sources_can_be_switched_off():
    twice = [account("A", "https://t.me/bob"), account("B", "https://t.me/Bob")]
    assert len(posts(twice)) == 1
    assert posts(twice, {"Telegram (channel posts)"}) == []
    assert {"LittleSis", "Bluesky (posts)", "Have I Been Pwned (sites)"} <= set(providers.catalogue())


def test_companies_only_of_people_with_this_name_and_without_their_date_of_birth():
    sis, french = companies("Jane Doe")
    assert [(i["company"], i["role"]) for i in sis["items"]] == [("Acme, Inc.", "CEO")]
    assert [(i["company"], i["place"], i["current"]) for i in french["items"]] == [("ACME", "Lyon", False)]
    assert "1970" not in str(french)
    assert companies("Jane") == companies("محمد علي") == []  # no translation, and one word is no full name
    assert [f["error"] for f in companies("Jane Doe", handler=lambda r: httpx.Response(403))] == ["HTTP 403"] * 2


def test_leaks_of_a_site():
    async def ask():
        breach = {"Title": "X & Y", "Name": "XY", "BreachDate": "2020-01-02", "PwnCount": 1234,
                  "DataClasses": ["Passwords"]}
        transport = httpx.MockTransport(lambda r: httpx.Response(200, json=[breach]))
        async with httpx.AsyncClient(transport=transport) as client:
            return await LEAKS.query(client, "x.example")

    assert asyncio.run(ask())[0]["url"] == "https://haveibeenpwned.com/Breach/XY"


def test_reports_show_them_and_escape_them(tmp_path):
    meta = {"usernames": ["bob"], "recent_posts": [{"site": "DEV", "username": "bob", "url": "https://dev.to/bob",
            "posts": [{"date": "2026-03-01", "text": "<script>1", "url": "https://dev.to/x"}]}],
            "companies": companies("Jane Doe")}
    write_reports([account("DEV", "https://dev.to/bob")], meta, tmp_path, ["html"])
    page = (tmp_path / "report.html").read_text("utf-8")
    assert "&lt;script&gt;1" in page and "Acme, Inc." in page and "<script>1" not in page
    write_domain_reports([], {"domain": "x.example", "leaks": [
        {"name": "X", "date": "2020-01-02", "accounts": 1234, "data": ["Passwords"], "url": "https://h/x"}]},
        tmp_path / "d", ["html"])
    assert "1,234" in (tmp_path / "d" / "report.html").read_text("utf-8")


def test_posts_of_a_friend_whom_a_profile_links_to_are_left_out(monkeypatch):
    asked = []

    async def find(results, skip, **_):
        asked.extend(r.username for r in results)
        return []

    monkeypatch.setattr(cli_search, "find_posts", find)
    friend = account("Telegram", "https://t.me/pal", "pal")
    same_name = account("Telegram", "https://t.me/jd", "jd")
    same_name.name_match = True
    results = [account("Telegram", "https://t.me/Bob", "Bob"), friend, same_name]
    for r in results:
        r.confidence = Confidence.CONFIRMED
    cli_search._posts(results, ["bob"], set(), [])
    assert sorted(asked) == ["Bob", "jd"]
