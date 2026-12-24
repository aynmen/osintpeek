"""Faults that a check of every feature found. Nothing here uses the network."""

import asyncio
import json
from collections import Counter

import httpx
import pytest

from osintpeek import domain_scan, domains, i18n, open_records, overview, people, profile, scan, ui_app, ui_command
from osintpeek.browser import BrowserFetcher
from osintpeek.models import Confidence, Response, Result, Status
from osintpeek.net import FetchError, check_proxy
from osintpeek.sites import FULL, NORMAL, QUICK, Site, load_sites, select_sites
from osintpeek.verifier import verify


@pytest.mark.parametrize("wrong", ["nonsense", "http://nonsense", "http://a b:80", "socks5://"])
def test_a_word_is_no_proxy(wrong):
    with pytest.raises(ValueError):
        check_proxy(wrong)
    assert check_proxy("proxy:8080") and check_proxy("http://proxy.example.com") and check_proxy("localhost")


def test_a_search_that_reached_nothing_says_so():
    assert overview.unreachable(Counter(error=5, needs_browser=2))
    assert not overview.unreachable(Counter(error=5, not_found=1))
    assert not overview.unreachable(Counter(needs_browser=2)) and not overview.unreachable(Counter())


def test_doubtful_name_matches_are_counted():
    results = [Result("a", "X", "u", Status.FOUND, confidence=Confidence.REVIEW),
               Result("b", "X", "u", Status.UNCERTAIN, confidence=Confidence.REVIEW)]
    assert overview.overview(results)["review"] == 2


def test_a_domain_that_does_not_exist():
    async def run(status):
        transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"Status": status}))
        async with httpx.AsyncClient(transport=transport) as client:
            return await domains.dns_records(client, "example.com")

    with pytest.raises(domains.NoSuchDomain, match="example.com"):
        asyncio.run(run(3))
    assert asyncio.run(run(0))["MX"] == []


def test_an_exact_scope():
    assert domains.in_scope("example.com", ["=example.com"])
    assert not domains.in_scope("a.example.com", ["=example.com"])
    assert domains.in_scope("a.example.com", ["example.com"])
    argv = ui_command.build_command("probe", {"domain": "example.com", "authorized": True,
                                              "scope": "a.example.com, b.example.com"}, "x")[1]
    assert "--scope==a.example.com,=b.example.com" in argv


def test_single_hosts_are_not_looked_for(monkeypatch):
    async def probe(self, s):
        s.state = "live"

    async def resolve_all(client, domain, subs, on_done):
        for s in subs:
            s.addresses = ["1.1.1.1"]

    monkeypatch.setattr(domain_scan, "resolve_all", resolve_all)
    monkeypatch.setattr(domain_scan.Prober, "probe", probe)
    state = {"subdomains": [], "mentions": [], "counts": {}, "registration": {}, "records": {}, "leaks": []}
    options = domain_scan.DomainOptions(probe=True)
    scope = ["=a.example.com"]
    asyncio.run(domain_scan.scan_domain("example.com", scope, options, state, {}, [], scan.Progress()))
    assert [(s.name, s.state) for s in state["subdomains"]] == [("a.example.com", "live")]
    assert not set(state["counts"]) & set(domains.SOURCES)


def test_zero_hours_are_refused():
    for hours in (0, "0", 721, "x"):
        with pytest.raises(ui_command.BadRequest):
            ui_command.build_command("watch", {"domain": "example.com", "hours": hours}, "x")
    assert "--watch=24" in ui_command.build_command("watch", {"domain": "example.com"}, "x")[1]


def test_a_country_search_leaves_the_quick_list():
    def site(name, tier, *countries):
        return Site(name=name, url=f"https://{name}.x/{{username}}", tier=tier, countries=list(countries))

    many = [site(f"fr{i}", NORMAL, "fr") for i in range(40)]
    sites = [site("big", QUICK), *many, site("rare", FULL, "fr"), site("one", FULL, "sa")]
    assert select_sites(sites, depth=QUICK, countries=["fr"]) == many
    assert [s.name for s in select_sites(sites, depth=QUICK, countries=["sa"])] == ["one"]
    assert [s.name for s in select_sites(sites, depth=QUICK)] == ["big"]


def test_only_the_best_matches_of_a_common_name():
    class Pages:
        async def fetch(self, site, username):
            items = [{"title": f"Jane Doe {i}", "identifier": f"i{i}"} for i in range(30)]
            if "archive.org" not in site.url:
                raise FetchError("timeout")
            return Response(200, site.url, site.url, json.dumps({"response": {"docs": items}}))

    out = []
    left = asyncio.run(people.search_people(Pages(), "Jane Doe", out.append))
    found = [r for r in out if r.status is Status.FOUND]
    assert len(found) == people.MENTIONS and left == 30 - people.MENTIONS


def test_guesses_need_sites_that_show_names():
    quick = [s for s in load_sites() if s.tier == QUICK]
    shown = {s.name for s in quick if s.shows_names}
    assert {"GitHub", "Instagram", "Telegram"} <= shown and "PyPI" in shown and "Minecraft" not in shown
    assert not any("shows_names" in s.to_dict() for s in quick)


def test_answers_that_are_no_accounts():
    site = Site(name="Dzen", url="https://dzen.ru/{username}")
    away = Response(200, "https://sso.passport.example/push?to=dzen.ru/bob", "https://dzen.ru/bob", "<p>x</p>")
    assert verify(site, "bob", away).status is Status.BLOCKED
    wall = Response(200, "https://dzen.ru/bob", "https://dzen.ru/bob", "<title>Security Measure | eBay</title>")
    assert verify(site, "bob", wall).status is Status.NEEDS_BROWSER
    error = Response(200, "https://dzen.ru/bob", "https://dzen.ru/bob", "<title>Error</title>")
    assert "soft_404_heading" in verify(site, "bob", error).reasons


def test_twitch_and_hacker_news():
    by_name = {s.name: s for s in load_sites()}
    twitch, news = by_name["Twitch"], by_name["Hacker News"]
    url = "https://www.twitch.tv/bob"
    real = Response(200, url, url, '<title>bob - Twitch</title><div class="channel-info-content"></div>')
    gone = Response(200, url, url, "<title>bob - Twitch</title>Unless you’ve got a time machine, "
                                   "that content is unavailable.")
    assert verify(twitch, "bob", real).status is Status.FOUND
    assert verify(twitch, "bob", gone).status is Status.NOT_FOUND
    api = news.request_url("bob")
    assert verify(news, "bob", Response(200, api, api, "null")).status is Status.NOT_FOUND
    assert verify(news, "bob", Response(200, api, api, '{"created":1,"id":"bob"}')).status is Status.FOUND


def test_one_entry_for_each_company():
    item = {"company": "Acme", "person": "Jane Doe", "place": "", "current": False, "url": "1"}
    out = open_records._by_company([{**item, "role": "CEO"},
                                    {**item, "role": "Director", "current": True, "url": "2"},
                                    {**item, "role": "CEO"}, {**item, "company": "Other", "role": ""}])
    assert [(x["company"], x["role"], x["current"], x["url"]) for x in out] == [
        ("Acme", "CEO, Director", True, "2"), ("Other", "", False, "1")]


class Refused:
    async def fetch(self, site, username):
        url = site.profile_url(username)
        return Response(403, url, url, "")


def test_a_refused_profile_is_read_in_the_browser(monkeypatch):
    page = '<title>Telegram: View @bob</title><meta property="og:title" content="Bob Stone">' \
           '<meta property="og:description" content="Likes tea">'

    async def start(self):
        assert self._public_only  # the address may come from somebody else
        return self

    async def close(self, *_):
        pass

    async def fetch(self, site, username):
        url = site.profile_url(username)
        return Response(200, url, url, page)

    with pytest.raises(FetchError, match="refuses automatic requests"):  # without a browser
        asyncio.run(profile.read_page(Refused(), "https://t.me/bob"))
    for name, new in (("__aenter__", start), ("__aexit__", close), ("fetch", fetch)):
        monkeypatch.setattr(BrowserFetcher, name, new)
    facts = asyncio.run(profile.read_page(Refused(), "https://t.me/bob")).facts
    assert (facts["name"], facts["bio"]) == ("Bob Stone", "Likes tea")


def test_the_words_of_a_site_are_not_the_owner():
    assert profile._own_words({"name": "bob - Overview"}, "bob", "GitHub") == {}
    meta = {"name": "Bob S", "description": "Contact @bob"}
    assert profile._own_words(meta, "bob", "Telegram") == {"name": "Bob S"}


def test_the_trail_may_use_the_browser():
    class Fake(scan.Scan):
        def __init__(self):
            site = Site(name="Instagram", url="https://i.x/{username}", requires_browser=True)
            self.plan = scan.Plan([], None, [site], [], True)
            self.results = {(n, "Instagram"): Result(n, "Instagram", "u", Status.NEEDS_BROWSER) for n in "ab"}
            self._asked, self._refused = [(site, "a"), (site, "b")], {("Instagram", "a"), ("Instagram", "b")}
            self._learned, self._in_browser = ["a"], set()

        async def _second_try(self, jobs, *_args, **_more):
            self.asked = [u for _, u in jobs]

    search = Fake()
    asyncio.run(search._need_browser())
    assert search.asked == ["a"]


def test_progress_and_titles(tmp_path, monkeypatch):
    from osintpeek import common
    path = tmp_path / "p.json"
    monkeypatch.setenv("OSINTPEEK_PROGRESS", str(path))
    common.tell_window("Asking", 0, 9)
    job = ui_app.Job("1", "sites_check", "old", None, False)
    job.status, job.progress, job.started = "running", path, 0
    assert [job.summary()[k] for k in ("stage", "done", "total")] == ["Asking", 0, 9]
    i18n.set_language("fr")
    try:
        assert job.summary()["title"] == i18n.t("Test the built-in sites") != "Test the built-in sites"
    finally:
        i18n.set_language("en")


def test_no_commands_in_the_window(monkeypatch):
    text = "Next check in {n} hours. Press Ctrl+C to stop."
    assert "Ctrl" in i18n.t(text, n=1)
    monkeypatch.setattr(i18n, "IN_WINDOW", True)
    assert i18n.t(text, n=1) == "Next check in 1 hours."


def test_a_number_of_http_is_explained():
    assert "does not exist" in i18n.http_failure(404) and "refuses" in i18n.http_failure(403)
    assert "at the moment" in i18n.http_failure(503) and i18n.http_failure(302) == "HTTP 302"
