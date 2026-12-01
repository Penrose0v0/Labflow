"""Tests for site/install.sh against a fake local release (file:// URLs, no network)."""

import hashlib
import os
import platform
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from tests.conftest import ROOT

INSTALL_SH = ROOT / "site" / "install.sh"
MARKER = "# added by the labflow installer"

pytestmark = pytest.mark.skipif(shutil.which("curl") is None, reason="curl not available")


def _target() -> str:
    os_name = {"Darwin": "darwin", "Linux": "linux"}[platform.system()]
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x86_64", "AMD64": "x86_64"}[platform.machine()]
    return f"{os_name}-{arch}"


def make_release(releases: Path, version: str, corrupt_checksum: bool = False) -> None:
    name = f"labflow-{version}-{_target()}"
    stage = releases / "stage" / name
    (stage / "_internal").mkdir(parents=True)
    exe = stage / "labflow"
    exe.write_text(f"#!/bin/sh\necho 'labflow {version}'\n")
    exe.chmod(0o755)
    (stage / "_internal" / "lib.txt").write_text(version)
    out = releases / f"v{version}"
    out.mkdir(parents=True)
    tgz = out / f"{name}.tar.gz"
    with tarfile.open(tgz, "w:gz") as tf:
        tf.add(stage, arcname=name)
    digest = hashlib.sha256(tgz.read_bytes()).hexdigest()
    if corrupt_checksum:
        digest = "0" * 64
    (out / f"{name}.tar.gz.sha256").write_text(f"{digest}  {name}.tar.gz\n")


SHELLS = ["sh"] + (["dash"] if shutil.which("dash") else [])


class Env:
    def __init__(self, tmp_path: Path, shell: str = "sh"):
        self.shell = shell
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.releases = tmp_path / "releases"
        self.releases.mkdir()
        self.bin = self.home / ".local" / "bin"
        self.data = self.home / ".local" / "share" / "labflow"
        self.zshrc = self.home / ".zshrc"

    def run(self, *args: str, version: str | None = None, path_extra: str = "", **env: str):
        e = {
            "HOME": str(self.home),
            "SHELL": "/bin/zsh",
            "PATH": path_extra + "/usr/bin:/bin:/usr/sbin:/sbin",
            "LABFLOW_DOWNLOAD_BASE": self.releases.as_uri(),
        }
        if version:
            e["LABFLOW_VERSION"] = version
        e.update(env)
        return subprocess.run([self.shell, str(INSTALL_SH), *args], env=e, capture_output=True, text=True, timeout=60)

    def link_version(self) -> str:
        return subprocess.run([str(self.bin / "labflow")], capture_output=True, text=True).stdout.strip()


@pytest.fixture(params=SHELLS)
def env(tmp_path, request):
    return Env(tmp_path, request.param)


def test_install_upgrade_and_path(env):
    make_release(env.releases, "1.0.0")
    make_release(env.releases, "1.1.0")
    env.zshrc.write_text("# my zshrc\nalias ll='ls -l'\n")

    p = env.run(version="1.0.0")
    assert p.returncode == 0, p.stderr
    link = env.bin / "labflow"
    assert link.is_symlink() and os.readlink(link) == str(env.data / "versions/1.0.0/labflow")
    assert env.link_version() == "labflow 1.0.0"
    rc = env.zshrc.read_text()
    assert rc.startswith("# my zshrc\nalias ll='ls -l'\n")
    assert rc.count(MARKER) == 1 and f'export PATH="{env.bin}:$PATH"' in rc

    # upgrade (also via --version flag); the PATH line is not added twice, old version removed
    p = env.run("--version", "v1.1.0")
    assert p.returncode == 0, p.stderr
    assert env.link_version() == "labflow 1.1.0"
    assert sorted(x.name for x in (env.data / "versions").iterdir()) == ["1.1.0"]
    assert env.zshrc.read_text().count(MARKER) == 1

    # reinstalling the same version is fine
    assert env.run(version="1.1.0").returncode == 0
    assert env.link_version() == "labflow 1.1.0"


def test_checksum_mismatch_leaves_existing_install(env):
    make_release(env.releases, "1.0.0")
    make_release(env.releases, "2.0.0", corrupt_checksum=True)
    assert env.run(version="1.0.0").returncode == 0
    p = env.run(version="2.0.0")
    assert p.returncode != 0 and "checksum mismatch" in p.stderr
    assert env.link_version() == "labflow 1.0.0"
    assert sorted(x.name for x in (env.data / "versions").iterdir()) == ["1.0.0"]


def test_missing_release_fails_cleanly(env):
    p = env.run(version="9.9.9")
    assert p.returncode != 0 and "download failed" in p.stderr
    assert not (env.bin / "labflow").exists()


def test_refuses_to_replace_foreign_labflow(env):
    make_release(env.releases, "1.0.0")
    env.bin.mkdir(parents=True)
    foreign = env.bin / "labflow"
    foreign.write_text("#!/bin/sh\necho uv-installed\n")
    p = env.run(version="1.0.0")
    assert p.returncode != 0 and "not installed by this script" in p.stderr
    assert foreign.read_text() == "#!/bin/sh\necho uv-installed\n"
    # uninstall must not remove it either
    assert env.run("--uninstall").returncode == 0
    assert foreign.exists()


def test_path_already_set_or_opted_out(env):
    make_release(env.releases, "1.0.0")
    assert env.run(version="1.0.0", path_extra=f"{env.bin}:").returncode == 0
    assert not env.zshrc.exists()
    shutil.rmtree(env.data)
    (env.bin / "labflow").unlink()
    p = env.run("--no-modify-path", version="1.0.0")
    assert p.returncode == 0 and "add" in p.stdout and not env.zshrc.exists()
    assert env.run(version="1.0.0", LABFLOW_NO_MODIFY_PATH="1").returncode == 0
    assert not env.zshrc.exists()


def test_uninstall_removes_only_installer_files(env, tmp_path):
    make_release(env.releases, "1.0.0")
    env.zshrc.write_text("# keep me\n")
    workspace = tmp_path / "research"
    (workspace / ".labflow").mkdir(parents=True)
    (workspace / ".labflow" / "state.db").write_text("runs")
    (workspace / "labflow.yaml").write_text("name: x\n")
    assert env.run(version="1.0.0").returncode == 0
    assert MARKER in env.zshrc.read_text()

    p = env.run("--uninstall")
    assert p.returncode == 0, p.stderr
    assert not (env.bin / "labflow").exists() and not (env.bin / "labflow").is_symlink()
    assert not env.data.exists()
    assert env.zshrc.read_text().strip() == "# keep me"
    assert (workspace / ".labflow" / "state.db").read_text() == "runs"
    assert (workspace / "labflow.yaml").exists()
    # uninstalling twice is harmless
    assert env.run("--uninstall").returncode == 0


def test_uninstall_keeps_unrelated_install_home(env):
    # a LABFLOW_HOME that was not created by the installer is never deleted
    other = env.home / "not-ours"
    other.mkdir()
    (other / "important").write_text("x")
    assert env.run("--uninstall", LABFLOW_HOME=str(other)).returncode == 0
    assert (other / "important").exists()
