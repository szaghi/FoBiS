"""Inline comments in a fobos (FoBiS 4.0, issue #208): `` ;`` and `` #`` after a blank start a comment, but in the shell
commands ([rule-*] sections, setup, check), read as written."""

from __future__ import annotations

import subprocess
import sys

from fobis.Fobos import read_config

FOBOS = (
    "[default]\ncompiler = gnu ; my laptop\ncflags = -c -O2 # fast\nlflags = -O2\n"
    "src = ./src/   ; the sources\n      ./lib/  # and these\n"
    "[dependencies]\nutils = path=../utils   ; mine\n"
    "[test]\nlauncher = mpirun -np {ranks} ; words, not a shell\n"
    "[rule-docs]\nrule_1 = make clean ; make\n"
    "[verification]\nsetup = module purge ; module load gcc\n"
    "[ecosystem]\ncheck = fobis build # then test\n"
    "[x]\nflags = -gen-interfaces#-fpe-all=0\nfind = -exec gcov {} \\;\n"
)


def test_comments_are_stripped_but_in_shell_commands(tmp_path):
    (tmp_path / "fobos").write_text(FOBOS)
    config = read_config(str(tmp_path / "fobos"))
    assert config.get("default", "compiler") == "gnu"
    assert config.get("default", "cflags") == "-c -O2"
    assert config.get("default", "src").split() == ["./src/", "./lib/"]  # every line of a continued value
    assert config.get("dependencies", "utils") == "path=../utils"
    assert config.get("test", "launcher") == "mpirun -np {ranks}"
    assert config.get("rule-docs", "rule_1") == "make clean ; make"
    assert config.get("verification", "setup") == "module purge ; module load gcc"
    assert config.get("ecosystem", "check") == "fobis build # then test"
    # no blank before the character: no comment
    assert config.get("x", "flags") == "-gen-interfaces#-fpe-all=0"
    assert config.get("x", "find") == "-exec gcov {} \\;"


def test_a_build_reads_a_commented_fobos(tmp_path):
    (tmp_path / "fobos").write_text("[default]\ncompiler = gnu ; the laptop\ntarget = a.f90 ; the program\n")
    (tmp_path / "a.f90").write_text("program a\nend program\n")
    result = subprocess.run([sys.executable, "-m", "fobis", "build"], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "a").is_file() and "part of the value" not in result.stdout + result.stderr


def test_an_included_file_and_a_rule(tmp_path):
    (tmp_path / "common.ini").write_text("[default]\ncflags = -c -O0 ; debug\n")
    (tmp_path / "fobos").write_text(
        "[include]\npaths = common.ini ; shared\n\n[default]\ncompiler = gnu\n\n[rule-say]\nrule = echo a ; echo b\n"
    )
    result = subprocess.run(
        [sys.executable, "-m", "fobis", "rule", "--ex", "say"], cwd=tmp_path, capture_output=True, text=True
    )
    assert result.returncode == 0 and "a\nb" in result.stdout, result.stdout + result.stderr
    get = subprocess.run(
        [sys.executable, "-m", "fobis", "rule", "--get", "cflags"], cwd=tmp_path, capture_output=True, text=True
    )
    assert get.stdout.strip() == "-c -O0"


def test_slurm_option_lines_and_the_installer_check(tmp_path):
    """[scheduler] options holds #SBATCH lines, read as written; [installer] check names a rule: its comment goes."""
    (tmp_path / "fobos").write_text(
        "[scheduler]\noptions = #SBATCH --gres=gpu:1\n          --mem=8G ; memory\n"
        "[installer]\ncheck = smoke ; after install\n[rule-smoke]\nrule = true\n"
    )
    config = read_config(str(tmp_path / "fobos"))
    assert config.get("scheduler", "options").split("\n")[0] == "#SBATCH --gres=gpu:1"
    assert config.get("installer", "check") == "smoke"


def test_the_scheduler_and_audit_read_the_comments_away(tmp_path):
    from fobis.cli.audit import _deps_dir
    from fobis.verification.scheduler import load_config

    user = tmp_path / "config.ini"
    user.write_text("[scheduler]\naccount = proj1 ; my account\n")
    assert load_config(None, user_config=str(user)).account == "proj1"
    (tmp_path / "fobos").write_text("[dependencies]\ndeps_dir = deps ; vendored here\n")
    assert _deps_dir(str(tmp_path / "fobos"))[0] == str(tmp_path / "deps")
