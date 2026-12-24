"""The window of `--by-hand`. `by_hand.py` runs this file as a separate program, because PySide6 is
often installed for the system's Python only. So it imports nothing from osintpeek.

Each line on stdin is an order and gets one line as its answer: what the page shows now.
"""

from __future__ import annotations

import json
import signal
import sys
import threading
from urllib.parse import unquote, urlsplit

try:
    from PySide6.QtCore import QObject, Qt, QUrl, Signal
    from PySide6.QtNetwork import QNetworkProxy
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
except ImportError:
    sys.exit(3)

WORLD = 1  # the page itself cannot see what runs here
LEAVE = "window.left = true"  # marks the page before, which stays until the next one answers
LOOK = """(() => { const n = performance.getEntriesByType('navigation')[0] || {};
return JSON.stringify({failed: location.protocol === 'chrome-error:',
ready: document.readyState !== 'loading' && location.protocol !== 'about:' && !window.left,
status: n.responseStatus || 0, url: location.href,
html: document.documentElement ? document.documentElement.outerHTML.slice(0, 2000000) : ''}); })()"""


class Orders(QObject):
    came = Signal(str)
    ended = Signal()

    def read(self) -> None:
        for line in sys.stdin:
            self.came.emit(line)
        self.ended.emit()


class Window(QWidget):
    def __init__(self, start: dict) -> None:
        super().__init__()
        self.site, self.skipped, self.stopped, self.page = "", False, False, None
        self.setWindowTitle("OsintPeek")
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if start["right_to_left"]
                                else Qt.LayoutDirection.LeftToRight)
        self.text = QLabel(wordWrap=True)
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        skip, stop = QPushButton(start["skip"]), QPushButton(start["stop"])
        skip.clicked.connect(self.skip)
        stop.clicked.connect(self.close)
        bar = QHBoxLayout()
        bar.addWidget(self.text, 1)
        bar.addWidget(skip)
        bar.addWidget(stop)
        self.view = QWebEngineView()
        box = QVBoxLayout(self)
        box.addLayout(bar)
        box.addWidget(self.view, 1)
        self.resize(1000, 760)

    def skip(self) -> None:
        self.skipped = True
        self.hide()

    def closeEvent(self, event) -> None:
        self.stopped = True
        event.accept()

    def obey(self, line: str) -> None:
        order = json.loads(line)
        if "open" in order:
            if order["site"] != self.site:  # no cookies are shared between sites, and none are kept
                old = self.page
                self.profile = QWebEngineProfile(self.view)
                self.profile.setHttpAcceptLanguage("en-US,en")  # the rules know the English pages
                self.page = QWebEnginePage(self.profile, self.view)
                self.page.newWindowRequested.connect(lambda request: self.page.setUrl(request.requestedUrl()))
                self.view.setPage(self.page)
                if old:
                    old.deleteLater()
                self.site = order["site"]
            self.skipped = False
            self.page.runJavaScript(LEAVE, WORLD)
            self.page.load(QUrl(order["open"]))
        if "show" in order:
            # The name of a site is often Latin, which would turn an Arabic sentence round.
            self.text.setText(("\u200f" if self.layoutDirection() == Qt.LayoutDirection.RightToLeft else "")
                              + order["show"])
            self.show()
            self.raise_()
            self.activateWindow()
        if "hide" in order:
            self.hide()
        if self.stopped or self.skipped:
            answer({"stopped": self.stopped, "skipped": self.skipped})
        else:
            self.page.runJavaScript(LOOK, WORLD, lambda found: answer(json.loads(found or "{}")))


def answer(what: dict) -> None:
    print(json.dumps(what), flush=True)  # plain ASCII, whatever the console speaks


def use_proxy(url: str) -> None:
    parts = urlsplit(url)
    kind = QNetworkProxy.ProxyType.Socks5Proxy if parts.scheme.startswith("socks") else \
        QNetworkProxy.ProxyType.HttpProxy
    port = parts.port or (1080 if parts.scheme.startswith("socks") else 80)
    QNetworkProxy.setApplicationProxy(QNetworkProxy(kind, parts.hostname, port, unquote(parts.username or ""),
                                                    unquote(parts.password or "")))


def main() -> int:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C reaches by_hand.py, which ends us
    start = json.loads(sys.stdin.readline())
    app = QApplication(["osintpeek"])
    app.setDesktopFileName("osintpeek")
    app.setQuitOnLastWindowClosed(False)
    if start["proxy"]:
        use_proxy(start["proxy"])
    window, orders = Window(start), Orders()
    orders.came.connect(window.obey)
    orders.ended.connect(app.quit)
    threading.Thread(target=orders.read, daemon=True).start()
    answer_ready()
    code = app.exec()
    window.view.setPage(None)
    if window.page:  # pages must go before their profile
        window.page.deleteLater()
    app.processEvents()
    return code


def answer_ready() -> None:
    print("ready", flush=True)


if __name__ == "__main__":
    sys.exit(main())
