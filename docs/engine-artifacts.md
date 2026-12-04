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
do not build or qualify Agent Workflow. Existing package and component builders
are unchanged; a real build adapter and its CLI smoke check are a later piece.
