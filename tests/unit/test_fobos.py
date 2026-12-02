"""Unit tests for fobis.Fobos — uses tmp_path, no compiler needed."""

import argparse

import pytest

from fobis.Fobos import Fobos


def _ns(fobos_path, mode=None, fobos_case_insensitive=False):
    """Build a minimal cliargs namespace for Fobos construction."""
    return argparse.Namespace(
        fobos=str(fobos_path),
        fobos_case_insensitive=fobos_case_insensitive,
        mode=mode,
    )


def _write_fobos(tmp_path, content):
    """Write fobos INI content and return the file path."""
    p = tmp_path / "fobos"
    p.write_text(content, encoding="utf-8")
    return p


# ---------------------------------------------------------------------------
# Basic construction
# ---------------------------------------------------------------------------


def test_fobos_none_when_file_missing(tmp_path):
    """Fobos.fobos stays None when the file does not exist."""
    ns = _ns(tmp_path / "nonexistent.fobos")
    fobos = Fobos(cliargs=ns)
    assert fobos.fobos is None


def test_fobos_loaded_when_file_exists(tmp_path):
    """Fobos.fobos is set when the file exists."""
    _write_fobos(tmp_path, "[default]\ncompiler = gnu\n")
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    assert fobos.fobos is not None


# ---------------------------------------------------------------------------
# Mode selection
# ---------------------------------------------------------------------------


def test_default_section_used_when_no_modes(tmp_path):
    """[default] section is selected when no [modes] section is present."""
    _write_fobos(tmp_path, "[default]\ncompiler = intel\n")
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    assert fobos.mode == "default"


def test_first_mode_selected_automatically(tmp_path):
    """First mode listed in [modes] is auto-selected when mode=None."""
    content = "[modes]\nmodes = gnu intel\n[gnu]\ncompiler = gnu\n[intel]\ncompiler = intel\n"
    _write_fobos(tmp_path, content)
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    assert fobos.mode == "gnu"


def test_explicit_mode_selection(tmp_path):
    """Explicitly named mode is selected when mode= is set."""
    content = "[modes]\nmodes = gnu intel\n[gnu]\ncompiler = gnu\n[intel]\ncompiler = intel\n"
    _write_fobos(tmp_path, content)
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos", mode="intel"))
    assert fobos.mode == "intel"


def test_invalid_mode_raises_system_exit(tmp_path):
    """Unknown mode name causes SystemExit."""
    content = "[modes]\nmodes = gnu\n[gnu]\ncompiler = gnu\n"
    _write_fobos(tmp_path, content)
    with pytest.raises(SystemExit):
        Fobos(cliargs=_ns(tmp_path / "fobos", mode="nonexistent"))


# ---------------------------------------------------------------------------
# Template inheritance
# ---------------------------------------------------------------------------


def test_template_option_inherited(tmp_path):
    """Options from a template section are applied to a mode that uses it."""
    content = "[modes]\nmodes = debug\n[base]\ncompiler = gnu\n[debug]\ntemplate = base\n"
    _write_fobos(tmp_path, content)
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos", mode="debug"))
    # The template's compiler option should be merged into debug
    assert fobos.fobos.get("debug", "compiler") == "gnu"


def test_mode_option_overrides_template(tmp_path):
    """Mode-specific option wins over the template value."""
    content = "[modes]\nmodes = debug\n[base]\ncompiler = gnu\n[debug]\ntemplate = base\ncompiler = intel\n"
    _write_fobos(tmp_path, content)
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos", mode="debug"))
    assert fobos.fobos.get("debug", "compiler") == "intel"


def test_circular_template_raises_system_exit(tmp_path):
    """Circular template reference causes SystemExit."""
    content = "[modes]\nmodes = a\n[a]\ntemplate = b\n[b]\ntemplate = a\n"
    _write_fobos(tmp_path, content)
    with pytest.raises(SystemExit):
        Fobos(cliargs=_ns(tmp_path / "fobos", mode="a"))


def test_missing_template_raises_system_exit(tmp_path):
    """Reference to a non-existent template causes SystemExit."""
    content = "[modes]\nmodes = a\n[a]\ntemplate = ghost\n"
    _write_fobos(tmp_path, content)
    with pytest.raises(SystemExit):
        Fobos(cliargs=_ns(tmp_path / "fobos", mode="a"))


# ---------------------------------------------------------------------------
# Local variable substitution
# ---------------------------------------------------------------------------


def test_local_variable_substituted(tmp_path):
    """$var references in option values are substituted with their definitions."""
    content = "[default]\n$mydir = /some/path\nbuild_dir = $mydir/build\n"
    _write_fobos(tmp_path, content)
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    assert fobos.fobos.get("default", "build_dir") == "/some/path/build"


# ---------------------------------------------------------------------------
# get() method
# ---------------------------------------------------------------------------


def test_get_returns_option_value(tmp_path):
    """get() returns the value for an existing option."""
    _write_fobos(tmp_path, "[default]\ncompiler = gnu\n")
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    value = fobos.get(option="compiler", toprint=False)
    assert value == "gnu"


def test_get_returns_empty_for_missing_option(tmp_path):
    """get() returns '' for an option not in the fobos file."""
    _write_fobos(tmp_path, "[default]\ncompiler = gnu\n")
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    value = fobos.get(option="nonexistent_option", toprint=False)
    assert value == ""


def test_get_returns_empty_when_no_fobos(tmp_path):
    """get() returns '' gracefully when no fobos file is loaded."""
    fobos = Fobos(cliargs=_ns(tmp_path / "nonexistent"))
    value = fobos.get(option="compiler", toprint=False)
    assert value == ""


# ---------------------------------------------------------------------------
# [project] section
# ---------------------------------------------------------------------------


def test_get_project_info_full(tmp_path):
    """get_project_info() parses all fields from [project]."""
    content = (
        "[default]\n[project]\nname = MyProject\nversion = 1.2.3\nauthors = Alice\n    Bob\nsummary = A test project\n"
    )
    _write_fobos(tmp_path, content)
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    info = fobos.get_project_info()
    assert info["name"] == "MyProject"
    assert info["version"] == "1.2.3"
    assert "Alice" in info["authors"]
    assert "Bob" in info["authors"]
    assert info["summary"] == "A test project"


def test_get_project_info_empty_when_no_section(tmp_path):
    """get_project_info() returns defaults when [project] is absent."""
    _write_fobos(tmp_path, "[default]\ncompiler = gnu\n")
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    info = fobos.get_project_info()
    assert info["name"] == ""
    assert info["authors"] == []
    assert info["version"] == ""


def test_get_scaffold_config_apt_packages(tmp_path):
    """get_scaffold_config() parses apt_packages from [scaffold]."""
    _write_fobos(tmp_path, "[default]\ncompiler = gnu\n[scaffold]\napt_packages = libopenmpi-dev openmpi-bin\n")
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    cfg = fobos.get_scaffold_config()
    assert cfg["apt_packages"] == "libopenmpi-dev openmpi-bin"


def test_get_scaffold_config_toolchain_image(tmp_path):
    """get_scaffold_config() parses toolchain_image from [scaffold]."""
    _write_fobos(
        tmp_path, "[default]\ncompiler = gnu\n[scaffold]\ntoolchain_image = ghcr.io/o/fortran-toolchains:gnu-16.2\n"
    )
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    cfg = fobos.get_scaffold_config()
    assert cfg["toolchain_image"] == "ghcr.io/o/fortran-toolchains:gnu-16.2"


def test_get_scaffold_config_empty_when_no_section(tmp_path):
    """get_scaffold_config() returns defaults when [scaffold] is absent."""
    _write_fobos(tmp_path, "[default]\ncompiler = gnu\n")
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    cfg = fobos.get_scaffold_config()
    assert cfg["apt_packages"] == ""
    assert cfg["toolchain_image"] == ""


# ---------------------------------------------------------------------------
# Case insensitivity flag
# ---------------------------------------------------------------------------


def test_case_insensitive_option(tmp_path):
    """With fobos_case_insensitive=True options are lowercased by configparser."""
    _write_fobos(tmp_path, "[default]\nCompiler = gnu\n")
    ns = _ns(tmp_path / "fobos", fobos_case_insensitive=True)
    fobos = Fobos(cliargs=ns)
    # configparser default behaviour lowercases keys
    assert fobos.fobos.has_option("default", "compiler")


# ---------------------------------------------------------------------------
# [scaffold] keys of the reusable-workflow callers (GH #211 step 2)
# ---------------------------------------------------------------------------


def _scaffold(tmp_path, body):
    _write_fobos(tmp_path, "[default]\ncompiler = gnu\n[scaffold]\n" + body)
    return Fobos(cliargs=_ns(tmp_path / "fobos")).get_scaffold_config()


def test_get_scaffold_config_defaults(tmp_path):
    _write_fobos(tmp_path, "[default]\ncompiler = gnu\n")
    cfg = Fobos(cliargs=_ns(tmp_path / "fobos")).get_scaffold_config()
    assert cfg["toolchain"] == "linux-gnu"
    assert cfg["matrix_script"] == "scripts/ci/matrix.sh"
    assert cfg["matrix_display"] == "false"
    for key in ("toolchain_packages", "apt_packages", "docs_examples", "doctests_sync", "fpm", "matrix"):
        assert cfg[key] == "", key
    assert cfg["deprecated"] == [] and cfg["skip"] == []


def test_get_scaffold_config_every_key(tmp_path):
    cfg = _scaffold(
        tmp_path,
        "toolchain = linux-oneapi\ntoolchain_packages = libx11-dev\n  libwayland-dev\napt_packages = zlib1g-dev\n"
        "docs_examples = docs/examples docs/public/figures\ndoctests_sync = src/tests\nfpm = true\n"
        "matrix = linux-gnu macos-gnu windows-gnu\nmatrix_script = scripts/ci/platforms.sh\nmatrix_display = True\n"
        "matrix_brew_packages = sdl3\nmatrix_msys2_packages = sdl3 mesa\n",
    )
    assert cfg["toolchain"] == "linux-oneapi"
    assert cfg["toolchain_packages"] == "libx11-dev libwayland-dev"  # a continued value is one word list
    assert cfg["apt_packages"] == "zlib1g-dev"
    assert cfg["docs_examples"] == "docs/examples docs/public/figures"
    assert cfg["doctests_sync"] == "src/tests" and cfg["fpm"] == "true"
    assert cfg["matrix"] == "linux-gnu macos-gnu windows-gnu"
    assert cfg["matrix_script"] == "scripts/ci/platforms.sh" and cfg["matrix_display"] == "true"
    assert cfg["matrix_brew_packages"] == "sdl3" and cfg["matrix_msys2_packages"] == "sdl3 mesa"
    assert cfg["deprecated"] == []


@pytest.mark.parametrize(
    "image, toolchain",
    [
        ("ghcr.io/szaghi/fortran-toolchains:gnu-16.2", "linux-gnu"),
        ("ghcr.io/szaghi/fortran-toolchains:nvhpc-26.9", "linux-nvhpc"),
        ("ghcr.io/szaghi/fortran-toolchains:oneapi-2026.2", "linux-oneapi"),
        ("ghcr.io/szaghi/fortran-toolchains:gnu-16.2-lite", "linux-gnu"),
        ("ghcr.io/szaghi/fortran-toolchains:gnu-16.2-20261113", "linux-gnu"),  # the date-pinned tags
        ("ghcr.io/szaghi/fortran-toolchains:nvhpc-26.9-lite-20261113", "linux-nvhpc"),
        ("ghcr.io/szaghi/fortran-toolchains:oneapi-2026.2@sha256:" + "0" * 64, "linux-oneapi"),  # a digest pin
    ],
)
def test_get_scaffold_config_toolchain_image_is_mapped_and_deprecated(tmp_path, image, toolchain):
    cfg = _scaffold(tmp_path, f"toolchain_image = {image}\n")
    assert cfg["toolchain"] == toolchain
    assert cfg["toolchain_image"] == image
    assert cfg["deprecated"] == [f"toolchain_image: use toolchain = {toolchain}"]


def test_get_scaffold_config_toolchain_wins_over_the_image(tmp_path):
    cfg = _scaffold(tmp_path, "toolchain = linux-nvhpc\ntoolchain_image = ghcr.io/x/y:gnu-16.2\n")
    assert cfg["toolchain"] == "linux-nvhpc"
    assert cfg["deprecated"] == ["toolchain_image: use toolchain = linux-nvhpc"]


@pytest.mark.parametrize(
    "body",
    [
        "toolchain_image = docker.io/library/gcc:latest\n",  # not a fortran-toolchains tag, no toolchain to fall back
        "toolchain_image = docker.io/library/gcc:gcc-14\n",  # a tag of the right shape, another image
        "toolchain_image = ghcr.io/szaghi/fortran-toolchains\n",  # no tag
        "toolchain = gnu-16.2\n",
        "toolchain = solaris-gnu\n",
        "matrix = linux-gnu macOS-gnu\n",
        "matrix_display = maybe\n",
    ],
)
def test_get_scaffold_config_declaration_errors_exit_2(tmp_path, body):
    errors = []
    _write_fobos(tmp_path, "[default]\ncompiler = gnu\n[scaffold]\n" + body)
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"), print_w=errors.append)
    with pytest.raises(SystemExit) as exc:
        fobos.get_scaffold_config()
    assert exc.value.code == 2
    assert errors and errors[0].startswith("Error: [scaffold]")


# -- [installer] (GH #217) -----------------------------------------------------


def test_get_installer_config_defaults(tmp_path):
    """Without [installer], the defaults: the plain installer."""
    _write_fobos(tmp_path, "[default]\ncompiler = gnu\n")
    cfg = Fobos(cliargs=_ns(tmp_path / "fobos")).get_installer_config()
    assert (
        cfg["mode_gnu"] == "static-gnu" and cfg["mode_intel"] == "static-intel" and cfg["mode_nvidia"] == "static-nvf"
    )
    assert cfg["pkgconfig"] == "true"
    assert (
        cfg["pre"]
        == cfg["check"]
        == cfg["apt"]
        == cfg["brew"]
        == cfg["make_lib"]
        == cfg["headers"]
        == cfg["repository"]
        == ""
    )


def test_get_installer_config_every_key(tmp_path):
    """Every [installer] key is read, whitespace folded, pkgconfig lower-cased."""
    _write_fobos(
        tmp_path,
        "[default]\ncompiler = gnu\n[rule-native]\nrule = true\n[rule-smoke]\nrule = true\n"
        "[installer]\nrepository = o/figure\nname = figure\nmode_gnu = figure-gnu\nmode_intel = figure-intel\n"
        "mode_nvidia = figure-nvf\npre = native\ncheck = smoke\napt = libx11-dev\n      libwayland-dev\n"
        "brew = sdl3\npkgconfig = False\nmake_lib = lib\nmake_mod = mod\nheaders = src/a.H\n   src/*.inc\n"
        "libs = lib/a.a\n  lib/b.a\nlink = m -pthread\nfflags_gnu = -fa\nfflags_intel = -fb\nfflags_nvidia = -Mc\n"
        "requires = hdf5 >= 1.14\nshare = themes\ncmake = True\n",
    )
    cfg = Fobos(cliargs=_ns(tmp_path / "fobos")).get_installer_config()
    assert cfg == {
        "repository": "o/figure",
        "name": "figure",
        "mode_gnu": "figure-gnu",
        "mode_intel": "figure-intel",
        "mode_nvidia": "figure-nvf",
        "pre": "native",
        "check": "smoke",
        "apt": "libx11-dev libwayland-dev",
        "brew": "sdl3",
        "pkgconfig": "false",
        "make_lib": "lib",
        "make_mod": "mod",
        "headers": "src/a.H src/*.inc",
        "libs": "lib/a.a lib/b.a",
        "link": "m -pthread",
        "fflags_gnu": "-fa",
        "fflags_intel": "-fb",
        "fflags_nvidia": "-Mc",
        "requires": "hdf5 >= 1.14",
        "share": "themes",
        "cmake": "true",
        **{f"link_{system}": "-lm -pthread" for system in ("linux", "macos", "windows")},
        **{f"varset_{system}": "" for system in ("linux", "macos", "windows")},
    }


@pytest.mark.parametrize(
    ("section", "message"),
    [
        ("[installer]\nmodes = x\n", "unknown key"),
        ("[installer]\npre = native\n", "no [rule-native]"),
        ("[installer]\ncheck = smoke\n", "no [rule-smoke]"),
        ("[installer]\npkgconfig = maybe\n", "true or false"),
    ],
)
def test_get_installer_config_errors(tmp_path, section, message):
    """An unknown key, a rule that does not exist, a bad pkgconfig: exit 2 with a message naming it."""
    _write_fobos(tmp_path, "[default]\ncompiler = gnu\n" + section)
    messages = []
    fobos = Fobos(cliargs=_ns(tmp_path / "fobos"))
    fobos.print_w = messages.append
    with pytest.raises(SystemExit) as exc:
        fobos.get_installer_config()
    assert exc.value.code == 2
    assert any(message in m for m in messages)
