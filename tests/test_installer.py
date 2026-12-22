import importlib.util
import io
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from osintpeek import i18n

SCRIPT = Path(__file__).resolve().parent.parent / "packaging/install.sh"
TEXT = SCRIPT.read_text("utf-8")
linux = pytest.mark.skipif(sys.platform == "win32", reason="the files for Linux are made and used there")


def builder():
    spec = importlib.util.spec_from_file_location("build", SCRIPT.with_name("build_installer.py"))
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    return build


def run(home, *args):
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C"}
    return subprocess.run(["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL)


@linux
@pytest.mark.parametrize("shell", ["sh", "bash", "dash", "busybox"])
def test_every_shell_can_read_it(shell):
    if not shutil.which(shell):
        pytest.skip(f"no {shell}")
    subprocess.run([shell, *(["sh"] if shell == "busybox" else []), "-n", str(SCRIPT)], check=True)


def test_the_program_can_be_put_behind_it():
    assert TEXT.endswith("exit 0\n}\n")
    for name in ("VERSION", "WHEEL", "SHA", "LINE"):
        assert TEXT.count(f"@{name}@") == 1


def test_the_password_is_left_to_the_system():
    assert not re.search(r"sudo -S|stty -echo|ASKPASS|read -s", TEXT)
    assert "--no-sandbox" not in TEXT


def test_answers_of_the_package_manager_are_in_english():
    """`there` reads "Candidate:", which apt translates: in Arabic no package was installed."""
    assert "export LC_ALL=C.UTF-8" in TEXT[TEXT.index("as_root() {"):TEXT.index("admin() {")]


@linux
def test_only_its_own_folder_is_removed(tmp_path):
    app = tmp_path / ".local/share/osintpeek-app"
    app.mkdir(parents=True)
    (app / "mine").write_text("x")
    assert run(tmp_path, "--uninstall").returncode == 1 and (app / "mine").exists()
    (app / ".osintpeek-app").touch()
    (tmp_path / "osintpeek").mkdir()
    (tmp_path / ".local/bin").mkdir()
    (tmp_path / ".local/bin/osintpeek").write_text("another program")
    entry = tmp_path / ".local/share/applications/osintpeek.desktop"
    entry.parent.mkdir()
    entry.write_text(f'Exec=sh "{app}/start"')
    assert run(tmp_path, "--uninstall").returncode == 0
    assert not entry.exists()
    assert not app.exists() and (tmp_path / "osintpeek").exists() and (tmp_path / ".local/bin/osintpeek").exists()


@linux
def test_the_folder_of_the_earlier_name_is_only_a_link(tmp_path):
    data = tmp_path / ".local/share"
    (data / "osintpeek-app").mkdir(parents=True)
    (data / "osintpeek-app/.osintpeek-app").touch()
    (data / "usertrace-app").symlink_to(data / "osintpeek-app")
    (tmp_path / "usertrace/results/one").mkdir(parents=True)
    done = run(tmp_path, "--uninstall")
    assert done.returncode == 0 and "usertrace has been removed" not in done.stdout
    assert f"Your searches in {tmp_path}/usertrace," in done.stdout
    assert not list(data.iterdir()) and (tmp_path / "usertrace/results/one").exists()


@linux
def test_unknown_options_change_nothing(tmp_path):
    assert run(tmp_path, "--what").returncode == 2 and not list(tmp_path.iterdir())


@linux
def test_the_package_is_a_debian_archive(tmp_path):
    build = builder()
    run_file = tmp_path / "osintpeek-linux.run"
    run_file.write_bytes(b"x")
    build.build_deb(tmp_path / "u.deb", build.package_files(run_file, "1.2.3"), "1.2.3")
    data = (tmp_path / "u.deb").read_bytes()
    assert data.startswith(b"!<arch>\ndebian-binary   ") and len(data) % 2 == 0
    start = data.index(b"data.tar.gz")
    size = int(data[start + 48:start + 58])
    with tarfile.open(fileobj=io.BytesIO(data[start + 60:start + 60 + size])) as tar:
        assert tar.getmember("./usr/bin/osintpeek").mode == 0o755
        assert not [n for n in tar.getnames() if n.startswith("./etc")]  # dpkg would ask about those
        assert b"!= '1.2.3'" in tar.extractfile("./usr/bin/osintpeek").read()
        assert tar.getmember("./usr/bin/usertrace").mode == 0o755  # the earlier name


@pytest.mark.skipif(platform.machine() != "x86_64" or sys.platform != "linux", reason="Linux on x86_64")
def test_the_program_of_the_archive_starts_the_script(tmp_path):
    file = tmp_path / "in staller"
    file.write_bytes(builder().program(b'echo "$@"; wc -l < "$0"; rm "$0"; exit 5\n\n\n'))
    file.chmod(0o755)
    env = {"TMPDIR": str(tmp_path), "PATH": os.environ["PATH"]}
    done = subprocess.run([file], capture_output=True, text=True, env=env)
    assert (done.returncode, done.stdout.split()) == (5, ["--gui", "--temporary", "3"])
    assert list(tmp_path.iterdir()) == [file]


def test_the_interface_starts_in_english_whatever_the_system_speaks(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("LANG", "ar_SA.UTF-8")
    assert i18n.interface_language() == "en"
    assert "ui_language" not in TEXT  # the installer does not choose one either
    i18n.save_config(ui_language="fr")
    assert i18n.interface_language() == "fr"
