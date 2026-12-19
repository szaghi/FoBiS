"""``fobis fetch`` on a bundled dependency: a copy without git, as a release tarball ships it (fortran-toolchains'
``release-tarball.sh --bundle`` fetches the dependencies and packs them without their ``.git``). The copy is used as
is: no git command runs in it (inside another repository, git would act on that one), its content is checked against
the lock's tree (a warning; an error with ``--frozen``), its lock entry is kept, and ``--update``, which cannot refresh
it, fails. Real git repositories served as ``file://`` remotes."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from fobis.Fetcher import Fetcher
from fobis.fobis import run_fobis

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git")

GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def _git(cwd, *args) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _remote(root, name) -> str:
    """A git repository with a source, and a symlink as the scaffold's CONTRIBUTING.md; its file:// URL."""
    repo = root / "remotes" / name
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "contributing.md").write_text("contribute\n")
    (repo / f"{name}.f90").write_text(f"module {name}\nend module {name}\n")
    os.symlink("docs/contributing.md", repo / "CONTRIBUTING.md")
    _git(repo, "init", "-q", "-b", "master")
    _git(repo, "add", "-A")
    _git(repo, *GIT_ID, "commit", "-qm", "one")
    return f"file://{repo}"


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    return root


def _run(args, capsys) -> tuple[int, str]:
    try:
        run_fobis(fake_args=args)
        code = 0
    except SystemExit as exc:
        code = exc.code or 0
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def _bundled(project, tmp_path, capsys, lock=True) -> dict[str, str]:
    """dep fetched, then bundled: its .git removed (and the lock with it unless *lock*); the lock entry it had."""
    url = _remote(tmp_path, "dep")
    (project / "fobos").write_text(
        f"[default]\ncompiler = gnu\nsrc = ./\n\n[dependencies]\ndep = {url} :: branch=master\n"
    )
    code, out = _run(["fetch", "--no-build"], capsys)
    assert code == 0, out
    entry = _lock(project)["dep"]
    shutil.rmtree(project / ".fobis_deps" / "dep" / ".git")
    if not lock:
        os.remove(project / ".fobis_deps" / Fetcher.LOCK_FILE)
    return entry


def _lock(root) -> dict:
    return Fetcher(deps_dir=str(root / ".fobis_deps")).load_lock()


def test_a_bundled_dependency_is_used_as_is(project, tmp_path, capsys):
    entry = _bundled(project, tmp_path, capsys)
    code, out = _run(["fetch", "--no-build"], capsys)
    assert code == 0, out
    assert "dep is bundled" in out and "as locked" in out
    assert "checking out" not in out.lower()
    assert _lock(project)["dep"]["commit"] == entry["commit"]
    assert _lock(project)["dep"]["tree"] == entry["tree"]
    assert "dep" in (project / ".fobis_deps" / ".deps_config.ini").read_text()


def test_a_bundled_dependency_inside_a_repository_leaves_that_repository_alone(project, tmp_path, capsys):
    _bundled(project, tmp_path, capsys)
    _git(project, "init", "-q", "-b", "master")
    _git(project, "add", "fobos")
    _git(project, *GIT_ID, "commit", "-qm", "project")
    _git(project, "switch", "-q", "-c", "work")
    code, out = _run(["fetch", "--no-build"], capsys)
    assert code == 0, out
    assert _git(project, "branch", "--show-current") == "work"


def test_an_edited_bundled_dependency_is_reported(project, tmp_path, capsys):
    entry = _bundled(project, tmp_path, capsys)
    (project / ".fobis_deps" / "dep" / "dep.f90").write_text("module dep\n! edited\nend module dep\n")
    code, out = _run(["fetch", "--no-build"], capsys)
    assert code == 0, out
    assert "Warning: dep: the bundled copy" in out and "is not the locked one" in out
    assert _lock(project)["dep"]["tree"] == entry["tree"]


def test_an_edited_bundled_dependency_fails_a_frozen_fetch(project, tmp_path, capsys):
    _bundled(project, tmp_path, capsys)
    (project / ".fobis_deps" / "dep" / "dep.f90").write_text("module dep\n! edited\nend module dep\n")
    code, out = _run(["fetch", "--no-build", "--frozen"], capsys)
    assert code == 1
    assert "dep: bundled copy does not match the lock" in out


def test_a_bundled_dependency_without_a_lock_entry_is_locked_by_its_content(project, tmp_path, capsys):
    entry = _bundled(project, tmp_path, capsys, lock=False)
    code, out = _run(["fetch", "--no-build"], capsys)
    assert code == 0, out
    locked = _lock(project)["dep"]
    assert locked["tree"] == entry["tree"]  # the content of the copy is the tree of the commit it was bundled from
    assert "commit" not in locked  # unknown: the lock writes no empty value


def test_update_cannot_refresh_a_bundled_dependency(project, tmp_path, capsys):
    _bundled(project, tmp_path, capsys)
    code, out = _run(["fetch", "--no-build", "--update"], capsys)
    assert code == 1
    assert "dep: bundled (no git repository), --update cannot refresh it" in out
    assert "dep" in (project / ".fobis_deps" / ".deps_config.ini").read_text()
