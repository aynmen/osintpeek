"""The chained search, watching a person, evidence, documents, places, summaries and AI programs."""

import asyncio
import io
import json
import threading
import time
import zipfile
from pathlib import Path

import httpx
import pytest

from osintpeek import cli_search, cli_sites, common, i18n, scan
from osintpeek.assistant import Assistant, serve
from osintpeek.breach import check_breaches
from osintpeek.chain import Chain
from osintpeek.changes import compare_accounts
from osintpeek.cli import main
from osintpeek.diagnose import explain
from osintpeek.documents import read_document
from osintpeek.evidence import SUMS, capture, captures, check, remove, seal
from osintpeek.extract import extract_profile, read_count
from osintpeek.identity import group_accounts
from osintpeek.links import LinkResolver
from osintpeek.models import Confidence, Response, Result, Status
from osintpeek.names import decode_list, read_names
from osintpeek.net import HttpFetcher
from osintpeek.overview import by_username, overview
from osintpeek.owner import Finding, Owner
from osintpeek.places import find_place, map_places, place_in_text
from osintpeek.scan import merge
from osintpeek.sites import Site, broken_names, least_recent, note_checked, write_names
from osintpeek.store import Store
from osintpeek.summary import facts_text, list_models, server_address, summarise


@pytest.fixture(autouse=True)
def english(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    i18n.set_language("en")


def account(site="GitHub", name="jane", links=(), status=Status.FOUND, **facts):
    found = status is Status.FOUND
    return Result(name, site, f"https://{site.lower()}.com/{name}", status, score=90 if found else 0,
                  confidence=Confidence.CONFIRMED if found else None, facts=dict(facts),
                  links=[{"site": s, "username": u, "url": f"https://{s.lower()}.com/{u}"} for s, u in links])


# Numbers and activity

@pytest.mark.parametrize("text,number", [
    ("12.3K", "12300"), ("1,234", "1234"), ("4.5", ""), (1234, "1234"), (True, ""), ("1.234.567", "1234567"),
    ("2M", "2000000"), ("x", ""), (0, "0")])
def test_counts_are_read(text, number):
    assert read_count(text) == number


def page(text):
    return extract_profile(Response(200, "https://s.com/jane", "https://s.com/jane", text), "jane").facts


def test_size_and_activity_come_from_the_profile_only():
    assert page(json.dumps({"login": "jane", "followers": 12, "following": True, "last_seen": 1700000000})) == {
        "followers": "12", "last active": "2023-11-14"}
    assert page('<meta property="og:description" content="1,234 Followers, 56 Following, 7.5K Posts - See">') == {
        "followers": "1234", "following": "56", "posts": "7500"}
    assert page('<meta name="description" content="I have 10K followers on TikTok and 3 posts">') == {}


def test_activity_is_listed_by_size_and_is_no_change():
    a, b = account(followers="5"), account("GitLab", followers="70", posts="3")
    assert [x["site"] for x in overview([a, b])["activity"]] == ["GitLab", "GitHub"]
    assert compare_accounts([a], [account(followers="6")]) == ([], 0)


# Changes

def test_new_accounts_and_pictures_are_changes():
    old, new = account(), account()
    old.picture_hash, new.picture_hash = f"{0:032x}", f"{(1 << 128) - 1:032x}"
    changes, _ = compare_accounts([old], [new, account("GitLab")], all_new=True)
    assert [c["change"] for c in changes] == ["picture changed", "new account"]
    assert len(compare_accounts([old], [new, account("GitLab")])[0]) == 1


def test_a_refusal_or_a_missing_detail_is_no_change():
    old = account(bio="hello", links=[("X", "jane")])
    assert merge(old, account(status=Status.BLOCKED)) is old
    again = merge(old, account())
    assert again.facts == {"bio": "hello"} and again.links == old.links
    assert merge(old, account(status=Status.NOT_FOUND)).status is Status.NOT_FOUND


SITES = [Site(name=n, url=f"https://{n.lower()}.com/{{username}}", absent_status=[404])
         for n in ("GitHub", "GitLab")]


def fake_web(monkeypatch, pages):
    """Every address that is not in `pages` answers 404."""
    def answer(request):
        text = pages.get(str(request.url))
        return httpx.Response(404 if text is None else 200, text=text or "nothing", headers={
            "content-type": "text/html"})

    monkeypatch.setattr(common, "http_from", lambda *_: HttpFetcher(
        transport=httpx.MockTransport(answer), backoff_base=0))
    for module in (cli_sites, cli_search, scan):
        monkeypatch.setattr(module, "load_sites", lambda *a, **k: SITES)


def test_watching_a_person_reports_what_changed(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    pages = {"https://github.com/jane": "<title>jane</title> jane"}
    fake_web(monkeypatch, pages)
    told, naps = [], []
    monkeypatch.setattr(cli_search, "notify", lambda *a: told.append(a))

    def sleep(seconds):
        naps.append(seconds)
        if len(naps) == 1:
            del pages["https://github.com/jane"]
            pages["https://gitlab.com/jane"] = "<title>jane</title> jane"
        elif len(naps) == 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli_search.time, "sleep", sleep)
    assert main(["search", "jane", "--watch", "2", "-o", "w", "--no-photos"]) == 0
    assert naps == [7200] * 3 and len(told) == 1  # the third look found nothing new
    assert "account gone" in told[0][1] and "new account" in told[0][1]
    store = Store(Path("w/scan.db"))
    assert sorted(c["change"] for c in store.history()) == ["account gone", "new account"]
    store.close()
    assert len(json.loads(Path("w/report.json").read_text())["meta"]["changes"]) == 2
    assert "Changes" in Path("w/report.html").read_text()


def test_watching_needs_a_folder(capsys):
    assert main(["search", "jane", "--watch", "2"]) == 2
    assert main(["search", "jane", "--recheck"]) == 2


# The chained search

def test_the_chain_follows_only_strong_hints():
    resolver = LinkResolver(SITES)
    chain = Chain([], ["jane@example.com"])
    owner = Owner("jane@example.com", guesses=["jane"], found={"Gravatar": Finding(
        accounts=[{"site": "GitHub", "username": "jdoe", "url": "https://github.com/jdoe"}])})
    names, accounts = chain.learn_owner(owner, resolver)
    assert names == ["jdoe"] and [(s.name, u) for s, u, _ in accounts] == [("GitHub", "jdoe")]
    once = account(name="jdoe", links=[("GitLab", "friend")], email="jane@work.example")
    assert chain.next_names([once]) == []  # one link may be a friend
    assert chain.next_emails([once]) == ["jane@work.example"] and chain.next_emails([once]) == []
    twice = account("GitLab", "jdoe", links=[("GitLab", "jd2"), ("GitHub", "jdoe"), ("GitHub", "jdoe.com")])
    first = account(name="jdoe", links=[("GitHub", "jd2"), ("GitHub", "jdoe.com")])
    assert chain.next_names([first, twice]) == ["jd2"]  # and no domain used as a handle
    assert [s["to"] for s in chain.steps] == ["jdoe", "jane@work.example", "jd2"]


def test_the_part_before_the_at_is_never_searched_as_a_username():
    chain = Chain([], ["jane@example.com"])
    names, accounts = chain.learn_owner(Owner("jane@example.com", guesses=["jane"]), LinkResolver(SITES))
    assert names == accounts == chain.usernames == chain.steps == []
    assert chain.next_emails([account(email="other@example.com")]) == []


def test_a_search_can_start_with_an_address(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    fake_web(monkeypatch, {"https://github.com/jdoe": "<title>jdoe</title> jdoe"})

    async def owner(address, skip, *, proxy=None):
        return Owner(address, found={"Gravatar": Finding(names=["Jane"], accounts=[
            {"site": "GitHub", "username": "jdoe", "url": "https://github.com/jdoe"}])})

    monkeypatch.setattr(scan, "find_owner", owner)
    assert main(["search", "jane@example.com", "-o", "e", "--no-photos"]) == 0
    assert "jane@example.com → jdoe" in capsys.readouterr().out
    meta = json.loads(Path("e/report.json").read_text())["meta"]
    assert meta["trail"][0]["source"] == "Gravatar" and meta["owners"][0]["names"] == ["Jane"]
    assert json.loads(Path("e/run.json").read_text())["emails"] == ["jane@example.com"]
    assert '"leads_to"' in Path("e/graph.json").read_text()
    assert main(["export", "e", "-o", "copy", "--redact"]) == 0
    assert "jane@example.com" not in Path("copy/report.json").read_text()


# Evidence

def make_evidence(folder):
    def answer(request):
        if request.url.host == "gitlab.com":
            return httpx.Response(403)
        return httpx.Response(200, content=b"\x89PNG\r\n\x1a\n1" if "png" in str(request.url) else b"<html>jane",
                              headers={"etag": "e1"})

    first = account()
    first.metadata["avatar"] = "https://pics.example.com/a.png"
    return asyncio.run(capture([first, account("GitLab")], folder / "evidence",
                               transport=httpx.MockTransport(answer)))


def test_evidence_notices_every_kind_of_change(tmp_path):
    folder = make_evidence(tmp_path)
    manifest = json.loads((folder / "manifest.json").read_text())
    entries = {a["site"]: a for a in manifest["accounts"]}
    assert len(entries["GitHub"]["files"]) == 2 and entries["GitHub"]["headers"]["etag"] == "e1"
    assert entries["GitLab"]["files"] == [] and entries["GitLab"]["status"] == 403
    assert check(folder) == [] and captures(tmp_path)[0]["files"] == 2
    before, kept = seal(folder), folder / entries["GitHub"]["files"][0]
    kept.write_bytes(kept.read_bytes() + b"x")
    (folder / "new.txt").write_text("x")
    assert check(folder) == [(entries["GitHub"]["files"][0], "changed"), ("new.txt", "added")]
    kept.unlink()
    assert (entries["GitHub"]["files"][0], "missing") in check(folder)
    lines = (folder / SUMS).read_text()
    (folder / SUMS).write_text(lines + "0" * 64 + "  ../../outside\n")
    assert seal(folder) != before and not any("outside" in f for f, _ in check(folder))


def test_deleting_a_scan_leaves_foreign_files(tmp_path):
    folder = make_evidence(tmp_path)
    remove(tmp_path)
    assert not (tmp_path / "evidence").exists()
    folder = make_evidence(tmp_path)
    (folder / "mine.txt").write_text("x")
    remove(tmp_path)
    assert [p.name for p in folder.iterdir()] == ["mine.txt"]


# Documents

def office(core, name="docProps/core.xml"):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(name, core)
    return data.getvalue()


def test_documents_say_who_wrote_them():
    from pypdf import PdfWriter

    writer, data = PdfWriter(), io.BytesIO()
    writer.add_blank_page(100, 100)
    writer.add_metadata({"/Author": "Jane\x00 Doe", "/CreationDate": "D:20240102030405Z"})
    writer.write(data)
    facts = read_document(data.getvalue())
    assert facts["author"] == "Jane Doe" and facts["created"] == "2024-01-02 03:04"
    word = office('<c xmlns:d="x"><d:creator>Jane</d:creator><d:created>2024-01-02T03:04:05Z</d:created></c>')
    assert read_document(word) == {"author": "Jane", "created": "2024-01-02 03:04"}
    odt = office('<m xmlns:d="x"><d:initial-creator>A</d:initial-creator><d:creator>B</d:creator></m>', "meta.xml")
    assert read_document(odt) == {"author": "A", "last edited by": "B"}


@pytest.mark.parametrize("data", [b"", b"hello", b"%PDF-1.7 broken", b"PK\x03\x04broken", office("<a"),
                                  office("<!DOCTYPE x [<!ENTITY a 'b'>]><x>&a;</x>"), office("x", "other.txt")])
def test_bad_documents_are_refused(data):
    with pytest.raises(ValueError):
        read_document(data)


def test_the_document_command(tmp_path, capsys):
    path = tmp_path / "a.docx"
    path.write_bytes(office('<c xmlns:d="x"><d:creator>Jane</d:creator></c>'))
    assert main(["document", str(path)]) == 0 and "author: Jane" in capsys.readouterr().out
    assert main(["document", str(tmp_path / "none.pdf")]) == 2
    assert main(["document", "http://127.0.0.1/a.pdf"]) == 2


# Places

@pytest.mark.parametrize("text,place", [
    ("Riyadh, Saudi Arabia", "Riyadh"), ("الرياض", "Riyadh"), ("جدة، السعودية", "Jeddah"), ("Berlin 🇩🇪", "Berlin"),
    ("Paris, Texas", "Paris"), ("Georgia", "Georgia"), ("London, UK", "London"), ("🇸🇦", "Saudi Arabia"),
    ("Earth", None), ("on the road", None), ("", None), ("London, Ontario, Canada", "London")])
def test_places_are_recognised_but_not_guessed(text, place):
    found = find_place(text)
    assert (found and found.names[0]) == place


@pytest.mark.parametrize("text,place,country", [
    ("Lillehammer", "Lillehammer", "NO"), ("Brno", "Brno", "CZ"), ("خان يونس", "Khān Yūnis", "PS"),
    ("غزة", "Gaza City", "PS"), ("NO", "Norway", "NO"), ("CA", None, None), ("Paris, TX", "Paris", "US"),
    ("Paris, Texas", "Paris", "US"), ("Berlin, DE", "Berlin", "DE"), ("London, Ontario", "London", "CA"),
    ("London, ON", "London", "CA"), ("Toronto, CA", "Toronto", "CA"),
    ("Cambridge, MA", "Cambridge", "US"),
    ("Cambridge", "Cambridge", "GB"), ("asia", None, None),
    ("https://api.chess.com/pub/country/FR", "France", "FR"),
    ("Home", None, None), ("102", None, None), ("Internet", None, None), ("Portland, OR", "Portland", "US")])
def test_smaller_cities_and_codes(text, place, country):
    found = find_place(text)
    assert (found and found.names[0], found and found.country) == (place, country)


@pytest.mark.parametrize("text,place", [
    ("Dev. 📍 Cairo, Egypt | coffee", "Cairo"), ("Designer based in Berlin and happy", "Berlin"),
    ("Berlin-based artist", "Berlin"),
    ("Photographer from Beirut", "Beirut"), ("مصور من غزة", "Gaza City"), ("اعيش بغزة", "Gaza City"),
    ("مهندس مقيم في الرياض", "Riyadh"),
    ("I live in Lillehammer", "Lillehammer"), ("Paris is nice", None), ("news from people", None),
    ("كاتب من أجل الحياة", None),
    ("Quotes from Nobody", None), ("واحد من الناس", None), ("Free Palestine 🇵🇸", None), ("", None)])
def test_a_place_in_a_description(text, place):
    found = place_in_text(text)
    assert (found and found[0].names[0]) == place


def test_the_map_reads_descriptions_and_drops_numbers():
    found = map_places([account(bio="Dev 📍 Cairo"), account("B", location="102"),
                        account("C", location="FR", bio="from Rome")])
    assert [(p["country"], p["accounts"][0]["text"]) for p in found["places"]] == [
        ("EG", "📍 Cairo"), ("FR", "FR")]
    assert found["unknown"] == []


def test_the_map_says_who_is_at_a_place():
    one = account(location="Cairo", bio="Writes code")
    one.facts["name"] = "Jane Doe"
    people = map_places([one, account("B", location="Cairo")])["places"][0]["accounts"]
    assert [(a["name"], a["bio"]) for a in people] == [("Jane Doe", "Writes code"), ("", "")]


def test_the_map_groups_accounts_and_uses_the_language():
    results = [account(location="Paris"), account("GitLab", location="Paris, France"),
               account("X", location="Mars")]
    i18n.set_language("ar")
    found = map_places(results)
    assert [(p["name"], len(p["accounts"])) for p in found["places"]] == [("باريس", 2)]
    assert [a["text"] for a in found["unknown"]] == ["Mars"]


# Summary by a local model

@pytest.mark.parametrize("address", ["http://example.com", "http://127.0.0.1.example.com", "http://10.0.0.1:1",
                                     "http://a@127.0.0.1", "ftp://127.0.0.1", "http://127.0.0.1/x", "http://["])
def test_a_model_elsewhere_is_refused(address):
    with pytest.raises(ValueError):
        server_address(address)


def test_the_summary_sends_facts_and_hides_the_reasoning():
    asked = []

    def answer(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]})
        asked.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "<think>x</think> Fine."}}]})

    web = httpx.MockTransport(answer)
    facts = facts_text([account(bio="line\nbreak END", email="j@example.com")], [], ["jane"])
    assert "line break" in facts and list_models("localhost:1", web) == ["a", "b"]
    assert summarise(facts, "a", "localhost:1/v1", web) == "Fine."
    assert facts in asked[0]["messages"][1]["content"] and "English" in asked[0]["messages"][0]["content"]
    with pytest.raises(ValueError, match="No model answers"):
        list_models("localhost:1", httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "http://x"})))
    with pytest.raises(ValueError, match="not installed"):
        summarise("x", "gone", "localhost:1", httpx.MockTransport(lambda r: httpx.Response(404)))


# Leaks

def test_leaks_of_the_own_address(capsys, monkeypatch):
    key = "0" * 32

    def ask(status, data=None):
        return check_breaches("me@example.com", key, transport=httpx.MockTransport(
            lambda r: httpx.Response(status, json=data)))

    found = ask(200, [{"Name": "A", "BreachDate": "2013-01-01", "DataClasses": ["Passwords"]},
                      {"Title": "B", "BreachDate": "2020-01-01", "Description": "<a href=x>B</a> &amp; co"}])
    assert [b["name"] for b in found] == ["B", "A"] and found[0]["about"] == "B & co"
    assert ask(404) == []
    for status in (401, 429, 500):
        with pytest.raises(ValueError):
            ask(status, {})
    monkeypatch.delenv("HIBP_API_KEY", raising=False)
    assert main(["breach", "me@example.com"]) == 2 and "--mine" in capsys.readouterr().err
    monkeypatch.setattr("osintpeek.breach._free", lambda address, options: [
        {"name": "A", "date": "", "data": []}])
    assert main(["breach", "me@example.com", "--mine"]) == 0 and "A" in capsys.readouterr().out


def test_leaks_without_a_key():
    def ask(exposed, leakcheck):
        def serve(request):
            if request.url.path == "/v1/breaches":
                return httpx.Response(200, json={"exposedBreaches": [
                    {"breachID": "Canva", "breachedDate": "2019-05-24T00:00:00+00:00", "domain": "canva.com",
                     "exposedData": ["Passwords"], "exposureDescription": "x", "verified": True}]})
            return exposed if "xposedornot" in request.url.host else leakcheck
        return check_breaches("me@example.com", "", transport=httpx.MockTransport(serve))

    none = httpx.Response(200, json={"success": False, "error": "Not found"})
    found = ask(httpx.Response(200, json={"breaches": [["Canva", "Old"]]}), httpx.Response(200, json={
        "success": True, "sources": [{"name": "Canva.com", "date": "2019-06"},
                                     {"name": "Canva-2024", "date": "2024-01"},
                                     {"name": "Old.com", "date": "2011-01"}]}))
    assert [(b["name"], b["date"], b["data"]) for b in found] == [
        ("Canva-2024", "2024-01", []), ("Canva", "2019-05-24", ["Passwords"]), ("Old", "", [])]
    assert ask(httpx.Response(404), none) == [] and ask(httpx.Response(500), none) == []
    with pytest.raises(ValueError):
        ask(httpx.Response(500), httpx.Response(429))


# Looking after the site list

def test_a_site_is_explained():
    def answer(request):
        return httpx.Response(200 if request.url.path in ("/jane", "/bob") else 404, text=request.url.path)

    def run(site, name=""):
        http = HttpFetcher(transport=httpx.MockTransport(answer), backoff_base=0)
        return asyncio.run(explain(site, http, name))

    good = Site(name="A", url="https://a.com/{username}", known=["gone", "jane"])
    found = run(good, "nobody")
    assert found["verdict"] == "fine" and found["own"].status is Status.NOT_FOUND
    assert run(Site(name="A", url="https://a.com/{username}", known=["gone"]))["verdict"] == "lost"
    assert run(Site(name="A", url="https://a.com/{username}"))["verdict"] == "unknown"


def check_sites(monkeypatch, sites, answer, *more):
    for module in (cli_sites, cli_search, scan):
        monkeypatch.setattr(module, "load_sites", lambda *a, **k: sites)
    monkeypatch.setattr(common, "http_from", lambda *_: HttpFetcher(
        transport=httpx.MockTransport(answer), backoff_base=0, retries=0))
    return main(["sites", "check", "--prune", *more])


def test_a_lost_connection_does_not_empty_the_list(monkeypatch, capsys):
    def offline(request):
        raise httpx.ConnectError("[Errno -2] Name or service not known")

    sites = [Site(name=f"S{i}", url=f"https://s{i}.com/{{username}}", known=["jane"]) for i in range(12)]
    before = broken_names()
    assert check_sites(monkeypatch, sites, offline) == 1
    assert broken_names() == before and not before & {s.name for s in sites}


def test_sites_that_work_again_come_back(monkeypatch, capsys):
    from osintpeek.sites import broken_file

    sites = [Site(name=n, url=f"https://{n.lower()}.com/{{username}}", known=["jane"]) for n in "ABCD"]
    sites[0].disabled = sites[1].disabled = True
    packaged = broken_names()
    write_names(broken_file(), {"A", "B"})

    def answer(request):
        fine = request.url.host != "b.com" and request.url.path == "/jane"
        return httpx.Response(200 if fine else 404, text=request.url.path)

    assert check_sites(monkeypatch, sites, answer, "--rotate", "4") == 0
    assert broken_names() == packaged | {"B"}
    note_checked(["A", "B", "C"])
    assert least_recent(sites)[0].name == "D"


# AI programs

def talk(results, *messages):
    out = []
    asyncio.run(asyncio.wait_for(serve(results, [json.dumps(m) if isinstance(m, dict) else m for m in messages],
                                       out.append), 10))
    return [json.loads(line) for line in out]


def call(number, name, **arguments):
    return {"jsonrpc": "2.0", "id": number, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}}


def test_ai_programs_get_answers_to_everything(tmp_path):
    hello = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "9"}}
    answers = talk(tmp_path, hello,
                   {"jsonrpc": "2.0", "method": "notifications/initialized"},
                   {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, "{bad", "[]",
                   {"jsonrpc": "2.0", "id": 3, "method": "nothing"}, {"jsonrpc": "2.0", "id": 4, "method": "ping"})
    assert answers[0]["result"]["protocolVersion"] == "2025-06-18"
    assert {t["name"] for t in answers[1]["result"]["tools"]} == {
        n for n in dir(Assistant) if not n.startswith("_")}
    assert [a.get("error", {}).get("code") for a in answers[2:]] == [-32700, -32600, -32601, None]


def test_a_failing_tool_answers_too(tmp_path):
    calls = [call(1, "read_profile", url="http://127.0.0.1/"), call(2, "read_profile"), call(3, "none"),
             call(4, "list_saved_scans", extra=1)]

    async def run():
        # The input stays open until every answer is there, as a real program keeps it.
        out, done = [], threading.Event()

        def lines():
            yield from map(json.dumps, calls)
            done.wait(10)

        def write(text):
            out.append(json.loads(text))
            if len(out) == len(calls):
                done.set()

        await serve(tmp_path, lines(), write)
        return {a["id"]: a for a in out}

    answers = asyncio.run(run())
    assert all(answers[n]["result"]["isError"] for n in (1, 2, 4)) and answers[3]["error"]["code"] == -32602


def test_ai_programs_read_saved_scans_only_there(tmp_path):
    folder = tmp_path / "results" / "one"
    folder.mkdir(parents=True)
    (folder / "run.json").write_text('{"usernames": ["jane"]}')
    (folder / "report.json").write_text(json.dumps({"meta": {}, "results": [account().to_dict()]}))
    (tmp_path / "report.json").write_text("{}")

    async def run():
        out = []
        assistant = Assistant(tmp_path / "results")
        out.append(await assistant.list_saved_scans({}, None))
        out.append(await assistant.read_saved_scan({"folder": "one"}, None))
        for bad in ("..", "../results", ".", "two"):
            with pytest.raises(ValueError):
                await assistant.read_saved_scan({"folder": bad}, None)
        return out

    scans, scan = asyncio.run(run())
    assert scans["scans"] == [{"folder": "one", "target": "jane"}] and scan["accounts"][0]["site"] == "GitHub"


# A list of usernames

def test_a_list_is_read_whatever_wrote_it():
    text = "\ufeffjane\r\n@Bob, carol;dave\n# note\nJANE\n-x\nhttps://a.com/b\n" + "y" * 101 + "\nعلي، سارة"
    for data in (text.encode("utf-8"), text.encode("utf-16")):
        names, bad = read_names(decode_list(data))
        assert names == ["jane", "Bob", "carol", "dave", "علي", "سارة"] and len(bad) == 3
    assert read_names(decode_list("علي\njane".encode("cp1256")))[0] == ["علي", "jane"]
    assert read_names("") == ([], [])


def test_every_name_of_a_list_gets_an_answer(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    fake_web(monkeypatch, {"https://github.com/jane": "<title>jane</title> jane"})
    Path("names.txt").write_text("jane\nnobody\n-bad\n")
    assert main(["search", "-f", "names.txt", "-o", "l", "--no-photos"]) == 0
    out = capsys.readouterr().out
    assert "cannot be usernames: -bad" in out and "Username by username" in out
    page = Path("l/report.html").read_text()
    assert "Usernames with confirmed accounts: 1 of 2" in page and "nothing found" in page


def test_refusals_are_counted_for_each_name():
    rows = by_username(["bob", "jane"], [account(), account("X", status=Status.BLOCKED),
                                         account("Y", "bob", status=Status.NOT_FOUND)])
    assert [(r["username"], r["confirmed"], r["refused"]) for r in rows] == [("jane", 1, 1), ("bob", 0, 0)]


def test_large_lists_are_compared_quickly():
    results = [account(f"S{i % 30}", f"user{i // 30}", bio=f"I like walking and thing {i % 7}")
               for i in range(3000)]
    for r in results:
        r.facts["name"] = f"Jane {r.username}"
    started = time.monotonic()
    groups = group_accounts(results)
    assert len(groups) == 100 and time.monotonic() - started < 15
