"""Pack the arm64 macOS frontend, its private libraries and notices."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import gzip
import subprocess
import sys
import tarfile

root = Path(__file__).resolve().parents[3]
build = root / "build/patina64/swift-macosx-arm64"


def git(repo, *args):
    return subprocess.check_output(["git", "-C", root / repo, *args], text=True).strip()


def main(output):
    notices = {
        "swift": "LICENSE.txt",
        "swift-syntax": "LICENSE.txt",
        "swift-experimental-string-processing": "LICENSE.txt",
        "cmark": "COPYING",
        "llvm-project": "llvm/LICENSE.TXT",
    }
    sources = {}
    files = {"bin/swift-frontend": build / "bin/swift-frontend",
             "bin/patina-swift-frontend": root / "swift/utils/patina/frontend.sh",
             "licenses/clang.txt": root / "llvm-project/clang/LICENSE.TXT"}
    for repo, notice in notices.items():
        if git(repo, "status", "--porcelain"):
            sys.exit(f"Dirty source tree: {repo}")
        sources[repo] = git(repo, "rev-parse", "HEAD")
        files[f"licenses/{repo}.txt"] = root / repo / notice
    library = "lib/swift/host/compiler"
    dylibs = sorted((build / library).glob("*.dylib"))
    if not dylibs:
        sys.exit("Missing compiler libraries")
    for path in dylibs:
        files[f"{library}/{path.name}"] = path
    checksums = []
    with open(output, "xb") as out, gzip.GzipFile(filename="", fileobj=out, mode="wb", mtime=0, compresslevel=3) as archive, tarfile.open(fileobj=archive, mode="w") as tar:
        def add(name, data):
            item = tarfile.TarInfo(name)
            item.mode = 0o755 if name.startswith("bin/") else 0o644
            item.size = len(data)
            tar.addfile(item, BytesIO(data))
            checksums.append(f"{sha256(data).hexdigest()}  {name}\n")
        for name, path in sorted(files.items()):
            add(name, path.read_bytes())
        add("revisions", "".join(f"{k} {v}\n" for k, v in sources.items()).encode())
        manifest = "".join(checksums).encode()
        add("SHA256SUMS", manifest)
    print("source", sources["swift"])
    print("manifest", sha256(manifest).hexdigest())
    print("archive", sha256(Path(output).read_bytes()).hexdigest())


if __name__ == "__main__":
    main(sys.argv[1])
