"""
The paths written in a fobos, and the directory they are relative to (issue #207).

A relative path written in a fobos means a directory relative to the directory of the file it is written in: the
fobos itself, or a file it includes (``[include]``). FoBiS works in the current directory, so a path is *rebased*:
rewritten relative to another directory. The two differ only when ``fobis`` runs elsewhere than the fobos (``-f
DIR/fobos``) or the value comes from an included file in another directory; in every other case a value is returned
as written, so nothing changes in the usual run next to the fobos.

`RELATIVE_TO_FOBOS` says which rule FoBiS follows: False, the 3.x rule (relative to the current directory; a value
that would mean something else under the 4.0 rule is reported), True, the 4.0 rule.
"""

from __future__ import annotations

import os
import re

RELATIVE_TO_FOBOS = True

# the keys of a mode (a template, a [target.NAME] or [example.NAME] section) holding paths, one or several words
# (obj_dir, mod_dir, output and preprocessor_dir are relative to build_dir)
MODE_PATH_KEYS = frozenset({"src", "build_dir", "include", "exclude_dirs", "lib_dir", "libs", "vlibs", "prefix"})
# a file named alone is matched by its name wherever it lies: rebased only when it holds a directory part
NAMED_FILE_KEYS = frozenset({"target", "source"})
# the keys of the other sections holding a path
SECTION_PATH_KEYS = {
    "dependencies": frozenset({"deps_dir"}),
    "test": frozenset({"test_dir"}),
    "verification": frozenset({"runs_dir", "references_dir", "bench_dir"}),
    "lint": frozenset({"baseline"}),
    "coverage": frozenset({"output_dir"}),
}
# sections whose keys are no mode keys
NOT_MODES = frozenset(
    {
        "modes",
        "project",
        "dependencies",
        "test",
        "verification",
        "lint",
        "scaffold",
        "installer",
        "varsets",
        "features",
        "indexes",
        "ecosystem",
        "gate",
        "scheduler",
        "include",
        "common-variables",
        "coverage",
    }
)
_NOT_MODE_PREFIXES = ("rule-", "varset:", "feature:", "feature-group:", "case:", "assess:", "bench:")


def base_key(key: str) -> str:
    """The key without its qualifier (``include.gnu`` is ``include``)."""
    return key.split(".", 1)[0]


def path_keys(section: str, included: bool = False) -> frozenset[str]:
    """The keys of *section* holding paths (`MODE_PATH_KEYS` and `NAMED_FILE_KEYS` for a mode-like section). With
    *included*, for a file the fobos includes, also ``dependon``: the fobos's own ``dependon`` is already relative to
    its directory, an included file's is relative to the including fobos's."""
    if section in SECTION_PATH_KEYS:
        return SECTION_PATH_KEYS[section]
    if section in NOT_MODES or section.startswith(_NOT_MODE_PREFIXES):
        return frozenset()
    return MODE_PATH_KEYS | NAMED_FILE_KEYS | ({"dependon"} if included else frozenset())


def relative(path: str, start: str = ".") -> str:
    """*path* relative to *start*, or absolute when it cannot be: on Windows another drive has no relative path
    (``os.path.relpath`` raises ValueError: the fobos on C:, fobis run on D:)."""
    try:
        return os.path.relpath(path, start)
    except ValueError:
        return os.path.abspath(path)


def _same(one: str, other: str) -> bool:
    return os.path.realpath(one or ".") == os.path.realpath(other or ".")


def rebase(path: str, written_in: str, used_in: str = "") -> str:
    """
    *path*, written relative to the directory *written_in*, made relative to *used_in* (default: the current
    directory). Unchanged when the two directories are the same, and for an absolute path, an empty one, a ``$name``
    left unsubstituted, a ``~``; a trailing ``/`` is kept.
    """
    if not path or os.path.isabs(path) or path.startswith(("$", "~")) or _same(written_in, used_in):
        return path
    rebased = relative(os.path.join(written_in or ".", path), used_in or ".")
    return rebased + "/" if path.endswith(("/", os.sep)) and not rebased.endswith("/") else rebased


def _rebase_word(key: str, word: str, written_in: str, used_in: str) -> str:
    if key in NAMED_FILE_KEYS and "/" not in word and os.sep not in word:
        return word
    if key == "exclude_dirs" and not word.startswith(".."):
        return word  # its components match wherever they appear in a path (utils.dir_excluded): a pattern, not a path
    if os.path.isabs(word):
        return word
    if key == "dependon":  # FOBOS[:MODE][((LINK))]
        link = re.search(r"\(\(.*\)\)$", word)
        tail = word[link.start() :] if link else ""
        head = word[: link.start()] if link else word
        path, colon, mode = head.partition(":")
        return rebase(path, written_in, used_in) + colon + mode + tail
    return rebase(word, written_in, used_in)


def rebase_value(key: str, value: str, written_in: str, used_in: str = "") -> str:
    """The value of a path key, every word rebased (`rebase`); unchanged when nothing changes."""
    if _same(written_in, used_in) or not value.strip():
        return value
    words = value.split()
    rebased = [_rebase_word(key, word, written_in, used_in) for word in words]
    return value if rebased == words else " ".join(rebased)


def rebase_dependency(spec: str, written_in: str, used_in: str) -> str:
    """A ``[dependencies]`` entry ``path=DIR :: ...`` with DIR rebased; other entries unchanged."""
    match = re.match(r"(\s*path\s*=\s*)(\S+)(.*)$", spec, re.DOTALL)
    if not match or _same(written_in, used_in):
        return spec
    return match.group(1) + rebase(match.group(2), written_in, used_in) + match.group(3)
