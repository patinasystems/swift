"""Compare the importer's actual module input with incremental and clean execution."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time

from initializer_fingerprint import SWITCH, run


def source(case, edited):
    enabled = "true" if edited and case.endswith("flag") else "false"
    word = "owl" if edited and case.endswith("set") else "fox"
    if case.startswith("direct"):
        members = f'''static let enabled: Bool = {enabled};
        static let words: Set<String> = ["{word}"]'''
    else:
        members = f'''static let enabled = flagValue()
        static let words = makeWords()
        private static func flagValue() -> Bool {{
            #if TEST_INACTIVE
            true
            #else
            {enabled}
            #endif
        }}
        private static func makeWords() -> Set<String> {{ ["{word}"] }}'''
    body = "2" if edited and case == "body" else "1"
    api = "String" if edited and case == "api" else "Bool"
    result = "String(readFlag())" if api == "String" else "readFlag()"
    serialized = "true" if edited and case == "inlinable" else "false"
    return f'''enum Gate {{
        {members}
        static func value() -> Int {{ {body} }}
    }}
    public func flag() -> {api} {{ {result} }}
    @inlinable public func serialized() -> Bool {{ {serialized} }}
    '''


def compile_library(cwd, flags, text):
    (cwd / "Gate.swift").write_text(text)
    started = time.monotonic()
    log = run(cwd, "swiftc", *flags, "-parse-as-library", "-module-name", "Producer",
              "-emit-module", "-emit-module-path", "Producer.swiftmodule", "-c",
              "-output-file-map", "map.json", "-disable-batch-mode", "-O", "-disable-cmo",
              "-no-whole-module-optimization", "-incremental", "-j1",
              "-driver-show-job-lifecycle", "-driver-show-incremental", "Gate.swift", "Reader.swift")
    jobs = re.findall(r"Starting Compiling (\w+)\.swift", log)
    if "Gate" not in jobs or "Disabling incremental" in log:
        raise RuntimeError(log)
    return {"seconds": round(time.monotonic() - started, 4), "jobs": jobs,
            "module": hashlib.sha256((cwd / "Producer.swiftmodule").read_bytes()).hexdigest()}


def client(cwd, api="Bool", reuse=False):
    swift = cwd / "Main.swift"
    swift.write_text(f'''import Producer
    @main struct Main {{
        static func main() {{
            let enabled: {api} = flag()
            print(enabled, contains("owl"), number(), serialized())
        }}
    }}
    ''')
    if api == "String":
        old = cwd / "Old.swift"
        old.write_text("import Producer\nlet _: Bool = flag()\n")
        rejected = subprocess.run(["swiftc", "-I", ".", "-typecheck", old.name],
                                  cwd=cwd, capture_output=True, text=True)
        if not rejected.returncode or "Bool" not in rejected.stderr or "String" not in rejected.stderr:
            raise RuntimeError("An incompatible importer must fail with a type error")

    def link(obj):
        run(cwd, "swiftc", "Gate.o", "Reader.o", obj, "-o", "app")
        return run(cwd, "./app")

    previous = link("Client.o") if reuse else None
    run(cwd, "swiftc", "-parse-as-library", "-I", ".", "-O", "-c", swift.name, "-o", "Client.o")
    fresh = link("Client.o")
    if reuse and previous != fresh:
        raise RuntimeError(f"Reused client returned {previous}, fresh client returned {fresh}")
    return fresh


def setup(cwd):
    cwd.mkdir()
    (cwd / "Reader.swift").write_text('''func readFlag() -> Bool { Gate.enabled }
    public func contains(_ word: String) -> Bool { Gate.words.contains(word) }
    public func number() -> Int { Gate.value() }
    ''')
    outputs = {"": {"swift-dependencies": "Producer.priors"}}
    for name in ("Gate", "Reader"):
        outputs[name + ".swift"] = {"object": name + ".o", "swift-dependencies": name + ".swiftdeps",
                                   "swiftmodule": name + "~partial.swiftmodule"}
    (cwd / "map.json").write_text(json.dumps(outputs))


def check(root, flags, case):
    live, clean = root / case, root / (case + "-clean")
    setup(live)
    setup(clean)
    before = source(case, False)
    after = source(case, True)
    stable = case in ("helper-flag", "helper-set", "body")
    api = "String" if case == "api" else "Bool"
    baseline = compile_library(live, flags, before)
    original = client(live)
    edit = compile_library(live, flags, after)
    result = client(live, api, reuse=stable)
    clean_build = compile_library(clean, flags, after)
    reference = client(clean, api)
    revert = compile_library(live, flags, before)
    restored = client(live, reuse=stable)
    expected = {"flag": "true false 1", "set": "false true 1",
                "body": "false false 2", "api": "false false 1",
                "inlinable": "false false 1"}[case.split("-")[-1]]
    expected += " true" if case == "inlinable" else " false"
    if original != "false false 1 false" or result != expected or result != reference or restored != original:
        raise RuntimeError(f"{case}: {original}, {result}, {reference}, {restored}")
    if edit["module"] != clean_build["module"]:
        raise RuntimeError(f"{case}: incremental and clean modules differ {edit}, {clean_build}")
    if (edit["module"] == baseline["module"]) != stable or revert["module"] != baseline["module"]:
        raise RuntimeError(f"{case}: unexpected module invalidation {baseline}, {edit}, {revert}")
    should_skip_reader = stable or (case == "direct-flag" and SWITCH in flags)
    if should_skip_reader and any(row["jobs"] != ["Gate"] for row in (edit, revert)):
        raise RuntimeError(f"{case}: unexpected reader job {edit}, {revert}")
    if case == "direct-flag" and SWITCH not in flags:
        if any("Reader" not in row["jobs"] for row in (edit, revert)):
            raise RuntimeError(f"{case}: missing control reader job {edit}, {revert}")
    return {"case": case, "stable_module": stable, "reused_client": stable, "result": result,
            "baseline": baseline, "edit": edit, "clean": clean_build, "revert": revert}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--frontend", type=Path, help="Packaged bin/patina-swift-frontend")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        flags = ["-module-cache-path", str(root / "cache")]
        if args.frontend:
            resource = Path(run(root, "xcrun", "-f", "swiftc")).parent.parent / "lib/swift"
            flags += ["-D", SWITCH, "-driver-use-frontend-path", str(args.frontend.resolve(strict=True)),
                      "-resource-dir", str(resource)]
        for case in ("direct-flag", "direct-set", "helper-flag", "helper-set", "body", "api", "inlinable"):
            record = check(root, flags, case)
            record["frontend"] = "adapter" if args.frontend else "system"
            print(json.dumps(record), flush=True)


if __name__ == "__main__":
    main()
