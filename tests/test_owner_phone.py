import asyncio

import httpx
import pytest

from osintpeek.owner import find_owner, guesses
from osintpeek.people import search_links
from osintpeek.phone import read_number
from osintpeek.sites import Site, select_sites


def serve(request: httpx.Request) -> httpx.Response:
    url = request.url
    if url.host == "api.gravatar.com":
        assert "jane" not in str(url)  # only the hash is sent
        return httpx.Response(200, json={
            "display_name": "Jane Doe", "profile_url": "https://gravatar.com/jane", "avatar_url": "https://g.com/a",
            "location": "Oslo", "company": None, "verified_accounts": [
                {"service_label": "X", "url": "https://x.com/janed", "is_hidden": False},
                {"service_label": "Hidden", "url": "https://h.com/janed", "is_hidden": True}]})
    if url.host == "keyserver.ubuntu.com":
        return httpx.Response(200, text="info:1:1\npub:AA:1:4096:1::\nuid:Jane D. (work) <jane.doe@a.org>:1::\n"
                                        "uid:Other <x@a.org>:1::\nuid:broken\n")
    if url.path == "/search/users":
        return httpx.Response(200, json={"items": [{"login": "near"}, {"login": "jd"}]})
    if url.path.startswith("/users/"):
        mail = "Jane.Doe@a.org" if url.path.endswith("jd") else "other@a.org"
        return httpx.Response(200, json={"login": url.path[7:], "email": mail, "name": None})
    if url.host == "pub.orcid.org":
        return httpx.Response(200, json={})
    if url.path != "/search/commits":
        return httpx.Response(404)
    return httpx.Response(200, json={"items": [
        {"commit": {"author": {"email": "zz@a.org", "name": "No"}}, "author": {"login": "no"}},
        {"commit": {"author": {"email": "jane.doe@a.org", "name": "jane doe"}}, "author": None}]})


def test_owner_of_an_address():
    owner = asyncio.run(find_owner("jane.doe@a.org", transport=httpx.MockTransport(serve)))
    found = owner.found
    assert found["Gravatar"].names == ["Jane Doe"] and found["Gravatar"].facts == {"location": "Oslo"}
    assert [a["username"] for a in found["Gravatar"].accounts] == ["jane", "janed"]
    assert found["PGP keys"].names == ["Jane D."]
    assert [a["username"] for a in found["GitHub e-mail"].accounts] == ["jd"]
    assert found["GitHub e-mail"].names == ["jane doe"]
    assert owner.guesses[0] == "jane.doe" and "janedoe" in owner.guesses and not owner.failed


def test_owner_unknown_or_unreachable():
    owner = asyncio.run(find_owner("jane@a.org", {"PGP keys"}, transport=httpx.MockTransport(
        lambda r: httpx.Response(404 if "gravatar" in r.url.host else 403))))
    assert not owner.found and set(owner.failed.values()) == {"HTTP 403"} and "PGP keys" not in owner.failed
    assert guesses("info@a.org") == guesses("12345@a.org") == []
    assert guesses("jane+shop@a.org") == ["jane"]


def test_phone_numbers():
    number = read_number("00966 50 123 4567")
    assert number["valid"] and number["forms"][0] == "+966501234567"
    assert number["facts"]["country"] == "Saudi Arabia" and number["facts"]["type"] == "mobile"
    assert read_number("0501234567", "sa")["forms"] == number["forms"]
    for text in ("0501234567", "hello", "", "+"):
        with pytest.raises(ValueError):
            read_number(text)


def test_search_links_are_complete_addresses():
    topics = search_links(['a "b" & c', "x"])
    urls = [u for links in topics.values() for u in links.values()]
    assert len(topics) >= 5 and all(u.startswith("https://") and " " not in u and "%26" in u for u in urls)


def test_leaving_countries_out():
    lands = {"a": ["ru"], "b": ["fr"], "c": []}
    sites = [Site(n, "https://a.com/{username}", countries=c) for n, c in lands.items()]
    names = lambda *codes: [s.name for s in select_sites(sites, countries=codes)]  # noqa: E731
    assert names("!RU") == ["b", "c"] and names("fr", "!ru") == ["b"] and names("ru") == ["a"]
