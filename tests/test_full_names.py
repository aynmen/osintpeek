"""A full name is one thing: every script, two to four parts, and never one part alone."""

import asyncio
import json

import httpx
import pytest

from osintpeek import scan
from osintpeek.models import Confidence, Response, Result, Status
from osintpeek.names import every_part, generate_usernames, is_name_of, mentions_name, same_name, shows_name
from osintpeek.net import HttpFetcher
from osintpeek.owner import _contains, find_owner
from osintpeek.sites import Site
from osintpeek.store import Store
from osintpeek.variations import name_queries, native_queries


@pytest.mark.parametrize("name, text", [
    ("ايمن الغول", "Ayman Alghoul"), ("ايمن الغول", "Aiman El-Ghoul"), ("ايمن الغول", "د. أيمن محمد الغول"),
    ("Ayman Elghoul", "أيمن الغول"), ("ايمن الغول", "Alghoul, Ayman"), ("ايمن الغول", "ايمن محمد احمد الغول"),
    ("ايمن محمد الغول", "ايمن الغول"), ("ايمن محمد الغول", "Ayman M. Alghoul"),
    ("ايمن محمد احمد الغول", "Ayman Mohammed Ahmad Alghoul"), ("ايمن محمد احمد الغول", "أيمن احمد الغول"),
    ("Ayman Mohamed Alghoul", "أيمن بن محمد الغول"), ("عبد الرحمن خالد سالم", "Abdul Rahman Khalid Salem"),
    ("محمد الجهني", "Mohammed Aljohani"), ("خالد القحطاني", "Khalid Al Qahtani"),
    ("Maria de la Cruz", "María Cruz"),
    ("José García", "Jose Garcia"), ("Сергей Иванов", "Sergey Ivanov"), ("王 小明", "王小明的博客"),
    ("김 철수", "김철수"),
    ("राम कुमार", "राम कुमार"), ("ישראל כהן", "ישראל כהן"), ("สมชาย ใจดี", "สมชาย ใจดี"),
])
def test_the_whole_name(name, text):
    assert mentions_name(name, text)


@pytest.mark.parametrize("name, text", [
    ("ايمن الغول", "ايمن"), ("ايمن الغول", "الغول"), ("ايمن الغول", "ايمن محمد"), ("ايمن الغول", "Ayman Odeh"),
    ("ايمن الغول", "احمد الغول"), ("ايمن الغول", "Amin Alghoul"), ("ايمن محمد الغول", "ايمن خالد الغول"),
    ("ايمن محمد الغول", "ايمن محمد"), ("ايمن محمد احمد الغول", "محمد احمد"),
    ("Ayman Mohamed Alghoul", "Ayman K. Alghoul"),
    ("محمد علي", "Mahmoud Ali"), ("John Smith", "John loves to read the many books by Smith"),
    ("王 小明", "王大明"), ("राम कुमार", "राम"), ("Сергей Иванов", "Сергей Петров"), ("!!!", "x"),
])
def test_one_part_or_another_person(name, text):
    assert not mentions_name(name, text)


@pytest.mark.parametrize("name, shown, same", [
    ("Mohamed Ahmed Ali", "محمد احمد علي", True), ("Mohamed Ahmed Ali", "Dr. Mohammed Ahmed Ali", True),
    ("Mohamed Ahmed Ali", "Mohamed Ahmed Ali Khalil", True), ("Mohamed Ahmed Ali", "Mohamed Ali", True),
    ("Mohamed Ahmed Ali", "Ali, Mohamed Ahmed", True), ("ايمن الغول", "Alghoul Ayman", True),
    ("Mohamed Ahmed Ali", "Ahmed Ali Mohamed", False), ("Mohamed Ahmed Ali", "Ahmed Mohamed Ali", False),
    ("Mohamed Ahmed Ali", "ايمان محمد احمد علي", False), ("Mohamed Ali", "Ali Mohamed", False),
    ("محمد احمد علي", "محمد علي الزيادنه", False), ("محمد احمد علي", "محمد احمد علي الزيادنه", True),
    ("Mohamed Ahmed Ali", "Mohamed Ali Ahmed", False),
    ("احمد محمد عبد الله حسن", "Ahmed Mohamed Abdullah Hassan", True),
    ("احمد محمد عبد الله حسن", "Ahmed Hassan", True),
    ("احمد محمد عبد الله حسن", "Ahmed Hassan Abdullah", False),
    ("احمد محمد عبد الله حسن", "Ahmed Khaled Hassan", False),
    ("ايمن الغول", "سارة ايمن الغول", False),
])
def test_the_order_of_the_parts(name, shown, same):
    assert is_name_of(name, shown) is same


def test_parts_in_separate_texts_are_no_name():
    assert not shows_name("ايمن الغول", ["ايمن محمد", "شارع الغول"])
    assert shows_name("ايمن الغول", ["", "ايمن الغول"])


def test_equal_or_only_contained():
    assert same_name("ايمن الغول", "Ayman Alghoul") and not same_name("ايمن الغول", "ايمن محمد الغول")
    assert every_part("ايمن محمد الغول", "Dr. Ayman Mohamed Alghoul")
    assert not every_part("ايمن محمد الغول", "ايمن الغول")


def test_what_the_sites_are_asked_for():
    assert name_queries("ايمن الغول") == ["ايمن الغول", "Ayman Alghoul", "Ayman Elghoul"]
    four = name_queries("ايمن محمد احمد الغول")
    assert four[:2] == ["ايمن محمد احمد الغول", "ايمن الغول"]
    assert any(q.startswith("Ayman Moh") for q in four) and "Ayman Alghoul" in four and len(four) <= 6
    assert all(" " in q for q in four)  # never one part
    assert "ايمن الغول" in name_queries("Ayman Alghoul") and name_queries("王 小明") == ["王 小明"]
    assert name_queries("Иван Петров") == ["Иван Петров", "Ivan Petrov"]


def test_no_username_from_half_a_name():
    assert generate_usernames("王 Smith") == [] and generate_usernames("राम कुमार") == []


def test_a_guessed_username_counts_only_with_the_name():
    plan = scan.Plan(["aalghoul", "typed"], "ايمن الغول", [], [], True, derived=["aalghoul"])
    with Store(None) as store:
        run = scan.Scan(plan, scan.Options(), None, {}, store)

        def kept(username, match):
            run._keep(Result(username, "E", "", Status.FOUND, confidence=Confidence.CONFIRMED, score=90,
                             name_match=match))
            return run.results[username, "E"].confidence is not None

        assert not kept("aalghoul", False) and "name_not_shown" in run.results["aalghoul", "E"].reasons
        assert kept("aalghoul", True) and kept("typed", False)


def test_a_page_with_the_name():
    from osintpeek.verifier import verify
    page = Response(200, "https://e.test/a", "https://e.test/a", "<title>أيمن الغول (@a)</title>")
    assert verify(Site("E", "https://e.test/{username}"), "a", page, "Ayman Alghoul").name_match is True


def test_the_whole_address():
    assert _contains("jane@a.org", "write to JANE@a.org.")
    assert _contains("jane@a.org", "&lt;<em>jane@a.org</em>&gt;")
    for other in ("mary.jane@a.org", "jane@a.org.uk", "jane@b.org", "jane", "x-jane@a.org", None):
        assert not _contains("jane@a.org", other)


def test_sources_of_an_address():
    def serve(request):
        host, path = request.url.host, request.url.path
        if host == "registry.npmjs.org":
            return httpx.Response(200, json={"objects": [{"package": {
                "publisher": {"username": "jd", "email": "Jane@a.org"},
                "maintainers": [{"username": "jane", "email": "jane@b.org"},
                {"username": "jd", "email": "jane@a.org"}]}}]})
        if host == "pub.orcid.org":
            return httpx.Response(200, json={"expanded-result": [
                {"orcid-id": "0-1", "given-names": "Jane", "family-names": "Doe", "email": ["jane@a.org"]},
                {"orcid-id": "0-2", "given-names": "Not", "family-names": "Her", "email": ["jane@b.org"]}]})
        if host == "hn.algolia.com":
            return httpx.Response(200, json={"hits": [
                {"objectID": "7", "author": "jd", "comment_text": "mail jane@a.org", "story_title": "Hiring"},
                {"objectID": "8", "author": "x", "comment_text": "jane is here"}]})
        if path == "/search/issues":
            return httpx.Response(200, json={"items": [
                {"title": "Bug", "body": "From: <jane@a.org>", "html_url": "https://github.com/a/b/issues/1"},
                {"title": "jane", "body": None, "html_url": "https://github.com/a/b/issues/2"}]})
        return httpx.Response(404 if "gravatar" in host else 429)

    owner = asyncio.run(find_owner("jane@a.org", transport=httpx.MockTransport(serve)))
    assert [a["username"] for a in owner.found["npm e-mail"].accounts] == ["jd"]
    assert owner.found["ORCID e-mail"].names == ["Jane Doe"]
    assert [m["url"] for m in owner.found["Hacker News"].mentions] == ["https://news.ycombinator.com/item?id=7"]
    assert [m["title"] for m in owner.found["GitHub discussions"].mentions] == ["Bug"]
    assert {"PGP keys", "GitHub e-mail"} <= set(owner.failed) and owner.empty == ["Gravatar"]


def test_no_answer_is_no_crash():
    async def run():
        http = HttpFetcher(transport=httpx.MockTransport(lambda r: httpx.Response(429)), backoff_base=0, retries=0)
        found = []
        from osintpeek.people import search_people
        await search_people(http, "राम कुमार", found.append, spellings=name_queries("राम कुमार"))
        await http.aclose()
        return found
    assert all(r.confidence is None for r in asyncio.run(run()))


@pytest.mark.parametrize("name, queries", [
    ("ايمن الغول", ["ايمن الغول", "أيمن الغول"]), ("أيمن الغول", ["أيمن الغول", "ايمن الغول"]),
    ("احمد محمد عبد الله حسن", ["احمد محمد عبد الله حسن", "أحمد محمد عبد الله حسن", "احمد حسن", "أحمد حسن"]),
    ("Ayman Alghoul", ["Ayman Alghoul"]), ("Иван Петров", ["Иван Петров"]), ("王 小明", ["王 小明"]),
    ("Juan Carlos Pérez", ["Juan Carlos Pérez", "Juan Pérez"])])
def test_the_name_is_never_translated(name, queries):
    assert native_queries(name) == queries


def plan_of(*argv):
    from osintpeek import cli_search
    from osintpeek.cli_parser import build_parser
    return cli_search._new_plan(build_parser().parse_args(["search", "--only", "GitHub", *argv]))


def test_an_arabic_name_is_searched_in_arabic_only():
    plan = plan_of("--name", "ايمن الغول")
    assert plan.usernames == [] and plan.name_queries == ["ايمن الغول", "أيمن الغول"]
    smart = plan_of("--name", "ايمن الغول", "--smart")
    assert "aymanalghoul" in smart.usernames and "Ayman Alghoul" in smart.name_queries
    assert "aymanalghoul" in plan_of("--name", "Ayman Alghoul").usernames


def page(**renderers):
    return "<script>var ytInitialData = " + json.dumps(
        {"a": [{k: v} for k, vs in renderers.items() for v in vs]}) + ";</script>"


def channel(handle, title, about=""):
    return {"channelId": "UC1", "title": {"simpleText": title}, "descriptionSnippet": {"runs": [{"text": about}]},
            "navigationEndpoint": {"browseEndpoint": {"canonicalBaseUrl": "/@" + handle}},
            "thumbnail": {"thumbnails": [{"url": "//img.test/a"}]}}


def video(key, title, about=""):
    return {"videoId": key, "title": {"runs": [{"text": title}]}, "ownerText": {"runs": [{"text": "قناة"}]},
            "detailedMetadataSnippets": [{"snippetText": {"runs": [{"text": about}]}}]}


def people(name, serve):
    from osintpeek.people import search_people

    async def run():
        http, found = HttpFetcher(transport=httpx.MockTransport(serve), backoff_base=0, retries=0), []
        await search_people(http, name, found.append, spellings=native_queries(name))
        await http.aclose()
        return found
    return asyncio.run(run())


def test_answers_in_the_language_of_the_name():
    asked = []

    def serve(request):
        asked.append(request.url)
        if request.url.host == "www.youtube.com":
            return httpx.Response(200, text=page(
                channelRenderer=[channel("%D8%A7", "ايمن الغول"), channel("b", "Ayman Alghoul"),
                                 channel("c", "ايمن محمد"),
                                 channel("d", "Ayman Alghoul - أيمن الغول"), channel("e", "123 !")],
                videoRenderer=[video("v1", "تلاوة الشيخ أيمن الغول"), video("v2", "ايمن فقط"),
                               {**video("v3", "Row"), "ownerText": {"simpleText": "محمد ايمن الغول"}}]))
        if "wikipedia" in request.url.host:
            return httpx.Response(200, json={"query": {"search": [
                {"title": "أيمن الغول", "snippet": "x"}, {"title": "نادي", "snippet": "<b>ايمن</b> الغول"},
                {"title": "غول", "snippet": "y"}]}})
        return httpx.Response(200, text="{}")

    found = people("ايمن الغول", serve)
    got = {(r.site.removesuffix(" (name search)"), r.username): r for r in found if r.confidence}
    assert set(got) == {("YouTube", "ا"), ("YouTube", "d"), ("YouTube videos", "تلاوة الشيخ أيمن الغول"),
                        ("Wikipedia", "أيمن الغول"), ("Wikipedia", "نادي")}
    assert got["YouTube", "ا"].score == 65 and got["YouTube", "ا"].url == "https://www.youtube.com/@%D8%A7"
    assert got["YouTube videos", "تلاوة الشيخ أيمن الغول"].confidence is Confidence.REVIEW
    assert {u.host for u in asked if "wikipedia" in u.host} == {"ar.wikipedia.org"}
    assert not any("ayman" in str(u).lower() for u in asked)


def test_a_short_form_of_a_long_name_is_marked():
    def serve(request):
        if "bsky" not in request.url.host:
            return httpx.Response(403)
        return httpx.Response(200, json={"actors": [{"handle": h, "displayName": n} for h, n in (
            ("a", "ايمن محمد الغول"), ("b", "أيمن الغول"), ("c", "ايمن خالد الغول"))]})
    got = {r.username: (r.score, r.reasons[-1]) for r in people("ايمن محمد الغول", serve) if r.confidence}
    assert got == {"a": (65, "full_name_equal"), "b": (50, "first_and_last_name")}


def test_a_source_without_a_match_is_reported():
    def serve(request):
        return httpx.Response(200, json={"actors": []}) if "bsky" in request.url.host else httpx.Response(403)
    found = people("ايمن الغول", serve)
    assert [r.site for r in found if r.status is Status.NOT_FOUND] == ["Bluesky (name search)"]
    from osintpeek.people import PROVIDERS
    assert len(found) == len(PROVIDERS)  # every source says something


def test_pages_that_contain_an_address():
    mail = "jane@a.org"

    def serve(request):
        host = request.url.host
        if host == "api.marginalia.nu":
            assert "%22jane%40a.org%22" in str(request.url)
            return httpx.Response(200, json={"results": [
                {"title": "Team", "url": "https://t.org", "description": "Jane: jane@a.org"},
                {"title": "Other", "url": "https://o.org", "description": "mary.jane@a.org"}]})
        if host == "mwmbl.org":
            return httpx.Response(200, json=[{"title": [{"value": "List"}], "url": "https://l.org", "extract": [
                {"value": "To: "}, {"value": mail}]}])
        if host == "grep.app":
            return httpx.Response(200, json={"hits": {"hits": [{"repo": "a/b", "branch": "main", "path": "x y.txt",
                                                               "content": {"snippet": "<b>jane</b>@a.org"}}]}})
        if host == "gist.github.com":
            return httpx.Response(200, text=f'<input value="{mail}"><div class="gist-snippet">'
                                            f'<a href="/bob/{"a" * 32}">x</a><td>{mail}</td></div>')
        if host == "www.ebi.ac.uk":
            def author(name, place):
                return {"firstName": name, "lastName": "Doe",
                        "authorAffiliationDetailsList": {"authorAffiliation": [{"affiliation": place}]}}
            return httpx.Response(200, json={"resultList": {"result": [{
                "id": "1", "source": "MED", "title": "Paper", "authorList": {"author": [
                    author("Jane", "Uni. jane@a.org."), author("Bob", "Uni. bob@a.org, jane@a.org")]}}]}})
        if host == "api.bsky.app":
            return httpx.Response(200, json={"posts": [{"author": {"handle": "h.x"}, "uri": "at://d/p/77",
                                                       "record": {"text": "write jane@a.org"}}]})
        if host == "lemmy.world":
            return httpx.Response(200, json={"posts": [], "comments": [
                {"post": {"name": "Job"}, "comment": {"ap_id": "https://l.w/c/1", "content": mail}}]})
        if host == "www.youtube.com":
            return httpx.Response(200, text=page(channelRenderer=[channel("jane", "Jane D", "mail: jane@a.org")],
                                                 videoRenderer=[video("v1", "Talk", mail), video("v2", "jane")]))
        return httpx.Response(404)

    found = asyncio.run(find_owner(mail, transport=httpx.MockTransport(serve))).found
    assert {k: [m["url"] for m in f.mentions] for k, f in found.items()} == {
        "Marginalia (web)": ["https://t.org"], "Mwmbl (web)": ["https://l.org"],
        "Public code": ["https://github.com/a/b/blob/main/x%20y.txt"],
        "GitHub Gist": ["https://gist.github.com/bob/" + "a" * 32],
        "Scientific papers": ["https://europepmc.org/article/MED/1"],
        "Bluesky posts": ["https://bsky.app/profile/h.x/post/77"], "Lemmy": ["https://l.w/c/1"],
        "YouTube descriptions": ["https://www.youtube.com/watch?v=v1"]}
    assert found["Scientific papers"].names == ["Jane Doe"]
    assert found["YouTube descriptions"].accounts[0]["username"] == "jane"


def test_one_source_at_a_time(tmp_path, monkeypatch):
    from osintpeek import ui_app
    from osintpeek.owner import Finding, Owner, owner_sources
    asked = []

    async def fake(address, skip, proxy=None):
        asked.append(set(owner_sources()) - skip)
        return Owner(address, found={"Lemmy": Finding(names=["Jane"])}, failed={"Public code": "HTTP 429"})
    monkeypatch.setattr(ui_app, "find_owner", fake)
    monkeypatch.setattr(ui_app, "disabled_sources", lambda: {"Gravatar"})
    app = ui_app.App(tmp_path)
    names = app.owner({"address": "jane@a.org", "list": True})["sources"]
    assert "Lemmy" in names and "Gravatar" not in names and not asked
    answer = app.owner({"address": "jane@a.org", "sources": ["Lemmy"]})
    assert asked == [{"Lemmy"}] and answer["found"][0]["names"] == ["Jane"]
    assert "429" not in answer["failed"]["Public code"]
    for name in (["Gravatar"], ["Lemmy", "Nobody"], "Lemmy", [["x"]]):
        with pytest.raises(ui_app.BadRequest):
            app.owner({"address": "jane@a.org", "sources": name})


def test_more_places_that_contain_an_address():
    mail = "jane@a.org"

    def serve(request):
        host, path = request.url.host, request.url.path
        if host == "keys.openpgp.org":
            return httpx.Response(200, text="info:1:1\nuid:Jane%20Doe%20%3Cjane@a.org%3E:1::\n"
                                            "uid:X%20%3Cx@a.org%3E:1::")
        if path == "/search/repositories":
            assert request.url.params["q"] == '"jane@a.org" in:readme'
            return httpx.Response(200, json={"items": [{"full_name": "a/b", "html_url": "https://github.com/a/b"}]})
        if host == "ar.wikipedia.org":
            return httpx.Response(200, json={"query": {"search": [
                {"title": "مستخدم:جين", "snippet": '<span class="searchmatch">jane</span>@a.org'},
                {"title": "Z", "snippet": "jane"}]}})
        if host.endswith(("wikipedia.org", "wikimedia.org")):
            return httpx.Response(403)
        if host == "api.stackexchange.com":
            return httpx.Response(200, json={"items": [
                {"title": "Q", "question_id": 5, "excerpt": 'to <span class="highlight">jane@a.org</span>'}]
                if request.url.params["site"] == "superuser" else []})
        if host == "lists.debian.org":
            return httpx.Response(200, text=(
                '<input value="jane@a.org"><table><td><b><a href="/debian-devel/2017/01/msg1.html">ITP: x</a></b>'
                'x &amp;lt;<b>jane</b>@a.org&amp;gt;<a href="/debian-devel/2017/01/msg1.html">m</a> '
                '100% relevant, matching: a<td>none <a href="/debian-devel/2017/01/msg2.html">m</a> '
                '9% relevant, matching: a</table>'))
        if host == "huggingface.co":
            return httpx.Response(200, json={"hits": [{"name": "a/m", "type": "space", "formatted": {
                "fileContent": [{"text": "mail "}, {"text": "jane@a.org"}]}}]})
        if host == "archive.org":
            return httpx.Response(200, json={"response": {"docs": [
                {"identifier": "i1", "title": "T", "description": ["x", "by jane@a.org"]}, {"identifier": "i2"}]}})
        if host == "www.federalregister.gov":
            return httpx.Response(200, json={"results": [
                {"title": "N", "html_url": "https://f.gov/1", "excerpts": "e <span>jane@a.org</span>"}]})
        if host == "forum.arduino.cc":
            return httpx.Response(200, json={"topics": [{"id": 3, "title": "Help"}], "posts": [
                {"topic_id": 3, "post_number": 2, "username": "jd", "blurb": "mail &lt; jane@a.org &gt;"},
                {"topic_id": 3, "post_number": 4, "username": "jd", "blurb": "jane"}]})
        return httpx.Response(404)

    owner = asyncio.run(find_owner(mail, transport=httpx.MockTransport(serve)))
    assert {k: [(m["title"], m["url"]) for m in f.mentions] for k, f in owner.found.items()} == {
        "Verified PGP keys": [], "GitHub projects": [("a/b", "https://github.com/a/b")],
        "Wikipedia": [("مستخدم:جين", "https://ar.wikipedia.org/wiki/"
                       "%D9%85%D8%B3%D8%AA%D8%AE%D8%AF%D9%85%3A%D8%AC%D9%8A%D9%86")],
        "Stack Exchange": [("Q", "https://superuser.com/questions/5")],
        "Debian mailing lists": [("ITP: x", "https://lists.debian.org/debian-devel/2017/01/msg1.html")],
        "Hugging Face": [("a/m", "https://huggingface.co/spaces/a/m")],
        "Internet Archive (uploads)": [("T", "https://archive.org/details/i1")],
        "Federal Register": [("N", "https://f.gov/1")],
        "Forum: forum.arduino.cc": [("Help (@jd)", "https://forum.arduino.cc/t/3/2")]}
    assert owner.found["Verified PGP keys"].names == ["Jane Doe"]
    from osintpeek.owner import owner_sources
    assert len(owner_sources()) == len(set(owner_sources())) == 88
