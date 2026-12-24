"""Search templates: every one gives a clean query, whatever is left empty."""

import itertools
from urllib.parse import parse_qs, urlsplit

import pytest

from osintpeek import cli, dorks, i18n, ui_app


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / name.lower()))
    monkeypatch.chdir(tmp_path)
    i18n.set_language("en")


VALUES = {"city": "New York", "domain": "https://example.com/", "platform": "instagram.com", "filetype": ".pdf"}


@pytest.mark.parametrize("name", dorks.PRESETS)
def test_every_template_with_every_choice_of_fields(name):
    for size in range(5):
        for given in itertools.combinations(VALUES, size):
            query = dorks.fill(dorks.PRESETS[name], {"target": "Jane Doe", **{k: VALUES[k] for k in given}})
            assert '"Jane Doe"' in query and query.count('"') % 2 == 0 and query.count("(") == query.count(")")
            assert not any(bad in query for bad in ('""', "{", "}", "()", "site: ", "filetype: ", "https://"))
            assert not query.endswith((":", "-", "OR"))


def test_values_cannot_change_the_search():
    assert dorks.fill('"{target}" {city}', {"target": 'a" OR "b', "city": "{domain}"}) == '"a OR b" {domain}'


def test_links_carry_the_query():
    query, links = dorks.search('"{target}" site:{domain}', {"target": "جين & co", "domain": "a.org"})
    assert query == '"جين & co" site:a.org' and set(links) == {"Google", "Bing", "DuckDuckGo", "Yandex"}
    assert parse_qs(urlsplit(links["Google"]).query)["q"] == [query]


@pytest.mark.parametrize("template, target", [
    ("{nope} {target}", "x"), ("{target}", ""), ("no field", "x"), ("{}", "x")])
def test_bad_templates(template, target):
    with pytest.raises(ValueError):
        dorks.fill(template, {"target": target})


def test_own_templates(tmp_path):
    app = ui_app.App(tmp_path)
    try:
        app.dork_save({"name": "Mine", "template": '"{target}" site:{domain}'})
        assert app.init({})["dorks"][-1] == {"name": "Mine", "template": '"{target}" site:{domain}', "own": True}
        with pytest.raises(ValueError):
            app.dork_save({"name": "Bad", "template": "{nope}"})
        assert app.dorks({"text": "jane", "template": '"{target}" site:{domain}', "domain": "a.org"})["query"] == \
            '"jane" site:a.org'
        assert not any(d["own"] for d in app.dork_save({"name": "Mine", "template": ""})["dorks"])
    finally:
        app.cleanup()


def test_command_line(capsys):
    assert cli.main(["links", "Jane Doe"]) == 0
    plain = capsys.readouterr().out
    assert "Without its own site" not in plain
    assert cli.main(["links", "Jane Doe", "--domain", "a.org", "--filetype", "pdf"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(plain.rstrip("\n")) and "filetype:pdf" in out and "On one platform" not in out
    assert cli.main(["links", "jane", "--template", "inurl:{target}"]) == 0
    assert "inurl:jane" in capsys.readouterr().out
    assert cli.main(["links", "jane", "--template", "{x}"]) == 2
