"""The paths written in a fobos (issue #207): relative to the current directory in 3.x, with a warning for each value
whose meaning changes in 4.0; relative to the file they are written in from 4.0. Each key of the table is checked on a
project in top/sub run with ``-f sub/fobos`` from top, against the same command run in sub."""

from __future__ import annotations

import argparse
import os

import pytest

from fobis import fobos_paths
from fobis.FoBiSConfig import FoBiSConfig
from fobis.Fobos import Fobos
from fobis.verification.case import load_settings

NEW_RULE = fobos_paths.RELATIVE_TO_FOBOS

MODE = """[modes]
modes = debug

[debug]
compiler         = gnu
src              = ./src/ lib
build_dir        = ./build/
include          = inc
exclude_dirs     = src/old
lib_dir          = libs
libs             = libs/liba.a
vlibs            = libs/libv.a
preprocessor_dir = pp
target           = src/p.f90
exclude          = p_old.f90

[target.second]
source    = src/q.f90
build_dir = out

[dependencies]
deps_dir = deps

[test]
test_dir = tests

[verification]
runs_dir       = runs
references_dir = refs

[lint]
baseline = base.json
"""

# key -> (the value under the 3.x rule, the value under the 4.0 rule, seen from top/)
EXPECTED = {
    "src": (["src", "lib"], ["sub/src", "sub/lib"]),  # normalised
    "build_dir": ("build", "sub/build"),  # normalised by FoBiSConfig
    "include": (["inc"], ["sub/inc"]),
    "exclude_dirs": (["src/old"], ["sub/src/old"]),
    "lib_dir": (["libs"], ["sub/libs"]),
    "libs": (["libs/liba.a"], ["sub/libs/liba.a"]),
    "vlibs": (["libs/libv.a"], ["sub/libs/libv.a"]),
    "preprocessor_dir": ("pp", "sub/pp"),
    "target": ("src/p.f90", "sub/src/p.f90"),
    "exclude": (["p_old.f90"], ["p_old.f90"]),  # a file name, matched wherever it lies
}


def _project(tmp_path, fobos=MODE):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "fobos").write_text(fobos)
    return tmp_path


def _settings(tmp_path, monkeypatch, capsys, where, *args):
    monkeypatch.chdir(tmp_path / where)
    config = FoBiSConfig(fake_args=["build", "--quiet", *args])
    return config, capsys.readouterr().out


def _rule(pair):
    return pair[1] if NEW_RULE else pair[0]


def test_unit_rebase():
    assert fobos_paths.rebase("./src", "sub", "") == "sub/src"
    assert fobos_paths.rebase("src/", "sub", "") == "sub/src/"
    assert fobos_paths.rebase("../x", "a/b", "") == "a/x"
    assert fobos_paths.rebase("/abs", "sub", "") == "/abs"
    assert fobos_paths.rebase("$V/x", "sub", "") == "$V/x"
    assert fobos_paths.rebase("src", "", "") == "src"
    assert fobos_paths.rebase("src", ".", "") == "src"  # the same directory: as written
    assert fobos_paths.rebase_value("target", "p.f90", "sub") == "p.f90"  # a name alone: wherever it lies
    assert fobos_paths.rebase_value("dependon", "../l/fobos:static((direct))", "a/b") == "a/l/fobos:static((direct))"
    assert fobos_paths.rebase_dependency("path=../dep :: use=fobos", "sub", "") == "path=dep :: use=fobos"
    assert fobos_paths.rebase_dependency("https://x/y :: tag=v1", "sub", "") == "https://x/y :: tag=v1"


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_a_mode_key_seen_from_another_directory(tmp_path, monkeypatch, capsys, key):
    _project(tmp_path)
    config, out = _settings(tmp_path, monkeypatch, capsys, ".", "-f", "sub/fobos")
    value = getattr(config.cliargs, key)
    assert value == _rule(EXPECTED[key])
    changes = EXPECTED[key][0] != EXPECTED[key][1]
    warned = f"[debug] {key}:" in out
    assert warned == (changes and not NEW_RULE), out


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_a_mode_key_next_to_the_fobos_is_as_written(tmp_path, monkeypatch, capsys, key):
    """Run in sub/, with or without -f: nothing changes, nothing is reported."""
    _project(tmp_path)
    for args in ((), ("-f", "fobos"), ("-f", "./fobos")):
        config, out = _settings(tmp_path, monkeypatch, capsys, "sub", *args)
        expected = EXPECTED[key][0]
        assert getattr(config.cliargs, key) == expected, args
        assert "FoBiS 4.0" not in out


def test_the_warning_says_how_to_keep_the_meaning(tmp_path, monkeypatch, capsys):
    if NEW_RULE:
        pytest.skip("the 3.x warning")
    _project(tmp_path)
    _, out = _settings(tmp_path, monkeypatch, capsys, ".", "-f", "sub/fobos")
    assert (
        'warning: fobos sub/fobos [debug] src: "./src/ lib" means ./src/ lib now and sub/src/ sub/lib in FoBiS 4.0 '
        "(relative to the fobos): write ../src/ ../lib to keep this meaning, or run from sub/"
    ) in out
    assert out.count("[debug] src:") == 1  # once per key


def _fobos(tmp_path, where="."):
    args = argparse.Namespace(
        fobos="sub/fobos" if where == "." else "fobos",
        fobos_case_insensitive=False,
        mode=None,
        lmodes=False,
        which="scaffold",
    )
    os.chdir(tmp_path / where)
    return Fobos(cliargs=args, print_w=lambda message: None)


def test_the_other_sections(tmp_path, monkeypatch):
    _project(tmp_path)
    monkeypatch.chdir(tmp_path)
    fobos = _fobos(tmp_path)
    assert fobos.get_deps_dir() == _rule(("deps", "sub/deps"))
    assert fobos.get_test_config()["test_dir"] == _rule(("tests", "sub/tests"))
    assert fobos.get_lint_config()["baseline"] == _rule(("base.json", "sub/base.json"))
    settings = load_settings(fobos)
    assert (settings.runs_dir, settings.references_dir) == _rule((("runs", "refs"), ("sub/runs", "sub/refs")))
    assert settings.bench_dir == "verification/bench"  # not written: the default
    (second,) = fobos.get_targets()
    assert (second["source"], second["build_dir"]) == _rule((("src/q.f90", "out"), ("sub/src/q.f90", "sub/out")))
    inside = _fobos(tmp_path, "sub")
    assert inside.get_deps_dir() == "deps" and inside.get_test_config()["test_dir"] == "tests"


def test_the_defaults_follow_the_rule(tmp_path, monkeypatch):
    """Not written, deps_dir and test_dir are next to the fobos under the 4.0 rule, in the current directory before."""
    _project(tmp_path, "[default]\ncompiler = gnu\n")
    monkeypatch.chdir(tmp_path)
    fobos = _fobos(tmp_path)
    assert fobos.get_deps_dir() == _rule((".fobis_deps", "sub/.fobis_deps"))
    assert fobos.get_test_config()["test_dir"] == _rule(("test", "sub/test"))


def test_an_included_file_in_another_directory(tmp_path, monkeypatch, capsys):
    """Its paths are relative to its own directory from 4.0: to the including fobos (dependon, path=) or to the current
    directory (the rest) before, with a warning."""
    (tmp_path / "common").mkdir()
    (tmp_path / "common" / "paths.ini").write_text(
        "[debug]\nsrc = ./src/\ndependon = ../lib/fobos:static\n\n[dependencies]\nutils = path=../utils\n"
    )
    (tmp_path / "fobos").write_text(
        "[include]\npaths = common/paths.ini\n\n[modes]\nmodes = debug\n\n[debug]\ncompiler = gnu\n"
    )
    for name in ("lib", "utils", "common/lib", "common/utils"):
        (tmp_path / name).mkdir(exist_ok=True)
    (tmp_path / "lib" / "fobos").write_text("[default]\ncompiler = gnu\n")
    (tmp_path / "common" / "lib" / "fobos").write_text("[default]\ncompiler = gnu\n")
    monkeypatch.chdir(tmp_path)
    args = argparse.Namespace(fobos=None, fobos_case_insensitive=False, mode=None, lmodes=False, which="scaffold")
    messages = []
    fobos = Fobos(cliargs=args, print_w=messages.append)
    section = dict(fobos.fobos.items("debug"))
    dependency = fobos.fobos.get("dependencies", "utils")
    if NEW_RULE:
        assert section["src"] == "common/src/" and section["dependon"] == "lib/fobos:static"
        assert dependency == "path=utils"
        assert messages == []
    else:
        assert section["src"] == "./src/" and section["dependon"] == "../lib/fobos:static"
        assert dependency == "path=../utils"
        assert sum("common/paths.ini" in m and "FoBiS 4.0" in m for m in messages) == 3, messages
