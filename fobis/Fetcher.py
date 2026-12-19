#!/usr/bin/env python
"""
Fetcher.py, module definition of FoBiS.py Fetcher object.

This module handles fetching and building GitHub-hosted FoBiS.py dependencies.
"""

# Copyright (C) 2015  Stefano Zaghi
#
# This file is part of FoBiS.py.
#
# FoBiS.py is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# FoBiS.py is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with FoBiS.py. If not, see <http://www.gnu.org/licenses/>.
import configparser
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from typing import Any

from . import fobos_paths
from .utils import fobis_command, print_fake, syswork, tracked_mod_files


class Fetcher:
    """
    Fetcher handles fetching and building GitHub-hosted FoBiS.py dependencies.
    """

    DEPS_CONFIG_FILE = ".deps_config.ini"
    LOCK_FILE = "fobos.lock"
    BUNDLED = "bundled"  # the commit `fetch` returns for a bundled dependency (a copy without git)

    def __init__(
        self,
        deps_dir: str,
        print_n: Callable[..., None] | None = None,
        print_w: Callable[..., None] | None = None,
    ) -> None:
        """
        Parameters
        ----------
        deps_dir : str
          directory where dependencies are stored
        print_n : {None}
          function for printing normal messages
        print_w : {None}
          function for printing warning messages
        """
        self.deps_dir = deps_dir
        # the fobos's directory: the paths of the deps config are kept relative to it (issue #207), so a build run from
        # another directory (-f DIR/fobos) reads what the fetch wrote; '' = the current directory
        self.base_dir = ""
        self.print_n = print_n if print_n is not None else print_fake
        self.print_w = print_w if print_w is not None else print_fake
        self.failures: list[str] = []  # one line per dependency step that failed: fetch exits 1 when any did
        self.cloned: set[str] = set()  # cloned by this run (the transitive resolution clones before the fetch pass)

    DEP_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]*$")

    def dep_dir(self, name: str) -> str:
        """
        The directory of dependency *name* inside the deps directory. A name that is not a plain name (``..``, a
        path) raises ValueError: names also come from the fobos of dependencies (``transitive = true``), and a
        directory outside the deps directory would be deleted or checked out by the fetch.
        """
        if not self.DEP_NAME.match(name):
            raise ValueError(f"'{name}' is not a valid dependency name (letters, digits, '_', '.', '-', '+')")
        path = os.path.join(self.deps_dir, name)
        root = os.path.realpath(self.deps_dir)
        if os.path.dirname(os.path.realpath(path)) != root:
            raise ValueError(f"dependency '{name}' would live outside {self.deps_dir}")
        return path

    def parse_dep_spec(self, spec: str) -> dict[str, str]:
        """
        Parse a dependency spec string into a dict.

        Format: URL [:: branch=X] [:: tag=X] [:: rev=X] [:: mode=X]
                    [:: use=sources|fobos] [:: semver=^1.5] [:: dev] [:: mirror=URL[,URL]]
            or: path=DIR [:: mode=X] [:: use=sources|fobos] [:: dev]

        ``dev`` marks a test-only dependency: fetched like the others, used only by ``fobis test`` and doctests.
        ``path=DIR`` is a local directory (relative to the fobos file's directory, see ``resolve_path``), used as it
        is: nothing is cloned, so it takes no pin.

        Parameters
        ----------
        spec : str
          dependency specification string

        Returns
        -------
        dict
          parsed fields: 'url' (or 'path' for a local directory), and optionally 'branch', 'tag', 'rev', 'mode',
          'use', 'semver', 'dev'

        Raises
        ------
        ValueError
          If both ``semver`` and a pinning key (tag/branch/rev) are specified, more than one pinning key,
          or a path dependency has a pin.
        """
        parts = [p.strip() for p in spec.split("::")]
        result: dict[str, str]
        if parts[0].startswith("path="):
            result = {"path": parts[0].partition("=")[2].strip()}
            if not result["path"]:
                raise ValueError("Dependency spec error: 'path=' needs a directory.")
        else:
            result = {"url": self._resolve_url(parts[0].strip())}
            urls = [result["url"]] + [
                m for p in parts[1:] if p.startswith("mirror=") for m in p[7:].split(",") if m.strip()
            ]
            for url in urls:  # a URL is passed to git: never an option, never several words
                if url.strip().startswith("-") or any(c.isspace() for c in url.strip()):
                    raise ValueError(f"Dependency spec error: {url.strip()!r} is not a URL.")
        for part in parts[1:]:
            if "=" in part:
                key, _, value = part.partition("=")
                result[key.strip()] = value.strip()
            elif part.lower() == "dev":
                result["dev"] = "true"
        for key in ("tag", "branch", "rev"):  # passed to git: never an option, never several words
            value = result.get(key, "")
            if value.startswith("-") or any(c.isspace() for c in value):
                raise ValueError(f"Dependency spec error: {key}={value!r} is not a git reference.")
        # Validate semver exclusivity
        if "semver" in result:
            conflicts = [k for k in ("tag", "branch", "rev") if k in result]
            if conflicts:
                raise ValueError(
                    f"Dependency spec error: 'semver' cannot be combined with "
                    f"{', '.join(conflicts)}. Use one or the other."
                )
        pinned = [k for k in ("tag", "branch", "rev") if k in result]
        if len(pinned) > 1 and "path" not in result:  # one of them was silently used (tag, then branch, then rev)
            raise ValueError(f"Dependency spec error: give one of tag, branch or rev, not {' and '.join(pinned)}.")
        if "path" in result:
            pins = [k for k in ("tag", "branch", "rev", "semver") if k in result]
            if pins:
                raise ValueError(
                    f"Dependency spec error: the path dependency {result['path']} cannot take "
                    f"{', '.join(pins)}: its directory is used as it is."
                )
        return result

    def path_dependencies(self, fobos: Any) -> list[dict[str, Any]]:
        """
        Return the path dependencies of a fobos: ``{name, spec_path, path, use, mode, dev}`` each.

        ``path`` is the resolved directory (``resolve_path``), ``spec_path`` the declared one.

        Raises
        ------
        ValueError
          A dependency spec is wrong (see ``parse_dep_spec``).
        """
        found = []
        for name, spec in fobos.get_dependencies().items():
            if not spec.strip().startswith("path="):
                continue
            try:
                parsed = self.parse_dep_spec(spec)
            except ValueError as error:
                raise ValueError(
                    f"[dependencies] {name}: {str(error).removeprefix('Dependency spec error: ')}"
                ) from None
            found.append(
                {
                    "name": name,
                    "spec_path": parsed["path"],
                    "path": self.resolve_path(parsed["path"], getattr(fobos, "filename", "") or ""),
                    "use": parsed.get("use", "sources"),
                    "mode": parsed.get("mode", ""),
                    "dev": parsed.get("dev") == "true",
                }
            )
        return found

    @staticmethod
    def resolve_path(path: str, fobos_file: str) -> str:
        """
        Return the directory of a path dependency: *path* (``~`` expanded) relative to the directory of *fobos_file*.

        Relative to the current directory when the fobos path is, as the source paths of a build are.
        """
        return os.path.normpath(os.path.join(os.path.dirname(fobos_file or ""), os.path.expanduser(path)))

    @staticmethod
    def is_compiled_fpm_package(parsed: dict[str, str], dep_dir: str) -> bool:
        """
        Whether a fetched dependency is an fpm package that ``use=sources``, written in its spec, has compiled with the
        project (issue #226). Without the option fpm builds it; a ``recipe=`` of the spec, or a fobos, decides first.
        """
        return (
            "url" in parsed
            and parsed.get("use") == "sources"
            and not parsed.get("recipe")
            and os.path.isfile(os.path.join(dep_dir, "fpm.toml"))
            and not os.path.isfile(os.path.join(dep_dir, "fobos"))
        )

    @staticmethod
    def path_excludes(dep_dir: str) -> list[str]:
        """
        Return the directories of a path dependency that its source scan must skip.

        Its ``.git``, ``.fobis`` (shadow builds, scratch copies of the sources), its own fetched dependencies (the
        project declares what it needs, as for a cloned dependency: two copies of a module would clash) and the
        build directories of its fobos modes.
        """
        excluded = [os.path.join(dep_dir, name) for name in (".git", ".fobis")]
        deps_dir = ".fobis_deps"
        build_dirs: list[str] = []
        fobos_file = os.path.join(dep_dir, "fobos")
        if os.path.isfile(fobos_file):
            from .Fobos import read_config

            try:
                config = read_config(fobos_file, case_insensitive=True, strict=False)
            except configparser.Error:
                config = configparser.RawConfigParser()
            if config.has_option("dependencies", "deps_dir"):
                deps_dir = config.get("dependencies", "deps_dir").strip() or deps_dir
            for section in config.sections():
                if config.has_option(section, "build_dir"):
                    build_dirs.append(config.get(section, "build_dir").strip())
        excluded.append(os.path.join(dep_dir, deps_dir))
        for build_dir in build_dirs:  # a build_dir of ./ is the dependency itself; $variables are not resolved here
            if build_dir and "$" not in build_dir and os.path.normpath(build_dir) != ".":
                excluded.append(os.path.join(dep_dir, build_dir))
        return list(dict.fromkeys(os.path.normpath(e) for e in excluded))

    @staticmethod
    def path_state(dep_dir: str) -> dict[str, str]:
        """
        Return what the lock records of a path dependency.

        In a git checkout: ``commit`` (of the checkout holding the directory) and ``dirty`` (``true`` when a tracked
        file under the directory changed or an untracked source exists there). Elsewhere: ``sha256``, a digest of
        the directory's source files (names and contents).
        """
        from .verification.provenance import _is_source

        code, commit = syswork(["git", "-C", dep_dir, "rev-parse", "HEAD"])
        if code == 0:
            status = subprocess.run(
                [
                    "git",
                    "-C",
                    dep_dir,
                    "-c",
                    "core.quotepath=off",
                    "status",
                    "--porcelain",
                    "--untracked-files=all",
                    "--",
                    ".",
                ],
                capture_output=True,
                text=True,
            ).stdout.splitlines()
            dirty = any(line and (not line.startswith("??") or _is_source(line[3:])) for line in status)
            return {"commit": commit.strip(), "dirty": "true" if dirty else "false"}
        digest = hashlib.sha256()
        skipped = set(Fetcher.path_excludes(dep_dir))
        for root, dirs, files in os.walk(dep_dir):
            dirs[:] = sorted(d for d in dirs if os.path.normpath(os.path.join(root, d)) not in skipped)
            for name in sorted(files):
                path = os.path.join(root, name)
                if not _is_source(name):
                    continue
                with contextlib.suppress(OSError), open(path, "rb") as handle:
                    digest.update(os.path.relpath(path, dep_dir).encode() + b"\0" + handle.read() + b"\0")
        return {"sha256": digest.hexdigest()}

    def check_path_lock(self, name: str, state: dict[str, str], lock: dict[str, dict[str, str]]) -> bool:
        """
        Warn when a path dependency differs from its lock entry (it is expected to change: never an error).

        Returns
        -------
        bool
          True when it matches, or has no lock entry.
        """
        locked = lock.get(name, {})
        keys = [k for k in ("commit", "dirty", "sha256") if k in state or k in locked]
        if not locked or all(state.get(k, "") == locked.get(k, "") for k in keys):
            return True
        if "commit" in state:
            now = state["commit"][:12] + (" with uncommitted changes" if state.get("dirty") == "true" else "")
            then = locked.get("commit", "")[:12] + (
                " with uncommitted changes" if locked.get("dirty") == "true" else ""
            )
        else:
            now, then = "content " + state["sha256"][:12], "content " + locked.get("sha256", "")[:12]
        self.print_w(f"Warning: path dependency '{name}' is at {now}, fobos.lock recorded {then or 'nothing'}.")
        return False

    def list_remote_tags(self, url: str, mirrors: list[str] | tuple[str, ...] = ()) -> list[str]:
        """
        List all tags in a remote git repository without cloning.

        Parameters
        ----------
        url : str
          Remote repository URL.
        mirrors : list[str]
          URLs asked in order when *url* cannot be read (the clone falls back to them too).

        Returns
        -------
        list[str]
          Tag names (e.g. ``['v1.4.0', 'v1.5.3']``).
        """
        errors = []
        for candidate in [url, *mirrors]:
            result = syswork(["git", "ls-remote", "--tags", "--", candidate])
            if result[0] == 0:
                break
            errors.append(f"Error listing tags for {candidate}:\n{result[1]}")
        else:
            for error in errors:
                self.print_w(error)
            return []
        if candidate != url:
            self.print_n(f"Listing the tags of {url} from mirror {candidate}")
        tags: list[str] = []
        for line in result[1].splitlines():
            parts = line.strip().split()
            if len(parts) < 2:
                continue
            ref = parts[1]
            # Skip peeled tags (refs/tags/vX.Y.Z^{})
            if ref.endswith("^{}"):
                continue
            if ref.startswith("refs/tags/"):
                tags.append(ref[len("refs/tags/") :])
        return tags

    def resolve_semver(self, name: str, url: str, constraint: str, mirrors: list[str] | tuple[str, ...] = ()) -> str:
        """
        Resolve a semver constraint to a concrete tag.

        Parameters
        ----------
        name : str
        url : str
        constraint : str
          Semver constraint expression (e.g. ``'^1.5'``).

        Returns
        -------
        str
          Resolved tag name.

        Raises
        ------
        SystemExit
          If no tag satisfies the constraint.
        """
        import sys

        from .SemVer import resolve

        self.print_n(f"Resolving semver '{constraint}' for {name}...")
        tags = self.list_remote_tags(url, mirrors)
        resolved = resolve(tags, constraint)
        if resolved is None:
            self.print_w(
                f"Error: no tag satisfies '{constraint}' for '{name}'.\n"
                f"Available tags: {', '.join(tags[:20]) or '(none)'}"
            )
            sys.exit(1)
        self.print_n(f"Resolved {name} semver '{constraint}' → {resolved}")
        return resolved

    def fetch(
        self,
        name: str,
        url: str,
        branch: str | None = None,
        tag: str | None = None,
        rev: str | None = None,
        update: bool = False,
        frozen_commit: str | None = None,
        mirrors: list[str] | None = None,
        archive: str | None = None,
    ) -> tuple[str, str]:
        """
        Clone or update a dependency repo.

        Parameters
        ----------
        name : str
          dependency name (used as subdirectory name)
        url : str
          git repository URL
        branch : {None}
          branch to check out
        tag : {None}
          tag to check out
        rev : {None}
          revision/commit to check out
        update : {False}
          if True, run git fetch to update before checking out
        frozen_commit : {None}
          if set, check out this exact commit SHA (from lockfile)
        mirrors : {None}
          URLs cloned in order when the clone of *url* fails (a mirror needs no trust: the lock's tree hash is
          checked by the caller)
        archive : {None}
          ``swh``: when the source and the mirrors fail, fetch *tag* from Software Heritage (the commit returned is
          then ``swh:<directory id>``, the claimed git tree, checked against the lock by the caller)

        Returns
        -------
        tuple[str, str]
          ``(dep_dir, commit_sha)``; *commit_sha* is `BUNDLED` for a bundled dependency (a copy without git, as a
          release tarball ships it: no git command runs in it), ``""`` when it was not cloned
        """
        dep_dir = self.dep_dir(name)
        if not os.path.exists(self.deps_dir):
            os.makedirs(self.deps_dir)
        swh_marker = os.path.join(dep_dir, ".fobis-swh.json")
        if os.path.isfile(swh_marker) and not os.path.isdir(os.path.join(dep_dir, ".git")):
            with open(swh_marker, encoding="utf-8") as fh:
                recorded = json.load(fh)
            if recorded.get("tag") == tag and not update:
                self.print_n(f"Dependency {name} already fetched (from Software Heritage, {tag})")
                return dep_dir, "swh:" + recorded["directory"]
            shutil.rmtree(dep_dir)
        if os.path.isdir(dep_dir) and not os.path.exists(os.path.join(dep_dir, ".git")):
            return dep_dir, self._bundled(name, dep_dir, update)
        recent = name in self.cloned  # cloned moments ago by this run: no second report
        if not os.path.exists(dep_dir):
            self.cloned.add(name)
            self.print_n("Cloning " + name + " from " + url)
            result = syswork(["git", "clone", "--", url, dep_dir])
            tried = url
            for mirror in mirrors or []:
                if result[0] == 0:
                    break
                self.print_w("Error cloning " + name + " from " + tried + ":\n" + result[1])
                self.print_n("Cloning " + name + " from mirror " + mirror)
                tried = mirror
                result = syswork(["git", "clone", "--", mirror, dep_dir])
            if result[0] != 0 and archive == "swh" and tag:
                return self._fetch_from_swh(name, url, tag, dep_dir, result[1])
            if result[0] != 0:
                self.print_w("Error cloning " + name + ":\n" + result[1])
                self.failures.append(f"{name}: clone failed")
                return dep_dir, ""
            if tried != url:  # the source stays the authority: later updates and missing tags come from it first
                syswork(["git", "-C", dep_dir, "remote", "set-url", "origin", url])
        elif update:
            self.print_n("Updating " + name)
            result = syswork(["git", "-C", dep_dir, "fetch"])
            if result[0] != 0:
                self.print_w("Error fetching updates for " + name + ":\n" + result[1])
                self.failures.append(f"{name}: update failed")
        elif not recent:
            self.print_n("Dependency " + name + " already fetched (use --update to refresh)")

        # Frozen mode: check out the pinned commit
        if frozen_commit:
            result = syswork(["git", "-C", dep_dir, "checkout", frozen_commit])
            if result[0] != 0:
                self.print_w("Error checking out frozen commit " + frozen_commit + " for " + name + ":\n" + result[1])
                self.failures.append(f"{name}: checkout of the locked commit {frozen_commit} failed")
        else:
            ref = tag or branch or rev
            if ref and (tag or rev) and not recent and not update and not self._has_ref(dep_dir, ref):
                # a clone made for an older pin lacks a newer tag or commit (a fobos edited to tag=v2, or the
                # transitive resolution reading a dependency's newer version): fetch it instead of failing
                self.print_n(f"Fetching {name}: {ref} is not in its clone yet")
                for source in [url, *(mirrors or [])]:  # the source first, its mirrors when it is down
                    result = syswork(["git", "-C", dep_dir, "fetch", "--tags", "--", source])
                    if result[0] == 0 and self._has_ref(dep_dir, ref):
                        break
                else:
                    self.print_w(f"Error fetching {ref} for {name}:\n{result[1]}")
            if ref:
                if not recent:
                    self.print_n("Checking out " + ref + " for " + name)
                result = syswork(["git", "-C", dep_dir, "checkout", ref])
                if result[0] != 0:
                    self.print_w("Error checking out " + ref + " for " + name + ":\n" + result[1])
                    self.failures.append(f"{name}: checkout of {ref} failed")
                elif update and branch and not (tag or rev):
                    # checkout of an existing local branch does not move it to the fetched remote head
                    result = syswork(["git", "-C", dep_dir, "merge", "--ff-only", "origin/" + branch])
                    if result[0] != 0:
                        self.print_w("Error merging updates for " + name + ":\n" + result[1])
                        self.failures.append(f"{name}: update failed")
            elif update:
                result = syswork(["git", "-C", dep_dir, "merge", "--ff-only"])
                if result[0] != 0:
                    self.print_w("Error merging updates for " + name + ":\n" + result[1])
                    self.failures.append(f"{name}: update failed")

        # Record resolved HEAD commit
        sha_result = syswork(["git", "-C", dep_dir, "rev-parse", "HEAD"])
        commit_sha = sha_result[1].strip() if sha_result[0] == 0 else ""
        return dep_dir, commit_sha

    def _bundled(self, name: str, dep_dir: str, update: bool) -> str:
        """
        Report a bundled dependency: a copy without git, as a release tarball ships it.

        No git command may run in it: inside another repository (a project's own clone), git would act on that one.
        The caller checks its content against the lock.

        Parameters
        ----------
        name : str
          dependency name
        dep_dir : str
          its directory, holding no ``.git``
        update : bool
          ``--update`` was asked: a copy without git cannot be refreshed, a failure (the copy stays in use)

        Returns
        -------
        str
          `BUNDLED`, the commit of a copy that has none
        """
        if update:
            self.print_w(
                f"Error: {name} is bundled in {dep_dir} (no git repository): --update cannot refresh it; "
                "remove the directory to clone it"
            )
            self.failures.append(f"{name}: bundled (no git repository), --update cannot refresh it")
        else:
            self.print_n(f"Dependency {name} is bundled (no git repository): used as is")
        return self.BUNDLED

    @staticmethod
    def _has_ref(dep_dir: str, ref: str) -> bool:
        """Whether the clone at *dep_dir* knows *ref* (a tag or a commit)."""
        return syswork(["git", "-C", dep_dir, "rev-parse", "--verify", "--quiet", ref + "^{commit}"])[0] == 0

    def _fetch_from_swh(self, name: str, url: str, tag: str, dep_dir: str, error: str) -> tuple[str, str]:
        """The last resort of a public git source: *tag* fetched from Software Heritage (see `registry.swh`)."""
        from .registry.index import RegistryError
        from .registry.swh import fetch_tag

        self.print_w("Error cloning " + name + ":\n" + error)
        self.print_n(f"Fetching {name} {tag} from Software Heritage")
        if os.path.exists(dep_dir):
            shutil.rmtree(dep_dir)
        try:
            directory = fetch_tag(url, tag, dep_dir)
        except RegistryError as failure:
            self.print_w(f"Error: {name}: {failure}")
            self.failures.append(f"{name}: clone failed, and Software Heritage too")
            return dep_dir, ""
        with open(os.path.join(dep_dir, ".fobis-swh.json"), "w", encoding="utf-8") as fh:
            json.dump({"origin": url, "tag": tag, "directory": directory}, fh, indent=2)
        return dep_dir, "swh:" + directory

    def build_dep(self, name: str, dep_dir: str, mode: str | None = None) -> bool:
        """
        Build a dependency using FoBiS.py build.

        Parameters
        ----------
        name : str
          dependency name (for messages)
        dep_dir : str
          path to the dependency directory
        mode : {None}
          fobos mode to use for building

        Returns
        -------
        bool
          True when the dependency was built (a failure is also recorded in ``failures``)
        """
        fobos_file = os.path.join(dep_dir, "fobos")
        if not os.path.exists(fobos_file):
            self.print_w('Error: dependency "' + name + '" has no fobos file in ' + dep_dir)
            self.failures.append(f"{name}: no fobos file to build it with (use=fobos)")
            return False
        self.print_n("Building dependency " + name)
        old_pwd = os.getcwd()
        os.chdir(dep_dir)
        result = syswork([*fobis_command(), "build", *(["--mode", mode] if mode else [])])  # this FoBiS, not PATH's
        os.chdir(old_pwd)
        if result[0] != 0:
            self.print_w("Error building " + name + ":\n" + result[1])
            self.failures.append(f"{name}: build failed")
            return False
        self.print_n(result[1])
        return True

    def save_config(self, deps_info: list[dict[str, Any]]) -> None:
        """
        Write the deps config file for use by FoBiS.py build.

        Deps with use='fobos' are written as 'dependon' entries (library approach).
        Deps with use='sources' (default) are written as 'src' entries (direct source inclusion).

        Parameters
        ----------
        deps_info : list
          list of dicts with keys 'name', 'path', 'mode', 'use'
        """
        config = configparser.RawConfigParser()
        config.add_section("deps")
        entries: dict[str, list[str]] = {
            "dependon": [], "src": [], "prefix": [], "dev_dependon": [], "dev_src": [], "dev_prefix": []
        }  # fmt: skip
        for dep in deps_info:
            if dep.get("local"):  # a path dependency: read from the fobos by every build, never stale here
                continue
            prefix = "dev_" if dep.get("dev") else ""  # test-only: loaded by fobis test and doctests only
            if dep.get("prefix"):  # built by a backend (CMake, make, recipe): installed, linked from its prefix
                entries[prefix + "prefix"].append(dep["prefix"] + "=" + dep["path"])
            elif dep.get("use", "sources") == "fobos":
                fobos_path = os.path.join(dep["path"], "fobos")
                entry = fobos_path + ":" + dep["mode"] if dep.get("mode") else fobos_path
                entries[prefix + "dependon"].append(entry)
            else:
                entries[prefix + "src"].append(dep["path"])
        for key, values in entries.items():
            if values:
                config.set("deps", key, " ".join(self._stored(key, value) for value in values))
        config_path = os.path.join(self.deps_dir, self.DEPS_CONFIG_FILE)
        os.makedirs(self.deps_dir, exist_ok=True)  # path dependencies alone clone nothing into it
        with open(config_path, "w") as cfg_file:
            config.write(cfg_file)
        self.print_n("Saved deps config to " + config_path)

    def _resolve_url(self, repo: str) -> str:
        """
        Convert a shorthand repo reference to a full GitHub HTTPS URL.

        Accepts 'user/repo' (GitHub shorthand) or any full URL unchanged.

        Parameters
        ----------
        repo : str
          repository reference

        Returns
        -------
        str
          full git-cloneable URL
        """
        if "://" in repo or repo.startswith("git@"):  # any URL (https, ssh, file: a local remote) as written
            return repo
        return "https://github.com/" + repo

    def install_from_github(
        self,
        repo: str,
        branch: str | None = None,
        tag: str | None = None,
        rev: str | None = None,
        mode: str | None = None,
        update: bool = False,
        no_build: bool = False,
        prefix: str = "./",
        bin_dir: str = "bin/",
        lib_dir: str = "lib/",
        include_dir: str = "include/",
    ) -> None:
        """
        Clone, build, and install a GitHub-hosted FoBiS project.

        Parameters
        ----------
        repo : str
          repository reference ('user/repo' shorthand or full URL)
        branch : {None}
          branch to check out
        tag : {None}
          tag to check out
        rev : {None}
          revision/commit to check out
        mode : {None}
          fobos mode to use when building
        update : {False}
          re-fetch before building
        no_build : {False}
          clone only, skip building and installing
        prefix : str
          installation prefix directory
        bin_dir : str
          sub-directory under prefix for executables
        lib_dir : str
          sub-directory under prefix for libraries
        include_dir : str
          sub-directory under prefix for module files
        """
        url = self._resolve_url(repo)
        name = url.rstrip("/").split("/")[-1]
        if name.endswith(".git"):
            name = name[:-4]
        dep_dir, _commit = self.fetch(name, url, branch=branch, tag=tag, rev=rev, update=update)
        if not os.path.isdir(dep_dir):  # not cloned: the failure is recorded
            return
        if no_build:
            self.print_n("Cloned " + name + " to " + dep_dir + " (--no-build: skipping build and install)")
            return
        if self._build_dep_tracked(name, dep_dir, mode=mode) and not self._install_artifacts(
            dep_dir, prefix, bin_dir, lib_dir, include_dir
        ):
            self.failures.append(f"{name}: nothing installed (no .track_build file names an existing artifact)")

    def _build_dep_tracked(self, name: str, dep_dir: str, mode: str | None = None) -> bool:
        """
        Build a dependency using 'fobis build --track_build'.

        Parameters
        ----------
        name : str
          dependency name (for messages)
        dep_dir : str
          path to the dependency directory
        mode : {None}
          fobos mode to use for building

        Returns
        -------
        bool
          True when the build succeeded (a failure is also recorded in ``failures``)
        """
        fobos_file = os.path.join(dep_dir, "fobos")
        if not os.path.exists(fobos_file):
            self.print_w('Error: "' + name + '" has no fobos file in ' + dep_dir)
            self.failures.append(f"{name}: no fobos file to build it with")
            return False
        self.print_n("Building " + name + " (with --track_build)")
        old_pwd = os.getcwd()
        os.chdir(dep_dir)
        cmd = [*fobis_command(), "build", "--track-build"]
        if mode:
            cmd += ["--mode", mode]
        result = syswork(cmd)
        os.chdir(old_pwd)
        if result[0] != 0:
            self.print_w("Error building " + name + ":\n" + result[1])
            self.failures.append(f"{name}: build failed")
            return False
        self.print_n(result[1])
        return True

    def _install_artifacts(self, dep_dir: str, prefix: str, bin_dir: str, lib_dir: str, include_dir: str) -> bool:
        """
        Scan dep_dir for .track_build files and copy artifacts to the prefix.

        Parameters
        ----------
        dep_dir : str
          root of the cloned dependency
        prefix : str
          installation prefix
        bin_dir : str
          sub-directory under prefix for executables
        lib_dir : str
          sub-directory under prefix for libraries
        include_dir : str
          sub-directory under prefix for module/include files

        Returns
        -------
        bool
          True when something was installed
        """

        def built(path: str) -> str:
            # the build ran in dep_dir: a relative path in a .track_build is relative to it, not to the caller
            return path if os.path.isabs(path) else os.path.join(dep_dir, path)

        installed_any = False
        for root, _, files in os.walk(dep_dir):
            for filename in files:
                if not filename.endswith(".track_build"):
                    continue
                track_file = configparser.ConfigParser()
                track_file.read(os.path.join(root, filename))
                if not track_file.has_option("build", "output"):
                    continue
                output = built(track_file.get("build", "output"))
                if not os.path.exists(output):
                    continue
                is_program = track_file.has_option("build", "program") and track_file.get("build", "program")
                is_library = track_file.has_option("build", "library") and track_file.get("build", "library")
                if is_program:
                    dest = os.path.join(prefix, bin_dir)
                    os.makedirs(dest, exist_ok=True)
                    self.print_n('Installing "' + output + '" -> "' + dest + '"')
                    shutil.copy(output, dest)
                    installed_any = True
                if is_library:
                    dest = os.path.join(prefix, lib_dir)
                    os.makedirs(dest, exist_ok=True)
                    self.print_n('Installing "' + output + '" -> "' + dest + '"')
                    shutil.copy(output, dest)
                    installed_any = True
                    for mod_file in (built(path) for path in tracked_mod_files(track_file)):
                        inc_dest = os.path.join(prefix, include_dir)
                        os.makedirs(inc_dest, exist_ok=True)
                        self.print_n('Installing "' + mod_file + '" -> "' + inc_dest + '"')
                        shutil.copy(mod_file, inc_dest)
        if not installed_any:
            self.print_w(
                "No installable artifacts found. Ensure the project fobos uses --track_build or check the fobos mode."
            )
        return installed_any

    def _compute_sha256(self, dep_dir: str) -> str:
        """
        Compute SHA-256 of the git archive of HEAD in *dep_dir*.

        Parameters
        ----------
        dep_dir : str

        Returns
        -------
        str
          Hex digest, or empty string on failure.
        """
        try:
            result = subprocess.run(
                ["git", "-C", dep_dir, "archive", "HEAD"],
                capture_output=True,
            )
            if result.returncode != 0:
                return ""
            return hashlib.sha256(result.stdout).hexdigest()
        except Exception:
            return ""

    def save_lock(self, lock_entries: list[dict[str, str]]) -> None:
        """
        Write ``fobos.lock`` to the deps_dir root.

        Parameters
        ----------
        lock_entries : list[dict]
          Each dict: ``{'name', 'url', 'commit', 'sha256'}`` plus optional
          ``'branch'``, ``'tag'``, ``'rev'``, ``'semver'``, ``'resolved'``.
        """
        lock_path = os.path.join(self.deps_dir, self.LOCK_FILE)
        os.makedirs(self.deps_dir, exist_ok=True)
        config = configparser.RawConfigParser()
        for entry in lock_entries:
            name = entry["name"]
            config.add_section(name)
            for key, value in entry.items():
                if key != "name" and value:
                    config.set(name, key, value)
        with open(lock_path, "w") as f:
            f.write("# fobos.lock — auto-generated by FoBiS.py fetch — do not edit by hand\n\n")
            config.write(f)
        self.print_n("Saved lock file to " + lock_path)

    def load_lock(self) -> dict[str, dict[str, str]]:
        """
        Read ``fobos.lock`` and return ``{name: {url, commit, sha256, ...}}``.

        Returns
        -------
        dict
        """
        lock_path = os.path.join(self.deps_dir, self.LOCK_FILE)
        if not os.path.exists(lock_path):
            return {}
        config = configparser.RawConfigParser()
        config.read(lock_path)
        result: dict[str, dict[str, str]] = {}
        for section in config.sections():
            result[section] = dict(config.items(section))
        return result

    def verify_lock(self, name: str, dep_dir: str, lock: dict[str, dict[str, str]]) -> bool:
        """
        Check that *dep_dir* HEAD matches the lockfile entry for *name*.

        Emits a warning on mismatch; does not abort.

        Parameters
        ----------
        name : str
        dep_dir : str
        lock : dict

        Returns
        -------
        bool
          True if HEAD matches lockfile commit (or name not in lock).
        """
        if name not in lock:
            return True
        locked_commit = lock[name].get("commit", "")
        if not locked_commit:
            return True
        sha_result = syswork(["git", "-C", dep_dir, "rev-parse", "HEAD"])
        if sha_result[0] != 0:
            return True
        current = sha_result[1].strip()
        if current != locked_commit:
            self.print_w(
                f"Warning: dependency '{name}' HEAD ({current[:12]}) does not match "
                f"fobos.lock ({locked_commit[:12]}). Run 'fobis fetch --update' to refresh."
            )
            return False
        return True

    def load_config(self) -> dict[str, list[str]]:
        """
        Read the deps config file and return a dict with 'dependon' and 'src' lists.

        Returns
        -------
        dict
          'dependon' : list of fobos-path strings for use=fobos deps
          'src'      : list of directory paths for use=sources deps
          'dev_dependon', 'dev_src' : the same for test-only (``:: dev``) deps
          a key is absent when no entries of that type exist
        """
        config_path = os.path.join(self.deps_dir, self.DEPS_CONFIG_FILE)
        if not os.path.exists(config_path):
            return {}
        config = configparser.RawConfigParser()
        config.read(config_path)
        result = {}
        for key in ("dependon", "src", "prefix", "dev_dependon", "dev_src", "dev_prefix"):
            if config.has_option("deps", key):
                result[key] = [self._read(key, value) for value in config.get("deps", key).split()]
        return result

    def _stored(self, key: str, entry: str) -> str:
        """An entry of the deps config (a directory, FOBOS[:MODE], PREFIX=CLONE) with its paths relative to `base_dir`."""
        return self._map(key, entry, lambda path: fobos_paths.rebase(path, "", self.base_dir))

    def _read(self, key: str, entry: str) -> str:
        """An entry of the deps config with its paths relative to the current directory (`_stored` undone)."""
        return self._map(key, entry, lambda path: fobos_paths.rebase(path, self.base_dir))

    @staticmethod
    def _map(key: str, entry: str, change) -> str:
        if key.endswith("prefix"):  # PREFIX=CLONE
            prefix, _, clone = entry.partition("=")
            return change(prefix) + "=" + change(clone)
        if key.endswith("dependon") and not os.path.isabs(entry):  # FOBOS[:MODE]
            path, colon, mode = entry.partition(":")
            return change(path) + colon + mode
        return change(entry)
