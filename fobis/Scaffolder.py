"""
Scaffolder.py — FoBiS scaffold feature: project boilerplate management.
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
import datetime
import difflib
import fnmatch
import hashlib
import os
import re
import shlex
import sys
from importlib import resources

import typer

from .utils import print_fake, syswork


def _parse_dep_spec(spec: str) -> dict:
    """Parse a fobos dep spec string: URL [:: key=val ...]"""
    parts = [p.strip() for p in spec.split("::")]
    result = {"url": parts[0].strip()}
    for part in parts[1:]:
        if "=" in part:
            key, _, value = part.partition("=")
            result[key.strip()] = value.strip()
    return result


def _resolve_dep_url(url: str) -> str:
    """Expand user/repo shorthand to full GitHub HTTPS URL and ensure .git suffix."""
    if not url.startswith("http"):
        url = f"https://github.com/{url}"
    if not url.endswith(".git"):
        url = url + ".git"
    return url


def _fobos_deps_to_fpm(deps: dict) -> str:
    """Convert a fobos {name: spec} dict to an fpm.toml [dependencies] block."""
    if not deps:
        return ""
    lines = ["[dependencies]"]
    for name, spec in deps.items():
        parsed = _parse_dep_spec(spec)
        if parsed["url"].startswith("path="):  # a local directory
            lines.append(f'{name} = {{ path="{parsed["url"].partition("=")[2].strip()}" }}')
            continue
        url = _resolve_dep_url(parsed["url"])
        if "tag" in parsed:
            pin = f', tag="{parsed["tag"]}"'
        elif "rev" in parsed:
            pin = f', rev="{parsed["rev"]}"'
        elif "branch" in parsed:
            pin = f', branch="{parsed["branch"]}"'
        else:
            pin = ""
        lines.append(f'{name} = {{ git="{url}"{pin} }}')
    return "\n".join(lines)


def _git_submodule_deps_to_fpm(cwd: str = ".") -> str:
    """Discover deps from .gitmodules + git submodule status as fpm.toml block."""
    gitmodules = os.path.join(cwd, ".gitmodules")
    if not os.path.exists(gitmodules):
        return ""
    cp = configparser.ConfigParser()
    cp.read(gitmodules)
    if not cp.sections():
        return ""

    # Build rev map: submodule path → commit SHA
    rev_map = {}
    result = syswork(_git("submodule status", None if cwd == "." else cwd))
    if result[0] == 0:
        for line in result[1].splitlines():
            # Format: [+- ]SHA path [(desc)]
            stripped = line.strip().lstrip("+-U")
            parts = stripped.split()
            if len(parts) >= 2:
                rev_map[parts[1]] = parts[0][:40]

    lines = ["[dependencies]"]
    for section in cp.sections():
        # Section names look like: submodule "NAME"
        if not section.lower().startswith("submodule"):
            continue
        name = section.split('"')[1] if '"' in section else section.split()[-1]
        url = cp.get(section, "url", fallback="").strip()
        path = cp.get(section, "path", fallback="").strip()
        if not url:
            continue
        if not url.endswith(".git"):
            url = url + ".git"
        rev = rev_map.get(path, "")
        pin = f', rev="{rev}"' if rev else ""
        lines.append(f'{name} = {{ git="{url}"{pin} }}')
    return "\n".join(lines)


def _git(command, cwd=None):
    """Return a git command line, run in *cwd* when given (otherwise in the current directory)."""
    if cwd:
        return f"git -C {shlex.quote(cwd)} {command}"
    return f"git {command}"


def get_project_vars(fobos=None, overrides=None, cwd=None):
    """
    Build the project variables dict from fobos metadata, git, and defaults.

    Resolution order for each variable:

    - NAME       : fobos [project] name → git remote repo slug → ''
    - SUMMARY    : fobos [project] summary → ''
    - REPOSITORY : fobos [project] repository → git remote get-url origin → ''
    - REPOSITORY_NAME : always derived from REPOSITORY (last URL path component);
                        not stored in fobos — use the repository option instead
    - WEBSITE    : fobos [project] website → ''
    - AUTHORS    : fobos [project] authors (newline-separated list, joined with ', ')
                   → git config user.name → ''
    - EMAIL      : fobos [project] email → git config user.email → ''
    - YEAR       : fobos [project] year → current calendar year

    Parameters
    ----------
    fobos : Fobos | None
        Fobos object for reading [project] section; None if no fobos file.
    overrides : dict | None
        Explicit overrides that take highest priority over all other sources.
    cwd : str | None
        Project root the git fallbacks are queried in; defaults to the current working directory.

    Returns
    -------
    dict
        Keys: NAME, SUMMARY, REPOSITORY, REPOSITORY_NAME, WEBSITE, AUTHORS, EMAIL, YEAR.
    """
    vars_dict = {
        "NAME": "",
        "SUMMARY": "",
        "REPOSITORY": "",
        "REPOSITORY_NAME": "",
        "WEBSITE": "",
        "AUTHORS": "",
        "EMAIL": "",
        "YEAR": str(datetime.date.today().year),
        "DEPENDENCIES": "",
        # the inputs of the fortran-toolchains reusable workflows (GH #211), rendered inside single-quoted YAML
        # scalars: a value never breaks the YAML (a ' is doubled)
        "SCAFFOLD_TOOLCHAIN": "linux-gnu",
        "SCAFFOLD_TOOLCHAIN_PACKAGES": "",
        "SCAFFOLD_INSTALL_PACKAGES": "",
        "SCAFFOLD_DOCS_EXAMPLES": "",
        "SCAFFOLD_DOCTESTS_SYNC": "",
        "SCAFFOLD_MATRIX": "",
        "SCAFFOLD_MATRIX_SCRIPT": "scripts/ci/matrix.sh",
        "SCAFFOLD_MATRIX_DISPLAY": "false",
        "SCAFFOLD_MATRIX_BREW_PACKAGES": "",
        "SCAFFOLD_MATRIX_MSYS2_PACKAGES": "",
        # the one-line installer's settings (GH #217), rendered inside single-quoted shell words of
        # scripts/install.sh: a ' is written '\'' so a value never breaks the script
        "INSTALLER_REPOSITORY": "",
        "INSTALLER_NAME": "",
        "INSTALLER_MODE_GNU": "static-gnu",
        "INSTALLER_MODE_INTEL": "static-intel",
        "INSTALLER_MODE_NVIDIA": "static-nvf",
        "INSTALLER_PRE": "",
        "INSTALLER_CHECK": "",
        "INSTALLER_APT": "",
        "INSTALLER_BREW": "",
        "INSTALLER_PKGCONFIG": "true",
        "INSTALLER_MAKE_LIB": "",
        "INSTALLER_MAKE_MOD": "",
        "INSTALLER_HEADERS": "",
        "INSTALLER_LIBS": "",
        "INSTALLER_LINK_LINUX": "",
        "INSTALLER_LINK_MACOS": "",
        "INSTALLER_LINK_WINDOWS": "",
        "INSTALLER_VARSET_LINUX": "",
        "INSTALLER_VARSET_MACOS": "",
        "INSTALLER_VARSET_WINDOWS": "",
        "INSTALLER_FFLAGS_GNU": "",
        "INSTALLER_FFLAGS_INTEL": "",
        "INSTALLER_FFLAGS_NVIDIA": "",
        "INSTALLER_REQUIRES": "",
        "INSTALLER_SHARE": "",
        "INSTALLER_CMAKE": "false",
    }
    installer_cfg = {}

    if fobos is not None:
        scaffold_cfg = fobos.get_scaffold_config()
        for var, key in (
            ("SCAFFOLD_TOOLCHAIN", "toolchain"),
            ("SCAFFOLD_TOOLCHAIN_PACKAGES", "toolchain_packages"),
            ("SCAFFOLD_INSTALL_PACKAGES", "apt_packages"),
            ("SCAFFOLD_DOCS_EXAMPLES", "docs_examples"),
            ("SCAFFOLD_DOCTESTS_SYNC", "doctests_sync"),
            ("SCAFFOLD_MATRIX", "matrix"),
            ("SCAFFOLD_MATRIX_SCRIPT", "matrix_script"),
            ("SCAFFOLD_MATRIX_DISPLAY", "matrix_display"),
            ("SCAFFOLD_MATRIX_BREW_PACKAGES", "matrix_brew_packages"),
            ("SCAFFOLD_MATRIX_MSYS2_PACKAGES", "matrix_msys2_packages"),
        ):
            value = " ".join(str(scaffold_cfg.get(key) or "").split())
            if value:
                vars_dict[var] = value.replace("'", "''")

        getter = getattr(fobos, "get_installer_config", None)
        installer_cfg = getter() if callable(getter) else {}
        if not isinstance(installer_cfg, dict):  # a stub without [installer] support
            installer_cfg = {}

        info = fobos.get_project_info()
        if info.get("name"):
            vars_dict["NAME"] = info["name"]
        if info.get("summary"):
            vars_dict["SUMMARY"] = info["summary"]
        if info.get("repository"):
            vars_dict["REPOSITORY"] = info["repository"]
        if info.get("website"):
            vars_dict["WEBSITE"] = info["website"]
        if info.get("authors"):
            # fobos stores authors one-per-line (configparser continuation);
            # get_project_info() returns them as a list.
            # Templates receive a comma-separated string for {{AUTHORS}}.
            vars_dict["AUTHORS"] = ", ".join(info["authors"])
        if info.get("email"):
            vars_dict["EMAIL"] = info["email"]
        if info.get("year"):
            vars_dict["YEAR"] = info["year"]

    if not vars_dict["REPOSITORY"]:
        result = syswork(_git("remote get-url origin", cwd))
        if result[0] == 0:
            url = result[1].strip()
            url = re.sub(r"^git@github\.com:", "https://github.com/", url)
            url = re.sub(r"\.git$", "", url)
            vars_dict["REPOSITORY"] = url

    # REPOSITORY_NAME is always derived — it is not a fobos option.
    if vars_dict["REPOSITORY"]:
        vars_dict["REPOSITORY_NAME"] = vars_dict["REPOSITORY"].rstrip("/").split("/")[-1]

    if not vars_dict["AUTHORS"]:
        result = syswork(_git("config user.name", cwd))
        if result[0] == 0:
            vars_dict["AUTHORS"] = result[1].strip()

    if not vars_dict["EMAIL"]:
        result = syswork(_git("config user.email", cwd))
        if result[0] == 0:
            vars_dict["EMAIL"] = result[1].strip()

    if not vars_dict["NAME"] and vars_dict["REPOSITORY_NAME"]:
        vars_dict["NAME"] = vars_dict["REPOSITORY_NAME"]

    # the installer: owner/name from the repository URL, the tarball named as the release workflow names it (the
    # repository's name), unless [installer] says otherwise
    slug = re.sub(r"^(https?://|git@)github\.com[:/]", "", vars_dict["REPOSITORY"]).removesuffix(".git").strip("/")
    vars_dict["INSTALLER_REPOSITORY"] = slug
    vars_dict["INSTALLER_NAME"] = vars_dict["REPOSITORY_NAME"] or vars_dict["NAME"]
    for key, value in installer_cfg.items():
        if value:  # an empty one keeps its default
            vars_dict["INSTALLER_" + key.upper()] = value
    for key in [k for k in vars_dict if k.startswith("INSTALLER_")]:
        vars_dict[key] = vars_dict[key].replace("'", "'\\''")

    # DEPENDENCIES: fobos [dependencies] section first, git submodules as fallback
    if fobos is not None:
        raw_deps = fobos.get_dependencies()
        if raw_deps:
            vars_dict["DEPENDENCIES"] = _fobos_deps_to_fpm(raw_deps)
    if not vars_dict["DEPENDENCIES"]:
        vars_dict["DEPENDENCIES"] = _git_submodule_deps_to_fpm(cwd or ".")

    if overrides:
        for key, val in overrides.items():
            if key in vars_dict and val:
                vars_dict[key] = val

    return vars_dict


class Scaffolder:
    """
    Manages project boilerplate via bundled scaffold templates.

    Supports drift detection (status), synchronisation (sync),
    greenfield creation (init), and manifest listing (list).
    """

    def __init__(self, project_vars, cwd=None, print_n=None, print_w=None, skip=None, config=None):
        """
        Parameters
        ----------
        project_vars : dict
            Template variable substitutions (NAME, SUMMARY, …).
        cwd : str | None
            Project root; defaults to the current working directory.
        print_n : callable | None
            Normal message printer.
        print_w : callable | None
            Warning/error message printer.
        skip : list[str] | None
            Globs of managed files the project owns (fobos ``[scaffold] skip``): reported as
            ``skipped`` and never written by sync or init.
        config : dict | None
            The fobos ``[scaffold]`` configuration (``Fobos.get_scaffold_config()``): a manifest entry
            with ``when = KEY`` is managed only when ``config[KEY]`` is set.
        """
        self.vars = dict(project_vars)
        self.skip = list(skip or [])
        self.config = dict(config or {})
        self.cwd = cwd or os.getcwd()
        self.print_n = print_n or print_fake
        self.print_w = print_w or print_fake
        self.write_failures: list[str] = []  # files that could not be written: the others still are, then exit 1
        self._manifest = None
        self._patches = None

    @property
    def manifest(self):
        """Lazy-loaded manifest dict keyed by destination path."""
        if self._manifest is None:
            self._manifest = self._load_manifest()
        return self._manifest

    @property
    def patches(self):
        """Lazy-loaded {name: patch-spec} map from the manifest's [patch:*] sections."""
        if self._patches is None:
            self.manifest  # noqa: B018 — force _load_manifest, which also fills _patches
        return self._patches

    def _load_manifest(self):
        """Read and parse bundled manifest.ini."""
        pkg = resources.files("fobis") / "scaffolds"
        manifest_text = (pkg / "manifest.ini").read_text(encoding="utf-8")
        cp = configparser.ConfigParser()
        cp.read_string(manifest_text)
        # [patch:NAME] sections define additive config fragments for `patched`
        # files; collect them first so they are available to file entries below.
        self._patches = {}
        for sec in cp.sections():
            if not sec.startswith("patch:"):
                continue
            name = sec.split(":", 1)[1]
            self._patches[name] = {
                "probe": cp.get(sec, "probe"),
                "anchor": cp.get(sec, "anchor"),
                "guard": cp.get(sec, "guard", fallback=None),
                "insert": cp.get(sec, "insert"),
            }
        entries = {}
        for dest in cp.sections():
            if dest.startswith("patch:"):
                continue
            category = cp.get(dest, "category")
            entries[dest] = {
                # symlink entries point at another managed file and carry no source content
                "source": cp.get(dest, "source", fallback=None),
                "category": category,
                "executable": cp.getboolean(dest, "executable", fallback=False),
                "target": cp.get(dest, "target", fallback=None),
                # patched entries name one or more [patch:*] fragments to guarantee
                "patches": [p.strip() for p in cp.get(dest, "patch", fallback="").split() if p.strip()],
                # a conditional entry: managed only when this fobos [scaffold] key is set
                "when": cp.get(dest, "when", fallback=None),
            }
        return entries

    def _read_template(self, source_rel):
        """Read a bundled template by its manifest source path."""
        pkg = resources.files("fobis") / "scaffolds"
        node = pkg
        for part in source_rel.split("/"):
            node = node / part
        return node.read_text(encoding="utf-8")

    def _render(self, template):
        """Replace {{VAR}} placeholders with project variables."""
        result = template
        for key, val in self.vars.items():
            result = result.replace("{{" + key + "}}", val)
        return result

    @staticmethod
    def _sha256(text):
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    @staticmethod
    def _read_file(path):
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()

    def _file_sha256(self, path):
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8", errors="replace") as fh:
            return hashlib.sha256(fh.read().encode("utf-8")).hexdigest()

    def _get_canonical(self, entry):
        """Return the canonical content for a manifest entry (rendered if its source is a template)."""
        raw = self._read_template(entry["source"])
        # Rendering follows the source, not the category: init-only and patched
        # entries can have a templated/ source too (fpm.toml, fobos, config.mts).
        if entry["category"] == "templated" or entry["source"].startswith("templated/"):
            return self._render(raw)
        return raw

    def _unrendered(self, text):
        """Return the project-variable placeholders left unfilled in *text*, as ``{{VAR}}`` tokens."""
        return [f"{{{{{key}}}}}" for key in self.vars if f"{{{{{key}}}}}" in text]

    def _patch_state(self, text, patch):
        """
        Classify a single patch against a file's current text.

        Returns
        -------
        str
            ``"ok"``         — ``probe`` already present; nothing to do.
            ``"insertable"`` — ``probe`` absent, ``anchor`` present, ``guard`` absent:
                               the fragment can be inserted unambiguously.
            ``"manual"``     — ``probe`` absent but the structure is ambiguous (a
                               competing ``guard`` block exists, or no ``anchor`` is
                               found). Refuse to edit; the caller prints the fragment.

        The bias is deliberate: a false ``"manual"`` costs one manual edit, a false
        ``"insertable"`` could corrupt the file. When unsure, refuse.
        """
        if patch["probe"] in text:
            return "ok"
        if patch["guard"] and patch["guard"] in text:
            return "manual"
        if patch["anchor"] not in text:
            return "manual"
        return "insertable"

    @staticmethod
    def _patch_lines(insert):
        """
        Decode a manifest ``insert`` value into fragment lines.

        configparser strips the leading whitespace of continuation lines, so the
        manifest guards intended indentation with a ``|`` at column 0 (everything
        after the ``|`` is preserved verbatim). Blank folded lines are dropped.
        """
        lines = []
        for raw in insert.splitlines():
            if not raw.strip():
                continue
            lines.append(raw[1:] if raw.startswith("|") else raw)
        return lines

    def _apply_patch(self, text, patch):
        """
        Insert ``patch['insert']`` immediately after the first ``anchor`` line.

        Each fragment line keeps its own (guarded) relative indentation and is
        prefixed with the anchor line's indentation, so the block nests correctly
        wherever the anchor sits. Only the first anchor match is used; nothing
        else in the file is touched.
        """
        anchor = patch["anchor"]
        frags = self._patch_lines(patch["insert"])
        out = []
        inserted = False
        for line in text.splitlines(keepends=True):
            out.append(line)
            if not inserted and anchor in line:
                base_indent = line[: len(line) - len(line.lstrip())]
                body = "\n".join((base_indent + frag) if frag.strip() else frag for frag in frags)
                out.append(body + "\n")
                inserted = True
        return "".join(out)

    def _confirm(self, prompt, default=True):
        """
        Prompt for confirmation; *default* answers an empty reply.

        When no answer is possible (no terminal, stdin at EOF) the answer is no: a file is never
        written without consent. ``--yes`` is the way to apply unattended.
        """
        try:
            return typer.confirm(prompt, default=default)
        except Exception:
            self.print_w(f"  {prompt} no answer possible: skipped (use --yes to apply unattended)")
            return False

    def _unified_diff(self, old, new, dest):
        return "".join(
            difflib.unified_diff(
                old.splitlines(keepends=True),
                new.splitlines(keepends=True),
                fromfile=f"a/{dest}",
                tofile=f"b/{dest}",
            )
        )

    def _write_file(self, abs_path, content, executable=False) -> bool:
        """Write content to abs_path, creating parent dirs as needed; False (reported, recorded) when it cannot."""
        try:
            parent = os.path.dirname(abs_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(abs_path, "w", encoding="utf-8") as fh:
                fh.write(content)
            if executable:
                mode = os.stat(abs_path).st_mode
                os.chmod(abs_path, mode | 0o111)
        except OSError as exc:  # a read-only file stopped the whole sync with a traceback
            self.print_w(f"  Error    {os.path.relpath(abs_path, self.cwd)}: {exc.strerror or exc}")
            self.write_failures.append(os.path.relpath(abs_path, self.cwd))
            return False
        return True

    def _symlink_ok(self, abs_dest, target):
        """True when abs_dest is a symlink pointing at *target*."""
        return os.path.islink(abs_dest) and os.readlink(abs_dest) == target

    def _ensure_symlink(self, abs_dest, target):
        """
        Make abs_dest a symlink to *target*, replacing a regular file if present.

        Never writes *through* an existing link. Returns True if it changed anything.
        """
        if self._symlink_ok(abs_dest, target):
            return False
        parent = os.path.dirname(abs_dest)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if os.path.islink(abs_dest) or os.path.exists(abs_dest):
            os.remove(abs_dest)
        os.symlink(target, abs_dest)
        return True

    def _filter(self, dest, files_glob):
        if files_glob is None:
            return True
        return fnmatch.fnmatch(dest, files_glob)

    def _skipped(self, dest):
        """Return True when the project owns *dest* (fobos ``[scaffold] skip``)."""
        return any(fnmatch.fnmatch(dest, glob) for glob in self.skip)

    def _active(self, entry):
        """
        Return True when *entry* is managed for this project.

        A retired entry never is; a ``when = KEY [KEY2=VALUE ...]`` entry is when every condition holds: the fobos
        ``[scaffold]`` KEY is set (a non-empty value other than ``false``/``no``/``off``/``0``: ``fpm = true``,
        ``matrix = linux-gnu macos-gnu``), KEY2 equals VALUE (``matrix_script=scripts/ci/matrix.sh``: the default
        script is managed only while the matrix workflow runs it).
        """
        if entry["category"] == "retired":
            return False
        conditions = (entry.get("when") or "").split()
        return all(self._condition(c) for c in conditions)

    def _condition(self, condition):
        """One ``when`` condition: ``KEY`` (set) or ``KEY=VALUE`` (equal)."""
        key, sep, expected = condition.partition("=")
        value = self.config.get(key, "")
        if sep:
            return " ".join(str(value).split()) == expected
        if isinstance(value, (list, tuple)):
            return bool(value)
        if isinstance(value, bool):
            return value
        value = str(value).strip()
        return bool(value) and value.lower() not in ("false", "no", "off", "0")

    def _when_keys(self, entry):
        """The fobos [scaffold] keys a conditional entry names (for the UNMANAGED hint)."""
        return " and ".join(c.partition("=")[0] for c in (entry.get("when") or "").split())

    def _rewritten(self, rel):
        """True when sync rewrites *rel* from a template (a managed, active, not skipped verbatim/templated file)."""
        entry = self.manifest.get(rel)
        return (
            entry is not None
            and entry["category"] in ("verbatim", "templated")
            and self._active(entry)
            and not self._skipped(rel)
        )

    def _retired_users(self, dest, synced=True):
        """
        Return the project's files still using the retired *dest*: a workflow or action naming its local path
        (``./.github/actions/NAME`` for an action's ``action.yml``). A file still used is never deleted. With
        *synced*, the files sync rewrites from a template are left out (their templates use no retired file): what
        a full sync would leave using it.
        """
        ref = "./" + (os.path.dirname(dest) if os.path.basename(dest) in ("action.yml", "action.yaml") else dest)
        users = []
        github = os.path.join(self.cwd, ".github")
        for root, _dirs, files in os.walk(github):
            for name in files:
                if not name.endswith((".yml", ".yaml")):
                    continue
                path = os.path.join(root, name)
                rel = os.path.relpath(path, self.cwd)
                if rel == dest or (synced and self._rewritten(rel)):
                    continue
                try:
                    text = self._read_file(path)
                except OSError:
                    continue
                if re.search(re.escape(ref) + r"(?![\w./-])", text):
                    users.append(rel)
        return sorted(users)

    def _inside(self, abs_path):
        """True when no directory between the project root and *abs_path* is a symlink (nothing outside reached)."""
        root = os.path.abspath(self.cwd)
        parent = os.path.dirname(os.path.abspath(abs_path))
        while parent != root:
            if os.path.islink(parent) or not parent.startswith(root + os.sep):
                return False
            parent = os.path.dirname(parent)
        return True

    def _remove_file(self, abs_path) -> bool:
        """Delete a retired file, then the directories it leaves empty (never the project root, nothing through a
        symlinked directory)."""
        if not self._inside(abs_path):
            self.print_w(f"  Error    {os.path.relpath(abs_path, self.cwd)}: under a symlinked directory: not deleted")
            self.write_failures.append(os.path.relpath(abs_path, self.cwd))
            return False
        try:
            os.remove(abs_path)
            parent = os.path.dirname(abs_path)
            root = os.path.abspath(self.cwd)
            while (
                os.path.abspath(parent) != root
                and not os.path.islink(parent)
                and os.path.isdir(parent)
                and not os.listdir(parent)
            ):
                os.rmdir(parent)
                parent = os.path.dirname(parent)
        except OSError as exc:
            self.print_w(f"  Error    {os.path.relpath(abs_path, self.cwd)}: {exc.strerror or exc}")
            self.write_failures.append(os.path.relpath(abs_path, self.cwd))
            return False
        return True

    # ------------------------------------------------------------------
    # Public commands
    # ------------------------------------------------------------------

    def drift(self, files_glob=None):
        """
        Return the drift state of each managed file.

        Parameters
        ----------
        files_glob : str | None
            Optional glob pattern to limit scope.

        Returns
        -------
        list[tuple[str, str]]
            ``(destination, state)`` pairs, state being one of ``ok``, ``missing``,
            ``symlink`` (not a link to the canonical target), ``manual`` (a config
            fragment needs manual insertion), ``patch`` (a config fragment can be
            inserted by sync), ``unrendered`` (a project-owned file still holds
            ``{{VAR}}`` placeholders), ``outdated``, ``skipped`` (owned by the
            project, never synced: not drift), ``retired`` (a file the scaffold no
            longer uses is present: sync deletes it), ``unmanaged`` (a conditional
            file is present while its fobos ``[scaffold]`` key is unset: hand-written)
            and ``inactive`` (a conditional file absent with its key unset, or a
            project-owned conditional file: not drift). A retired file that is absent
            is not listed.
        """
        states = []
        for dest, entry in self.manifest.items():
            if not self._filter(dest, files_glob):
                continue
            if self._skipped(dest):
                states.append((dest, "skipped"))
                continue
            abs_dest = os.path.join(self.cwd, dest)
            if entry["category"] == "retired":
                if os.path.lexists(abs_dest):
                    states.append((dest, "retired"))
                continue
            if not self._active(entry):
                # a hand-written file where the scaffold could manage one is drift; a project-owned (init-only)
                # file is the project's whatever the key
                present = os.path.lexists(abs_dest) and entry["category"] not in ("init-only", "patched")
                states.append((dest, "unmanaged" if present else "inactive"))
                continue
            if entry["category"] == "symlink":
                # Drift = root is missing or not a symlink to the canonical target
                if self._symlink_ok(abs_dest, entry["target"]):
                    states.append((dest, "ok"))
                elif not os.path.lexists(abs_dest):
                    states.append((dest, "missing"))
                else:
                    states.append((dest, "symlink"))
            elif not os.path.exists(abs_dest):
                states.append((dest, "missing"))
            elif entry["category"] in ("init-only", "patched") and self._unrendered(self._read_file(abs_dest)):
                # Project-owned file never re-synced: placeholders left unfilled
                # (e.g. written by an init affected by GH #205) are drift.
                states.append((dest, "unrendered"))
            elif entry["category"] == "init-only":
                # Present and init-only: never check for drift
                states.append((dest, "ok"))
            elif entry["category"] == "patched":
                # Project-owned file that must nonetheless contain specific config
                # fragments. Report per-file worst state: MANUAL > PATCH > OK.
                with open(abs_dest, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
                patch_states = [self._patch_state(text, self.patches[p]) for p in entry["patches"]]
                if "manual" in patch_states:
                    states.append((dest, "manual"))
                elif "insertable" in patch_states:
                    states.append((dest, "patch"))
                else:
                    states.append((dest, "ok"))
            elif self._sha256(self._get_canonical(entry)) != self._file_sha256(abs_dest):
                states.append((dest, "outdated"))
            else:
                states.append((dest, "ok"))
        return states

    def hints(self):
        """
        Return what the project's own files should change: advice, not drift (the scaffold never writes them).

        The matrix script of a project with dependencies must fetch them: the scripts created before GH #219 do not, and
        every job of the matrix fails at the first ``use`` of a dependency.
        """
        script = self.config.get("matrix_script")
        if not (self.config.get("matrix") and script and self.config.get("fetched_dependencies")):
            return []
        path = os.path.join(self.cwd, script)
        if not os.path.isfile(path):
            return []
        code = [line.split("#", 1)[0] for line in self._read_file(path).splitlines()]
        if any(re.search(r"\bfetch\b", line) for line in code):
            return []
        return [f"{script} does not fetch the fobos [dependencies]: add `fobis fetch` before its build"]

    def status(self, files_glob=None, strict=False):
        """
        Show drift report: OK, OUTDATED, or MISSING for each managed file.

        Parameters
        ----------
        files_glob : str | None
            Optional glob pattern to limit scope.
        strict : bool
            Exit non-zero if any drift is detected (for CI use).
        """
        any_drift = False
        # a deprecated fobos [scaffold] key still in use: a warning, not drift (the rendered files are the same)
        for notice in self.config.get("deprecated", []):
            self.print_w(f"  DEPRECATED [scaffold] {notice}")
        for hint in self.hints():
            self.print_w(f"  HINT     {hint}")
        if self.config.get("installer") and self._filter("scripts/install.sh", files_glob):
            keys = "; ".join(f"{key} = {value}" for key, value in self.config["installer"].items())
            self.print_n(f"  INSTALLER {keys}")
        for dest, state in self.drift(files_glob=files_glob):
            if state == "ok":
                self.print_n(f"  OK       {dest}")
                continue
            if state == "skipped":
                self.print_n(f"  SKIPPED  {dest} (project-owned: fobos [scaffold] skip)")
                continue
            if state == "inactive":
                continue
            any_drift = True
            if state == "missing":
                self.print_w(f"  MISSING  {dest}")
            elif state == "symlink":
                self.print_n(f"  SYMLINK  {dest} (should link to {self.manifest[dest]['target']})")
            elif state == "manual":
                self.print_w(f"  MANUAL   {dest} (needs a config fragment — run sync to see it)")
            elif state == "patch":
                self.print_n(f"  PATCH    {dest} (missing config fragment — run sync)")
            elif state == "unrendered":
                tokens = ", ".join(self._unrendered(self._read_file(os.path.join(self.cwd, dest))))
                self.print_w(f"  UNRENDERED {dest} ({tokens} left unfilled — edit it, or delete it and run init)")
            elif state == "retired":
                users = self._retired_users(dest)
                if users:
                    self.print_w(
                        f"  RETIRED  {dest} (no longer used by the scaffold, still used by {', '.join(users)}: "
                        "sync keeps it until they no longer use it)"
                    )
                else:
                    self.print_w(f"  RETIRED  {dest} (no longer used — sync deletes it)")
            elif state == "unmanaged":
                key = self._when_keys(self.manifest[dest])
                self.print_w(f"  UNMANAGED {dest} (hand-written — set fobos [scaffold] {key} to manage it, or skip it)")
            else:
                self.print_n(f"  OUTDATED {dest}")
        if strict and any_drift:
            sys.exit(1)

    def sync(self, dry_run=False, yes=False, files_glob=None):
        """
        Update files that differ from the canonical template.

        Parameters
        ----------
        dry_run : bool
            Show diffs without writing any files.
        yes : bool
            Apply all changes without prompting.
        files_glob : str | None
            Optional glob pattern to limit scope.
        """
        changed = 0
        # retired files last: the managed workflows that used them are rewritten first
        entries = sorted(self.manifest.items(), key=lambda item: item[1]["category"] == "retired")
        for dest, entry in entries:
            if not self._filter(dest, files_glob) or self._skipped(dest):
                continue
            if entry["category"] == "retired":
                abs_dest = os.path.join(self.cwd, dest)
                if not os.path.lexists(abs_dest):
                    continue
                # a dry run assumes the managed workflows rewritten; a real sync, retired files last, sees the files
                users = self._retired_users(dest, synced=dry_run)
                if users:
                    self.print_w(f"\n--- {dest} (retired, kept: still used by {', '.join(users)}) ---")
                    continue
                old = "" if os.path.islink(abs_dest) else self._read_file(abs_dest)
                self.print_n(f"\n--- {dest} (retired: no longer used) ---")
                self.print_n(self._unified_diff(old, "", dest) or "  (delete)")
                if dry_run:
                    continue
                if not yes and not self._confirm(f"Delete {dest}?"):
                    continue
                if self._remove_file(abs_dest):
                    self.print_n(f"  Deleted  {dest}")
                    changed += 1
                continue
            if not self._active(entry):
                # the key decides: a hand-written file stays the project's until the key is set
                continue
            if entry["category"] == "init-only":
                # a conditional one (the matrix workflow's script) exists because its key asked for it: sync creates it
                # when missing, as init would; never rewrites it
                abs_dest = os.path.join(self.cwd, dest)
                if not entry.get("when") or os.path.lexists(abs_dest):
                    continue
                self.print_n(f"\n--- {dest} ---\n  (new file, then the project's)")
                if dry_run or (not yes and not self._confirm(f"Create {dest}?")):
                    continue
                if self._write_file(abs_dest, self._get_canonical(entry), executable=entry["executable"]):
                    self.print_n(f"  Written  {dest}")
                    changed += 1
                continue

            if entry["category"] == "patched":
                abs_dest = os.path.join(self.cwd, dest)
                if not os.path.exists(abs_dest):
                    # A patched file is project-owned; creating it is `init`'s job,
                    # not sync's. Nothing to patch into a file that isn't there.
                    continue
                with open(abs_dest, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
                for pname in entry["patches"]:
                    patch = self.patches[pname]
                    state = self._patch_state(text, patch)
                    if state == "ok":
                        continue
                    if state == "manual":
                        self.print_w(f"\n--- {dest}: fragment '{pname}' needs manual insertion ---")
                        self.print_n("  Its target block already exists or was customised; add this yourself:")
                        self.print_n(patch["insert"])
                        continue
                    # insertable — safe to place after the anchor line
                    new_text = self._apply_patch(text, patch)
                    self.print_n(f"\n--- {dest} (+ {pname}) ---")
                    self.print_n(self._unified_diff(text, new_text, dest))
                    if dry_run:
                        text = new_text  # chain further patches against the would-be result
                        continue
                    if yes or self._confirm(f"Insert fragment '{pname}' into {dest}?"):
                        if not self._write_file(abs_dest, new_text, executable=entry["executable"]):
                            break
                        text = new_text
                        self.print_n(f"  Patched  {dest}")
                        changed += 1
                continue

            abs_dest = os.path.join(self.cwd, dest)

            if entry["category"] == "symlink":
                target = entry["target"]
                if self._symlink_ok(abs_dest, target):
                    continue
                kind = (
                    "regular file → symlink" if os.path.exists(abs_dest) and not os.path.islink(abs_dest) else "symlink"
                )
                self.print_n(f"\n--- {dest} ---")
                self.print_n(f"  ({kind} → {target})")
                if dry_run:
                    continue
                if not yes and not self._confirm(f"Make {dest} a symlink to {target}?"):
                    continue
                self._ensure_symlink(abs_dest, target)
                self.print_n(f"  Linked   {dest} → {target}")
                changed += 1
                continue

            canonical = self._get_canonical(entry)
            existing = ""
            if os.path.exists(abs_dest):
                with open(abs_dest, encoding="utf-8", errors="replace") as fh:
                    existing = fh.read()
                if self._sha256(canonical) == self._sha256(existing):
                    continue

            diff = self._unified_diff(existing, canonical, dest)
            self.print_n(f"\n--- {dest} ---")
            if diff:
                self.print_n(diff)
            else:
                self.print_n("  (new file)")

            if dry_run:
                continue

            if not yes and not self._confirm(f"Apply changes to {dest}?"):
                continue

            if not self._write_file(abs_dest, canonical, executable=entry["executable"]):
                continue
            self.print_n(f"  Written  {dest}")
            changed += 1

        if not dry_run:
            self.print_n(f"\n{changed} file(s) updated.")

    def init(self, yes=False):
        """
        Create all missing boilerplate in a new or existing repo.

        Prompts for missing project variables when no fobos provides them.

        Parameters
        ----------
        yes : bool
            No interactive prompt at all: missing project variables stay empty.
        """
        _hints = {
            "AUTHORS": " (comma-separated, e.g. 'Jane Doe, John Smith')",
            "REPOSITORY": " (full URL, e.g. 'https://github.com/user/repo')",
        }
        missing_vars = [k for k, v in self.vars.items() if not v and k != "REPOSITORY_NAME"]
        if missing_vars and not yes:
            self.print_n("Some project variables are unset. Please provide them (press Enter to skip):")
            for var in missing_vars:
                hint = _hints.get(var, "")
                try:
                    val = typer.prompt(f"  {var}{hint}", default="")
                except Exception:
                    val = ""
                if val:
                    self.vars[var] = val
                    if var == "REPOSITORY":
                        self.vars["REPOSITORY_NAME"] = val.rstrip("/").split("/")[-1]
                    if var == "REPOSITORY_NAME" and not self.vars.get("REPOSITORY_NAME"):
                        self.vars["REPOSITORY_NAME"] = val

        for dirname in ("src", "docs", ".github/workflows", "scripts"):
            os.makedirs(os.path.join(self.cwd, dirname), exist_ok=True)
            self.print_n(f"  dir      {dirname}/")

        created = 0
        for dest, entry in self.manifest.items():
            if not self._active(entry):
                continue
            if self._skipped(dest):
                self.print_n(f"  skipped  {dest}")
                continue
            abs_dest = os.path.join(self.cwd, dest)
            if entry["category"] == "symlink":
                if self._symlink_ok(abs_dest, entry["target"]):
                    self.print_n(f"  exists   {dest}")
                    continue
                self._ensure_symlink(abs_dest, entry["target"])
                self.print_n(f"  linked   {dest} → {entry['target']}")
                created += 1
                continue
            if os.path.exists(abs_dest):
                self.print_n(f"  exists   {dest}")
                continue
            canonical = self._get_canonical(entry)
            if not self._write_file(abs_dest, canonical, executable=entry["executable"]):
                continue
            self.print_n(f"  created  {dest}")
            created += 1

        self.print_n(f"\n{created} file(s) created.")

    def list_files(self):
        """List all managed template files grouped by category."""
        verbatim = [d for d, e in self.manifest.items() if e["category"] == "verbatim"]
        templated = [d for d, e in self.manifest.items() if e["category"] == "templated"]

        def when(dest):
            key = self.manifest[dest].get("when")
            return f" (when [scaffold] {key} is set)" if key else ""

        self.print_n("Verbatim files (copied as-is, SHA-256 drift detection):")
        for dest in verbatim:
            self.print_n(f"  {dest}{when(dest)}")
        self.print_n("")
        self.print_n("Templated files ({{VAR}} substitution, rendered drift detection):")
        for dest in templated:
            self.print_n(f"  {dest}{when(dest)}")
        symlinks = [(d, e["target"]) for d, e in self.manifest.items() if e["category"] == "symlink"]
        if symlinks:
            self.print_n("")
            self.print_n("Symlinks (repo-root link to a canonical managed file):")
            for dest, target in symlinks:
                self.print_n(f"  {dest} → {target}")
        patched = [(d, e["patches"]) for d, e in self.manifest.items() if e["category"] == "patched"]
        if patched:
            self.print_n("")
            self.print_n("Patched files (project-owned; sync guarantees named config fragments):")
            for dest, names in patched:
                self.print_n(f"  {dest} ({', '.join(names)})")
        retired = [d for d, e in self.manifest.items() if e["category"] == "retired"]
        if retired:
            self.print_n("")
            self.print_n("Retired files (no longer used; sync deletes them):")
            for dest in retired:
                self.print_n(f"  {dest}")
