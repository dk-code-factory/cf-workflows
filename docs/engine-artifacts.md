# Local immutable engine artifact cache

`scripts.engine_artifacts.build_once` provides a small build-cache boundary for
component fixtures. It takes a local Git repository, a full source commit, a cache
directory, a declared build identity and a trusted `builder(source, output)`
callback. It reads the pinned Git archive without changing the repository, checks
every source byte and executable mode against that commit, and makes the archive
read-only before calling the builder.

The identity contains a nonempty `toolchain` string mapping, a `flags` string list
and an `environment` string mapping. Callers must include all compiler inputs,
build modes and environment that affect the result, and exclude secrets. For a
real Go adapter this includes the actual compiler identity and effective build
settings, rather than a version label alone. The callback must use that identity
and manage its own bounded subprocess execution and cleanup. This module verifies
source identity independently; the supplied compiler identity is a caller
contract, not independent compiler or engine provenance.

The cache key binds that identity, the exact commit and the verified source
fingerprint. A per-key lock ensures concurrent consumers invoke the builder once.
Lock acquisition has a finite local deadline, defaulting to 30 seconds. Failed
builds leave no published entry. Successful builds publish a read-only binary and
its JSON record by renaming a complete staging directory. The archive is checked
again before publication. Every cache hit checks the record, binary hash,
executable mode and exact directory contents; a changed entry fails instead of
silently rebuilding or accepting it. The record schema version must be the exact
integer `1`; a boolean or floating-point value is refused. Changed declared flags,
environment, toolchain or committed source select a new cache key. Dirty checkout
edits do not alter the pinned archive.

Only the binary and build record belong in an entry. Runtime directories,
credentials, provider responses and test execution receipts remain separate. Use
a cache directory owned by the caller; this is coordination between trusted local
consumers, not a boundary against another process that can rewrite their files.

Run the isolated contract checks with:

```sh
python3 -B -m unittest -v tests.test_engine_artifacts
```

These checks use tiny synthetic executables and temporary Git repositories. They
do not build or qualify Agent Workflow.

## Opt-in component Go adapter

Component callers can use `check_package_build.build_cli(repository, work,
commit, cache_dir=owned_cache)`. Calls without `cache_dir` retain the original
fresh-build package qualification behavior. The adapter builds the same pinned
Git archive with the existing commit/clean/source-fingerprint build information
and 600-second build deadline. Each cache miss gets its own temporary archive;
engine runtime state is never shared.

The cache identity includes the resolved Go, compiler and linker executable
hashes, modes and path digests; reported version, target and build settings;
the build command and injected-flag recipe; and a digest of the complete effective
compiler environment. Inspection hashes only these three executables, rather
than the entire Go installation. The adapter checks that identity again after a
build or cache lookup. Changed toolchain bytes, flags, targets, declared settings
or source pin select a new entry; a change during building refuses publication.

The compiler environment includes explicit target knobs and fixed offline,
read-only-module settings. Go environment files and automatic toolchain switching
are disabled. Compiler HOME/GOPATH/build-cache paths are stable private siblings
of artifact entries. The existing module cache can be read offline; module,
standard-library and auxiliary-tool integrity remain within Go's normal trust
boundary. This is not independent compiler provenance or reproducible-build
certification. Provider and authentication variables are excluded. The complete
effective environment is represented only by its digest; explicit nonsecret
compiler version and target identity remain recorded.

Run the synthetic adapter checks with:

```sh
python3 -B -m unittest -v tests.test_component_engine_cache_adapter
```

They execute a tiny fixture named `go`, not the Go compiler or Agent Workflow.
Actual-toolchain cost measurement and a real CLI smoke check remain separate
component work before callers treat an artifact as qualified engine evidence.
