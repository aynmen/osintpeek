import asyncio
import importlib.util
import json
import logging
import os
import time
from pathlib import Path

import httpx
import pytest

from osintpeek import cli, cli_domain, common, domain_scan, i18n, net, providers, scan
from osintpeek.changes import compare_accounts, compare_domains
from osintpeek.domains import Prober, Subdomain
from osintpeek.fingerprint import icon_path, murmur3, panel, technologies
from osintpeek.identity import similar_bio
from osintpeek.models import Confidence, Response, Result, Status
from osintpeek.net import HttpFetcher
from osintpeek.privacy import RedactingFilter, redact_data, redact_text
from osintpeek.providers import Npm, Rdap, RipeStat, ask, find_packages
from osintpeek.sites import Site
from osintpeek.store import Store
from osintpeek.verifier import is_challenge

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.chdir(tmp_path)
    yield
    i18n.set_language("en")


def account(site="A", status=Status.FOUND, username="bob", links=(), **facts):
    return Result(username, site, f"https://{site}/{username}", status, facts=facts,
                  confidence=Confidence.CONFIRMED if status is Status.FOUND else None, score=90,
                  links=[{"site": "L", "username": "x", "url": u} for u in links])


def sub(name="a.example.com", **fields):
    return Subdomain(name, **fields).to_dict()


# Recorded pages

@pytest.mark.parametrize("name,status,expected", [
    ("cloudflare_challenge", 403, Status.NEEDS_BROWSER), ("cloudflare_challenge", 200, Status.NEEDS_BROWSER),
    ("captcha", 200, Status.NEEDS_BROWSER), ("soft_404", 200, Status.ERROR),
    ("profile", 200, Status.FOUND)])
def test_recorded_pages(name, status, expected):
    text = (FIXTURES / f"{name}.html").read_text()
    site = Site(name="Example", url="https://example.com/{username}")
    out = []

    async def run():
        fetcher = HttpFetcher(backoff_base=0.001, transport=httpx.MockTransport(
            lambda r: httpx.Response(status, html=text)
            if r.url.path == "/alice" or name == "soft_404" else httpx.Response(404)))
        from osintpeek.engine import Scanner
        await Scanner(fetcher).scan([(site, "alice")], out.append)
        await fetcher.aclose()

    asyncio.run(run())
    assert out[0].status is expected
    assert is_challenge(Response(status, "u", "u", text)) == (expected is Status.NEEDS_BROWSER)


# Sessions

def test_sites_do_not_share_cookies_and_sessions_are_renewed(monkeypatch):
    monkeypatch.setattr(net, "REQUESTS_PER_SESSION", 2)
    monkeypatch.setattr(net, "MAX_SESSIONS", 3)
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers.get("cookie")))
        return httpx.Response(200, headers={"set-cookie": "id=1; Domain=b.test; Path=/"}
                              if request.url.host == "b.test" else {})

    async def run():
        http = HttpFetcher(transport=httpx.MockTransport(handler))
        one, two = (Site(name=h, url=f"https://{h}/{{username}}") for h in ("b.test", "a.b.test"))
        for site in (one, one, two, one):
            await http.fetch(site, "bob")
        for n in range(8):
            await http.fetch(Site(name=str(n), url=f"https://h{n}.test/{{username}}"), "bob")
        assert len(http._sessions) <= 3
        await http.aclose()

    asyncio.run(run())
    assert seen[:4] == [("b.test", None), ("b.test", "id=1"), ("a.b.test", None), ("b.test", None)]


# Fingerprints

def test_murmur3_matches_reference_values():
    assert [murmur3(x) for x in (b"", b"foo", b"hello")] == [0, -156908512, 613153351]


def test_technologies_panels_and_icons():
    page = Response(200, "u", "u", '<meta name="generator" content="WordPress 6.5"><a href="/wp-content/x">'
                    '<link rel="shortcut icon" href="/i.png"><input name=p type="password">',
                    {"server": "nginx/1.2", "x-powered-by": "PHP/8", "set-cookie": "laravel_session=1"})
    assert technologies(page) == ["nginx", "PHP", "Laravel", "WordPress"]
    assert panel(page) == "login page" and icon_path(page.text) == "/i.png"
    assert panel(Response(200, "u", "u", "<title>Grafana</title>")) == "Grafana"
    assert panel(Response(200, "u", "u", "<title>Our blog</title>")) == ""
    assert icon_path("<p>") == "/favicon.ico"


def test_probe_records_the_icon_and_guesses_no_paths():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path == "/favicon.ico":
            return httpx.Response(200, content=b"\x00\x00icon")
        return httpx.Response(200 if request.url.path == "/" else 404, html="<title>Hi</title>")

    s = Subdomain("a.example.com", addresses=["8.8.8.8"])

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            await Prober(c, ["example.com"], interval=0).probe(s)
    asyncio.run(run())
    assert isinstance(s.favicon_hash, int) and s.state == "live"
    assert len(paths) == 3 and paths[0] == "/" and paths[2] == "/favicon.ico"  # the other tests soft 404s


# Connectors

def test_connectors_read_only_what_they_need():
    def handler(request):
        url = str(request.url)
        if "npmjs" in url:
            maintainers = [{"username": "Bob", "email": "secret@x.co"}]
            return httpx.Response(200, json={"objects": [
                {"package": {"name": "mine", "maintainers": maintainers}},
                {"package": {"name": "other", "maintainers": [{"username": "eve"}]}}]})
        if "rdap" in url:
            return httpx.Response(200, json={
                "events": [{"eventAction": "registration", "eventDate": "1995-03-27T05:00:00Z"}],
                "nameservers": [{"ldhName": "NS1.X.CO."}],
                "entities": [{"roles": ["registrar"], "vcardArray": ["vcard", [["fn", {}, "text", "Reg Inc"]]]},
                             {"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "Jane"]]]}]})
        if "network-info" in url:
            return httpx.Response(200, json={"data": {"asns": ["64500"]}})
        return httpx.Response(200, json={"data": {"holder": "EXAMPLE"}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return (await ask(c, "bob", Npm().query), await ask(c, "x.co", Rdap().query),
                    await ask(c, "8.8.8.8", RipeStat().query))

    packages, registration, network = asyncio.run(run())
    assert packages == [("mine", "https://www.npmjs.com/package/mine")]
    assert registration == {"registrar": "Reg Inc", "registered": "1995-03-27", "name servers": "ns1.x.co"}
    assert network == "AS64500 EXAMPLE"


def test_disabled_sources_are_not_asked():
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(404)

    assert cli.main(["sources", "--disable", "npm,pypi"]) == 0
    i18n.save_language("en")  # must keep the other settings
    assert providers.disabled_sources() == {"npm", "PyPI"}
    asyncio.run(find_packages(["bob"], providers.disabled_sources(), transport=httpx.MockTransport(handler)))
    assert "rubygems.org" in hosts and not {"registry.npmjs.org", "pypi.org"} & set(hosts)
    assert cli.main(["sources", "--enable", "npm,PyPI"]) == 0 and not providers.disabled_sources()
    assert cli.main(["sources", "--disable", "nonsense"]) == 2
    assert cli.main(["search", "bob", "--only", "GitHub", "--no-source", "nonsense"]) == 2


# Changes

def test_domain_changes():
    up = {"addresses": ["1.1.1.1"], "state": "live"}
    old = {"same": sub("same", **up), "gone": sub("gone", **up), "flaky": sub("flaky", **up),
           "moved": sub("moved", **up), "pool": sub("pool", addresses=["1.1.1.1", "2.2.2.2"])}
    new = [sub("same", **up), sub("gone"), sub("flaky", state="dns error"),
           sub("moved", addresses=["3.3.3.3"], state="parked"), sub("pool", addresses=["2.2.2.2", "9.9.9.9"]),
           sub("fresh", addresses=["1.1.1.1"])]
    assert [(c["target"], c["change"]) for c in compare_domains(old, new)] == [
        ("gone", "no longer resolves"), ("moved", "address changed"), ("moved", "state changed"),
        ("fresh", "new subdomain")]


def test_account_changes_never_trust_a_blocked_page():
    old = [account("A", bio="x"), account("B"), account("C"), account("D", Status.NOT_FOUND)]
    new = [account("A", bio="y", links=["https://l"]), account("B", Status.BLOCKED),
           account("C", Status.NOT_FOUND), account("D"), account("E")]
    changes, unknown = compare_accounts(old, new)
    assert [c["change"] for c in changes] == ["bio changed", "new link", "account gone", "new account"]
    assert unknown == 1


def saved(folder, results=(), subdomains=(), **run):
    store = Store(folder / "scan.db")
    for r in results:
        store.add(r)
    for s in subdomains:
        store.put(s["name"], "subdomain", "example.com", s["state"], True, s)
    store.close()
    (folder / "run.json").write_text(json.dumps(run))


def test_diff_command(tmp_path, capsys):
    people = {"usernames": ["bob"], "full_name": None}
    saved(tmp_path / "a", [account("A")], **people)
    saved(tmp_path / "b", [account("A", Status.NOT_FOUND)], **people)
    saved(tmp_path / "c", subdomains=[sub()], domain="example.com", scope=[])
    assert cli.main(["--lang", "en", "diff", "a", "b"]) == 0
    assert "account gone" in capsys.readouterr().out
    assert cli.main(["diff", "a", "c"]) == cli.main(["diff", "a", "missing"]) == 2
    assert not (tmp_path / "missing").exists()


def fake_run(rounds):
    async def run(domain, scope, options, state, *_):
        state["subdomains"] = [Subdomain(**s) for s in rounds.pop(0)]
    return run


def test_watch_reports_changes_and_stops(tmp_path, monkeypatch, capsys):
    rounds = [[sub(addresses=["1.1.1.1"])],
              [sub(addresses=["1.1.1.1"]), sub("new.example.com", addresses=["2.2.2.2"]),
                                                   sub("dead.example.com")]]
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if not rounds:
            raise KeyboardInterrupt
    monkeypatch.setattr(cli_domain, "scan_domain", fake_run(rounds))
    monkeypatch.setattr(cli_domain.time, "sleep", sleep)
    assert cli.main(["domain", "example.com", "--watch", "2"]) == 2  # nowhere to save
    assert cli.main(["--lang", "en", "domain", "example.com", "--watch", "2", "-o", "w"]) == 0
    assert waits == [7200, 7200] and "new.example.com: new subdomain" in capsys.readouterr().out
    store = Store(tmp_path / "w" / "scan.db")
    assert [c["change"] for c in store.history()] == ["new subdomain"]
    store.close()


def test_resuming_the_wrong_domain_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_domain, "scan_domain", fake_run([]))
    saved(tmp_path / "c", subdomains=[sub()], domain="example.com", scope=[])
    assert cli.main(["domain", "other.org", "--resume", "c"]) == 2
    assert cli.main(["domain", "example.com", "--resume", "typo"]) == 2
    assert not (tmp_path / "typo").exists()


def test_probe_results_survive_a_passive_rescan(monkeypatch):
    async def collect(client, domain, report, skip):
        return [Subdomain("a.example.com")], {}

    async def resolve_all(client, domain, subs, on_done):
        for s in subs:
            s.addresses, s.state = ["1.1.1.1"], "not probed"
    monkeypatch.setattr(domain_scan, "collect", collect)
    monkeypatch.setattr(domain_scan, "resolve_all", resolve_all)
    known = {"a.example.com": sub(addresses=["1.1.1.1"], state="live", title="T")}
    state = {"subdomains": [], "mentions": [], "counts": {}, "registration": {}}
    options = domain_scan.DomainOptions(skip={"RDAP", "RIPEstat"})
    asyncio.run(domain_scan.scan_domain("example.com", [], options, state, known, [], scan.Progress(), True))
    assert (state["subdomains"][0].state, state["subdomains"][0].title) == ("live", "T")


# Privacy

def test_redaction():
    assert redact_text("a@b.co, +966 50 123 4567, since 2018-08-15") == "[e-mail], [phone], since 2018-08-15"
    data = redact_data({"facts": {"location": "Oslo", "name": "Bob", "bio": "mail a@b.co"},
                        "list": [{"type": "public id", "value": "1"}, {"type": "website", "value": "x"}]})
    assert data == {"facts": {"name": "Bob", "bio": "mail [e-mail]"},
                    "list": [{"type": "website", "value": "x"}]}
    record = logging.LogRecord("x", 10, "f", 1, "sent to %s", ("a@b.co",), None)
    assert RedactingFilter().filter(record) and record.getMessage() == "sent to [e-mail]"


def test_export_redacts_every_file(tmp_path):
    secret = {"email": "bob@secret.example", "location": "Oslo", "name": "Bob Ray", "bio": "Call 0501234567"}
    results = [account("A", **secret), account("B", **secret)]
    for r in results:
        r.metadata = {"avatar": "https://pic.example/1", "description": "bob@secret.example"}
    saved(tmp_path / "s", results, usernames=["bob"], full_name=None)
    assert cli.main(["export", "s", "-o", "out", "--redact"]) == 0
    files = list((tmp_path / "out").iterdir())
    assert len(files) == 5 and not (tmp_path / "out" / "scan.db").exists()
    for path in files:
        text = path.read_text()
        assert "Bob Ray" in text or "bob" in text
        assert not any(x in text for x in ("secret.example", "Oslo", "0501234567", "pic.example")), path
    assert cli.main(["export", "s", "-o", "s"]) == 2


def test_purge_by_age(tmp_path):
    for name in ("results/old", "results/new"):
        saved(tmp_path / name, [account()], usernames=["bob"], full_name=None)
    past = time.time() - 40 * 86_400
    for path in (tmp_path / "results/old").iterdir():
        os.utime(path, (past, past))
    assert cli.main(["purge", "--older-than", "30", "--yes"]) == 0
    assert [p.name for p in (tmp_path / "results").iterdir()] == ["new"]


# Regressions and validation

def test_problems_are_reported_before_the_scan(monkeypatch):
    monkeypatch.setattr(scan.Scan, "run", lambda *a: pytest.fail("scan started"))
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert cli.main(["search", "bob", "--only", "GitHub", "--compare-photos"]) == 2
    assert cli.main(["search", "bob", "--only", "GitHub", "--browser"]) == 2
    assert cli.main(["search", "--resume", "x", "--no-save"]) == 2


def test_end_of_input_is_not_a_crash(monkeypatch):
    def closed(prompt=""):
        raise EOFError
    monkeypatch.setattr(common, "is_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", closed)
    assert cli.main(["--lang", "en"]) == 2


def test_validate(tmp_path, capsys):
    assert cli.main(["--lang", "en", "sites", "validate"]) == 0
    url = "https://a.b/{username}"
    (tmp_path / "bad.json").write_text(json.dumps([{"name": "A", "url": url, "colour": 1}, {"name": "B"}]))
    (tmp_path / "regex.yaml").write_text(f"sites:\n- name: C\n  url: {url}\n  username_regex: '['\n")
    (tmp_path / "list.json").write_text('{"x": 1}')
    for name in ("bad.json", "regex.yaml", "list.json", "missing.json"):
        assert cli.main(["--lang", "en", "sites", "validate", name]) == 1, name
    assert "colour" in capsys.readouterr().out


def test_similar_bio():
    bio = "Photographer and coffee lover based in Oslo, teaching design at night"
    assert similar_bio(bio, "Photographer, coffee lover. Based in Oslo and teaching design")
    assert not similar_bio(bio, "Software engineer and coffee lover, football fan and proud father")
    assert not similar_bio("Coffee lover", "Coffee lover")  # too common to mean anything
