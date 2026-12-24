"""Account numbers, Tor and I2P, and the checks that a person completes."""

import asyncio
import json
import socket
import time

import httpx
import pytest

from osintpeek import by_hand, cli_search, common, i18n, net, ui_command
from osintpeek.browser import BrowserFetcher, BrowserUnavailable
from osintpeek.browser import _content as browser_content
from osintpeek.cli import main
from osintpeek.engine import random_username
from osintpeek.importers import convert_maigret
from osintpeek.links import LinkResolver
from osintpeek.models import Response, Result, Status
from osintpeek.net import FetchError, HttpFetcher, find_gateway
from osintpeek.photos import public_host
from osintpeek.scan import Options, Plan, Scan
from osintpeek.sites import ID_TYPES, QUICK, Site, SiteError, load_sites, read_id, select_sites
from osintpeek.store import Store
from osintpeek.verifier import verify

REAL_START = BrowserFetcher.__aenter__  # conftest.py replaces it in every test

REAL = httpx.AsyncHTTPTransport.handle_async_request  # conftest.py takes it away; one test stays on this computer
ONION = "http://" + "a" * 56 + ".onion/{username}"


@pytest.fixture(autouse=True)
def english(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    i18n.set_language("en")


@pytest.mark.parametrize("kind,text,number", [
    ("steam", "76561197960287930", "76561197960287930"), ("steam", "STEAM_0:0:11101", "76561197960287930"),
    ("steam", "[U:1:22202]", "76561197960287930"), ("steam", "STEAM_1:1:5", "76561197960265739"),
    ("steam", "123", ""), ("vk", " 1 ", "1"), ("vk", "0", ""), ("vk", "durov", ""), ("vk", "١٢", ""),
    ("orcid", "https://orcid.org/0000-0002-1694-233x", "0000-0002-1694-233X"), ("orcid", "0000", "")])
def test_numbers_are_read(kind, text, number):
    assert read_id(kind, text) == number


def test_every_kind_of_number_has_a_site():
    sites = [s for s in load_sites() if s.id_type]
    assert {s.id_type for s in sites} == set(ID_TYPES)
    for s in sites:
        assert s.name.endswith("number)") and all(read_id(s.id_type, k) == k for k in s.known)


def test_a_username_never_reaches_the_other_sites():
    sites = load_sites()
    usual = select_sites(sites)
    assert not [s for s in usual if s.id_type or s.network]
    assert {s.network for s in select_sites(sites, networks={"tor"})} == {"", "tor"}
    assert {s.id_type for s in select_sites(sites, id_type="vk")} == {"vk"}
    resolver = LinkResolver(sites)
    assert not list(
        resolver.candidates("https://steamcommunity.com/profiles/76561197960287930"))


def test_the_comparison_uses_a_number_that_nobody_has():
    site = next(s for s in load_sites() if s.id_type == "github")
    assert random_username(site, "583231") in site.unused
    with pytest.raises(SiteError):
        Site(name="N", url="https://n.test/{username}", id_type="vk")
    with pytest.raises(SiteError):
        Site(name="N", url="https://n.test/{username}", id_type="passport", unused=["1"])


def test_a_number_leads_to_the_username(monkeypatch, tmp_path, capsys):
    def answer(request):
        if request.url.host == "api.github.com":
            known = request.url.path == "/user/583231"
            body = {"login": "octocat", "id": 583231} if known else {"message": "Not Found"}
            return httpx.Response(200 if known else 404, json=body)
        return httpx.Response(200, text="<title>octocat (The Octocat) · GitHub</title><h1>octocat</h1>") \
            if request.url.path == "/octocat" else httpx.Response(404)

    monkeypatch.setattr(common, "http_from", lambda *_: HttpFetcher(
        transport=httpx.MockTransport(answer), backoff_base=0, retries=0))
    monkeypatch.setattr(cli_search, "_packages", lambda names, *_: pytest.fail("asked") if names else [])
    out = tmp_path / "out"
    assert main(["search", "--id-type", "github", "583231", "-o", str(out), "--no-photos"]) == 0
    assert "Account numbers: 1" in capsys.readouterr().out
    found = {r["site"]: r for r in json.loads((out / "report.json").read_text("utf-8"))["results"]}
    assert found["GitHub (number)"]["confidence"] == "confirmed" and found["GitHub"]["username"] == "octocat"
    assert json.loads((out / "run.json").read_text("utf-8"))["id_type"] == "github"
    assert main(["search", "--resume", str(out), "--recheck", "--no-photos"]) == 0


@pytest.mark.parametrize("argv", [["--id-type", "steam", "12"], ["--id-type", "vk"],
                                  ["--id-type", "vk", "1", "--smart"], ["--id-type", "vk", "1", "--chain", "2"]])
def test_wrong_numbers_are_refused(argv):
    assert main(["search", *argv, "--dry-run"]) == 2


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_a_gateway_is_used_only_if_it_runs(monkeypatch, capsys):
    with socket.create_server(("127.0.0.1", 0)) as server:
        address = f"socks5://127.0.0.1:{server.getsockname()[1]}"
        assert find_gateway("tor", address) == address
    closed = f"socks5://127.0.0.1:{free_port()}"
    assert find_gateway("tor", closed) == ""
    monkeypatch.setattr(net, "find_gateway", lambda *_: "")
    assert main(["search", "bob", "--only", "GitHub", "--no-save", "--tor-proxy", closed]) == 2
    assert "Tor is not running" in capsys.readouterr().err


def test_hidden_sites_stay_out_of_the_ordinary_internet():
    asked = []

    def answer(request):
        asked.append(request.url.host)
        return httpx.Response(302, headers={"location": ONION.format(username="x")})

    async def run():
        http = HttpFetcher(transport=httpx.MockTransport(answer), backoff_base=0, retries=1)
        try:
            with pytest.raises(FetchError, match="needs_tor"):
                await http.fetch(Site(name="Hidden", url=ONION), "bob")
            with pytest.raises(FetchError):  # nor may another site send us there
                await http.fetch(Site(name="Open", url="https://open.test/{username}"), "bob")
            with pytest.raises(FetchError, match="needs_i2p"):
                await http.fetch(Site(name="Eep", url="http://forum.i2p/{username}"), "bob")
        finally:
            await http.aclose()

    asyncio.run(run())
    assert asked == ["open.test"]
    assert not public_host("a" * 56 + ".onion") and not public_host("x.i2p") and public_host("example.com")


def test_only_hidden_sites_use_the_gateway(monkeypatch):
    """A small I2P router: an HTTP proxy that notes what it is asked for."""
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", REAL)
    asked = []

    async def router(reader, writer):
        asked.append((await reader.readline()).decode().split()[1])
        body = b"<title>bob</title><h1>bob</h1>"
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s" % (len(body), body))
        await writer.drain()
        writer.close()

    async def run():
        server = await asyncio.start_server(router, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        http = HttpFetcher(gateways={"i2p": f"http://127.0.0.1:{port}"}, backoff_base=0, retries=0, timeout=5)
        try:
            page = await http.fetch(Site(name="Eep", url="http://forum.i2p/{username}"), "bob")
            with pytest.raises(FetchError):
                await http.fetch(Site(name="Local", url=f"http://127.0.0.1:{free_port()}/{{username}}"), "bob")
        finally:
            await http.aclose()
            server.close()
        return page

    assert "bob" in asyncio.run(run()).text
    assert asked == ["http://forum.i2p/bob"]


def test_maigret_keeps_living_hidden_sites():
    entry = {"checkType": "status_code", "usernameClaimed": "a", "protocol": "tor"}
    data = {"sites": {"New": {**entry, "url": ONION}, "Dead": {**entry, "url": "http://dntrustmucd4mwec.onion/u/{username}"},
                      "Number": {**entry, "protocol": "", "type": "steam_id", "url": "https://s.test/{username}"}}}
    assert [(s.name, s.network) for s in convert_maigret(data)] == [("New", "tor")]


# Checks that a person completes

CHECK = {"status": 403, "url": "https://d.test/bob", "ready": True, "html": "<title>Just a moment...</title>"}
PAGE = {"status": 200, "url": "https://d.test/bob", "ready": True, "html": "<title>bob</title>"}
SITE = Site(name="Demo", url="https://d.test/{username}")


def by_hand_answers(monkeypatch, answers, patience=5):
    """A window that gives these answers, the last one for ever."""
    monkeypatch.setattr(by_hand, "SETTLE", 0)
    fetcher, orders = by_hand.HandFetcher(patience=patience), []

    def ask(order):
        orders.append(order)
        return answers.pop(0) if len(answers) > 1 else answers[0]

    monkeypatch.setattr(fetcher, "_ask", ask)
    return fetcher, orders


def test_the_window_appears_only_for_a_check(monkeypatch):
    fetcher, orders = by_hand_answers(monkeypatch, [dict(PAGE)])
    assert asyncio.run(fetcher.fetch(SITE, "bob")).status == 200
    assert not [o for o in orders if "show" in o]
    fetcher, orders = by_hand_answers(monkeypatch, [CHECK, CHECK, PAGE])
    assert "<title>bob" in asyncio.run(fetcher.fetch(SITE, "bob")).text
    assert len([o for o in orders if "show" in o]) == 1 and {"hide": True} in orders


def test_a_person_can_skip_and_stop(monkeypatch):
    fetcher, orders = by_hand_answers(monkeypatch, [CHECK, {"skipped": True}, PAGE])

    async def twice(second):
        for site in (SITE, second):
            with pytest.raises(FetchError, match="skipped_by_hand"):
                await fetcher.fetch(site, "bob")

    asyncio.run(twice(SITE))
    assert len(orders) == 2  # the site is not opened again
    fetcher, orders = by_hand_answers(monkeypatch, [CHECK, {"stopped": True}, PAGE])
    asyncio.run(twice(Site(name="Other", url="https://o.test/{username}")))
    assert len(orders) == 2  # nor is any other


def test_nobody_is_waited_for_endlessly(monkeypatch):
    fetcher, _ = by_hand_answers(monkeypatch, [CHECK], patience=0.6)
    with pytest.raises(FetchError, match="not_completed_by_hand"):
        asyncio.run(fetcher.fetch(SITE, "bob"))


def test_the_second_try_opens_few_sites(monkeypatch):
    opened = []

    class Window:
        def __init__(self, **_): ...

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_): ...

        async def fetch(self, site, username):
            opened.append(site.name)
            return Response(200, site.request_url(username), site.request_url(username), "x")

    monkeypatch.setattr("osintpeek.scan.HandFetcher", Window)
    sites = [Site(name=f"S{n:02}", url=f"https://s{n}.test/{{username}}", tier=QUICK) for n in range(40)]
    hidden, wall = Site(name="Hidden", url=ONION), Site(name="Wall", url="https://w.test/{username}")
    results = {("bob", s.name): Result("bob", s.name, "", Status.BLOCKED) for s in [*sites, hidden, wall]}
    results["bob", "Wall"].reasons = ["login_wall"]  # no check to complete, but an account to have
    results["bob", "S39"].status = Status.NEEDS_BROWSER
    with Store(None) as store:
        scan = Scan(Plan(["bob"], None, sites, [], True), Options(by_hand=True, control=False),
                    HttpFetcher(), results, store)
        jobs = [(s, "bob") for s in [*sites, hidden, wall]]
        asyncio.run(scan._second_try(jobs, "by hand", "by_hand", Window, 1, 25))
    assert len(opened) == 25 and "S39" in opened and not {"Hidden", "Wall"} & set(opened)
    assert opened == sorted(opened)  # one site after the other, so that a check is completed once


def test_reasons_are_put_into_words():
    i18n.set_language("ar")
    assert i18n.reason("needs_tor") == "يحتاج إلى Tor"
    assert i18n.reason("by_hand: skipped_by_hand") == "يدوياً: تخطيته يدوياً"
    assert i18n.site_label("Steam (number)") == "Steam (رقم)"


def test_the_interface_searches_numbers(tmp_path):
    title, argv = ui_command.build_command(
        "number", {"id_type": "steam", "usernames": "[U:1:22202]", "by_hand": True}, tmp_path)
    assert title == "[U:1:22202]" and argv[-2:] == ["--id-type=steam", "[U:1:22202]"] and "--by-hand" in argv
    for form in ({}, {"id_type": "steam"}, {"id_type": "evil"}):
        with pytest.raises(ui_command.BadRequest):
            ui_command.build_command("number", {"usernames": "1", **form}, tmp_path)
    _, argv = ui_command.build_command("username", {"usernames": "bob", "tor": True, "i2p": "yes"}, tmp_path)
    assert "--tor" in argv and "--i2p" not in argv


# Sites that only a browser can read, such as Instagram

def browser_scan(monkeypatch, names, working=True, before=(), site=None, http=None):
    opened = []

    class Browser:
        def __init__(self, **_): ...

        async def __aenter__(self):
            if not working:
                raise BrowserUnavailable("not installed")
            return self

        async def __aexit__(self, *_): ...

        async def fetch(self, site, username):
            opened.append(username)
            url = site.request_url(username)
            if username in names and not before:
                return Response(200, url, url, f"<title>x (@{username}) • Instagram photos and videos</title>")
            return Response(200, url, url, "<title>Profile isn't available • Instagram</title>")

    monkeypatch.setattr("osintpeek.scan.BrowserFetcher", Browser)
    site = site or next(s for s in load_sites() if s.name == "Instagram")
    results, warned = {}, []
    with Store(None) as store:
        scan = Scan(Plan(list(names), None, [site], [], True), Options(), http or HttpFetcher(), results, store,
                    before={(r.username, r.site): r for r in before})
        monkeypatch.setattr(scan.progress, "warn", warned.append)
        asyncio.run(scan.run([(site, n) for n in names]))
    return results, opened, warned


def test_instagram_is_found_without_any_option(monkeypatch):
    results, _, _ = browser_scan(monkeypatch, ["a.b_1"])
    found = results["a.b_1", "Instagram"]
    assert found.status is Status.FOUND and found.confidence.value == "confirmed" and found.via_browser


def test_a_long_list_does_not_fill_the_browser(monkeypatch):
    names = [f"name{n}" for n in range(30)]
    results, opened, _ = browser_scan(monkeypatch, names)
    assert set(opened) & set(names) == set(names[:5])
    assert results["name9", "Instagram"].status is Status.NEEDS_BROWSER


def test_without_a_browser_the_search_still_ends(monkeypatch):
    results, _, warned = browser_scan(monkeypatch, ["bob"], working=False)
    assert results["bob", "Instagram"].status is Status.NEEDS_BROWSER and not warned


def test_a_watch_notices_that_an_instagram_account_is_gone(monkeypatch):
    earlier = Result("bob", "Instagram", "https://www.instagram.com/bob/", Status.FOUND, score=100)
    results, opened, _ = browser_scan(monkeypatch, ["bob"], before=[earlier])
    assert results["bob", "Instagram"].status is Status.NOT_FOUND
    assert opened.count("bob") == 2  # one wrong answer must not raise an alarm
    results, _, _ = browser_scan(monkeypatch, ["bob"], working=False, before=[earlier])
    assert results["bob", "Instagram"].status is Status.FOUND  # no answer says nothing


def test_a_window_that_hangs_does_not_stop_the_search(monkeypatch):
    fetcher, killed = by_hand.HandFetcher(), []
    monkeypatch.setattr(by_hand, "ANSWER", 0.05)
    monkeypatch.setattr(fetcher, "_ask", lambda order: time.sleep(0.3) or {})
    fetcher._window = type("Window", (), {"kill": lambda self: killed.append(1)})()
    with pytest.raises(FetchError, match="skipped_by_hand"):
        asyncio.run(fetcher.fetch(SITE, "bob"))
    assert killed


def test_a_bare_tor_address_means_socks():
    with socket.create_server(("127.0.0.1", 0)) as server:
        address = f"127.0.0.1:{server.getsockname()[1]}"
        assert find_gateway("tor", address) == f"socks5://{address}"
        assert find_gateway("i2p", address) == f"http://{address}"


def test_snapchat_is_asked_in_the_browser_and_told_apart():
    site = next(s for s in load_sites() if s.name == "Snapchat")
    assert site.requires_browser
    url = site.request_url("bob")
    there = Response(200, url, url, '<meta property="og:title" content="Bob on Snapchat"><p>@bob</p>')
    assert verify(site, "bob", there).status is Status.FOUND
    assert verify(site, "bob", Response(404, url, url, "<title>Snapchat</title>")).status is Status.NOT_FOUND


def test_a_site_that_refuses_is_asked_again_in_the_browser(monkeypatch):
    def scan(status, helped=True, **more):
        site = Site(name="P", url="https://p.example/{username}", try_browser=helped,
                    absent_text=["isn't available"])
        http = HttpFetcher(transport=httpx.MockTransport(lambda request: httpx.Response(status, text="@bob")),
                           retries=0)
        results, opened, _ = browser_scan(monkeypatch, ["bob"], site=site, http=http, **more)
        return results["bob", "P"].status, "bob" in opened

    assert scan(403) == (Status.FOUND, True)
    assert scan(403, helped=False) == (Status.BLOCKED, False)
    assert scan(404) == (Status.NOT_FOUND, False)  # it answered, so nothing more is needed
    earlier = Result("bob", "P", "https://p.example/bob", Status.FOUND, score=100)
    assert scan(403, before=[earlier]) == (Status.NOT_FOUND, True)


def test_a_name_that_the_site_forbids_opens_no_browser(monkeypatch):
    results, opened, _ = browser_scan(monkeypatch, ["not valid!"])
    assert results["not valid!", "Instagram"].status is Status.INVALID and not opened


def test_a_page_that_moves_on_is_read_again():
    playwright = pytest.importorskip("playwright.async_api")

    class Page:
        failures = 2

        async def content(self):
            if self.failures:
                self.failures -= 1
                raise playwright.Error("Page.content: the page is navigating and changing the content.")
            return "ready"

        async def wait_for_timeout(self, _): ...

    assert asyncio.run(browser_content(Page())) == "ready"


def test_a_browser_that_does_not_start_or_crashes_never_ends_the_search(monkeypatch):
    playwright = pytest.importorskip("playwright.async_api")

    class Broken:
        async def start(self):
            raise Exception("Connection closed while reading from the driver")  # what Playwright really raises

        async def new_context(self, **_):
            raise Exception("Connection closed while reading from the driver")

        close = stop = start

    monkeypatch.setattr(playwright, "async_playwright", Broken)
    monkeypatch.setattr(BrowserFetcher, "__aenter__", REAL_START)
    site = next(s for s in load_sites() if s.name == "Instagram")
    results = {}
    with Store(None) as store:
        asyncio.run(Scan(Plan(["bob"], None, [site], [], True), Options(), HttpFetcher(), results, store)
                    .run([(site, "bob")]))
    assert results["bob", "Instagram"].status is Status.NEEDS_BROWSER

    async def crashed():
        fetcher = BrowserFetcher()
        fetcher._browser = fetcher._playwright = Broken()
        with pytest.raises(FetchError, match="Connection closed"):
            await fetcher.fetch(site, "bob")
        await fetcher.__aexit__(None, None, None)

    asyncio.run(crashed())
