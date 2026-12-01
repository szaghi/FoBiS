"""The commands FoBiS runs (issue #214): how a command line is split into arguments, how its program is found, and a
real build whose paths hold the platform's separator. The Windows job of the CI runs this file."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

from fobis import utils
from fobis.timings import run_measured
from fobis.utils import command_args, split_command, syswork


def _split_on(system, command, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(os, "name", system)
        return split_command(command)


@pytest.mark.parametrize(
    "command, windows, posix",
    [
        (
            r"gfortran -c -J build\mod src/sub\m.F90 -o build\obj\m.o",
            ["gfortran", "-c", "-J", r"build\mod", r"src/sub\m.F90", "-o", r"build\obj\m.o"],
            ["gfortran", "-c", "-J", "buildmod", "src/subm.F90", "-o", "buildobjm.o"],
        ),
        (r"-Iinc\sub -DX", [r"-Iinc\sub", "-DX"], ["-Iincsub", "-DX"]),
        (r"-I\\server\share", [r"-I\\server\share"], [r"-I\servershare"]),
        (r'-I"C:\my inc\n"', [r"-IC:\my inc\n"], [r"-IC:\my inc\n"]),
        (r"-I'C:\my inc\n'", [r"-IC:\my inc\n"], [r"-IC:\my inc\n"]),
        (r"-LC:\lib\ -lx", ["-LC:\\lib\\", "-lx"], ["-LC:lib -lx"]),
        (r"-DNAME=\"x\"", ['-DNAME="x"'], ['-DNAME="x"']),
        (r"-DV=\'x\'", ["-DV='x'"], ["-DV='x'"]),
        (r"""-DW='"a b"' -DE="" -DQ="it's" """, ['-DW="a b"', "-DE=", "-DQ=it's"], ['-DW="a b"', "-DE=", "-DQ=it's"]),
        ("  a\tb\n'' ", ["a", "b", ""], ["a", "b", ""]),
        ("-Isrc\u3000a/b -Ic\u00a0d", ["-Isrc\u3000a/b", "-Ic\u00a0d"], ["-Isrc\u3000a/b", "-Ic\u00a0d"]),
        ("", [], []),
    ],
)
def test_split_command(command, windows, posix, monkeypatch):
    assert _split_on("nt", command, monkeypatch) == windows
    assert _split_on("posix", command, monkeypatch) == posix


@pytest.mark.parametrize("system", ["nt", "posix"])
@pytest.mark.parametrize("command", ['-DX="open', "-DX='open"])
def test_an_unclosed_quote(system, command, monkeypatch):
    with pytest.raises(ValueError, match="No closing quotation"):
        _split_on(system, command, monkeypatch)


@pytest.fixture
def on_windows(tmp_path, monkeypatch):
    """Programs as on Windows: `cpp.exe`, `PreForM.py.exe` and `mpifc.bat` in a directory of PATH, and tools a project
    put in the current directory. What the functions under test give, called with os.name == "nt"."""
    (tmp_path / "bin").mkdir()
    (tmp_path / "project").mkdir()
    for name in ("bin/cpp.exe", "bin/PreForM.py.exe", "bin/mpifc.bat"):
        (tmp_path / name).write_text("")
    for name in ("gfortran.bat", "gfortran.exe", "tool.py.exe"):
        (tmp_path / "project" / name).write_text("")
    monkeypatch.chdir(tmp_path / "project")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))

    def call(function, *args):
        with monkeypatch.context() as patch:
            patch.setattr(os, "name", "nt")
            return function(*args)

    call.bin = str(tmp_path / "bin")
    return call


def test_find_program_on_windows(on_windows):
    assert on_windows(utils.find_program, "cpp") == os.path.join(on_windows.bin, "cpp.exe")
    assert on_windows(utils.find_program, "cpp.exe") == os.path.join(on_windows.bin, "cpp.exe")
    assert on_windows(utils.find_program, "PreForM.py") == os.path.join(on_windows.bin, "PreForM.py.exe")
    assert on_windows(utils.find_program, os.path.join(on_windows.bin, "cpp")) == os.path.join(
        on_windows.bin, "cpp.exe"
    )
    assert on_windows(utils.find_program, "mpifc") is None  # cmd.exe runs a batch file: never with a project's names
    assert on_windows(utils.find_program, "gfortran") is None  # the current directory is not searched
    assert on_windows(utils.find_program, "tool.py") is None


def test_the_program_of_a_command_line_on_windows(on_windows):
    """The system adds `.exe` only to a name without a suffix."""
    prep = os.path.join(on_windows.bin, "PreForM.py.exe")
    assert on_windows(command_args, r"PreForM.py src\a.f90") == [prep, r"src\a.f90"]
    assert on_windows(command_args, r"gfortran src\a.f90") == ["gfortran", r"src\a.f90"]
    assert on_windows(command_args, "tool.py x") == ["tool.py", "x"]  # not found: as written, for the message
    assert on_windows(command_args, ["PreForM.py", "x"]) == ["PreForM.py", "x"]  # a list names the program itself
    assert on_windows(command_args, "") == []


def test_a_command_that_is_too_long_is_not_a_missing_compiler():
    error = FileNotFoundError(2, "The filename or extension is too long")
    error.winerror = 206  # set by Windows
    assert utils.not_started(["gfortran"], error) == (126, "gfortran: The filename or extension is too long\n")


@pytest.mark.parametrize("run", [syswork, run_measured])
def test_a_program_that_is_not_there(run):
    status, output = run("no-such-compiler -c a.f90")[:2]
    assert status == 127
    assert output == "no-such-compiler: command not found (is its toolchain loaded?)\n"


@pytest.mark.skipif(os.name == "nt", reason="execute permissions")
@pytest.mark.parametrize("run", [syswork, run_measured])
def test_a_program_that_cannot_be_executed(run, tmp_path):
    """A file without execute permission was a traceback; a shell's status is 126."""
    (tmp_path / "compiler").write_text("")
    status, output = run(f"{tmp_path}/compiler -c a.f90")[:2]
    assert status == 126
    assert output == f"{tmp_path}/compiler: Permission denied\n"


FOBOS = r"""[modes]
modes = program library

[program]
compiler = gnu
cflags = -c -cpp -O0 -DWHO=\"you\"
src = src
build_dir = build/out
obj_dir = obj
mod_dir = mod
target = src/app/main.F90
output = hello

[library]
compiler = gnu
cflags = -c -cpp
src = src/lib
build_dir = build/lib
target = src/lib/greet.F90
mklib = static
"""


@pytest.fixture
def project(tmp_path):
    for directory in ("src/app", "src/lib/new"):
        (tmp_path / directory).mkdir(parents=True)
    (tmp_path / "fobos").write_text(FOBOS)
    (tmp_path / "src/app/main.F90").write_text(
        "#define GREETER greet_mod\nprogram main\nuse GREETER\ncall greet(WHO)\nend program main\n"
    )
    (tmp_path / "src/lib/greet.F90").write_text(
        "module greet_mod\ncontains\nsubroutine greet(who)\ncharacter(*), intent(in) :: who\n"
        '#include "new/body.inc"\nend subroutine greet\nend module greet_mod\n'
    )
    (tmp_path / "src/lib/new/body.inc").write_text("print '(a)', 'hello '//who\n")
    return tmp_path


def _fobis(project, *args):
    env = {**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}
    command = [sys.executable, "-m", "fobis", *args]
    return subprocess.run(
        command, cwd=project, env=env, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace"
    )


def _program(project):
    program = project / "build" / "out" / ("hello.exe" if os.name == "nt" else "hello")
    return subprocess.run([str(program)], capture_output=True, text=True, check=True).stdout.strip()


needs_gfortran = pytest.mark.skipif(
    shutil.which("gfortran") is None or shutil.which("cpp") is None, reason="gfortran and cpp"
)


@needs_gfortran
@pytest.mark.parametrize("options", [(), ("--timings",), ("--scheduler", "levels")])
def test_build(project, options):
    """Sources, objects and modules in nested directories: on Windows every path holds backslashes."""
    result = _fobis(project, "build", *options)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _program(project) == "hello you"
    assert (project / "build" / "out" / "mod" / "greet_mod.mod").is_file()
    assert sorted(p.name for p in (project / "build" / "out" / "obj").glob("*.o")) == ["greet.o", "main.o"]
    # the dependency scan saw what cpp makes of the sources: the header is a dependency of greet.F90
    body = project / "src" / "lib" / "new" / "body.inc"
    body.write_text("print '(a)', 'ciao '//who\n")
    stamp = os.stat(project / "build" / "out" / "obj" / "greet.o").st_mtime_ns + 10**9
    os.utime(body, ns=(stamp, stamp))
    result = _fobis(project, "build", *options)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _program(project) == "ciao you"


@needs_gfortran
def test_static_library(project):
    result = _fobis(project, "build", "--mode", "library")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (project / "build" / "lib" / "greet.a").is_file()


@needs_gfortran
def test_compilation_database(project):
    result = _fobis(project, "introspect", "--compile-commands")
    assert result.returncode == 0, result.stderr
    entries = {os.path.basename(item["file"]): item["arguments"] for item in json.loads(result.stdout)}
    mod_dir = os.path.join("build/out", "mod")
    arguments = entries["greet.F90"]
    assert arguments[:2] == ["gfortran", "-c"]
    assert '-DWHO="you"' in arguments
    assert os.path.normpath(arguments[arguments.index("-J") + 1]) == os.path.normpath(mod_dir)
    assert os.path.normpath(arguments[-3]) == os.path.join("src", "lib", "greet.F90")
    assert os.path.normpath(arguments[-1]) == os.path.join("build", "out", "obj", "greet.o")


PREPROCESSOR = """program prep
implicit none
character(1024) :: source, target, line
integer :: status, at
call get_command_argument(1, source)
call get_command_argument(3, target)  ! after -o
open(10, file=trim(source), status='old')
open(11, file=trim(target))
do
  read(10, '(a)', iostat=status) line
  if (status /= 0) exit
  at = index(line, 'hello')
  if (at > 0) line(at:at+4) = 'salve'
  write(11, '(a)') trim(line)
end do
end program prep
"""


@needs_gfortran
def test_a_separate_preprocessor(project, monkeypatch):
    """On Windows the preprocessor `prep.py` is `prep.py.exe`, as PreForM.py is."""
    bindir = project / "bin"
    bindir.mkdir()
    (bindir / "prep.f90").write_text(PREPROCESSOR)
    built = bindir / ("prep.py.exe" if os.name == "nt" else "prep.py")
    subprocess.run(["gfortran", str(bindir / "prep.f90"), "-o", str(built)], check=True)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    (project / "src/lib/greet.F90").write_text(
        "module greet_mod\ncontains\nsubroutine greet(who)\ncharacter(*), intent(in) :: who\n"
        "print '(a)', 'hello '//who\nend subroutine greet\nend module greet_mod\n"
    )
    result = _fobis(project, "build", "--preprocessor", "prep.py")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "is not in your PATH" not in result.stdout
    assert _program(project) == "salve you"


def test_a_missing_separate_preprocessor_is_reported(project):
    result = _fobis(project, "build", "--preprocessor", "no-such-preprocessor")
    assert "no-such-preprocessor is not in your PATH" in result.stdout + result.stderr
    assert result.returncode == 1
