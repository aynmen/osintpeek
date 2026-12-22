"""Report formats, summaries and the smaller helpers around a search."""

import asyncio
import io
import json
import os
import subprocess
import sys
import zipfile
from xml.dom.minidom import parseString

import httpx
import pytest

from osintpeek import api, cli, cli_parser, engine, formats, i18n, profile, urls
from osintpeek.browser import BrowserUnavailable, take_screenshots
from osintpeek.domains import Subdomain, dns_records, mail_advice
from osintpeek.extract import extract_profile
from osintpeek.graph import domain_graph, people_graph
from osintpeek.models import Confidence, Response, Result, Status
from osintpeek.names import expand_wildcard, permute
from osintpeek.net import _LONE_SURROGATE, FetchError
from osintpeek.overview import overview
from osintpeek.providers import find_archived
from osintpeek.report import EXTRA_FORMATS, FILES, FORMATS, write_domain_reports, write_reports
from osintpeek.sites import Site, load_sites, select_sites
from osintpeek.store import Store

EVIL = '=HYPERLINK("http://x") | <script>alert(1)</script> [a](javascript:b) \x00\x0b\ud800'
NO_PDF = [f for f in (*FORMATS, *EXTRA_FORMATS) if f != "pdf"]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    i18n.set_language("en")


def account(site="GitHub", **facts):
    return Result("alice", site, f"https://{site.lower()}.com/alice", Status.FOUND, score=90,
                  confidence=Confidence.CONFIRMED, category="coding", facts=facts)


def test_every_format_survives_hostile_text(tmp_path):
    results = [account(name=EVIL, joined="2014-05-06"), account("GitLab", bio="x")]
    paths = write_reports(results, {"usernames": ["alice"]}, tmp_path, NO_PDF)
    names = {FILES[f] for f in NO_PDF if f != "graph"}
    assert {p.name for p in paths} == names | {"graph.json", "graph.dot"}
    assert os.name != "posix" or all(p.stat().st_mode & 0o077 == 0 for p in paths)
    with zipfile.ZipFile(tmp_path / "report.xlsx") as book:
        sheet = [parseString(book.read(n)) for n in book.namelist()][-1].toxml()
    assert "HYPERLINK" in sheet and "<f>" not in sheet
    parseString((tmp_path / "graph.graphml").read_bytes())
    text = (tmp_path / "report.md").read_text()
    assert "<script>" not in text and "](javascript" not in text and "2014-05-06" in text
    assert (tmp_path / "report.txt").read_text().split() == [r.url for r in results]
    assert [json.loads(x)["site"] for x in (tmp_path / "report.ndjson").read_text().splitlines()] == \
        ["GitHub", "GitLab"]


def test_domain_formats(tmp_path):
    found = [Subdomain("example.com", ["crt.sh"], state="not probed"),
             Subdomain("old.example.com", ["crt.sh"], state="not resolved")]
    records = {"MX": ["10 mx.example.net"], "NS": ["ns1.example.net"], "SPF": [], "TXT": []}
    meta = {"domain": "example.com", "records": records, "advice": mail_advice(records)}
    write_domain_reports(found, meta, tmp_path, NO_PDF)
    assert (tmp_path / "report.txt").read_text() == "example.com\n"
    assert "no SPF record" in (tmp_path / "report.md").read_text()
    assert "no SPF record" in (tmp_path / "report.html").read_text()
    kinds = {e["type"] for e in domain_graph("example.com", found, records).edges.values()}
    assert {"mail_server", "name_server"} <= kinds


def test_cypher_quotes_text():
    script = formats.cypher(people_graph([account(name="a")], []))
    assert script.startswith("CREATE CONSTRAINT") and 'n.label = "GitHub: alice"' in script


def test_xlsx_columns_after_z():
    data = formats.xlsx([f"c{i}" for i in range(30)], [[1.5, True, None] + ["x" * 40_000] * 27])
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        sheet = book.read("xl/worksheets/sheet1.xml").decode()
    assert 'r="AD1"' in sheet and "<v>1.5</v>" in sheet and "x" * 32_001 not in sheet


def test_format_option(tmp_path):
    parser = cli_parser.build_parser()
    assert parser.parse_args(["search", "a", "--format", "all"]).format == [*FORMATS, *EXTRA_FORMATS]
    assert parser.parse_args(["search", "a", "--format", "xlsx,md"]).format == ["xlsx", "md"]
    with pytest.raises(SystemExit):
        parser.parse_args(["search", "a", "--format", "docx"])


def test_overview():
    weak = account("Old", joined="2001-01-01")
    weak.confidence = Confidence.PROBABLE
    numbers = overview([account(joined="May 2014", **{"first archived": "2012-03-04"}), weak])
    assert [d["date"] for d in numbers["timeline"]] == ["2012-03-04", "2014"]
    assert numbers["confirmed"] == numbers["probable"] == 1 and numbers["categories"][0]["count"] == 2


def test_names():
    assert expand_wildcard("a{?}b") == ["a_b", "a-b", "a.b"] and expand_wildcard("ab") == ["ab"]
    ideas = permute(["Jane", "doe"])
    assert {"janedoe", "doe_jane", "jane.doe"} <= set(ideas) and len(ideas) == len(set(ideas))
    assert len(permute(["a", "b", "c", "d"])) == 60


def test_search_options(monkeypatch, capsys, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("bob\n# note\nal\n"))
    assert cli.main(["search", "-f", "-", "--only", "GitHub", "--dry-run"]) == 0
    assert "bob, al" in capsys.readouterr().out
    assert cli.main(["search", "jane", "doe", "--permute", "--only", "GitHub", "--dry-run"]) == 0
    assert "Usernames: 12" in capsys.readouterr().out
    assert cli.main(["search", "jane", "--permute", "--only", "GitHub", "--dry-run"]) == 2


def test_country_filter():
    sites = [Site("A", "https://a.fr/{username}", countries=["fr"]), Site("B", "https://b.com/{username}"),
             Site("C", "https://c.uk/{username}", countries=["gb"])]
    assert [s.name for s in select_sites(sites, [], [], [], countries=["FR"])] == ["A"]
    assert [s.name for s in select_sites(sites, [], [], [], countries=["uk"])] == ["C"]
    assert len(select_sites(sites, [], [], [])) == 3


@pytest.mark.parametrize("url", ["http://[oops", "http://a:b:c/", "//", "", "http://x:99999/"])
def test_broken_addresses_are_harmless(url):
    urls.split(url), urls.host(url), urls.join("https://a.com/", url)
    page = f'<a rel="me" href="{url}">x</a><meta property="og:image" content="{url}">'
    extract_profile(Response(200, "https://a.com/alice", "https://a.com/alice", page), "alice")
    assert people_graph([account(website=url)], []).nodes


class Pages:
    """Answers with prepared pages and counts the requests."""

    def __init__(self, text="", status=200, location="", error=None):
        self.text, self.status, self.location, self.error, self.count = text, status, location, error, 0

    async def fetch(self, site, username):
        self.count += 1
        if self.error:
            raise FetchError(self.error)
        url = site.profile_url(username)
        return Response(self.status, url, url, self.text, {"location": self.location})


def test_profile_page():
    text = '<title>octocat</title><a rel="me" href="https://gitlab.com/octo">x</a>' \
           '<a rel="me" href="https://octo.example">site</a>'
    page = asyncio.run(profile.read_page(Pages(text), "github.com/octocat"))
    assert (page.site, page.username) == ("GitHub", "octocat")
    assert [a["site"] for a in page.accounts] == ["GitLab"] and page.links == ["https://octo.example"]


@pytest.mark.parametrize("url", ["http://127.0.0.1/a", "http://localhost/a", "http://10.0.0.1/", "ftp://a.com/x",
                                 "http://[::1]/", "http://[oops", "file:///etc/passwd"])
def test_profile_refuses_private_addresses(url):
    pages = Pages()
    with pytest.raises(ValueError):
        asyncio.run(profile.read_page(pages, url))
    assert pages.count == 0


def test_profile_failures():
    for pages in (Pages(status=404), Pages(status=302, location="http://192.168.0.1/"), Pages(error="timeout")):
        with pytest.raises(FetchError):
            asyncio.run(profile.read_page(pages, "https://example.org/bob"))
        assert pages.count == 1  # the private address was never asked


def test_a_dead_host_is_not_asked_for_every_username():
    pages, out = Pages(error="timeout"), []
    site = Site("Dead", "https://dead.example/{username}")
    asyncio.run(engine.Scanner(pages).scan([(site, f"user{i}") for i in range(9)], out.append))
    assert pages.count == 3 and len(out) == 9 and {r.status for r in out} == {Status.ERROR}


def test_dns_records_and_advice():
    def answer(request):
        name, kind = request.url.params["name"], request.url.params["type"]
        data = {("example.com", "MX"): (15, ["10 mx.example.com."]),
                ("example.com", "TXT"): (16, ['"v=spf1 " "-all"', '"other"'])}.get((name, kind))
        return httpx.Response(200, json={"Status": 0, "Answer": [
            {"name": name, "type": data[0], "data": d} for d in data[1]] if data else []})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await dns_records(client, "example.com")

    records = asyncio.run(run())
    assert records["MX"] == ["10 mx.example.com"] and records["SPF"] == ["v=spf1 -all"]
    assert records["TXT"] == ["other"]
    assert mail_advice(records) == ["no DMARC record: receivers are not told to reject forged mail"]
    assert mail_advice({"SPF": [], "DMARC": ["v=DMARC1; p=reject"]}) == []
    assert mail_advice({}) == []  # nothing is claimed about records that could not be read


def test_a_subdomain_follows_the_policy_above_it():
    def answer(request):
        found = request.url.params["name"] == "_dmarc.example.com"
        return httpx.Response(200, json={"Status": 0, "Answer": [
            {"name": "x", "type": 16, "data": '"v=DMARC1; p=reject"'}] if found else []})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await dns_records(client, "a.b.example.com")

    assert asyncio.run(run())["DMARC"] == ["v=DMARC1; p=reject"]


def test_archive_dates():
    def answer(request):
        first = request.url.params["limit"] == "1"
        return httpx.Response(200, text="20120304050607\n" if first else "20240102030405\n")

    result = account()
    assert asyncio.run(find_archived([result], transport=httpx.MockTransport(answer))) == 1
    assert result.facts == {"first archived": "2012-03-04", "last archived": "2024-01-02"}


def test_api(monkeypatch):
    class Http(Pages):
        def __init__(self, **_):
            super().__init__(status=404)

        async def aclose(self):
            pass

    monkeypatch.setattr(api, "HttpFetcher", Http)
    assert api.search(["octocat"], only=["GitHub"]) == []
    assert len(api.search(["octocat"], only=["GitHub"], every_result=True)) == 1


def test_half_characters_in_json():
    def clean(text):
        return json.loads(_LONE_SURROGATE.sub(r"\\ufffd", text))

    assert clean(r'"a \ud800 b \uDFFF"') == "a \ufffd b \ufffd"
    assert clean(r'"\ud83d\ude00 \u0061"') == "\U0001f600 a"
    assert clean(r'"\\ud800"') == r"\ud800"  # an escaped backslash is just text


@pytest.mark.parametrize("run", ["[]", '{"usernames": ["a"], "sites": ["GitHub"], "site_files": [], '
                                 '"builtin": true, "full_name": null}'])
def test_damaged_folders_give_a_message(run, tmp_path):
    (tmp_path / "run.json").write_text(run)
    (tmp_path / "scan.db").write_text("this is not a database " * 9)
    folder = str(tmp_path)
    for argv in (["search", "--resume", folder], ["export", folder, "-o", folder + "2"], ["diff", folder, folder],
                 ["domain", "a.com", "--resume", folder]):
        assert cli.main(argv) == 2


def test_half_characters_do_not_stop_a_scan(tmp_path):
    store = Store(tmp_path / "scan.db")
    store.add(account(name="a\ud800"))
    assert store.load()["alice", "GitHub"].facts == {"name": "a?"}
    store.close()


def test_screenshots_need_a_proxy_that_the_browser_supports(tmp_path):
    pytest.importorskip("playwright")
    with pytest.raises(BrowserUnavailable):
        asyncio.run(take_screenshots([("a", "https://a.com/")], tmp_path, lambda host: True,
                                     proxies=["socks5://user:pw@127.0.0.1:9"]))


def test_builtin_sites_still_load():
    assert len(load_sites()) >= 80


def test_a_reader_that_leaves_early():
    command = [sys.executable, "-m", "osintpeek", "--lang", "en", "sites", "list", "--depth", "full"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        process.stdout.close()
        errors = process.stderr.read()
        process.wait(30)
    assert errors == b"" and process.returncode == 130
