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
    "exclude_dirs": (["src/old"], ["src/old"]),  # a pattern: its components match anywhere
    "lib_dir": (["libs"], ["sub/libs"]),
    "libs": (["libs/liba.a"], ["sub/libs/liba.a"]),
    "vlibs": (["libs/libv.a"], ["sub/libs/libv.a"]),
    "preprocessor_dir": ("pp", "pp"),  # relative to build_dir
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


# -- the 4.0 rule: what the fobos leaves unwritten, and the fetched dependencies ----------------------------------------


def test_the_unwritten_sources_and_build_directory_are_the_fobos(tmp_path, monkeypatch, capsys):
    """A mode without src or build_dir builds the fobos's project, wherever fobis runs: its src/ found by the
    auto-discovery, else its directory; the objects next to it."""
    if not NEW_RULE:
        pytest.skip("the 4.0 rule")
    _project(tmp_path, "[default]\ncompiler = gnu\n")
    config, _ = _settings(tmp_path, monkeypatch, capsys, ".", "-f", "sub/fobos")
    assert config.cliargs.src == ["sub"] and config.cliargs.build_dir == "sub"
    (tmp_path / "sub" / "src").mkdir()
    (tmp_path / "sub" / "src" / "m.f90").write_text("module m\nend module\n")
    config, _ = _settings(tmp_path, monkeypatch, capsys, ".", "-f", "sub/fobos")
    assert config.cliargs.src == ["sub/src"]
    config, _ = _settings(tmp_path, monkeypatch, capsys, ".", "-f", "sub/fobos", "--src", "elsewhere")
    assert config.cliargs.src == ["elsewhere"]  # given on the command line: relative to the current directory
    config, _ = _settings(tmp_path, monkeypatch, capsys, "sub")
    assert config.cliargs.src == ["src"] and config.cliargs.build_dir == "."


def test_a_build_from_another_directory_is_the_same_build(tmp_path, monkeypatch, capsys):
    """fobis build -f sub/fobos from top/ builds what fobis build builds in sub/ (real gfortran)."""
    import shutil
    import subprocess
    import sys

    if not NEW_RULE or not shutil.which("gfortran"):
        pytest.skip("the 4.0 rule, gfortran")
    sub = tmp_path / "sub"
    (sub / "src").mkdir(parents=True)
    (sub / "src" / "m.f90").write_text("module m\ninteger, parameter :: answer = 42\nend module\n")
    (sub / "src" / "p.f90").write_text("program p\nuse m\nprint '(I0)', answer\nend program\n")
    (sub / "fobos").write_text("[default]\ncompiler = gnu\nsrc = ./src/\nbuild_dir = ./build/\ntarget = src/p.f90\n")
    (tmp_path / "src").mkdir()  # the top's own src/, never read
    (tmp_path / "src" / "broken.f90").write_text("this is not Fortran\n")
    run = subprocess.run(
        [sys.executable, "-m", "fobis", "build", "-f", "sub/fobos"], cwd=tmp_path, capture_output=True, text=True
    )
    assert run.returncode == 0, run.stdout + run.stderr
    program = sub / "build" / "p"
    assert subprocess.run([str(program)], capture_output=True, text=True).stdout.strip() == "42"
    again = subprocess.run([sys.executable, "-m", "fobis", "build"], cwd=sub, capture_output=True, text=True)
    assert (
        again.returncode == 0 and "Compiling src" not in again.stdout
    )  # the same objects (the link command's paths differ)


def test_fetched_dependencies_are_found_from_either_directory(tmp_path, monkeypatch):
    """The deps config keeps its paths relative to the fobos: a build run from another directory than the fetch reads
    them (they are unchanged when both run next to the fobos)."""
    from fobis.Fetcher import Fetcher

    monkeypatch.chdir(tmp_path)
    (tmp_path / "sub").mkdir()
    fetcher = Fetcher(deps_dir="sub/deps")
    fetcher.base_dir = "sub"
    fetcher.save_config(
        [
            {"name": "a", "path": "sub/deps/a", "use": "sources"},
            {"name": "b", "path": "sub/deps/b", "use": "fobos", "mode": "static"},
            {"name": "c", "path": "sub/deps/c", "prefix": "sub/deps/.prefix/c"},
        ]
    )
    text = (tmp_path / "sub" / "deps" / ".deps_config.ini").read_text()
    assert "src = deps/a" in text and "dependon = deps/b/fobos:static" in text and "deps/.prefix/c=deps/c" in text
    assert fetcher.load_config() == {
        "src": ["sub/deps/a"],
        "dependon": ["sub/deps/b/fobos:static"],
        "prefix": ["sub/deps/.prefix/c=sub/deps/c"],
    }
    monkeypatch.chdir(tmp_path / "sub")
    inside = Fetcher(deps_dir="deps")
    assert inside.load_config()["src"] == ["deps/a"]


def test_rule_get_answers_from_the_current_directory(tmp_path):
    """fobis rule --get build_dir and --get-output-name name what the build writes, seen from where fobis runs."""
    import subprocess
    import sys

    if not NEW_RULE:
        pytest.skip("the 4.0 rule")
    _project(tmp_path, "[default]\ncompiler = gnu\nbuild_dir = ./build/\ntarget = src/p.f90\n")

    def get(*args, where="."):
        command = [sys.executable, "-m", "fobis", "rule", *args]
        return subprocess.run(command, cwd=tmp_path / where, capture_output=True, text=True).stdout.strip()

    assert get("-f", "sub/fobos", "--get", "build_dir") == "sub/build/"
    assert get("-f", "sub/fobos", "--get-output-name") == os.path.normpath("sub/build/p")
    assert get("--get", "build_dir", where="sub") == "./build/"


# -- found by the review of the 4.0 rule --------------------------------------------------------------------------------


def test_exclude_dirs_are_patterns(tmp_path, monkeypatch, capsys):
    """A relative exclude_dirs entry matches its components anywhere (utils.dir_excluded): never rebased, but for
    an entry starting with .., a directory."""
    _project(tmp_path, "[default]\ncompiler = gnu\nexclude_dirs = docs src/old ../vendor\n")
    config, _ = _settings(tmp_path, monkeypatch, capsys, ".", "-f", "sub/fobos")
    assert config.cliargs.exclude_dirs == (
        ["docs", "src/old", "vendor"] if NEW_RULE else ["docs", "src/old", "../vendor"]
    )


def test_preprocessor_dir_is_relative_to_the_build_directory(tmp_path, monkeypatch, capsys):
    _project(tmp_path, "[default]\ncompiler = gnu\nbuild_dir = build\npreprocessor_dir = pp\n")
    config, _ = _settings(tmp_path, monkeypatch, capsys, ".", "-f", "sub/fobos")
    assert config.cliargs.preprocessor_dir == "pp"


def test_qualified_path_keys(tmp_path, monkeypatch, capsys):
    if not NEW_RULE:
        pytest.skip("the 4.0 rule")
    _project(tmp_path, "[default]\ncompiler = gnu\ninclude.gnu = ./inc/\nlibs.linux = lib/x.a\n")
    monkeypatch.setattr("fobis.Fobos.current_system", lambda: "linux")
    config, _ = _settings(tmp_path, monkeypatch, capsys, ".", "-f", "sub/fobos")
    assert config.cliargs.include == ["sub/inc"] and config.cliargs.libs == ["sub/lib/x.a"]


def test_an_included_qualified_key(tmp_path):
    (tmp_path / "common").mkdir()
    (tmp_path / "common" / "paths.ini").write_text("[debug]\ninclude.gnu = ./inc/\n")
    (tmp_path / "fobos").write_text("[include]\npaths = common/paths.ini\n\n[modes]\nmodes = debug\n\n[debug]\n")
    os.chdir(tmp_path)
    args = argparse.Namespace(fobos=None, fobos_case_insensitive=False, mode=None, lmodes=False, which="scaffold")
    fobos = Fobos(cliargs=args, print_w=lambda message: None)
    assert fobos.fobos.get("debug", "include.gnu") == ("common/inc/" if NEW_RULE else "./inc/")


def test_unwritten_build_directory_without_a_mode_and_get_output_name(tmp_path, monkeypatch, capsys):
    import subprocess
    import sys

    if not NEW_RULE:
        pytest.skip("the 4.0 rule")
    _project(tmp_path, "[default]\ncompiler = gnu\noutput = main\n")
    config, _ = _settings(tmp_path, monkeypatch, capsys, ".", "-f", "sub/fobos")
    assert config.cliargs.build_dir == "sub"
    get = subprocess.run(
        [sys.executable, "-m", "fobis", "rule", "-f", "sub/fobos", "--get-output-name"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert get.stdout.strip() == os.path.normpath("sub/main")
    (tmp_path / "sub" / "fobos").write_text("[project]\nname = x\n")  # no mode at all
    config, _ = _settings(tmp_path, monkeypatch, capsys, ".", "-f", "sub/fobos")
    assert config.cliargs.build_dir == "sub"


def test_an_absolute_windows_dependon_is_kept(monkeypatch):
    import ntpath

    monkeypatch.setattr(fobos_paths.os, "path", ntpath)
    assert fobos_paths.rebase_value("dependon", r"C:\deps\lib\fobos:gnu", r"D:\proj\cfg", r"D:\proj") == (
        r"C:\deps\lib\fobos:gnu"
    )


def test_coverage_output_dir(tmp_path, monkeypatch):
    _project(tmp_path, "[default]\ncompiler = gnu\n[coverage]\noutput_dir = cov\n")
    monkeypatch.chdir(tmp_path)
    assert _fobos(tmp_path).get_coverage_config()["output_dir"] == _rule(("cov", "sub/cov"))


def test_a_case_runs_in_the_fobos_directory(tmp_path):
    """fobis case run -f sub/fobos runs the case of sub/: its target and inputs are the fobos's (real gfortran)."""
    import shutil
    import subprocess
    import sys

    if not NEW_RULE or not shutil.which("gfortran"):
        pytest.skip("the 4.0 rule, gfortran")
    sub = tmp_path / "sub"
    (sub / "src").mkdir(parents=True)
    (sub / "src" / "main.f90").write_text(
        "program main\ninteger :: k\nopen(10, file='input.txt')\nread(10,*) k\nprint '(a,i0)', 'k = ', k\nend program\n"
    )
    (sub / "input.txt").write_text("7\n")
    (sub / "fobos").write_text(
        "[default]\ncompiler = gnu\nsrc = ./src/\n\n[case:one]\ntarget = src/main.f90\ninputs = input.txt\n"
        "quantities = stdout\n"
    )
    run = subprocess.run(
        [sys.executable, "-m", "fobis", "case", "run", "one", "-f", "sub/fobos"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0 and "k = 7" in run.stdout, run.stdout + run.stderr
    assert (sub / ".fobis" / "runs").is_dir() and not (tmp_path / ".fobis").exists()


def test_a_fobos_on_another_windows_drive(monkeypatch):
    """No relative path between two drives: the path is absolute (os.path.relpath raised ValueError, and every Fobos
    of a fobos on C: read from D: failed: the Windows CI of 4.0.0)."""
    import ntpath

    monkeypatch.setattr(fobos_paths.os, "path", ntpath)
    monkeypatch.setattr(ntpath, "abspath", lambda path: ntpath.normpath(path))
    assert fobos_paths.relative(r"C:\Temp\proj\src", r"D:\a\FoBiS") == r"C:\Temp\proj\src"
    assert fobos_paths.rebase("src", r"C:\Temp\proj", r"D:\a\FoBiS") == r"C:\Temp\proj\src"
