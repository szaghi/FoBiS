"""Files a preprocessed source pulls in with cpp ``#include`` (issue #212): cpp expands them before the parser reads
the source, so they are found in its linemarkers (``# 1 "src/body.INC" 1``) and matched to the project's files by
path. An edit of one rebuilds the file that includes it (nested includes too, an include under an inactive ``#if``
not). A file found outside the sources through an include directory, included with ``#include`` or Fortran's
``include``, is no unresolved dependency, and an edit of it rebuilds too (issue #216).
Real cpp + gfortran builds."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from fobis import includes
from fobis.fobis import run_fobis
from fobis.includes import ExternalIncludes, included_names

pytestmark = pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("cpp") is None, reason="gfortran, cpp")

MODULE = """module m
implicit none
contains
function f() result(y)
integer :: y
#include "body.INC"
#ifdef NEVER
#include "unused.INC"
#endif
end function
end module m
"""
PROGRAM = "program p\nuse m\nimplicit none\nprint '(I0)', f()\nend program p\n"
FOBOS = """[default]
compiler = gnu
cflags = -c
src = src/
build_dir = build/
target = p.F90
output = p
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    """The reproducer of #212: ``m.F90`` cpp-includes ``body.INC``, which sits next to it."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "m.F90").write_text(MODULE)
    (tmp_path / "src" / "p.F90").write_text(PROGRAM)
    (tmp_path / "src" / "body.INC").write_text("y = 1\n")
    (tmp_path / "src" / "unused.INC").write_text("y = -1\n")
    (tmp_path / "fobos").write_text(FOBOS)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _fobis(capsys, *args):
    try:
        run_fobis(fake_args=list(args))
        code = 0
    except SystemExit as exc:
        code = exc.code or 0
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _run(project):
    return subprocess.run([str(project / "build" / "p")], capture_output=True, text=True, check=True).stdout.strip()


def _edit(path, text, newer_than):
    """Write *text* and date the file after *newer_than* (an object): no sleep, no reliance on mtime granularity."""
    path.write_text(text)
    stamp = os.stat(newer_than).st_mtime_ns + 10**9
    os.utime(path, ns=(stamp, stamp))


def test_an_edited_cpp_include_rebuilds_its_includer(project, capsys):
    code, out, _ = _fobis(capsys, "build", "--verbose")
    assert code == 0, out
    assert "-I " not in out  # no include directory derived from the cwd-relative name (an empty -I ate the source)
    assert _run(project) == "1"
    code, out, _ = _fobis(capsys, "build")
    assert code == 0 and "Nothing to compile" in out
    _edit(project / "src" / "body.INC", "y = 2\n", project / "build" / "obj" / "m.o")
    code, out, _ = _fobis(capsys, "build")
    assert code == 0 and "Compiling " + os.path.join("src", "m.F90") in out, out
    assert _run(project) == "2"


def test_an_edited_nested_cpp_include_rebuilds_its_includer(project, capsys):
    (project / "src" / "body.INC").write_text('#include "deep.INC"\n')
    (project / "src" / "deep.INC").write_text("y = 3\n")
    assert _fobis(capsys, "build")[0] == 0
    assert _run(project) == "3"
    _edit(project / "src" / "deep.INC", "y = 4\n", project / "build" / "obj" / "m.o")
    code, out, _ = _fobis(capsys, "build")
    assert code == 0 and "Compiling " + os.path.join("src", "m.F90") in out, out
    assert _run(project) == "4"


def test_an_include_under_an_inactive_if_is_no_dependency(project, capsys):
    assert _fobis(capsys, "build")[0] == 0
    _edit(project / "src" / "unused.INC", "y = -2\n", project / "build" / "obj" / "m.o")
    code, out, _ = _fobis(capsys, "build")
    assert code == 0 and "Nothing to compile" in out, out


# ---------------------------------------------------------------------------
# Files outside the sources (issue #216)
# ---------------------------------------------------------------------------


@pytest.fixture
def vendor(project):
    """A directory outside the project, among its include directories; ``m.F90`` is to be written by the test."""
    directory = project.parent / (project.name + "-vendor")
    (directory / "deep").mkdir(parents=True)
    (project / "src" / "m.F90").unlink()
    (project / "src" / "p.F90").write_text("program p\nuse m\nimplicit none\nprint '(I0)', answer\nend program p\n")
    (project / "fobos").write_text(FOBOS + f"include = {directory.as_posix()}\n")
    return directory


def _answer(value):
    return f"integer, parameter :: answer = {value}\n"


def _rebuilt(project, capsys, edited, *args, source="m.F90", text=None):
    """The build after *edited* changed: it compiles the includer, the program prints 43, then nothing is to do."""
    newest = max((project / "build" / "obj").glob("*.o"), key=lambda path: path.stat().st_mtime_ns)
    _edit(edited, text or _answer(43), newest)
    code, out, err = _fobis(capsys, "build", *args)
    assert code == 0 and "Compiling " in out and os.path.join("src", source) in out, out + err
    assert "unreachable" not in out + err
    assert _run(project) == "43"
    # the objects must be newer than the edited file, which is dated in the future
    for path in (project / "build" / "obj").glob("*.o"):
        os.utime(path, ns=(edited.stat().st_mtime_ns + 10**9,) * 2)
    code, out, _ = _fobis(capsys, "build", *args)
    assert code == 0 and "Compiling" not in out.replace("Compiling flags", ""), out


@pytest.mark.parametrize("directive", ["#include", "include"])
@pytest.mark.parametrize(
    "args",
    [(), ("--interface-cutoff",), ("--interfaces-first",), ("--scheduler", "levels"), ("--no-parse-cache",)],
    ids=lambda args: "-".join(args) or "default",
)
def test_an_edited_file_outside_the_sources_rebuilds_its_includer(project, vendor, capsys, directive, args):
    (vendor / "answer.h").write_text(_answer(42))
    (project / "src" / "m.F90").write_text(f'module m\nimplicit none\n{directive} "answer.h"\nend module m\n')
    code, out, err = _fobis(capsys, "build", *args)
    assert code == 0, out
    assert "unreachable" not in out + err
    assert _run(project) == "42"
    code, out, _ = _fobis(capsys, "build", *args)
    assert code == 0 and "Nothing to compile" in out, out
    _rebuilt(project, capsys, vendor / "answer.h", *args)
    code, out, _ = _fobis(capsys, "check", "--json")
    assert code == 0 and json.loads(out)["unresolved"] == [], out


@pytest.mark.parametrize("args", [(), ("--interface-cutoff",)], ids=["default", "cutoff"])
@pytest.mark.parametrize(
    "source, outer, inner",
    [
        ("include 'deep/outer.inc'", "include 'inner.inc'", "inner.inc"),  # in an include directory
        ('#include "deep/outer.inc"', '#include "inner.inc"', "deep/inner.inc"),
        ('#include "deep/outer.inc"', "INCLUDE 'inner.inc' ! a comment", "inner.inc"),  # seen in cpp's output
    ],
)
def test_a_file_included_by_one_outside_the_sources(project, vendor, capsys, source, outer, inner, args):
    (project / "src" / "m.F90").write_text(f"module m\nimplicit none\n{source}\nend module m\n")
    (vendor / "deep" / "outer.inc").write_text(outer + "\n")
    (vendor / inner).write_text(_answer(42))
    code, out, err = _fobis(capsys, "build", *args)
    assert code == 0 and "unreachable" not in out + err, out + err
    assert _run(project) == "42"
    _rebuilt(project, capsys, vendor / inner, *args)


def test_every_file_an_include_can_be_is_watched(tmp_path, monkeypatch):
    """Compilers search the directory of the including file, the current one and the include directories in different
    orders."""
    monkeypatch.chdir(tmp_path)
    for directory in ("src", "one", "two/deep"):
        (tmp_path / directory).mkdir(parents=True)
    for name in ("src/x.h", "x.h", "one/x.h", "two/deep/y.h", "two/deep/x.h"):
        (tmp_path / name).write_text("")
    (tmp_path / "two/deep/y.h").write_text("  INCLUDE 'x.h'\n# include \"no.h\"\n#include <x.h>\n! include 'z.h'\n")
    lookup = ExternalIncludes(["one", "", "two"])
    assert lookup.find("x.h", ["src", "."]) == [os.path.join("src", "x.h"), "x.h", os.path.join("one", "x.h")]
    found = lookup.find("deep/y.h", ["src"])
    assert found == [os.path.join("two", "deep", "y.h")]
    assert included_names(found[0]) == ["x.h", "no.h"]
    assert sorted(lookup.closure(found, ["src"])) == sorted(
        [*found, os.path.join("two", "deep", "x.h"), os.path.join("src", "x.h"), os.path.join("one", "x.h")]
    )


def test_files_outside_the_sources_including_each_other(project, vendor, capsys):
    """Guards stop the cycle for the compiler; the lookup stops too."""
    (project / "src" / "m.f90").write_text('module m\nimplicit none\n#include "one.h"\nend module m\n')
    (project / "fobos").write_text(
        (project / "fobos").read_text().replace("cflags = -c\n", "cflags = -c -cpp\n")
    )  # a .f90: FoBiS does not preprocess it
    (vendor / "one.h").write_text('#ifndef ONE\n#define ONE\n#include "two.h"\n#endif\n')
    (vendor / "two.h").write_text('#include "one.h"\n' + _answer(42))
    code, out, err = _fobis(capsys, "build")
    assert code == 0 and "unreachable" not in out + err, out + err
    assert _run(project) == "42"
    _rebuilt(project, capsys, vendor / "two.h", source="m.f90", text='#include "one.h"\n' + _answer(43))


def test_a_project_file_including_one_outside_the_sources(project, vendor, capsys):
    """m.F90 -> src/body.INC (a project file) -> the vendor's file."""
    (project / "src" / "m.F90").write_text("module m\nimplicit none\ninclude 'body.INC'\nend module m\n")
    (project / "src" / "body.INC").write_text("include 'answer.h'\n")
    (vendor / "answer.h").write_text(_answer(42))
    for args in ((), ("--interface-cutoff",)):
        (vendor / "answer.h").write_text(_answer(42))
        assert _fobis(capsys, "build", "--force-compile", *args)[0] == 0
        assert _run(project) == "42"
        _rebuilt(project, capsys, vendor / "answer.h", *args)


def test_only_the_files_that_include_it_are_compiled_again(project, vendor, capsys):
    (vendor / "answer.h").write_text(_answer(42))
    (project / "src" / "m.F90").write_text('module m\nuse other\nimplicit none\n#include "answer.h"\nend module m\n')
    (project / "src" / "other.F90").write_text("module other\nend module other\n")
    assert _fobis(capsys, "build")[0] == 0
    _edit(vendor / "answer.h", _answer(43), project / "build" / "obj" / "p.o")
    code, out, _ = _fobis(capsys, "build")
    assert code == 0 and "m.F90" in out and "p.F90" in out, out
    assert "other.F90" not in out


def test_a_c_header_outside_the_sources(project, vendor, capsys):
    (project / "src" / "m.F90").write_text(
        "module m\ninterface\nfunction answer() bind(c)\nuse iso_c_binding\ninteger(c_int) :: answer\n"
        "end function\nend interface\nend module m\n"
    )
    (project / "src" / "p.F90").write_text("program p\nuse m\nimplicit none\nprint '(I0)', answer()\nend program p\n")
    (project / "src" / "answer.c").write_text('#include "answer.h"\nint answer(void) { return ANSWER; }\n')
    (vendor / "answer.h").write_text('#include "deep/value.h"\n')
    (vendor / "deep" / "value.h").write_text("#define ANSWER 42\n")
    code, out, err = _fobis(capsys, "build")
    assert code == 0 and "unreachable" not in out + err, out + err
    assert _run(project) == "42"
    _rebuilt(project, capsys, vendor / "deep" / "value.h", source="answer.c", text="#define ANSWER 43\n")


def test_a_failed_file_without_modules_is_tried_again_when_its_header_changes(project, vendor, capsys):
    """A file without modules that does not compile is remembered until what it depends on changes."""
    (vendor / "answer.h").write_text(_answer(42))
    (project / "src" / "m.F90").write_text('module m\nimplicit none\n#include "answer.h"\nend module m\n')
    (project / "src" / "extra.f90").write_text("subroutine extra()\ninclude 'broken.h'\nend subroutine extra\n")
    (vendor / "broken.h").write_text("this is not fortran\n")
    for expected in (True, False):  # tried once, then remembered
        code, out, _ = _fobis(capsys, "build", "--nomodlibs", "all")
        assert code == 0 and ("Compiling " + os.path.join("src", "extra.f90") in out) is expected, out
    (vendor / "broken.h").write_text("integer :: fine\n")
    code, out, _ = _fobis(capsys, "build", "--nomodlibs", "all")
    assert code == 0 and "Compiling " + os.path.join("src", "extra.f90") in out, out


def test_an_include_that_is_nowhere_is_still_unresolved(project, vendor, capsys):
    (project / "src" / "m.F90").write_text("module m\nimplicit none\ninclude 'nowhere.h'\nend module m\n")
    code, out, _ = _fobis(capsys, "check", "--json")
    assert code == 1
    assert [(u["dependency"], u["type"]) for u in json.loads(out)["unresolved"]] == [("nowhere.h", "include")]
    (vendor / "nowhere.h").mkdir()  # a directory is no include file
    assert _fobis(capsys, "check", "--json")[0] == 1


@pytest.mark.parametrize(
    "name, line",
    [
        ("m.f90", '# include "answer.h"'),
        ("m.f90", "include'answer.h'"),
        ("m.f90", "INCLUDE 'answer.h' ! a comment"),
        ("m.F90", '#  include "answer.h"'),
    ],
)
def test_the_forms_of_an_include(project, vendor, capsys, name, line):
    (project / "fobos").write_text((project / "fobos").read_text().replace("cflags = -c\n", "cflags = -c -cpp\n"))
    (project / "src" / name).write_text(f"module m\nimplicit none\n{line}\nend module m\n")
    (vendor / "answer.h").write_text(_answer(42))
    assert _fobis(capsys, "build")[0] == 0
    assert _run(project) == "42"
    _rebuilt(project, capsys, vendor / "answer.h", source=name)


def test_a_header_that_comes_to_hide_the_one_included(project, vendor, capsys):
    """The parse is cached with the path cpp opened: a file of that name in an earlier include directory is read now."""
    (project / "fobos").write_text(FOBOS + f"include = {vendor.as_posix()} {(vendor / 'deep').as_posix()}\n")
    (project / "src" / "m.F90").write_text('module m\nimplicit none\n#include "answer.h"\nend module m\n')
    (vendor / "deep" / "answer.h").write_text(_answer(42))
    assert _fobis(capsys, "build")[0] == 0
    assert _run(project) == "42"
    _rebuilt(project, capsys, vendor / "answer.h")


def test_an_include_directory_with_a_space(project, vendor, capsys):
    """Quoted, as the compile command needs it."""
    (vendor / "my inc").mkdir()
    (vendor / "my inc" / "answer.h").write_text(_answer(42))
    (project / "src" / "m.F90").write_text("module m\nimplicit none\ninclude 'answer.h'\nend module m\n")
    args = ("--include", f'"{(vendor / "my inc").as_posix()}"')
    code, out, err = _fobis(capsys, "build", *args)
    assert code == 0 and "unreachable" not in out + err, out + err
    assert _run(project) == "42"
    _rebuilt(project, capsys, vendor / "my inc" / "answer.h", *args)


def test_the_lookup_does_not_repeat_itself(tmp_path, monkeypatch):
    """500 files including one library of 100 headers: each header is read once and each path tested once (a build with
    nothing to do took seconds)."""
    library = tmp_path / "lib"
    library.mkdir()
    for n in range(100):
        (library / f"h{n}.h").write_text("".join(f'#include "h{(n + k) % 100}.h"\n' for k in range(1, 9)))
    read, tested = [], []
    real_names, real_isfile = includes.included_names, os.path.isfile
    monkeypatch.setattr(includes, "included_names", lambda path: read.append(path) or real_names(path))
    monkeypatch.setattr(includes.os.path, "isfile", lambda path: tested.append(path) or real_isfile(path))
    pfiles = [
        SimpleNamespace(
            name=f"src/f{n}.c", dependencies=[SimpleNamespace(type="include", name=f"h{n % 100}.h", located=False)]
        )
        for n in range(500)
    ]
    pending = [(p, p.dependencies[0]) for p in pfiles]
    includes.set_external_includes(pfiles, ["none", str(library)], pending, pytest.fail)
    assert len(read) == 100
    assert len(tested) == len(set(tested))
    assert all(len(p.external_includes) == 100 and p.external_include_time > 0 for p in pfiles)
