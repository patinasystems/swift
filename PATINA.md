# Patina Swift 6.4

This maintenance branch starts at [swift-6.4.0-RELEASE](https://github.com/swiftlang/swift/commit/b8189d766d86ad7fc8106787d6ce9e402f38dd72). Keep the upstream release history intact. The fork's main branch contains separate compiler research. Consumers should pin a tested commit on this branch and the digest of their own binary package.

## Scope

The frontend uses the usual parser unless the driver passes `-D PATINA_EXPERIMENT_BOOL_FINGERPRINT`. In an unattributed top-level enum the experiment can omit an explicitly typed static Bool constant's initializer from the member fingerprint. The supported initializer expressions are Boolean literals and simple name or member comparisons with string literals. The compiler still parses, checks and emits the initializer. The separate Xcode module writer still records it, so downstream modules may rebuild. Inferred types, attributes, other expressions and multiple bindings remain conservative.

The experiment is for local incremental compilation with cross-module optimization disabled. Syntactic eligibility does not establish semantic safety in every Swift program. In particular, overloaded operators, shadowed types, macros, serialized bodies and changes to client visibility require further testing. Do not use this build for distribution. The adapter sends only `-frontend -c` object jobs to the fork, removing the Apple-only `-stack-check` argument for those jobs. Xcode handles separate module emission and driver queries. The two frontends cannot in general read each other's serialized modules. Use a driver configuration with separate module emission. The driver, SDK, standard library and runtime come from Xcode.

## Build and qualify

Use a dedicated directory on an Apple silicon Mac with Xcode 27.0 build 27A266a, CMake, Ninja, uv and Git. Check out the project as `swift`. The build script checks out pinned sibling dependencies and uses a local host-tools prefix. The first build compiles LLVM and Clang. Later builds reuse that build directory. Use a fresh directory when changing Xcode or the release base.

```sh
git clone --branch patina/swift-6.4 --single-branch --depth=1 https://github.com/patinasystems/swift.git swift
JOBS=8 bash swift/utils/patina/build-frontend.sh
uv run --no-project python swift/utils/patina/package.py frontend.tar.gz
mkdir frontend && tar -xzf frontend.tar.gz -C frontend
(cd frontend && shasum -a 256 -c SHA256SUMS)
test_script=swift/utils/patina/initializer_fingerprint.py
uv run --no-project python "$test_script"
uv run --no-project python "$test_script" --frontend frontend/bin/patina-swift-frontend --switch-off
uv run --no-project python "$test_script" --frontend frontend/bin/patina-swift-frontend --expect-probe
uv run --no-project python swift/utils/patina/module_emission.py
uv run --no-project python swift/utils/patina/module_emission.py --frontend frontend/bin/patina-swift-frontend
```

The harness links and executes each fixture after an edit, compares against a clean build and reverts the edit. It checks scheduled jobs, changed artifacts and a fresh Apple Swift client importing the emitted module after every build. Always validate a real incremental target with the consuming Xcode driver as well. When cutting a new version, record the source commit, archive and manifest digests, the Xcode build and the qualification results. Publish a new version instead of replacing an existing artifact. Roll back by selecting the previous verified pin or the Apple frontend.

The module emission check compares the actual bytes of the imported module. It relinks previously compiled clients when a private helper or ordinary body changes, then recompiles the client and checks both results against a clean build and a revert. The static values still initialize once. A direct initializer, a changed public return type and an edited `@inlinable` body must all change the module in this configuration. The old typed client must fail after the return type changes. Run both modes when changing the adapter or compiler. These checks cover specific fixtures, so keep the normal dependency checks for other code.
