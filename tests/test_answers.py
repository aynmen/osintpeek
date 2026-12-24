"""The answers of common forum software, in the languages in which the forums give them."""

import json
from importlib import resources

import pytest

from osintpeek import sites
from osintpeek.models import Response, Status
from osintpeek.sites import Site, understand
from osintpeek.verifier import is_challenge, verify

ANSWERS = json.loads(resources.files("osintpeek").joinpath("data/answers.json").read_text("utf-8"))


def judge(site, body, name="jane", status=200):
    url = site.request_url(name)
    return verify(site, name, Response(status, url, url, body)).status


def forum(path, **more):
    site = Site(name="F", url="https://f.example/" + path, **more)
    understand(site, ANSWERS, {})
    return site


def test_a_marker_can_name_the_user():
    site = Site(name="M", url="https://m.example/x?query={username}", present_text=['"id":"{username}"'])
    assert judge(site, '[{"uid":"1","id":"Jane","text":"Jane"}]') is Status.FOUND
    assert judge(site, "[]") is Status.NOT_FOUND
    assert judge(site, '[{"uid":"2","id":"janet","text":"janet"}]') is Status.NOT_FOUND
    assert judge(site, "<html>Welcome</html>") is not Status.NOT_FOUND


def test_a_marker_can_name_a_user_with_other_letters():
    site = Site(name="M", url="https://m.example/x?query={username}", present_text=['"id":"{username}"'])
    assert judge(site, json.dumps([{"id": "жанна"}]).replace(": ", ":"), "жанна") is Status.FOUND
    assert judge(site, '[{"id":"жанна"}]', "жанна") is Status.FOUND


@pytest.mark.parametrize("text", next(a for a in ANSWERS if a["software"] == "phpBB")["absent_text"])
def test_phpbb_without_results(text):
    site = forum("search.php?author={username}", present_text=["postprofile"], absent_text=["Other words"])
    page = f'<html><div id="message">{text}</div></html>'
    assert judge(site, page) is Status.NOT_FOUND
    assert judge(site, '<html><dl class="postprofile">jane</dl></html>') is Status.FOUND


def test_phpbb_that_refuses_to_search():
    site = forum("search.php?author={username}", present_text=["postprofile"])
    page = "<html>Du bist leider nicht berechtigt, die Suche zu verwenden.</html>"
    assert judge(site, page) is Status.BLOCKED


def test_software_whose_marker_is_on_every_page():
    site = forum("index.php?action=profile;user={username}", present_text=["Simple Machines"])
    end = "<footer>Simple Machines</footer></html>"
    assert judge(site, "<html><title>jane</title>" + end) is Status.FOUND
    assert judge(site, "<html>Пользователя не существует." + end) is Status.NOT_FOUND


def test_xenforo_in_any_language():
    site = forum("members/?username={username}")
    assert judge(site, '<html data-template="member_view"><title>jane</title></html>') is Status.FOUND
    assert judge(site, '<html data-template="member_notable"></html>') is Status.NOT_FOUND


@pytest.mark.parametrize("move, now", [
    ("www", "https://www.f.example"), ("http", "http://f.example"), ("http-www", "http://www.f.example")])
def test_moved_sites(move, now):
    site = Site(name="F", url="https://f.example/u/{username}", probe_url="https://f.example/api/{username}")
    understand(site, [], {"F": move})
    assert (site.url, site.probe_url) == (now + "/u/{username}", now + "/api/{username}")


def test_only_downloaded_rules_are_changed(tmp_path):
    own = tmp_path / "own.json"
    rule = {"name": "Mine", "url": "https://mine.example/search.php?author={username}", "present_text": "x"}
    own.write_text(json.dumps([rule]))
    site = sites.load_sites([own])[0]
    assert site.name == "Mine" and site.absent_text == []


@pytest.mark.parametrize("page", [
    "<title>Making sure you&#39;re not a bot!</title>", "<title>Validating browser…</title>",
    '<html data-template="public:andy_human_verification">'])
def test_pages_that_ask_for_a_human(page):
    assert is_challenge(Response(200, "https://f.example", "https://f.example", page))
