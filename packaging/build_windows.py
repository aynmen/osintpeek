"""Makes dist/osintpeek-setup.exe on Linux: an installer for Windows with everything in it.

It brings its own Python, the libraries, the window (Qt) and Chromium for blocked sites, so nothing
is downloaded while installing. Needs podman, or NSIS and MinGW, and a Python with PySide6 for the icon.
What it downloads is kept in the folder given as the first argument, for the next time. FAST=1 in the environment
makes a much larger file within seconds, for trying the installer.
"""

import hashlib
import importlib.metadata
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "packaging/windows"
PYTHON = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261215/"
          "cpython-3.13.18+20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz")
PYTHON_SHA = "8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932"
EXTRAS = ("PySide6>=6.6,<7", "Pillow>=10,<14", "playwright>=1.49,<2")
IMAGE = "FROM docker.io/library/debian:13\nRUN apt-get update -q && apt-get install -y -q " \
        "--no-install-recommends nsis gcc-mingw-w64-x86-64-win32\n"
# Of Qt, only what a window with a web page needs, and the DLLs that these load.
MODULES = ("QtCore", "QtGui", "QtWidgets", "QtNetwork", "QtPrintSupport", "QtWebChannel", "QtWebEngineCore",
           "QtWebEngineWidgets")
PLUGINS = ("platforms", "styles", "imageformats", "iconengines", "tls", "networkinformation")
ALSO = ("opengl32sw.dll", "d3dcompiler_47.dll", "QtWebEngineProcess.exe", "Qt6Svg.dll")  # loaded by name
WITHOUT = ("tcl", "Lib/idlelib", "Lib/tkinter", "Lib/turtledemo", "Lib/test", "Lib/ensurepip", "Lib/lib2to3",
           "DLLs/_tkinter.pyd", "DLLs/tcl86t.dll", "DLLs/tk86t.dll", "include", "libs", "Scripts",
           "Lib/site-packages/pip")


def imports(file: Path) -> set[str]:
    """The DLLs that a Windows program or library loads at its start."""
    data = file.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    sections, optional = struct.unpack_from("<H", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]
    table = [struct.unpack_from("<4I", data, pe + 24 + optional + 40 * n + 8) for n in range(sections)]

    def at(address: int) -> int:
        return next(address - start + raw for size, start, length, raw in table
                    if start <= address < start + max(size, length))

    place, names = struct.unpack_from("<I", data, pe + 24 + 112 + 8)[0], set()
    if not place:
        return names
    place = at(place)
    while name := struct.unpack_from("<I", data, place + 12)[0]:
        start = at(name)
        names.add(data[start:data.index(b"\0", start)].decode().lower())
        place += 20
    return names


def trim_qt(folder: Path) -> None:
    files = {f.name.lower(): f for f in folder.iterdir() if f.is_file()}
    wanted = {name.lower() for name in ALSO} | {f"{m}.pyd".lower() for m in MODULES}
    for kind in PLUGINS:
        for plugin in (folder / "plugins" / kind).glob("*.dll"):
            wanted |= imports(plugin)
    todo = [name for name in wanted if name in files]
    while todo:
        for name in imports(files[todo.pop()]) - wanted:
            wanted.add(name)
            if name in files:
                todo.append(name)
    for name, file in files.items():
        if file.suffix.lower() in (".exe", ".dll", ".pyd", ".pyi", ".lib") and name not in wanted:
            file.unlink()
    for sub in folder.iterdir():
        if sub.is_dir() and sub.name not in ("plugins", "resources", "translations", "support"):
            shutil.rmtree(sub)
    for sub in (folder / "plugins").iterdir():
        if sub.name not in PLUGINS:
            shutil.rmtree(sub)
    for file in folder.glob("translations/*.qm"):
        if not re.fullmatch(r"qt(base)?_(ar|en|fr|es|de|pt_BR|ru|zh_CN|zh_TW|ja|ko)\.qm", file.name):
            file.unlink()
    for file in folder.rglob("*debug*"):  # the developer tools of the browser, among others
        if file.is_file() and file.suffix in (".pak", ".bin", ".dat"):
            file.unlink()


def pictures(icon: Path, side: Path) -> None:
    code = """
import struct, sys
from PySide6.QtCore import QBuffer, QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter
from PySide6.QtSvg import QSvgRenderer
app, pictures = QGuiApplication([]), []
for size in (16, 24, 32, 48, 64, 128, 256):
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    QSvgRenderer(sys.argv[1]).render(painter)
    painter.end()
    data = QByteArray(); buffer = QBuffer(data); buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    pictures.append((size, bytes(data)))
place, table = 6 + 16 * len(pictures), b""
for size, data in pictures:
    table += struct.pack("<4B2H2I", size % 256, size % 256, 0, 0, 1, 32, len(data), place)
    place += len(data)
open(sys.argv[2], "wb").write(struct.pack("<3H", 0, 1, len(pictures)) + table + b"".join(d for _, d in pictures))
# beside the first and the last page of the installer; Windows draws it larger on sharp screens
image = QImage(328, 628, QImage.Format.Format_RGB32)
painter = QPainter(image)
painter.setRenderHint(QPainter.RenderHint.Antialiasing)
colours = QLinearGradient(0, 0, 328, 628)
colours.setColorAt(0, QColor("#123f45")); colours.setColorAt(1, QColor("#071b1f"))
painter.fillRect(image.rect(), colours)
QSvgRenderer(sys.argv[1]).render(painter, QRectF(84, 194, 160, 160))
painter.end()
image.save(sys.argv[3], "BMP")
"""
    for python in dict.fromkeys((sys.executable, "/usr/bin/python3")):
        if subprocess.run([python, "-c", code, ROOT / "osintpeek/webui/icon.svg", icon, side],
                          env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}).returncode == 0:
            return
    sys.exit("the pictures need PySide6")


def python_and_libraries(tree: Path, cache: Path) -> str:
    archive = cache / PYTHON.rsplit("/", 1)[1]
    if not archive.exists():
        urllib.request.urlretrieve(PYTHON, archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != PYTHON_SHA:
        archive.unlink()
        sys.exit("the download of Python is damaged; start again")
    with tarfile.open(archive) as tar:
        tar.extractall(tree, filter="data")  # its only folder is called python
    python = tree / "python"
    packages = python / "Lib/site-packages"
    for name in WITHOUT:
        path = python / name
        shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    pip = [sys.executable, "-m", "pip", "--disable-pip-version-check", "--cache-dir", str(cache / "pip"), "-q"]
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([*pip, "wheel", "--no-deps", "-w", folder, str(ROOT)], check=True)
        wheel = next(Path(folder).glob("osintpeek-*.whl"))
        subprocess.run([*pip, "install", "--target", str(packages), "--platform", "win_amd64", "--python-version",
                        "3.13", "--only-binary=:all:", "--no-compile", "-c",
                        str(ROOT / "osintpeek/data/constraints.txt"), str(wheel), *EXTRAS,
                        "colorama"], check=True)  # colorama: pip looks at this computer, not at Windows
        version = wheel.name.split("-")[1]
    shutil.rmtree(packages / "bin", ignore_errors=True)
    trim_qt(packages / "PySide6")
    return version


def chromium(tree: Path, cache: Path) -> None:
    """The one that belongs to the Playwright in the tree, not to that of this computer."""
    packages = tree / "python/Lib/site-packages"
    command = 'import sys; from playwright.__main__ import main; sys.argv[1:] = ' \
              '["install", "--only-shell", "chromium"]; main()'
    try:
        ours = importlib.metadata.version("playwright")
    except importlib.metadata.PackageNotFoundError:
        ours = "none"
    theirs = next(packages.glob("playwright-*.dist-info")).name.split("-")[1].removesuffix(".dist")
    if ours != theirs:
        sys.exit(f"pip install playwright=={theirs} first; its list of downloads is needed (here: {ours})")
    folder = cache / f"browsers-{theirs}"
    subprocess.run([sys.executable, "-c", command], check=True, stdout=subprocess.DEVNULL,
                   env={**os.environ, "PLAYWRIGHT_HOST_PLATFORM_OVERRIDE": "win64",
                        "PLAYWRIGHT_BROWSERS_PATH": str(folder)})
    shutil.copytree(folder, tree / "browsers", ignore=shutil.ignore_patterns(".links"))


def site_lists(out: Path, cache: Path) -> None:
    """The long lists that `osintpeek sites update` downloads, so that the first search has them."""
    subprocess.run([sys.executable, "-m", "osintpeek", "--lang", "en", "sites", "update"], check=True, cwd=ROOT,
                   stdin=subprocess.DEVNULL, env={**os.environ, "XDG_DATA_HOME": str(cache / "data")})
    shutil.copytree(cache / "data/osintpeek/sites.d", out)


def main() -> None:
    cache = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/windows").resolve()
    cache.mkdir(parents=True, exist_ok=True)
    work = cache / "work"
    shutil.rmtree(work, ignore_errors=True)
    tree = work / "tree"
    tree.mkdir(parents=True)
    version = python_and_libraries(tree, cache)
    chromium(tree, cache)
    site_lists(work / "sites", cache)
    numbers = ".".join((*version.split("."), "0"))
    for name in ("launcher.c", "launcher.rc", "launcher.manifest", "installer.nsi"):
        shutil.copy(HERE / name, work)
    pictures(work / "osintpeek.ico", work / "side.bmp")
    shutil.copy(work / "osintpeek.ico", tree)
    (tree / "bin").mkdir()
    shutil.copy(HERE / "osintpeek.cmd", tree / "bin")
    shutil.copy(ROOT / "LICENSE", tree / "bin/LICENSE.txt")
    (tree / ".osintpeek-app").touch()
    fast = "-DFAST" if os.environ.get("FAST") else ""
    commands = f"""set -e
x86_64-w64-mingw32-windres -DNUMBERS={numbers.replace('.', ',')} -DVERSION='\\"{version}\\"' launcher.rc launcher.o
x86_64-w64-mingw32-gcc -Os -s -municode -mwindows -static -Wall launcher.c launcher.o -o tree/osintpeek.exe
makensis -V2 {fast} -INPUTCHARSET UTF8 -DVERSION={version} -DNUMBERS={numbers} -DTREE=tree -DSITES=sites \\
  -DICON=osintpeek.ico -DOUT=osintpeek-setup.exe installer.nsi"""
    if shutil.which("makensis") and shutil.which("x86_64-w64-mingw32-gcc"):
        subprocess.run(["sh", "-c", commands], cwd=work, check=True)
    else:
        subprocess.run(["podman", "build", "-q", "-t", "osintpeek-windows", "-"], input=IMAGE, text=True,
                       check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["podman", "run", "--rm", "--network", "none", "-v", f"{work}:/work:z", "-w", "/work",
                        "osintpeek-windows", "sh", "-c", commands], check=True)
    out = ROOT / "dist/osintpeek-setup.exe"
    out.parent.mkdir(exist_ok=True)
    shutil.copy(work / "osintpeek-setup.exe", out)
    print(f"{out}  {out.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
