"""The one-line installer, scripts/install.sh rendered by fobis scaffold (GH #217).

Two tiers. The selection, option and exit-status rules run against stub tools on PATH (no compiler needed). The
installs build tests/installer-test1 (a one-module library shipping a fobos, an fpm.toml, a CMakeLists.txt and a
makefile) with each real build system available, link a consumer through the generated pkg-config file and uninstall.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from fobis.Fobos import Fobos
from fobis.Scaffolder import Scaffolder, get_project_vars

FIXTURE = Path(__file__).parent / "installer-test1"


class _DemoFobos:
    """The fixture's fobos values, with an optional [installer] configuration."""

    def __init__(self, **installer):
        self._installer = installer

    def get_scaffold_config(self):
        return {"toolchain": "linux-gnu"}

    def get_project_info(self):
        return {"name": "demo", "authors": [], "repository": "https://github.com/o/demo"}

    def get_dependencies(self):
        return {}

    def get_installer_config(self):
        cfg = dict(Fobos._INSTALLER_KEYS)
        cfg.update(self._installer)
        return cfg


def _render(tmp_path: Path, **installer) -> Path:
    """Render scripts/install.sh for the fixture project into tmp_path/install.sh."""
    s = Scaffolder(project_vars=get_project_vars(fobos=_DemoFobos(**installer)), cwd=str(tmp_path))
    script = tmp_path / "install.sh"
    script.write_text(s._get_canonical(s.manifest["scripts/install.sh"]), encoding="utf-8")
    script.chmod(0o755)
    return script


def _tree(tmp_path: Path, files: tuple[str, ...]) -> Path:
    """A source tree shipping the given build files (their content does not matter to detection)."""
    src = tmp_path / "src-tree"
    src.mkdir()
    for name in files:
        (src / name).write_text("\n", encoding="utf-8")
    return src


def _stub_env(tmp_path: Path, tools: tuple[str, ...]) -> dict[str, str]:
    """PATH with stubs: gfortran (version 16.2.0) and each named tool; nothing else of the user's toolchain."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "gfortran").write_text("#!/bin/sh\necho 16.2.0\n", encoding="utf-8")
    for tool in tools:
        (bindir / tool).write_text('#!/bin/sh\necho "$0 $*" >> "$STUB_LOG"\n', encoding="utf-8")
    for stub in bindir.iterdir():
        stub.chmod(0o755)
    for util in _UTILS:  # the system utilities the script uses, and nothing else of the system (no real cmake, fpm)
        real = shutil.which(util)
        if real and not (bindir / util).exists():
            (bindir / util).symlink_to(real)
    return {"PATH": str(bindir), "HOME": str(tmp_path), "STUB_LOG": str(tmp_path / "stub.log"), "TMPDIR": str(tmp_path)}


_UTILS = (
    "bash",
    "sh",
    "basename",
    "dirname",
    "tar",
    "mktemp",
    "sed",
    "grep",
    "tr",
    "sort",
    "rm",
    "rmdir",
    "mkdir",
    "cat",
    "comm",
    "find",
    "cp",
    "uname",
    "head",
    "tail",
    "tee",
    "wc",
    "awk",
)


def _run(script: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
    """The installer with no terminal: a new session has no controlling terminal, so /dev/tty cannot be opened and the
    menu never shows (stdin alone is not enough: under an interactive pytest the installer would read the keyboard)."""
    return subprocess.run(
        ["bash", str(script), *args],
        env=env,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
        check=False,
    )


# -- options and selection (stub tools) --------------------------------------------------------------------------------


def test_version_and_help(tmp_path):
    script = _render(tmp_path)
    env = _stub_env(tmp_path, ())
    assert _run(script, env, "--version").stdout.strip() == "install.sh 2"
    out = _run(script, env, "--help")
    assert (
        out.returncode == 0 and "curl -fsSL https://github.com/o/demo/releases/latest/download/install.sh" in out.stdout
    )


@pytest.mark.parametrize("args", [("--bogus",), ("--build", "scons"), ("--prefix",)])
def test_usage_errors_exit_2(tmp_path, args):
    assert _run(_render(tmp_path), _stub_env(tmp_path, ()), *args).returncode == 2


def test_a_single_build_system_is_used_whatever_the_order(tmp_path):
    """A project shipping only CMake builds with CMake, though cmake is third in the order."""
    out = _run(
        _render(tmp_path),
        _stub_env(tmp_path, ("fobis", "cmake")),
        "--source",
        str(_tree(tmp_path, ("CMakeLists.txt",))),
        "--dry-run",
    )
    assert out.returncode == 0, out.stderr
    assert "build system: cmake (available: cmake)" in out.stderr


def test_build_naming_a_system_not_shipped_is_a_usage_error(tmp_path):
    out = _run(
        _render(tmp_path),
        _stub_env(tmp_path, ("make",)),
        "--source",
        str(_tree(tmp_path, ("fobos",))),
        "--build",
        "make",
    )
    assert out.returncode == 2
    assert "--build make: demo ships fobis only" in out.stderr


def test_several_systems_without_a_terminal_take_the_order(tmp_path):
    """No --build, no terminal: the first of fobis, fpm, cmake, make that the sources ship."""
    tree = _tree(tmp_path, ("makefile", "CMakeLists.txt", "fpm.toml"))
    out = _run(_render(tmp_path), _stub_env(tmp_path, ("fpm", "cmake", "make")), "--source", str(tree), "--dry-run")
    assert out.returncode == 0, out.stderr
    assert "build system: fpm (available: fpm cmake make)" in out.stderr


def test_several_systems_with_a_terminal_ask(tmp_path):
    """No --build, a terminal: the menu; the answer picks the build system (driven through a pty by script(1))."""
    if not shutil.which("script"):
        pytest.skip("script(1) not available")
    script = _render(tmp_path)
    tree = _tree(tmp_path, ("fobos", "fpm.toml", "CMakeLists.txt"))
    env = _stub_env(tmp_path, ("fobis", "fpm", "cmake"))
    env["PATH"] += os.pathsep + os.path.dirname(shutil.which("script"))
    command = f"bash {script} --source {tree} --dry-run"
    out = subprocess.run(
        ["script", "-qec", command, "/dev/null"], env=env, input="3\n", capture_output=True, text=True, check=False
    )
    assert "Choose [1-3, default 1]" in out.stdout
    assert "build system: cmake" in out.stdout, out.stdout


def test_the_chosen_tool_must_exist(tmp_path):
    """--build fpm without fpm: a usage error naming the alternatives."""
    out = _run(
        _render(tmp_path),
        _stub_env(tmp_path, ("cmake",)),
        "--source",
        str(_tree(tmp_path, ("fpm.toml", "CMakeLists.txt"))),
        "--build",
        "fpm",
    )
    assert out.returncode == 2 and "fpm not found" in out.stderr and "fpm cmake" in out.stderr


def test_dry_run_builds_nothing(tmp_path):
    env = _stub_env(tmp_path, ("cmake",))
    out = _run(
        _render(tmp_path),
        env,
        "--source",
        str(_tree(tmp_path, ("CMakeLists.txt",))),
        "--dry-run",
        "--prefix",
        str(tmp_path / "prefix"),
    )
    assert out.returncode == 0, out.stderr
    assert "dry run: would build demo local with cmake" in out.stderr
    assert not (tmp_path / "stub.log").exists() and not (tmp_path / "prefix").exists()


def test_deps_shows_the_command(tmp_path):
    """--deps prints the package command first (apt-get stubbed: no root, no network)."""
    env = _stub_env(tmp_path, ("cmake", "apt-get", "sudo", "id"))
    out = _run(
        _render(tmp_path, apt="libfoo-dev"),
        env,
        "--source",
        str(_tree(tmp_path, ("CMakeLists.txt",))),
        "--deps",
        "--dry-run",
    )
    assert out.returncode == 0, out.stderr
    assert "apt-get install -y libfoo-dev" in out.stderr


def test_uninstall_without_install_is_a_no_op(tmp_path):
    out = _run(_render(tmp_path), _stub_env(tmp_path, ()), "--uninstall", "--prefix", str(tmp_path / "prefix"))
    assert out.returncode == 0 and "nothing of demo installed" in out.stderr


# -- real installs of the fixture library -------------------------------------------------------------------------------


def _real_env(tmp_path: Path) -> dict[str, str]:
    env = dict(os.environ)
    env.update({"HOME": str(tmp_path), "TMPDIR": str(tmp_path)})
    env.pop("FC", None)
    return env


_TOOLS = {"fobis": "fobis", "fpm": "fpm", "cmake": "cmake", "make": "make"}


@pytest.mark.parametrize("build", ["fobis", "fpm", "cmake", "make"])
def test_install_link_uninstall(tmp_path, build):
    """Each build system installs the fixture per compiler, a consumer links through pkg-config, uninstall empties."""
    for tool in ("gfortran", "pkg-config", _TOOLS[build]):
        if not shutil.which(tool):
            pytest.skip(f"{tool} not available")
    script = _render(tmp_path)
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    out = _run(script, env, "--source", str(FIXTURE), "--build", build, "--prefix", str(prefix), "--fc", "gfortran")
    assert out.returncode == 0, out.stderr
    tag = "gnu-" + subprocess.run(["gfortran", "-dumpfullversion"], capture_output=True, text=True).stdout.strip()
    if build == "make":  # the makefile's own install target: its layout (lib/, include/), not the per-compiler one
        assert (prefix / "lib" / "libdemo.a").is_file()
    else:
        assert (prefix / "lib" / "demo" / tag / "libdemo.a").is_file()
    assert (prefix / "lib" / "pkgconfig" / f"demo-{tag}.pc").is_file() and (prefix / "lib/pkgconfig/demo.pc").is_file()
    assert (prefix / "share" / "demo" / tag / "manifest").is_file()

    consumer = tmp_path / "consumer.f90"
    consumer.write_text('program c\nuse demo\nprint "(I0)", answer()\nend program\n', encoding="utf-8")
    flags = subprocess.run(
        ["pkg-config", "--cflags", "--libs", "demo"],
        env={**env, "PKG_CONFIG_PATH": str(prefix / "lib/pkgconfig")},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    subprocess.run(["gfortran", str(consumer), *flags, "-o", str(tmp_path / "c")], check=True, cwd=tmp_path)
    assert subprocess.run([str(tmp_path / "c")], capture_output=True, text=True).stdout.strip() == "42"

    out = _run(script, env, "--uninstall", "--prefix", str(prefix))
    assert out.returncode == 0, out.stderr
    left = [p for p in prefix.rglob("*") if "venv" not in p.parts]
    assert left == [], left


def test_make_without_install_target_copies_the_declared_dirs(tmp_path):
    """A makefile without install: [installer] make_lib/make_mod say where the library and modules are."""
    for tool in ("gfortran", "make"):
        if not shutil.which(tool):
            pytest.skip(f"{tool} not available")
    src = tmp_path / "src-noinstall"
    shutil.copytree(FIXTURE, src)
    text = (src / "makefile").read_text(encoding="utf-8")
    (src / "makefile").write_text(text.split("\ninstall:")[0] + "\n", encoding="utf-8")
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    no_keys = _run(_render(tmp_path), env, "--source", str(src), "--build", "make", "--prefix", str(prefix))
    assert no_keys.returncode == 1 and "declare [installer] make_lib" in no_keys.stderr
    script = _render(tmp_path, make_lib=".", make_mod=".")
    out = _run(script, env, "--source", str(src), "--build", "make", "--prefix", str(prefix), "--fc", "gfortran")
    assert out.returncode == 0, out.stderr
    assert list((prefix / "lib" / "demo").glob("*/libdemo.a")) and list(
        (prefix / "include" / "demo").glob("*/demo.mod")
    )


def test_headers_are_installed_next_to_the_modules(tmp_path):
    """[installer] headers: files a build does not install go where it installed the modules, globs allowed."""
    for tool in ("gfortran", "make"):
        if not shutil.which(tool):
            pytest.skip(f"{tool} not available")
    src = tmp_path / "src-headers"
    shutil.copytree(FIXTURE, src)
    text = (src / "makefile").read_text(encoding="utf-8")
    (src / "makefile").write_text(text.split("\ninstall:")[0] + "\n", encoding="utf-8")
    (src / "src" / "demo.H").write_text("#define DEMO 1\n", encoding="utf-8")
    (src / "src" / "demo_extra.inc").write_text("! extra\n", encoding="utf-8")
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    args = ("--source", str(src), "--build", "make", "--fc", "gfortran")
    missing = _run(
        _render(tmp_path, make_lib=".", make_mod=".", headers="src/none.H"), env, *args, "--prefix", str(tmp_path / "p")
    )
    assert missing.returncode == 1 and "src/none.H matches no file" in missing.stderr
    script = _render(tmp_path, make_lib=".", make_mod=".", headers="src/demo.H src/*.inc")
    out = _run(script, env, *args, "--prefix", str(prefix))
    assert out.returncode == 0, out.stderr
    (incdir,) = (prefix / "include" / "demo").glob("*")
    assert sorted(p.name for p in incdir.iterdir()) == ["demo.H", "demo.mod", "demo_extra.inc"]
    out = _run(script, env, "--uninstall", "--prefix", str(prefix))
    assert out.returncode == 0, out.stderr
    assert [p for p in prefix.rglob("*") if p.is_file() and "venv" not in p.parts] == []


def test_pre_and_check_rules_run(tmp_path):
    """[installer] pre and check: fobos rules run before the build and after the install (PREFIX exported)."""
    for tool in ("gfortran", "fobis"):
        if not shutil.which(tool):
            pytest.skip(f"{tool} not available")
    src = tmp_path / "src-rules"
    shutil.copytree(FIXTURE, src)
    with (src / "fobos").open("a", encoding="utf-8") as fobos:
        fobos.write(
            "\n[rule-native]\nrule = touch native.done\n"
            '\n[rule-smoke]\nrule = bash -c \'test -n "$PREFIX" && touch "$PREFIX/smoke.done"\'\n'
        )
    prefix = tmp_path / "prefix"
    script = _render(tmp_path, pre="native", check="smoke")
    out = _run(
        script,
        _real_env(tmp_path),
        "--source",
        str(src),
        "--build",
        "fobis",
        "--prefix",
        str(prefix),
        "--fc",
        "gfortran",
        "--verbose",
    )
    assert out.returncode == 0, out.stderr
    assert "pre-build: fobis rule --ex native" in out.stderr and (prefix / "smoke.done").is_file()


# -- the staged install: reinstalling, several compilers, other programs' files, failures ---------------------------------


def _need(*tools):
    for tool in tools:
        if not shutil.which(tool):
            pytest.skip(f"{tool} not available")


def _wrapper(tmp_path: Path, version: str, extra: str = "") -> str:
    """A compiler of its own version (a second gfortran), *extra* run at each compile."""
    _need("gfortran")
    path = tmp_path / f"fc-{version}" / "gfortran-other"
    path.parent.mkdir()
    path.write_text(
        f'#!/bin/bash\ncase "$*" in *-dumpfullversion*) echo {version}; exit;; *-c*) {extra or ":"};; esac\n'
        f'exec {shutil.which("gfortran")} "$@"\n',
        encoding="utf-8",
    )
    path.chmod(0o755)
    return str(path)


def _files(prefix: Path) -> list[str]:
    return sorted(p.relative_to(prefix).as_posix() for p in prefix.rglob("*") if p.is_file() and "venv" not in p.parts)


def _flags(prefix: Path, package: str = "demo") -> list[str]:
    return subprocess.run(
        ["pkg-config", "--cflags", "--libs", package],
        env={**os.environ, "PKG_CONFIG_PATH": str(prefix / "lib/pkgconfig")},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()


@pytest.mark.parametrize("build", ["fobis", "cmake", "make"])
def test_reinstalling_replaces_the_install(tmp_path, build):
    """A second install of the same compiler (an upgrade): before, the files of the first were taken for the prefix's
    own, so the pkg-config file listed no library, and --uninstall left everything. A file the new version no longer
    installs is removed."""
    _need("gfortran", "pkg-config", _TOOLS[build])
    script = _render(tmp_path)
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    args = ("--source", str(FIXTURE), "--build", build, "--prefix", str(prefix), "--fc", "gfortran")
    assert _run(script, env, *args).returncode == 0
    files = _files(prefix)
    (manifest,) = (prefix / "share" / "demo").glob("*/manifest")
    (prefix / "lib" / "old.a").write_text("of the previous version")
    manifest.write_text(manifest.read_text() + "lib/old.a\n")
    out = _run(script, env, *args)
    assert out.returncode == 0 and "replacing the previous" in out.stderr, out.stderr
    assert _files(prefix) == files
    assert "-ldemo" in _flags(prefix) and any(f.startswith("-I") for f in _flags(prefix))
    assert sorted(manifest.read_text().splitlines()[1:]) == files  # after its header
    assert _run(script, env, "--uninstall", "--prefix", str(prefix)).returncode == 0
    assert list(prefix.rglob("*")) == []


def test_two_compilers_sharing_a_layout(tmp_path):
    """A makefile's own install target writes the same lib/ and include/ for each compiler: the second pkg-config file is
    complete, and removing one install keeps the files of the other, with <name>.pc its copy."""
    _need("gfortran", "pkg-config", "make")
    script = _render(tmp_path)
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    other = _wrapper(tmp_path, "9.9.9")
    for fc in ("gfortran", other):
        out = _run(script, env, "--source", str(FIXTURE), "--build", "make", "--prefix", str(prefix), "--fc", fc)
        assert out.returncode == 0, out.stderr
    assert "-ldemo" in _flags(prefix, "demo-gnu-9.9.9")
    out = _run(script, env, "--uninstall", "--prefix", str(prefix), "--fc", other)
    assert out.returncode == 0, out.stderr
    assert (prefix / "lib" / "libdemo.a").is_file() and not (prefix / "lib/pkgconfig/demo-gnu-9.9.9.pc").exists()
    (left,) = (prefix / "lib" / "pkgconfig").glob("demo-*.pc")
    assert (prefix / "lib/pkgconfig/demo.pc").read_text() == left.read_text()
    assert _run(script, env, "--uninstall", "--prefix", str(prefix)).returncode == 0
    assert list(prefix.rglob("*")) == []


def test_a_file_written_by_another_program_is_never_removed(tmp_path):
    """Another program writes in the prefix during the build (~/.local is shared): the file was listed in the manifest,
    so --uninstall deleted it."""
    _need("gfortran", "make")
    script = _render(tmp_path)
    prefix = tmp_path / "prefix"
    mine = prefix / "share" / "mine.txt"
    fc = _wrapper(tmp_path, "9.9.9", extra=f"mkdir -p {mine.parent}; echo mine > {mine}")
    env = _real_env(tmp_path)
    out = _run(script, env, "--source", str(FIXTURE), "--build", "make", "--prefix", str(prefix), "--fc", fc)
    assert out.returncode == 0 and mine.is_file(), out.stderr
    assert "mine.txt" not in next((prefix / "share" / "demo").glob("*/manifest")).read_text()
    assert _run(script, env, "--uninstall", "--prefix", str(prefix)).returncode == 0
    assert _files(prefix) == ["share/mine.txt"]


def test_a_failed_stage_is_shown_and_changes_nothing(tmp_path):
    """The stage, the end of its log and the kept build directory are shown, exit 1; the previous install stays."""
    _need("gfortran", "pkg-config", "make")
    script = _render(tmp_path)
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    src = tmp_path / "broken"
    shutil.copytree(FIXTURE, src)
    args = ("--build", "make", "--prefix", str(prefix), "--fc", "gfortran")
    assert _run(script, env, "--source", str(src), *args).returncode == 0
    before = {f: (prefix / f).read_bytes() for f in _files(prefix)}
    with (src / "src" / "demo.f90").open("a") as source:
        source.write("not_fortran\n")
    out = _run(script, env, "--source", str(src), *args)
    assert out.returncode == 1 and "make failed" in out.stderr
    assert "--- the end of" in out.stderr and "not_fortran" in out.stderr
    (kept,) = [
        line.split("build directory kept: ")[1] for line in out.stderr.splitlines() if "build directory kept" in line
    ]
    assert Path(kept, "install.log").is_file()
    assert {f: (prefix / f).read_bytes() for f in _files(prefix)} == before


def test_the_build_directory_is_removed_unless_kept(tmp_path):
    _need("gfortran", "make")
    script = _render(tmp_path)
    env = {**_real_env(tmp_path), "TMPDIR": str(tmp_path / "tmp")}
    (tmp_path / "tmp").mkdir()
    args = ("--source", str(FIXTURE), "--build", "make", "--prefix", str(tmp_path / "prefix"), "--fc", "gfortran")
    assert _run(script, env, *args).returncode == 0
    assert list((tmp_path / "tmp").iterdir()) == []
    out = _run(script, env, *args, "--keep")
    assert out.returncode == 0 and "build directory kept" in out.stderr
    assert len(list((tmp_path / "tmp").iterdir())) == 1


def test_a_path_the_build_writes_in_its_own_pc_is_the_prefix(tmp_path):
    """The build installs into a staging tree: what it writes of it in its own .pc is relocated to the prefix."""
    _need("gfortran", "pkg-config", "make")
    src = tmp_path / "src-pc"
    shutil.copytree(FIXTURE, src)
    with (src / "makefile").open("a") as makefile:
        makefile.write(
            "\tmkdir -p $(PREFIX)/lib/pkgconfig\n"
            "\tprintf 'prefix=$(PREFIX)\\nName: demo\\nDescription: d\\nVersion: 1\\nLibs: -L$(PREFIX)/lib -ldemo\\n'"
            " > $(PREFIX)/lib/pkgconfig/demo.pc\n"
        )
    prefix = tmp_path / "a.prefix+[x]"  # characters of a regular expression
    out = _run(
        _render(tmp_path),
        _real_env(tmp_path),
        *("--source", str(src), "--build", "make", "--prefix", str(prefix), "--fc", "gfortran"),
    )
    assert out.returncode == 0, out.stderr
    assert (prefix / "lib/pkgconfig/demo.pc").read_text().startswith(f"prefix={prefix}\n")


def test_uninstalling_the_last_install_removes_the_private_fobis(tmp_path):
    _need("gfortran", "make")
    script = _render(tmp_path)
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    for fc in ("gfortran", _wrapper(tmp_path, "9.9.9")):
        out = _run(script, env, "--source", str(FIXTURE), "--build", "make", "--prefix", str(prefix), "--fc", fc)
        assert out.returncode == 0, out.stderr
    venv = prefix / "share" / "demo" / "venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_text("home = /usr\n")
    _run(script, env, "--uninstall", "--prefix", str(prefix), "--fc", "gfortran")
    assert venv.is_dir()  # the other install may need it
    _run(script, env, "--uninstall", "--prefix", str(prefix))
    assert list(prefix.rglob("*")) == []


@pytest.mark.parametrize("build", ["fobis", "fpm"])
def test_a_project_shipping_one_build_system(tmp_path, build):
    """No --build: the only system is used, for real; the fobis project carries its dependency (src/third_party)."""
    _need("gfortran", "pkg-config", _TOOLS[build])
    src = tmp_path / "one"
    (src / "src").mkdir(parents=True)
    name = {"fobis": "fobos", "fpm": "fpm.toml"}[build]
    shutil.copy(FIXTURE / name, src / name)
    shutil.copy(FIXTURE / "src" / "demo.f90", src / "src" / "demo.f90")
    if build == "fobis":
        dep = src / "src" / "third_party" / "dep" / "src"
        dep.mkdir(parents=True)
        (dep / "dep.f90").write_text("module dep\ninteger, parameter :: forty_two = 42\nend module\n")
        demo = src / "src" / "demo.f90"
        demo.write_text(demo.read_text().replace("module demo\n", "module demo\nuse dep, only : forty_two\n", 1))
    prefix = tmp_path / "prefix"
    out = _run(
        _render(tmp_path),
        _real_env(tmp_path),
        *("--source", str(src), "--prefix", str(prefix), "--fc", "gfortran"),
    )
    assert out.returncode == 0 and f"build system: {build} (available: {build})" in out.stderr, out.stderr
    assert "-ldemo" in _flags(prefix)
    if build == "fobis":
        assert list(prefix.rglob("dep.mod"))


# -- the keys of a project with a native layer, data and dependencies of its own ------------------------------------------


_EXTRA_C = {"extra": "int extra_answer(void) { return deep_answer(); }", "deep": "int deep_answer(void) { return 7; }"}


def _native_project(tmp_path: Path) -> Path:
    """The fixture, its module calling a C library the pre rule builds (libextra.a, which needs libdeep.a)."""
    src = tmp_path / "native"
    shutil.copytree(FIXTURE, src)
    (src / "native").mkdir()
    for name, code in _EXTRA_C.items():
        (src / "native" / f"{name}.c").write_text("int deep_answer(void);\n" + code + "\n")
    demo = src / "src" / "demo.f90"
    demo.write_text(
        "module demo\nuse iso_c_binding, only : c_int\nimplicit none\ninterface\n"
        "function extra() bind(c, name='extra_answer')\nimport c_int\ninteger(c_int) :: extra\nendfunction\n"
        "endinterface\ncontains\nfunction answer() result(a)\ninteger :: a\na = 35 + extra()\nendfunction\nendmodule\n"
    )
    with (src / "fobos").open("a") as fobos:
        fobos.write(
            "\n[rule-native]\nrule_1 = mkdir -p lib\nrule_2 = cd lib && gcc -c ../native/extra.c ../native/deep.c\n"
            "rule_3 = cd lib && ar rcs libextra.a extra.o && ar rcs libdeep.a deep.o\n"
        )
    (src / "themes" / "dark").mkdir(parents=True)
    (src / "themes" / "dark" / "theme.ini").write_text("[theme]\n")
    (src / "LICENSE.mit.md").write_text("MIT\n")
    return src


_NATIVE = {
    "pre": "native",
    "libs": "lib/libextra.a lib/libdeep.a lib/libmacos_only.a",
    "link_linux": "-lextra -ldeep -lm",
    "fflags_gnu": "-fbackslash -fno-range-check",
    "share": "themes LICENSE.*",
    "cmake": "true",
}

_CONSUMER = 'program c\nuse demo\nprint "(I0)", answer()\nend program\n'


@pytest.mark.parametrize("build", ["fobis", "make"])
def test_native_libraries_flags_data_and_the_cmake_package(tmp_path, build):
    """libs, link, fflags_gnu, share and cmake (GH #217): the libraries of the pre rule are installed and linked (each
    once, in link order), the flags a user needs are in the pkg-config file, the data under share/, and a CMake project
    finds the package; --uninstall removes everything."""
    _need("gfortran", "gcc", "pkg-config", "fobis", _TOOLS[build])
    src = _native_project(tmp_path)
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    script = _render(tmp_path, **_NATIVE)
    out = _run(script, env, "--source", str(src), "--build", build, "--prefix", str(prefix), "--fc", "gfortran")
    assert out.returncode == 0, out.stderr
    (tag,) = [p.name for p in (prefix / "share" / "demo").iterdir()]
    libs = {p.name for p in (prefix / "lib" / "demo" / tag).glob("*.a")}
    assert {"libextra.a", "libdeep.a"} <= libs and "libmacos_only.a" not in libs
    data = prefix / "share" / "demo" / tag
    assert (data / "themes" / "dark" / "theme.ini").is_file() and (data / "LICENSE.mit.md").is_file()
    flags = _flags(prefix)
    assert [f for f in flags if f.startswith("-l")] == ["-ldemo", "-lextra", "-ldeep", "-lm"]
    assert "-fbackslash" in flags and "-fno-range-check" in flags
    consumer = tmp_path / "consumer.f90"
    consumer.write_text(_CONSUMER)
    subprocess.run(["gfortran", str(consumer), *flags, "-o", str(tmp_path / "c")], check=True, cwd=tmp_path)
    assert subprocess.run([str(tmp_path / "c")], capture_output=True, text=True).stdout.strip() == "42"
    if shutil.which("cmake"):
        _cmake_consumer(tmp_path, prefix, env)
    assert _run(script, env, "--uninstall", "--prefix", str(prefix)).returncode == 0
    assert _files(prefix) == []


def _cmake_consumer(tmp_path: Path, prefix: Path, env: dict[str, str], fc: str = "gfortran", want: str = "") -> str:
    """Configure, build and run a CMake project finding demo in *prefix*; return what it printed, or the configure's
    output when it fails."""
    project = tmp_path / "cmake-consumer"
    project.mkdir(exist_ok=True)
    (project / "c.f90").write_text(_CONSUMER)
    (project / "CMakeLists.txt").write_text(
        f"cmake_minimum_required(VERSION 3.13)\nproject(c LANGUAGES Fortran)\nfind_package(demo {want} REQUIRED CONFIG)\n"
        "add_executable(c c.f90)\ntarget_link_libraries(c PRIVATE demo::demo)\n"
    )
    build = project / "build"
    shutil.rmtree(build, ignore_errors=True)
    configure = subprocess.run(
        ["cmake", "-S", project, "-B", build, f"-DCMAKE_PREFIX_PATH={prefix}", f"-DCMAKE_Fortran_COMPILER={fc}"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if configure.returncode != 0:
        return configure.stdout + configure.stderr
    built = subprocess.run(
        ["cmake", "--build", build, "--verbose"], env=env, capture_output=True, text=True, check=False
    )
    assert built.returncode == 0, built.stdout + built.stderr
    printed = subprocess.run([str(build / "c")], capture_output=True, text=True, check=True).stdout.strip()
    assert printed == "42"
    return built.stdout


def test_the_cmake_package_of_a_compiler(tmp_path):
    """The flags are given to a Fortran compile, the version comes from VERSION, another version or another compiler is
    refused, and of two installs the one of the project's compiler is found."""
    _need("gfortran", "make", "cmake")
    src = tmp_path / "src-version"
    shutil.copytree(FIXTURE, src)
    (src / "VERSION").write_text("v1.4.2\n")
    script = _render(tmp_path, cmake="true", fflags_gnu="-fno-range-check")
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    args = ("--source", str(src), "--build", "make", "--prefix", str(prefix), "--fc")
    other = _wrapper(tmp_path, "9.9.9")
    assert _run(script, env, *args, other).returncode == 0
    refused = _cmake_consumer(tmp_path, prefix, env)
    assert "for gnu-9.9.9 and not for GNU" in refused
    assert _run(script, env, *args, "gfortran").returncode == 0
    assert "-fno-range-check" in _cmake_consumer(tmp_path, prefix, env, want="1.4")
    assert "version: 1.4.2" in _cmake_consumer(tmp_path, prefix, env, want="1.5").replace("\n", " ")


def _slow(tmp_path: Path, env: dict[str, str], tool: str, when: str = "*") -> None:
    """*tool*, first on PATH, still writing 0.3 s after its real output when its arguments match *when*: a reader that
    closed the pipe at its first match kills it, and under pipefail the pipeline fails though the match was found."""
    path = tmp_path / "slow" / tool
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        f'#!/bin/bash\n{shutil.which(tool)} "$@"; status=$?\n'
        f'case "$*" in {when}) sleep 0.3; echo ;; esac\nexit $status\n',
        encoding="utf-8",
    )
    path.chmod(0o755)
    env["PATH"] = f"{path.parent}{os.pathsep}{env['PATH']}"


def test_the_mode_is_found_while_fobis_still_lists_the_others(tmp_path):
    """HDFor v0.1.0 in a container: this check failed 16 times in 160, with 'the fobos has no mode static-gnu'."""
    _need("gfortran", "fobis")
    env = _real_env(tmp_path)
    _slow(tmp_path, env, "fobis", "*--lmodes*")
    args = ("--source", str(FIXTURE), "--build", "fobis", "--prefix", str(tmp_path / "prefix"), "--fc", "gfortran")
    out = _run(_render(tmp_path), env, *args)
    assert out.returncode == 0, out.stderr
    out = _run(_render(tmp_path, mode_gnu="absent"), env, *args)  # a mode that is not there is still an error
    assert out.returncode == 1 and "the fobos has no mode absent" in out.stderr


@pytest.mark.parametrize("slow", [False, True])
def test_a_cmake_package_of_the_project_is_kept(tmp_path, slow):
    """cmake = true with a CMake build installing its own package: that one stays, none is written."""
    _need("gfortran", "cmake")
    src = tmp_path / "src-own"
    shutil.copytree(FIXTURE, src)
    with (src / "CMakeLists.txt").open("a") as lists:
        lists.write(
            "install(TARGETS demo EXPORT demo ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR})\n"
            "install(EXPORT demo FILE demoConfig.cmake NAMESPACE demo:: DESTINATION ${CMAKE_INSTALL_LIBDIR}/cmake)\n"
        )
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    if slow:
        _slow(tmp_path, env, "tr")
    out = _run(
        _render(tmp_path, cmake="true"),
        env,
        *("--source", str(src), "--build", "cmake", "--prefix", str(prefix), "--fc", "gfortran"),
    )
    assert out.returncode == 0, out.stderr
    assert [p.name for p in prefix.rglob("*onfig.cmake")] == ["demoConfig.cmake"]


def test_requires_reaches_pkg_config_and_cmake(tmp_path):
    """requires: the .pc Requires line, so pkg-config gives the flags of the package the library needs, and the CMake
    package links it; a missing package is said at the install and by the consumer's configure."""
    _need("gfortran", "gcc", "pkg-config", "make", "cmake")
    dep = tmp_path / "dep"
    (dep / "lib" / "pkgconfig").mkdir(parents=True)
    (dep / "x.c").write_text("int extra_answer(void) { return 7; }\n")
    subprocess.run("gcc -c x.c && ar rcs lib/libextra.a x.o", shell=True, check=True, cwd=dep)
    (dep / "lib/pkgconfig/extra.pc").write_text(
        f"Name: extra\nDescription: d\nVersion: 1.14\nLibs: -L{dep}/lib -lextra\nCflags: -DEXTRA\n"
    )
    src = _native_project(tmp_path)
    script = _render(tmp_path, requires="extra >= 1.2", cmake="true")
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    args = ("--source", str(src), "--build", "make", "--prefix", str(prefix), "--fc", "gfortran")
    out = _run(script, env, *args)
    assert out.returncode == 0 and "needs the pkg-config packages extra >= 1.2" in out.stderr, out.stderr
    assert "demo needs the pkg-config packages: extra>=1.2" in _cmake_consumer(tmp_path, prefix, env)
    env["PKG_CONFIG_PATH"] = str(dep / "lib/pkgconfig")
    out = _run(script, env, *args)
    assert out.returncode == 0 and "needs the pkg-config" not in out.stderr, out.stderr
    path = f"{prefix}/lib/pkgconfig{os.pathsep}{dep}/lib/pkgconfig"
    flags = subprocess.run(
        ["pkg-config", "--cflags", "--libs", "demo"],
        env={**env, "PKG_CONFIG_PATH": path},
        capture_output=True,
        text=True,
    ).stdout.split()
    assert flags.index("-ldemo") < flags.index("-lextra") and "-DEXTRA" in flags
    _cmake_consumer(tmp_path, prefix, env)


def test_mistaken_patterns_are_errors(tmp_path):
    """libs matching nothing at all, a share pattern matching nothing, two data files of one name, a file named as the
    manifest: the install stops, the prefix untouched."""
    _need("gfortran", "make")
    src = tmp_path / "src-patterns"
    shutil.copytree(FIXTURE, src)
    for name in ("a", "b"):
        (src / name).mkdir()
        (src / name / "LICENSE").write_text(name)
    (src / "manifest").write_text("x")
    env = _real_env(tmp_path)
    prefix = tmp_path / "prefix"
    args = ("--source", str(src), "--build", "make", "--prefix", str(prefix), "--fc", "gfortran")
    for keys, message in (
        ({"libs": "lib/none.a lib/no*.a"}, "libs: lib/none.a lib/no*.a matches no file"),
        ({"share": "themes"}, "share: themes matches no file"),
        ({"share": "*/LICENSE"}, "another file is installed as"),
        ({"share": "manifest"}, "another file is installed as"),
    ):
        out = _run(_render(tmp_path, **keys), env, *args)
        assert out.returncode == 1 and message in out.stderr, out.stderr
        assert _files(prefix) == []


def test_the_platform_varset_reaches_the_fobis_build(tmp_path):
    """The varset of the system is selected for the fobis build; a system the project does not describe is refused."""
    env = _stub_env(tmp_path, ("fobis",))
    (tmp_path / "bin" / "fobis").write_text('#!/bin/sh\necho "$0 $*" >> "$STUB_LOG"\necho static-gnu\n')
    tree = str(_tree(tmp_path, ("fobos",)))
    prefix = str(tmp_path / "prefix")
    _run(
        _render(tmp_path, varset_linux="gcc,linux", varset_macos="gcc,linux"), env, "--source", tree, "--prefix", prefix
    )
    assert "build --mode static-gnu --varset gcc,linux --fc gfortran" in (tmp_path / "stub.log").read_text()
    refused = _run(_render(tmp_path, link_linux="?", link_macos="?"), env, "--source", tree, "--prefix", prefix)
    assert refused.returncode == 1 and "does not say what to link on this system" in refused.stderr


# -- found by the review of the staged install ------------------------------------------------------------------------------


def test_what_a_build_writes_of_the_staging_tree_is_relocated(tmp_path):
    """A makefile's absolute symbolic link, its script and its .pc name the prefix, not the staging tree, also when TMPDIR
    ends in / (macOS): the link dangled and the script kept a directory that no longer exists."""
    _need("gfortran", "make")
    src = tmp_path / "src-abs"
    shutil.copytree(FIXTURE, src)
    makefile = src / "makefile"
    makefile.write_text(
        makefile.read_text().split("\ninstall:")[0]
        + "\ninstall: all\n\tmkdir -p $(PREFIX)/lib/pkgconfig $(PREFIX)/include $(PREFIX)/bin\n"
        "\tcp libdemo.a $(PREFIX)/lib/libdemo-1.a\n\tln -sf $(PREFIX)/lib/libdemo-1.a $(PREFIX)/lib/libdemo.a\n"
        "\tcp demo.mod $(PREFIX)/include/\n\techo 'echo $(PREFIX)/include' > $(PREFIX)/bin/demo-config\n"
        "\techo 'prefix=$(abspath $(PREFIX))' > $(PREFIX)/lib/pkgconfig/demo.pc\n"
    )
    prefix = tmp_path / "prefix"
    env = {**_real_env(tmp_path), "TMPDIR": f"{tmp_path}/"}
    out = _run(
        _render(tmp_path),
        env,
        *("--source", str(src), "--build", "make", "--prefix", str(prefix), "--fc", "gfortran"),
    )
    assert out.returncode == 0, out.stderr
    assert os.readlink(prefix / "lib" / "libdemo.a") == str(prefix / "lib" / "libdemo-1.a")
    assert (prefix / "bin" / "demo-config").read_text() == f"echo {prefix}/include\n"
    assert (prefix / "lib/pkgconfig/demo.pc").read_text() == f"prefix={prefix}\n"
    assert _run(_render(tmp_path), env, "--uninstall", "--prefix", str(prefix)).returncode == 0
    assert list(prefix.rglob("*")) == []


def test_replacing_an_install_of_the_first_installers(tmp_path):
    """Their manifest may list what another program wrote in the prefix meanwhile: installing again must not delete it."""
    _need("gfortran", "make")
    script = _render(tmp_path)
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    args = ("--source", str(FIXTURE), "--build", "make", "--prefix", str(prefix), "--fc", "gfortran")
    assert _run(script, env, *args).returncode == 0
    (manifest,) = (prefix / "share" / "demo").glob("*/manifest")
    (prefix / "share" / "other").mkdir()
    (prefix / "share" / "other" / "db").write_text("a month of data")
    (prefix / "lib" / "demo").mkdir()
    (prefix / "lib" / "demo" / "old.a").write_text("of the previous version")
    manifest.write_text("\n".join([*manifest.read_text().splitlines()[1:], "share/other/db", "lib/demo/old.a", ""]))
    assert _run(script, env, *args).returncode == 0
    assert (prefix / "share" / "other" / "db").is_file() and not (prefix / "lib" / "demo" / "old.a").exists()
    assert _run(script, env, "--uninstall", "--prefix", str(prefix)).returncode == 0
    assert _files(prefix) == ["share/other/db"]


def test_removing_another_compiler_keeps_the_current_pc(tmp_path):
    """<name>.pc is the last install's: removing another compiler's install does not change it."""
    _need("gfortran", "make")
    script = _render(tmp_path)
    prefix = tmp_path / "prefix"
    env = _real_env(tmp_path)
    compilers = {v: _wrapper(tmp_path, v) for v in ("13.0.0", "11.0.0", "12.0.0")}
    for fc in compilers.values():
        out = _run(script, env, "--source", str(FIXTURE), "--build", "make", "--prefix", str(prefix), "--fc", fc)
        assert out.returncode == 0, out.stderr
    current = prefix / "lib/pkgconfig/demo.pc"
    assert "other 12.0.0" in current.read_text()
    _run(script, env, "--uninstall", "--prefix", str(prefix), "--fc", compilers["11.0.0"])
    assert "other 12.0.0" in current.read_text()
    _run(script, env, "--uninstall", "--prefix", str(prefix), "--fc", compilers["12.0.0"])
    assert "other 13.0.0" in current.read_text()


def test_links_among_the_libraries_and_repeated_link_words(tmp_path):
    """A library that is a link to a file outside them is copied (the link dangled); a link to another of them stays a link;
    a repeated word of link that is no library stays (-Xlinker)."""
    _need("gfortran", "make")
    src = tmp_path / "src-links"
    shutil.copytree(FIXTURE, src)
    (src / "lib").mkdir()
    (src / "built").mkdir()
    (src / "built" / "libx.a").write_text("x")
    (src / "lib" / "libx.a").symlink_to("../built/libx.a")
    (src / "lib" / "liby.so.1").write_text("y")
    (src / "lib" / "liby.so").symlink_to("liby.so.1")
    (src / "data").mkdir()
    (src / "data" / "theme").symlink_to("../built/libx.a")
    prefix = tmp_path / "prefix"
    script = _render(tmp_path, libs="lib/lib*", link_linux="-ly -Xlinker -rpath -Xlinker /opt/x", share="data")
    out = _run(
        script,
        _real_env(tmp_path),
        *("--source", str(src), "--build", "make", "--prefix", str(prefix), "--fc", "gfortran"),
    )
    assert out.returncode == 0, out.stderr
    (libdir,) = (prefix / "lib" / "demo").iterdir()
    assert not (libdir / "libx.a").is_symlink() and (libdir / "libx.a").read_text() == "x"
    assert os.readlink(libdir / "liby.so") == "liby.so.1"
    (theme,) = prefix.rglob("theme")
    assert not theme.is_symlink() and theme.read_text() == "x"
    assert "-Xlinker -rpath -Xlinker /opt/x" in (prefix / "lib/pkgconfig/demo.pc").read_text()


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root writes everywhere")
def test_a_prefix_that_cannot_be_written(tmp_path):
    """Only the directories the install writes must be writable; one that is not stops before the previous install is
    removed."""
    _need("gfortran", "make")
    prefix = tmp_path / "prefix"
    for name in ("lib", "include", "share"):
        (prefix / name).mkdir(parents=True)
    script = _render(tmp_path)
    args = ("--source", str(FIXTURE), "--build", "make", "--prefix", str(prefix), "--fc", "gfortran")
    prefix.chmod(0o555)
    try:
        assert _run(script, _real_env(tmp_path), *args).returncode == 0
        files = _files(prefix)
        (prefix / "include").chmod(0o555)
        out = _run(script, _real_env(tmp_path), *args)
        assert out.returncode == 1 and "cannot write in" in out.stderr and _files(prefix) == files
    finally:
        prefix.chmod(0o755)
        (prefix / "include").chmod(0o755)
