"""Tests for ``dependon``: a program built against another FoBiS project's library. The library's mode sets no
``mod_dir`` (the module files are in ``<build_dir>/mod``: before, the include path missed them and the program did not
compile); a change of the library's interface (a newer ``.mod``) recompiles the program's files that use it, a change
of its body only relinks. Real gfortran builds."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(shutil.which("gfortran") is None, reason="gfortran")


@pytest.fixture
def projects(tmp_path):
    lib = tmp_path / "lib"
    (lib / "src").mkdir(parents=True)
    (lib / "src" / "m.f90").write_text(
        "module m\ncontains\ninteger function one()\none = 1\nend function\nend module\n"
    )
    (lib / "fobos").write_text(
        "[modes]\nmodes = static\n\n[static]\ncompiler = gnu\ncflags = -c\nsrc = ./src/\nbuild_dir = ./build/\ntarget = src/m.f90\n"
        "mklib = static\noutput = libm.a\n"
    )
    app = tmp_path / "app"
    (app / "src").mkdir(parents=True)
    (app / "src" / "p.f90").write_text("program p\nuse m\nprint *, one()\nend program\n")
    (app / "fobos").write_text(
        "[default]\ncompiler = gnu\ncflags = -c\nsrc = ./src/\ntarget = src/p.f90\ndependon = ../lib/fobos:static\n"
    )
    return lib, app


def _build(app):
    return subprocess.run(
        [sys.executable, "-m", "fobis", "build", "--quiet"], cwd=app, capture_output=True, text=True, check=False
    )


def _mtime(path):
    return os.stat(path).st_mtime_ns


def test_dependon_finds_the_module_files_and_follows_interface_changes(projects):
    lib, app = projects
    result = _build(app)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "build/mod" in result.stdout  # the include path holds the library's module files
    obj = app / "obj" / "p.o"
    before = _mtime(obj)
    source = lib / "src" / "m.f90"
    source.write_text(source.read_text().replace("one = 1", "one = 2"))  # the body only: the .mod is unchanged
    assert _build(app).returncode == 0 and _mtime(obj) == before
    source.write_text(
        source.read_text().replace("end module", "integer function two()\ntwo = 2\nend function\nend module")
    )
    result = _build(app)  # a new procedure: the interface, and the .mod, changed
    assert result.returncode == 0 and _mtime(obj) > before
    assert "Compiling src/p.f90" in result.stdout


def test_a_dependon_path_is_relative_to_its_fobos(projects, tmp_path):
    """dependon = ../lib/fobos is relative to the fobos that writes it (as a path= dependency), not to the directory
    fobis runs in: building the app from its parent directory used to look for ../lib/fobos next to the parent."""
    lib, app = projects
    (app / "fobos").write_text(  # src is relative to where fobis runs (here the parent), dependon to this fobos
        "[default]\ncompiler = gnu\ncflags = -c\nsrc = ./app/src/\nbuild_dir = ./app/\nobj_dir = ./app/obj/\n"
        "mod_dir = ./app/mod/\ntarget = app/src/p.f90\ndependon = ../lib/fobos:static\n"
    )
    result = subprocess.run(
        [sys.executable, "-m", "fobis", "build", "--quiet", "-f", "app/fobos"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (lib / "build" / "libm.a").is_file() and (app / "p").is_file()


def test_dependon_paths_take_no_carriage_return(monkeypatch, tmp_path):
    """On Windows the dependency's ``fobis rule --get`` answers end in ``\\r\\n``: stripping only ``\\n`` left a
    carriage return in the include path (``lib\\r/mod``), which split gfortran's arguments into a stray ``/mod``
    (appelbe's GUI on MSYS2, 2026-11-20). The answers are stripped of all white space."""
    import argparse

    from fobis import FoBiSConfig as config_module

    answers = {"build_dir": b"lib\r\n", "mod_dir": b"\r\n", "--get-output-name": b"lib/libfigure.a\r\n"}

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout=answers[cmd[-1]], stderr=b"")

    monkeypatch.setattr(config_module, "syswork", lambda cmd: (0, ""))
    monkeypatch.setattr(config_module.subprocess, "run", fake_run)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "dep").mkdir()
    captured = []
    config = config_module.FoBiSConfig.__new__(config_module.FoBiSConfig)
    config.cliargs = argparse.Namespace(which="build", lmodes=False, dependon=["dep/fobos:static"], quiet=True)
    config.print_b = lambda *args, **kwargs: None
    config._add_auxiliary_paths = captured.extend
    config._check_interdependent_fobos()
    build_dir, mod_dir, (library, _) = captured[0]
    assert "\r" not in build_dir + mod_dir + library
    assert mod_dir == os.path.normpath("dep/lib/mod") and library == os.path.normpath("dep/lib/libfigure.a")


def _fobis(cwd, *args):
    return subprocess.run([sys.executable, "-m", "fobis", *args], cwd=cwd, capture_output=True, text=True, check=False)


def test_a_dependency_with_cflags_heritage_is_located_and_built_once(projects):
    """Issue #220: each query of the dependency's fobos ran the cflags-heritage check with its own flags (a query has no
    build profile), printed the notice into the answer and rewrote the record, so the module path was the notice's text
    and every build of the dependency recompiled everything."""
    lib, app = projects
    (lib / "fobos").write_text(
        "[modes]\nmodes = static\n\n[template-lib]\ncflags_heritage = True\n\n[static]\ntemplate = template-lib\n"
        "compiler = gnu\ncflags = -c\nbuild_profile = debug\nsrc = ./src/\nbuild_dir = ./build/\ntarget = src/m.f90\n"
        "mklib = static\noutput = libm.a\n"
    )
    record = ".m.f90.cflags.heritage"
    first = _build(app)
    assert first.returncode == 0, first.stdout + first.stderr
    flags = (lib / "build" / record).read_text()
    assert "-g" in flags  # the build's flags, the profile's included
    obj = lib / "build" / "obj" / "m.o"
    before = _mtime(obj)
    second = _build(app)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "heritages" not in first.stdout + second.stdout
    assert _mtime(obj) == before and (lib / "build" / record).read_text() == flags


def test_a_query_or_a_makefile_export_records_nothing(projects):
    """rule and the Makefile export compile nothing: neither the cflags record nor a volatile library's md5 is theirs to
    write (a build after them would miss the change)."""
    lib, _ = projects
    (lib / "vol.a").write_text("one")
    fobos = lib / "fobos"
    fobos.write_text(fobos.read_text() + "cflags_heritage = True\nvlibs = vol.a\n")
    assert _fobis(lib, "build", "--quiet").returncode == 0
    records = [lib / "build" / ".m.f90.cflags.heritage", lib / "build" / ".vol.a.md5"]
    assert all(r.is_file() for r in records)
    written = [r.read_text() for r in records]
    fobos.write_text(fobos.read_text().replace("cflags = -c", "cflags = -c -O2"))
    (lib / "vol.a").write_text("two")
    for args in (
        ["rule", "--get", "build_dir"],
        ["rule", "--get-output-name"],
        ["rule", "--ls"],
        ["build", "--makefile", "makefile.gnu"],
        ["build", "--lmodes"],
        ["introspect", "--compile-commands"],
    ):
        result = _fobis(lib, *args)
        assert result.returncode == 0, result.stdout + result.stderr
        assert [r.read_text() for r in records] == written, args
    obj = lib / "build" / "obj" / "m.o"
    before = _mtime(obj)
    result = _fobis(lib, "build")
    assert result.returncode == 0 and "heritages" in result.stdout and "vol.a is changed" in result.stdout
    assert _mtime(obj) > before


def test_the_answer_of_a_query_is_alone_on_stdout(projects):
    """A warning of the fobos (an inline comment in a value) is on stderr when stdout is the answer, and a query that
    fails stops the build with its message."""
    lib, _ = projects
    fobos = lib / "fobos"
    fobos.write_text(fobos.read_text().replace("cflags = -c\n", "cflags = -c ; compile only\n"))
    for args, answer in ((["--get", "build_dir"], "./build/"), (["--get-output-name"], "build/libm.a")):
        result = _fobis(lib, "rule", *args)
        assert result.returncode == 0 and os.path.normpath(result.stdout.strip()) == os.path.normpath(answer)
        assert "is part of the value" in result.stderr


def test_a_failed_query_stops_the_build(monkeypatch, capsys):
    import argparse

    from fobis import FoBiSConfig as config_module

    config = config_module.FoBiSConfig.__new__(config_module.FoBiSConfig)
    config.cliargs = argparse.Namespace(which="build", json_output=True)
    with pytest.raises(SystemExit) as stop:
        config._query_dependency([sys.executable, "-c", "import sys; sys.stderr.write('no such mode'); sys.exit(3)"])
    assert stop.value.code == 3 and "no such mode" in capsys.readouterr().err
