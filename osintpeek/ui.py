"""The graphical interface: a small web server that only this computer can use.

Long work runs as the ordinary command line in a child process, so the interface
finds exactly what the terminal does. Results stay in a private temporary folder
and are gone after closing, unless the user saves them.

Pages from the internet could try to talk to a local server. Hence every request
needs the cookie that the start link sets, the Host header must be ours, and
changes need a header that other sites cannot send.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import common, i18n, setup
from .browser import BrowserUnavailable
from .common import console
from .i18n import failure, t
from .net import FetchError, ProxyError
from .sites import SiteError
from .ui_app import App
from .ui_window import close_window, install_shortcut, open_window, window_works

IDLE_LIMIT = 900  # seconds without any request after which a forgotten server ends

MAX_BODY, MAX_UPLOAD = 1_000_000, 42_000_000  # an uploaded document grows by a third on its way

PAGES = ("index.html", "style.css", "graph.js", "land.js", "map.js", "core.js", "pages.js", "views.js", "files.js",
         "app.js")
_TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
          ".csv": "text/csv", ".dot": "text/plain", ".png": "image/png", ".jpg": "image/jpeg",
          ".gif": "image/gif", ".md": "text/markdown", ".txt": "text/plain", ".cypher": "text/plain",
          ".ndjson": "application/x-ndjson", ".graphml": "application/xml", ".pdf": "application/pdf",
          ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          ".webp": "image/webp", ".avif": "image/avif"}

WINDOWS = sys.platform == "win32"


class Handler(BaseHTTPRequestHandler):
    app: App
    protocol_version = "HTTP/1.1"
    server_version = "osintpeek"
    sys_version = ""

    def log_message(self, *_args) -> None:
        pass

    def _send(self, status: int, body: bytes, kind: str, **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", f"{kind}; charset=utf-8" if kind.startswith("text/") else kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status: int = 200) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json")

    def _allowed(self) -> bool:
        port = self.server.server_address[1]
        ours = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        cookie = f"osintpeek_{port}={self.app.token}"
        cookies = [c.strip() for c in (self.headers.get("Cookie") or "").split(";")]
        return (self.headers.get("Host") in ours and (not origin or urlsplit(origin).netloc in ours)
                and any(secrets.compare_digest(c.encode(), cookie.encode()) for c in cookies))

    def _call(self, name: str, params: dict) -> None:
        try:
            self._json(getattr(self.app, name)(params))
        except (ValueError, ProxyError, SiteError, FetchError, BrowserUnavailable, sqlite3.Error) as exc:
            self._json({"error": failure(str(exc)) if isinstance(exc, FetchError) else str(exc)}, 400)
        except OSError as exc:
            self._json({"error": f"{t('error')}: {exc}"}, 500)
        except Exception as exc:  # a fault of ours: the page says so, the terminal shows where
            traceback.print_exc()
            self._json({"error": f"{t('error')}: {type(exc).__name__}: {exc}"}, 500)

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        port = self.server.server_address[1]
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/" and secrets.compare_digest(query.get("token", "").encode(), self.app.token.encode()) \
                and self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
            cookie = f"osintpeek_{port}={self.app.token}; HttpOnly; SameSite=Strict; Path=/"
            return self._send(303, b"", "text/plain", Location="/", Set_Cookie=cookie)
        if not self._allowed():
            return self._send(403, t("Open the interface with the command: osintpeek ui").encode(), "text/plain")
        self.app.last_request = time.monotonic()
        if url.path.startswith("/api/"):
            name = url.path.removeprefix("/api/")
            return self._call(name, query) if name in App.GET else self._json({"error": "?"}, 404)
        if url.path.startswith("/preview/"):
            picture = self.app.preview(*(url.path.split("/") + ["", ""])[2:4])
            return self._send(200, picture[1], _TYPES["." + picture[0]]) if picture \
                else self._send(204, b"", "text/plain")
        if url.path.startswith("/files/"):
            return self._file(unquote(url.path))
        name = "index.html" if url.path == "/" else url.path.removeprefix("/")
        if name not in PAGES:
            return self._send(404, b"", "text/plain")
        body = resources.files("osintpeek").joinpath("webui", name).read_bytes()
        self._send(200, body, _TYPES[Path(name).suffix], Content_Security_Policy=(
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
            "connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"))

    def _file(self, path: str) -> None:
        """/files/<job>/<file>, limited to what a scan writes."""
        _, _, number, *rest = path.split("/")
        job, name = self.app.jobs.get(number), "/".join(rest)
        if not job or not job.folder or not re.fullmatch(
                r"report\.(html|json|csv|xlsx|md|txt|ndjson|pdf)|"
                r"graph\.(json|dot|cypher|graphml)|(photos|screenshots)/[^/\\]+", name) \
                or Path(name).suffix not in _TYPES or not (job.folder / name).is_file():
            return self._send(404, b"", "text/plain")
        extra = {}
        if name.endswith(".html"):
            # The report quotes strangers' pages, so it gets no access to this interface.
            extra["Content_Security_Policy"] = "sandbox allow-scripts allow-downloads allow-popups " \
                                               "allow-popups-to-escape-sandbox"
        elif "/" not in name:
            extra["Content_Disposition"] = f'attachment; filename="{name}"'
        self._send(200, (job.folder / name).read_bytes(), _TYPES[Path(name).suffix], **extra)

    def _discard(self, size: int) -> None:
        """Closing while the page still sends would lose the answer that it has not read yet."""
        self.connection.settimeout(3)
        with contextlib.suppress(OSError):
            while size > 0 and (part := self.rfile.read(min(size, 1 << 16))):
                size -= len(part)

    def do_POST(self) -> None:
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        name = self.path.removeprefix("/api/")
        allowed = self._allowed() and self.headers.get("X-OsintPeek") == "1"
        if not 0 <= size <= (MAX_UPLOAD if allowed and name == "document" else MAX_BODY):
            self.close_connection = True
            self._json({"error": t("This file is too large") if name == "document" else "?"}, 413)
            if allowed:
                self._discard(min(size, 4 * MAX_UPLOAD))
            return None
        body = self.rfile.read(size)
        if not allowed:
            return self._json({"error": "403"}, 403)
        self.app.last_request = time.monotonic()
        if name not in App.POST:
            return self._json({"error": "?"}, 404)
        try:
            params = json.loads(body or b"{}")
        except ValueError:
            params = None
        if not isinstance(params, dict):
            return self._json({"error": "?"}, 400)
        self._call(name, params)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):  # a closed tab is no error
            super().handle_error(request, client_address)


def make_server(base: Path, port: int = 0) -> tuple[Server, App]:
    app = App(base)
    server = Server(("127.0.0.1", port), type("BoundHandler", (Handler,), {"app": app}))
    app.server = server
    return server, app


def _stop_with(window: subprocess.Popen, app: App) -> None:
    window.wait()
    app.server.shutdown()


def _stop_when_forgotten(app: App) -> None:
    while time.monotonic() - app.last_request < IDLE_LIMIT \
            or any(j.status == "running" for j in list(app.jobs.values())):
        time.sleep(5)
    app.server.shutdown()


def _care(app: App) -> None:
    time.sleep(120)  # not while somebody is starting a search
    while True:
        with contextlib.suppress(Exception):  # a missed test is no reason to disturb anybody
            app.care_for_sites()
        time.sleep(1800)


def cmd_ui(args) -> int:
    base = Path.cwd()
    if args.check:
        window = window_works()
        for name, there in ((t("Program window"), window), (t("Pictures"), setup.pictures_work()),
                            (t("Browser for blocked sites and screenshots"), setup.browser_works())):
            console.print(f"{'✓' if there else '✗'} {name}", markup=False)
        return 0 if window else 1
    if args.install_shortcut and WINDOWS:
        console.print(t("The Windows installer makes the shortcuts."))
        return 1
    if args.install_shortcut:
        common.print_saved(install_shortcut(base))
        console.print(t("You can now start OsintPeek from the applications menu."))
        return 0
    terminal = i18n.language()
    i18n.set_language(i18n.interface_language())
    server, app = make_server(base, args.port)
    i18n.set_language(terminal)
    link = f"http://127.0.0.1:{server.server_address[1]}/?token={app.token}"
    window = None if args.browser or args.no_open else open_window(link)
    if window:
        console.print(t("OsintPeek is open in its own window."))
    else:
        if not args.browser and not args.no_open:
            console.print(t("The program window needs PySide6: {command}",
                                command="pip install 'osintpeek[app]'"), markup=False)
        console.print(t("Open this link:") if args.no_open else
                          t("The interface is open in your browser. If not, open this link:"))
        console.print(link, highlight=False, soft_wrap=True)
    console.print(t("Press Ctrl+C to close it."))
    i18n.set_language(i18n.interface_language())
    console.quiet = True  # functions shared with the terminal would print here
    if not window and not args.no_open:
        threading.Thread(target=webbrowser.open, args=(link,), daemon=True).start()
    threading.Thread(target=_stop_with if window else _stop_when_forgotten,
                     args=(window, app) if window else (app,), daemon=True).start()
    threading.Thread(target=_care, args=(app,), daemon=True).start()
    # Closing the terminal window must not leave scans and temporary results behind.
    endings = [getattr(signal, n) for n in ("SIGTERM", "SIGHUP") if hasattr(signal, n)]
    previous = [signal.signal(s, lambda *_: threading.Thread(target=server.shutdown).start()) for s in endings]
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for number, handler in zip(endings, previous, strict=True):
            signal.signal(number, handler)
        if window:
            close_window(window)
        app.cleanup()
        server.server_close()
        console.quiet = False
    return 0
