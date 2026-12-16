"""fpm packages are built by fpm, unless ``use=sources`` says to compile them with the project (issue #226): a fetched
fpm dependency (its own fpm dependency comes with it, a broken example or program does not stop its library, the
project builds no program of it), the module collision between what fpm brings and what the fobos fetches, ``pkg
install`` (library, then applications as a second step), and fpm missing."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from fobis.Fetcher import Fetcher
from fobis.fobis import run_fobis
from fobis.fpm import compiled_by_fobis
from fobis.registry import backends
from fobis.registry.toolchain import detect
from tests.registry_helpers import cli, isolate, remote

needs_fpm = pytest.mark.skipif(
    shutil.which("fpm") is None or shutil.which("gfortran") is None or shutil.which("git") is None,
    reason="fpm, gfortran and git",
)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)


KINDSX = {
    "fpm.toml": 'name = "kindsx"\nversion = "1.0.0"\n',
    "src/kindsx.f90": "module kindsx\nimplicit none\ninteger, parameter :: rk = kind(1.d0)\nend module kindsx\n",
}


def vecs_package(kindsx_url: str, app: str = "print *, 'vecs app'") -> dict[str, str]:
    """An fpm library using another fpm package, with a demo that does not compile and an application."""
    return {
        "fpm.toml": f'name = "vecs"\nversion = "0.3.0"\n\n[dependencies]\nkindsx = {{ git = "{kindsx_url}" }}\n',
        "src/vecs.f90": "module vecs\nuse kindsx, only : rk\nimplicit none\ncontains\n"
        "pure real(rk) function norm2d(x, y)\nreal(rk), intent(in) :: x, y\nnorm2d = sqrt(x*x + y*y)\n"
        "end function norm2d\nend module vecs\n",
        "example/demo.f90": "program demo\ndo i = 1, 3\nend do\nend program demo\n",  # implicit i: fpm refuses it
        "app/vecs_app.f90": f"program vecs_app\n{app}\nend program vecs_app\n",
    }


CONSUMER = "program main\nuse vecs\nprint '(F4.1)', norm2d(3.0_8, 4.0_8)\nend program main\n"


def project(tmp_path, deps: str):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.f90").write_text(CONSUMER)
    # no target: FoBiS builds every program it finds, so a dependency compiled as sources would bring its programs
    (root / "fobos").write_text(
        f"[modes]\nmodes = gnu\n\n[gnu]\ncompiler = gnu\nsrc = ./src/\nbuild_dir = ./build/\n\n[dependencies]\n{deps}"
    )
    return root


def fobis(*args, capsys):
    try:
        run_fobis(fake_args=list(args))
    except SystemExit as exc:
        return exc.code or 0, capsys.readouterr().out
    return 0, capsys.readouterr().out


@needs_fpm
def test_fpm_dependency_is_built_by_fpm(tmp_path, monkeypatch, capsys):
    kindsx = remote(tmp_path, "kindsx", KINDSX)
    vecs = remote(tmp_path, "vecs", vecs_package(kindsx), tags=("v0.3.0",))
    root = project(tmp_path, f"vecs = {vecs} :: semver=^0.3.0\n")
    monkeypatch.chdir(root)
    code, out = fobis("fetch", capsys=capsys)
    assert code == 0, out
    assert "Building vecs with fpm" in out
    prefix = root / ".fobis_deps" / ".prefix" / "vecs"
    # its own fpm dependency came with it (in its archive and its module files); fpm never saw the broken demo
    assert sorted(os.listdir(prefix / "include")) == ["kindsx.mod", "vecs.mod"]
    archive = subprocess.run(["ar", "t", str(prefix / "lib" / "libvecs.a")], capture_output=True, text=True).stdout
    assert "kindsx" in archive
    code, out = fobis("build", capsys=capsys)
    assert code == 0, out
    build = root / "build"
    programs = sorted(f.name for f in build.iterdir() if f.is_file() and os.access(f, os.X_OK))
    assert programs == ["main"]  # neither the dependency's demo nor its application
    run = subprocess.run([str(root / "build" / "main")], capture_output=True, text=True)
    assert run.stdout.strip() == "5.0"


@needs_fpm
def test_a_module_brought_by_fpm_and_by_the_fobos_collides(tmp_path, monkeypatch, capsys):
    kindsx = remote(tmp_path, "kindsx", KINDSX)
    vecs = remote(tmp_path, "vecs", vecs_package(kindsx), tags=("v0.3.0",))
    root = project(tmp_path, f"vecs = {vecs}\nkindsx = {kindsx}\n")
    monkeypatch.chdir(root)
    code, out = fobis("fetch", capsys=capsys)
    assert code == 1
    assert "module kindsx is defined by" in out and "vecs" in out


@needs_fpm
def test_pkg_install_builds_the_library_then_the_applications(tmp_path):
    kindsx = remote(tmp_path, "kindsx", KINDSX)
    vecs = remote(tmp_path, "vecs", vecs_package(kindsx), tags=("v0.3.0",))
    code, out = cli("pkg", "install", vecs, "--no-shims")
    assert code == 0, out
    prefix = next((tmp_path / "pkgs").glob("*/vecs/0.3.0"))
    assert (prefix / "lib" / "libvecs.a").is_file()
    assert os.listdir(prefix / "bin") == ["vecs_app"]  # the application, never the demo


@needs_fpm
def test_an_application_that_does_not_compile_leaves_the_library_installed(tmp_path):
    kindsx = remote(tmp_path, "kindsx", KINDSX)
    vecs = remote(tmp_path, "vecs", vecs_package(kindsx, app="call missing()"), tags=("v0.3.0",))
    code, out = cli("pkg", "install", vecs, "--no-shims")
    assert code == 0, out
    assert "warning: the applications of vecs were not installed" in out
    prefix = next((tmp_path / "pkgs").glob("*/vecs/0.3.0"))
    assert (prefix / "lib" / "libvecs.a").is_file() and not (prefix / "bin").exists()


def test_fpm_missing_is_an_error(tmp_path, monkeypatch):
    which = shutil.which
    monkeypatch.setattr(backends.shutil, "which", lambda name, *a, **k: None if name == "fpm" else which(name, *a, **k))
    src = tmp_path / "vecs"
    (src / "src").mkdir(parents=True)
    (src / "fpm.toml").write_text('name = "vecs"\n')
    with pytest.raises(backends.BackendError, match="fpm package and fpm is not on PATH"):
        backends.install_fpm(str(src), detect("gnu"), str(tmp_path / "prefix"))


def shapes_package() -> dict[str, str]:
    """An fpm library with no dependency, its sources in a directory of its own, and an application and a test."""
    return {
        "fpm.toml": 'name = "shapes"\nversion = "0.1.0"\n\n[library]\nsource-dir = "lib"\n',
        "lib/vecs.f90": "module vecs\nimplicit none\ncontains\npure real(8) function norm2d(x, y)\n"
        "real(8), intent(in) :: x, y\nnorm2d = sqrt(x*x + y*y)\nend function norm2d\nend module vecs\n",
        "lib/unused.f90": "module unused\nend module unused\n",
        "app/shapes_app.f90": "program shapes_app\nprint *, 'app'\nend program shapes_app\n",
        "test/check.f90": "program check\nuse vecs\nprint *, norm2d(0.d0, 0.d0)\nend program check\n",
    }


@needs_fpm
def test_use_sources_overrules_fpm(tmp_path, monkeypatch, capsys):
    shapes = remote(tmp_path, "shapes", shapes_package())
    root = project(tmp_path, f"shapes = {shapes} :: use=sources\n")
    monkeypatch.chdir(root)
    code, out = fobis("fetch", capsys=capsys)
    assert code == 0, out
    assert "with fpm" not in out
    assert not (root / ".fobis_deps" / ".prefix" / "shapes").exists()
    config = (root / ".fobis_deps" / ".deps_config.ini").read_text()
    assert "src = .fobis_deps/shapes" in config and "prefix" not in config
    code, out = fobis("build", capsys=capsys)
    assert code == 0, out
    build = root / "build"
    programs = sorted(f.name for f in build.iterdir() if f.is_file() and os.access(f, os.X_OK))
    assert programs == ["main"]  # its library only, neither the application nor the test
    assert (build / "mod" / "vecs.mod").is_file()  # compiled by the mode's compiler, in the mode's directory
    assert subprocess.run([str(build / "main")], capture_output=True, text=True).stdout.strip() == "5.0"


@needs_fpm
def test_without_use_fpm_still_builds_the_package(tmp_path, monkeypatch, capsys):
    shapes = remote(tmp_path, "shapes", shapes_package())
    root = project(tmp_path, f"shapes = {shapes}\n")
    monkeypatch.chdir(root)
    code, out = fobis("fetch", capsys=capsys)
    assert code == 0, out
    assert "Building shapes with fpm" in out
    config = (root / ".fobis_deps" / ".deps_config.ini").read_text()
    assert "prefix = .fobis_deps/.prefix/shapes=.fobis_deps/shapes" in config and "src =" not in config


@needs_fpm
def test_use_sources_written_after_a_fetch(tmp_path, monkeypatch, capsys):
    """What fpm built before the option was written is not left behind, and removing the option brings fpm back."""
    shapes = remote(tmp_path, "shapes", shapes_package())
    root = project(tmp_path, f"shapes = {shapes}\n")
    monkeypatch.chdir(root)
    fobos, prefix = root / "fobos", root / ".fobis_deps" / ".prefix" / "shapes"
    assert fobis("fetch", capsys=capsys)[0] == 0 and prefix.is_dir()
    text = fobos.read_text()
    fobos.write_text(text.replace(shapes, f"{shapes} :: use=sources"))
    assert fobis("fetch", capsys=capsys)[0] == 0 and not prefix.exists()
    fobos.write_text(text)
    assert fobis("fetch", capsys=capsys)[0] == 0 and prefix.is_dir()


@needs_fpm
def test_use_sources_asks_for_the_dependencies_of_the_package(tmp_path, monkeypatch, capsys):
    kindsx = remote(tmp_path, "kindsx", KINDSX)
    vecs = remote(tmp_path, "vecs", vecs_package(kindsx))
    root = project(tmp_path, f"vecs = {vecs} :: use=sources\n")
    monkeypatch.chdir(root)
    code, out = fobis("fetch", capsys=capsys)
    assert code == 1
    assert f"add to your [dependencies] kindsx ({kindsx})" in out
    for line in (f"kindsx = {kindsx} :: use=sources\n", f"another_name = {kindsx} :: use=sources\n"):
        (root / "fobos").write_text((root / "fobos").read_text().split("[dependencies]")[0] + "[dependencies]\n")
        with open(root / "fobos", "a") as handle:
            handle.write(f"vecs = {vecs} :: use=sources\n{line}")
        code, out = fobis("fetch", capsys=capsys)
        assert code == 0, out
        code, out = fobis("build", capsys=capsys)
        assert code == 0, out
        shutil.rmtree(root / "build")


def test_a_recipe_wins_over_use_sources(tmp_path):
    (tmp_path / "fpm.toml").write_text('name = "shapes"\n')
    spec = {"url": "file:///shapes", "use": "sources"}
    assert Fetcher.is_compiled_fpm_package(spec, str(tmp_path))
    assert not Fetcher.is_compiled_fpm_package(spec | {"recipe": "shapes.recipe"}, str(tmp_path))
    assert not Fetcher.is_compiled_fpm_package({"url": "file:///shapes"}, str(tmp_path))
    assert not Fetcher.is_compiled_fpm_package({"path": "shapes", "use": "sources"}, str(tmp_path))
    (tmp_path / "fobos").write_text("")
    assert not Fetcher.is_compiled_fpm_package(spec, str(tmp_path))


def test_what_is_lost_without_fpm(tmp_path):
    (tmp_path / "include").mkdir()
    manifest = {
        "version": "1.2.0",
        "dependencies": {
            "openmp": "*", "hdf5": "*", "stdlib": "*", "near": {"path": "near"},
            "far": {"git": "https://GitHub.com/a/far.git"}, "known": {"git": "https://github.com/a/known"},
        },
        "dev-dependencies": {"test-drive": {"git": "https://github.com/fortran-lang/test-drive"}},
        "preprocess": {"cpp": {"macros": ["FAST", "V={version}"]}},
        "build": {"link": "z"},
    }  # fmt: skip
    missing, notes = compiled_by_fobis(manifest, str(tmp_path), {"known"})
    assert [m.split(" ")[0] for m in missing] == ["far", "near", "stdlib"]
    text = "\n".join(notes)
    assert "openmp = True" in text and "hdf5" in text and "-DFAST -DV=1.2.0" in text and "links z" in text
    assert str(tmp_path / "include") in text and len(notes) == 5
    missing, _ = compiled_by_fobis(manifest, str(tmp_path), {"https://github.com/a/far", "stdlib", "known"}, True)
    assert missing == []
    assert compiled_by_fobis({"name": "plain"}, str(tmp_path / "include"), set()) == ([], [])
