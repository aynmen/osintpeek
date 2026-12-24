"""The widest search, and that the three smaller ones do not notice it. Nothing here uses the network."""

import asyncio
import json
from collections import Counter
from urllib.parse import urlsplit

import pytest

from osintpeek import api, cli_sites, engine, ui_app
from osintpeek.cli_parser import build_parser
from osintpeek.models import Response, Status
from osintpeek.net import FetchError
from osintpeek.sites import (
    DEPTHS,
    FULL,
    WIDEST,
    WIDEST_RULES,
    Site,
    load_sites,
    load_widest,
    select_sites,
    widest_site,
)
from osintpeek.verifier import verify

WIKI = "mediawiki /w/api.php /wiki/$1"


def test_the_other_searches_do_not_see_the_small_servers():
    sites = load_sites()
    assert not any(s.tier == WIDEST for s in sites)
    small = load_widest(sites)
    assert small and all(s.tier == WIDEST for s in small)
    for depth in list(DEPTHS.values())[:3]:
        assert select_sites(sites + small, depth=depth) == select_sites(sites, depth=depth)
        assert select_sites(sites + small, depth=depth, countries=["fr"]) == \
            select_sites(sites, depth=depth, countries=["fr"])
    assert select_sites(sites + small) == select_sites(sites, depth=FULL)
    wide = select_sites(sites + small, depth=WIDEST)
    assert len(wide) == len(select_sites(sites)) + sum(not s.nsfw for s in small)


def test_usual_sites_at_ucoz_take_turns(tmp_path):
    own = tmp_path / "own.json"
    own.write_text(json.dumps([{"name": "Aa", "url": "https://a.ucoz.example/index/8-0-{username}"},
                               {"name": "Bb", "url": "https://b.example/{username}"}]))
    crowded, single = load_sites([own], builtin=False)
    assert crowded.crowded and not single.crowded


def test_no_server_twice():
    sites = load_sites()
    hosts = [urlsplit(s.url).netloc for s in load_widest(sites)]
    assert len(hosts) == len(set(hosts))
    assert not {h.removeprefix("www.") for h in hosts} & {
        urlsplit(s.url).netloc.lower().removeprefix("www.") for s in sites}


@pytest.mark.parametrize("rule", [*WIDEST_RULES, WIKI])
def test_rules(rule):
    site = widest_site(rule, "small.example")
    assert site.name == "small.example" and "{host}" not in site.probe_url + site.url
    name = "janedoe"
    assert site.accepts(name) and site.profile_url(name).startswith("https://small.example/")
    address = site.request_url(name)
    answer = (200, '{"query":{"users":[{"name":"janedoe","missing":""}]}}') if rule == WIKI else (404, "not found")
    gone = verify(site, name, Response(answer[0], address, address, answer[1]))
    assert gone.status is Status.NOT_FOUND


def test_the_command_and_python_use_them(monkeypatch):
    tiny = [Site(name="known", url="https://known.example/{username}")]
    small = [widest_site("mastodon", "small.example")]
    for module in (cli_sites, api):
        monkeypatch.setattr(module, "load_sites", lambda *a, **k: list(tiny))
        monkeypatch.setattr(module, "with_widest", lambda sites: sites + small)
    parser = build_parser()
    pick = lambda *words: [s.name for s in cli_sites.pick_sites(parser.parse_args(["search", "x", *words]))]  # noqa: E731
    assert pick("--depth", "full") == ["known"]
    assert pick("--depth", "widest") == ["known", "small.example"]


def test_the_window_counts_them(monkeypatch, tmp_path):
    monkeypatch.setattr(ui_app, "load_sites", lambda: [Site(name="known", url="https://known.example/{username}")])
    monkeypatch.setattr(ui_app, "load_widest", lambda _: [widest_site("mastodon", "small.example")])
    app = ui_app.App(tmp_path)
    assert app.sites({})["depths"] == {"quick": 1, "normal": 1, "full": 1, "widest": 2}
    assert [s.name for s in app._sites()] == ["known"]  # links are followed as before
    assert json.dumps(app.sites({"q": "small"})["sites"][0]["url"]) == '"https://small.example/@{username}"'


def crowded_scan(monkeypatch, silent=()):
    """Twelve sites on two servers and five of their own: the results and how many were asked at once."""
    monkeypatch.setattr(engine, "CROWDED_PAUSE", 0)
    sites = [widest_site("ucoz", f"s{i}.example") for i in range(12)] + [
        widest_site("mastodon", f"m{i}.example") for i in range(5)]
    where = {s.host: "" if s.host[0] == "m" else "ab"[i % 2] for i, s in enumerate(sites)}
    now, most, asked, results = Counter(), Counter(), Counter(), []

    async def by_server(hosts, look_up):
        assert look_up
        return {a: [h for h in hosts if where[h] == a] for a in "ab"}

    class Fetcher:
        async def fetch(self, site, username):
            server = where[site.host]
            asked[server] += 1
            now[server] += 1
            most[server] = max(most[server], now[server])
            await asyncio.sleep(0.001)
            now[server] -= 1
            if server in silent:
                raise FetchError("timeout")
            return Response(404, site.url, site.url, "")

    monkeypatch.setattr(engine, "by_server", by_server)
    asyncio.run(engine.Scanner(Fetcher()).scan([(s, "janedoe") for s in sites], results.append))
    assert sorted(r.site for r in results) == sorted(s.name for s in sites)
    return results, asked, most


def test_crowded_servers_are_asked_one_by_one(monkeypatch):
    _, asked, most = crowded_scan(monkeypatch)
    assert most["a"] == most["b"] == 1 and most[""] > 1
    assert asked == {"a": 6, "b": 6, "": 5}


def test_a_silent_crowded_server_is_left_alone(monkeypatch):
    results, asked, _ = crowded_scan(monkeypatch, silent="a")
    assert asked == {"a": 2, "b": 6, "": 5}
    assert sum(r.reasons == ["skipped_after_repeated_failures"] for r in results) == 4


def test_by_server_does_not_look_up_behind_a_proxy(monkeypatch):
    async def run():
        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", None)
        return await engine.by_server([f"s{i}.example" for i in range(50)], look_up=False)
    groups = asyncio.run(run())
    assert 1 < len(groups) <= 16 and sum(map(len, groups.values())) == 50


def test_writefreely_takes_capitals():
    assert widest_site("writefreely", "w.example").accepts("Gargron")
