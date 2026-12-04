# Container component artifacts

`scripts.container_component_artifacts` is an explicit local build adapter for
components that need an existing verified engine CLI and its adjacent guardians.
It does not change `check_package_build.build_cli`, the CLI cache format, or the
default fresh-build qualification path. An artifact cache hit proves verified
local bytes and their recorded build inputs; it does not qualify a container,
controller, native task, helper process, or public workflow.

```python
from scripts.container_component_artifacts import build_bundle, stage_bundle

bundle = build_bundle(engine_repository, full_commit, verified_cached_cli,
                      separate_container_bundle_cache)
cli = stage_bundle(bundle, absent_consumer_directory)
```

The caller supplies an existing `engine_artifacts` CLI cache entry, never an
arbitrary executable or a symlink to a separately staged CLI. Its strict record,
file modes, SHA256, source commit and independently checked archive fingerprint
must match. The original CLI cache is only read. The bundle contains a regular
copy of that CLI, `guardians/linux-amd64`, `guardians/linux-arm64`, the runtime's
`guardians/checksums.json`, and `bundle.json`.

Both guardians use the canonical a9 build command, separately for each target:

```text
CGO_ENABLED=0 GOOS=linux GOARCH=<amd64|arm64>
go build -trimpath -buildvcs=false -ldflags '-s -w' -o <output> ./cmd/agent-workflow-guardian
```

The adapter uses offline dependencies (`GOPROXY=off`, `GOSUMDB=off`,
`GOWORK=off`, `GOFLAGS=-mod=readonly`), `GOENV=off`, `GOTOOLCHAIN=local`, private
compiler scratch directories and the explicitly selected Go executable. It
does not pass credentials, ambient Go build flags or target overrides. The
module cache is selected from `GOMODCACHE` or the original GOPATH; missing
dependencies fail without downloading. Actual Go settings and the modes,
SHA256 and path hashes of Go/compiler/linker are inspected for both targets.
The manifest retains these identities, exact flags, per-target environment
digests, source identity, the original CLI record, and every artifact SHA256.
This is local compiler identity recording, not independent compiler provenance.

The source archive, CLI and compiler identities are checked again before
publication. Each Go build has a default 600-second deadline, each compiler
inspection 60 seconds, Git archive inspection 60 seconds, and the cache lock
30 seconds. The build deadline and lock deadline can be shortened explicitly.
Guardians must be executable regular static little-endian ELF64 files with
complete program headers, the correct machine (62/183), and no PT_INTERP.
Ordinary section tables must have complete bounded headers, bounded file-backed
data and valid section-name string-table references. Canonical stripped output
uses neither extended section numbering nor compressed sections; those encodings
are refused. A file without a section table must declare zero sections/names.
Missing, extra, symlinked, mode-changed or hash-changed entries fail on reuse;
the adapter never repairs an existing rejected entry in place.

A separate input-key lock serializes builders. Only a complete verified bundle
is renamed into the cache, after all CLI/compiler checks and the independent
archive-exit source check complete under that key's lock. Files have mode 0555 or
0444, directories 0555; failed or timed-out builds leave no new published bundle.
A failed lookup leaves a preexisting valid entry untouched. Staging verifies the
bundle, copies into a private sibling directory, verifies again, then renames
into an absent consumer directory. Copies have independent inodes, so making
one consumer's copy writable cannot change another consumer or the cache.
The cache and stage parents must be caller-owned local directories; this is
not a defense against an adversary concurrently rewriting their ancestors.

Run the bounded synthetic compiler piece independently:

```sh
python3 -B scripts/test_piece_catalog.py --piece container-component-artifacts --json
python3 -B -m unittest -v tests.test_container_component_artifacts.ContainerComponentArtifacts
```

The piece never compiles or executes a real guardian/engine. A separately
authorized cold/warm canonical build can verify real build/staging behavior
without starting any artifact. Runtime/image review and a real captured
helper/native/accept minigraph remain separate component work.
