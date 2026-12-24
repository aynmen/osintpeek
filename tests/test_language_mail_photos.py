import argparse
import ast
import asyncio
import json
import re
from pathlib import Path

import httpx
import pytest

import osintpeek
from osintpeek import (
    changes,
    cli,
    cli_parser,
    cli_search,
    common,
    diagnose,
    documents,
    dorks,
    extract,
    i18n,
    identity,
    mail,
    noise,
    overview,
    phone,
    photos,
    providers,
    report,
)
from osintpeek.domains import mail_advice
from osintpeek.extract import extract_profile
from osintpeek.identity import FIELDS
from osintpeek.models import Confidence, Response, Result, Status
from osintpeek.people import search_links

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(argparse, "_", argparse._)
    yield
    i18n.set_language("en")


def interface_texts() -> set[str]:
    """Every English text the interface can show."""
    texts = set(FIELDS) | {s.value.replace("_", " ") for s in Status} | {c.value for c in Confidence}
    for path in Path(osintpeek.__file__).parent.glob("*.py"):
        source = path.read_text("utf-8")
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            strings = [a.value for a in node.args
                       if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if name == "t":
                texts.update(strings[:1])
            elif name in ("add", "done", "simple") and path.stem in ("verifier", "engine"):
                texts.update(strings)
            elif name == "append" and re.fullmatch(r"[a-z0-9_]+", "".join(strings)) \
                    and path.stem in ("verifier", "engine"):
                texts.update(strings)
            elif name == "MailCheck":
                texts.update(strings)
    texts |= {*i18n._WITHOUT_COMMANDS.values(), overview.UNREACHABLE}
    texts |= {mail.OK, mail.BAD, mail.UNKNOWN, "missing", "changed", "added"}
    texts |= {*documents.FIELDS, *extract.ACTIVITY, *diagnose._ADVICE.values()}
    texts |= set(re.findall(r'"((?:exists|missing) if [^"]+)"', Path(diagnose.__file__).read_text("utf-8")))
    texts |= {"published with the address", "guess from the spelling of the address", "published on the profile",
              "two profiles link to it", "the profiles link to each other"}
    texts |= {*phone._TYPES.values(), "unknown", "first carrier", *phone.read_number("+44 20 7946 0958")["facts"]}
    texts |= set(search_links(["x"])) | {*noise.REASONS, *dorks.PRESETS}

    for script in (Path(osintpeek.__file__).parent / "webui").glob("*.js"):
        texts.update(re.findall(r'\bT\("([^"]+)"', script.read_text("utf-8")))
    # Texts that reach t() through a variable.
    for path in Path(osintpeek.__file__).parent.glob("cli*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.For) and getattr(node.target, "id", "") == "column":
                texts.update(ast.literal_eval(node.iter))
    texts.update(identity.SIGNALS, identity.FIELDS, ("confirmed", "likely", "review", "account", "alias"))
    texts.update(s.value.replace("_", " ") for s in (*Status, *Confidence))
    texts.update(("not resolved", "not probed", "live", "http error", "parked", "soft 404",
                  "internal", "out of scope", "no reply",
                  "timeout", "no connection", "unexpected answer"))
    texts.update(providers.catalogue().values())
    texts.update(f"{field} changed" for field in FIELDS if field != "public id")
    texts.update(re.findall(r'"((?:new|account|address|CNAME|state|HTTP|title|icon|picture|panel|no longer|'
                            r'resolves) [a-zA-Z ]+)"', Path(changes.__file__).read_text("utf-8")))
    texts.update(("login page", "directory listing", "dns error", "registrar", "registered", "expires",
                  "updated", "name servers"))
    texts.update(("Result", "Score", "Username", "Site", "Category", "Details", "Evidence",
                  "Subdomain", "DNS", "Sources", "Notes", "first archived", "last archived"))
    texts.update(mail_advice({"SPF": [], "DMARC": []}) + mail_advice({"DMARC": ["v=DMARC1; p=none"]}))

    def walk(parser):
        texts.update(filter(None, [parser.description, *(g.title for g in parser._action_groups)]))
        for action in parser._actions:
            texts.add(action.help or "")
            if isinstance(action, argparse._SubParsersAction):
                texts.update(e.help for e in action._choices_actions)
                for child in action.choices.values():
                    walk(child)

    walk(cli_parser.build_parser())
    return texts - {"", argparse.SUPPRESS}


@pytest.mark.parametrize("code", [c for c in i18n.LANGUAGES if c != "en"])
def test_every_text_is_translated(code):
    table = i18n.load_table(code)
    assert sorted(interface_texts() - set(table)) == []
    for key, value in table.items():  # placeholders must survive translation
        assert sorted(re.findall(r"\{\w+\}|%\(?\w+\)?\w?", key)) == \
            sorted(re.findall(r"\{\w+\}|%\(?\w+\)?\w?", value)) or key.startswith("invalid %"), key


def test_arabic_interface_has_no_english_sentences(capsys):
    assert cli.main(["--lang", "ar", "search", "bob", "--only", "GitHub", "--dry-run"]) == 0
    assert "أسماء المستخدمين: 1 · المواقع: 1" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["search", "--help", "--lang", "ar"])
    text = capsys.readouterr().out
    assert "الخيارات" in text and "without asking" not in text


def test_language_is_remembered(monkeypatch, capsys):
    assert cli.main(["lang", "fr"]) == 0
    assert i18n.saved_language() == "fr"
    assert cli.main(["search", "two", "--only", "Nope"]) == 2
    assert "sites inconnus" in capsys.readouterr().err


def test_first_run_asks_for_the_language(monkeypatch):
    monkeypatch.setattr(common, "is_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "2")
    assert cli.main(["search", "bob", "--only", "GitHub", "--dry-run"]) == 0
    assert i18n.saved_language() == "ar"
    monkeypatch.setattr("builtins.input", lambda prompt: "zh-hant")
    assert common.choose_language() == "zh-Hant"


@pytest.mark.parametrize("name, code", [
    ("de_DE.UTF-8", "de"), ("pt_BR.UTF-8", "pt"), ("zh_CN.UTF-8", "zh-Hans"), ("zh_TW.UTF-8", "zh-Hant"),
    ("zh_HK", "zh-Hant"), ("ja_JP.UTF-8", "ja"), ("ko_KR.UTF-8", "ko"), ("C.UTF-8", "en"), ("sv_SE", "en")])
def test_the_language_of_the_system(name, code, monkeypatch):
    monkeypatch.setenv("LC_ALL", name)
    assert i18n.system_language() == code


@pytest.mark.parametrize("code", i18n.LANGUAGES)
def test_every_language_is_complete(code):
    from osintpeek import phone, places
    i18n.set_language(code)
    yes, no = i18n.yes_no_hint().split("/")
    assert i18n.yes_no(yes) is True and i18n.yes_no(no) is False
    assert (code == "en") == (i18n.t("Save") == "Save")
    land = places.find_place("Germany").label()
    assert (land == "Germany") == (code == "en") and phone.read_number("+4930123456")["facts"]["country"]


def test_yes_and_no_follow_the_language():
    i18n.set_language("ar")
    assert [i18n.yes_no(x) for x in ("نعم", "لا", "y", "؟")] == [True, False, True, None]


def test_html_report_in_arabic(tmp_path):
    i18n.set_language("ar")
    r = Result("bob", "GitHub", "https://github.com/bob", Status.FOUND, confidence=Confidence.CONFIRMED,
               reasons=["http_200", "control_absent"])
    report.write_reports([r], {"usernames": ["bob"]}, tmp_path, ["html"])
    page = (tmp_path / "report.html").read_text("utf-8")
    assert 'lang="ar" dir="rtl"' in page and "الموقع يرفض اسماً وهمياً" in page and "@@" not in page


# E-mail

def check(address, handler):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await mail.check_address(client, address)
    return asyncio.run(go())


def dns(status=0, mx=(), a=()):
    def handler(request):
        kind = request.url.params["type"]
        assert "@" not in str(request.url) and "bob" not in str(request.url)  # only the domain is sent
        rows = [{"type": 15, "data": d} for d in mx] if kind == "MX" else [{"type": 1, "data": d} for d in a]
        return httpx.Response(200, json={"Status": status, "Answer": rows})
    return handler


@pytest.mark.parametrize("handler,status", [
    (dns(mx=["10 mx.example.com."]), mail.OK), (dns(status=3), mail.BAD), (dns(mx=["0 ."]), mail.BAD),
    (dns(), mail.BAD), (dns(a=["1.2.3.4"]), mail.UNKNOWN), (lambda r: httpx.Response(500), mail.UNKNOWN)])
def test_mail_domains(handler, status):
    assert check("bob@example.com", handler).status == status


@pytest.mark.parametrize("address", ["bob", "bob@", "a..b@example.com", "bob@example", "b b@example.com"])
def test_bad_spelling_needs_no_request(address):
    assert check(address, lambda r: pytest.fail("requested")).status == mail.BAD


def test_only_published_addresses_are_collected():
    def facts(data):
        return extract_profile(Response(200, "https://e.x/bob", "https://e.x/bob", json.dumps(data)), "bob").facts
    assert facts({"username": "bob", "bio": "write to hi@bob.net"})["email"] == "hi@bob.net"
    assert "email" not in facts({"username": "bob", "bio": "hello"})
    assert "email" not in facts([{"username": "eve", "email": "eve@e.net"}, {"username": "bob", "bio": "x"}])


# Pictures

def hit(site, avatar, confidence=Confidence.CONFIRMED):
    return Result("bob", site, "https://x", Status.FOUND, confidence=confidence, metadata={"avatar": avatar})


def test_picture_selection():
    results = [hit("A", "https://i.test/1"), hit("B", "https://i.test/1"), hit("Roblox", "https://i.test/2"),
               hit("Scratch", "https://i.test/4"), hit("C", "https://i.test/3", Confidence.PROBABLE)]
    assert [r.site for r, _ in photos.profile_pictures(results)] == ["A"]


def test_download_checks_content_and_host(tmp_path):
    def handler(request):
        return httpx.Response(200, content=PNG if request.url.path == "/ok" else b"<html>")

    pictures = [(hit("../A/B", ""), "https://i.test/ok"), (hit("C", ""), "https://i.test/page"),
                (hit("D", ""), "http://127.0.0.1/ok"), (hit("E", ""), "http://localhost/ok")]
    saved = asyncio.run(photos.download(pictures, tmp_path / "photos",
                                        transport=httpx.MockTransport(handler)))
    assert [p.name for p in saved] == ["A_B_bob.png"] and saved[0].parent == tmp_path / "photos"


@pytest.mark.parametrize("answer,expected", [("y", 1), ("n", 0)])
def test_pictures_need_consent(monkeypatch, tmp_path, answer, expected):
    calls = []

    async def fake(pictures, directory, **_):
        calls.append(directory)
        return []

    monkeypatch.setattr(cli_search, "download", fake)
    monkeypatch.setattr(common, "is_interactive", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    args = argparse.Namespace(photos=False, no_photos=False)
    cli_search._offer_pictures(args, [hit("A", "https://i.test/1")], tmp_path, [])
    assert len(calls) == expected


def test_pictures_in_embed_pages():
    from osintpeek.photos import picture_in_page

    tiktok = r'{"userInfo":{"id":"7","avatarThumbUrl":"https://p.example/a~c5:100.jpeg?x=1\u0026y=2"}}'
    assert picture_in_page(tiktok, "jane") == "https://p.example/a~c5:100.jpeg?x=1&y=2"
    instagram = r'"{\"context\":{\"username\":\"jane\",\"profile_pic_url\":\"https:\\\/\\\/c.example\\\/j.jpg\"'
    assert picture_in_page(instagram, "Jane") == "https://c.example/j.jpg"
    assert picture_in_page('{"image_medium_url":"https://c.example/k.jpg","username":"jane"}', "jane")
    others = '{"username":"bob","image_medium_url":"https://c.example/bob.jpg"},{"username":"jane"}'
    assert picture_in_page(others, "jane") == ""
