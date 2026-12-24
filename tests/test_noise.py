"""Pages that say nothing about a person stay out of the results, and real ones stay in."""

import asyncio
import json

import pytest

from osintpeek.engine import Scanner
from osintpeek.models import Confidence, Response, Result, Status
from osintpeek.noise import filter_noise, find_noise, is_noise
from osintpeek.sites import Site
from osintpeek.store import Store
from osintpeek.ui_data import scan_data

LONG = "<p>" + "A long page about many things. " * 300 + "</p>"


def judge(text, reasons=("http_200",), confidence=Confidence.REVIEW, url="https://e.test/jane"):
    result = Result("jane", "E", "https://e.test/jane", Status.FOUND if confidence is not Confidence.REVIEW
                    else Status.UNCERTAIN, confidence=confidence, score=40, reasons=list(reasons))
    return filter_noise(result, Response(200, url, "https://e.test/jane", text))


@pytest.mark.parametrize("text, status, why", [
    ("<html><title>e.test</title><p>This domain is for sale. Buy this domain</p>", Status.ERROR, "parked_domain"),
    ("", Status.ERROR, "empty_page"), ("  {} ", Status.ERROR, "empty_page"), ("[]", Status.ERROR, "empty_page"),
    ("<html><body></body></html>", Status.ERROR, "empty_page"),
    ("<title>Log in</title><form><input type='password'></form>", Status.BLOCKED, "login_form"),
    ("<title>Log in - Wiki</title><h1> Log in </h1><p>Your name?</p>", Status.BLOCKED, "login_form"),
    ("<title>تسجيل الدخول</title><input type=password>", Status.BLOCKED, "login_form"),
])
def test_noise(text, status, why):
    result = judge(text)
    assert (result.status, result.confidence, result.reasons[-1]) == (status, None, why) and is_noise(result)


@pytest.mark.parametrize("text, reasons", [
    ("<title>jane</title><h1>jane</h1><p>I like dogs</p>", ["username_on_page"]),
    ("<title>Log in or see jane</title><input type=password>", ["username_on_page"]),
    ("<title>Forum</title><input type=password>" + LONG, []),           # a login box beside a page
    ("<title>Trade</title>" + LONG + "buy this domain", []),            # a long page that mentions it
    ("<title>x</title><meta property='og:title' content='Jane'>", []),  # described for link previews
    ("<html><script src=app.js></script></html>", []),                  # needs a browser, not noise
    ("", ["control_absent"]), ("<title>Log in</title><input type=password>", ["control_absent"]),
    ("", ["present_text"]), ('{"name": "jane"}', []),
])
def test_real_pages_stay(text, reasons):
    assert judge(text, reasons).confidence is Confidence.REVIEW


def test_a_confirmed_account_is_never_filtered():
    assert judge("", confidence=Confidence.CONFIRMED).confidence is Confidence.CONFIRMED


def test_parking_service_and_soft_404():
    assert judge(LONG, url="https://www.hugedomains.com/x").reasons[-1] == "parked_domain"
    assert judge("<h1>Page not found</h1>" + LONG, ["soft_404_heading"]).reasons[-1] == "soft_404_page"
    probable = Result("jane", "E", "", Status.FOUND, confidence=Confidence.PROBABLE, reasons=["soft_404_heading"])
    assert find_noise(probable, Response(200, "https://e.test", "", "<h1>x not found</h1>" + LONG)) == ""


class Web:
    def __init__(self, pages):
        self.pages = pages

    async def fetch(self, site, username):
        text = self.pages[site.name].replace("{u}", username)
        return Response(200, site.profile_url(username), site.profile_url(username), text)


def test_in_a_scan(tmp_path):
    pages = {"Parked": "<title>{u}.example</title><p>{u}: this domain is for sale</p>",
             "Login": "<title>Sign in</title><p>{u}</p><input type=password>",
             "Real": "<title>{u} | Real</title><p>Member {u}</p>"}
    sites = [Site(n, f"https://{n.lower()}.test/{{username}}") for n in pages]
    (tmp_path / "run.json").write_text(json.dumps({"usernames": ["jane"]}))
    found = {}
    with Store(tmp_path / "scan.db") as store:
        def keep(result):
            found[result.site] = result
            store.add(result)
        asyncio.run(Scanner(Web(pages), control=False).scan([(s, "jane") for s in sites], keep))
    assert found["Parked"].status is Status.ERROR and found["Login"].status is Status.BLOCKED
    data = scan_data(tmp_path, True, "1")
    assert [r["site"] for r in data["rows"]] == ["Real"]
    assert {n["name"] for n in data["noise"]} == {"Parked: jane", "Login: jane"} and data["noise"][0]["why"]
