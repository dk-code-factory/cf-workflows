# Python runtime

Installed workflows are the execution path for prose, drafting, splitting,
decision reconciliation, approver discovery, flaky-test discovery and
alternatives analysis. The top-level Python modules hold entry metadata,
admission and input projection. Operations under `workflows/helpers/prfix/`
own evidence collection, result checks and application state. There is one
implementation of each operation.

`workflow_dispatch.WorkflowEntry` describes an installed entry with a dataclass.
The shared dispatcher validates scope, constructs its transport, resumes an
existing attempt, admits a new attempt when needed and executes it. Each entry
supplies its preparation and result-validation hooks.

## Persistence

`prfix/persistence.py` supplies the shared JSON codec and SQLite connection and
transaction primitives. `cf_workflows.persistence` exposes the same captured
source to the host. The source cache is keyed by the exact source digest, and
runtime staging includes it in the captured helper closure.

Canonical JSON uses sorted keys, compact separators and UTF-8. Decoding rejects
duplicate keys, nonfinite numbers, overflowing floating-point values and
excessive nesting. Callers supply their byte bounds. Dataclass records encode
as JSON objects; domain validators still check decoded documents before use.
The same codec writes and reads JSON columns in application SQLite stores.

`Database` describes connection settings. Shared transactions own one
`BEGIN IMMEDIATE` boundary and roll back on exceptions, interrupts and failed
commits. Deadline-sensitive stores retain their deadline checks around SQL.
Filesystem ownership, path, mode and identity checks remain at each boundary.
Specialized source-pinned proof codecs retain their exact byte protocols.

`StoreSpec` describes the current recovery catalog. `LocalChanges` describes a
read-only Git capture before it crosses the JSON boundary. Dictionaries remain
the public wire format.

## Breaking changes

The library-only execution APIs and their separate prose, decisions, drafting
and splitting stores have been removed. Call the installed workflow entry
instead. Its existing custom-input and authority restrictions apply.

Only current SQLite schemas and `cf-workflows-state-backup-v3` backups are
accepted. Automatic ledger migration and `recovery.upgrade()` are removed.
Old stores are rejected without modification. Preserve an old installation
separately if its existing state must remain readable.

CI controls use the nested `ci` object. The old `ci_classifications`,
`ci_exceptions` and `ci_timeout_seconds` spellings are unsupported.

Current fixture source declarations and acceptance references track the
installed operations. Historical source archives and runtime qualification
flags are preserved; refreshing fixture inputs establishes no live evidence.
