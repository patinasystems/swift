#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
root=$PWD
[[ "$(/usr/bin/uname -m)" == arm64 && -f swift/utils/patina/build-frontend.sh ]]
jobs=${PAT_JOB_CORES:-${JOBS:-6}}
[[ "$jobs" =~ ^[1-9][0-9]*$ ]]
if [[ $(xcodebuild -version | tail -1) != 'Build version 27A266a' ]]; then
  echo 'Use Xcode 27.0 (27A266a) for this compiler line.' >&2
  exit 1
fi

dependency() {
  local dir=$1 repo=$2 rev=$3
  if [[ ! -e "$dir" ]]; then
    git clone --depth 1 --single-branch --no-tags --branch swift-6.4.0-RELEASE "https://github.com/swiftlang/$repo.git" "$dir"
  fi
  if [[ $(git -C "$dir" rev-parse HEAD) != "$rev" || -n $(git -C "$dir" status --porcelain) ]]; then
    echo "Expected clean $dir at $rev" >&2
    exit 1
  fi
}
dependency cmark swift-cmark 924936d0427cb25a61169739a7660230bffa6ea6
dependency llvm-project llvm-project 903b9faaae5c43ecc9b7e33f8db9c94c7429374a
dependency swift-syntax swift-syntax 050f1a346fbbac0ca2cfb15a95274f7bd1cf0ccf
dependency swift-experimental-string-processing swift-experimental-string-processing bf9cd9a0cfb0481f0825509aeb81ff3135bac250

[[ -z $(git -C swift status --porcelain) ]] || { echo 'Commit Swift changes first.' >&2; exit 1; }
prefix="$root/host/usr"
tc=/Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr
build="$root/build/patina64/swift-macosx-arm64"
if [ ! -d "$prefix/bin" ]; then
  mkdir -p "$prefix/bin"
  ln -s "$tc/lib" "$prefix/lib"
  ln -s "$tc/share" "$prefix/share"
  for file in "$tc/bin/"*; do
    name=${file##*/}
    case "$name" in
      swift|swiftc) printf '#!/bin/sh\nexec "%s" "$@"\n' "$file" >"$prefix/bin/$name"; chmod 755 "$prefix/bin/$name" ;;
      swift-compatibility-symbols|swift-def-to-strings-converter|swift-serialize-diagnostics) ;;
      *) ln -s "$file" "$prefix/bin/$name";;
    esac
  done
  for name in swift-compatibility-symbols swift-def-to-strings-converter swift-serialize-diagnostics; do ln -s "$build/bin/$name" "$prefix/bin/$name"; done
fi
cd swift
opts=(
  --release --no-assertions --bootstrapping=hosttools --reconfigure
  --skip-build-osx --skip-build-benchmarks --skip-early-swift-driver
  --skip-build-compiler-rt --skip-build-clang-tools-extra --skip-build-lld
  --build-embedded-stdlib=false --extra-llvm-cmake-options=-DLLVM_INCLUDE_RUNTIMES=OFF
  --llvm-targets-to-build=AArch64 --enable-new-runtime-build=false
  --native-swift-tools-path="$prefix/bin"
  --extra-swift-cmake-options=-DCMAKE_Swift_COMPILER="$prefix/bin/swiftc"
  --extra-swift-cmake-options=-DSWIFT_APPEND_VC_REV=OFF
  --extra-swift-cmake-options=-DSWIFT_BUILD_REGEX_PARSER_IN_COMPILER=ON
  --build-subdir=patina64 --jobs="$jobs"
)
# Use build-script's release configuration without building unrelated Swift tools.
uv run --no-project python utils/build-script "${opts[@]}" --skip-build-swift
uv run --no-project python utils/build-script "${opts[@]}" --dry-run > "$root/plan-release.log" 2>&1
mkdir -p "$build"
uv run --no-project python - "$build" <<'PY'
from pathlib import Path
import shlex
import subprocess
import sys

lines = Path("../plan-release.log").read_text().splitlines()
commands = [shlex.split(line[2:]) for line in lines if line.startswith("+ env ") and "cmake -G Ninja" in line and "SWIFT_NATIVE_SWIFT_TOOLS_PATH" in line]
cmd, = commands
if Path(cmd[1]).name != "cmake":
    raise SystemExit("Unexpected Swift build configuration")
subprocess.run(cmd[1:], cwd=sys.argv[1], check=True)
PY
ninja -C "$build" -j "$jobs" swift-frontend
"$build/bin/swift-frontend" -version
