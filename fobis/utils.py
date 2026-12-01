"""
utils.py, module definition of FoBiS.py util functions.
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
# from builtins import *
import contextlib
import os
import re
import shlex
import shutil
import subprocess
import sys


class CircularDependency(SystemExit):
    """Files depend on each other in a cycle (modules using each other): no compile order exists. Exits with status 1.

    Attributes
    ----------
    cycles : list of list of str
        Each cycle as the file names along it, the first repeated at the end.
    """

    def __init__(self, cycles: list[list[str]]) -> None:
        super().__init__(1)
        self.cycles = cycles


def dependency_cycles(pfiles) -> list[list[str]]:
    """The cycles of the direct dependencies of *pfiles* (``pfile_dep``), each as file names, the first repeated at the
    end; one cycle per set of files."""
    cycles: list[list[str]] = []
    seen: set[frozenset[str]] = set()
    state: dict[int, int] = {}  # id -> 1 on the current path, 2 done
    stack: list = []

    def visit(pfile) -> None:
        state[id(pfile)] = 1
        stack.append(pfile)
        for dep in pfile.pfile_dep:
            if dep is pfile:
                continue
            if state.get(id(dep)) == 1:
                cycle = [f.name for f in stack[stack.index(dep) :]]
                if frozenset(cycle) not in seen:
                    seen.add(frozenset(cycle))
                    cycles.append([*cycle, dep.name])
            elif id(dep) not in state:
                visit(dep)
        stack.pop()
        state[id(pfile)] = 2

    for pfile in pfiles:
        if id(pfile) not in state:
            visit(pfile)
    return cycles


class BuildFailed(SystemExit):
    """A compile or link step failed: exits with status 1 (as before) and keeps the failing outputs.

    Attributes
    ----------
    outputs : list of str
        Output of each failed command, for ``fobis build --explain``.
    """

    def __init__(self, outputs: list[str]) -> None:
        super().__init__(1)
        self.outputs = outputs


def print_fake(input_obj, end="\n"):
    """Rename print."""
    print(input_obj, end=end)


C_SOURCE_EXTENSIONS = (".c",)


def is_c_source(path: str) -> bool:
    """A C source file (``.c``): compiled with the C compiler, never parsed as Fortran."""
    return os.path.splitext(path)[1] in C_SOURCE_EXTENSIONS


_C_MARKERS_RE = re.compile(r"/\*|\btypedef\b|\bextern\b|^\s*#\s*include\s*<", re.MULTILINE)


def is_c_header(path: str) -> bool:
    """A ``.h``/``.H`` file written in C (a comment, ``typedef``, ``extern``, ``#include <...>``), not a Fortran include
    file: FoBiS scans ``.h`` files as includes, and the words of a C header became dependencies."""
    if not path.endswith((".h", ".H")):
        return False
    try:
        with open(path, errors="replace") as handle:
            return bool(_C_MARKERS_RE.search(handle.read()))
    except OSError:
        return False


def fobis_command() -> list[str]:
    """Command line running this FoBiS: ``python -m fobis``, or ``python fobis.pyz`` from the zipapp."""
    package = os.path.dirname(os.path.abspath(__file__))
    if os.path.isdir(package):
        return [sys.executable, "-m", "fobis"]
    archive = package
    while archive and not os.path.isfile(archive):
        archive = os.path.dirname(archive)
    return [sys.executable, archive]


def tracked_mod_files(track_file) -> list[str]:
    """The module files a ``.track_build`` records for a library: ``mod_files`` (one per line), or the single
    ``mod_file`` of a track file written by an older FoBiS."""
    if track_file.has_option("build", "mod_files"):
        return track_file.get("build", "mod_files").split()
    if track_file.has_option("build", "mod_file"):
        return [track_file.get("build", "mod_file")]
    return []


def _split_windows(command: str) -> list[str]:
    """`split_command` on Windows: as `shlex.split`, but a backslash is a path separator unless a quote follows it."""
    words: list[str] = []
    word: str | None = None  # None: between two words
    quote = ""
    i = 0
    while i < len(command):
        char = command[i]
        if char == "\\" and quote != "'" and command[i + 1 : i + 2] in ('"', "'"):
            word = (word or "") + command[i + 1]
            i += 1
        elif quote:
            if char == quote:
                quote = ""
            else:
                word = (word or "") + char
        elif char in "\"'":
            quote = char
            word = word or ""
        elif char in " \t\r\n":  # shlex's white space: a file name may hold another (U+00A0)
            if word is not None:
                words.append(word)
            word = None
        else:
            word = (word or "") + char
        i += 1
    if quote:
        raise ValueError("No closing quotation")
    if word is not None:
        words.append(word)
    return words


def split_command(command: str) -> list[str]:
    """The words of a command line, quoted as for a POSIX shell. On Windows a backslash is a path separator and is kept
    (``src\\sub\\m.F90``): `shlex.split` removed it (issue #214). Before a quote it escapes the quote on every
    platform (``-DNAME=\\"x\\"``)."""
    return _split_windows(command) if os.name == "nt" else shlex.split(command)


def _windows_executable(name: str) -> str | None:
    """The ``NAME.exe`` a program *name* is on Windows, in the directories of PATH only. Never a batch file, which
    ``cmd.exe`` runs: an ``&`` in a source's name would start a command. Never one of the current directory, which
    `shutil.which` searches first: a project could replace its user's tools."""
    if not name.lower().endswith((".exe", ".com")):
        name += ".exe"
    directories = [""] if os.path.dirname(name) else [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    return next((path for d in directories if os.path.isfile(path := os.path.join(d, name))), None)


def executable_name(path: str) -> str:
    """The file a program *path* is linked into: ``.exe`` is added on Windows (issue #223), as compilers do to a name
    without a suffix only (``-o prog`` writes ``prog.exe``, ``-o v1.2`` writes ``v1.2``)."""
    return path + ".exe" if os.name == "nt" and path and not path.lower().endswith(".exe") else path


def find_program(name: str) -> str | None:
    """The executable *name* runs, None without one (on Windows ``cpp`` is ``cpp.exe``, ``PreForM.py`` is
    ``PreForM.py.exe``)."""
    return _windows_executable(name) if os.name == "nt" else shutil.which(name)


def command_args(cmd):
    """
    The argument list running *cmd* (a list is returned as it is).

    On Windows a program whose name has a suffix (``PreForM.py``) is looked up as ``PreForM.py.exe``: the system adds
    ``.exe`` only to a name without one.
    """
    if not isinstance(cmd, str):
        return cmd
    args = split_command(cmd)
    if os.name == "nt" and args and "." in os.path.basename(args[0]):
        args[0] = find_program(args[0]) or args[0]
    return args


def not_started(args, err: OSError) -> tuple[int, str]:
    """(exit status, message) of a program that could not be started, as a shell reports them: 127 not found (the
    compiler is not on PATH: icx, nvc of another toolchain), 126 otherwise (not executable, the command too long)."""
    too_long = getattr(err, "winerror", None) == 206  # Windows reports it as a file not found
    if isinstance(err, FileNotFoundError) and not too_long:
        return 127, f"{args[0]}: command not found (is its toolchain loaded?)\n"
    return 126, f"{args[0]}: {err.strerror or err}\n"


def syswork(cmd, shell=False):
    """
    Function for executing system command 'cmd': for compiling and linking files.

    Parameters
    ----------
    cmd : str or list
      command to execute
    shell : {False}
      execute the command through the system shell, so that globs, pipes, redirections and command chains are
      interpreted; to be used only for commands written by the user, like the fobos rules
    """
    error = 0
    args = cmd if shell else command_args(cmd)
    try:
        output = subprocess.check_output(args, shell=shell, stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError as err:
        error = err.returncode
        output = err.output
    except OSError as err:
        error, message = not_started(args, err)
        output = message.encode()
    output = str(output, encoding="UTF-8", errors="replace")  # a compiler may echo a Latin-1 source line
    return [error, str(output)]


def syswork_steps(steps):
    """
    Run a sequence of compile steps for a single source file.

    Each step is a (cmd, cleanup_path_or_None) tuple. Steps are run in order;
    execution stops on the first non-zero exit code. If cleanup_path is set on
    a step, the file is removed with os.remove() after that step completes
    (regardless of success/failure).

    Returns [error, combined_output] matching the syswork contract.
    """
    combined_output = ""
    for cmd, cleanup in steps:
        error, output = syswork(cmd)
        combined_output += output
        if cleanup:
            with contextlib.suppress(OSError):
                os.remove(cleanup)
        if error:
            return [error, combined_output]
    return [0, combined_output]


def traverse_recursive(parsed_file, path=None):
    """
    The function traverse_recursive performs a yield-recursive traversing of pfile direct dependencies.
    """
    if path is None:
        path = list()
    path.append(parsed_file)
    yield path
    for dep in parsed_file.pfile_dep:
        if dep not in path:  # a cycle (reported by dependency_cycles) would recurse forever
            for path in traverse_recursive(dep, path):
                yield path
    if path:
        path.pop()


def dependency_closure(parsed_file):
    """
    Return parsed_file followed by all its direct and indirect dependencies, each once, in depth-first pre-order.

    The order is the one of ``unique_seq`` over the ends of the paths ``traverse_recursive`` yields (in a graph without
    cycles, self-dependencies aside, a file's first visit expands everything below it, so a later visit adds nothing;
    ``dependency_cycles`` reports every other cycle before the closures are built): that walk enumerates every
    path, whose number grows exponentially with the files that share dependencies (tens of millions for one file of a
    large project), while this one visits each file once.
    """
    closure = []
    seen = set()
    stack = [parsed_file]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        closure.append(current)
        # reversed, so that the first direct dependency is the next one popped (the recursive walk's order)
        stack.extend(dep for dep in reversed(current.pfile_dep) if dep not in seen)
    return closure


def unique_seq(seq):
    """
    The function unique_seq returns the input sequence removing duplicated elements but peserving the original order.
    """
    seen = set()
    seen_add = seen.add
    return [x for x in seq if x not in seen and not seen_add(x)]


def module_is_in(pfiles, module):
    """
    Find the parsed file containing the desidered module.

    Parameters
    ----------
    pfiles : list
      list of parsed files
    module : str
      module name

    Returns
    -------
    file_name : str
      name of file containing the module
    number : int
      number of file containing the module
    """
    file_name = ""
    number = -1
    for fnum, parsed_file in enumerate(pfiles):
        if parsed_file.module:
            for module_name in parsed_file.module_names:
                if module_name.lower() == module.lower():
                    file_name = parsed_file.name
                    number = fnum
                    break
    return file_name, number


def include_is_in(pfiles, include):
    """
    Function finding the parsed file containing the desidered include-file.

    Parameters
    ----------
    pfiles : list
      list of parsed files
    include : str
      include-file name

    Returns
    -------
    file_name : str
      name of file containing the include-file
    number : int
      number of file containing the include-file
    """
    file_name = ""
    number = -1
    # "sub/x.h" (a C include with a directory) matches a file whose path ends with it
    suffix = os.sep + os.path.normpath(include) if os.sep in include or "/" in include else None
    for fnum, parsed_file in enumerate(pfiles):
        if os.path.basename(parsed_file.name) == include or (
            suffix and (os.sep + os.path.normpath(parsed_file.name)).endswith(suffix)
        ):
            file_name = parsed_file.name
            number = fnum
            break
    return file_name, number


def dependency_hiearchy(builder, pfiles, print_w=None, force_compile=False):
    """
    Build parsed files hierarchy.

    Paramters
    ---------
    builder : Builder object
    pfiles : list
      list of ParsedFile objects
    print_w : function
      function for printing emphized warning message
    force_compile : {False}
      flag for forcing (re-)compiling of all dependency
    """
    if print_w is None:
        print_wm = print_fake
    else:
        print_wm = print_w

    # an include the preprocessor located (its linemarkers) is matched by path: the name is relative to the cwd
    by_path = {os.path.abspath(pfile.name): fnum for fnum, pfile in enumerate(pfiles)}
    # module name -> the file defining it (the last one, as module_is_in), looked up once per name (issue #218: the
    # linear scan per `use` and the walk of the include directories per unresolved module cost 1.5 s on 2531 files)
    modules = {}
    for fnum, pfile in enumerate(pfiles):
        if pfile.module:
            for module_name in pfile.module_names:
                modules[module_name.lower()] = fnum
    external_mods: set[str] = set()
    walked: list[str] = []
    # direct dependencies list used after for building indirect (complete) dependencies list
    for parsed_file in pfiles:
        parsed_file.pfile_dep = []
        for dep in parsed_file.dependencies:
            if dep.type == "module":
                fnum = modules.get(dep.name.lower(), -1)
                dep.file = pfiles[fnum].name if fnum > -1 else ""
                if fnum > -1:
                    if pfiles[fnum] not in parsed_file.pfile_dep:
                        parsed_file.pfile_dep.append(pfiles[fnum])
                else:
                    # no source defines it: a precompiled .mod in the include directories?
                    for dinc in builder.dinc[len(walked) :]:  # include directories added since (by includes)
                        walked.append(dinc)
                        external_mods.update(
                            os.path.splitext(filename)[0].lower()
                            for _, _, files in os.walk(dinc)
                            for filename in files
                            if os.path.splitext(filename)[1].lower() == ".mod"
                        )
                    fnum = 0 if dep.name.lower() in external_mods else -1
                    dep.external = fnum == 0
                    if fnum != 0:
                        print_wm(
                            "warning: the file '"
                            + parsed_file.name
                            + "' depends on '"
                            + dep.name
                            + "' that is unreachable"
                        )
                        # sys.exit(1)
            if dep.type == "submodule":  # the parent of a child submodule: same ancestor, compiled first
                for other in pfiles:
                    if other.submodule and dep.name.lower() in {n.lower() for n in other.submodule_names or []}:
                        dep.file = other.name
                        if other not in parsed_file.pfile_dep:
                            parsed_file.pfile_dep.append(other)
                        break
                else:
                    print_wm(
                        "warning: the file '" + parsed_file.name + "' depends on '" + dep.name + "' that is unreachable"
                    )
                continue
            if dep.type == "include" and dep.located:
                fnum = by_path.get(os.path.abspath(dep.name), -1)
                if fnum > -1:
                    dep.file = pfiles[fnum].name
                    pfiles[fnum].program = pfiles[fnum].module = pfiles[fnum].nomodlib = False
                    pfiles[fnum].include = True
                    if pfiles[fnum] not in parsed_file.pfile_dep:
                        parsed_file.pfile_dep.append(pfiles[fnum])
                else:
                    # outside the sources (an include directory, a library's headers): the preprocessor found it, so
                    # it is no unresolved dependency; its include directory is already among the flags
                    dep.external = True
                continue
            if dep.type == "include":
                dep.file, fnum = include_is_in(pfiles=pfiles, include=dep.name)
                if fnum > -1:
                    if pfiles[fnum] not in parsed_file.pfile_dep:
                        pfiles[fnum].program = False
                        pfiles[fnum].module = False
                        pfiles[fnum].nomodlib = False
                        pfiles[fnum].include = True
                        parsed_file.pfile_dep.append(pfiles[fnum])
                        # the directory the include is relative to: "sub/x.h" found as src/sub/x.h -> src
                        directory = os.path.dirname(pfiles[fnum].name)
                        for _ in range(os.path.normpath(dep.name).count(os.sep)):
                            directory = os.path.dirname(directory)
                        if directory not in builder.dinc:
                            builder.dinc.append(directory)
                else:
                    print_wm(
                        "warning: the file '" + parsed_file.name + "' depends on '" + dep.name + "' that is unreachable"
                    )
                    # sys.exit(1)
    cycles = dependency_cycles(pfiles)
    if cycles:
        for cycle in cycles:
            print_wm("error: circular dependency: " + " -> ".join(cycle))
        raise CircularDependency(cycles)
    object_names(pfiles, print_w=print_w)
    # indirect dependency list
    for parsed_file in pfiles:
        parsed_file.create_pfile_dep_all()
    # using the just created hiearchy for checking which files must be (re-)compiled
    external_mods = external_module_times(pfiles, builder.dinc)
    for parsed_file in pfiles:
        parsed_file.check_compile(obj_dir=builder.obj_dir, force_compile=force_compile, external_mods=external_mods)


def external_module_times(pfiles, include_dirs):
    """Modification times of the ``.mod`` files, found in *include_dirs*, of the modules the project uses but does not
    define (an installed library, a ``dependon`` project): {lower-case module name: newest mtime}.

    gfortran rewrites a ``.mod`` only when the module's interface changes, so a ``.mod`` newer than an object means
    the object was compiled against another interface.
    """
    names = {
        dep.name.lower() for pfile in pfiles for dep in pfile.dependencies if dep.type == "module" and not dep.file
    }
    times = {}
    for directory in include_dirs or []:
        for name in names:
            path = os.path.join(directory, name + ".mod")
            if os.path.isfile(path):
                times[name] = max(times.get(name, 0.0), os.path.getmtime(path))
    return times


# what a compiler compiles to an object (any case): another file FoBiS compiles (an .inc not listed as include
# extension) gives no object (gfortran takes it for linker input), so its name is left as it was
COMPILED_SUFFIXES = (
    ".f",
    ".for",
    ".fpp",
    ".fortran",
    ".f77",
    ".f90",
    ".f95",
    ".f03",
    ".f08",
    ".f2k",
    *C_SOURCE_EXTENSIONS,
)


def object_names(pfiles, print_w=None):
    """Give files named alike in several directories (``say_hello.f90`` in three dependencies) objects named after
    their path, ``crate_utils1_src_say_hello.f90.o``: an object is ``<obj_name>.o`` in one directory, and two files
    with one name compiled to the same object (each build overwrote the other's, and the second was taken for up to
    date). Only the files that collide are renamed, so every other object, and FoBiS's outputs, keep their names.
    Called by `dependency_hiearchy` once the included files are known (an ``x.inc`` is one only when a file includes
    it): ``x.F90`` and the ``x.inc`` it includes do not collide."""
    groups = {}
    for pfile in pfiles:
        if not pfile.include and pfile.extension.lower() in COMPILED_SUFFIXES:
            groups.setdefault(pfile.obj_name.lower(), []).append(pfile)  # lower: the Makefile export lowercases them
    for group in groups.values():
        if len(group) < 2:
            continue
        for pfile in group:
            relative = os.path.normpath(os.path.relpath(pfile.name)).replace(os.sep, "_").replace("..", "up")
            pfile.obj_name = relative.lstrip("._") or pfile.obj_name
        programs = [p for p in group if p.program]
        if len(programs) > 1 and print_w is not None and not getattr(programs[0], "named_alike_warned", False):
            programs[0].named_alike_warned = True  # dependency_hiearchy runs once per target
            print_w(
                "warning: programs "
                + ", ".join(p.name for p in programs)
                + " are named alike: built without a target or an output, the last overwrites the others"
            )


def _path_components(path: str) -> list[str]:
    return [
        part for part in os.path.normcase(os.path.normpath(path)).replace("\\", "/").split("/") if part not in ("", ".")
    ]


def dir_excluded(directory: str, exclude_dirs) -> bool:
    """Whether *directory* is under an ``exclude_dirs`` entry, matched by whole path components (issue #218).

    A relative entry matches wherever its components appear in a row in the directory's path (``docs`` matches
    ``src/dep/docs/x``, not ``src/mydocs``; ``FOSSIL/docs`` matches ``src/third_party/FOSSIL/docs``); an absolute
    entry, or one going up with ``..``, matches the directory and what is below it. Before, an entry matched as a
    substring of the path: ``nip`` excluded ``docs/snippets``.
    """
    parts = None
    absolute = None
    for entry in exclude_dirs or ():
        if not entry:
            continue
        wanted = _path_components(entry)
        if os.path.isabs(entry) or ".." in wanted:
            if absolute is None:
                absolute = os.path.normcase(os.path.abspath(directory))
            base = os.path.normcase(os.path.abspath(entry))
            if absolute == base or absolute.startswith(base.rstrip(os.sep) + os.sep):
                return True
            continue
        if not wanted:
            continue
        if parts is None:
            parts = _path_components(directory)
        size = len(wanted)
        if any(parts[start : start + size] == wanted for start in range(len(parts) - size + 1)):
            return True
    return False


def check_results(results, log=None, print_w=None):
    """
    Check the result of system commands exectution.

    Parameters
    ----------
    results : list
      list of exectuions results
    log : {False}
      bool for activate errors log saving
    print_w : {None}
      function for printing emphized warning message
    """
    if print_w is None:
        print_wm = print_fake
    else:
        print_wm = print_w

    if not all(v[1] == "" for v in results):
        for result in results:
            if result[1] != "":
                print_wm(result[1])
    if not all(v[0] == 0 for v in results):
        for result in results:
            if result[0] != 0:
                if print_w is None:  # with a printer it was printed above: written again, every error appeared twice
                    sys.stderr.write(result[1])
                if log:
                    with open(log, "a") as logerror:
                        logerror.writelines(result[1])
        raise BuildFailed([result[1] for result in results if result[0] != 0])


def auto_discover_src(root: str = ".") -> list[str]:
    """
    Apply convention-based source directory discovery.

    Checks ``src/``, ``source/``, and ``app/`` under *root* for Fortran source files.
    Returns a list of directories to use as scan roots, or an empty list if none found
    (caller should fall back to the current directory).

    Parameters
    ----------
    root : str
        Project root to search under [default: ``'.'``].

    Returns
    -------
    list[str]
        Directories containing Fortran sources (may be empty).
    """
    candidates = ["src", "source", "app"]
    found: list[str] = []
    for name in candidates:
        path = os.path.join(root, name)
        if os.path.isdir(path) and _has_fortran_sources(path):
            found.append(path)
    return found


def _has_fortran_sources(directory: str) -> bool:
    """Return True if *directory* contains at least one Fortran source file."""
    fortran_exts = {".f90", ".F90", ".f", ".F", ".f95", ".F95", ".f03", ".F03", ".f08", ".F08"}
    for _, _, files in os.walk(directory):
        for f in files:
            if os.path.splitext(f)[1] in fortran_exts:
                return True
    return False


def safe_mkdir(directory, print_w=None):
    """
    Create directory via safe checkings.

    Parameters
    ----------
    directory: str
      path of the directory to be created
    print_w : {None}
      function for printing emphized warning message
    """
    if print_w is None:
        print_wm = print_fake
    else:
        print_wm = print_w

    if os.path.exists(directory):
        if not os.path.isdir(directory):
            print_wm('Error: cannot create directory "' + directory + '", a file with the same name already exists!')
            sys.exit(1)
    else:
        os.makedirs(directory)
    return
