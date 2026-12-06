# Private implied engine archive directories

The engine recovery bundle can omit the parent between `assets/` and an
individual retained asset bundle. Previously `tarfile` created this parent with
permissions derived from the process umask: `0755` under `022` and `0775` under
`002`. The original engine directory was private (`0700`).

`recovery.Engine.restore` now validates all archive parent types before creating
them. Existing parent paths are opened beneath the state root with directory
descriptors and without following symbolic links. Missing parents are created
with mode `0700` through those descriptors. Extraction still uses the original
tar safety filter and exact explicit member modes. An archive file or link
cannot serve as a parent; an existing implicit file or link refuses. A failure
still removes only the entries this restore created, including implied parents.

The unit catalog selector `recovery-implicit-archive-parents` has a 30-second
limit and requires no engine. It checks both umasks, every explicit member's
mode and bytes, implicit and declared parent conflicts, the state-root link,
existing entry refusal, preserved existing parent modes, and cleanup after
parent creation or maintenance-command failure. The unchanged
`recovery-engine-binding` selector retains malformed archive, asset manifest,
workspace link, execution-owner and CLI binding checks.

The local causal qualification additionally extracts the genuine retained
published-engine archive with SHA-256
`2fce19f7a48d69bf930a364b85d8cfd2cfb6c52f6b558bca37ec1dcfb5c6d609`.
It compares all 529 explicit non-database entries, including all 521 asset
entries, under both umasks. A strict no-effect stub replaces only the final
database command; no engine or workflow runs in this extraction check. Baseline
and corrected extraction results, source inventories and the finite verifier
are retained in
`/extra/dkropachev/tmp/cf-recovery-implicit-parent-mode-source-20261206/`.

This is a production CF change relative to historical source `b0eb099`. The
historical migration fixture's original source manifest remains unchanged and
does not attest this derivative. Its first failed rollback attempt remains
failed. A future migration retry needs a separately reviewed consumer closure
that explicitly binds this delta; this extraction check grants no migration,
native execution, pending-gate or release qualification.
