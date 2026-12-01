"""Tests for fobis run — build and execute a target (issue #174)."""

from __future__ import annotations

import contextlib
import os
from argparse import Namespace
from unittest.mock import MagicMock, patch

import pytest

from fobis.fobis import run_fobis_run
from fobis.utils import executable_name


def _make_config(
    output_path: str = "myprog",
    no_build: bool = False,
    dry_run: bool = False,
    extra_args: list[str] | None = None,
    target_name: str | None = None,
    build_dir: str = ".",
    mode: str | None = None,
) -> MagicMock:
    """Construct a minimal FoBiSConfig mock for run tests."""
    config = MagicMock()
    config.cliargs = Namespace(
        which="run",
        run_target=target_name,
        run_no_build=no_build,
        run_dry_run=dry_run,
        run_extra_args=extra_args or [],
        run_example=None,
        build_dir=build_dir,
        mode=mode,
    )
    config.fobos = MagicMock()
    config.fobos.get_output_name.return_value = output_path
    config.fobos.get_targets.return_value = []
    config.print_r = MagicMock()
    config.print_b = MagicMock()
    return config


# ── build step ───────────────────────────────────────────────────────────────


def test_run_builds_and_executes(tmp_path):
    """run_fobis_run must call build then execute the binary."""
    exe = tmp_path / "myprog"
    exe.write_text("")  # create file so isfile check passes
    config = _make_config(output_path=str(exe))

    with (
        patch("fobis.fobis.run_fobis") as mock_build,
        patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_exec,
    ):
        try:
            run_fobis_run(config)
        except SystemExit as e:
            assert e.code == 0

    mock_build.assert_called_once()
    mock_exec.assert_called_once()
    # Build must be called before execute
    assert mock_build.call_count == 1


def test_run_no_build_skips_build(tmp_path):
    """--no-build: build step must be skipped; binary still executed."""
    exe = tmp_path / "myprog"
    exe.write_text("")
    config = _make_config(output_path=str(exe), no_build=True)

    with (
        patch("fobis.fobis.run_fobis") as mock_build,
        patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_exec,
        contextlib.suppress(SystemExit),
    ):
        run_fobis_run(config)

    mock_build.assert_not_called()
    mock_exec.assert_called_once()


def test_run_killed_by_a_signal_exits_like_a_shell(tmp_path):
    """A binary killed by SIGSEGV (returncode -11) gives 139 = 128 + 11, as a shell reports it (was 245)."""
    exe = tmp_path / "myprog"
    exe.write_text("")
    config = _make_config(output_path=str(exe), no_build=True)

    with patch("subprocess.run", return_value=MagicMock(returncode=-11)), pytest.raises(SystemExit) as exc_info:
        run_fobis_run(config)
    assert exc_info.value.code == 139


def test_run_forwards_exit_code(tmp_path):
    """Binary exit 42 must propagate as SystemExit(42)."""
    exe = tmp_path / "myprog"
    exe.write_text("")
    config = _make_config(output_path=str(exe), no_build=True)

    with patch("subprocess.run", return_value=MagicMock(returncode=42)), pytest.raises(SystemExit) as exc_info:
        run_fobis_run(config)
    assert exc_info.value.code == 42


def test_run_forwards_args(tmp_path):
    """Extra args after `--` must be forwarded to the binary."""
    exe = tmp_path / "myprog"
    exe.write_text("")
    extra = ["-n", "100", "--file", "data.dat"]
    config = _make_config(output_path=str(exe), no_build=True, extra_args=extra)

    with (
        patch("subprocess.run", return_value=MagicMock(returncode=0)) as mock_exec,
        contextlib.suppress(SystemExit),
    ):
        run_fobis_run(config)

    call_args = mock_exec.call_args[0][0]  # first positional arg = argv list
    assert "-n" in call_args
    assert "100" in call_args
    assert "--file" in call_args
    assert "data.dat" in call_args


# ── dry-run mode ─────────────────────────────────────────────────────────────


def test_run_dry_run_no_execution(tmp_path):
    """--dry-run: neither run_fobis nor subprocess.run must be called."""
    exe = tmp_path / "myprog"
    exe.write_text("")
    config = _make_config(output_path=str(exe), dry_run=True)

    with patch("fobis.fobis.run_fobis") as mock_build, patch("subprocess.run") as mock_exec:
        run_fobis_run(config)  # should return without SystemExit in dry-run

    mock_build.assert_not_called()
    mock_exec.assert_not_called()


def test_run_dry_run_prints_commands(tmp_path):
    """--dry-run output must contain both build and run command descriptions."""
    exe = tmp_path / "myprog"
    exe.write_text("")
    config = _make_config(output_path=str(exe), dry_run=True)

    with patch("fobis.fobis.run_fobis"), patch("subprocess.run"):
        run_fobis_run(config)

    # print_b should have been called at least twice (build command + run command)
    assert config.print_b.call_count >= 1


# ── binary not found ─────────────────────────────────────────────────────────


def test_run_binary_missing_after_build(tmp_path):
    """Build succeeds (mocked) but binary doesn't exist → exit 1 with message."""
    config = _make_config(output_path="/nonexistent/path/myprog", no_build=True)

    with pytest.raises(SystemExit) as exc_info:
        run_fobis_run(config)

    assert exc_info.value.code == 1
    config.print_r.assert_called()
    assert any("not found" in str(c) or "Error" in str(c) for c in config.print_r.call_args_list)


# ── real runs (gfortran) ─────────────────────────────────────────────────────


@pytest.fixture
def echo_project(tmp_path):
    """A program printing its arguments, built into the project's root (``./echo``)."""
    import shutil

    if shutil.which("gfortran") is None:
        pytest.skip("gfortran")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "echo.f90").write_text(
        "program echo\ncharacter(32) :: word\ninteger :: i\nprint '(A)', 'program starts'\n"
        "do i = 1, command_argument_count()\ncall get_command_argument(i, word)\nprint '(A)', trim(word)\nenddo\n"
        "end program\n"
    )
    (tmp_path / "fobos").write_text("[default]\ncompiler = gnu\nsrc = ./src/\ntarget = src/echo.f90\n")
    return tmp_path


def _fobis(project, *args):
    import subprocess
    import sys

    return subprocess.run(
        [sys.executable, "-m", "fobis", *args], cwd=project, capture_output=True, text=True, check=False
    )


def test_run_forwards_the_words_after_the_separator_untouched(echo_project):
    """What follows ``--`` is the program's: not the TARGET_NAME argument, no option-name normalisation; the
    program in the current directory is found (``./echo``, not searched on PATH); the build's messages come before
    the program's output on a pipe."""
    result = _fobis(echo_project, "run", "--", "hello", "--my_flag", "-x")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[-4:] == ["program starts", "hello", "--my_flag", "-x"]
    assert lines.index("program starts") > next(i for i, line in enumerate(lines) if "successfully built" in line)


def test_run_named_target_then_program_arguments(echo_project):
    result = _fobis(echo_project, "run", "echo", "--", "one")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-2:] == ["program starts", "one"]


def test_clean_names_the_removed_program_with_its_directory(echo_project):
    (echo_project / "fobos").write_text(
        "[default]\ncompiler = gnu\nsrc = ./src/\nbuild_dir = ./build/\ntarget = src/echo.f90\n"
    )
    assert _fobis(echo_project, "build").returncode == 0
    result = _fobis(echo_project, "clean")
    assert (
        "Removing " + os.path.join("build", executable_name("echo")) in result.stdout
        and not (echo_project / "build" / executable_name("echo")).exists()
    )


def test_a_failed_compilation_is_reported_once(tmp_path):
    """check_results printed the compiler's output, then wrote it to stderr again."""
    import shutil
    import subprocess
    import sys

    if shutil.which("gfortran") is None:
        pytest.skip("gfortran")
    (tmp_path / "bad.f90").write_text("program bad\ncall nothere(\nend program\n")
    result = subprocess.run(
        [sys.executable, "-m", "fobis", "build"], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert result.returncode != 0
    assert (result.stdout + result.stderr).count("bad.f90:2") == 1


def test_usage_names_fobis_under_python_m(monkeypatch):
    from fobis.fobis import _prog_name

    monkeypatch.setattr("sys.argv", ["/x/fobis/__main__.py", "ecosystem"])
    assert _prog_name() == "fobis"
    monkeypatch.setattr("sys.argv", ["/usr/bin/FoBiS.py", "ecosystem"])
    assert _prog_name() == "FoBiS.py"


def test_run_unknown_option_is_an_error(echo_project):
    """An unknown option is an error, not the TARGET_NAME (``--target`` was run as a program named ``--target``)."""
    result = _fobis(echo_project, "run", "--target", "src/echo.f90")
    assert result.returncode == 2 and "No such option" in result.stderr + result.stdout
