"""Files included from outside the sources (issue #216): a header of an include directory, included with the
preprocessor's ``#include`` or with Fortran's ``include``.

They are no parsed files: the compile order does not need them, and every file of a closure would carry them. A build
only has to know where they are and when they changed, as it does for the ``.mod`` files of other projects
(`utils.external_module_times`).
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable
from typing import Any

# Fortran's ``include "x"`` and the preprocessor's ``#include "x"``; ``<x>`` is a file of the compiler
_INCLUDE = re.compile(r"""^\s*(?:#\s*include\s*"(?P<cpp>[^"]+)"|include\s*(?P<q>["'])(?P<f>[^"']+)(?P=q))""", re.I)


def included_names(path: str) -> list[str]:
    """The names *path* includes, whatever ``#if`` they are under: an extra name costs a compile, a missing one leaves
    a stale object."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            found = (_INCLUDE.match(line) for line in handle)
            return [match.group("cpp") or match.group("f") for match in found if match]
    except OSError:
        return []


def _unquoted(directory: str) -> str:
    """An include directory as the compile command's words give it: quoted when it holds a space."""
    from .utils import split_command

    try:
        words = split_command(directory)
    except ValueError:
        return directory
    return words[0] if len(words) == 1 else directory


class ExternalIncludes:
    """The files outside the sources that files include. Every answer is kept: the files of a project include the same
    ones again and again."""

    def __init__(self, include_dirs: Iterable[str]) -> None:
        self.include_dirs = list(dict.fromkeys(_unquoted(d) for d in include_dirs if d))
        self._is_file: dict[str, bool] = {}
        self._names: dict[str, list[str]] = {}
        self._includes: dict[tuple[str, tuple[str, ...]], list[str]] = {}
        self._times: dict[str, float] = {}

    def find(self, name: str, directories: Iterable[str]) -> list[str]:
        """Every file *name* can be, in *directories* (of the file including it, the current one) and in the include
        directories. Compilers search them in different orders; all are watched, so the right one is."""
        found = []
        for directory in (*directories, *self.include_dirs):
            path = os.path.normpath(os.path.join(directory, name))
            if path not in self._is_file:
                self._is_file[path] = os.path.isfile(path)
            if self._is_file[path] and path not in found:
                found.append(path)
        return found

    def shadows(self, path: str, directory: str) -> list[str]:
        """The files that *path*, which the preprocessor opened, hides or that hide it since: the same name in another
        include directory or in *directory*. The path may be the one a cached parse recorded."""
        path = os.path.normpath(path)
        found = [path]
        for include_dir in (os.path.normpath(d) for d in self.include_dirs):
            if path.startswith(include_dir + os.sep):
                found.extend(self.find(path[len(include_dir) + 1 :], [directory]))
        return found

    def _included(self, path: str, directories: tuple[str, ...]) -> list[str]:
        """The files *path* can include, itself included by a file whose search starts in *directories*."""
        key = (path, directories)
        if key not in self._includes:
            if path not in self._names:
                self._names[path] = included_names(path)
            search = [os.path.dirname(path) or ".", *directories]
            self._includes[key] = [file for name in self._names[path] for file in self.find(name, search)]
        return self._includes[key]

    def closure(self, paths: Iterable[str], directories: Iterable[str]) -> list[str]:
        """*paths* and the files they include in turn."""
        directories = tuple(directories)
        found: dict[str, None] = {}
        stack = list(paths)
        while stack:
            path = stack.pop()
            if path not in found:
                found[path] = None
                stack.extend(self._included(path, directories))
        return list(found)

    def time(self, path: str) -> float:
        if path not in self._times:
            try:
                self._times[path] = os.path.getmtime(path)
            except OSError:
                self._times[path] = 0.0
        return self._times[path]


def set_external_includes(
    pfiles: Iterable[Any], include_dirs: Iterable[str], pending: Iterable[tuple[Any, Any]], warn: Callable[[str], Any]
) -> None:
    """Find the files outside the sources that *pfiles* include: ``external_includes`` (paths) and
    ``external_include_time`` (the newest) of each; *pending* are the (file, include dependency) pairs no parsed file
    satisfies. One that is found nowhere is reported to *warn*."""
    lookup = ExternalIncludes(include_dirs)
    watched: dict[int, dict[str, None]] = {}
    roots: dict[int, tuple[Any, list[str]]] = {}
    for pfile, dep in pending:
        directory = os.path.dirname(pfile.name) or "."
        if dep.located:
            # the preprocessor found it, and the files it includes: every one is in its linemarkers
            dep.external = True
            watched.setdefault(id(pfile), {}).update(dict.fromkeys(lookup.shadows(dep.name, directory)))
            continue
        found = lookup.find(dep.name, _search(pfile))
        if found:
            dep.external = True
            roots.setdefault(id(pfile), (pfile, []))[1].extend(found)
        else:
            warn("warning: the file '" + pfile.name + "' depends on '" + dep.name + "' that is unreachable")
    for key, (pfile, found) in roots.items():
        watched.setdefault(key, {}).update(dict.fromkeys(lookup.closure(found, _search(pfile))))
    for pfile in pfiles:
        pfile.external_includes = list(watched.get(id(pfile), ()))
        pfile.external_include_time = max((lookup.time(path) for path in pfile.external_includes), default=0.0)


def _search(pfile: Any) -> list[str]:
    """Where the search for a file *pfile* includes starts: its directory, the current one, and the directories of the
    files cpp included into it (a Fortran include of one of them is in cpp's output)."""
    located = [os.path.dirname(d.name) or "." for d in pfile.dependencies if d.type == "include" and d.located]
    return list(dict.fromkeys([os.path.dirname(pfile.name) or ".", ".", *located]))
