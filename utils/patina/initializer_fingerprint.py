"""Compare linked incremental and clean Swift builds in fresh per-case directories."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import time


CASES = {
    "typed": "static let flag: Bool = VALUE",
    "inferred": "static let flag = VALUE",
    "expression": "static let flag: Bool = VALUE && true",
    "attributed": "@usableFromInline static let flag: Bool = VALUE",
    "bundle": "static let flag: Bool = VALUE",
    "bundle_inferred": "static let flag = VALUE",
    "bundle_conditional": "static let flag: Bool = VALUE",
    "bundle_conditional_inferred": "static let flag = VALUE",
    "bundle_conditional_published": "@usableFromInline static let flag: Bool = VALUE",
    "multiple": "static let flag: Bool = VALUE, companion = true",
    "signature": "static let flag: TYPE = VALUE",
    "helper": "static let flag: Bool = compute(); private static func compute() -> Bool { VALUE }",
}
FILES = ["Gate", "Reader", "Other", "Main"]
SWITCH = "PATINA_EXPERIMENT_BOOL_FINGERPRINT"


def run(cwd, *args):
    result = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    if result.returncode:
        raise RuntimeError(f"{shlex.join(map(str, args))}\n{result.stdout}")
    return result.stdout.strip()


def sources(root, case, edited):
    flag = CASES[case].replace("VALUE", "true" if edited else "false")
    flag = flag.replace("TYPE", "Swift.Bool" if edited else "Bool")
    prefix = ""
    if case.startswith("bundle"):
        prefix = "import Foundation\n"
        if not edited:
            flag = flag.replace("false", 'Bundle.main.bundleIdentifier == "invalid.probe"')
    if case.startswith("bundle_conditional"):
        flag = "\n#if PATINA_FIXTURE_INACTIVE\nstatic let flag = true\n#else\n" + flag + "\n#endif\n"
    (root / "Gate.swift").write_text(
        prefix + "enum Gate { static let other = 7; " + flag + " }\n")
    if (root / "Reader.swift").exists():
        return
    (root / "Reader.swift").write_text("func readFlag() -> Bool { Gate.flag }\n")
    (root / "Other.swift").write_text("func readOther() -> Int { Gate.other }\n")
    (root / "Main.swift").write_text(
        "public func exported() -> Bool { readFlag() }\n"
        "@main struct Entry { static func main() { print(readFlag(), readOther()) } }\n")
    (root / "Client.swift").write_text("import Probe\nlet _: Bool = exported()\n")
    outputs = {"": {"swift-dependencies": "module.priors"}}
    for name in FILES:
        outputs[name + ".swift"] = {"object": name + ".o",
                                    "swift-dependencies": name + ".swiftdeps",
                                    "swiftmodule": name + "~partial.swiftmodule"}
    (root / "map.json").write_text(json.dumps(outputs))


def build(root, flags):
    start = time.monotonic()
    log = run(root, "swiftc", *flags, "-parse-as-library", "-module-name", "Probe",
              "-emit-module", "-emit-module-path", "Probe.swiftmodule", "-c",
              "-output-file-map", "map.json", "-disable-batch-mode", "-O",
              "-disable-cmo", "-no-whole-module-optimization", "-incremental",
              "-j1", "-driver-show-incremental", "-driver-show-job-lifecycle",
              *[name + ".swift" for name in FILES])
    compile_time = time.monotonic() - start
    jobs = re.findall(r"Starting Compiling (\w+)\.swift", log)
    if not jobs or "Disabling incremental" in log:
        raise RuntimeError(log)
    objects = [name + ".o" for name in FILES]
    run(root, "swiftc", *objects, "-o", "app")
    linked_time = time.monotonic() - start
    run(root, "swiftc", "-typecheck", "-I", ".", "Client.swift")
    hashes = {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
              for name in [*objects, "Probe.swiftmodule"]}
    return {"jobs": jobs, "compile_s": round(compile_time, 3),
            "linked_s": round(linked_time, 3), "output": run(root, "./app")}, hashes, log


def trial(root, case, flags, expect_probe):
    dirty, clean = root / case, root / (case + "-clean")
    dirty.mkdir()
    clean.mkdir()
    sources(dirty, case, False)
    before, original, _ = build(dirty, flags)
    sources(dirty, case, True)
    edit, updated, log = build(dirty, flags)
    sources(clean, case, True)
    reference, _, _ = build(clean, flags)
    sources(dirty, case, False)
    restored, reverted, revert_log = build(dirty, flags)
    if (before["output"] != "false 7" or edit["output"] != reference["output"]
            or reference["output"] != "true 7" or restored["output"] != before["output"]):
        raise RuntimeError(f"stale code in {case}: {before}, {edit}, {reference}, {restored}")
    skipped = case == "helper" or (expect_probe and case in ("typed", "bundle", "bundle_conditional"))
    expected = ["Gate"] if skipped else ["Gate", "Other", "Reader"]
    for row, trace in ((edit, log), (restored, revert_log)):
        if sorted(row["jobs"]) != expected:
            raise RuntimeError(f"unexpected scheduling in {case}: {row}\n{trace}")
    changed = [name for name in updated if original[name] != updated[name]]
    # The Apple module writer still fingerprints initializers. Only a helper
    # function body stays opaque to both frontends.
    expected_changes = ["Gate.o"] if case == "helper" else ["Gate.o", "Probe.swiftmodule"]
    if changed != expected_changes or reverted["Probe.swiftmodule"] != original["Probe.swiftmodule"]:
        raise RuntimeError(f"unexpected artifact change in {case}: {changed}")
    return {"case": case, "edit": edit, "clean": reference, "revert": restored, "changed": changed}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--frontend", type=Path, help="Packaged bin/patina-swift-frontend adapter")
    parser.add_argument("--expect-probe", action="store_true")
    parser.add_argument("--switch-off", action="store_true")
    parser.add_argument("--case", choices=CASES, action="append")
    args = parser.parse_args()
    if args.expect_probe and (args.switch_off or not args.frontend):
        parser.error("--expect-probe requires the candidate frontend and the switch")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        flags = ["-module-cache-path", str(root / "cache")]
        if not args.switch_off:
            flags += ["-D", SWITCH]
        if args.frontend:
            frontend = args.frontend.resolve(strict=True)
            resource = Path(run(root, "xcrun", "-f", "swiftc")).parent.parent / "lib/swift"
            flags += ["-driver-use-frontend-path", str(frontend), "-resource-dir", str(resource)]
        print(json.dumps({"frontend": str(args.frontend or "system"),
                          "switch": not args.switch_off, "expect_probe": args.expect_probe,
                          "driver": run(root, "swiftc", "-version")}), flush=True)
        for case in args.case or CASES:
            print(json.dumps(trial(root, case, flags, args.expect_probe)), flush=True)


if __name__ == "__main__":
    main()
