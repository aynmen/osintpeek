"""Makes the files that people download, in dist/:

osintpeek-linux.run      install.sh followed by the program as a wheel; for every distribution
osintpeek-linux.tar.gz   the same as a program that every file manager starts with a double click:
                         several of them (GNOME, XFCE) only show the text of a script (x86_64)
osintpeek.deb            opens in the software centre of Debian, Ubuntu, Mint and others
osintpeek.rpm            the same for Fedora, RHEL and openSUSE (needs rpmbuild, or podman)

The packages contain that same installer. The system's package manager brings what osintpeek
needs from the distribution, and the first start prepares the rest in the user's own folder.
"""

import gzip
import hashlib
import io
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "packaging"
SUMMARY = "Finds the accounts of a username, in a graphical interface"

DEB_DEPENDS = """python3, python3-venv, zenity, ca-certificates, curl, tar, xdg-utils, libnss3, libnspr4, libatomic1,
 libasound2t64 | libasound2, libatk1.0-0t64 | libatk1.0-0, libatk-bridge2.0-0t64 | libatk-bridge2.0-0,
 libatspi2.0-0t64 | libatspi2.0-0, libcups2t64 | libcups2, libglib2.0-0t64 | libglib2.0-0, libxcb-cursor0,
 libxkbcommon0, libxkbcommon-x11-0, libegl1, libgl1, libopengl0, libglx0, libdbus-1-3, libfontconfig1, libfreetype6,
 libx11-6, libx11-xcb1, libxcomposite1, libxdamage1, libxrandr2, libxtst6, libxext6, libxfixes3, libxi6,
 libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-randr0, libxcb-render-util0, libxcb-shape0, libxcb-xinerama0,
 libxcb-xkb1, libxkbfile1, libgbm1, libdrm2, libwayland-client0, libwayland-cursor0, libwayland-egl1,
 libwayland-server0, libpango-1.0-0, libcairo2, libgssapi-krb5-2, libudev1"""
DEB_RECOMMENDS = ("python3-pyside6.qtwebenginewidgets, python3-pyside6.qtwebenginecore, python3-pyside6.qtwidgets, "
                  "fonts-noto-core, libnotify-bin")


def build_run(out: Path) -> str:
    with tempfile.TemporaryDirectory() as folder:
        command = [sys.executable, "-m", "pip", "wheel", "-q", "--no-deps", "-w", folder, str(ROOT)]
        subprocess.run(command, check=True)
        wheel = next(Path(folder).glob("osintpeek-*.whl"))
        name, data = wheel.name, wheel.read_bytes()
    version = name.split("-")[1]
    script = (HERE / "install.sh").read_text("utf-8")
    for key, value in {"VERSION": version, "WHEEL": name, "SHA": hashlib.sha256(data).hexdigest(),
                       "LINE": str(script.count("\n") + 1)}.items():
        script = script.replace(f"@{key}@", value)
    out.write_bytes(script.encode() + data)
    out.chmod(0o755)
    return version


def program(script: bytes) -> bytes:
    """A small Linux program (x86_64) with the script behind it. It gives the script to /bin/sh."""
    at, base = 64 + 56, 0x400000  # after the header of the file and the one of its only segment
    code = lambda sh, dash_c, command: (  # noqa: E731
        b"\x48\x8b\x04\x24"  # mov rax, [rsp]             the number of arguments
        b"\x48\x8b\x4c\x24\x08"  # mov rcx, [rsp+8]       the path of this file
        b"\x48\x8d\x54\xc4\x10"  # lea rdx, [rsp+rax*8+16]  the environment
        b"\x31\xc0\x50\x51"  # push 0; push rcx
        b"\xb8" + struct.pack("<I", command) + b"\x50"  # push command
        b"\xb8" + struct.pack("<I", dash_c) + b"\x50"  # push "-c"
        b"\xbf" + struct.pack("<I", sh) + b"\x57"  # push "/bin/sh", which is also the program to start
        b"\x48\x89\xe6"  # mov rsi, rsp
        b"\xb8\x3b\0\0\0\x0f\x05"  # execve
        b"\xbf\x7f\0\0\0\xb8\x3c\0\0\0\x0f\x05")  # exit(127)
    texts, size = base + at + len(code(0, 0, 0)), 512
    command = (f't=$(mktemp) && tail -c +{size + 1} "$0" > "$t" && exec sh "$t" --gui --temporary').encode()
    head = code(texts, texts + 8, texts + 11) + b"/bin/sh\0-c\0" + command + b"\0"
    elf = struct.pack("<16sHHIQQQIHHHHHH", b"\x7fELF\2\1\1", 2, 62, 1, base + at, 64, 0, 0, 64, 56, 1, 64, 0, 0)
    segment = struct.pack("<IIQQQQQQ", 1, 5, 0, base, base, size, size, 0x1000)
    start = elf + segment + head
    assert len(start) <= size
    return start.ljust(size, b"\0") + script


def package_files(run: Path, version: str) -> dict[str, tuple[int, bytes]]:
    launcher = (HERE / "launcher.sh").read_text("utf-8").replace("@VERSION@", version).encode()
    return {
        **{f"usr/bin/{name}": (0o755, launcher) for name in ("osintpeek", "usertrace")},  # and the earlier name
        "usr/share/osintpeek/osintpeek-linux.run": (0o755, run.read_bytes()),
        "usr/share/applications/osintpeek.desktop": (0o644, (HERE / "osintpeek.desktop").read_bytes()),
        "usr/share/icons/hicolor/scalable/apps/osintpeek.svg":
            (0o644, (ROOT / "osintpeek/webui/icon.svg").read_bytes()),
        "usr/share/doc/osintpeek/copyright": (0o644, (ROOT / "LICENSE").read_bytes()),
    }


def archive(files: dict[str, tuple[int, bytes]]) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as tar:
        folders = sorted({str(p) for name in files for p in Path(name).parents if str(p) != "."})
        for name in [*folders, *files]:
            entry = tarfile.TarInfo(f"./{name}")
            mode, data = files.get(name, (0o755, b""))
            entry.mode, entry.size, entry.uname, entry.gname = mode, len(data), "root", "root"
            entry.type = tarfile.REGTYPE if name in files else tarfile.DIRTYPE
            tar.addfile(entry, io.BytesIO(data))
    return gzip.compress(raw.getvalue(), mtime=0)


def build_deb(out: Path, files: dict[str, tuple[int, bytes]], version: str) -> None:
    files = {**files, "usr/share/osintpeek/apparmor": (0o644, (HERE / "apparmor").read_bytes())}
    size = sum(len(data) for _, data in files.values()) // 1024
    control = (f"Package: osintpeek\nVersion: {version}\nArchitecture: all\nMaintainer: OsintPeek <osintpeek@localhost>\n"
               f"Section: net\nPriority: optional\nInstalled-Size: {size}\nDepends: {DEB_DEPENDS}\n"
               f"Recommends: {DEB_RECOMMENDS}\nReplaces: usertrace\nConflicts: usertrace\nProvides: usertrace\nDescription: {SUMMARY}\n"
               " The first start downloads the rest into the folder of the user.\n")
    parts = {"debian-binary": b"2.0\n",
             "control.tar.gz": archive({"control": (0o644, control.encode()),
                                        "postinst": (0o755, (HERE / "postinst").read_bytes()),
                                        "prerm": (0o755, (HERE / "prerm").read_bytes())}),
             "data.tar.gz": archive(files)}
    deb = b"!<arch>\n"
    for name, data in parts.items():
        deb += f"{name:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}`\n".encode() + data + b"\n" * (len(data) % 2)
    out.write_bytes(deb)


def build_rpm(out: Path, files: dict[str, tuple[int, bytes]], version: str) -> bool:
    sonames = (HERE / "install.sh").read_text("utf-8").split("SONAMES='")[1].split("'")[0].split()
    needs = "".join(f"Requires: {name}()(64bit)\n" for name in sonames)
    listed = "".join(f"%attr({mode:o}, root, root) /{name}\n" for name, (mode, _) in files.items())
    spec = (f"Name: osintpeek\nVersion: {version}\nRelease: 1\nSummary: {SUMMARY}\nLicense: MIT\nBuildArch: noarch\n"
            f"Obsoletes: usertrace < {version}\nProvides: usertrace = {version}\n"
            "AutoReqProv: no\nRequires: python3\nRequires: zenity\nRequires: ca-certificates\nRequires: curl\n"
            f"Requires: tar\nRequires: xdg-utils\n{needs}Recommends: python3-pyside6\nRecommends: google-noto-sans-arabic-fonts\n"
            "%global __os_install_post %{nil}\n%description\nThe first start downloads the rest into the folder of "
            "the user.\n%install\ncp -a %{_sourcedir}/. %{buildroot}/\n%files\n%dir /usr/share/osintpeek\n" + listed)
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        for path, (_, data) in files.items():
            target = folder / "SOURCES" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        (folder / "osintpeek.spec").write_text(spec, "utf-8")
        here = ["rpmbuild", "-bb", "--quiet", "--define", f"_topdir {folder}", f"{folder}/osintpeek.spec"]
        if shutil.which("rpmbuild"):
            command = here
        elif shutil.which("podman"):
            script = 'dnf -q -y install rpm-build >&2 && rpmbuild -bb --quiet --define "_topdir /b" /b/osintpeek.spec'
            command = ["podman", "run", "--rm", "-v", f"{folder}:/b", "docker.io/library/rockylinux:9", "sh", "-c", script]
        else:
            return False
        subprocess.run(command, check=True)
        shutil.copy(next((folder / "RPMS").rglob("*.rpm")), out)
    return True


def main() -> None:
    out = ROOT / "dist"
    out.mkdir(exist_ok=True)
    run = out / "osintpeek-linux.run"
    version = build_run(run)
    files = package_files(run, version)
    build_deb(out / "osintpeek.deb", files, version)
    with tarfile.open(out / "osintpeek-linux.tar.gz", "w:gz") as tar:
        data = program(run.read_bytes())
        entry = tarfile.TarInfo("osintpeek-installer")
        entry.mode, entry.size = 0o755, len(data)
        tar.addfile(entry, io.BytesIO(data))
    if not build_rpm(out / "osintpeek.rpm", files, version):
        print("no .rpm: rpmbuild or podman is needed for it", file=sys.stderr)
    for path in sorted(out.iterdir()):
        print(path)


if __name__ == "__main__":
    main()
