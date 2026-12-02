"""Tests for Scaffolder.py — project boilerplate management."""

from __future__ import annotations

import os
import re
from unittest.mock import MagicMock, patch

import pytest

from fobis.Scaffolder import (
    Scaffolder,
    _fobos_deps_to_fpm,
    _git_submodule_deps_to_fpm,
    _parse_dep_spec,
    _resolve_dep_url,
    get_project_vars,
)

# ── Fixtures ───────────────────────────────────────────────────────────────────

_FULL_VARS = {
    "NAME": "MyProject",
    "SUMMARY": "A test Fortran project",
    "REPOSITORY": "https://github.com/user/myproject",
    "REPOSITORY_NAME": "myproject",
    "WEBSITE": "https://user.github.io",
    "AUTHORS": "Test Author",
    "EMAIL": "test@example.com",
    "YEAR": "2026",
    "DEPENDENCIES": "",
}


def _make_scaffolder(tmp_path, vars_dict=None):
    messages = []
    s = Scaffolder(
        project_vars=vars_dict or _FULL_VARS,
        cwd=str(tmp_path),
        print_n=messages.append,
        print_w=messages.append,
    )
    return s, messages


def _scaffold_config(project):
    """The [scaffold] configuration of the project's fobos."""
    from argparse import Namespace

    from fobis.Fobos import Fobos

    args = Namespace(
        fobos=str(project / "fobos"), fobos_case_insensitive=False, mode=None, lmodes=False, which="scaffold"
    )
    return Fobos(cliargs=args).get_scaffold_config()


# ── Module-level helpers ───────────────────────────────────────────────────────


def test_parse_dep_spec_url_only():
    result = _parse_dep_spec("https://github.com/user/repo")
    assert result == {"url": "https://github.com/user/repo"}


def test_parse_dep_spec_with_tag():
    result = _parse_dep_spec("https://github.com/user/repo :: tag=v1.0.0")
    assert result["url"] == "https://github.com/user/repo"
    assert result["tag"] == "v1.0.0"


def test_parse_dep_spec_with_multiple_options():
    result = _parse_dep_spec("https://github.com/user/repo :: branch=main :: mode=gnu")
    assert result["branch"] == "main"
    assert result["mode"] == "gnu"


def test_resolve_dep_url_shorthand_adds_github_and_git():
    url = _resolve_dep_url("user/repo")
    assert url == "https://github.com/user/repo.git"


def test_resolve_dep_url_https_adds_git_suffix():
    url = _resolve_dep_url("https://github.com/user/repo")
    assert url.endswith(".git")


def test_resolve_dep_url_full_url_unchanged():
    url = _resolve_dep_url("https://github.com/user/repo.git")
    assert url == "https://github.com/user/repo.git"


def test_fobos_deps_to_fpm_empty():
    assert _fobos_deps_to_fpm({}) == ""


def test_fobos_deps_to_fpm_with_tag():
    deps = {"PENF": "szaghi/PENF :: tag=v1.5.0"}
    result = _fobos_deps_to_fpm(deps)
    assert "[dependencies]" in result
    assert "PENF" in result
    assert 'tag="v1.5.0"' in result


def test_fobos_deps_to_fpm_with_branch():
    deps = {"mylib": "https://github.com/user/mylib :: branch=develop"}
    result = _fobos_deps_to_fpm(deps)
    assert 'branch="develop"' in result


def test_fobos_deps_to_fpm_with_rev():
    deps = {"mylib": "https://github.com/user/mylib :: rev=abc123"}
    result = _fobos_deps_to_fpm(deps)
    assert 'rev="abc123"' in result


def test_fobos_deps_to_fpm_no_pin():
    deps = {"mylib": "https://github.com/user/mylib"}
    result = _fobos_deps_to_fpm(deps)
    assert "mylib" in result
    assert "tag" not in result and "branch" not in result and "rev" not in result


def test_git_submodule_deps_to_fpm_no_gitmodules(tmp_path):
    result = _git_submodule_deps_to_fpm(cwd=str(tmp_path))
    assert result == ""


def test_git_submodule_deps_to_fpm_empty_gitmodules(tmp_path):
    (tmp_path / ".gitmodules").write_text("")
    result = _git_submodule_deps_to_fpm(cwd=str(tmp_path))
    assert result == ""


def test_git_submodule_deps_to_fpm_with_submodule(tmp_path):
    (tmp_path / ".gitmodules").write_text(
        '[submodule "PENF"]\n    path = vendor/PENF\n    url = https://github.com/szaghi/PENF\n'
    )
    with patch("fobis.Scaffolder.syswork", return_value=(0, " abc1234 vendor/PENF (v1.0)\n")):
        result = _git_submodule_deps_to_fpm(cwd=str(tmp_path))
    assert "[dependencies]" in result
    assert "PENF" in result
    assert "github.com/szaghi/PENF.git" in result
    assert 'rev="abc1234"' in result


def test_git_submodule_deps_to_fpm_git_failure(tmp_path):
    """When git submodule status fails, URLs are still emitted without rev."""
    (tmp_path / ".gitmodules").write_text(
        '[submodule "mylib"]\n    path = vendor/mylib\n    url = https://github.com/user/mylib\n'
    )
    with patch("fobis.Scaffolder.syswork", return_value=(1, "")):
        result = _git_submodule_deps_to_fpm(cwd=str(tmp_path))
    assert "mylib" in result
    assert "rev=" not in result


# ── get_project_vars() ────────────────────────────────────────────────────────


def test_get_project_vars_all_from_git(tmp_path):
    def fake_syswork(cmd):
        if "remote get-url" in cmd:
            return (0, "https://github.com/user/myrepo\n")
        if "config user.name" in cmd:
            return (0, "Jane Doe\n")
        if "config user.email" in cmd:
            return (0, "jane@example.com\n")
        if "submodule status" in cmd:
            return (1, "")
        return (1, "")

    with patch("fobis.Scaffolder.syswork", side_effect=fake_syswork):
        vars_dict = get_project_vars(fobos=None)

    assert vars_dict["REPOSITORY"] == "https://github.com/user/myrepo"
    assert vars_dict["REPOSITORY_NAME"] == "myrepo"
    assert vars_dict["NAME"] == "myrepo"
    assert vars_dict["AUTHORS"] == "Jane Doe"
    assert vars_dict["EMAIL"] == "jane@example.com"


def test_get_project_vars_from_fobos(tmp_path):
    mock_fobos = MagicMock()
    mock_fobos.get_project_info.return_value = {
        "name": "AwesomeLib",
        "summary": "A great library",
        "repository": "https://github.com/user/awesomelib",
        "website": "https://user.github.io/awesomelib",
        "authors": ["Alice", "Bob"],
        "email": "alice@example.com",
        "year": "2025",
    }
    mock_fobos.get_dependencies.return_value = {}

    with patch("fobis.Scaffolder.syswork", return_value=(1, "")):
        vars_dict = get_project_vars(fobos=mock_fobos)

    assert vars_dict["NAME"] == "AwesomeLib"
    assert vars_dict["SUMMARY"] == "A great library"
    assert vars_dict["AUTHORS"] == "Alice, Bob"
    assert vars_dict["EMAIL"] == "alice@example.com"
    assert vars_dict["YEAR"] == "2025"
    assert vars_dict["REPOSITORY_NAME"] == "awesomelib"


def test_get_project_vars_overrides_take_priority():
    with patch("fobis.Scaffolder.syswork", return_value=(1, "")):
        vars_dict = get_project_vars(fobos=None, overrides={"NAME": "Overridden", "YEAR": "2099"})
    assert vars_dict["NAME"] == "Overridden"
    assert vars_dict["YEAR"] == "2099"


def test_get_project_vars_ssh_remote_normalised():
    """git@ SSH remote is converted to https://github.com/... URL."""
    with patch("fobis.Scaffolder.syswork", return_value=(0, "git@github.com:user/repo\n")):
        vars_dict = get_project_vars(fobos=None)
    assert vars_dict["REPOSITORY"].startswith("https://github.com/")
    assert ".git" not in vars_dict["REPOSITORY"]


# ── Scaffolder internal methods ───────────────────────────────────────────────


def test_scaffolder_loads_manifest(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    manifest = s.manifest
    assert len(manifest) > 0
    for _dest, entry in manifest.items():
        assert "source" in entry
        assert "category" in entry
        assert entry["category"] in ("verbatim", "templated", "init-only", "symlink", "patched", "retired")


def test_scaffolder_render_substitutes_vars(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    template = "Hello {{NAME}}, repo: {{REPOSITORY}}"
    result = s._render(template)
    assert result == "Hello MyProject, repo: https://github.com/user/myproject"


def test_scaffolder_sha256_stable(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    h1 = s._sha256("hello")
    h2 = s._sha256("hello")
    assert h1 == h2
    assert s._sha256("hello") != s._sha256("world")


def test_scaffolder_filter_glob(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    assert s._filter("scripts/release.sh", "scripts/*") is True
    assert s._filter(".github/workflows/ci.yml", "scripts/*") is False
    assert s._filter("anything", None) is True


# ── Scaffolder.status() ───────────────────────────────────────────────────────


def test_status_reports_missing_files(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    s.status()
    assert any("MISSING" in m for m in messages)


def test_status_reports_ok_for_up_to_date_verbatim(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    # Pick a verbatim entry and write its canonical content
    verbatim_entry = next((dest, entry) for dest, entry in s.manifest.items() if entry["category"] == "verbatim")
    dest, _entry = verbatim_entry
    canonical = s._get_canonical(_entry)
    abs_path = tmp_path / dest
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_text(canonical, encoding="utf-8")

    messages.clear()
    s.status(files_glob=dest)
    assert any("OK" in m and "OUTDATED" not in m for m in messages)


def test_status_reports_outdated_for_modified_file(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    verbatim_entry = next((dest, entry) for dest, entry in s.manifest.items() if entry["category"] == "verbatim")
    dest, _entry = verbatim_entry
    abs_path = tmp_path / dest
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_text("wrong content that differs from template", encoding="utf-8")

    messages.clear()
    s.status(files_glob=dest)
    assert any("OUTDATED" in m for m in messages)


def test_status_init_only_present_reports_ok(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    init_only_entry = next(
        (dest, entry)
        for dest, entry in s.manifest.items()
        if entry["category"] == "init-only" and not entry.get("when")
    )
    dest, _entry = init_only_entry
    abs_path = tmp_path / dest
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_text("anything — init-only files are never OUTDATED", encoding="utf-8")

    messages.clear()
    s.status(files_glob=dest)
    assert any("OK" in m for m in messages)
    assert not any("OUTDATED" in m for m in messages)


def test_status_strict_exits_when_drift(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    with pytest.raises(SystemExit):
        s.status(strict=True)


# ── Scaffolder.sync() ─────────────────────────────────────────────────────────


def test_sync_dry_run_does_not_write_files(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    s.sync(dry_run=True, yes=True)
    # No files should have been created under cwd
    created = [f for f in tmp_path.rglob("*") if f.is_file()]
    assert len(created) == 0


def test_sync_yes_writes_missing_files(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    s.sync(yes=True)
    assert any("Written" in m for m in messages)
    # At least some non-init-only files should now exist
    created = [f for f in tmp_path.rglob("*") if f.is_file()]
    assert len(created) > 0


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root writes read-only files")
def test_sync_goes_on_after_a_file_it_cannot_write(tmp_path):
    """A read-only managed file stopped the whole sync with a PermissionError traceback."""
    s, messages = _make_scaffolder(tmp_path)
    s.sync(yes=True)
    written = sorted(str(f.relative_to(tmp_path)) for f in tmp_path.rglob("*") if f.is_file() and not f.is_symlink())
    blocked = tmp_path / written[0]
    for name in written:  # every file drifts: the next sync rewrites them all
        (tmp_path / name).write_text("drifted\n")
    blocked.chmod(0o444)
    messages.clear()
    s.sync(yes=True)
    assert s.write_failures == [written[0]] and any(m.startswith(f"  Error    {written[0]}:") for m in messages)
    assert sum(1 for m in messages if "Written" in m) == len(written) - 1  # the others are still written
    blocked.chmod(0o644)


def test_sync_skips_up_to_date_files(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    # First sync: creates everything
    s.sync(yes=True)
    messages.clear()
    # Second sync: nothing should change
    s.sync(yes=True)
    written_count_2 = sum(1 for m in messages if "Written" in m)
    assert written_count_2 == 0


def test_sync_skips_init_only_files(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    # Write wrong content to an init-only file
    init_only_dest = next(
        dest for dest, entry in s.manifest.items() if entry["category"] == "init-only" and not entry.get("when")
    )
    abs_path = tmp_path / init_only_dest
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_text("custom content that sync must not touch", encoding="utf-8")

    messages.clear()
    s.sync(yes=True)
    # init-only file must be unchanged
    assert abs_path.read_text(encoding="utf-8") == "custom content that sync must not touch"


def test_sync_yes_false_confirm_exception_writes_nothing(tmp_path):
    """When typer.confirm raises (no TTY, stdin at EOF), nothing is written: no consent, no write."""
    s, messages = _make_scaffolder(tmp_path)
    with patch("typer.confirm", side_effect=Exception("no tty")):
        s.sync(yes=False)
    assert not any("Written" in m for m in messages)
    assert any("no answer possible" in m for m in messages)
    assert not [f for f in tmp_path.rglob("*") if f.is_file()]


# ── Scaffolder.init() ─────────────────────────────────────────────────────────


def test_init_creates_missing_files(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    s.init(yes=True)
    assert any("created" in m for m in messages)
    created = [f for f in tmp_path.rglob("*") if f.is_file()]
    assert len(created) > 0


def test_init_skips_existing_files(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    # Run init twice: second run must not overwrite
    s.init(yes=True)
    first_contents = {
        str(f.relative_to(tmp_path)): f.read_text(encoding="utf-8") for f in tmp_path.rglob("*") if f.is_file()
    }
    messages.clear()
    s.init(yes=True)
    assert any("exists" in m for m in messages)
    for rel_path, content in first_contents.items():
        assert (tmp_path / rel_path).read_text(encoding="utf-8") == content


def test_init_creates_standard_directories(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    s.init(yes=True)
    for d in ("src", "docs", ".github/workflows"):
        assert (tmp_path / d).is_dir()


def test_init_prompts_for_missing_vars(tmp_path):
    """With missing vars and yes=False, typer.prompt is called; exception → empty."""
    sparse_vars = {k: "" for k in _FULL_VARS}
    sparse_vars["YEAR"] = "2026"
    s, messages = _make_scaffolder(tmp_path, vars_dict=sparse_vars)
    with patch("typer.prompt", side_effect=Exception("no tty")) as prompt:
        s.init(yes=False)
    assert prompt.called
    # Should still complete without crashing
    assert any("created" in m for m in messages)


def test_init_yes_never_prompts(tmp_path):
    """--yes means no interactive prompt at all: missing vars stay empty (it used to block on stdin)."""
    sparse_vars = {k: "" for k in _FULL_VARS}
    sparse_vars["YEAR"] = "2026"
    s, messages = _make_scaffolder(tmp_path, vars_dict=sparse_vars)
    with patch("typer.prompt", side_effect=AssertionError("prompted under --yes")) as prompt:
        s.init(yes=True)
    assert not prompt.called
    assert any("created" in m for m in messages)


_TEMPLATED_PROJECT_OWNED = ("fpm.toml", "docs/ford.md", "docs/.vitepress/config.mts", "fobos")


@pytest.mark.parametrize("dest", _TEMPLATED_PROJECT_OWNED)
def test_init_renders_templated_project_owned_files(tmp_path, dest):
    """GH #205: init-only/patched entries with a templated/ source are rendered, not copied raw."""
    s, _ = _make_scaffolder(tmp_path)
    assert s.manifest[dest]["category"] in ("init-only", "patched")
    assert s.manifest[dest]["source"].startswith("templated/")
    s.init(yes=True)
    text = (tmp_path / dest).read_text(encoding="utf-8")
    assert s._unrendered(text) == []
    assert "MyProject" in text


def test_status_after_init_reports_no_unrendered(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    s.init(yes=True)
    assert not any(state == "unrendered" for _, state in s.drift())
    messages.clear()
    s.status()
    assert not any("UNRENDERED" in m for m in messages)


@pytest.mark.parametrize("dest", ["fpm.toml", "docs/.vitepress/config.mts"])
def test_status_flags_unrendered_project_owned_file(tmp_path, dest):
    """A project-owned file still holding {{VAR}} placeholders is drift, not OK."""
    s, messages = _make_scaffolder(tmp_path)
    abs_path = tmp_path / dest
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_text(s._read_template(s.manifest[dest]["source"]), encoding="utf-8")  # raw, as GH #205 wrote it
    assert (dest, "unrendered") in s.drift(files_glob=dest)
    messages.clear()
    s.status(files_glob=dest)
    assert any("UNRENDERED" in m and "{{NAME}}" in m for m in messages)
    with pytest.raises(SystemExit):
        s.status(files_glob=dest, strict=True)


def test_unrendered_ignores_github_and_template_engine_expressions(tmp_path):
    """Only project-variable tokens count: ${{ github.x }} or {{ group }} are not placeholders."""
    s, _ = _make_scaffolder(tmp_path)
    assert s._unrendered("${{ github.ref_name }} {{ group }} {{VAR}}") == []
    assert s._unrendered("name = {{NAME}}, year {{YEAR}}") == ["{{NAME}}", "{{YEAR}}"]


# ── Scaffolder.list_files() ───────────────────────────────────────────────────


def test_list_files_covers_all_categories(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    s.list_files()
    text = "\n".join(messages)
    assert "Verbatim" in text
    assert "Templated" in text


# ── Packaging: every manifest entry must ship with the package ───────────────


def test_every_manifest_source_is_packaged():
    """Each `source = X` in manifest.ini must resolve to a real file on disk
    relative to the installed `fobis` package.

    Regression test for a packaging bug: setuptools' ``scaffolds/**/*``
    glob in ``[tool.setuptools.package-data]`` does NOT descend into
    dot-directories (``.github/``, ``.vitepress/``).  Without explicit
    dot-directory patterns, the wheel ships without those files and
    ``fobis scaffold status`` aborts with FileNotFoundError on the very
    first .github workflow entry.

    This test checks the *currently installed* package's scaffolds tree,
    so it passes trivially in editable installs (the source tree is
    visible directly) but catches the bug when run against a wheel-
    installed package.
    """
    import configparser
    from pathlib import Path

    import fobis

    scaffolds_root = Path(fobis.__file__).parent / "scaffolds"
    manifest_path = scaffolds_root / "manifest.ini"
    assert manifest_path.is_file(), f"manifest.ini missing at {manifest_path}"

    parser = configparser.RawConfigParser()
    parser.optionxform = str
    parser.read(manifest_path)

    missing: list[str] = []
    for section in parser.sections():
        if not parser.has_option(section, "source"):
            continue
        source_rel = parser.get(section, "source").strip()
        candidate = scaffolds_root / source_rel
        if not candidate.is_file():
            missing.append(source_rel)

    assert not missing, (
        "Manifest references files that are not on disk in the installed "
        "package.  In wheel installs this means setuptools' package-data "
        "glob is missing patterns for the dot-directories in those paths.  "
        f"Missing: {missing}"
    )


def test_verbatim_json_templates_are_strict_json():
    """Every *.json under scaffolds/verbatim/ must parse as strict JSON.

    Verbatim scaffolds are copied byte-for-byte to user projects and then
    consumed by tools that enforce strict JSON (npm, jq, etc.). A trailing
    comma — accepted by editors and JS — silently ships an unusable file.
    Walk the verbatim tree and json.load() each candidate.
    """
    import json
    from pathlib import Path

    import fobis

    verbatim_root = Path(fobis.__file__).parent / "scaffolds" / "verbatim"
    assert verbatim_root.is_dir(), f"verbatim/ missing at {verbatim_root}"

    invalid: list[tuple[str, str]] = []
    for path in sorted(verbatim_root.rglob("*.json")):
        try:
            with path.open() as fh:
                json.load(fh)
        except json.JSONDecodeError as e:
            invalid.append((str(path.relative_to(verbatim_root)), str(e)))

    assert not invalid, (
        "Verbatim JSON templates fail strict parse — they will break "
        "downstream tools (npm ci, jq, etc.) in scaffolded projects:\n"
        + "\n".join(f"  {p}: {err}" for p, err in invalid)
    )


# ── Scaffolder symlink category ───────────────────────────────────────────────


def _inject_symlink_entry(s, dest="CONTRIBUTING.md", target="docs/guide/contributing.md"):
    """Add a synthetic symlink manifest entry so symlink behaviour is testable in isolation."""
    s.manifest[dest] = {
        "source": None,
        "category": "symlink",
        "executable": False,
        "target": target,
    }
    return dest, target


def test_symlink_ensure_creates_link_when_missing(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    dest, target = _inject_symlink_entry(s)
    abs_dest = tmp_path / dest
    changed = s._ensure_symlink(str(abs_dest), target)
    assert changed is True
    assert abs_dest.is_symlink()
    import os

    assert os.readlink(str(abs_dest)) == target


def test_symlink_ensure_replaces_regular_file(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    dest, target = _inject_symlink_entry(s)
    abs_dest = tmp_path / dest
    abs_dest.write_text("a stale regular CONTRIBUTING file", encoding="utf-8")
    assert abs_dest.is_file() and not abs_dest.is_symlink()

    changed = s._ensure_symlink(str(abs_dest), target)
    assert changed is True
    assert abs_dest.is_symlink()


def test_symlink_ensure_skips_correct_link(tmp_path):
    import os

    s, _ = _make_scaffolder(tmp_path)
    dest, target = _inject_symlink_entry(s)
    abs_dest = tmp_path / dest
    os.symlink(target, str(abs_dest))
    # Already correct → no change
    assert s._ensure_symlink(str(abs_dest), target) is False


def test_status_reports_symlink_drift_for_regular_file(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    dest, _target = _inject_symlink_entry(s)
    (tmp_path / dest).write_text("regular file, not a link", encoding="utf-8")
    messages.clear()
    s.status(files_glob=dest)
    assert any("SYMLINK" in m for m in messages)


def test_status_reports_ok_for_correct_symlink(tmp_path):
    import os

    s, messages = _make_scaffolder(tmp_path)
    dest, target = _inject_symlink_entry(s)
    os.symlink(target, str(tmp_path / dest))
    messages.clear()
    s.status(files_glob=dest)
    assert any("OK" in m and "SYMLINK" not in m for m in messages)
    assert not any("SYMLINK" in m for m in messages)


def test_sync_creates_symlink_and_never_writes_through(tmp_path):
    """sync replaces a regular file with a link; it must NOT overwrite the link target."""
    s, messages = _make_scaffolder(tmp_path)
    dest, target = _inject_symlink_entry(s)
    # Create the canonical target with known content
    abs_target = tmp_path / target
    abs_target.parent.mkdir(parents=True, exist_ok=True)
    abs_target.write_text("CANONICAL CONTRIBUTING CONTENT", encoding="utf-8")
    # And a stale regular file at the root dest
    (tmp_path / dest).write_text("stale root file", encoding="utf-8")

    s.sync(yes=True, files_glob=dest)
    assert (tmp_path / dest).is_symlink()
    # The target must be untouched — proves we did not write through the link
    assert abs_target.read_text(encoding="utf-8") == "CANONICAL CONTRIBUTING CONTENT"
    assert any("Linked" in m for m in messages)


def test_sync_dry_run_does_not_create_symlink(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    dest, _target = _inject_symlink_entry(s)
    s.sync(dry_run=True, yes=True, files_glob=dest)
    assert not (tmp_path / dest).exists()


# ── Scaffolder [scaffold] apt_packages parametrization ─────────────────────────


class _FakeFobos:
    """Minimal fobos stub exposing the getters get_project_vars consumes."""

    def __init__(self, apt_packages="", toolchain="linux-gnu", toolchain_packages=""):
        self._apt = apt_packages
        self._toolchain = toolchain
        self._image_pkgs = toolchain_packages

    def get_scaffold_config(self):
        return {"apt_packages": self._apt, "toolchain": self._toolchain, "toolchain_packages": self._image_pkgs}

    def get_project_info(self):
        return {
            "name": "Demo",
            "authors": [],
            "version": "",
            "summary": "",
            "repository": "",
            "website": "",
            "email": "",
            "year": "",
        }

    def get_dependencies(self):
        return {}


_TOOLCHAINS = "szaghi/fortran-toolchains/.github/workflows/"


def _rendered_workflow(tmp_path, dest, **cfg):
    """Render the managed workflow *dest* with the given [scaffold] configuration, parsed as YAML."""
    yaml = pytest.importorskip("yaml")
    s = Scaffolder(project_vars=get_project_vars(fobos=_KeysFobos(**cfg)), cwd=str(tmp_path))
    entry = s.manifest[dest]
    assert entry["category"] == "templated"
    text = s._get_canonical(entry)
    assert not re.search(r"\{\{[A-Z_]+\}\}", text), dest  # every project variable rendered (${{ }} is GitHub's)
    wf = yaml.safe_load(text)
    wf["on"] = wf.pop(True, wf.get("on"))  # YAML 1.1 loads the bare key `on` as the boolean True
    return text, wf


def test_ci_workflow_calls_the_reusable_test_workflow(tmp_path):
    """ci.yml (GH #211): a caller of fortran-toolchains' test.yml@v1 with the [scaffold] toolchain and packages."""
    _, wf = _rendered_workflow(tmp_path, ".github/workflows/ci.yml")
    assert wf["on"]["push"] == {"branches": ["**"], "tags-ignore": ["**"]} and "pull_request" in wf["on"]
    assert wf["concurrency"]["cancel-in-progress"] is True
    assert wf["permissions"] == {"contents": "read"}
    assert list(wf["jobs"]) == ["test"]
    test = wf["jobs"]["test"]
    assert test["uses"] == _TOOLCHAINS + "test.yml@v1"
    assert test["with"] == {"toolchain": "linux-gnu", "apt-packages": ""}
    _, wf = _rendered_workflow(
        tmp_path, ".github/workflows/ci.yml", toolchain="linux-oneapi", toolchain_packages="libx11-dev libxext-dev"
    )
    assert wf["jobs"]["test"]["with"] == {"toolchain": "linux-oneapi", "apt-packages": "libx11-dev libxext-dev"}


def test_docs_workflow_calls_the_reusable_docs_workflow(tmp_path):
    """docs.yml: after a successful CI run, docs.yml@v1 with the four permissions its jobs request (GitHub checks
    them at startup, even when nothing deploys)."""
    _, wf = _rendered_workflow(tmp_path, ".github/workflows/docs.yml", toolchain="linux-nvhpc", toolchain_packages="x")
    assert wf["on"]["workflow_run"] == {"workflows": ["CI"], "types": ["completed"]}
    assert "workflow_dispatch" in wf["on"]
    assert wf["permissions"] == {"contents": "read", "actions": "read", "pages": "write", "id-token": "write"}
    docs = wf["jobs"]["docs"]
    assert docs["uses"] == _TOOLCHAINS + "docs.yml@v1"
    assert docs["with"] == {"toolchain": "linux-nvhpc", "apt-packages": "x"}


def test_release_workflow_calls_release_then_install(tmp_path):
    """release.yml: release.yml@v1, then the project's install.yml from here (a release published with
    GITHUB_TOKEN starts no workflow, GH #203), with the tag passed explicitly."""
    _, release = _rendered_workflow(tmp_path, ".github/workflows/release.yml")
    _, install = _rendered_workflow(tmp_path, ".github/workflows/install.yml", apt_packages="zlib1g-dev")
    assert release["name"] == "Release Demo"
    assert release["on"]["push"]["tags"] == ["v[0-9]+.[0-9]+.[0-9]+"]
    assert release["permissions"] == {"contents": "write"}
    assert release["jobs"]["release"]["uses"] == _TOOLCHAINS + "release.yml@v1"
    caller = release["jobs"]["install"]
    assert caller["uses"] == "./.github/workflows/install.yml"
    assert caller["needs"] == "release"
    assert caller["with"]["tag"] == "${{ github.ref_name }}"
    assert caller["permissions"] == install["permissions"] == {"contents": "read"}
    assert "release" not in install["on"]
    assert install["on"]["workflow_call"]["inputs"]["tag"]["required"] is True
    assert install["on"]["workflow_dispatch"]["inputs"]["tag"]["required"] is True
    job = install["jobs"]["install"]
    assert job["uses"] == _TOOLCHAINS + "install.yml@v1"
    assert job["with"] == {"tag": "${{ inputs.tag }}", "apt-packages": "zlib1g-dev"}


def test_core_workflows_keep_no_inline_setup(tmp_path):
    """Nothing of the inline workflows is left: no local actions, no setup-node, no ubuntu-latest, no @v4."""
    for dest in ("ci", "docs", "release", "install"):
        text, _ = _rendered_workflow(tmp_path, f".github/workflows/{dest}.yml")
        for gone in ("setup-build-env", "run-coverage-analysis", "setup-node", "ubuntu-latest", "@v4", "container:"):
            assert gone not in text, (dest, gone)


def test_quoted_inputs_survive_a_quote(tmp_path):
    """A value is rendered inside a single-quoted scalar: a quote in it (doubled) still parses back unchanged."""
    _, wf = _rendered_workflow(tmp_path, ".github/workflows/ci.yml", toolchain_packages="it's")
    assert wf["jobs"]["test"]["with"]["apt-packages"] == "it's"


def test_retired_actions_are_in_the_manifest(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    for dest in (".github/actions/setup-build-env/action.yml", ".github/actions/run-coverage-analysis/action.yml"):
        assert s.manifest[dest]["category"] == "retired" and s.manifest[dest]["source"] is None


def test_sync_migrates_an_old_layout(tmp_path):
    """A project scaffolded before #211: the two actions are RETIRED, the four workflows OUTDATED; one sync rewrites
    the workflows as callers and deletes the actions (and .github/actions)."""
    s, _ = _make_scaffolder(tmp_path)
    for rel in (".github/actions/setup-build-env/action.yml", ".github/actions/run-coverage-analysis/action.yml"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("name: old\nruns:\n  using: composite\n", encoding="utf-8")
    (tmp_path / ".github/workflows").mkdir(parents=True)
    for name in ("ci", "docs", "release", "install"):
        (tmp_path / f".github/workflows/{name}.yml").write_text("name: old\n", encoding="utf-8")
    states = dict(s.drift())
    assert states[".github/actions/setup-build-env/action.yml"] == "retired"
    assert states[".github/actions/run-coverage-analysis/action.yml"] == "retired"
    for name in ("ci", "docs", "release", "install"):
        assert states[f".github/workflows/{name}.yml"] == "outdated"
    s.sync(yes=True, files_glob=".github/*")
    assert not (tmp_path / ".github/actions").exists()
    states = dict(s.drift(files_glob=".github/*"))
    assert all(state in ("ok", "inactive") for state in states.values()), states
    assert "uses: szaghi/fortran-toolchains/.github/workflows/test.yml@v1" in (
        tmp_path / ".github/workflows/ci.yml"
    ).read_text(encoding="utf-8")


# ── Scaffold run_tests.sh --np (MPI) support ──────────────────────────────────


def test_run_tests_sh_auto_dispatches_mpi_binaries(tmp_path):
    """run_tests.sh runs *mpi* binaries under mpirun, others serially; non-MPI
    projects never invoke mpirun and --np overrides the rank count."""
    import os
    import shutil
    import stat
    import subprocess
    from pathlib import Path

    import fobis

    src = Path(fobis.__file__).parent / "scaffolds" / "verbatim" / "scripts" / "run_tests.sh"
    script = tmp_path / "run_tests.sh"
    shutil.copy(src, script)

    exe_dir = tmp_path / "exe"
    exe_dir.mkdir()
    for nm in ("foo_test", "baz_mpi_test"):
        p = exe_dir / nm
        p.write_text("#!/bin/bash\nexit 0\n")
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    xf = exe_dir / "bar_xfail_test"
    xf.write_text("#!/bin/bash\nexit 1\n")
    xf.chmod(xf.stat().st_mode | stat.S_IEXEC)

    # Fake mpirun records every invocation to a proof file, then execs the target.
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    proof = tmp_path / "mpirun_calls"
    mpirun = fakebin / "mpirun"
    mpirun.write_text(f'#!/bin/bash\necho "$@" >> {proof}\nshift 2\nexec "$@"\n')
    mpirun.chmod(mpirun.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ, PATH=f"{fakebin}:{os.environ['PATH']}")

    # Default: only the *mpi* binary is wrapped, at -np 2; serial + xfail still classified.
    r = subprocess.run(["bash", str(script)], cwd=tmp_path, capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "PASS" in r.stdout and "XFAIL" in r.stdout
    calls = proof.read_text()
    assert "exe/baz_mpi_test" in calls and "-np 2" in calls
    assert "foo_test" not in calls  # non-mpi binary ran serially

    # --np overrides the rank count for mpi binaries.
    proof.unlink()
    subprocess.run(["bash", str(script), "--np", "4"], cwd=tmp_path, capture_output=True, text=True, env=env)
    assert "-np 4" in proof.read_text()

    # A project with no *mpi* binaries never invokes mpirun.
    (exe_dir / "baz_mpi_test").unlink()
    proof.unlink()
    subprocess.run(["bash", str(script)], cwd=tmp_path, capture_output=True, text=True, env=env)
    assert not proof.exists()


def test_run_tests_sh_checks_expected_results(tmp_path):
    """run_tests.sh compares the output of a test with its <name>.result, if the project has one:
    a doctest printing F (exit 0) fails; a test without result is judged by its exit status only."""
    import shutil
    import stat
    import subprocess
    from pathlib import Path

    import fobis

    src = Path(fobis.__file__).parent / "scaffolds" / "verbatim" / "scripts" / "run_tests.sh"
    script = tmp_path / "run_tests.sh"
    shutil.copy(src, script)

    exe_dir = tmp_path / "exe"
    exe_dir.mkdir()
    for nm, body in (
        ("m-doctest-1", "echo ' T'"),  # matches its result, surrounding white space ignored
        ("m-doctest-11", "echo F"),  # differs from its result: the name of m-doctest-1 must not match it
        ("plain_test", "echo F"),  # no result: exit status only
    ):
        p = exe_dir / nm
        p.write_text(f"#!/bin/bash\n{body}\n")
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    results = tmp_path / "src" / "tests" / "m"
    results.mkdir(parents=True)
    (results / "m-doctest-1.result").write_text("T")
    (results / "m-doctest-11.result").write_text("T")
    (exe_dir / "plain_test.result").write_text("T")  # inside the build directory: ignored

    r = subprocess.run(["bash", str(script)], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 1, r.stdout + r.stderr
    lines = r.stdout.splitlines()
    assert any("PASS" in line and "m-doctest-1" in line and "m-doctest-11" not in line for line in lines)
    assert any(
        "FAIL" in line and "m-doctest-11" in line and "src/tests/m/m-doctest-11.result" in line for line in lines
    )
    assert any("PASS" in line and "plain_test" in line for line in lines)
    assert "2/3 passed" in r.stdout


def test_run_tests_sh_caps_virtual_memory(tmp_path):
    """run_tests.sh --vmem KB runs every test under `ulimit -v KB`; a non-numeric cap is rejected."""
    import shutil
    import stat
    import subprocess
    from pathlib import Path

    import fobis

    src = Path(fobis.__file__).parent / "scaffolds" / "verbatim" / "scripts" / "run_tests.sh"
    script = tmp_path / "run_tests.sh"
    shutil.copy(src, script)

    exe_dir = tmp_path / "exe"
    exe_dir.mkdir()
    p = exe_dir / "limit_test"
    p.write_text('#!/bin/bash\n[[ "$(ulimit -v)" == 500000 ]]\n')
    p.chmod(p.stat().st_mode | stat.S_IEXEC)

    r = subprocess.run(["bash", str(script), "--vmem", "500000"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    r = subprocess.run(["bash", str(script)], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 1  # no cap by default
    r = subprocess.run(["bash", str(script), "--vmem", "4G"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 2
    assert "Invalid --vmem" in r.stderr


def test_run_tests_sh_runs_another_directory(tmp_path):
    """--exe-dir DIR runs the binaries of DIR only, a trailing slash accepted, and looks for no expected result in it; a
    directory that does not exist is an error (it passed with no test run). GH #219."""
    import shutil
    import subprocess
    from pathlib import Path

    import fobis

    script = tmp_path / "run_tests.sh"
    shutil.copy(Path(fobis.__file__).parent / "scaffolds" / "verbatim" / "scripts" / "run_tests.sh", script)
    for directory, name in (("exe", "double"), ("exe-r4", "single")):
        (tmp_path / directory).mkdir()
        test = tmp_path / directory / f"{name}_test"
        test.write_text("#!/bin/bash\necho ok\n")
        test.chmod(0o755)
        (tmp_path / directory / f"{name}_test.result").write_text("not ok\n")  # a build product, not a reference

    def run(*args):
        return subprocess.run(["bash", str(script), *args], cwd=tmp_path, capture_output=True, text=True, check=False)

    for args in (("--exe-dir", "exe-r4"), ("--exe-dir", "exe-r4/"), ("-e", "./exe-r4/")):
        out = run(*args)
        assert out.returncode == 0 and "single_test" in out.stdout and "double" not in out.stdout, (args, out.stdout)
    out = run()
    assert out.returncode == 0 and "double_test" in out.stdout and "single" not in out.stdout
    out = run("--exe-dir", "exe-r8")
    assert out.returncode == 2 and "No directory exe-r8" in out.stderr


def test_matrix_sh_fetches_the_dependencies(tmp_path):
    """The generated scripts/ci/matrix.sh runs on a fresh checkout of a project with a dependency (GH #219): without its
    fetch, every matrix job failed at the first use of the dependency. Real git and gfortran."""
    import shutil
    import subprocess
    import sys

    if not (shutil.which("gfortran") and shutil.which("git")):
        pytest.skip("gfortran and git")

    def git(cwd, *args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", *identity, *args], cwd=cwd, check=True, capture_output=True)

    dep = tmp_path / "dep"
    (dep / "src").mkdir(parents=True)
    (dep / "src" / "answers.f90").write_text("module answers\ninteger, parameter :: answer = 42\nend module\n")
    git(dep, "init", "-q")
    git(dep, "add", ".")
    git(dep, "commit", "-q", "-m", "one")
    project = tmp_path / "project"
    (project / "src").mkdir(parents=True)
    (project / "src" / "t.f90").write_text("program t\nuse answers\nif (answer /= 42) error stop\nend program\n")
    (project / "fobos").write_text(
        f"[scaffold]\nmatrix = linux-gnu\n\n[dependencies]\ndeps_dir = third_party\ndep = {dep.as_uri()}\n\n"
        "[modes]\nmodes = tests-gnu\n\n[tests-gnu]\ncompiler = gnu\ncflags = -c\nbuild_dir = exe\n"
        "src = ./src/ third_party/dep/\n"
    )
    s, _ = _make_scaffolder(project)
    s.config = _scaffold_config(project)
    s.init(yes=True)
    text = (project / "scripts/ci/matrix.sh").read_text(encoding="utf-8")
    assert text.index("fobis fetch") < text.index("fobis build")
    assert s.hints() == []
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "fobis").write_text(f'#!/bin/sh\nexec "{sys.executable}" -m fobis "$@"\n')
    (stub / "fobis").chmod(0o755)
    env = {**os.environ, "PATH": f"{stub}{os.pathsep}{os.environ['PATH']}", "FC": "gfortran", "HOME": str(tmp_path)}
    env |= {"TOOLCHAIN": "linux-gnu", "TOOLCHAIN_OS": "linux", "TOOLCHAIN_FAMILY": "gnu"}

    def matrix():
        return subprocess.run(
            ["bash", "scripts/ci/matrix.sh"], cwd=project, env=env, capture_output=True, text=True, check=False
        )

    out = matrix()
    assert out.returncode == 0 and "1/1 passed" in out.stdout, out.stdout + out.stderr
    # an older script: the matrix fails, and status says why
    (project / "scripts/ci/matrix.sh").write_text(text.replace("fobis fetch #", "#"), encoding="utf-8")
    shutil.rmtree(project / "third_party")
    shutil.rmtree(project / "exe")
    assert matrix().returncode != 0
    (hint,) = s.hints()
    assert "scripts/ci/matrix.sh does not fetch" in hint


def test_no_hint_without_a_fetched_dependency(tmp_path):
    """A project with path= dependencies only, or no matrix, is not told to fetch."""
    (tmp_path / "scripts" / "ci").mkdir(parents=True)
    (tmp_path / "scripts" / "ci" / "matrix.sh").write_text("# fobis fetch\nfobis build\n")
    for matrix, spec, hinted in (
        ("matrix = linux-gnu", "path=../dep", 0),
        ("", "https://github.com/o/dep", 0),
        ("matrix = linux-gnu", "https://github.com/o/dep :: tag=v1", 1),
    ):
        (tmp_path / "fobos").write_text(f"[scaffold]\n{matrix}\n\n[dependencies]\ndeps_dir = deps\ndep = {spec}\n")
        s, _ = _make_scaffolder(tmp_path)
        s.config = _scaffold_config(tmp_path)
        assert len(s.hints()) == hinted


# ── Scaffolder `patched` category ─────────────────────────────────────────────

# Minimal VitePress-config shapes exercising each patch state. The title/nav
# lines stand in for arbitrary project-owned content that must survive untouched.
_CFG_CLEAN_VITE = """\
export default {
  title: 'MyProject',
  themeConfig: { nav: [{ text: 'Home', link: '/' }] },
  vite: {
    optimizeDeps: {
      include: ['mermaid'],
    },
  },
}
"""

_CFG_ALREADY_PATCHED = """\
export default {
  title: 'MyProject',
  vite: {
    build: {
      target: 'es2022',
    },
  },
}
"""

_CFG_USER_BUILD_BLOCK = """\
export default {
  title: 'MyProject',
  vite: {
    build: {
      chunkSizeWarningLimit: 900,
    },
  },
}
"""

_CFG_NO_VITE = """\
export default {
  title: 'MyProject',
  themeConfig: { nav: [] },
}
"""


def _patched_dest_and_scaffolder(tmp_path, content):
    s, messages = _make_scaffolder(tmp_path)
    dest = next(d for d, e in s.manifest.items() if e["category"] == "patched")
    abs_path = tmp_path / dest
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_text(content, encoding="utf-8")
    messages.clear()
    return s, messages, dest, abs_path


def test_manifest_has_patched_category(tmp_path):
    """config.mts is `patched`, not `init-only`, and names its fragment."""
    s, _ = _make_scaffolder(tmp_path)
    entry = s.manifest["docs/.vitepress/config.mts"]
    assert entry["category"] == "patched"
    assert entry["patches"] == ["vite-es2022-target"]
    assert "vite-es2022-target" in s.patches


def test_patched_probe_present_is_ok(tmp_path):
    """A file already carrying the fragment reports OK and sync leaves it byte-identical."""
    s, messages, dest, abs_path = _patched_dest_and_scaffolder(tmp_path, _CFG_ALREADY_PATCHED)
    before = abs_path.read_text(encoding="utf-8")

    s.status(files_glob=dest)
    assert any("OK" in m for m in messages)
    assert not any(("PATCH" in m or "MANUAL" in m) for m in messages)

    messages.clear()
    s.sync(yes=True, files_glob=dest)
    assert abs_path.read_text(encoding="utf-8") == before


def test_patched_inserts_into_clean_vite_block(tmp_path):
    """A clean `vite: {` with no `build:` gets the fragment; project content survives."""
    s, messages, dest, abs_path = _patched_dest_and_scaffolder(tmp_path, _CFG_CLEAN_VITE)

    s.status(files_glob=dest)
    assert any("PATCH" in m for m in messages)

    messages.clear()
    s.sync(yes=True, files_glob=dest)
    out = abs_path.read_text(encoding="utf-8")
    assert "target: 'es2022'" in out
    # project-owned lines untouched
    assert "title: 'MyProject'," in out
    assert "include: ['mermaid']," in out
    # fragment nested one level inside the 2-space `vite:` block → 4-space indent
    assert "    build: {\n      target: 'es2022',\n    },\n" in out
    # idempotent: a second sync is a no-op
    messages.clear()
    s.sync(yes=True, files_glob=dest)
    assert not any("Patched" in m for m in messages)


def test_patched_refuses_when_guard_present(tmp_path):
    """A user-owned `build: {` block blocks auto-insertion; file is left untouched."""
    s, messages, dest, abs_path = _patched_dest_and_scaffolder(tmp_path, _CFG_USER_BUILD_BLOCK)
    before = abs_path.read_text(encoding="utf-8")

    s.status(files_glob=dest)
    assert any("MANUAL" in m for m in messages)

    messages.clear()
    s.sync(yes=True, files_glob=dest)
    assert abs_path.read_text(encoding="utf-8") == before  # never written
    assert any("manual insertion" in m for m in messages)
    assert any("target: 'es2022'" in m for m in messages)  # fragment printed for the user


def test_patched_refuses_when_no_anchor(tmp_path):
    """No `vite: {` anchor at all → refuse to guess; file untouched, fragment printed."""
    s, messages, dest, abs_path = _patched_dest_and_scaffolder(tmp_path, _CFG_NO_VITE)
    before = abs_path.read_text(encoding="utf-8")

    s.status(files_glob=dest)
    assert any("MANUAL" in m for m in messages)

    messages.clear()
    s.sync(yes=True, files_glob=dest)
    assert abs_path.read_text(encoding="utf-8") == before
    assert any("manual insertion" in m for m in messages)


def test_patched_dry_run_does_not_write(tmp_path):
    """dry_run shows the diff but never writes the patched file."""
    s, messages, dest, abs_path = _patched_dest_and_scaffolder(tmp_path, _CFG_CLEAN_VITE)
    before = abs_path.read_text(encoding="utf-8")

    s.sync(dry_run=True, yes=True, files_glob=dest)
    assert abs_path.read_text(encoding="utf-8") == before
    assert any("target: 'es2022'" in m for m in messages)  # diff was shown


def test_patched_missing_file_is_not_created_by_sync(tmp_path):
    """sync does not create an absent patched file — that is init's job."""
    s, _messages = _make_scaffolder(tmp_path)
    dest = next(d for d, e in s.manifest.items() if e["category"] == "patched")
    s.sync(yes=True, files_glob=dest)
    assert not (tmp_path / dest).exists()


# ── Release notes: release.yml must find the heading cliff.toml writes ──────


def _scaffold_text(rel):
    from importlib import resources

    return (resources.files("fobis") / "scaffolds" / rel).read_text(encoding="utf-8")


def _cliff_heading(tag):
    """Render the version heading of the scaffolded cliff.toml for `tag`."""
    import re

    line = next(ln for ln in _scaffold_text("verbatim/cliff.toml").splitlines() if ln.startswith("## [{{ version"))
    version = tag
    if 'trim_start_matches(pat="v")' in line:
        version = tag[1:] if tag.startswith("v") else tag
    line = re.sub(r"\{\{ version[^}]*\}\}", version, line)
    return re.sub(r"\{\{ timestamp[^}]*\}\}", "2026-01-31", line)


def test_cliff_heading_matches_the_release_notes_extraction():
    """The release notes are the tag's CHANGELOG.md section, extracted by fortran-toolchains' release workflow
    (scripts/release-notes.py: a heading ``## [v?X.Y.Z]``): the heading the scaffolded cliff.toml writes must match it
    (GH #202: cliff.toml strips the tag's "v", the old inline script searched for it)."""
    import re

    heading = _cliff_heading("v1.2.3")
    assert re.match(r"^## \[v?1\.2\.3\]", heading), heading


# ── Conditional (when = KEY) and retired manifest entries (GH #211 step 1) ───


def _inject_entry(s, dest, category="templated", when=None, source="verbatim/cliff.toml"):
    """Add a synthetic manifest entry (a conditional or a retired one) so its states are testable in isolation."""
    s.manifest[dest] = {
        "source": None if category == "retired" else source,
        "category": category,
        "executable": False,
        "target": None,
        "patches": [],
        "when": when,
    }
    return dest


def _states(s):
    return dict(s.drift())


def test_when_entry_active_only_with_its_key(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    dest = _inject_entry(s, ".github/workflows/fpm.yml", when="fpm")
    assert _states(s)[dest] == "inactive"  # key unset, file absent: not drift
    for value in ("", "false", "No", "off", "0"):
        s.config = {"fpm": value}
        assert not s._active(s.manifest[dest]), value
    for value in ("true", "linux-gnu macos-gnu", ["src/tests"], True):
        s.config = {"fpm": value}
        assert s._active(s.manifest[dest]), value
    s.config = {"fpm": "true"}
    assert _states(s)[dest] == "missing"


def test_when_entry_hand_written_is_unmanaged_drift(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    dest = _inject_entry(s, ".github/workflows/fpm.yml", when="fpm")
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / dest).write_text("name: my own fpm\n", encoding="utf-8")
    assert _states(s)[dest] == "unmanaged"
    messages.clear()
    s.status(files_glob=dest)
    assert any("UNMANAGED" in m and "[scaffold] fpm" in m for m in messages)
    with pytest.raises(SystemExit):
        s.status(files_glob=dest, strict=True)
    # sync never touches it: the key decides
    s.sync(yes=True, files_glob=dest)
    assert (tmp_path / dest).read_text(encoding="utf-8") == "name: my own fpm\n"
    # skip silences it like any managed file
    s.skip = [dest]
    assert _states(s)[dest] == "skipped"


def test_when_entry_inactive_is_not_listed_by_status_nor_created(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    dest = _inject_entry(s, ".github/workflows/matrix.yml", when="matrix")
    messages.clear()
    s.status(files_glob=dest, strict=True)  # no drift: no exit
    assert not any(dest in m for m in messages)
    s.init(yes=True)
    assert not (tmp_path / dest).exists()
    s.sync(yes=True, files_glob=dest)
    assert not (tmp_path / dest).exists()
    s.config = {"matrix": "linux-gnu"}
    s.sync(yes=True, files_glob=dest)
    assert (tmp_path / dest).exists()


def test_when_init_only_present_is_the_projects(tmp_path):
    """A project-owned conditional file (init-only) is never UNMANAGED: it is the project's whatever the key."""
    s, _ = _make_scaffolder(tmp_path)
    dest = _inject_entry(s, "scripts/ci/matrix.sh", category="init-only", when="matrix")
    (tmp_path / "scripts/ci").mkdir(parents=True)
    (tmp_path / dest).write_text("echo mine\n", encoding="utf-8")
    assert _states(s)[dest] == "inactive"


def test_retired_entry_present_is_drift_and_sync_deletes_it(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    dest = _inject_entry(s, ".github/actions/old-action/action.yml", category="retired")
    assert dest not in _states(s)  # absent: not listed
    (tmp_path / ".github/actions/old-action").mkdir(parents=True)
    (tmp_path / ".github/actions/keep").mkdir(parents=True)
    (tmp_path / dest).write_text("name: old\nruns: {}\n", encoding="utf-8")
    assert _states(s)[dest] == "retired"
    messages.clear()
    s.status(files_glob=dest)
    assert any("RETIRED" in m for m in messages)
    with pytest.raises(SystemExit):
        s.status(files_glob=dest, strict=True)
    # dry run: shown (as a deletion diff), kept
    messages.clear()
    s.sync(dry_run=True, files_glob=dest)
    assert (tmp_path / dest).exists()
    assert any("-name: old" in m for m in messages)
    # a refused or unanswerable prompt keeps it
    with patch("fobis.Scaffolder.typer.confirm", side_effect=EOFError):
        s.sync(files_glob=dest)
    assert (tmp_path / dest).exists()
    with patch("fobis.Scaffolder.typer.confirm", return_value=False):
        s.sync(files_glob=dest)
    assert (tmp_path / dest).exists()
    # --yes deletes it and the directory it empties, not a sibling nor the parent still holding one
    s.sync(yes=True, files_glob=dest)
    assert not (tmp_path / dest).exists()
    assert not (tmp_path / ".github/actions/old-action").exists()
    assert (tmp_path / ".github/actions/keep").is_dir()
    assert dest not in _states(s)


def test_retired_entry_deletion_removes_emptied_parents_not_the_root(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    dest = _inject_entry(s, ".github/actions/old/action.yml", category="retired")
    (tmp_path / ".github/actions/old").mkdir(parents=True)
    (tmp_path / dest).write_text("x\n", encoding="utf-8")
    s.sync(yes=True, files_glob=dest)
    assert not (tmp_path / ".github").exists()
    assert tmp_path.is_dir()


def test_retired_and_conditional_entries_in_list(tmp_path):
    s, messages = _make_scaffolder(tmp_path)
    _inject_entry(s, ".github/workflows/fpm.yml", when="fpm")
    _inject_entry(s, ".github/actions/old/action.yml", category="retired")
    messages.clear()
    s.list_files()
    text = "\n".join(messages)
    assert ".github/workflows/fpm.yml (when [scaffold] fpm is set)" in text
    assert "Retired files" in text and ".github/actions/old/action.yml" in text


def test_ecosystem_drift_counts_retired_and_unmanaged_not_inactive(tmp_path, monkeypatch):
    from fobis import Ecosystem as eco_mod

    s, _ = _make_scaffolder(tmp_path)
    for dest in list(s.manifest):
        del s.manifest[dest]
    _inject_entry(s, ".github/workflows/fpm.yml", when="fpm")  # inactive
    _inject_entry(s, ".github/workflows/matrix.yml", when="matrix")  # unmanaged
    _inject_entry(s, ".github/actions/old/action.yml", category="retired")  # retired
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / ".github/actions/old").mkdir(parents=True)
    (tmp_path / ".github/workflows/matrix.yml").write_text("x\n", encoding="utf-8")
    (tmp_path / ".github/actions/old/action.yml").write_text("x\n", encoding="utf-8")
    monkeypatch.setattr(eco_mod, "scaffold_for", lambda path: s)
    assert eco_mod._scaffold_drift(str(tmp_path)) == 2


# ── The [scaffold] keys as template variables (GH #211 step 2) ────────────────


class _KeysFobos(_FakeFobos):
    """A fobos stub returning a full [scaffold] configuration."""

    def __init__(self, **cfg):
        super().__init__()
        self._cfg = cfg

    def get_scaffold_config(self):
        base = super().get_scaffold_config()
        base.update({"skip": [], "deprecated": []})
        base.update(self._cfg)
        return base


def test_scaffold_keys_become_template_variables():
    v = get_project_vars(
        fobos=_KeysFobos(
            toolchain="linux-oneapi",
            toolchain_packages="libx11-dev  libwayland-dev",
            apt_packages="zlib1g-dev",
            docs_examples="docs/examples docs/public/figures",
            doctests_sync="src/tests",
            matrix="linux-gnu macos-gnu",
            matrix_script="scripts/ci/platforms.sh",
            matrix_display="true",
            matrix_brew_packages="sdl3",
            matrix_msys2_packages="sdl3 mesa",
        )
    )
    assert v["SCAFFOLD_TOOLCHAIN"] == "linux-oneapi"
    assert v["SCAFFOLD_TOOLCHAIN_PACKAGES"] == "libx11-dev libwayland-dev"
    assert v["SCAFFOLD_INSTALL_PACKAGES"] == "zlib1g-dev"
    assert v["SCAFFOLD_DOCS_EXAMPLES"] == "docs/examples docs/public/figures"
    assert v["SCAFFOLD_DOCTESTS_SYNC"] == "src/tests"
    assert v["SCAFFOLD_MATRIX"] == "linux-gnu macos-gnu"
    assert v["SCAFFOLD_MATRIX_SCRIPT"] == "scripts/ci/platforms.sh"
    assert v["SCAFFOLD_MATRIX_DISPLAY"] == "true"
    assert v["SCAFFOLD_MATRIX_BREW_PACKAGES"] == "sdl3"
    assert v["SCAFFOLD_MATRIX_MSYS2_PACKAGES"] == "sdl3 mesa"


def test_scaffold_key_variables_defaults_and_quoting():
    v = get_project_vars(fobos=None)
    assert v["SCAFFOLD_TOOLCHAIN"] == "linux-gnu"
    assert v["SCAFFOLD_MATRIX_SCRIPT"] == "scripts/ci/matrix.sh" and v["SCAFFOLD_MATRIX_DISPLAY"] == "false"
    assert v["SCAFFOLD_TOOLCHAIN_PACKAGES"] == "" and v["SCAFFOLD_MATRIX"] == ""
    # rendered inside single-quoted YAML scalars: a quote is doubled
    q = get_project_vars(fobos=_KeysFobos(matrix_script="scripts/ci/it's.sh"))
    assert q["SCAFFOLD_MATRIX_SCRIPT"] == "scripts/ci/it''s.sh"


# ── Optional workflows, managed while their [scaffold] key is set (GH #211 step 4) ───


_OPTIONAL = {
    ".github/workflows/docs-examples.yml": "docs_examples",
    ".github/workflows/doctests-sync.yml": "doctests_sync",
    ".github/workflows/fpm.yml": "fpm",
    ".github/workflows/matrix.yml": "matrix",
}


def test_optional_workflows_are_conditional_entries(tmp_path):
    s, _ = _make_scaffolder(tmp_path)
    for dest, key in _OPTIONAL.items():
        assert s.manifest[dest]["when"] == key and s.manifest[dest]["category"] == "templated"
    script = s.manifest["scripts/ci/matrix.sh"]
    assert script["when"] == "matrix matrix_script=scripts/ci/matrix.sh"
    assert script["category"] == "init-only" and script["executable"]


def test_generated_checks_call_the_reusable_generated_workflow(tmp_path):
    for dest, command, paths in (
        (".github/workflows/docs-examples.yml", "bash scripts/docs_examples.sh", "docs/examples docs/public/figures"),
        (".github/workflows/doctests-sync.yml", "bash scripts/sync_doctests.sh", "src/tests"),
    ):
        key = "docs_examples" if "examples" in dest else "doctests_sync"
        _, wf = _rendered_workflow(tmp_path, dest, toolchain="linux-oneapi", toolchain_packages="x11", **{key: paths})
        assert wf["on"]["push"] == {"branches": ["**"], "tags-ignore": ["**"]} and "pull_request" in wf["on"]
        assert wf["permissions"] == {"contents": "read"}
        check = wf["jobs"]["check"]
        assert check["uses"] == _TOOLCHAINS + "generated.yml@v1"
        assert check["with"] == {"command": command, "paths": paths, "toolchain": "linux-oneapi", "apt-packages": "x11"}


def test_fpm_workflow_calls_the_reusable_fpm_workflow(tmp_path):
    _, wf = _rendered_workflow(tmp_path, ".github/workflows/fpm.yml", fpm="true", toolchain="linux-gnu")
    assert wf["jobs"]["fpm"]["uses"] == _TOOLCHAINS + "fpm.yml@v1"
    assert wf["jobs"]["fpm"]["with"] == {"toolchain": "linux-gnu", "apt-packages": ""}


def test_matrix_workflow_calls_the_reusable_matrix_workflow(tmp_path):
    _, wf = _rendered_workflow(
        tmp_path,
        ".github/workflows/matrix.yml",
        matrix="linux-gnu linux-nvhpc macos-gnu windows-gnu",
        matrix_script="scripts/ci/platforms.sh",
        matrix_display="true",
        toolchain_packages="libx11-dev",
        matrix_brew_packages="sdl3",
        matrix_msys2_packages="sdl3 mesa",
    )
    job = wf["jobs"]["matrix"]
    assert job["uses"] == _TOOLCHAINS + "matrix.yml@v1"
    assert job["with"] == {
        "toolchains": "linux-gnu linux-nvhpc macos-gnu windows-gnu",
        "script": "scripts/ci/platforms.sh",
        "display": True,  # a boolean input: rendered unquoted
        "apt-packages": "libx11-dev",
        "brew-packages": "sdl3",
        "msys2-packages": "sdl3 mesa",
    }
    _, wf = _rendered_workflow(tmp_path, ".github/workflows/matrix.yml", matrix="linux-gnu")
    assert wf["jobs"]["matrix"]["with"]["display"] is False
    assert wf["jobs"]["matrix"]["with"]["script"] == "scripts/ci/matrix.sh"


def test_optional_workflows_follow_their_keys(tmp_path):
    """Keys unset: nothing created, nothing listed; set: init and sync write them, init creates the matrix script
    once and sync never rewrites it; a hand-written one with its key unset is UNMANAGED."""
    s, _ = _make_scaffolder(tmp_path)
    s.init(yes=True)
    for dest in [*_OPTIONAL, "scripts/ci/matrix.sh"]:
        assert not (tmp_path / dest).exists(), dest
    assert all(state != "missing" for dest, state in s.drift() if dest in _OPTIONAL)
    s.config = {
        "docs_examples": "docs/examples",
        "doctests_sync": "src/tests",
        "fpm": "true",
        "matrix": "linux-gnu",
        "matrix_script": "scripts/ci/matrix.sh",
    }
    s.vars.update(
        SCAFFOLD_DOCS_EXAMPLES="docs/examples", SCAFFOLD_DOCTESTS_SYNC="src/tests", SCAFFOLD_MATRIX="linux-gnu"
    )
    states = dict(s.drift())
    assert all(states[dest] == "missing" for dest in _OPTIONAL)
    assert states["scripts/ci/matrix.sh"] == "missing"
    s.sync(yes=True)
    assert all((tmp_path / dest).exists() for dest in _OPTIONAL)
    script = tmp_path / "scripts/ci/matrix.sh"  # a missing conditional init-only file: sync creates it too
    assert script.exists() and os.access(script, os.X_OK)
    script.write_text("echo mine\n", encoding="utf-8")
    s.sync(yes=True)
    assert script.read_text(encoding="utf-8") == "echo mine\n"
    assert all(state in ("ok", "skipped") for dest, state in s.drift() if dest in [*_OPTIONAL, str(script)])
    # the key unset again: the files are hand-written now
    s.config = {}
    states = dict(s.drift())
    assert all(states[dest] == "unmanaged" for dest in _OPTIONAL)
    assert states["scripts/ci/matrix.sh"] == "inactive"


# ── Review fixes (GH #211 step 7) ────────────────────────────────────────────


def test_retired_file_still_used_is_kept(tmp_path):
    """A retired action a remaining workflow still uses (a project-owned hdf5.yml, a skipped install.yml) is reported
    with its users and never deleted: the deletion would break those jobs."""
    s, messages = _make_scaffolder(tmp_path)
    dest = ".github/actions/setup-build-env/action.yml"
    (tmp_path / ".github/actions/setup-build-env").mkdir(parents=True)
    (tmp_path / dest).write_text("name: old\n", encoding="utf-8")
    (tmp_path / ".github/workflows").mkdir(parents=True)
    hdf5 = tmp_path / ".github/workflows/hdf5.yml"
    hdf5.write_text("jobs:\n  t:\n    steps:\n    - uses: ./.github/actions/setup-build-env\n", encoding="utf-8")
    messages.clear()
    s.status(files_glob=dest)
    assert any("RETIRED" in m and "still used by .github/workflows/hdf5.yml" in m for m in messages)
    s.sync(yes=True, files_glob=dest)
    assert (tmp_path / dest).exists()
    # a longer name sharing the prefix is not a use
    hdf5.write_text("    - uses: ./.github/actions/setup-build-env-2\n", encoding="utf-8")
    assert s._retired_users(dest) == []
    s.sync(yes=True, files_glob=dest)
    assert not (tmp_path / dest).exists()


def test_retired_file_under_a_symlinked_directory_is_not_deleted(tmp_path):
    s, _ = _make_scaffolder(tmp_path / "p")
    outside = tmp_path / "outside" / "setup-build-env"
    outside.mkdir(parents=True)
    (outside / "action.yml").write_text("x\n", encoding="utf-8")
    (tmp_path / "p" / ".github").mkdir(parents=True)
    os.symlink(tmp_path / "outside", tmp_path / "p" / ".github" / "actions")
    s.sync(yes=True, files_glob=".github/actions/*")
    assert (outside / "action.yml").exists()
    assert s.write_failures == [".github/actions/setup-build-env/action.yml"]


def test_matrix_script_follows_matrix_script(tmp_path):
    """The default script is managed only while matrix.yml runs it: with another matrix_script, nothing is created
    and nothing is reported missing."""
    s, _ = _make_scaffolder(tmp_path)
    s.config = {"matrix": "linux-gnu", "matrix_script": "scripts/ci/run.sh"}
    assert dict(s.drift())["scripts/ci/matrix.sh"] == "inactive"
    s.init(yes=True)
    s.sync(yes=True)
    assert not (tmp_path / "scripts/ci/matrix.sh").exists()
    s.config["matrix_script"] = "scripts/ci/matrix.sh"
    assert dict(s.drift())["scripts/ci/matrix.sh"] == "missing"
    with patch("fobis.Scaffolder.typer.confirm", side_effect=EOFError):  # no consent: not created
        s.sync(files_glob="scripts/ci/matrix.sh")
    assert not (tmp_path / "scripts/ci/matrix.sh").exists()
    s.sync(yes=True, files_glob="scripts/ci/matrix.sh")
    assert (tmp_path / "scripts/ci/matrix.sh").exists()


def test_retired_action_used_only_by_managed_workflows_goes_in_one_sync(tmp_path):
    """The old managed ci.yml uses run-coverage-analysis: status and a dry run count it as rewritten (no blocking
    user); a full sync rewrites ci.yml first, then deletes the action. Refusing ci.yml keeps the action."""
    s, messages = _make_scaffolder(tmp_path)
    dest = ".github/actions/run-coverage-analysis/action.yml"
    (tmp_path / ".github/actions/run-coverage-analysis").mkdir(parents=True)
    (tmp_path / dest).write_text("name: old\n", encoding="utf-8")
    (tmp_path / ".github/workflows").mkdir(parents=True)
    ci = tmp_path / ".github/workflows/ci.yml"
    ci.write_text("jobs:\n  t:\n    steps:\n    - uses: ./.github/actions/run-coverage-analysis\n", encoding="utf-8")
    messages.clear()
    s.status(files_glob=dest)
    assert any("RETIRED" in m and "sync deletes it" in m for m in messages)
    messages.clear()
    s.sync(dry_run=True, files_glob=".github/*")
    assert any("(retired: no longer used)" in m for m in messages)
    # ci.yml refused, the deletion accepted: the action stays (a real sync sees the old ci.yml)
    with patch("fobis.Scaffolder.typer.confirm", side_effect=lambda prompt, default=True: "Delete" in prompt):
        s.sync(files_glob=".github/*")
    assert (tmp_path / dest).exists()
    s.sync(yes=True, files_glob=".github/*")
    assert not (tmp_path / dest).exists()
    assert "test.yml@v1" in ci.read_text(encoding="utf-8")


# -- The one-line installer: [installer] as template variables (GH #217) -------


class _InstallerFobos(_FakeFobos):
    """A fobos stub with an [installer] configuration and a repository."""

    def __init__(self, repository="https://github.com/o/Demo", **cfg):
        super().__init__()
        self._repository = repository
        self._installer = cfg

    def get_project_info(self):
        info = super().get_project_info()
        info["repository"] = self._repository
        return info

    def get_installer_config(self):
        from fobis.Fobos import Fobos

        base = dict(Fobos._INSTALLER_KEYS)
        base.update(self._installer)
        return base


def test_installer_variables_defaults():
    """The repository's owner/name and its name (the tarball's) come from [project] repository."""
    v = get_project_vars(fobos=_InstallerFobos())
    assert v["INSTALLER_REPOSITORY"] == "o/Demo" and v["INSTALLER_NAME"] == "Demo"
    assert v["INSTALLER_MODE_GNU"] == "static-gnu" and v["INSTALLER_PKGCONFIG"] == "true"
    assert v["INSTALLER_PRE"] == v["INSTALLER_CHECK"] == v["INSTALLER_APT"] == ""


def test_installer_variables_from_the_section_and_quoting():
    """[installer] values win; a ' is written for a single-quoted shell word."""
    v = get_project_vars(
        fobos=_InstallerFobos(
            repository="git@github.com:o/Demo.git", name="demo", mode_gnu="demo-gnu", apt="lib'x", pkgconfig="false"
        )
    )
    assert v["INSTALLER_REPOSITORY"] == "o/Demo"
    assert v["INSTALLER_NAME"] == "demo" and v["INSTALLER_MODE_GNU"] == "demo-gnu"
    assert v["INSTALLER_APT"] == "lib'\\''x" and v["INSTALLER_PKGCONFIG"] == "false"


def test_installer_rendered_script_is_valid_bash(tmp_path):
    """scripts/install.sh renders with no placeholder left, is valid bash and reports interface 2."""
    import subprocess

    s, _ = _make_scaffolder(tmp_path, get_project_vars(fobos=_InstallerFobos(apt="lib'x")))
    entry = s.manifest["scripts/install.sh"]
    text = s._get_canonical(entry)
    assert "{{" not in text and "REPO='o/Demo'" in text and "APT_PACKAGES='lib'\\''x'" in text
    script = tmp_path / "install.sh"
    script.write_text(text)
    assert subprocess.run(["bash", "-n", str(script)], check=False).returncode == 0
    out = subprocess.run(["bash", str(script), "--version"], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "install.sh 2"


def _installer(tmp_path, installer, rest=""):
    """get_installer_config of a fobos with these [installer] lines."""
    from argparse import Namespace

    from fobis.Fobos import Fobos

    (tmp_path / "fobos").write_text(f"[project]\nname = demo\n\n{rest}\n[installer]\n{installer}\n")
    args = Namespace(
        fobos=str(tmp_path / "fobos"), fobos_case_insensitive=False, mode=None, lmodes=False, which="scaffold"
    )
    messages = []
    fobos = Fobos(cliargs=args, print_w=messages.append)
    return fobos, messages


_VARSETS = """[varsets]
default = gcc linux

[common-variables]
$BASE = SDL3 $LAST

[varset:gcc]
$LAST = stdc++

[varset:linux]
$LIBS = figure_native $BASE dl

[varset:macos]
$LIBS  = figure_native $BASE
$FLAGS = -framework Cocoa
         -framework IOKit
"""


def test_installer_link_is_resolved_per_system(tmp_path):
    """link names fobos variables: each system's varset overlays the default ones (the platform's default replaced), a bare
    name is a library, a framework one word; a system that defines none of them is not supported (?)."""
    fobos, _ = _installer(tmp_path, "link = $LIBS", _VARSETS.replace("default = gcc linux", "default = gcc"))
    assert fobos.get_installer_config()["link_windows"] == "?"  # neither a varset of its own nor a default $LIBS
    fobos, _ = _installer(tmp_path, "link = $LIBS -pthread lib/x.a", _VARSETS)
    config = fobos.get_installer_config()
    assert config["link_linux"] == "-lfigure_native -lSDL3 -lstdc++ -ldl -pthread lib/x.a"
    assert config["link_macos"] == "-lfigure_native -lSDL3 -lstdc++ -pthread lib/x.a"
    assert config["link_windows"] == config["link_linux"]  # no varset of its own: the default ones
    assert [config["varset_" + s] for s in ("linux", "macos", "windows")] == ["", "gcc,macos", ""]
    fobos, _ = _installer(tmp_path, "link = $FLAGS", _VARSETS.replace("$LAST = stdc++", "$LAST = stdc++\n$FLAGS ="))
    assert fobos.get_installer_config()["link_macos"] == "-Wl,-framework,Cocoa -Wl,-framework,IOKit"
    values = get_project_vars(fobos=fobos)
    assert values["INSTALLER_LINK_MACOS"] == "-Wl,-framework,Cocoa -Wl,-framework,IOKit"
    assert values["INSTALLER_VARSET_MACOS"] == "gcc,macos" and values["INSTALLER_CMAKE"] == "false"


@pytest.mark.parametrize(
    ("installer", "rest", "message"),
    [
        ("cmake = maybe", "", "cmake = maybe: true or false"),
        ("link = $NOWHERE", "", "$NOWHERE is not defined on linux"),
        ("link = $LIBS $FLAGS", _VARSETS, "$FLAGS is not defined on linux"),
        ("link = $LOOP", "[common-variables]\n$LOOP = a $LOOP\n", "$LOOP is not defined"),
        ("link = -framework", "", "-framework without a name"),
        ("link = -L'a", "", "quotes"),
        ("rpath = x", "", "unknown key"),
    ],
)
def test_installer_declaration_errors(tmp_path, installer, rest, message):
    fobos, messages = _installer(tmp_path, installer, rest)
    with pytest.raises(SystemExit) as stop:
        fobos.get_installer_config()
    assert stop.value.code == 2 and any(message in m for m in messages), messages


def test_status_shows_the_installer_keys(tmp_path):
    """scaffold status prints the [installer] values (GH #217), not drift; nothing without the section."""
    _installer(tmp_path, "mode_gnu = demo-gnu\nlibs = lib/a.a\n  lib/b.a")
    s, messages = _make_scaffolder(tmp_path)
    s.config = _scaffold_config(tmp_path)
    s.status(files_glob="scripts/*")
    assert "  INSTALLER mode_gnu = demo-gnu; libs = lib/a.a lib/b.a" in messages
    messages.clear()
    s.status(files_glob="docs/*")
    assert not any("INSTALLER" in m for m in messages)
    s.config = {}
    s.status()
    assert not any("INSTALLER" in m for m in messages)


def test_installer_script_renders_every_key(tmp_path):
    """Every [installer] value reaches scripts/install.sh: none of its placeholders is left, for any key."""
    from fobis.Fobos import Fobos

    fobos, _ = _installer(
        tmp_path, "link = $LIBS\nfflags_intel = -fpscomp logicals\nrequires = hdf5 >= 1.14\ncmake = TRUE", _VARSETS
    )
    values = get_project_vars(fobos=fobos)
    assert all("INSTALLER_" + key.upper() in values for key in Fobos._INSTALLER_KEYS if key != "link")
    s, _ = _make_scaffolder(tmp_path, values)
    text = s._get_canonical(s.manifest["scripts/install.sh"])
    assert "{{" not in text and "FFLAGS_INTEL='-fpscomp logicals'" in text and "REQUIRES='hdf5 >= 1.14'" in text
    assert "LINK='-lfigure_native -lSDL3 -lstdc++' VARSETS='gcc,macos'" in text and "CMAKE_PACKAGE='true'" in text
