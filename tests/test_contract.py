"""What other programs may rely on, on every system: exit codes, JSON, CSV, folders and log files."""

import asyncio
import json
import logging
import os
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from osintpeek import __version__, cli, common, doctor, files, i18n, sites
from osintpeek.cli_parser import build_parser
from osintpeek.models import Confidence, Result, Status
from osintpeek.net import FetchError, HttpFetcher, describe
from osintpeek.report import write_reports
from osintpeek.sites import Site

SITE = Site("Example", "https://example.test/{username}")


@pytest.fixture(autouse=True)
def own_folders(tmp_path, monkeypatch):
    for name in ("CONFIG", "DATA"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(tmp_path / name.lower()))
    monkeypatch.chdir(tmp_path)
    i18n.set_language("en")


def caused(error, cause):
    try:
        raise error from cause
    except Exception as exc:
        return exc


# Reports

RESULTS = [
    Result("jane", "Forum", "https://forum.test/jane", Status.FOUND, "forum", Confidence.CONFIRMED, 95, 200,
           ["control_absent"], {"title": "=1+1", "avatar": ""}, facts={"name": "جين", "bio": 'a "b", c'},
           links=[{"site": "X", "username": "jane", "url": "https://x.test/jane"}], keywords=["k"]),
    Result("jane", "Shop", "https://shop.test/jane", Status.NOT_FOUND, http_status=404)]


def test_csv_is_the_same_to_the_byte(tmp_path):
    [path] = write_reports(RESULTS, {}, tmp_path, ["csv"])
    assert path.read_bytes().decode("utf-8") == (
        "username,site,category,status,confidence,score,url,http_status,derived_query,name_match,title,name,"
        "description,avatar,facts,links,found_via,keywords,reasons\r\n"
        "jane,Forum,forum,found,confirmed,95,https://forum.test/jane,200,False,,'=1+1,,,,"
        '"name: جين; bio: a ""b"", c",https://x.test/jane,,k,control_absent\r\n'
        "jane,Shop,other,not_found,,0,https://shop.test/jane,404,False,,,,,,,,,,\r\n")


def test_json_is_the_same_to_the_byte(tmp_path):
    [path] = write_reports(RESULTS, {"tool": "x"}, tmp_path, ["json"])
    data = path.read_bytes()
    assert b"\r" not in data and "جين".encode() in data
    report = json.loads(data)
    assert list(report) == ["schema", "meta", "results"] and report["schema"] == 1
    assert list(report["results"][0]) == [
        "username", "site", "url", "status", "category", "confidence", "score", "http_status", "reasons",
        "metadata", "name_match", "via_browser", "facts", "links", "derived", "picture_hash", "keywords",
        "found_via"]


# Network errors have one name, whatever the system calls them

@pytest.mark.parametrize("cause, code", [
    (socket.gaierror(socket.EAI_NONAME, "Name or service not known"), "no_such_host"),
    (socket.gaierror(11001, "getaddrinfo failed"), "no_such_host"),
    (socket.gaierror(-3, "Temporary failure in name resolution"), "dns_failed"),
    (ConnectionRefusedError(111, "Connection refused"), "connection_refused"),
    (ssl.SSLCertVerificationError("expired"), "bad_certificate"),
    (OSError(113, "No route to host"), "connection_failed")])
def test_network_errors_have_one_name(cause, code):
    assert describe(caused(httpx.ConnectError("x"), cause)) == code
    assert describe(caused(httpx.ConnectError("x"), cause), "http://proxy") in (code, "proxy_failed")


def test_a_real_refusal_and_a_missing_host_have_the_same_names():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    with pytest.raises(httpx.HTTPError) as error:
        httpx.get(f"http://127.0.0.1:{port}/", timeout=10, trust_env=False)
    assert describe(error.value) == "connection_refused"


@pytest.mark.parametrize("cause, attempts", [
    (socket.gaierror(socket.EAI_NONAME, "x"), 1), (ConnectionResetError("x"), 3)])
def test_only_what_may_help_is_tried_again(cause, attempts):
    asked = []

    def answer(request):
        asked.append(request)
        raise caused(httpx.ConnectError("x"), cause)

    async def run():
        http = HttpFetcher(transport=httpx.MockTransport(answer), backoff_base=0)
        try:
            await http.fetch(SITE, "bob")
        finally:
            await http.aclose()
    with pytest.raises(FetchError):
        asyncio.run(run())
    assert len(asked) == attempts


def test_one_connection_that_cannot_be_closed_does_not_keep_the_others_open():
    async def run():
        http, closed = HttpFetcher(transport=httpx.MockTransport(lambda r: httpx.Response(200))), []
        for host in ("a", "b", "c"):
            await http.fetch(Site(host, f"https://{host}.test/{{username}}"), "bob")

        async def broken():
            raise OSError("x")

        for n, session in enumerate(http._sessions.values()):
            close = session.client.aclose
            session.client.aclose = broken if n == 0 else lambda close=close: closed.append(1) or close()
        await http.aclose()
        return len(closed)
    assert asyncio.run(run()) == 2


# Exit codes: 0 done, 1 something failed, 2 wrong input, 130 stopped

def test_exit_codes(monkeypatch, capsys):
    assert cli.main(["links", "bob"]) == 0
    assert cli.main(["phone", "+999 1"]) in (1, 2)
    assert cli.main(["search", "bob", "--only", "Nope"]) == 2
    with pytest.raises(SystemExit) as wrong:
        cli.main(["search", "--nonsense"])
    assert wrong.value.code == 2
    capsys.readouterr()
    assert cli.main(["search", "-f", "missing list.txt"]) == 2
    out = capsys.readouterr()
    assert not out.out and "missing list.txt" in out.err and "Check the path" in out.err

    def stop(*_):
        raise KeyboardInterrupt
    monkeypatch.setattr(common, "proxies_from", stop)
    assert cli.main(["email", "a@example.com"]) == 130

    def offline(*_):
        raise httpx.ConnectError("x")
    monkeypatch.setattr(common, "proxies_from", offline)
    assert cli.main(["email", "a@example.com"]) == 1
    assert "osintpeek doctor" in capsys.readouterr().err


# Files

def test_a_file_is_replaced_completely_or_not_at_all(tmp_path, monkeypatch):
    path = tmp_path / "a" / "b.json"
    files.write_file(path, "one\n")
    files.write_file(path, "two\n")
    assert path.read_bytes() == b"two\n"
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600

    def refuse(*_):
        raise PermissionError(13, "in use")
    monkeypatch.setattr(files.os, "replace", refuse)
    monkeypatch.setattr(files.time, "sleep", lambda s: None)
    monkeypatch.setattr(files, "WINDOWS", True)
    with pytest.raises(PermissionError, match="Close it there"):
        files.write_file(path, "three")
    assert path.read_bytes() == b"two\n" and [p.name for p in path.parent.iterdir()] == ["b.json"]


def test_the_folders_of_the_earlier_name_are_kept(tmp_path):
    base = tmp_path / "config"
    assert files.config_dir() == base / "osintpeek"
    files.write_file(base / "usertrace" / "config.json", '{"language": "fr"}')
    (base / "osintpeek").mkdir()  # as Qt makes for itself
    assert files.config_dir() == base / "usertrace" and i18n.saved_language() == "fr"
    i18n.save_config(ui_language="es")
    assert json.loads((base / "usertrace" / "config.json").read_text("utf-8")) == {
        "language": "fr", "ui_language": "es"}
    files.write_file(base / "osintpeek" / "config.json", "{}")
    assert files.config_dir() == base / "osintpeek"


def test_the_earlier_name_still_starts_the_program():
    code = "import usertrace.api, osintpeek.api; assert usertrace.api.search is osintpeek.api.search"
    subprocess.run([sys.executable, "-c", code], check=True, env=_env())
    shown = subprocess.run([sys.executable, "-m", "usertrace", "--version"], check=True, env=_env(),
                           capture_output=True, text=True).stdout
    assert shown.strip() == __version__


def _env():
    root = str(Path(files.__file__).parent.parent)
    return {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [root, os.environ.get("PYTHONPATH")]))}


# Diagnosis

def test_the_log_file_names_the_cause_and_no_secrets(tmp_path):
    log = tmp_path / "logs" / "scan.log"
    args = build_parser().parse_args(["search", "bob", f"--log-file={log}"])
    cli._start_log(args)

    def answer(request):
        raise caused(httpx.ConnectError("mail bob@example.com"), socket.gaierror(socket.EAI_NONAME, "x"))

    async def run():
        http = HttpFetcher(proxies=["http://user:secret@proxy.test:1"], retries=1, backoff_base=0,
                           transport=httpx.MockTransport(answer))
        with pytest.raises(FetchError):
            await http.fetch(SITE, "bob")
        await http.aclose()
    try:
        asyncio.run(run())
    finally:
        cli._start_log(build_parser().parse_args(["links", "x"]))
    text = log.read_text("utf-8")
    assert f"osintpeek {__version__}" in text and "attempt 2 of 2 failed" in text and "proxy.test:1" in text
    assert "secret" not in text and "bob@example.com" not in text
    assert not logging.getLogger("osintpeek").handlers


@pytest.fixture
def parts(monkeypatch):
    from osintpeek import ui_window
    monkeypatch.setattr(ui_window, "window_works", lambda: False)
    monkeypatch.setattr(doctor.setup, "browser_works", lambda: True)


def test_doctor(parts, monkeypatch, capsys):
    assert cli.main(["--lang", "ar", "doctor", "--offline", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True and list(report["checks"][0]) == ["name", "status", "detail", "solution"]
    found = {c["name"]: c["status"] for c in report["checks"]}
    assert found["Python"] == found["Libraries"] == found["Working folder"] == "ok"
    assert found["Program window"] == "warning"  # optional parts are no failure
    assert not list(Path.cwd().glob(".osintpeek*"))

    def offline(*_, **__):
        raise caused(httpx.ConnectError("x"), socket.gaierror(-3, "x"))
    monkeypatch.setattr(doctor.httpx, "head", offline)
    assert cli.main(["--lang", "en", "--doctor"]) == 1
    out = capsys.readouterr().out
    assert "✗ Connection: site lists" in out and "Check the connection, the firewall" in out


def test_doctor_speaks_every_language(parts, monkeypatch):
    monkeypatch.setattr(doctor, "LIBRARIES", ("missing-library",))
    source = Path(doctor.__file__).read_text("utf-8")
    texts = {text for c in doctor.examine(offline=True) for text in (c.name, c.solution)} - {"", "Python"}
    texts |= {"Connection", *doctor.CONNECTIONS} | {part for part in (
        "This disk is almost full.", "Download the lists again: osintpeek sites update") if part in source}
    codes = {"timeout", "bad_certificate", "tls_failed", "proxy_failed", "no_such_host", "dns_failed",
             "too_many_redirects", "bad_address", "connection_refused", "connection_failed", "connection_lost",
             "bad_answer", "all_proxies_failing"}
    for language in set(i18n.LANGUAGES) - {"en"}:
        assert not (texts | codes) - set(i18n.load_table(language)), language


def test_a_folder_that_cannot_be_written_to_is_only_a_warning(monkeypatch):
    monkeypatch.setattr(doctor, "_folder", lambda name, folder: doctor.Check(name, "error", "x", "y"))
    check = doctor._working_folder()
    assert check.status == "warning" and "-o" in check.solution


def test_a_missing_site_file_is_explained_once(capsys):
    assert cli.main(["--lang", "en", "search", "alice", "--sites", "none.json"]) == 2
    text = capsys.readouterr().err
    assert text.count("none.json") == 1 and "Errno" not in text and "Check the path" in text


def test_the_age_of_the_lists_is_never_negative(tmp_path, monkeypatch):
    monkeypatch.setattr(sites, "user_sites_dir", lambda: tmp_path)
    assert sites.list_age() is None
    (tmp_path / "a.json").write_text("{}")
    os.utime(tmp_path / "a.json", (time.time() + 7200,) * 2)
    assert sites.list_age() == 0
