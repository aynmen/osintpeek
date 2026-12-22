import asyncio
import io
import json
import os
import random
import time

import httpx
import pytest

from osintpeek import cli, cli_domain, domains, providers
from osintpeek.domains import Prober, Subdomain, clean_domain, collect, in_scope, relate, resolve_all
from osintpeek.graph import domain_graph, people_graph
from osintpeek.identity import group_accounts, indicators
from osintpeek.models import Confidence, Result, Status
from osintpeek.names import normalise, separator_variants
from osintpeek.net import HostGate, HttpFetcher
from osintpeek.pictures import picture_hash, same_picture
from osintpeek.report import write_domain_reports
from osintpeek.sites import Site
from osintpeek.store import Store


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.chdir(tmp_path)


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def account(site, username="bob", links=(), **facts):
    return Result(username, site, f"https://{site}/{username}", Status.FOUND,
                  confidence=Confidence.CONFIRMED, score=90, facts=facts,
                  links=[{"site": s, "username": u, "url": "https://x"} for s, u in links])


# Rate limits

def test_a_limited_host_does_not_delay_another():
    def handler(request):
        limited = request.url.host == "slow.test"
        return httpx.Response(429 if limited else 200, headers={"retry-after": "0.4"} if limited else {})

    async def run():
        http = HttpFetcher(transport=httpx.MockTransport(handler), retries=1, concurrency=1,
                           backoff_base=0.01)
        slow, fast = (Site(name=n, url=f"https://{n}.test/{{username}}") for n in ("slow", "fast"))
        waiting = asyncio.create_task(http.fetch(slow, "bob"))
        await asyncio.sleep(0.05)
        start = time.monotonic()
        await http.fetch(fast, "bob")
        took = time.monotonic() - start
        return took, (await waiting).status

    took, status = asyncio.run(run())
    assert took < 0.2 and status == 429


def test_gate_spaces_requests():
    async def run():
        gate, start = HostGate(interval=0.05), time.monotonic()
        for _ in range(3):
            await gate.wait()
        return time.monotonic() - start

    assert asyncio.run(run()) >= 0.095


# Store

def test_store_schedules_retries_and_is_private(tmp_path):
    store = Store(tmp_path / "s" / "scan.db")
    store.add(Result("bob", "A", "https://a", Status.BLOCKED))
    store.add(Result("bob", "B", "https://b", Status.NOT_FOUND))
    assert store.waiting("account") == {("bob", "A")}
    store.close()
    if os.name == "posix":  # on Windows the folder of the user is private already
        assert (tmp_path / "s" / "scan.db").stat().st_mode & 0o077 == 0
        assert (tmp_path / "s").stat().st_mode & 0o077 == 0


def test_old_checkpoints_are_imported(tmp_path):
    old = Result("bob", "A", "https://a", Status.NOT_FOUND)
    (tmp_path / "c.jsonl").write_text(json.dumps(old.to_dict()) + '\n{"username": "bo')
    store = Store(None)
    store.import_jsonl(tmp_path / "c.jsonl")
    assert store.load() == {("bob", "A"): old}
    store.close()


def test_purge_keeps_foreign_files(tmp_path):
    folder = tmp_path / "results" / "x"
    (folder / "photos").mkdir(parents=True)
    for name in ("run.json", "scan.db", "report.html", "my-notes.txt", "photos/A.png"):
        (folder / name).write_text("x")
    (tmp_path / "results" / "other").mkdir()
    assert cli.main(["purge"]) == 0 and (folder / "run.json").exists()  # cannot ask: keeps all
    assert cli.main(["purge", "--yes"]) == 0
    assert [p.name for p in folder.iterdir()] == ["my-notes.txt"]
    assert (tmp_path / "results" / "other").exists()


# Text

def test_normalise_and_variants():
    assert normalise(" مُحَمَّـد \u200f  ٣٤ ") == "محمد 34"
    assert separator_variants("john_doe") == ["john_doe", "john.doe", "john-doe", "johndoe"]
    assert separator_variants("john") == ["john"]


# Pictures and identity

def picture(size, seed=0, quality=90):
    image_module = pytest.importorskip("PIL.Image")
    image = image_module.frombytes("L", (8, 8), random.Random(seed).randbytes(64)).resize((size, size), 3)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality)
    return out.getvalue()


def test_picture_hash_survives_resizing_only():
    a, b, other = picture_hash(picture(400)), picture_hash(picture(120, quality=60)), \
        picture_hash(picture(400, seed=6))
    assert same_picture(a, b) and not same_picture(a, other)
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (100, 100), "gray").save(out, "PNG")
    assert picture_hash(out.getvalue()) is None  # default avatars prove nothing
    assert picture_hash(b"not a picture") is None


def test_indicators_keep_their_sources():
    found = indicators([account("A", links=[("X", "bobby")], email="b@b.co"),
                        account("B", links=[("Y", "Bobby")], email="B@b.co")])
    email, = [i for i in found if i["type"] == "email"]
    assert email["sources"] == ["https://A/bob", "https://B/bob"]
    assert any(i["type"] == "alias" for i in found)


def test_graph_formats():
    results = [account("A", links=[("B", "bob")], name='Bob "R" Ray', website="https://www.bob.dev/x"),
               account("B", links=[("A", "bob")])]
    graph = people_graph(results, group_accounts(results))
    data = json.loads(graph.to_json())
    kinds = {e["type"] for e in data["edges"]}
    assert {"owns", "used_on", "links_to", "mentions"} <= kinds
    ids = {n["id"] for n in data["nodes"]}
    assert "domain:bob.dev" in ids and all({e["source"], e["target"]} <= ids for e in data["edges"])
    assert '\\"R\\"' in graph.to_dot()


# Domains

def test_domain_names_and_scope():
    assert clean_domain("*.Example.COM.") == "example.com"
    assert clean_domain("https://a.example.com/x") == "a.example.com"
    assert clean_domain("bad name") is clean_domain("localhost") is None
    assert in_scope("a.example.com", ["example.com"]) and not in_scope("notexample.com", ["example.com"])


def test_collect_names_every_source_and_reports_failures(monkeypatch):
    async def one(client, domain):
        return ["www.example.com", "*.example.com", "evil.org"]

    async def two(client, domain):
        return ["WWW.example.com"]

    async def broken(client, domain):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(domains, "SOURCES", {"one": one, "two": two, "broken": broken})
    found, counts = asyncio.run(collect(None, "example.com"))
    assert {s.name: s.sources for s in found} == {"example.com": ["one"], "www.example.com": ["one", "two"]}
    assert counts == {"one": 2, "two": 1, "broken": "no connection"}


def ask(monkeypatch, *replies):
    left = list(replies)
    monkeypatch.setattr(providers, "SOURCE_DEADLINE", 5)

    async def query(client, domain):
        reply = await client.get("https://source.test/")
        reply.raise_for_status()
        return reply.json()

    async def run():
        async with client(lambda r: left.pop(0)) as c:
            return await providers.ask(c, "example.com", query)
    return asyncio.run(run()), len(left)


def test_overloaded_source_is_asked_again(monkeypatch):
    busy, good = httpx.Response(502), httpx.Response(200, json=["a.example.com"])
    assert ask(monkeypatch, busy, busy, busy, good) == (["a.example.com"], 0)
    # A refusal is final: no pointless repeats.
    assert ask(monkeypatch, httpx.Response(403), good) == ("HTTP 403", 1)
    assert ask(monkeypatch, httpx.Response(429, headers={"retry-after": "9999"}), good) == ("HTTP 429", 1)
    assert ask(monkeypatch, httpx.Response(200, text="<html>")) == ("unexpected answer", 0)


def dns(records):
    def handler(request):
        name = request.url.params["name"]
        status, answers = records.get(name, records.get("*", (3, [])))
        return httpx.Response(200, json={"Status": status, "Answer": [
            {"type": t, "data": d} for t, d in answers]})
    return handler


def resolve(records, *names):
    subs = [Subdomain(n) for n in names]

    async def run():
        async with client(dns(records)) as c:
            await resolve_all(c, "example.com", subs)
    asyncio.run(run())
    return subs


def test_dangling_cname_is_a_takeover_hint():
    azure, elb, fine = resolve(
        {"a.example.com": (3, [(5, "gone.azurewebsites.net.")]),
         "b.example.com": (3, [(5, "lb-1.eu-west-1.elb.amazonaws.com.")]),
         "c.example.com": (0, [(5, "me.github.io."), (1, "8.8.8.8")])},
        "a.example.com", "b.example.com", "c.example.com")
    assert azure.potential_takeover == "Microsoft Azure"
    assert elb.potential_takeover == fine.potential_takeover == ""
    assert fine.state == "not probed"


def test_wildcard_dns_is_marked():
    sub, = resolve({"*": (0, [(1, "8.8.8.8")])}, "x.example.com")
    assert sub.wildcard


def probe(handler, name="a.example.com", scope=("example.com",), **fields):
    sub = Subdomain(name, addresses=fields.pop("addresses", ["8.8.8.8"]), **fields)

    async def run():
        async with client(handler) as c:
            await Prober(c, list(scope), interval=0).probe(sub)
    asyncio.run(run())
    return sub


def test_probe_states():
    def page(request):
        return httpx.Response(200 if request.url.path == "/" else 404, html="<title>A &amp; B</title>",
                              headers={"server": "nginx"})
    live = probe(page)
    assert (live.state, live.title, live.server, live.status_code) == ("live", "A & B", "nginx", 200)
    assert probe(lambda r: httpx.Response(200, html="<p>same")).state == "soft 404"
    assert probe(lambda r: httpx.Response(200, html="This domain is for sale")).state == "parked"
    assert probe(lambda r: httpx.Response(500)).state == "http error"
    hint = probe(lambda r: httpx.Response(404, text="There isn't a GitHub Pages site here."),
                 cname=["me.github.io"])
    assert hint.potential_takeover == "GitHub Pages"


def test_probe_never_leaves_the_scope():
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://other.org/"})
    probe(handler)
    assert set(hosts) == {"a.example.com"}
    hosts.clear()
    assert probe(handler, scope=["b.example.com"]).state == "out of scope"
    assert probe(handler, addresses=["10.0.0.5"]).state == "internal"
    assert hosts == []


def test_relate_and_domain_graph(tmp_path):
    subs = [Subdomain("john-doe.example.com", addresses=["8.8.8.8"]), Subdomain("www.example.com")]
    relate("example.com", subs, ["john_doe", "example"])
    assert subs[0].related == ["john_doe"] and not subs[1].related
    kinds = {e["type"] for e in json.loads(domain_graph("example.com", subs).to_json())["edges"]}
    assert kinds == {"has_subdomain", "resolves_to", "mentions"}
    subs[0].title = "</script><script>alert(1)</script>"
    write_domain_reports(subs, {"domain": "example.com"}, tmp_path, ["json", "csv", "html", "graph"])
    assert "<script>alert" not in (tmp_path / "report.html").read_text()


def test_domain_command_needs_permission_and_scope(monkeypatch):
    async def never(*args):
        pytest.fail("a request was made")
    monkeypatch.setattr(cli_domain, "scan_domain", never)
    assert cli.main(["domain", "example.com", "--probe"]) == 2
    assert cli.main(["domain", "example.com", "--scope", "other.org"]) == 2
    assert cli.main(["domain", "nonsense"]) == 2
    assert cli.main(["domain", "example.com", "--probe", "--dry-run"]) == 0
