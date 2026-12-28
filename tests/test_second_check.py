"""Faults that the second check of every feature found. Nothing here uses the network."""

import argparse
import asyncio
import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import pytest

from osintpeek import (
    breach,
    cli_parser,
    cli_sites,
    documents,
    i18n,
    providers,
    scan,
    sites,
    summary,
    ui_app,
    ui_command,
    ui_data,
)
from osintpeek.domains import Subdomain, best_first, shown_state
from osintpeek.extract import without_tags
from osintpeek.importers import _ADULT_TAGS
from osintpeek.links import LinkResolver, says_nothing
from osintpeek.models import Result, Status
from osintpeek.net import Response
from osintpeek.open_records import _short
from osintpeek.sites import Site, load_sites
from osintpeek.verifier import is_challenge, verify


def _asked_in_browser(usernames, full_name="", guessed=()):
    """The usernames that the browser step is started for."""
    site = Site(name="X", url="https://x.example/{username}", requires_browser=True)
    asked = []

    async def second_try(jobs, *_args, **_options):
        asked.extend(u for _, u in jobs)

    one = SimpleNamespace(
        plan=SimpleNamespace(usernames=list(usernames), full_name=full_name), _guessed=set(guessed),
        _learned=[], _asked=[(site, u) for u in usernames], _refused={("X", u) for u in usernames},
        _in_browser=set(), results={(u, "X"): Result(u, "X", "", Status.BLOCKED) for u in usernames},
        _second_try=second_try, _browser=None)
    asyncio.run(scan.Scan._need_browser(one))
    return asked


def test_every_typed_username_gets_the_browser_also_beside_a_name():
    assert _asked_in_browser(["one", "two", "janedoe"], "Jane Doe", ["janedoe"]) == ["one", "two"]
    assert _asked_in_browser(["janedoe", "jane.doe"], "Jane Doe", ["janedoe", "jane.doe"]) == ["janedoe"]
    assert _asked_in_browser(list("abcdefg")) == list("abcde")


def test_the_wrong_name_is_the_one_that_is_shown():
    with pytest.raises(ui_command.BadRequest, match="-bad"):
        ui_command.build_command("username", {"usernames": "good -bad"}, None)


def test_links_that_the_owner_did_not_choose():
    press = Site(name="WordPressOrg", url="https://profiles.wordpress.org/{username}/")
    game = Site(name="MCUUID (Minecraft)", url="https://mcuuid.net/?q={username}")
    assert says_nothing("https://mastodon.world/@WordPress", press)
    assert says_nothing("https://textures.minecraft.net/texture/1a4a", game)
    assert says_nothing("https://static-zepeto.pstatic.net/users/62/profile", game)
    assert says_nothing("https://example.com/me.PNG", game)
    for own in ("https://eugenrochko.com", "https://python.org/~guido/", "https://imagine.example/about"):
        assert not says_nothing(own, press) and not says_nothing(own, game)


def test_other_addresses_of_one_profile():
    resolver = LinkResolver([Site(name="Snapchat", url="https://www.snapchat.com/add/{username}"),
                             Site(name="Telegram", url="https://t.me/{username}")])
    for url, name, site in (("https://www.snapchat.com/@jane", "jane", "Snapchat"),
                            ("https://snapchat.com/add/jane", "jane", "Snapchat"),
                            ("https://t.me/s/durov", "durov", "Telegram")):
        found, where = next(resolver.candidates(url))
        assert (found, where.name) == (name, site)


def test_words_stay_whole_without_their_tags():
    assert without_tags('of @<a href="x"><span>Mastodon</span></a>').strip() == "of @Mastodon"
    assert _short("<p>one</p><p>two<br>three</p>") == "one two three"
    assert _short('<span class="invisible">https://www.</span><span>example.com</span>') == "https://www.example.com"


def test_wildcard_names_stand_behind_the_real_ones():
    names = [Subdomain("gone.example.com"), Subdomain("any.example.com", state="not probed", wildcard=True),
             Subdomain("www.example.com", state="not probed"),
             Subdomain("live.example.com", state="live", wildcard=True)]
    assert [s.name.split(".")[0] for s in best_first(names)] == ["www", "live", "any", "gone"]
    assert [shown_state(s) for s in names] == ["not resolved", "wildcard DNS", "not probed", "live"]


@pytest.mark.parametrize("data", [
    b"%PDF-1.7\n1 0 obj\n<<", b"%PDF-1.4\nxref\n0 x\ntrailer\n<</Root 1 0 R>>\nstartxref\n9"])
def test_a_damaged_pdf_is_explained(data):
    with pytest.raises(documents.Unreadable):
        documents.read_document(data)


def test_a_damaged_office_file_is_explained():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("docProps/core.xml", '<?xml version="1.0" encoding="shift_jis"?><a/>')
    with pytest.raises(documents.Unreadable):
        documents.read_document(out.getvalue())


def test_another_program_on_the_port_of_the_model():
    transport = httpx.MockTransport(lambda r: httpx.Response(200, text="<html>hello"))
    with pytest.raises(ValueError, match="No model answers"):
        summary.summarise("facts", "any", transport=transport)


def test_a_leak_without_a_usable_date():
    def reply(request):
        if "check-email" in str(request.url):
            return httpx.Response(200, json={"breaches": [["Site"]]})
        if "breaches" in str(request.url):
            return httpx.Response(200, json={"exposedBreaches": [{"breachID": "Site", "breachedDate": "soon"}]})
        return httpx.Response(200, json={"success": True, "sources": [{"name": "Site.com", "date": "2019-01"}]})

    assert len(breach.check_breaches("jane@example.com", "", transport=httpx.MockTransport(reply))) == 1


@pytest.mark.parametrize("wrong", ["nan", "inf", "0"])
def test_hours_that_never_pass(wrong):
    with pytest.raises(argparse.ArgumentTypeError):
        cli_parser._hours(wrong)


def test_messages_name_no_function(capsys):
    with pytest.raises(SystemExit):
        cli_parser.build_parser().parse_args(["search", "x", "--timeout", "abc"])
    assert "_positive" not in capsys.readouterr().err


def test_a_program_that_does_not_start_is_not_running(tmp_path, monkeypatch):
    def refuse(*_args, **_options):
        raise OSError("no memory")

    monkeypatch.setattr(ui_app.subprocess, "Popen", refuse)
    job = ui_app.Job("1", "username", "x", tmp_path, False)
    with pytest.raises(OSError):
        job.start([], tmp_path, tmp_path / "p")
    assert job.status != "running"


def test_dead_sites_of_the_downloaded_lists_are_left_out_from_the_start(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    dead = sorted(sites.broken_names())
    assert len(dead) > 100 and not {s.name for s in load_sites()} & set(dead)
    # The own test corrects the list and does not hide it: a new version has a newer one.
    sites.write_names(sites.broken_file(), {"One"})
    sites.write_names(sites.working_file(), {dead[0]})
    assert sites.broken_names() == {"One", *dead[1:]}


def test_a_page_that_checks_the_browser_is_no_profile():
    page = '<html><link href="/_fs-ch-1T1w/assets/inter.woff2" rel="preload"></html>'
    assert is_challenge(Response(200, "https://pypi.org/user/jane/", "https://pypi.org/user/jane/", page))


def test_own_site_names_are_translated_without_changing_the_ids(monkeypatch):
    monkeypatch.setattr(i18n, "t", lambda text, **_: {"(number)": "(Nummer)"}.get(text, text))
    shown = ui_data._labelled({"id": "account:Steam (number): 1", "name": "Steam (number)",
                              "sites": ["Steam (number)"]})
    assert shown["id"] == "account:Steam (number): 1"
    assert shown["name"] == shown["sites"][0] == "Steam (Nummer)"


def test_settings_saved_at_the_same_moment(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(lambda n: i18n.save_config(**{f"k{n}": n}), range(200)))
    assert i18n.load_config() == {f"k{n}": n for n in range(200)}
    assert [p.name for p in (tmp_path / "osintpeek").iterdir()] == ["config.json"]


def test_a_refused_second_question_does_not_make_a_site_dead():
    result = Result("jane", "X", "", Status.UNCERTAIN, reasons=["http_200", "control_inconclusive"])
    assert not cli_sites._is_broken(result)
    result.reasons = ["http_200", "control_also_matched"]
    assert cli_sites._is_broken(result)


def test_every_argument_is_explained():
    def walk(parser):
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for child in action.choices.values():
                    yield from walk(child)
            elif not action.help:
                yield parser.prog, action.dest

    assert not list(walk(cli_parser.build_parser()))


def test_the_registration_of_a_host_is_that_of_its_domain():
    def reply(request):
        if request.url.path != "/domain/example.org":
            return httpx.Response(400)
        return httpx.Response(200, json={"events": [{"eventAction": "registration", "eventDate": "1999-01-18"}]})

    async def ask(name):
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
            return await providers.REGISTRATION.query(client, name)

    assert asyncio.run(ask("a.b.example.org")) == {"registered domain": "example.org", "registered": "1999-01-18"}
    assert asyncio.run(ask("example.org")) == {"registered": "1999-01-18"}
    assert asyncio.run(ask("nothing.example")) == {}


def test_an_unknown_source_is_named_as_it_was_written():
    with pytest.raises(KeyError, match="NoPe"):
        providers.find_source(" NoPe ")


def test_a_used_up_limit_is_not_called_a_refusal():
    site = Site(name="X", url="https://x.example/{username}", present_status=[200], absent_status=[404])
    page = Response(403, "https://x.example/jane", "https://x.example/jane", "", {"x-ratelimit-remaining": "0"})
    result = verify(site, "jane", page)
    assert (result.status, result.reasons) == (Status.BLOCKED, ["limit_reached"])

    async def ask(headers):
        async def query(client, target):
            (await client.get("https://x.example")).raise_for_status()

        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda r: httpx.Response(403, headers=headers))) as client:
            return await providers.ask(client, "jane", query, 5)

    assert asyncio.run(ask({"x-ratelimit-remaining": "0"})) == "limit reached"
    assert asyncio.run(ask({"x-ratelimit-remaining": "7"})) == "HTTP 403"


def test_kinds_of_sites_are_translated(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    folder = sites.user_sites_dir()
    folder.mkdir(parents=True)
    (folder / "new.json").write_text(json.dumps({"sites": [
        {"name": f"New {n}", "url": f"https://{n}.example/{{username}}", "category": kind}
        for n, kind in enumerate(("tasks", "never heard of"))]}))
    new = {s.name: s.category for s in load_sites() if s.name.startswith("New ")}
    assert new == {"New 0": "tasks", "New 1": "other"}
    kinds = {s.category for s in load_sites()} | (_ADULT_TAGS & {"porn", "erotic"}) \
        | {"xx NSFW xx", "firearms", "psychology", "cybercriminal", "esoteric", "llm", "reviews"}
    for path in i18n.LANGUAGES:
        if path != "en":
            assert not kinds - set(i18n.load_table(path)) - {""}, path


def test_a_site_that_shows_the_login_page_for_unknown_names_only():
    git = Site(name="Git", url="https://git.example/{username}", present_text=["js-user-profile-actions"])
    page = Response(200, "https://git.example/users/sign_in", "https://git.example/jane", "<html>Sign in</html>")
    assert verify(git, "jane", page).status is Status.BLOCKED
    git.login_decides = True
    result = verify(git, "jane", page)
    assert result.status is Status.NOT_FOUND and result.reasons == ["redirect_login"]
    url = git.profile_url("jane")
    shown = Response(200, url, url, "<html>jane js-user-profile-actions</html>")
    assert verify(git, "jane", shown).status is Status.FOUND


def test_a_restricted_profile_is_not_called_missing():
    from osintpeek.engine import Scanner

    class Answer:
        def __init__(self, status, text):
            self.status, self.text = status, text

        async def fetch(self, site, username):
            url = site.request_url(username)
            return Response(self.status, url, url, self.text)

    def ask(site, status, text):
        return asyncio.run(Scanner(Answer(status, text), via_browser=True).check(site, "jane"))

    facebook = next(s for s in load_sites() if s.name == "Facebook")
    result = ask(facebook, 200, "<html>This content isn't available right now</html>")
    assert (result.status, result.reasons) == (Status.BLOCKED, ["private_or_missing"])
    snapchat = next(s for s in load_sites() if s.name == "Snapchat")  # "Bad Request" to everybody, 2026-12-29
    result = ask(snapchat, 400, "<html>Bad Request</html>")
    assert (result.status, result.reasons) == (Status.BLOCKED, ["refuses_everybody"])


def test_the_window_lists_well_known_sites_that_did_not_answer(tmp_path):
    from osintpeek import ui_data
    from osintpeek.store import Store

    with Store(tmp_path / "scan.db") as store:
        for site, status, name in (
                ("Facebook", Status.BLOCKED, "jane"), ("Snapchat", Status.NEEDS_BROWSER, "jane"),
                ("A small forum", Status.BLOCKED, "jane"), ("Instagram", Status.NOT_FOUND, "jane"),
                ("Facebook", Status.BLOCKED, "jane1")):
            store.add(Result(name, site, f"https://{len(site)}.example/{name}", status, reasons=["login_wall"]))
    (tmp_path / "run.json").write_text(json.dumps({"usernames": ["jane", "jane1"], "derived": ["jane1"]}))
    listed = ui_data.scan_data(tmp_path, True, "1")["unanswered"]
    assert sorted(x["name"] for x in listed) == ["Facebook: jane", "Snapchat: jane"]


@pytest.mark.parametrize("status, text, asked", [(403, "Just a moment", True), (429, "", False)])
def test_a_site_that_refuses_a_browser_is_asked_as_a_program(status, text, asked):
    from osintpeek.engine import PROGRAM, Scanner

    names = []

    class Shy:
        async def fetch(self, site, username):
            names.append(site.headers.get("User-Agent"))
            url = site.request_url(username)
            if names[-1] != PROGRAM:
                return Response(status, url, url, f"<title>{text}</title>")
            return Response(200 if username == "jane" else 404, url, url, f"<title>{username}</title> her page")

    site = Site(name="Shy", url="https://shy.example/{username}")
    result = asyncio.run(Scanner(Shy()).check(site, "jane"))
    assert (result.status is Status.FOUND) is asked and names.count(None) == 1
    assert (PROGRAM in names) is asked


def test_a_person_can_say_what_the_page_showed(tmp_path):
    from osintpeek import ui_app
    from osintpeek.cli_search import _by_hand
    from osintpeek.store import Store

    app = ui_app.App(tmp_path)
    folder = tmp_path / "one"
    with Store(folder / "scan.db") as store:
        store.add(Result("jane", "Snapchat", "https://snap.example/jane", Status.BLOCKED, reasons=["http_403"]))
        store.add(Result("jane", "Instagram", "https://insta.example/jane", Status.NOT_FOUND))
    (folder / "run.json").write_text(json.dumps({"usernames": ["jane"]}))
    (folder / "report.json").write_text("{}")
    job = app._new_job("open", "jane", folder, True)
    job.status = "done"
    row = app.data({"job": job.id})["unanswered"][0]
    app.mark({"job": job.id, "account": row["key"], "exists": True})
    data = app.data({"job": job.id})
    assert [r["site"] for r in data["rows"]] == ["Snapchat"] and data["unanswered"][0]["said"] == "yes"
    assert "seen_by_hand" in (folder / "report.json").read_text()
    with Store(folder / "scan.db") as store:
        assert _by_hand(store.load()["jane", "Snapchat"])
    app.mark({"job": job.id, "account": row["key"], "exists": False})
    data = app.data({"job": job.id})
    assert not data["rows"] and data["unanswered"][0]["said"] == "no"
    with pytest.raises(ui_app.BadRequest):
        app.mark({"job": job.id, "account": "other", "exists": True})
    app.cleanup()


def test_some_sites_are_always_listed_for_a_person_to_check():
    from types import SimpleNamespace

    from osintpeek.cli_search import _always_shown
    from osintpeek.models import CHECK, SEEN, Confidence

    site = Site(name="Snapchat", url="https://snap.example/{username}", always_show=True)
    other = Site(name="Other", url="https://other.example/{username}")
    plan = SimpleNamespace(sites=[site, other], usernames=["jane", "ann", "jane1"], derived=["jane1"])
    results = {(n, s.name): Result(n, s.name, "https://x.example", Status.NOT_FOUND, reasons=["http_404"])
               for n in plan.usernames for s in plan.sites}
    results["ann", "Snapchat"].reasons = [SEEN]
    [shown] = _always_shown(plan, results)
    assert (shown.username, shown.site, shown.confidence) == ("jane", "Snapchat", Confidence.REVIEW)
    assert shown.reasons == [CHECK, "http_404"]
    assert _always_shown(plan, results)[0].reasons == [CHECK, "http_404"]
