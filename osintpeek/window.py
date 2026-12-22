"""The program window: shows the local interface without a web browser.

`ui.py` runs this file as a separate program, because PySide6 is often installed
for the system's Python only. So it imports nothing from osintpeek. The first line
on stdin says what to open; the end of stdin means that the interface has ended.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path

try:
    from PySide6.QtCore import (
        QEvent,
        QFileSystemWatcher,
        QObject,
        QProcess,
        QSettings,
        QSize,
        QStandardPaths,
        Qt,
        QTimer,
        QUrl,
        Signal,
    )
    from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QPalette, QShortcut
    from PySide6.QtWebEngineCore import (
        QWebEngineDownloadRequest,
        QWebEnginePage,
        QWebEngineProfile,
        QWebEngineScript,
    )
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication, QFileDialog, QMenu
except ImportError:
    sys.exit(3)

ANSWER_LIMIT = 3000  # ms; a page that has crashed must not keep the window open


QT_BLUE = "#308cc6"  # what Qt says when the desktop names no colour of its own
GNOME_ACCENTS = {"blue": "#3584e4", "teal": "#2190a4", "green": "#3a944a", "yellow": "#c88800",
                 "orange": "#ed5b00", "red": "#e62d42", "pink": "#d56199", "purple": "#9141ac", "slate": "#6f8396"}


def dark_palette() -> QPalette:
    role, palette = QPalette.ColorRole, QPalette()
    for colour, roles in {"#242424": (role.Window, role.AlternateBase), "#1e1e1e": (role.Base,),
                          "#353535": (role.Button, role.ToolTipBase), "#6f8396": (role.PlaceholderText,),
                          "#ffffff": (role.WindowText, role.Text, role.ButtonText, role.ToolTipText)}.items():
        for one in roles:
            palette.setColor(one, QColor(colour))
    return palette


class DesktopSettings(QObject):
    """What Qt does not follow itself: dark mode and accent colour of GNOME, and of small desktops that keep
    them in the same place (Budgie, Sway, Hyprland, i3), and the colours of LXQt."""

    changed = Signal()

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self.names = set(os.environ.get("XDG_CURRENT_DESKTOP", "").split(":"))
        self.dark, self.accent, self.monitor = False, "", None
        if "LXQt" in self.names:
            places = [os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config"),
                      *(os.environ.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(":")]
            self.files = [Path(place, "lxqt", "lxqt.conf") for place in places]
            self.files[0].parent.mkdir(parents=True, exist_ok=True)
            self.watcher = QFileSystemWatcher([str(self.files[0].parent)], self)
            self.watcher.directoryChanged.connect(self.read_lxqt)
            self.watcher.fileChanged.connect(self.read_lxqt)
            self.read_lxqt()
            return
        if self.names & {"KDE", "LXQt", "MATE", "XFCE", "X-Cinnamon"} or not shutil.which("gsettings"):
            return
        self.wait = QTimer(self, singleShot=True, interval=100)
        self.wait.timeout.connect(self.read)
        self.monitor = QProcess(self)
        self.monitor.readyReadStandardOutput.connect(self.wait.start)
        self.monitor.start("gsettings", ["monitor", "org.gnome.desktop.interface"])
        self.read()

    def read_lxqt(self) -> None:
        self.watcher.addPath(str(self.files[0]))  # again: programs replace the file when they save it
        role, found = QPalette.ColorRole, {}
        for file in reversed(self.files):  # the user's own comes last and wins
            settings = QSettings(str(file), QSettings.Format.IniFormat)
            settings.beginGroup("Palette")
            colours = {key: QColor(settings.value(key)) for key in settings.childKeys()}
            found |= {key: colour for key, colour in colours.items() if colour.isValid()}
        palette = QPalette(found["window_color"]) if "window_color" in found else QPalette()
        for key, roles in {"window_text_color": (role.WindowText, role.ButtonText), "base_color": (role.Base,),
                           "text_color": (role.Text,), "highlight_color": (role.Highlight, role.Accent),
                           "highlighted_text_color": (role.HighlightedText,)}.items():
            for one in roles if key in found else ():
                palette.setColor(one, found[key])
        QApplication.setPalette(palette)
        self.changed.emit()

    def read(self) -> None:
        self.monitor.readAllStandardOutput()
        try:
            lines = subprocess.run(["gsettings", "list-recursively", "org.gnome.desktop.interface"],
                                   capture_output=True, text=True, timeout=3, check=False).stdout.splitlines()
        except (OSError, subprocess.SubprocessError):
            return
        values = {part[1]: part[2].strip("'") for line in lines if len(part := line.split(" ", 2)) == 3}
        scheme = values.get("color-scheme", "default")
        dark = scheme == "prefer-dark" or (
            scheme == "default" and values.get("gtk-theme", "").lower().endswith("-dark"))
        self.accent = GNOME_ACCENTS.get(values.get("accent-color", ""), "")
        if dark != self.dark:
            self.dark = dark
            hints = QApplication.styleHints()
            if hasattr(hints, "setColorScheme"):  # since Qt 6.8
                hints.setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Unknown)
            QApplication.setPalette(QPalette())
            if dark and QApplication.palette().color(QPalette.ColorRole.Window).lightness() > 127:
                QApplication.setPalette(dark_palette())  # small desktops have nothing that Qt would ask
        self.changed.emit()

    def stop(self) -> None:
        if self.monitor:
            self.monitor.kill()
            self.monitor.waitForFinished(1000)


def device_colours(desktop: DesktopSettings | None = None) -> dict[str, str]:
    """The colours that the desktop uses for its own programs."""
    colours, role = QApplication.palette(), QPalette.ColorRole
    names = {"window": role.Window, "base": role.Base, "text": role.WindowText, "accent": role.Accent,
             "onAccent": role.HighlightedText}
    found = {name: colours.color(QPalette.ColorGroup.Active, which).name() for name, which in names.items()}
    if found["accent"] == QT_BLUE:  # themes of GTK (MATE, XFCE, Cinnamon) name only the colour of a selection
        found["accent"] = colours.color(QPalette.ColorGroup.Active, role.Highlight).name()
    if desktop and desktop.accent and ("GNOME" in desktop.names or found["accent"] == QT_BLUE):
        found["accent"] = desktop.accent
    return found


class Page(QWebEnginePage):
    """Shows the interface only. Every other address belongs in the web browser."""

    def __init__(self, profile: QWebEngineProfile, home: QUrl, parent: QObject) -> None:
        super().__init__(profile, parent)
        self.home = home
        self.newWindowRequested.connect(self._new_window)

    def ours(self, url: QUrl) -> bool:
        return (url.scheme(), url.host(), url.port()) == (self.home.scheme(), self.home.host(), self.home.port())

    def acceptNavigationRequest(self, url: QUrl, kind, is_main_frame: bool) -> bool:
        if self.ours(url):
            return True
        if is_main_frame and kind == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            open_outside(url)
        return False

    def _new_window(self, request) -> None:
        url = request.requestedUrl()
        if self.ours(url):
            View(self.profile(), self.home, url, main=None).show()
        elif request.isUserInitiated():
            open_outside(url)


def open_outside(url: QUrl) -> None:
    if url.scheme() in ("http", "https"):
        QDesktopServices.openUrl(url)


class View(QWebEngineView):
    others: set[View] = set()  # report windows; Qt alone would not keep them

    def __init__(self, profile: QWebEngineProfile, home: QUrl, url: QUrl, main: QSettings | None) -> None:
        super().__init__()
        self.settings_file, self.ending = main, main is None
        self.setPage(Page(profile, home, self))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, main is None)
        self.setWindowTitle("OsintPeek")
        screen = QApplication.primaryScreen().availableGeometry()
        largest = QSize(screen.width() * 24 // 25, screen.height() * 9 // 10)
        self.resize(QSize(1360, 860).boundedTo(largest))
        self.setMinimumSize(QSize(700, 480))
        if main is None:
            View.others.add(self)
            self.titleChanged.connect(self.setWindowTitle)
            QShortcut(QKeySequence("Ctrl+W"), self, self.close)
        else:
            if size := main.value("geometry"):
                self.restoreGeometry(size)
                if not self.isMaximized():  # it may come from a larger screen
                    self.resize(self.size().boundedTo(largest))
                    title = 40  # its height is not known yet; without it the window cannot be moved
                    if not any(s.availableGeometry().adjusted(0, title, 0, 0).contains(self.geometry())
                               for s in QApplication.screens()):
                        self.move(screen.center() - self.rect().center())
            self.colours: dict[str, str] = {}
            self.paint = QTimer(self, singleShot=True, interval=60)  # one change arrives as several events
            self.paint.timeout.connect(self.use_device_colours)
            self.desktop = DesktopSettings(self)
            self.desktop.changed.connect(self.paint.start)
            self.use_device_colours()
            self.renderProcessTerminated.connect(lambda *_: QTimer.singleShot(500, self.reload))
            QShortcut(QKeySequence("Ctrl+Q"), self, self.close)
        for keys, step in (("Ctrl++", 0.1), ("Ctrl+=", 0.1), ("Ctrl+-", -0.1), ("Ctrl+0", 0)):
            QShortcut(QKeySequence(keys), self, lambda step=step: self.setZoomFactor(
                min(2.5, max(0.5, self.zoomFactor() + step)) if step else 1))
        self.load(url)

    def use_device_colours(self) -> None:
        """For this page and, before anything is drawn, for the page after a reload."""
        colours = device_colours(self.desktop)
        if colours == self.colours:
            return
        self.colours, page, text = colours, self.page(), json.dumps(colours)
        script = QWebEngineScript()
        script.setName("device")
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setSourceCode(f"window.DEVICE = {text}")
        for old in page.scripts().find("device"):
            page.scripts().remove(old)
        page.scripts().insert(script)
        page.setBackgroundColor(QApplication.palette().color(QPalette.ColorRole.Window))
        page.runJavaScript(f"typeof recolour === 'function' && recolour({text})")

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ThemeChange) and hasattr(self, "paint"):
            self.paint.start()

    def closeEvent(self, event) -> None:
        if self.ending:
            View.others.discard(self)
            if self.settings_file is not None:
                self.settings_file.setValue("geometry", self.saveGeometry())
                QTimer.singleShot(0, QApplication.quit)
            event.accept()
            return
        # The page knows whether something is unsaved. It asks, then ends the interface.
        event.ignore()
        timer = QTimer(self, singleShot=True, interval=ANSWER_LIMIT)
        timer.timeout.connect(self.end)
        timer.start()
        self.page().runJavaScript("typeof leave === 'function' && (leave(), true)", 0,
                                  lambda asked: timer.stop() if asked else self.end())

    def end(self) -> None:
        self.ending = True
        self.close()

    def contextMenuEvent(self, event) -> None:
        """Only for text: the graph has its own menu."""
        request = self.lastContextMenuRequest()
        if not request or not (request.isContentEditable() or request.selectedText()):
            return
        editable, place = request.isContentEditable(), event.globalPos()
        self.page().runJavaScript("typeof editWords === 'function' ? editWords() : ''", 0,
                                  lambda words: self._text_menu(words, editable, place))

    def _text_menu(self, words: str, editable: bool, place) -> None:
        action = QWebEnginePage.WebAction
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        for word, what in zip(json.loads(words or '["Cut", "Copy", "Paste", "Select all"]'),
                              (action.Cut, action.Copy, action.Paste, action.SelectAll), strict=True):
            if editable or what in (action.Copy, action.SelectAll):
                menu.addAction(word, lambda what=what: self.page().triggerAction(what))
        menu.popup(place)


def save_download(item: QWebEngineDownloadRequest) -> None:
    folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    view = item.page().parent() if item.page() else None
    chosen, _ = QFileDialog.getSaveFileName(view, "", str(Path(folder) / item.suggestedFileName()))
    if not chosen:
        item.cancel()
        return
    path = Path(chosen)
    item.setDownloadDirectory(str(path.parent))
    item.setDownloadFileName(path.name)

    def tell() -> None:
        done = item.state() == QWebEngineDownloadRequest.DownloadState.DownloadCompleted
        if view:
            view.page().runJavaScript(f"typeof kept === 'function' && kept({json.dumps(path.name)}, "
                                      f"{json.dumps(done)})")

    item.isFinishedChanged.connect(tell)
    item.accept()


class Parent(QObject):
    gone = Signal()

    def watch(self) -> None:
        sys.stdin.read()
        self.gone.emit()


def check() -> int:
    """Whether a page can really be shown here. Nothing appears on the screen."""
    app = QApplication(["osintpeek"])
    profile = QWebEngineProfile(app)
    page = QWebEnginePage(profile, app)
    page.loadFinished.connect(lambda _: page.runJavaScript("6 * 7", 0, lambda n: app.exit(0 if n == 42 else 4)))
    page.renderProcessTerminated.connect(lambda *_: app.exit(4))
    QTimer.singleShot(30_000, lambda: app.exit(4))
    page.setHtml("<p>osintpeek</p>")
    code = app.exec()
    print("" if code else "ready", flush=True)
    page.deleteLater()
    app.processEvents()
    return code


def main() -> int:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C in the terminal reaches ui.py, which ends us
    start = json.loads(sys.stdin.readline())
    if start.get("check"):
        return check()
    if sys.platform == "win32":  # else the task bar would show it as Python
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("osintpeek")
    app = QApplication(["osintpeek"])
    app.setApplicationName("osintpeek")
    app.setDesktopFileName("osintpeek")  # the icon and the task bar entry
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "webui" / "icon.svg")))
    app.setQuitOnLastWindowClosed(False)
    profile = QWebEngineProfile(app)  # without a name: leaves nothing on the disk
    profile.settings().setAttribute(profile.settings().WebAttribute.JavascriptCanAccessClipboard, True)
    profile.downloadRequested.connect(save_download)
    url = QUrl(start["link"])
    window = View(profile, url, url, QSettings(start["settings"], QSettings.Format.IniFormat))
    window.show()
    parent = Parent()
    parent.gone.connect(window.end)
    threading.Thread(target=parent.watch, daemon=True).start()
    print("ready", flush=True)
    code = app.exec()
    window.desktop.stop()
    for view in [window, *View.others]:  # pages must go before their profile
        view.page().deleteLater()
        view.deleteLater()
    app.processEvents()
    return code


if __name__ == "__main__":
    sys.exit(main())
