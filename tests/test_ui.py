"""The graph interface: its commands, its data and who may talk to it."""

import http.client
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from osintpeek import i18n, setup, ui, ui_app, ui_command, ui_data, ui_window
from osintpeek.cli_parser import build_parser
from osintpeek.domains import Subdomain
from osintpeek.models import Confidence, Result, Status
from osintpeek.store import Store


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    i18n.set_language("en")
    return tmp_path


@pytest.fixture
def running(base):
    server, app = ui.make_server(base)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], app
    server.shutdown()
    app.cleanup()
    server.server_close()
    assert not app.temporary.exists()


def saved_scan(folder, name="alice", sites=("GitHub", "GitLab"), status=Status.FOUND):
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"usernames": [name], "full_name": "", "sites": list(sites)}))
    store = Store(folder / "scan.db")
    for site in sites:
        r = Result(site=site, username=name, url=f"https://{site.lower()}.com/{name}", status=status)
        if status is Status.FOUND:
            r.score, r.confidence = 90, Confidence.CONFIRMED
            r.facts = {"name": "Alice <b>Doe</b>", "email": "alice@example.com"}
        store.add(r)
    store.close()
    return folder


def request(port, method, path, body=None, **headers):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request(method, path, None if body is None else json.dumps(body),
                       {k.replace("_", "-"): v for k, v in headers.items()})
    answer = connection.getresponse()
    data = answer.read()
    connection.close()
    return answer, data


def member(port, app):
    return {"Cookie": f"osintpeek_{port}={app.token}", "X_OsintPeek": "1"}


FORMS = {
    "username": {"usernames": "alice bob،carol", "depth": "full", "variants": True, "deep": True,
                 "compare_photos": True, "browser": True, "strict": True, "no_branch": True,
                 "only": "GitHub,GitLab", "exclude": "Reddit",
                 "smart": True, "year": "1990"},
    "name": {"name": "Alice Doe", "name_only": True, "depth": "normal"},
    "subdomains": {"domain": "https://Example.com/x", "username": "alice"},
    "probe": {"domain": "example.com", "authorized": True, "screenshots": True, "scope": "a.example.com"},
    "watch": {"domain": "example.com", "hours": 12}, "sites_care": {},
    "list": {"usernames": "alice\n@bob, carol\n# note\nALICE\n-x"},
    "chain": {"usernames": "jane@example.com bob", "steps": "3"}, "person": {"usernames": "bob", "hours": 6},
    "sites_update": {}, "sites_check": {},
}


@pytest.mark.parametrize("feature", FORMS)
def test_every_form_gives_a_command_the_program_accepts(feature, base):
    app = ui_app.App(base)
    app.proxies = ["socks5://127.0.0.1:9050"]
    _, argv = ui_command.build_command(feature, FORMS[feature], base / "out")
    build_parser().parse_args(argv + app._network(argv))
    app.cleanup()


@pytest.mark.parametrize("feature, form", [
    ("username", {"usernames": "--output=/etc"}), ("username", {"usernames": "bob --no-save"}),
    ("username", {"usernames": ""}), ("username", {"usernames": "bob", "only": "-x"}),
    ("name", {"name": "a\nb"}), ("subdomains", {"domain": "not a domain"}),
    ("probe", {"domain": "example.com"}), ("probe", {"domain": "example.com", "authorized": "yes"}),
    ("watch", {"domain": "example.com", "hours": 0.1}), ("purge", {}),
])
def test_bad_forms_are_refused(feature, form, base):
    with pytest.raises(ui_command.BadRequest):
        ui_command.build_command(feature, form, base / "out")


def test_only_the_opened_page_may_talk_to_the_server(running):
    port, app = running
    good = member(port, app)
    assert request(port, "GET", "/api/init", **good)[0].status == 200
    assert request(port, "GET", "/api/init")[0].status == 403
    assert request(port, "GET", "/?token=wrong")[0].status == 403
    assert request(port, "GET", "/api/init", **good, Host=f"evil.example:{port}")[0].status == 403
    assert request(port, "GET", f"/?token={app.token}", Host="evil.example")[0].status == 403
    for origin in ("https://evil.example", "null"):
        assert request(port, "POST", "/api/quit", {}, **good, Origin=origin)[0].status == 403
    assert request(port, "POST", "/api/quit", {}, Cookie=good["Cookie"])[0].status == 403
    assert request(port, "GET", "/api/quit", **good)[0].status == 404
    assert request(port, "POST", "/api/cleanup", {}, **good)[0].status == 404
    entry = request(port, "GET", f"/?token={app.token}")[0]
    assert entry.status == 303 and "HttpOnly; SameSite=Strict" in entry.headers["Set-Cookie"]


def test_a_saved_scan_can_be_opened_compared_copied_and_deleted(running, base):
    port, app = running
    good = member(port, app)
    old = saved_scan(base / "results/old", status=Status.NOT_FOUND)
    saved_scan(base / "results/new")

    def call(name, body):
        answer, data = request(port, "POST", f"/api/{name}", body, **good)
        return answer.status, json.loads(data)

    assert {s["folder"] for s in json.loads(request(port, "GET", "/api/saved", **good)[1])} == {"old", "new"}
    job = call("open", {"folder": "new"})[1]
    assert call("open", {"folder": "new"})[1]["id"] == job["id"]  # not listed twice
    data = json.loads(request(port, "GET", f"/api/data?job={job['id']}", **good)[1])
    assert len(data["rows"]) == 2 and data["kind"] == "people"
    ids = {n["id"] for n in data["graph"]["nodes"]}
    assert {r["id"] for r in data["rows"]} <= ids  # table and graph point at the same things
    assert all(e["source"] in ids and e["target"] in ids for e in data["graph"]["edges"])

    assert call("diff", {"old": "old", "new": "new"})[1]["changes"]
    copy = call("export", {"folder": "new", "redact": True})[1]["path"]
    assert "alice@example.com" not in "".join(p.read_text() for p in type(old)(copy).iterdir())

    for bad in ("..", "../results/old", "/etc", "", "missing"):
        assert call("open", {"folder": bad})[0] == 400
        assert call("delete", {"folder": bad})[0] == 400
    assert call("delete", {"folder": "old"})[0] == 200 and not old.exists()


def test_files_are_limited_to_what_a_scan_writes(running, base):
    port, app = running
    good = member(port, app)
    folder = saved_scan(base / "results/one")
    (folder / "report.html").write_text("<script>1</script>")
    job = app.open({"folder": "one"})["id"]
    answer, _ = request(port, "GET", f"/files/{job}/report.html", **good)
    policy = answer.headers["Content-Security-Policy"]
    assert answer.status == 200 and "sandbox" in policy and "allow-same-origin" not in policy
    for path in ("scan.db", "run.json", "photos/../run.json", "photos/%2e%2e/run.json", "../one/run.json",
                 "photos/x.svg"):
        assert request(port, "GET", f"/files/{job}/{path}", **good)[0].status == 404


def wait(condition):
    for _ in range(100):
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError("took too long")


def test_a_scan_is_temporary_until_it_is_saved(running, base, monkeypatch):
    port, app = running
    monkeypatch.setattr(ui_app, "_CHILD", """if True:
        import sys, pathlib, json
        folder = pathlib.Path(next(a for a in sys.argv if a.startswith("--output=")).split("=", 1)[1])
        folder.mkdir()
        (folder / "run.json").write_text(json.dumps({"usernames": ["alice"], "sites": ["GitHub"]}))
        print("hello"); print("saved", folder)""")
    first, second = (app.run({"feature": "username", "params": {"usernames": "alice"}})["id"] for _ in "ab")
    wait(lambda: all(j.status == "done" for j in app.jobs.values()))
    assert app.jobs[first].log == ["hello"]  # "saved" would be misleading here
    assert not (base / "results").exists()
    path = app.save({"job": first})["path"]
    assert path.startswith(str(base / "results")) and app.jobs[first].saved
    folder = app.jobs[second].folder
    app.close({"job": second})
    app.close({"job": first})
    assert not folder.exists() and type(folder)(path).exists()


def test_stop_ends_a_running_scan(running, monkeypatch):
    port, app = running
    monkeypatch.setattr(ui_app, "_CHILD", """if True:
        import signal, sys, time
        signal.signal(signal.SIGINT, signal.default_int_handler)
        print("ready")
        try: time.sleep(60)
        except KeyboardInterrupt: sys.exit(130)""")
    number = app.run({"feature": "username", "params": {"usernames": "alice"}})["id"]
    with pytest.raises(ui_command.BadRequest):
        app.save({"job": number})
    wait(lambda: app.jobs[number].log)
    app.stop({"job": number})
    wait(lambda: app.jobs[number].status == "stopped")


def test_settings(running):
    port, app = running
    with pytest.raises(ui_command.BadRequest):
        app.network({"concurrency": 0, "rate": 2})
    with pytest.raises(ValueError):
        app.network({"concurrency": 10, "rate": 2, "proxies": "ftp://x"})
    for wrong in ("nonsense", "http://127.0.0.1:1"):  # a word, and an address where nothing listens
        with pytest.raises(ValueError):
            app.network({"concurrency": 10, "rate": 2, "proxies": wrong})
    assert not app.proxies
    assert app.network({"concurrency": 10, "rate": 1, "proxies": f"http://127.0.0.1:{port}"}) == {"proxies": 1}
    assert app.network({"concurrency": 10, "rate": 1}) == {"proxies": 1}
    name = app.init({})["sources"][0]["name"]
    app.source({"name": name, "on": False})
    assert not app.init({})["sources"][0]["on"]
    app.source({"name": name, "on": True})
    assert app.init({})["sources"][0]["on"]
    assert app.language({"code": "fr"})["strings"]["Save"] == "Enregistrer"
    i18n.set_language("en")


def test_theme_is_remembered(running):
    _, app = running
    app.theme({"name": "dark"})
    assert app.init({})["theme"] == "dark"
    app.theme({"name": "device"})
    assert app.init({})["theme"] == "device"
    with pytest.raises(ui_command.BadRequest):
        app.theme({"name": "<x>"})


def fake_window(base, monkeypatch, code):
    """Replaces window.py; the real one needs PySide6."""
    (base / "window.py").write_text(code)
    monkeypatch.setattr(ui_window, "__file__", str(base / "ui.py"))
    monkeypatch.setattr(Path, "exists", lambda path: False)  # no second Python to try


def test_window_gets_the_link_privately_and_ends_with_the_program(base, monkeypatch):
    fake_window(base, monkeypatch, "import sys\n"
                "line = sys.stdin.readline()\nassert 'token=abc' in line and 'abc' not in str(sys.argv)\n"
                "print('ready', flush=True)\nsys.stdin.read()\n")
    window = ui_window.open_window("http://127.0.0.1:1/?token=abc")
    assert window.poll() is None
    ui_window.close_window(window)
    assert window.returncode == 0


def test_no_window_without_pyside(base, monkeypatch):
    fake_window(base, monkeypatch, "raise SystemExit(3)")
    assert ui_window.open_window("http://127.0.0.1:1/?token=abc") is None


@pytest.mark.skipif(ui.WINDOWS, reason="has its own installer")
def test_the_installed_program_is_started_repaired_and_removed_by_its_installer(base, monkeypatch, running):
    port, app = running
    started = []
    monkeypatch.setattr(setup.subprocess, "Popen", lambda argv, **k: started.append(argv))
    monkeypatch.setattr(app, "quit", lambda p: {})
    with pytest.raises(ui_command.BadRequest):
        app.remove({})  # a copy that no installer made
    own = base / 'a "b"'
    (own / "venv").mkdir(parents=True)
    for name in (".osintpeek-app", "osintpeek-linux.run"):
        (own / name).touch()
    monkeypatch.setattr(sys, "prefix", str(own / "venv"))
    monkeypatch.setenv("XDG_DATA_HOME", str(base / "data"))
    assert f'Exec=sh "{base}/a \\"b\\"/start"' in ui_window.install_shortcut(base).read_text()
    app.remove({})
    assert started == [["sh", str(own / "osintpeek-linux.run"), "--uninstall", "--gui",
                        "--sure", "--lang", i18n.language()]]


def test_only_known_helpers_can_be_installed(base):
    _, argv = ui_command.build_command("setup", {"parts": ["browser", "--index-url=x"]}, base)
    assert argv == ["setup", "browser"]
    with pytest.raises(ui_command.BadRequest):
        ui_command.build_command("setup", {"parts": ["evil"]}, base)


@pytest.mark.skipif(ui.WINDOWS, reason="has its own installer")
def test_shortcut(base, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(base / "data"))
    text = ui_window.install_shortcut(base).read_text()
    assert "-m osintpeek ui" in text and f"Path={base}" in text


def test_thousands_of_dead_names_stay_out_of_the_graph(base):
    store = Store(base / "scan.db")
    for i in range(ui_data.GRAPH_LIMIT + 5):
        s = Subdomain(name=f"h{i}.example.com", state="not resolved" if i else "live")
        store.put(s.name, "subdomain", "example.com", s.state, True, s.to_dict())
    store.close()
    data = ui_data.scan_data(base, True, "1")
    assert data["left_out"] == ui_data.GRAPH_LIMIT + 4 and len(data["rows"]) == ui_data.GRAPH_LIMIT + 5
    assert len(data["graph"]["nodes"]) < 5


def test_interface_language_is_separate(running, base):
    port, app = running
    i18n.save_language("ar")
    assert i18n.interface_language() == "en"
    answer, data = request(port, "POST", "/api/language", {"code": "fr"}, **member(port, app))
    assert answer.status == 200 and json.loads(data)["language"] == "fr"
    assert i18n.interface_language() == "fr" and i18n.saved_language() == "ar"


def test_a_report_can_be_made_later_in_any_format(running, base):
    port, app = running
    folder = saved_scan(base / "results" / "one")
    job = json.loads(request(port, "POST", "/api/open", {"folder": folder.name}, **member(port, app))[1])
    for kind, name in (("xlsx", "report.xlsx"), ("graphml", "graph.graphml"), ("graph", "graph.json")):
        answer, data = request(port, "POST", "/api/report", {"job": job["id"], "format": kind},
                               **member(port, app))
        assert answer.status == 200 and json.loads(data) == {"file": name}
        assert request(port, "GET", f"/files/{job['id']}/{name}", **member(port, app))[0].status == 200
    assert request(port, "POST", "/api/report", {"job": job["id"], "format": "../x"},
                   **member(port, app))[0].status == 400
    data = json.loads(request(port, "GET", f"/api/data?job={job['id']}", **member(port, app))[1])
    assert data["overview"]["confirmed"] == 2 and data["rows"][0]["category"]


def test_profile_page_cannot_reach_the_local_network(running):
    port, app = running
    for url in (f"http://127.0.0.1:{port}/", "http://192.168.1.1/", ""):
        assert request(port, "POST", "/api/profile", {"url": url}, **member(port, app))[0].status == 400


def test_an_opened_domain_scan_is_counted(running, base):
    port, app = running
    folder = base / "results" / "dom"
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps({"domain": "a.com", "scope": ["a.com"]}))
    store = Store(folder / "scan.db")
    for name in ("a.com", "www.a.com"):
        store.put(name, "subdomain", "a.com", "live", True, Subdomain(name, [], state="live").to_dict())
    store.close()
    job = json.loads(request(port, "POST", "/api/open", {"folder": "dom"}, **member(port, app))[1])
    assert job["found"] == 2


def test_pictures_are_shown_before_they_are_saved(running, base, monkeypatch):
    port, app = running
    folder = app.temporary / "s"
    folder.mkdir()
    store = Store(folder / "scan.db")
    for site, level, avatar in (("GitHub", "confirmed", "https://a.example/x.png"), ("TikTok", "probable", ""),
                                ("Roblox", "confirmed", "https://a.example/y.png"), ("Blog", "review", "")):
        r = Result("jane", site, f"https://{site}.example/jane", Status.FOUND, "x", score=80,
                      confidence=Confidence(level), metadata={"avatar": avatar})
        store.put("jane", "account", site, "found", True, r.to_dict(), level, 80)
    store.close()
    job = ui_app.Job("7", "username", "jane", folder, False)
    app.jobs["7"] = job
    shown = app.previews({"job": "7"})
    assert {a["site"] for a in shown} == {"GitHub", "TikTok"}
    asked = []
    monkeypatch.setattr(ui_app, "picture_of", lambda r, proxy: asked.append(r.site) or ("png", b"\x89PNG"))
    key = next(a["key"] for a in shown if a["site"] == "GitHub")
    assert app.preview("7", key) == app.preview("7", key) == ("png", b"\x89PNG")
    assert asked == ["GitHub"] and not (folder / "photos").exists()
    assert app.photos({"job": "7"}) == {"found": 2, "files": ["GitHub_jane.png", "TikTok_jane.png"]}
    assert asked == ["GitHub", "TikTok"]  # the picture on the screen was not fetched again
    assert app.preview("7", "other") is None and app.preview("9", key) is None


def test_the_new_pages_get_their_data(running, tmp_path):
    port, app = running
    head = member(port, app)

    def post(name, body):
        answer, data = request(port, "POST", f"/api/{name}", body, **head)
        return answer.status, json.loads(data)

    folder = saved_scan(app.results / "one")
    store = Store(folder / "scan.db")
    store.add_changes("2026-01-01T00:00:00", [
        {"target": "GitHub: alice", "change": "new link", "old": "", "new": "x"}])
    store.close()
    (folder / "report.json").write_text(json.dumps({"meta": {"trail": [
        {"from": "a@example.com", "to": "alice", "why": "published with the address", "source": "Gravatar"}],
        "owners": [{"address": "a@example.com", "source": "Gravatar", "names": ["A"], "accounts": [],
                    "facts": {"bio": "x"}}]}}))
    status, job = post("open", {"folder": "one"})
    assert status == 200 and job["people"] and job["changes"] == 1 and not job["waiting"]
    data = json.loads(request(port, "GET", f"/api/data?job={job['id']}", **head)[1])
    assert data["changes"][0]["change"] == "new link" and data["trail"][0]["to"] == "alice"
    assert data["map"] == {"places": [], "unknown": []} and data["overview"]["activity"] == []
    assert any(e["type"] == "leads_to" for e in data["graph"]["edges"])
    assert json.loads(request(port, "GET", "/api/evidence?folder=one", **head)[1]) == {"captures": []}
    assert post("capture", {"folder": "../one"})[0] == 400
    status, capture = post("capture", {"folder": "one", "screenshots": False})
    assert status == 200 and not capture["scan"] and not capture["people"]
    app.jobs[capture["id"]].process.wait(20)
    assert "mcpServers" in json.loads(request(port, "GET", "/api/assistant", **head)[1])["config"]
    assert post("document", {"data": "!!"})[0] == 400 and post("document", {})[0] == 400
    assert post("breach", {"address": "a@example.com", "key": "0" * 32})[0] == 400  # not confirmed
    assert post("models", {"server": "http://example.com"})[0] == 400
    assert post("summary", {"job": job["id"], "model": "x", "server": "http://example.com"})[0] == 400
    assert post("explain", {"site": "no such site"})[0] == 400
    assert post("care", {"on": True}) == (200, {}) and i18n.load_config()["site_care"] is True


def test_only_a_member_may_send_a_large_file(running):
    port, app = running
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("POST", "/api/document", b"", {"Content-Length": "2000000"})
    assert connection.getresponse().status == 413
    connection.close()
    body = {"data": "A" * 1_500_000}
    assert request(port, "POST", "/api/document", body, **member(port, app))[0].status == 400
    assert request(port, "POST", "/api/links", body, **member(port, app))[0].status == 413


def test_the_site_list_is_looked_after_only_if_wanted_and_due(base, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(base / "data"))
    app = ui_app.App(base)
    started = []
    monkeypatch.setattr(app, "run", lambda p: started.append(p["feature"]))
    (base / "data/osintpeek/sites.d").mkdir(parents=True)
    assert not app.care_for_sites()
    app.care({"on": True})
    assert app.care_for_sites() and started == ["sites_care"]
    from osintpeek.sites import note_checked
    note_checked(["GitHub"])
    assert not app.care_for_sites()
    app.cleanup()


def test_a_list_of_usernames(base, tmp_path):
    title, argv = ui_command.build_command("list", {"usernames": "a\nb\nc\nd\ne\nA\n-x"}, base)
    assert title == "a, b, c, d +1" and argv[-5:] == ["a", "b", "c", "d", "e"]
    for text in ("", "# note", "\n".join(f"n{i}" for i in range(2001))):
        with pytest.raises(ui_command.BadRequest):
            ui_command.build_command("list", {"usernames": text}, base)
    folder = tmp_path / "many"
    store = Store(folder / "scan.db")
    for i in range(1600):
        store.add(Result(f"u{i}", "GitHub", f"https://github.com/u{i}", Status.FOUND, score=80,
                         confidence=Confidence.CONFIRMED))
    store.add(Result("nobody", "GitHub", "https://github.com/nobody", Status.BLOCKED))
    store.close()
    (folder / "run.json").write_text(json.dumps({"usernames": [*(f"u{i}" for i in range(1600)), "nobody"]}))
    data = ui_data.scan_data(folder, True, "1")
    assert data["rows"][0]["site"] == "GitHub" and data["rows"][0]["username"] and data["rows"][0]["facts"] == []
    assert data["left_out"] == 100 and len(data["rows"]) == 1600 and len(data["usernames"]) == 1601
    assert data["usernames"][-1] == {"username": "nobody", "refused": 1, "confirmed": 0, "probable": 0,
                                     "review": 0}


def test_the_windows_installer_removes_the_program(base, monkeypatch):
    started = []
    monkeypatch.setattr(setup, "WINDOWS", True)
    monkeypatch.setattr(setup, "UNINSTALLER", "uninstall.exe")
    monkeypatch.setattr(setup.subprocess, "Popen", lambda argv, **k: started.append(argv))
    monkeypatch.setattr(sys, "prefix", str(base / "python"))
    assert setup.installed_folder() is None
    for name in (".osintpeek-app", "uninstall.exe"):
        (base / name).touch()
    setup.remove()
    assert started == [[str(base / "uninstall.exe"), "/sure"]]
    (base / "browsers").mkdir()
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "")
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH")
    setup.use_own_browser()
    assert setup.os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(base / "browsers")


def test_the_end_of_stdin_stops_a_scan_on_windows():
    """There is no Ctrl+C for a program without a console."""
    step = 30 if ui.WINDOWS else 0.05  # only there does it wake the main thread
    # a shell that starts the tests in the background makes them ignore this signal
    code = "import signal\nsignal.signal(signal.SIGINT, signal.default_int_handler)\n" + ui_app._WINDOWS \
        + f"import time\ntry:\n print('ready', flush=True)\n while True: time.sleep({step})\n" \
        "except KeyboardInterrupt: sys.exit(130)"
    with subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        assert process.stdout.readline().strip() == b"ready"
        process.stdin.close()
        assert process.wait(10) == 130
