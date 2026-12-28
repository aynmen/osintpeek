import asyncio
import csv
import json

import httpx
import pytest

from osintpeek import cli, common, i18n, net, scan
from osintpeek.engine import Scanner, random_username
from osintpeek.extract import extract_profile, is_generic_name
from osintpeek.identity import group_accounts
from osintpeek.importers import convert_maigret, convert_sherlock, convert_wmn
from osintpeek.links import LinkResolver
from osintpeek.models import Confidence, Response, Result, Status
from osintpeek.names import generate_usernames, mentions_name
from osintpeek.net import FetchError, HttpFetcher, ProxyError, ProxyPool, backoff_delay, check_proxy
from osintpeek.people import search_people
from osintpeek.report import write_reports
from osintpeek.sites import Site, SiteError, load_sites, parse_sites, select_sites
from osintpeek.store import Store

SITE = Site(name="Example", url="https://example.com/{username}")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    i18n.save_language("en")
    monkeypatch.chdir(tmp_path)


def run_scan(handler, jobs, **options):
    results = []

    async def go():
        fetcher = HttpFetcher(transport=httpx.MockTransport(handler), backoff_base=0.001)
        try:
            await Scanner(fetcher, **options).scan(jobs, results.append)
        finally:
            await fetcher.aclose()

    asyncio.run(go())
    return results


# Names

def test_latin_name():
    names = generate_usernames("José María Núñez")
    assert names[0] == "josenunez"
    assert {"jose.nunez", "jose_nunez", "jnunez"} <= set(names)


def test_arabic_name():
    names = generate_usernames("محمد عبد الله", 12)
    assert "mohamedabdullah" in names and "mohammedabdullah" in names


def test_variant_limit_and_empty():
    assert len(generate_usernames("Jane Mary Doe", 5)) == 5
    assert generate_usernames("!!!") == []


def test_mentions_name():
    assert mentions_name("محمد علي", "Mohammed Ali | Engineer")
    assert not mentions_name("John Smith", "Johnathan Smithson")


# Site database

def test_builtin_database_is_valid():
    sites = load_sites()
    assert len(sites) >= 75
    for s in sites:
        assert s.known and s.accepts(s.known[0]), s.name


def test_yaml_and_bad_definitions():
    assert parse_sites("- name: A\n  url: https://a.b/{username}", is_yaml=True)[0].name == "A"
    for bad in ('[{"name": "A", "url": "https://a.b/"}]', '[{"name": "A", "url": "file:///{username}"}]',
                '[{"name": "A", "url": "https://a.b/{username}", "typo": 1}]', "{}", "nope"):
        with pytest.raises(SiteError):
            parse_sites(bad)


def test_whatsmyname_import():
    entry = {"name": "W", "uri_check": "https://w.x/api/{account}", "uri_pretty": "https://w.x/{account}",
             "e_code": 200, "e_string": "ok", "m_code": 302, "m_string": "", "known": ["a"], "cat": "social"}
    site, = convert_wmn([entry, {"name": "broken", "uri_check": "x"}])
    assert site.profile_url("bob") == "https://w.x/bob"
    assert site.request_url("bob") == "https://w.x/api/bob"
    assert site.absent_text == [] and not site.follow_redirects


def test_username_is_escaped():
    assert SITE.profile_url("a/../b?c") == "https://example.com/a%2F..%2Fb%3Fc"
    post = Site(name="P", url="https://p.q/{username}", method="POST", body='{"u":"{username}"}')
    assert json.loads(post.request_body('a"b')) == {"u": 'a"b'}


def test_subdomain_site_rejects_impossible_hosts():
    s = Site(name="S", url="https://{username}.s.com")
    assert s.accepts("bob") and not s.accepts("bob.evil") and not s.accepts("a_b")


def test_selection():
    a, b = SITE, Site(name="Adult", url="https://b.c/{username}", nsfw=True)
    assert select_sites([a, b]) == [a]
    assert select_sites([a, b], only=["adult"]) == [b]
    assert select_sites([a, b], exclude=["example"], nsfw=True) == [b]
    with pytest.raises(SiteError):
        select_sites([a], exclude=["Exmaple"])


# Network

def test_retries_429_then_succeeds():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429 if len(calls) < 3 else 404)

    result, = run_scan(handler, [(SITE, "bob")])
    assert result.status is Status.NOT_FOUND and len(calls) == 3


def test_long_retry_after_gives_up_as_blocked():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "3600"})

    result, = run_scan(handler, [(SITE, "bob")])
    assert result.status is Status.BLOCKED and len(calls) == 1


def test_network_failure_is_an_error_not_absence():
    def handler(request):
        raise httpx.ConnectError("down")

    assert run_scan(handler, [(SITE, "bob")])[0].status is Status.ERROR


def test_body_size_is_capped(monkeypatch):
    monkeypatch.setattr(net, "MAX_BODY", 1000)

    async def go():
        fetcher = HttpFetcher(transport=httpx.MockTransport(
            lambda r: httpx.Response(200, stream=Chunks())))
        try:
            return await fetcher.fetch(SITE, "bob")
        finally:
            await fetcher.aclose()

    class Chunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                yield b"x" * 600

    assert len(asyncio.run(go()).text) == 1200


def test_backoff_grows_and_is_capped():
    assert 0.5 <= backoff_delay(0) <= 1
    assert 2 <= backoff_delay(2) <= 4
    assert 10 <= backoff_delay(50) <= 20


def test_proxy_pool_rotates_and_never_goes_direct():
    pool = ProxyPool(["http://a:1", "http://b:1"], max_failures=1)
    assert [pool.pick(), pool.pick(), pool.pick()] == ["http://a:1", "http://b:1", "http://a:1"]
    pool.report("http://a:1", ok=False)
    assert {pool.pick(), pool.pick()} == {"http://b:1"}
    pool.report("http://b:1", ok=False)
    with pytest.raises(FetchError):
        pool.pick()
    assert ProxyPool([]).pick() is None


def test_proxy_validation_hides_credentials():
    assert check_proxy("1.2.3.4:80") == "http://1.2.3.4:80"
    with pytest.raises(ProxyError) as error:
        check_proxy("ftp://user:secret@host:1")
    assert "secret" not in str(error.value)


# Engine

def test_control_is_requested_once_per_site():
    paths = []

    def handler(request):
        name = request.url.path[1:]
        paths.append(name)
        if name in ("bob", "eve"):
            return httpx.Response(200, html=f"<title>{name}</title>")
        return httpx.Response(404)

    results = run_scan(handler, [(SITE, "bob"), (SITE, "eve")])
    assert all(r.status is Status.FOUND for r in results)
    assert sum(p not in ("bob", "eve") for p in paths) == 3  # shared control, one repeat each


def test_repeated_blocks_stop_further_requests():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(403)

    results = run_scan(handler, [(SITE, f"u{i}") for i in range(10)], concurrency=1)
    assert len(calls) == 4  # three names, and once under its own name
    assert all(r.status is Status.BLOCKED for r in results)


def test_browser_only_and_invalid_sites_make_no_request():
    js = Site(name="J", url="https://j.s/{username}", requires_browser=True)
    strict = Site(name="T", url="https://t.u/{username}", username_regex="[a-z]+")
    results = run_scan(lambda r: pytest.fail("requested"), [(js, "bob"), (strict, "b0b")])
    assert {r.site: r.status for r in results} == {"J": Status.NEEDS_BROWSER, "T": Status.INVALID}


def test_store_keeps_results(tmp_path):
    path = tmp_path / "scan.db"
    first = Result("bob", "A", "https://a", Status.FOUND, confidence=Confidence.PROBABLE, score=50)
    cp = Store(path)
    cp.add(first)
    cp.close()
    cp = Store(path)
    cp.add(Result("bob", "B", "https://b", Status.NOT_FOUND))
    cp.close()
    cp = Store(path)
    loaded = cp.load()
    cp.close()
    assert loaded["bob", "A"] == first and set(loaded) == {("bob", "A"), ("bob", "B")}


# Reports and CLI

def test_reports_escape_untrusted_text(tmp_path):
    evil = Result("bob", "A", "https://a/bob", Status.FOUND, confidence=Confidence.CONFIRMED, score=90,
                  metadata={"title": "=HYPERLINK(1)", "description": "<script>alert(1)</script>"})
    write_reports([evil], {"usernames": ["bob"]}, tmp_path, ["json", "csv", "html"])
    page = (tmp_path / "report.html").read_text("utf-8")
    assert "<script>alert" not in page and "@@" not in page
    with (tmp_path / "report.csv").open(encoding="utf-8", newline="") as f:
        assert next(csv.DictReader(f))["title"] == "'=HYPERLINK(1)"
    assert json.loads((tmp_path / "report.json").read_text("utf-8"))["results"][0]["score"] == 90


def test_cli_scan_and_resume(tmp_path, monkeypatch):
    broken, seen = {"B"}, []

    def handler(request):
        seen.append(request.url.host)
        if request.url.host == "b.test" and broken:
            return httpx.Response(403)
        found = request.url.path == "/bob"
        return httpx.Response(200 if found else 404, html="<title>bob</title>")

    monkeypatch.setattr(common, "http_from", lambda args, proxies: HttpFetcher(
        transport=httpx.MockTransport(handler), backoff_base=0.001))
    (tmp_path / "s.json").write_text(json.dumps(
        [{"name": n, "url": f"https://{n.lower()}.test/{{username}}"} for n in "AB"]))
    base = ["search", "bob", "--sites", "s.json", "--no-builtin", "-o", "out"]
    assert cli.main(base) == 0
    status = lambda: {r["site"]: r["status"] for r in  # noqa: E731
                      json.loads((tmp_path / "out/report.json").read_text("utf-8"))["results"]}
    assert status() == {"A": "found", "B": "blocked"}
    assert cli.main(base) == 2  # refuses to mix two scans in one folder

    broken.clear()
    seen.clear()
    assert cli.main(["search", "--resume", "out"]) == 0
    assert status()["B"] == "blocked" and not seen  # its retry time has not come
    assert cli.main(["search", "--resume", "out", "--retry-now"]) == 0
    assert status() == {"A": "found", "B": "found"}
    assert set(seen) == {"b.test"}  # finished sites are not requested again


def test_cli_rejects_bad_input():
    assert cli.main(["search"]) == 2
    assert cli.main(["search", "Jane Doe", "John Roe"]) == 2
    assert cli.main(["search", "bob", "--only", "Nope"]) == 2
    assert cli.main(["search", "@bob", "--only", "GitHub", "--dry-run"]) == 0


# Saving, name search, importers, links

@pytest.mark.parametrize("answer,saved", [("yes", True), ("y", True), ("no", False), ("n", False)])
def test_nothing_is_saved_without_consent(tmp_path, monkeypatch, answer, saved):
    monkeypatch.setattr(common, "http_from", lambda args, proxies: HttpFetcher(
        transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    monkeypatch.setattr(common, "is_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    assert cli.main(["search", "bob", "--only", "GitHub"]) == 0
    files = list(tmp_path.glob("results/*/*"))
    assert bool(files) is saved
    if saved:
        assert cli.main(["search", "--resume", str(files[0].parent)]) == 0


def test_not_saved_when_nobody_can_be_asked(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "http_from", lambda args, proxies: HttpFetcher(
        transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    monkeypatch.setattr(common, "is_interactive", lambda: False)
    assert cli.main(["search", "bob", "--only", "GitHub"]) == 0
    assert not (tmp_path / "results").exists()


def test_name_search_keeps_only_matching_people():
    def handler(request):
        if request.url.host == "public.api.bsky.app":
            return httpx.Response(200, json={"actors": [
                {"handle": "x1", "displayName": "Jane Doe"}, {"handle": "x2", "displayName": "Jane Roe"},
                {"handle": "x3", "displayName": "Dr. Jane Doe"}]})
        return httpx.Response(404)

    out = []

    async def go():
        fetcher = HttpFetcher(transport=httpx.MockTransport(handler), backoff_base=0.001)
        await search_people(fetcher, "Jane Doe", out.append)
        await fetcher.aclose()

    asyncio.run(go())
    hits = {r.username: r.score for r in out if r.status is Status.FOUND}
    assert hits == {"x1": 65, "x3": 50}
    assert all(r.confidence is Confidence.PROBABLE for r in out if r.status is Status.FOUND)
    assert all(r.status is Status.ERROR for r in out if r.username not in hits)


def test_arabic_letter_variants_match():
    assert mentions_name("رانية الجهني", "رانيه الجهني")
    assert mentions_name("Rania Alharbi", "Rania Al-Harbi")


def test_sherlock_and_maigret_import():
    a, = convert_sherlock({"$schema": "x", "A": {"url": "https://a.b/{}", "errorType": "message",
                                                "errorMsg": "gone", "username_claimed": "blue"}})
    assert a.url == "https://a.b/{username}" and a.absent_text == ["gone"]
    data = {"engines": {"E": {"site": {"checkType": "message", "absenceStrs": ["none"],
                                       "url": "{urlMain}{urlSubpath}/u/{username}",
                                       "errors": {"flood": "x"}}}},
            "sites": {"F": {"engine": "E", "urlMain": "https://f.g/", "usernameClaimed": "bob"},
                      "Id": {"type": "gaia_id", "url": "https://h.i/{username}"}}}
    f, = convert_maigret(data)
    assert f.url == "https://f.g/u/{username}" and f.block_text == ["flood"] and f.tier == 3
    assert Site.from_dict(f.to_dict()) == f


def test_profile_links_exclude_the_sites_own_accounts():
    x = Site(name="X", url="https://x.com/{username}")

    def handler(request):
        own = '<a href="https://twitter.com/example_inc">us</a>'
        if request.url.path == "/bob":
            return httpx.Response(200, html=f"<title>bob</title><h1>bob</h1>{own}"
                                  '<a rel="nofollow me" href="https://twitter.com/bobby">me</a>'
                                  '<a href="https://twitter.com/friend">friend</a>')
        return httpx.Response(404, html=own)

    result, = run_scan(handler, [(SITE, "bob")], resolver=LinkResolver([x]))
    assert result.links == [{"site": "X", "username": "bobby", "url": "https://x.com/bobby"}]


def test_flaky_site_is_not_reported_as_found():
    calls = []

    def handler(request):
        calls.append(1)  # the first request ever succeeds, everything later is a 404
        return httpx.Response(200 if len(calls) == 1 else 404, html="<title>Welcome</title>")

    result, = run_scan(handler, [(SITE, "bob")])
    assert result.confidence is Confidence.REVIEW and "unstable_answer" in result.reasons


def test_stable_site_without_the_username_on_the_page_is_probable():
    result, = run_scan(lambda r: httpx.Response(
        200 if r.url.path == "/bob" else 404, html="<title>Welcome</title>"), [(SITE, "bob")])
    assert result.confidence is Confidence.PROBABLE and "repeat_agrees" in result.reasons


def test_deep_search_needs_two_independent_profiles():
    def hit(site, *names):
        return Result("bob", site, "https://e", Status.FOUND, confidence=Confidence.CONFIRMED,
                      links=[{"site": "X", "username": n, "url": "https://x"} for n in names])

    results = {("bob", r.site): r for r in (hit("A", "bobby", "friend"), hit("B", "Bobby", "bob"))}
    plan = scan.Plan(["bob"], None, [SITE], [], True)
    assert scan.linked_jobs(results, plan) == [(SITE, "bobby")]


def test_links_ignore_brand_accounts_and_search_pages():
    resolver = LinkResolver([Site(name="X", url="https://x.com/{username}")])
    urls = ["https://x.com/example_hq", "https://x.com/share.php", "https://x.com/bobby"]
    assert [x["username"] for x in resolver.resolve(urls, SITE)] == ["bobby"]
    search = Site(name="Finder", url="https://f.io/search?q={username}")
    assert resolver.resolve(urls, search) == []


# Reading profiles and grouping accounts

def page(text, url="https://example.com/bob"):
    return Response(200, url, url, text)


def test_json_facts_come_from_the_users_own_object():
    profile = extract_profile(page(json.dumps({
        "followers": [{"username": "eve", "name": "Eve Other", "location": "Rome"}],
        "user": {"username": "Bob", "name": "Bob Ray", "location": "Oslo", "created_at": "2020-01-02T03:04:05Z",
                 "avatar_url": "https://img.test/a", "email": "b@o.b", "website": "bobray.net"}})), "bob")
    assert profile.facts == {"name": "Bob Ray", "location": "Oslo", "joined": "2020-01-02",
                             "website": "https://bobray.net"}
    assert profile.links == ["https://bobray.net"]


def test_html_facts_ignore_other_people():
    ld = [{"@type": "Person", "name": "Some Author", "url": "https://example.com/author"},
          {"@type": "ProfilePage", "mainEntity": {"@type": "Person", "name": "Bob Ray", "alternateName": "@bob",
                                                  "sameAs": ["https://github.com/bobr"]}}]
    html = "".join(f'<script type="application/ld+json">{json.dumps(x)}</script>' for x in ld)
    profile = extract_profile(page(
        html + "<dl><dt>Location:</dt><dd><b>Oslo</b></dd><dt>Messages</dt><dd>12</dd></dl>"
        '<a href="https://x.com/eve">eve</a><a rel="me" href="https://x.com/bobx">x</a>'), "bob")
    assert profile.facts == {"name": "Bob Ray", "location": "Oslo"}
    assert profile.links == ["https://github.com/bobr", "https://x.com/bobx"]


def test_placeholder_bio_is_not_a_fact():
    html = "<title>x</title><dl><dt>Bio</dt><dd>404 bio not found</dd><dt>Location</dt><dd>Oslo</dd></dl>"
    assert extract_profile(page(html), "bob").facts == {"location": "Oslo"}


def test_website_comes_from_the_owners_links_only():
    sites = [Site(name="X", url="https://x.com/{username}"), Site(name="S", url="https://s.com/{username}")]
    html = ('<title>bob</title><a rel="me" href="https://x.com/bobx">x</a>'
            '<a href="https://ads.example">ad</a><a rel="nofollow me" href="https://bob.dev/apps">me</a>')
    fetcher = HttpFetcher(transport=httpx.MockTransport(
        lambda r: httpx.Response(200 if r.url.path == "/bob" else 404, html=html)))
    out = []
    asyncio.run(Scanner(fetcher, resolver=LinkResolver(sites)).scan([(sites[1], "bob")], out.append))
    assert out[0].facts["website"] == "https://bob.dev/apps"
    assert [x["username"] for x in out[0].links] == ["bobx"]


def test_name_from_title():
    assert extract_profile(page("<title>Bob Ray (@bob) | Site</title>"), "bob").facts == {"name": "Bob Ray"}


def account(site, username="bob", links=(), **facts):
    return Result(username, site, f"https://{site}/{username}", Status.FOUND, confidence=Confidence.CONFIRMED,
                  facts=facts, links=[{"site": s, "username": u, "url": "https://x"} for s, u in links])


def test_same_username_alone_never_joins_accounts():
    assert group_accounts([account("A", name="Bob Ray"), account("B", name="Bob Stone"), account("C")]) == []


def test_grouping_evidence():
    strong, = group_accounts([account("A", links=[("B", "bobby")]), account("B", "bobby", links=[("A", "bob")])])
    assert strong["level"] == "confirmed" and strong["score"] == 75
    medium, = group_accounts([account("A", links=[("B", "bobby")]), account("B", "bobby"), account("C")])
    assert medium["level"] == "likely" and len(medium["accounts"]) == 2
    weak, = group_accounts([account("A", name="محمد علي"), account("B", name="Mohammed Ali")])
    assert weak["level"] == "review" and weak["evidence"][0]["signals"] == ["same full name", "same username"]


def test_control_name_copies_the_pattern():
    name = random_username(SITE, "john.doe99")
    assert name[-6] == "." and name[-2:].isdigit() and "john" not in name
    assert random_username(Site(name="L", url="https://l.m/{username}", username_regex="[a-z]{3,8}"), "bob")


def test_page_that_never_mentions_the_user_is_not_confirmed():
    result, = run_scan(lambda r: httpx.Response(200, text='{"taken": true}') if r.url.path == "/bob"
                       else httpx.Response(404), [(SITE, "bob")])
    assert result.confidence is Confidence.PROBABLE


def test_branching_checks_only_the_linked_account(tmp_path, monkeypatch):
    seen = []

    def handler(request):
        seen.append((request.url.host, request.url.path))
        if (request.url.host, request.url.path) == ("a.test", "/bob"):
            return httpx.Response(200, html='<title>bob</title><a rel="me" href="https://github.com/bobcodes">g</a>')
        if request.url.path == "/bobcodes" and request.url.host == "github.com":
            return httpx.Response(200, html="<title>bobcodes</title>")
        return httpx.Response(404)

    monkeypatch.setattr(common, "http_from", lambda args, proxies: HttpFetcher(
        transport=httpx.MockTransport(handler), backoff_base=0.001))
    (tmp_path / "s.json").write_text('[{"name": "A", "url": "https://a.test/{username}"}]')
    assert cli.main(["search", "bob", "--sites", "s.json", "--no-builtin", "-o", "out"]) == 0
    data = json.loads((tmp_path / "out/report.json").read_text("utf-8"))
    branch = next(r for r in data["results"] if r["site"] == "GitHub")
    assert (branch["username"], branch["found_via"]) == ("bobcodes", "A: bob")
    assert len(data["meta"]["identities"][0]["accounts"]) == 2
    assert ("a.test", "/bobcodes") not in seen


def test_hit_without_a_working_control_needs_review():
    def handler(request):
        if request.url.path == "/bob":
            return httpx.Response(200, text="<p>profile here</p>")
        raise httpx.ConnectError("down")

    site = Site(name="Example", url="https://example.com/{username}", present_text=["profile here"])
    result, = run_scan(handler, [(site, "bob")])
    assert result.confidence is Confidence.REVIEW and "control_unavailable" in result.reasons


def test_generic_names():
    assert is_generic_name("HackerOne profile", "HackerOne") and is_generic_name("Untitled", "Tumblr")
    assert is_generic_name("Freesound", "Freesound") and not is_generic_name("Jane Doe", "Freesound")


def test_pruning_never_disables_builtin_sites(tmp_path):
    from osintpeek.sites import broken_file, user_sites_dir
    user_sites_dir().mkdir(parents=True)
    (user_sites_dir() / "more.json").write_text('[{"name": "Extra", "url": "https://e.x/{username}"}]')
    broken_file().write_text('["X (Twitter)", "Extra"]')
    state = {s.name: s.disabled for s in load_sites()}
    assert state["X (Twitter)"] is False and state["Extra"] is True


def test_strict_reports_what_it_hides(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(common, "http_from", lambda args, proxies: HttpFetcher(
        transport=httpx.MockTransport(lambda r: httpx.Response(403))))
    assert cli.main(["search", "bob", "--only", "GitHub", "--strict", "--no-save"]) == 0
    assert "Could not be checked" in capsys.readouterr().out
