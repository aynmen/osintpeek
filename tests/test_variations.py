"""Variations of names: few, likely, and never the name itself."""

import asyncio
import json

import httpx
import pytest

from osintpeek import cli, i18n, ui_command
from osintpeek.net import HttpFetcher
from osintpeek.people import search_people
from osintpeek.variations import LIMIT, name_queries, name_variations, respell, to_arabic, username_variations


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / name.lower()))
    monkeypatch.chdir(tmp_path)
    i18n.set_language("en")


@pytest.mark.parametrize("name, expected", [
    ("john_doe", {"john.doe", "john-doe", "johndoe", "john_doe1", "john_doe123"}),
    ("JaneDoe", {"Jane_Doe", "Jane.Doe"}),
    ("jane1990", {"jane", "jane90", "jane_1990"}),
    ("jane_90", {"jane90", "jane", "jane1990"}),
    ("mohamed_ali", {"mohammed_ali", "muhammad_ali", "محمد_علي"}),
    ("محمد_علي", {"mohamedali", "mohamed.ali"}),
])
def test_username(name, expected):
    out = username_variations(name)
    assert expected <= set(out) and name not in out
    assert len(out) <= LIMIT and len({n.casefold() for n in out}) == len(out)


@pytest.mark.parametrize("name", ["12345", "a", "_", "", "日本", "a1", "x" * 100, "ab{c}", "...", "٣٤"])
def test_odd_usernames_do_no_harm(name):
    assert name not in username_variations(name)


def test_a_number_that_is_no_year_stays_a_number():
    assert not {n for n in username_variations("jane7777") if "77" in n and "7777" not in n}


def test_known_year():
    assert {"jane1990", "jane90"} <= set(username_variations("jane", "1990"))
    assert "janedoe1990" in name_variations("Jane Doe", "1990")


def test_full_name():
    out = name_variations("Mohamed Ali")
    assert out[0] == "mohamedali" and any(n.startswith("mohammed") for n in out) and len(out) <= LIMIT
    assert "محمد علي" in name_queries("Mohamed Ali") and name_queries("Mohamed Ali")[0] == "Mohamed Ali"
    assert name_queries("محمد علي")[1] == "Mohamed Ali"
    assert name_queries("John Smith") == ["John Smith"]
    assert name_variations("!!!") == []


def test_script():
    assert to_arabic(["Khaled", "Mandour"]) == "خالد ماندور"
    assert to_arabic(["ahmed", "alhassan"]) == "احمد الحسن"
    assert to_arabic(["john", "smith"]) == "" and to_arabic(["ahmed", "o'neil"]) == ""
    assert ["ahmad", "x"] in respell(["ahmed", "x"])


def dry(capsys, *argv):
    assert cli.main(["search", *argv, "--only", "GitHub", "--dry-run"]) == 0
    return capsys.readouterr().out


def test_off_unless_wanted(capsys):
    assert "john.doe" not in dry(capsys, "john_doe")
    assert "john.doe" in dry(capsys, "john_doe", "--smart")
    assert "mohammed" not in dry(capsys, "--name", "Mohamed Ali")
    assert "mohammed" in dry(capsys, "--name", "Mohamed Ali", "--smart")
    many = dry(capsys, *(f"user{chr(97 + i)}x" for i in range(26)), "--smart")
    assert int(many.split("Usernames: ")[1].split(" ")[0]) <= 26 + 60


def test_form(tmp_path):
    _, argv = ui_command.build_command("username", {"usernames": "a_b", "smart": True, "year": "١٩٩٠"}, tmp_path)
    assert "--smart" in argv and "--year=1990" in argv
    assert "--smart" not in ui_command.build_command("username", {"usernames": "a_b", "year": "1990"}, tmp_path)[1]
    with pytest.raises(ui_command.BadRequest):
        ui_command.build_command("name", {"name": "A B", "smart": True, "year": "90"}, tmp_path)


def test_a_name_search_accepts_every_spelling():
    def answer(request):
        if "bsky" not in request.url.host:
            return httpx.Response(429)
        actors = [{"handle": "one", "displayName": "محمد علي"}, {"handle": "two", "displayName": "Mohammed Ali"},
                  {"handle": "three", "displayName": "John Smith"}]
        return httpx.Response(200, text=json.dumps({"actors": actors}))

    async def run(spellings):
        found = []
        http = HttpFetcher(transport=httpx.MockTransport(answer), backoff_base=0, retries=0)
        await search_people(http, "Mohamed Ali", found.append, spellings=spellings)
        await http.aclose()
        return {r.username for r in found if r.confidence}, [r for r in found if not r.confidence]

    assert asyncio.run(run([]))[0] == {"two"}  # only the language in which the name was typed
    accounts, refused = asyncio.run(run(name_queries("Mohamed Ali")))
    assert accounts == {"one", "two"} and refused  # sites that refuse are named, and stop nothing
