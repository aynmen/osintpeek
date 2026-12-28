"""The search for copies of the pictures of confirmed accounts. Nothing here uses the network."""

import asyncio
import html
import io
import json
import random

import httpx
import pytest

from osintpeek import photos
from osintpeek import picture_search as ps
from osintpeek.links import LinkResolver
from osintpeek.models import Confidence, Result, Status
from osintpeek.sites import Site
from osintpeek.ui_app import App
from osintpeek.ui_command import BadRequest
from osintpeek.ui_data import account_key

Image = pytest.importorskip("PIL.Image")


def _picture(seed, size=(320, 320), quality=90):
    """Coarse random areas: like a photo, and different for each seed."""
    rnd = random.Random(seed)
    small = Image.new("RGB", (8, 8))
    small.putdata([tuple(rnd.randrange(256) for _ in range(3)) for _ in range(64)])
    out = io.BytesIO()
    small.resize(size, Image.BICUBIC).save(out, "JPEG", quality=quality)
    return out.getvalue()


def _framed(data):
    """The picture as the middle of a wide one."""
    wide, out = Image.new("RGB", (640, 320), "white"), io.BytesIO()
    wide.paste(Image.open(io.BytesIO(data)), (160, 0))
    wide.save(out, "JPEG")
    return out.getvalue()


def _answer(*sites):
    return "<div data-state='" + html.escape(json.dumps({"cbirSites": {"sites": [
        {"url": url, "title": "A  page", "thumb": {"url": thumb}} for url, thumb in sites]}})) + "'>"


def _found(site="GitHub", name="jane", url="https://github.com/jane", **more):
    return Result(name, site, url, Status.FOUND, confidence=more.pop("confidence", Confidence.CONFIRMED), **more)


async def _any_host(_request):
    """The names in these tests do not exist, so they are not looked up."""


RESOLVER = LinkResolver([Site(name="GitHub", url="https://github.com/{username}")])


def test_only_copies_of_the_same_picture_stay(monkeypatch):
    monkeypatch.setattr("osintpeek.photos._only_public_hosts", _any_host)
    mine = _picture(1)
    pictures = {"/same": _picture(1, (90, 90), 60), "/other": _picture(2), "/framed": _framed(mine)}
    answer = _answer(
        ("https://blog.example/a?utm_source=x&id=1", "//thumbs.example.com/same"),
        ("https://blog.example/face", "//thumbs.example.com/other"),
        ("https://github.com/Janet", "//thumbs.example.com/framed"),
        ("javascript:alert(1)", "//thumbs.example.com/same"))

    async def engine(data, proxies):
        assert ps.is_copy(ps.hashes(data), ps.hashes(mine))
        return answer

    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=pictures[r.url.path]))
    found = asyncio.run(ps.find_copies(mine, RESOLVER, engine=engine, transport=transport))
    assert found["compared"] == 3
    assert [c["url"] for c in found["copies"]] == ["https://github.com/Janet", "https://blog.example/a?id=1"]
    assert found["copies"][0]["account"] == {"username": "Janet", "site": "GitHub", "url": "https://github.com/Janet"}


def test_an_empty_answer_is_asked_for_again_and_a_broken_one_is_told():
    asked = []

    async def engine(*_):
        asked.append(1)
        return "<div class=cbir>" if engine.works else "nothing"

    engine.works = True
    assert asyncio.run(ps.find_copies(_picture(1), RESOLVER, engine=engine)) == {"copies": [], "compared": 0}
    assert len(asked) == 2
    engine.works = False
    with pytest.raises(ValueError):
        asyncio.run(ps.find_copies(_picture(1), RESOLVER, engine=engine))


def test_a_failed_question_is_asked_once_more():
    asked = []

    async def engine(*_):
        asked.append(1)
        if len(asked) == 1:
            raise ValueError("no answer")
        return "<div class=cbir>"

    assert asyncio.run(ps.find_copies(_picture(1), RESOLVER, engine=engine))["copies"] == []
    assert len(asked) == 2


def test_one_page_on_several_hosts():
    assert ps._page_name("https://br.pinterest.com/pin/1/") == ps._page_name("https://www.pinterest.com/pin/1")
    assert ps._page_name("https://ab.example/x") != ps._page_name("https://cd.example/x")
    assert ps._page_name("https://jane.blogspot.com/") != ps._page_name("https://june.blogspot.com/")


def test_accounts_that_are_gone_are_only_pages():
    copies = [{"account": {"site": "GitHub", "username": n}} for n in ("here", "gone")] + [{"account": None}]

    async def check(site, name):
        return _found(name=name) if name == "here" else Result(name, site, "", Status.NOT_FOUND)

    asyncio.run(ps.check_accounts(copies, check))
    assert copies[0]["account"]["level"] == "confirmed" and copies[1]["account"] is None


def test_plain_pictures_are_not_sent():
    out = io.BytesIO()
    letter = Image.new("RGB", (200, 200), "grey")
    letter.paste("white", (90, 50, 110, 150))  # as sites draw for an account without a picture
    letter.save(out, "JPEG")

    async def engine(*_):
        raise AssertionError("sent")

    assert asyncio.run(ps.find_copies(out.getvalue(), RESOLVER, engine=engine))["copies"] == []


def test_only_confirmed_accounts():
    assert ps.usable(_found())
    assert not ps.usable(_found(confidence=Confidence.PROBABLE))
    assert not ps.usable(_found(reasons=["name_search"]))
    assert ps.shows_posts(_found("Instagram", url="https://www.instagram.com/jane/"))
    assert not ps.shows_posts(_found())


def test_pictures_of_public_posts(monkeypatch):
    monkeypatch.setattr("osintpeek.photos._only_public_hosts", _any_host)
    posts = [{"url": "https://mastodon.social/@jane/1", "media_attachments": [
                 {"type": "image", "url": "https://files.example.com/1.jpg"}, {"type": "video", "url": "x"}]},
             {"url": "https://mastodon.social/@jane/2", "sensitive": True, "media_attachments": [
                 {"type": "image", "url": "https://files.example.com/2.jpg"}]}]

    def reply(request):
        if request.url.path.endswith("/lookup"):
            return httpx.Response(200, json={"id": "7"})
        if request.url.path.endswith("/statuses"):
            return httpx.Response(200, json=posts)
        return httpx.Response(200, content=_picture(3))

    account = _found("Mastodon", url="https://mastodon.social/@jane")
    found = asyncio.run(ps.post_pictures(account, transport=httpx.MockTransport(reply)))
    assert [p["page"] for p in found] == ["https://mastodon.social/@jane/1"]
    closed = httpx.MockTransport(lambda _: httpx.Response(404))
    assert asyncio.run(ps.post_pictures(account, transport=closed)) == []


def test_requests_of_the_page(monkeypatch, tmp_path):
    app = App(tmp_path)
    job = type("J", (), {"id": "1", "folder": tmp_path})()
    accounts = [_found(), _found(name="june", url="https://github.com/june", confidence=Confidence.PROBABLE)]
    monkeypatch.setattr(app, "job", lambda _: job)
    monkeypatch.setattr(app, "_accounts", lambda _: accounts)
    monkeypatch.setattr(app, "_sites", list)
    monkeypatch.setattr(app, "preview", lambda *_: ("jpg", _picture(1)))
    monkeypatch.setattr("osintpeek.ui_app.may_have_picture", lambda _: True)
    monkeypatch.setattr("osintpeek.ui_app.disabled_sources", set)
    monkeypatch.setattr("importlib.util.find_spec", lambda _: True)
    for _ in range(2):  # pressing the button again starts from the beginning
        listed = app.account_pictures({"list": True})["accounts"]
        assert [a["name"] for a in listed] == ["GitHub: jane"]
        first = app.account_pictures({"key": listed[0]["key"]})["pictures"]
        assert len(first) == 1
    assert app.account_pictures({"key": listed[0]["key"]})["pictures"] == []  # the same picture once
    one = app.account_pictures({"key": listed[0]["key"], "one": True})["pictures"]  # but always when asked for it
    assert len(one) == 1 and App.preview(app, "copies", one[0]["key"])[1] == _picture(1)
    assert first[0]["key"] in app.hunted["1"]  # the search for all goes on beside it
    with pytest.raises(BadRequest):  # never for an account that is only probable
        app.account_pictures({"key": account_key(accounts[1]), "one": True})
    assert [p["search"] for p in app.previews({})] == [True, False]
    assert App.preview(app, "copies", first[0]["key"])[1] == _picture(1)

    async def refuses(*_a, **_k):
        raise ps.Refused("later")

    monkeypatch.setattr("osintpeek.ui_app.find_copies", refuses)
    assert app.picture_copies({"key": first[0]["key"]}) == {"refused": "later"}
    with pytest.raises(BadRequest):
        app.picture_copies({"key": "x"})


@pytest.mark.parametrize("url", ["https://l-stat.livejournal.net/img/og_image.jpg",
                                 "https://www.planetminecraft.com/member/default.png",
                                 "https://minecraftschem.com/images/default_profile.png",
                                 "https://laby.net/en/%40jane/opengraph-image-13g1cd?26b4",
                                 "https://minecraft-statistic.net/ru/og/player/jane.png"])
def test_pictures_that_a_site_gives_to_everybody_are_no_pictures_of_the_account(url):
    account = _found("Some site", metadata={"avatar": url})
    assert not photos.profile_pictures([account]) and not photos.may_have_picture(account)
    assert photos.picture_of(account) is None


def test_own_pictures_stay_and_heads_of_game_figures_are_only_shown():
    for url in ("https://ic.pics.livejournal.com/jane/1/2/2_2000.jpg", "https://a.example/default/jane.png",
                "https://a.example/nopic-jane.jpg", "https://a.example/a.png?d=/default_avatar.png"):
        account = _found("Some site", metadata={"avatar": url})
        assert photos.profile_pictures([account]) and ps.usable(account)
    head = _found("Mcuuid", metadata={"avatar": "https://crafthead.net/avatar/f0a8f4ba99f5412a"})
    assert photos.may_have_picture(head) and not ps.usable(head)
