"""The file a program is linked into (issue #223): `prog.exe` on Windows, where compilers add the suffix to
`-o prog`. Every command finds the program the build made: real builds on the platform running the tests (the Windows
job of the CI runs this file)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from fobis.Builder import Builder
from fobis.Cleaner import Cleaner
from fobis.Fobos import Fobos
from fobis.utils import executable_name

EXE = ".exe" if os.name == "nt" else ""


@pytest.fixture
def on(monkeypatch):
    def call(system, function, *args, **kwargs):
        with monkeypatch.context() as patch:
            patch.setattr(os, "name", system)
            return function(*args, **kwargs)

    return call


@pytest.mark.parametrize(
    "path, windows",
    [
        ("build/prog", "build/prog.exe"),
        ("prog.EXE", "prog.EXE"),
        ("solver-v1.2", "solver-v1.2.exe"),
        ("a.out", "a.out.exe"),
        ("", ""),
    ],
)
def test_executable_name(path, windows, on):
    assert on("nt", executable_name, path) == windows
    assert on("posix", executable_name, path) == path


@pytest.mark.parametrize(
    "program, output, mklib, expected",
    [
        (True, None, None, "file.exe"),
        (True, "prog", None, "prog.exe"),
        (True, None, "static", "file.exe"),  # a program is linked as one in a library mode too
        (False, None, "static", "file.a"),
        (False, None, "shared", "file.so"),
        (False, "libx.a", "static", "libx.a"),
    ],
)
def test_the_name_of_a_build_output(program, output, mklib, expected, on):
    pfile = SimpleNamespace(program=program, basename="file")
    builder = SimpleNamespace(build_dir="build")
    name = on("nt", Builder.get_output_name, builder, pfile, output, mklib)
    assert name == os.path.join("build", expected)
    assert on("posix", Builder.get_output_name, builder, pfile, output, mklib) == name.removesuffix(".exe")


@pytest.mark.parametrize(
    "keys, expected",
    [
        ("target = a.f90\n", "a.exe"),
        ("target = a.f90\noutput = prog\n", "prog.exe"),
        ("target = a.f90\nmklib = static\n", "a.a"),
        ("target = a.f90\noutput = libx.so\nmklib = shared\n", "libx.so"),
        ("", ""),  # every program of the sources: no name
    ],
)
def test_the_output_name_of_a_mode(keys, expected, tmp_path, on, monkeypatch):
    (tmp_path / "fobos").write_text("[default]\nbuild_dir = build\n" + keys)
    monkeypatch.chdir(tmp_path)  # next to the fobos: build_dir as written (FoBiS 4.0 makes it relative to the fobos)
    fobos = Fobos(SimpleNamespace(fobos="fobos", mode=None, lmodes=False, which="rule", **OPTIONS))
    name = on("nt", fobos.get_output_name, toprint=False)
    assert name == (os.path.join("build", expected) if expected else "")


OPTIONS = {"fobos_case_insensitive": False, "print_fobos_template": False, "cflags": None, "template": None}


@pytest.mark.parametrize("output, mklib, built", [("prog", None, "prog.exe"), (None, None, "main.exe")])
def test_clean_removes_the_program(output, mklib, built, tmp_path, on):
    (tmp_path / built).write_text("")
    options = {"build_dir": str(tmp_path), "obj_dir": "obj", "mod_dir": "mod", "target": "src/main.f90"}
    cleaner = Cleaner(SimpleNamespace(output=output, mklib=mklib, **options))
    on("nt", cleaner.clean_target)
    assert not (tmp_path / built).exists()


def test_clean_keeps_a_file_that_is_not_the_program(tmp_path, on):
    """On Windows the build writes prog.exe: a file or a directory named prog is not its output."""
    (tmp_path / "prog").write_text("")
    (tmp_path / "prog.exe").write_text("")
    options = {"build_dir": str(tmp_path), "obj_dir": "obj", "mod_dir": "mod", "target": "src/main.f90"}
    on("nt", Cleaner(SimpleNamespace(output="prog", mklib=None, **options)).clean_target)
    assert (tmp_path / "prog").exists() and not (tmp_path / "prog.exe").exists()


def test_clean_with_a_directory_of_the_program_name(tmp_path, on):
    (tmp_path / "prog").mkdir()
    (tmp_path / "prog.exe").write_text("")
    options = {"build_dir": str(tmp_path), "obj_dir": "obj", "mod_dir": "mod", "target": "src/main.f90"}
    on("nt", Cleaner(SimpleNamespace(output="prog", mklib="static", **options)).clean_target)
    assert (tmp_path / "prog").is_dir() and not (tmp_path / "prog.exe").exists()


def test_clean_removes_a_library(tmp_path, on):
    (tmp_path / "libx.a").write_text("")
    options = {"build_dir": str(tmp_path), "obj_dir": "obj", "mod_dir": "mod", "target": "src/x.f90"}
    cleaner = Cleaner(SimpleNamespace(output="libx.a", mklib="static", **options))
    on("nt", cleaner.clean_target)
    assert not (tmp_path / "libx.a").exists()


FOBOS = """[default]
compiler = gnu
cflags = -c
src = src test
build_dir = build
target = src/main.f90
output = hello
track_build = True

[example.demo]
source = src/demo.f90

[test]
test_dir = test

[case:hello]
target = src/main.f90
quantities = answer : regex stdout 'answer (\\d+)'
"""
ANSWER = """module answer_m
implicit none
contains
  function answer() result(a)
  !< The answer.
  !<
  !<```fortran
  !< print "(I0)", answer()
  !<```
  !=> 42 <<<
  integer :: a

  a = 42
  endfunction answer
endmodule answer_m
"""

needs_gfortran = pytest.mark.skipif(shutil.which("gfortran") is None, reason="gfortran")


@pytest.fixture
def project(tmp_path):
    for directory in ("src", "test"):
        (tmp_path / directory).mkdir()
    (tmp_path / "fobos").write_text(FOBOS)
    (tmp_path / "src/answer_m.f90").write_text(ANSWER)
    (tmp_path / "src/main.f90").write_text(
        "program main\nuse answer_m\nprint '(a,i0)', 'answer ', answer()\nend program main\n"
    )
    (tmp_path / "src/demo.f90").write_text("program demo\nprint '(a)', 'a demo'\nend program demo\n")
    (tmp_path / "test/test_answer.f90").write_text(
        "program test_answer\nuse answer_m\nif (answer() /= 42) error stop 1\nend program test_answer\n"
    )
    return tmp_path


def _fobis(project, *args, code=0):
    env = {**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}
    done = subprocess.run(
        [sys.executable, "-m", "fobis", *args],
        cwd=project,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    assert done.returncode == code, done.stdout + done.stderr
    return done.stdout


@needs_gfortran
def test_build_link_skip_and_clean(project):
    program = project / "build" / f"hello{EXE}"
    _fobis(project, "build")
    assert program.is_file()
    linked = program.stat().st_mtime_ns
    assert "link skipped" in _fobis(project, "build")
    assert program.stat().st_mtime_ns == linked
    _fobis(project, "clean")
    assert not program.exists()


@needs_gfortran
def test_an_output_with_a_dot(project):
    """gfortran adds no suffix to `-o hello-1.2`: FoBiS passes the whole name."""
    _fobis(project, "build", "--target", "src/main.f90", "--output", "hello-1.2")
    assert (project / "build" / f"hello-1.2{EXE}").is_file()


@needs_gfortran
@pytest.mark.parametrize("args", [(), ("hello", "--no-build"), (os.path.join("build", "hello"), "--no-build")])
def test_run(project, args):
    _fobis(project, "build")
    assert "answer 42" in _fobis(project, "run", *args)


@needs_gfortran
@pytest.mark.skipif(os.name != "nt", reason="two files on Windows only")
def test_run_prefers_the_program_of_the_build(project):
    """An extensionless file (an older FoBiS wrote `solver-1.2`) is not what the build just made."""
    _fobis(project, "build")
    (project / "build" / "hello").write_text("not a program")
    (project / "hello").write_text("not a program")
    for args in (("hello",), (os.path.join("build", "hello"),), ()):
        assert "answer 42" in _fobis(project, "run", *args)


@needs_gfortran
@pytest.mark.skipif(shutil.which("make") is None or os.name == "nt", reason="make")
def test_the_makefile_of_a_program_in_a_static_library_mode(project):
    """The program, linked as `fobis build` links it: it was archived (`ar` on the program's name)."""
    (project / "fobos").write_text(
        "[default]\ncompiler = gnu\ncflags = -c\nsrc = src\nbuild_dir = build\ntarget = src/main.f90\nmklib = static\n"
    )
    (project / "src" / "demo.f90").unlink()
    _fobis(project, "build", "--makefile", "makefile")
    subprocess.run(["make"], cwd=project, check=True, capture_output=True)
    done = subprocess.run([str(project / "build" / "main")], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "answer 42"


@needs_gfortran
def test_run_an_example(project):
    assert "a demo" in _fobis(project, "run", "--example", "demo")


@needs_gfortran
def test_the_test_suite(project):
    report = json.loads(_fobis(project, "test", "--json"))
    assert [(r["name"], r["status"]) for r in report["results"]] == [("test_answer", "passed")]
    report = json.loads(_fobis(project, "test", "--json", "--no-build"))
    assert [(r["name"], r["status"]) for r in report["results"]] == [("test_answer", "passed")]


@needs_gfortran
def test_doctests(project):
    assert "doctest passed" in _fobis(project, "doctests", "--compiler", "gnu", "--exclude", "test/test_answer.f90")
    assert not list(project.glob("build/*doctest-1*"))  # the volatile program is removed


@needs_gfortran
def test_install(project):
    _fobis(project, "build")
    _fobis(project, "install", "--prefix", "prefix")
    assert [p.name for p in (project / "prefix" / "bin").iterdir()] == [f"hello{EXE}"]


@needs_gfortran
def test_case(project):
    report = json.loads(_fobis(project, "case", "run", "hello", "--json"))
    assert report["results"][0]["status"] == "ok", report


@needs_gfortran
def test_introspect_and_rule_name_the_program(project):
    assert json.loads(_fobis(project, "introspect", "--targets"))["targets"][0]["name"] == f"hello{EXE}"
    assert _fobis(project, "rule", "--get-output-name").strip() == os.path.join("build", f"hello{EXE}")
