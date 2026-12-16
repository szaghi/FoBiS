#!/usr/bin/env bash
# install.sh: download a release of {{INSTALLER_NAME}} and install it, with the build system of your choice.
#
#   curl -fsSL https://github.com/{{INSTALLER_REPOSITORY}}/releases/latest/download/install.sh | bash -s -- [options]
#
# Usage: install.sh [--build fobis|fpm|cmake|make] [--fc FC | --gnu | --intel | --nvidia] [--prefix DIR]
#                   [--tag TAG] [--source DIR] [--deps] [--dry-run] [--uninstall] [--keep] [--verbose]
#                   [--version] [-h | --help]
#
#   --build B     the build system, among those the release ships (fobis, fpm, cmake, make): with one, it is used;
#                 with several and no --build, a menu on the terminal, else the first of fobis, fpm, cmake, make
#   --fc FC       the Fortran compiler, by name or path (default: $FC, else gfortran); --gnu, --intel and --nvidia
#                 are gfortran, ifx and nvfortran
#   --prefix DIR  where to install (default: ~/.local); per compiler: lib/<name>/<compiler-version>/ and
#                 include/<name>/<compiler-version>/, with lib/pkgconfig/<name>-<compiler-version>.pc and <name>.pc
#   --tag TAG     the release (default: the latest)
#   --source DIR  build a local tree instead of downloading a release
#   --deps        install the system packages the project needs (shown first; sudo on Linux)
#   --dry-run     download, detect and check, print what would be done, build nothing
#   --uninstall   remove what this script installed in --prefix (one compiler's install with --fc/--gnu/...; all
#                 otherwise)
#   --keep        keep the build directory (it is kept anyway when a stage fails)
#   --verbose     show the build output (otherwise it goes to a log, shown when a stage fails)
#   --version     print the installer's interface version
#
# Only the chosen build system is needed besides the compiler: FoBiS, when needed and missing, is installed in a
# private virtual environment under the prefix (python3 >= 3.11). The release tarball carries the project's
# dependencies, so CMake and make builds need neither FoBiS nor a network. No GitHub API call: the latest release is
# found by its redirect. Rendered by `fobis scaffold` from the project's fobos ([project], [installer]): do not edit,
# change the fobos and run `fobis scaffold sync`. Bash 3.2 compatible (macOS).
#
# Exit status: 0 done, 1 a stage failed (its name and the end of its log are shown), 2 a usage error.

set -euo pipefail

INSTALLER_VERSION=2

# ---- the project (fobis scaffold renders these from the fobos) ----------------------------------------------------
REPO='{{INSTALLER_REPOSITORY}}'         # owner/name on GitHub
NAME='{{INSTALLER_NAME}}'               # the release tarball is NAME-TAG.tar.gz
MODE_GNU='{{INSTALLER_MODE_GNU}}'       # the fobos mode of each compiler family (fobis builds)
MODE_INTEL='{{INSTALLER_MODE_INTEL}}'
MODE_NVIDIA='{{INSTALLER_MODE_NVIDIA}}'
PRE_RULE='{{INSTALLER_PRE}}'            # a fobos rule run before the build, any build system
CHECK_RULE='{{INSTALLER_CHECK}}'        # a fobos rule run after the install
APT_PACKAGES='{{INSTALLER_APT}}'        # system packages for --deps
BREW_PACKAGES='{{INSTALLER_BREW}}'
PKGCONFIG='{{INSTALLER_PKGCONFIG}}'     # true: write <name>.pc
MAKE_LIB='{{INSTALLER_MAKE_LIB}}'       # make builds without an install target: where the libraries and modules are
MAKE_MOD='{{INSTALLER_MAKE_MOD}}'
HEADERS='{{INSTALLER_HEADERS}}'         # files (globs) the project's users include: installed next to the modules
LIBS='{{INSTALLER_LIBS}}'               # more libraries (globs), installed next to the project's
REQUIRES='{{INSTALLER_REQUIRES}}'       # the pkg-config packages the library needs
SHARE_FILES='{{INSTALLER_SHARE}}'       # files and directories (globs) installed under share/
CMAKE_PACKAGE='{{INSTALLER_CMAKE}}'     # true: write a CMake package
FFLAGS_GNU='{{INSTALLER_FFLAGS_GNU}}'   # what a user's compile needs, per compiler family
FFLAGS_INTEL='{{INSTALLER_FFLAGS_INTEL}}'
FFLAGS_NVIDIA='{{INSTALLER_FFLAGS_NVIDIA}}'
case $(uname -s) in                     # per system: what a user's link needs, the fobos varsets of a fobis build
  Darwin)               LINK='{{INSTALLER_LINK_MACOS}}' VARSETS='{{INSTALLER_VARSET_MACOS}}' ;;
  MINGW*|MSYS*|CYGWIN*) LINK='{{INSTALLER_LINK_WINDOWS}}' VARSETS='{{INSTALLER_VARSET_WINDOWS}}' ;;
  *)                    LINK='{{INSTALLER_LINK_LINUX}}' VARSETS='{{INSTALLER_VARSET_LINUX}}' ;;
esac

# ---- messages -------------------------------------------------------------------------------------------------------
if [ -t 2 ]; then
  RED=$'\033[0;31m'; GREEN=$'\033[0;32m'; CYAN=$'\033[0;36m'; RESET=$'\033[0m'
else
  RED=''; GREEN=''; CYAN=''; RESET=''
fi
say()  { printf '%s\n' "${CYAN}[install]${RESET} $*" >&2; }
ok()   { printf '%s\n' "${GREEN}[ok]${RESET}      $*" >&2; }
usage_error() { printf '%s\n' "${RED}[error]${RESET}   $*" >&2; exit 2; }
die()  {
  printf '%s\n' "${RED}[error]${RESET}   $*" >&2
  if [ -n "${LOG:-}" ] && [ -s "${LOG}" ]; then
    printf '%s\n' "--- the end of ${LOG} ---" >&2; tail -n 40 "$LOG" >&2
    KEEP=1
  fi
  exit 1
}
usage() {
  cat <<USAGE
install.sh $INSTALLER_VERSION: download a release of $NAME and install it, with the build system of your choice.

  curl -fsSL https://github.com/$REPO/releases/latest/download/install.sh | bash -s -- [options]

  --build B     fobis, fpm, cmake or make, among those the release ships (default: the only one; else a menu on the
                terminal; else the first of fobis, fpm, cmake, make)
  --fc FC       the Fortran compiler (default: \$FC, else gfortran); --gnu, --intel, --nvidia: gfortran, ifx, nvfortran
  --prefix DIR  where to install (default: ~/.local), per compiler: lib/<name>/<compiler-version>/, include/...
  --tag TAG     the release (default: the latest)
  --source DIR  build a local tree instead of downloading a release
  --deps        install the system packages the project needs (shown first)
  --dry-run     detect and check, print what would be done, build nothing
  --uninstall   remove what this script installed (one compiler's with --fc/--gnu/...; all otherwise)
  --keep        keep the build directory        --verbose  show the build output
  --version     the installer's interface version
USAGE
}

# ---- arguments ------------------------------------------------------------------------------------------------------
BUILD=''; FC_ARG=''; PREFIX="${HOME}/.local"; TAG='latest'; SOURCE=''; DEPS=0; DRY_RUN=0; UNINSTALL=0; KEEP=0
VERBOSE=0
while [ $# -gt 0 ]; do
  case $1 in
    --build)     [ $# -ge 2 ] || usage_error "--build needs fobis, fpm, cmake or make"; BUILD=$2; shift 2 ;;
    --fc)        [ $# -ge 2 ] || usage_error "--fc needs a compiler"; FC_ARG=$2; shift 2 ;;
    --gnu)       FC_ARG=gfortran; shift ;;
    --intel)     FC_ARG=ifx; shift ;;
    --nvidia)    FC_ARG=nvfortran; shift ;;
    --prefix)    [ $# -ge 2 ] || usage_error "--prefix needs a directory"; PREFIX=$2; shift 2 ;;
    --tag)       [ $# -ge 2 ] || usage_error "--tag needs a tag"; TAG=$2; shift 2 ;;
    --source)    [ $# -ge 2 ] || usage_error "--source needs a directory"; SOURCE=$2; shift 2 ;;
    --deps)      DEPS=1; shift ;;
    --dry-run)   DRY_RUN=1; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    --keep)      KEEP=1; shift ;;
    --verbose)   VERBOSE=1; shift ;;
    --version)   echo "install.sh $INSTALLER_VERSION"; exit 0 ;;
    -h|--help)   usage; exit 0 ;;
    *)           usage_error "unknown option $1 (see --help)" ;;
  esac
done
case $BUILD in ''|fobis|fpm|cmake|make) ;; *) usage_error "--build $BUILD: fobis, fpm, cmake or make" ;; esac
case $PREFIX in /*) ;; *) PREFIX="$(pwd)/$PREFIX" ;; esac
LOWER_NAME=$(printf '%s' "$NAME" | tr '[:upper:]' '[:lower:]')

# ---- the compiler: family and version tag ---------------------------------------------------------------------------
FC_USED=${FC_ARG:-${FC:-gfortran}}
compiler_tag() { # family-version of $FC_USED, e.g. gnu-16.2.0
  local base family version
  base=$(basename "$FC_USED")
  case $base in
    nvfortran*|pgfortran*)  family=nvidia ;;   # before *gfortran*: pgfortran contains it
    *gfortran*)             family=gnu ;;
    ifx*|ifort*)            family=intel ;;
    *)                      family=${base%%[-.0-9]*} ;;
  esac
  if [ "$family" = gnu ]; then
    version=$("$FC_USED" -dumpfullversion 2>/dev/null || "$FC_USED" -dumpversion 2>/dev/null || true)
  else
    version=$("$FC_USED" --version 2>/dev/null | grep -Eo '[0-9]+(\.[0-9]+)+' | sed -n 1p || true)
  fi
  [ -n "$version" ] || version=unknown
  printf '%s %s\n' "$family" "$version"
}

# ---- uninstall ------------------------------------------------------------------------------------------------------
SHARE="$PREFIX/share/$LOWER_NAME"   # one directory per installed compiler, holding its manifest
other_manifests() { # the manifests of the project's other compilers: other_manifests MANIFEST
  local m
  for m in "$SHARE"/*/manifest; do if [ -f "$m" ] && [ "$m" != "$1" ]; then printf '%s\n' "$m"; fi; done
}
MANIFEST_HEADER='# the files of one staged install, relative to the prefix'
remove_install() { # remove the files one manifest lists, but those another compiler's install lists too (a build whose
  # layout is not per compiler), and the directories left empty: remove_install MANIFEST [replace]
  local f d dirs kept='' m tag='' own='' current="$PREFIX/lib/pkgconfig/$LOWER_NAME.pc" mine
  # <name>.pc is this install's: it must become another's (an install of another compiler keeps its own)
  mine="$PREFIX/lib/pkgconfig/$LOWER_NAME-$(basename "$(dirname "$1")").pc"
  if [ ! -f "$current" ] || [ ! -f "$mine" ] || [ "$(cat "$current")" != "$(cat "$mine")" ]; then mine=''; fi
  # a manifest of the first installers may list what another program wrote in the prefix meanwhile: replacing such an
  # install removes what is the project's beyond doubt, the rest is overwritten or stays
  if [ "${2:-}" = replace ] && [ "$(sed -n 1p "$1")" != "$MANIFEST_HEADER" ]; then own=1; fi
  dirs=$(grep / "$1" | sed 's|/[^/]*$||' | sort -ru)
  while IFS= read -r m; do
    [ -n "$m" ] || continue
    tag=$(basename "$(dirname "$m")")
    kept="$kept
$(cat "$m")
"
  done <<< "$(other_manifests "$1")"
  while IFS= read -r f; do
    case $f in ''|'#'*|/*|*..*) continue ;; esac    # the manifest lists paths relative to the prefix, nothing else
    if [ -n "$own" ]; then
      case $f in
        "lib/$LOWER_NAME/"*|"include/$LOWER_NAME/"*|"share/$LOWER_NAME/"*|"lib/pkgconfig/$LOWER_NAME.pc"|"lib/pkgconfig/$LOWER_NAME-"*.pc) ;;
        *) continue ;;
      esac
    fi
    case $kept in *"
$f
"*) continue ;; esac
    if [ "$DRY_RUN" = 1 ]; then echo "rm $PREFIX/$f"; else rm -f -- "$PREFIX/$f"; fi
  done < "$1"
  [ "$DRY_RUN" = 1 ] && return 0
  while IFS= read -r d; do                          # the directories left empty, and their parents while empty
    while [ -n "$d" ] && [ "$d" != . ] && rmdir -- "$PREFIX/$d" 2> /dev/null; do d=$(dirname "$d"); done
  done <<< "$dirs"
  if [ -n "$mine" ] && [ -n "$tag" ] && [ -f "$current" ] && [ -f "$PREFIX/lib/pkgconfig/$LOWER_NAME-$tag.pc" ]; then
    cp "$PREFIX/lib/pkgconfig/$LOWER_NAME-$tag.pc" "$current"
  fi
  return 0
}
if [ "$UNINSTALL" = 1 ]; then
  manifests=()
  if [ -n "$FC_ARG" ]; then
    command -v "$FC_USED" > /dev/null || usage_error "$FC_USED not found (needed to name the install to remove)"
    read -r family version <<< "$(compiler_tag)"; tag_dir="$SHARE/$family-$version"
    if [ -f "$tag_dir/manifest" ]; then manifests+=("$tag_dir/manifest"); fi
  else
    for m in "$SHARE"/*/manifest; do if [ -f "$m" ]; then manifests+=("$m"); fi; done
  fi
  [ ${#manifests[@]} -gt 0 ] || { say "nothing of $NAME installed in $PREFIX"; exit 0; }
  for m in "${manifests[@]}"; do
    say "removing the files listed in $m"
    remove_install "$m"
  done
  # the private FoBiS goes with the last install
  if [ "$DRY_RUN" = 0 ] && [ -f "$SHARE/venv/pyvenv.cfg" ] && [ -z "$(other_manifests '')" ]; then
    rm -rf -- "$SHARE/venv"
    rmdir -- "$SHARE" "$PREFIX/share" 2> /dev/null || true
  fi
  ok "$NAME removed from $PREFIX"
  exit 0
fi

# ---- the working directory and the log ------------------------------------------------------------------------------
WORK=$(mktemp -d "${TMPDIR:-/tmp}/install-$LOWER_NAME.XXXXXX")
WORK=$(cd "$WORK" && pwd -P)   # one spelling of it (macOS: TMPDIR ends in / and is below a symbolic link)
LOG="$WORK/install.log"
: > "$LOG"
cleanup() { if [ "$KEEP" = 1 ]; then say "build directory kept: $WORK"; else rm -rf -- "$WORK"; fi; }
trap cleanup EXIT
run() { # run a command of the current stage, its output in the log (or on the terminal with --verbose)
  printf '+ %s\n' "$*" >> "$LOG"
  if [ "$VERBOSE" = 1 ]; then "$@" 2>&1 | tee -a "$LOG"; return "${PIPESTATUS[0]}"; fi
  "$@" >> "$LOG" 2>&1
}

# ---- stage 1: the sources -------------------------------------------------------------------------------------------
if [ -n "$SOURCE" ]; then
  [ -d "$SOURCE" ] || usage_error "--source $SOURCE: not a directory"
  say "sources: $SOURCE"
  mkdir -p "$WORK/src"
  (cd "$SOURCE" && tar --exclude=./.git -cf - .) | (cd "$WORK/src" && tar -xf -) || die "copying $SOURCE failed"
  SRC="$WORK/src"
  [ "$TAG" = latest ] && TAG=local
else
  command -v curl > /dev/null || usage_error "curl not found (needed to download the release)"
  if [ "$TAG" = latest ]; then
    url=$(curl -fsSLI -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest") \
      || die "cannot reach https://github.com/$REPO/releases/latest"
    TAG=${url##*/}
    case $url in */releases/tag/*) ;; *) die "$REPO has no release yet ($url)" ;; esac
  fi
  tarball="$NAME-$TAG.tar.gz"
  say "downloading $REPO $TAG ($tarball)"
  run curl -fsSL -o "$WORK/$tarball" "https://github.com/$REPO/releases/download/$TAG/$tarball" \
    || die "the release $TAG of $REPO has no $tarball"
  run tar -xzf "$WORK/$tarball" -C "$WORK" || die "unpacking $tarball failed"
  SRC="$WORK/$NAME-$TAG"
  [ -d "$SRC" ] || die "$tarball does not unpack into $NAME-$TAG/"
fi
cd "$SRC"

# ---- stage 2: the build system --------------------------------------------------------------------------------------
available=()
[ -f fobos ] && available+=(fobis)
[ -f fpm.toml ] && available+=(fpm)
[ -f CMakeLists.txt ] && available+=(cmake)
{ [ -f makefile ] || [ -f Makefile ] || [ -f GNUmakefile ]; } && available+=(make)
[ ${#available[@]} -gt 0 ] || die "the sources ship no build system (fobos, fpm.toml, CMakeLists.txt, makefile)"
if [ -n "$BUILD" ]; then
  found=0; for b in "${available[@]}"; do [ "$b" = "$BUILD" ] && found=1; done
  [ "$found" = 1 ] || usage_error "--build $BUILD: $NAME ships ${available[*]} only"
elif [ ${#available[@]} -eq 1 ]; then
  BUILD=${available[0]}
elif (: < /dev/tty) 2> /dev/null && exec 3< /dev/tty; then
  { echo "$NAME can be built with:"; i=1; for b in "${available[@]}"; do echo "  $i) $b"; i=$((i + 1)); done
    printf 'Choose [1-%d, default 1]: ' "${#available[@]}"; } > /dev/tty
  read -r answer <&3 || answer=''
  exec 3<&-
  case $answer in ''|*[!0-9]*) answer=1 ;; esac
  [ "$answer" -ge 1 ] && [ "$answer" -le ${#available[@]} ] || answer=1
  BUILD=${available[$((answer - 1))]}
else
  BUILD=${available[0]} # the order: fobis, fpm, cmake, make
fi
say "build system: $BUILD (available: ${available[*]})"

# ---- stage 3: the toolchain -----------------------------------------------------------------------------------------
command -v "$FC_USED" > /dev/null || usage_error "the Fortran compiler $FC_USED was not found (--fc, --gnu, ...)"
read -r FAMILY FC_VERSION <<< "$(compiler_tag)"; FC_TAG="$FAMILY-$FC_VERSION"
LIBDIR="lib/$LOWER_NAME/$FC_TAG"; INCDIR="include/$LOWER_NAME/$FC_TAG"
say "compiler: $FC_USED ($FC_TAG); prefix: $PREFIX"
need_fobis=0
{ [ "$BUILD" = fobis ] || [ -n "$PRE_RULE" ] || [ -n "$CHECK_RULE" ]; } && need_fobis=1
case $BUILD in
  fpm)   command -v fpm > /dev/null || usage_error "fpm not found (https://fpm.fortran-lang.org), or choose --build among ${available[*]}" ;;
  cmake) command -v cmake > /dev/null || usage_error "cmake not found, or choose --build among ${available[*]}" ;;
  make)  command -v make > /dev/null || usage_error "make not found, or choose --build among ${available[*]}" ;;
esac
if [ "$need_fobis" = 1 ] && ! command -v fobis > /dev/null; then
  venv="$PREFIX/share/$LOWER_NAME/venv"
  if [ -x "$venv/bin/fobis" ]; then
    PATH="$venv/bin:$PATH"
  elif [ "$DRY_RUN" = 0 ]; then
    command -v python3 > /dev/null || usage_error "FoBiS is needed and python3 (>= 3.11) was not found to install it"
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
      || usage_error "FoBiS needs python3 >= 3.11 ($(python3 --version 2>&1))"
    say "installing FoBiS in $venv"
    run python3 -m venv "$venv" || die "creating the virtual environment $venv failed"
    run "$venv/bin/pip" install --quiet FoBiS.py || die "installing FoBiS failed"
    PATH="$venv/bin:$PATH"
  fi
fi
[ "$LINK" != '?' ] || die "$NAME does not say what to link on this system ([installer] link)"
case $FAMILY in
  gnu)    FFLAGS=$FFLAGS_GNU ;;
  intel)  FFLAGS=$FFLAGS_INTEL ;;
  nvidia) FFLAGS=$FFLAGS_NVIDIA ;;
  *)      FFLAGS='' ;;
esac
MODE=''
if [ "$BUILD" = fobis ]; then
  case $FAMILY in
    gnu)    MODE=$MODE_GNU ;;
    intel)  MODE=$MODE_INTEL ;;
    nvidia) MODE=$MODE_NVIDIA ;;
    *)      usage_error "no fobos mode for the compiler family $FAMILY: choose another --build or compiler" ;;
  esac
fi

# ---- stage 4: system packages ---------------------------------------------------------------------------------------
if [ "$DEPS" = 1 ]; then
  if [ "$(uname -s)" = Darwin ] && [ -n "$BREW_PACKAGES" ]; then
    say "system packages: brew install $BREW_PACKAGES"
    [ "$DRY_RUN" = 1 ] || brew install $BREW_PACKAGES || die "brew install failed"
  elif command -v apt-get > /dev/null && [ -n "$APT_PACKAGES" ]; then
    sudo=''; [ "$(id -u)" = 0 ] || sudo=sudo
    say "system packages: $sudo apt-get install -y $APT_PACKAGES"
    if [ "$DRY_RUN" = 0 ]; then
      if ! { $sudo apt-get update -q > /dev/null && $sudo apt-get install -y -q $APT_PACKAGES; }; then
        die "apt-get install failed"
      fi
    fi
  else
    say "no system package to install on this system"
  fi
fi

if [ "$DRY_RUN" = 1 ]; then
  say "dry run: would build $NAME $TAG with $BUILD${MODE:+ (mode $MODE)} and install it in $PREFIX/{$LIBDIR,$INCDIR}"
  exit 0
fi

# ---- stage 5: build and install -------------------------------------------------------------------------------------
# every build installs into a staging tree ($ROOT stands for the prefix); the prefix is written once everything is
# there, so a failed build changes nothing in it, and the manifest lists what this install put there and nothing else
# (not what the prefix already had, nor what another program writes in it meanwhile)
mkdir -p "$PREFIX" 2> /dev/null || true
if [ ! -d "$PREFIX" ]; then die "cannot write in the prefix $PREFIX"; fi
PREFIX=$(cd "$PREFIX" && pwd)   # no .. in it
ROOT="$WORK/stage$PREFIX"
mkdir -p "$ROOT"
staged() { (cd "$ROOT" && find . \( -type f -o -type l \) -print | sed 's|^\./||' | sort); }
export FC="$FC_USED"
if [ -n "$PRE_RULE" ]; then
  say "pre-build: fobis rule --ex $PRE_RULE"
  run fobis rule --ex "$PRE_RULE" || die "the pre-build rule $PRE_RULE failed"
fi
say "building and installing with $BUILD (log: $LOG)"
case $BUILD in
  fobis)
    # read whole, then searched: grep -q would close the pipe on a fobis still writing, an error under pipefail
    modes=$(fobis build --lmodes 2> /dev/null) || true
    grep -qw -- "$MODE" <<< "$modes" \
      || die "the fobos has no mode $MODE (set [installer] mode_$FAMILY to one of: fobis build --lmodes)"
    run fobis build --mode "$MODE" ${VARSETS:+--varset "$VARSETS"} --fc "$FC_USED" --track-build \
      || die "fobis build failed"
    run fobis install --mode "$MODE" --prefix "$ROOT" --lib "$LIBDIR" --include "$INCDIR" || die "fobis install failed"
    ;;
  fpm)
    run fpm install --profile release --compiler "$FC_USED" --prefix "$ROOT" --libdir "$LIBDIR" \
      --includedir "$INCDIR" || die "fpm install failed"
    ;;
  cmake)
    run cmake -S . -B "$WORK/cmake" -DCMAKE_BUILD_TYPE=Release -DCMAKE_Fortran_COMPILER="$FC_USED" \
      -DCMAKE_INSTALL_PREFIX="$PREFIX" -DCMAKE_INSTALL_LIBDIR="$LIBDIR" -DCMAKE_INSTALL_INCLUDEDIR="$INCDIR" \
      -DBUILD_TESTING=OFF || die "cmake configure failed"
    run cmake --build "$WORK/cmake" --parallel || die "cmake build failed"
    case $(uname -s) in
      MINGW*|MSYS*|CYGWIN*) run cmake --install "$WORK/cmake" --prefix "$ROOT" || die "cmake install failed" ;;
      *) run env DESTDIR="$WORK/stage" cmake --install "$WORK/cmake" || die "cmake install failed" ;;
    esac
    ;;
  make)
    if make -n install > /dev/null 2>&1; then
      run make FC="$FC_USED" || die "make failed"
      run make install FC="$FC_USED" PREFIX="$ROOT" prefix="$ROOT" || die "make install failed"
    elif [ -n "$MAKE_LIB" ]; then
      run make FC="$FC_USED" || die "make failed"
      mkdir -p "$ROOT/$LIBDIR" "$ROOT/$INCDIR"
      for f in "$MAKE_LIB"/lib*.a "$MAKE_LIB"/lib*.so*; do [ -e "$f" ] && cp -P "$f" "$ROOT/$LIBDIR/"; done
      for f in "${MAKE_MOD:-$MAKE_LIB}"/*.mod "${MAKE_MOD:-$MAKE_LIB}"/*.smod; do
        [ -e "$f" ] && cp "$f" "$ROOT/$INCDIR/"
      done
    else
      die "the makefile has no install target: declare [installer] make_lib (and make_mod) in the fobos"
    fi
    ;;
esac
# a build given the staging tree as its prefix may have written it in its own text files (pkg-config and CMake files,
# scripts) and symbolic links
from=$(printf '%s' "$ROOT" | sed 's/[][\.*^$|]/\\&/g'); to=$(printf '%s' "$PREFIX" | sed 's/[\\&|]/\\&/g')
staged > "$WORK/texts"
while IFS= read -r f; do
  if [ -L "$ROOT/$f" ]; then
    d=$(readlink "$ROOT/$f")
    case $d in "$ROOT"/*) ln -sf "$PREFIX${d#"$ROOT"}" "$ROOT/$f" || die "relocating $f failed" ;; esac
    continue
  fi
  LC_ALL=C grep -qF -- "$ROOT" "$ROOT/$f" || continue
  if [ "$(LC_ALL=C tr -d '\000' < "$ROOT/$f" | wc -c)" -ne "$(wc -c < "$ROOT/$f")" ]; then
    say "warning: $f holds the path of the build directory, which will not exist"   # a binary: it cannot be edited
    continue
  fi
  if ! { LC_ALL=C sed "s|$from|$to|g" "$ROOT/$f" > "$WORK/text" && cat "$WORK/text" > "$ROOT/$f"; }; then
    die "relocating $f failed"
  fi
done < "$WORK/texts"

# ---- stage 5b: the project's other files: headers, libraries, data ----------------------------------------------------
# the files of the sources matching the patterns of an [installer] key, one per line; a pattern matching nothing is an
# error, or skipped with "optional" (but all of them): matches KEY PATTERNS [optional]
matches() {
  local pattern f found any=0 patterns
  read -r -a patterns <<< "$2"   # split on blanks; the globs are expanded below, in the sources
  for pattern in "${patterns[@]}"; do
    found=0
    for f in $pattern; do
      if [ -e "$f" ]; then found=1; any=1; printf '%s\n' "$f"; fi
    done
    [ "$found" = 1 ] || [ "${3:-}" = optional ] || die "[installer] $1: $pattern matches no file of the sources"
  done
  [ "$any" = 1 ] || die "[installer] $1: $2 matches no file of the sources"
}
staged > "$WORK/new"
installed() { awk -F/ -v b="${1##*/}" '$NF == b {found = 1} END {exit !found}' "$WORK/new"; }   # by the build itself
# a build that does not install the headers itself (FoBiS, fpm and make install modules only) gets them in every
# directory it installed module files in, so the -I of the pkg-config file finds them
if [ -n "$HEADERS" ]; then
  moddirs=$(grep -E '\.s?mod$' "$WORK/new" | sed -e '/\//!s|.*|.|' -e 's|/[^/]*$||' | sort -u)
  [ -n "$moddirs" ] || die "[installer] headers: the build installed no module file to put them next to"
  matches headers "$HEADERS" > "$WORK/matches"
  while IFS= read -r f; do
    if [ ! -f "$f" ] || installed "$f"; then continue; fi
    for d in $moddirs; do cp "$f" "$ROOT/$d/" || die "installing $f failed"; done
  done < "$WORK/matches"
fi
# the libraries of a pre rule (some exist on one system only)
if [ -n "$LIBS" ]; then
  matches libs "$LIBS" optional > "$WORK/matches"
  cp "$WORK/matches" "$WORK/libraries"
  mkdir -p "$ROOT/$LIBDIR"
  while IFS= read -r f; do
    if [ ! -f "$f" ] || installed "$f"; then continue; fi
    d=$(readlink "$f" || true)   # a link to another of these libraries stays one (libx.so -> libx.so.1)
    if [ -n "$d" ] && grep -qxF -- "$(dirname "$f")/$d" "$WORK/libraries"; then
      cp -P "$f" "$ROOT/$LIBDIR/" || die "installing $f failed"
    else
      cp "$f" "$ROOT/$LIBDIR/" || die "installing $f failed"
    fi
  done < "$WORK/matches"
fi
# the data files, each under its own name
if [ -n "$SHARE_FILES" ]; then
  data="$ROOT/share/$LOWER_NAME/$FC_TAG"
  matches share "$SHARE_FILES" > "$WORK/matches"
  mkdir -p "$data"
  while IFS= read -r f; do
    f=${f%/}
    if [ -e "$data/${f##*/}" ] || [ "${f##*/}" = manifest ]; then
      die "[installer] share: $f: another file is installed as share/$LOWER_NAME/$FC_TAG/${f##*/}"
    fi
    cp -R -L "$f" "$data/" || die "installing $f failed"
  done < "$WORK/matches"
fi

# ---- stage 6: pkg-config and CMake ------------------------------------------------------------------------------------
staged > "$WORK/new"
libdirs=''; incdirs=''; libs=''; first=''
collect() { # where the build put the libraries and the modules (fpm ignores --includedir for modules; CMake projects
  # install them in subdirectories of their own): every such directory (libdirs, incdirs), and the libraries in link
  # order (libs: -l options)
  local f d l a b names sorted word
  grep -E '(^|/)lib[^/]*\.(a|so[.0-9]*|dylib)$' "$WORK/new" | grep -v "^share/" | sort -u > "$WORK/libs" || true
  grep -E '\.s?mod$' "$WORK/new" | sort -u > "$WORK/mods" || true
  while IFS= read -r f; do
    d=$(dirname "$f"); case " $libdirs " in *" $d "*) ;; *) libdirs="$libdirs $d" ;; esac
    l=$(basename "$f"); l=${l#lib}; l=${l%%.*}
    case " $first $libs " in *" -l$l "*) continue ;; esac
    if [ "$(printf '%s' "$l" | tr '[:upper:]' '[:lower:]')" = "$LOWER_NAME" ]; then first="-l$l"; else libs="$libs -l$l"; fi
  done < "$WORK/libs"
  while IFS= read -r f; do
    d=$(dirname "$f"); case " $incdirs " in *" $d "*) ;; *) incdirs="$incdirs $d" ;; esac
  done < "$WORK/mods"
  # static archives must come before the ones they need: order them by their symbols (nm), dependents first
  # (tsort; POSIX, on Linux and macOS); without nm or tsort, the project's library first, then the others
  names=$(echo "$first $libs" | sed 's/-l//g')
  if command -v nm > /dev/null && command -v tsort > /dev/null && [ "$(echo "$names" | wc -w)" -gt 1 ]; then
    : > "$WORK/pairs"
    while IFS= read -r f; do
      l=$(basename "$f"); l=${l#lib}; l=${l%%.*}
      nm -g "$ROOT/$f" 2> /dev/null | awk '$1 == "U" {print $2 > "'"$WORK"'/und.tmp"} NF == 3 && $2 != "U" {print $3}' \
        | sort -u > "$WORK/def.$l" || true
      sort -u "$WORK/und.tmp" > "$WORK/und.$l" 2> /dev/null || : > "$WORK/und.$l"; rm -f "$WORK/und.tmp"
    done < "$WORK/libs"
    for a in $names; do
      echo "$a $a" >> "$WORK/pairs"
      for b in $names; do
        [ "$a" != "$b" ] && [ -n "$(comm -12 "$WORK/und.$a" "$WORK/def.$b" | sed -n 1p)" ] && echo "$a $b" >> "$WORK/pairs"
      done
    done
    sorted=$(tsort "$WORK/pairs" 2> /dev/null || true)
    if [ "$(echo "$sorted" | wc -w)" -eq "$(echo "$names" | wc -w)" ]; then
      first=''; libs=''; for l in $sorted; do libs="$libs -l$l"; done
    fi
  fi
  libs="$first$libs"; libs=${libs# }
  names=" $libs "
  for word in $LINK; do   # [installer] link, without the libraries installed here
    case $word in -l*) case $names in *" $word "*) continue ;; esac ;; esac
    libs="${libs:+$libs }$word"
  done
}
collect

if [ "$PKGCONFIG" = true ] && ! grep -qx "lib/pkgconfig/$LOWER_NAME.pc" "$WORK/new"; then
  pcdir="$ROOT/lib/pkgconfig"
  pc="$pcdir/$LOWER_NAME-$FC_TAG.pc"
  lflags=''; for d in $libdirs; do lflags="$lflags -L\${prefix}/$d"; done
  cflags=''; for d in $incdirs; do cflags="$cflags -I\${prefix}/$d"; done
  mkdir -p "$pcdir"
  {
    echo "prefix=$PREFIX"
    echo ""
    echo "Name: $LOWER_NAME"
    echo "Description: $NAME built by $FC_USED $FC_VERSION"
    echo "Version: ${TAG#v}"
    if [ -n "$REQUIRES" ]; then echo "Requires: $REQUIRES"; fi
    echo "Libs:$lflags${libs:+ $libs}"
    echo "Cflags:$cflags${FFLAGS:+ $FFLAGS}"
  } > "$pc"
  cp "$pc" "$pcdir/$LOWER_NAME.pc"
fi

# a CMake package, unless the build installed the project's own: find_package(<name>) gives the target <name>::<name>,
# with the same directories, libraries and flags as the pkg-config file
write_cmake_package() {
  local dir="$ROOT/lib/cmake/$LOWER_NAME-$FC_TAG" id version incs='' ldirs='' list='' d word needs
  case $(basename "$FC_USED") in
    nvfortran*)          id=NVHPC ;;
    pgfortran*)          id=PGI ;;
    *gfortran*)          id=GNU ;;
    ifx*)                id=IntelLLVM ;;
    ifort*)              id=Intel ;;
    *)                   id='' ;;
  esac
  [ "$FC_VERSION" != unknown ] || id=''
  version=${TAG#v}
  case $version in [0-9]*) ;; *) version=$(head -n 1 VERSION 2> /dev/null || true); version=${version#v} ;; esac
  case $version in [0-9]*) ;; *) version=0.0.0 ;; esac
  for d in $incdirs; do incs="$incs;\${_${LOWER_NAME}_prefix}/$d"; done
  for d in $libdirs; do ldirs="$ldirs;\${_${LOWER_NAME}_prefix}/$d"; done
  for word in $libs; do list="$list;$word"; done
  needs=$(printf '%s' "$REQUIRES" | sed -E -e 's/ *(>=|<=|=|<|>) */\1/g' -e 's/,/ /g')
  mkdir -p "$dir"
  {
    echo "# $NAME $version built by $FC_USED $FC_VERSION ($FC_TAG), written by install.sh: the target $LOWER_NAME::$LOWER_NAME"
    if [ -n "$needs" ]; then
      echo "include(CMakeFindDependencyMacro)"
      echo "find_dependency(PkgConfig)"
      echo "pkg_check_modules(${LOWER_NAME}_requires QUIET IMPORTED_TARGET $needs)"
      echo "if(NOT ${LOWER_NAME}_requires_FOUND)"
      echo "  set(\${CMAKE_FIND_PACKAGE_NAME}_FOUND FALSE)"
      echo "  set(\${CMAKE_FIND_PACKAGE_NAME}_NOT_FOUND_MESSAGE \"$LOWER_NAME needs the pkg-config packages: $needs\")"
      echo "  return()"
      echo "endif()"
    fi
    echo "get_filename_component(_${LOWER_NAME}_prefix \"\${CMAKE_CURRENT_LIST_DIR}/../../..\" ABSOLUTE)"
    echo "if(NOT TARGET $LOWER_NAME::$LOWER_NAME)"
    echo "  add_library($LOWER_NAME::$LOWER_NAME INTERFACE IMPORTED)"
    echo "  set_target_properties($LOWER_NAME::$LOWER_NAME PROPERTIES"
    echo "    INTERFACE_INCLUDE_DIRECTORIES \"${incs#;}\""
    echo "    INTERFACE_LINK_DIRECTORIES \"${ldirs#;}\""
    echo "    INTERFACE_LINK_LIBRARIES \"${list#;}${needs:+;PkgConfig::${LOWER_NAME}_requires}\""
    echo "    INTERFACE_COMPILE_OPTIONS \"${FFLAGS:+\$<\$<COMPILE_LANGUAGE:Fortran>:SHELL:$FFLAGS>}\")"
    echo "endif()"
    echo "unset(_${LOWER_NAME}_prefix)"
  } > "$dir/$LOWER_NAME-config.cmake"
  {
    echo "# for a project built by the same Fortran compiler only: a module file works with the compiler that wrote it"
    echo "set(PACKAGE_VERSION \"$version\")"
    if [ -n "$id" ]; then
      echo "if(NOT CMAKE_Fortran_COMPILER_ID STREQUAL \"$id\" OR NOT CMAKE_Fortran_COMPILER_VERSION VERSION_EQUAL \"$FC_VERSION\")"
      echo "  set(PACKAGE_VERSION \"$version, for $FC_TAG and not for \${CMAKE_Fortran_COMPILER_ID} \${CMAKE_Fortran_COMPILER_VERSION}\")"
      echo "  set(PACKAGE_VERSION_UNSUITABLE TRUE)"
      echo "  return()"
      echo "endif()"
    fi
    echo "if(NOT PACKAGE_FIND_VERSION VERSION_GREATER PACKAGE_VERSION)"
    echo "  set(PACKAGE_VERSION_COMPATIBLE TRUE)"
    echo "  if(PACKAGE_FIND_VERSION VERSION_EQUAL PACKAGE_VERSION)"
    echo "    set(PACKAGE_VERSION_EXACT TRUE)"
    echo "  endif()"
    echo "endif()"
  } > "$dir/$LOWER_NAME-config-version.cmake"
}
if [ "$CMAKE_PACKAGE" = true ] \
  && ! grep -qiE "(^|/)$LOWER_NAME(-config|config)\.cmake$" "$WORK/new"; then
  write_cmake_package
fi
if [ -n "$REQUIRES" ] && command -v pkg-config > /dev/null && ! pkg-config --exists "$REQUIRES" 2> /dev/null; then
  say "$NAME needs the pkg-config packages $REQUIRES: pkg-config does not find them (PKG_CONFIG_PATH)"
fi

# ---- stage 7: the prefix, the manifest, the check -------------------------------------------------------------------
manifest="$SHARE/$FC_TAG/manifest"
staged > "$WORK/new"
while IFS= read -r f; do   # before anything is removed
  d="$PREFIX/$(dirname "$f")"
  mkdir -p "$d" 2> /dev/null || true
  if [ ! -d "$d" ] || [ ! -w "$d" ]; then die "cannot write in $d"; fi
done < "$WORK/new"
if [ -f "$manifest" ]; then
  say "replacing the previous $FC_TAG install"
  remove_install "$manifest" replace
fi
mkdir -p "$(dirname "$manifest")"
{ echo "$MANIFEST_HEADER"; cat "$WORK/new"; echo "share/$LOWER_NAME/$FC_TAG/manifest"; } > "$manifest"   # first: what a failed copy leaves is removable
while IFS= read -r f; do
  d="$PREFIX/$(dirname "$f")"
  if ! { mkdir -p "$d" && rm -f -- "$PREFIX/$f" && cp -P -p "$ROOT/$f" "$PREFIX/$f"; }; then
    die "installing $f in $PREFIX failed"
  fi
done < "$WORK/new"
if [ -n "$CHECK_RULE" ]; then
  say "check: fobis rule --ex $CHECK_RULE"
  export PREFIX PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
  run fobis rule --ex "$CHECK_RULE" || die "the check $CHECK_RULE failed"
fi

ok "$NAME $TAG installed in $PREFIX ($(grep -vc '^#' "$manifest") files; $LIBDIR, $INCDIR)"
if [ "$PKGCONFIG" = true ]; then
  echo "  use it: PKG_CONFIG_PATH=$PREFIX/lib/pkgconfig pkg-config --cflags --libs $LOWER_NAME-$FC_TAG" >&2
fi
echo "  remove it: install.sh --uninstall --prefix $PREFIX --fc $FC_USED" >&2
