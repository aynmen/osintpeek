"""Leads from bios: what is read, what is left alone, and what is followed by itself."""

import asyncio
import json

import pytest

from osintpeek.engine import Scanner
from osintpeek.links import LinkResolver
from osintpeek.models import Confidence, Response, Result, Status
from osintpeek.pivots import all_leads, handles, leads_of, phrases, stated_links
from osintpeek.privacy import redact_data
from osintpeek.scan import Plan, linked_jobs, merge
from osintpeek.sites import QUICK, Site, load_sites

BIO = ("Marine biologist studying cuttlefish camouflage. ig: jane.dives | Telegram @janesea "
       "with @bob_r · blog at janedives.org/about, mail jane@example.org, https://wa.me/966501234567")


def account(site="A", name="jane", bio=BIO, **more):
    return Result(name, site, f"https://{site.lower()}.test/{name}", Status.FOUND, confidence=Confidence.CONFIRMED,
                  score=90, facts={"bio": bio} if bio else {}, **more)


def test_reading_a_bio():
    assert set(stated_links(BIO)) == {
        "https://www.instagram.com/jane.dives", "https://t.me/janesea", "https://janedives.org/about"}
    assert handles(BIO) == ["janesea", "bob_r"]
    assert phrases(BIO)[0] == "Marine biologist studying cuttlefish camouflage"


@pytest.mark.parametrize("text", [
    "I love github stars", "ex: foo", "mail me at jane@example.com", "10x: better", "Ratio 3:4", "v1.2.3", "",
    "e.g. this", "in 2024 with"])
def test_ordinary_words_are_no_leads(text):
    assert stated_links(text) == [] and handles(text) == []


@pytest.mark.parametrize("text", [
    "Follow me for more", "Official account", "Life is good", "Hello and welcome to my page", "2019 2020 2021"])
def test_stock_phrases_are_not_distinctive(text):
    assert phrases(text) == []


def test_an_address_behind_a_platform_is_no_handle():
    assert stated_links("twitter: https://twitter.com/jane") == ["https://twitter.com/jane"]
    assert stated_links("x: http://a.org") == ["http://a.org"]
    assert phrases("Marine biologist studying cuttlefish with @bob") == ["Marine biologist studying cuttlefish"]


def test_arabic():
    assert stated_links("انستقرام: jane_x") == ["https://www.instagram.com/jane_x"]
    assert phrases("باحثة في تاريخ العمارة الأندلسية") == ["باحثة في تاريخ العمارة الأندلسية"]


def test_leads():
    leads = leads_of(account(links=[{"site": "X", "username": "bob_r", "url": "https://x.com/bob_r"}],
                             pages=["https://janedives.org/about/", "https://shop.test/j"]))
    kinds = [(x["kind"], x["value"]) for x in leads]
    assert ("account", "bob_r") in kinds and ("username", "bob_r") not in kinds
    assert ("username", "janesea") in kinds and ("link", "https://shop.test/j") in kinds
    assert len([v for k, v in kinds if k == "link" and "janedives.org" in v]) == 1
    assert not any("wa.me" in v or "jane@example.org" in v for _, v in kinds)
    same = account(bio="", links=[{"site": "X", "username": "Jane", "url": "https://x.com/Jane"}],
                   pages=["http://a.test", "https://www.a.test/"])
    assert [x["value"] for x in leads_of(same)] == ["http://a.test"]  # nothing new, and one page twice
    assert all_leads([account(reasons=["name_search"])]) == []        # namesakes are not one person
    shared = all_leads([account("A"), account("B"), account("C", bio="@zed rules")])
    assert shared[0]["sources"] == ["A: jane", "B: jane"]
    assert next(x for x in shared if x["value"] == "zed")["sources"] == ["C: jane"]


def test_the_sites_own_description_is_no_bio():
    page = account(bio="", metadata={"description": "See photos by @someone"})
    assert leads_of(page) == []
    page.reasons = ["name_search"]
    assert [x["value"] for x in leads_of(page)] == ["someone"]


def test_saved_scans_without_leads_look_as_before():
    plain = account().to_dict()
    assert "pages" not in plain and Result.from_dict(plain).pages == []
    full = account(pages=["https://a.test"])
    assert Result.from_dict(full.to_dict()) == full
    assert "pages" not in redact_data(full.to_dict())
    assert merge(full, account()).pages == ["https://a.test"]


def test_a_handle_is_followed_by_itself_only_if_two_profiles_name_it():
    plan = Plan(["jane"], None, [Site("Q", "https://q.test/{username}", tier=QUICK)], [], True)

    def names(*results):
        return [u for _, u in linked_jobs({(r.username, r.site): r for r in results}, plan)]

    assert names(account("A", bio="with @bob_r"), account("B", bio="nothing here")) == []
    assert names(account("A", bio="with @bob_r"), account("B", bio="and @Bob_R")) == ["bob_r"]


def test_the_scanner_reads_stated_accounts():
    profile = json.dumps({"login": "jane", "bio": "ig: jane.dives, see janedives.org"})

    class Web:
        async def fetch(self, site, username):
            url = site.profile_url(username)
            return Response(200 if username == "jane" else 404, url, url, profile if username == "jane" else "")

    sites = [s for s in load_sites() if s.tier == QUICK and not s.nsfw]
    found = []
    asyncio.run(Scanner(Web(), resolver=LinkResolver(sites)).scan(
        [(Site("E", "https://e.test/{username}"), "jane")], found.append))
    assert [(x["site"], x["username"]) for x in found[0].links] == [("Instagram", "jane.dives")]
    assert found[0].pages == ["https://janedives.org"]
