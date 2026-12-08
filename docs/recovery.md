# Upgrades, backup and restore

[`cf_workflows/recovery.py`](../cf_workflows/recovery.py) upgrades, backs up and
restores the suite's retained state. Like admission, it is a library operation:
no installed workflow or command calls it yet.

## State roots

Pass `$XDG_STATE_HOME` (fallback `~/.local/state`) as `home`.
`backup()` discovers both suite-owned layouts under that home:

| Physical root | Backup path under `state/` | Identity |
| --- | --- | --- |
| `cf-workflows/` | unchanged relative paths | The library configuration/prose stores, `repositories/<32-hex repository id>/` namespaces and `installed-sessions/<64-hex request key>/` dispatcher state |
| `agent-workflow/plugin-state/repositories/<64-hex workspace hash>/cf-workflows/ledger/` | `mounted/<workspace hash>/` | The installed engine-selected resource, keyed by the canonical checkout path |

All owned mounted namespaces are included, regardless of package version or
logical run. Other packages' resources are outside the catalog. A nonempty
mounted resource must have the suite ownership marker. Existing symlink or
non-directory ancestors refuse, as they do during installed admission. The
backup records symbolic paths, with no arbitrary external import locations.
Restoring at another state home preserves the original namespace identities;
the checkout's canonical path must still select that namespace before resuming.
Restoring library state does not silently migrate it into a mounted resource.

The current writer emits `cf-workflows-state-backup-v3`, which records original
installed package directory modes and empty directories as well as file modes.
This reader also accepts v2 backups and v1 library backups. Older formats cannot
contain installed dispatcher state; v1 cannot contain mounted state or
supplied-skill specializations. Older restorers refuse v3. Retain a compatible
recovery implementation with the backup.

## What is retained

The library state root is `$XDG_STATE_HOME/cf-workflows`. Namespace stores
below also occur directly under each mounted `ledger/` resource. The saved configuration is
`$XDG_CONFIG_HOME/cf-workflows/configuration.json`.

| Store | Path under the state home | Rows ([inventory](inventory.md)) |
| --- | --- | --- |
| `configuration` | `configuration.sqlite3` | dk-config, dk-preferences, prose entries |
| `prose` | `prose/<id>.sqlite3` | dk-plain-english, dk-asd-ste100 |
| `run` | `repositories/<id>/runs/<run>.sqlite` | dk-pr-fix, dk-pr-review, dk-pr-iter and every row that runs over the shared workflow or publishes, including the four alternatives entries |
| `ci_registry` | `…/registry/ci-tests.sqlite` | dk-ci, dk-pr-fix, dk-pr-iter, dk-pr-review; exact schema-zero observations and completed log reads |
| `feedback` | `…/runs/<run>.feedback.sqlite` | dk-pr-fix, the feedback entries |
| `decisions` | `…/runs/<run>.decisions.sqlite` | dk-pr-decisions (library procedure) |
| `reconciliation` | `…/runs/<run>.reconciliation.sqlite` | dk-pr-decisions, dk-pr-fix, dk-pr-iter (installed workflow) |
| `alignment` | `…/runs/<run>[.whole-problem].alignment.sqlite` | the four alternatives entries (with their installed gate answers); dk-pr-fix, dk-pr-review, dk-pr-iter (read by the installed gate); dk-pr-decisions (advised and selected alternatives as sources) |
| `drafting` | `…/runs/<run>.drafting.sqlite` | dk-pr-description, dk-commit-message, dk-issue, dk-commit-split |
| `splitting` | `…/runs/<run>.splitting.sqlite` | dk-commit-split, dk-pr-split (library procedure) |
| `split_operations` | `…/runs/<run>.split-operations.sqlite` | dk-commit-split, dk-pr-split (installed workflow) |
| `installed_semantic` | `installed-sessions/<request-key>/semantic/sessions.sqlite3` | dk-config installed validation and clarification reservations |
| `writer` | `repositories/<id>/workspace-writer.sqlite` | writing runs |

Each namespace also holds its ownership marker and the content-addressed
`artifacts/` and `requests/`, and the `preparations/` checkpoints.
Supplied-skill occurrences also retain `specializations/<key>/` and the sibling
`<key>.retained` receipt. The complete derived installation contains the
original plugin source, specialized graph and agent definitions, and captured
skill files. Its own verifier checks the exact closure and manifest; recovery
never reopens the supplied-skill source or regenerates a graph. File modes are
bound in the backup and restored, including executable helper files. Receipts
for missing or empty original trees are retained, and those trees are reported
`missing` after restore, preserving the guard against regenerating lost artifacts.
dk-repo-onboard, dk-pr-approvers and dk-ci-flakes keep no state of their own.
`recovery.ROWS` records this for every row.

Installed dispatcher state retains `outer-request.json`, the original target
reservation in `sessions/<request-key>.json`, the public feedback-read reservation
in `workflows/<request-key>.json`, the semantic v1 SQLite index, and
`packages/<key>.json` receipts with complete original `packages/<key>/` trees.
The enclosing scope and request key, exact session coordinates, correlation,
expected pure/configured identities, attempted flag and returned run ID are
checked together. The index uses the existing transport's exact v1 schema
validator; foreign tables, triggers, indexes, weaker constraints, slot coordinates
and malformed records refuse. Original packages require their receipt and exact
resource closure; descriptor metadata must match that receipt. Recovery does
not call the engine to recapture package identity. The existing transport checks
the receipt's original engine identity again before using restored bytes or modes.
A changed safe mode therefore remains an identity hold on reopening, even though
backup preserves that mode exactly.

The feedback-read reservation uses a shared pure validator for its exact schema,
full raw-input digest, prepared digest, original workflow intent, pure/configured
capture identities and complete package receipt. Its content-addressed private
request remains in the normal repository namespace. Workflow locks participate
in the stopped-writer snapshot, and interrupted `workflows/.pending-*` files are
omitted. Audit traverses only the selected state tree: an archive may name its
original owned package suffix, but never selects an outside path to read.
Backup, restore and upgrade make no workflow transport calls. Reopening an
attempted restored reservation uses the original captured workflow lookup only.

Package receipts that precede an interrupted directory rename, or outlive a lost
original package, are retained without a tree. Restore never regenerates missing
bytes. It preserves attempted starts with unknown acknowledgements, completed
siblings and the original question-session bindings. Actual gates and answers
remain engine-owned and need their original engine state or its recovery bundle.
The canonical `configuration.sqlite3` acceptance/write ledger remains the single
acceptance store and compare-and-swap writer; this integration creates no import
or second writer.

Existing installed `.lock` files must be empty regular files without links.
Backup holds them with nonblocking exclusive locks for its application snapshot;
a held lock refuses with a request to stop dispatcher writers. Locks are omitted
and the existing transport recreates them when reopening. Precisely named
`.pending-*` atomic-write files and `packages/.package-*` staging trees are
omitted, after link/special-file checks. Unreadable subtrees refuse the complete
inventory; recovery does not change original permission bits to traverse them.
Only exact dispatcher lock coordinates are locked; package dependency lock files
remain ordinary resources. Lock descriptors open without blocking, so special
files such as FIFOs refuse before lock acquisition. Unexpected paths and
installed SQLite sidecars refuse; stop writers and recover the original rollback-journal index
before retrying. Other helper stores retain their existing WAL/hot-journal
snapshot behavior.

`recovery.STORES` states why each table of each store is retained: identity,
recovery, evidence or reusable analysis. `audit()` refuses any other file, any
table without a stated purpose, links and special files. So a transcript, a
rendered configuration copy, a derived summary or another suite's state (for
example dk-workflows `.pr-fix-state` or settings) never enters a backup
unnoticed. Helper-store SQLite sidecars, files left by an interrupted atomic write and
pre-upgrade backups are skipped under the catalog rules above.

## Backup

`backup(home, destination, engine=..., configuration=...)` writes a new
directory.

For an engine-and-application recovery point, first stop every controller,
foreground execution and helper writer associated with the captured state.
`Engine.stop()` controls its one workspace. It does not stop other workspaces,
and an owner-lock check is not a lock held across the entire backup. Keep those
writers stopped until backup finishes. The engine bundle covers only the
adapter's workspace; other mounted namespaces need their own engine recovery
evidence before their unfinished executions can resume. A suite-only backup is
also useful while application writers continue, with the snapshot checks below.

1. With an engine adapter, it first checks that its controller is stopped and
   takes the engine's database backup and recovery bundle (`backup`, `bundle`).
   Their digests go into the same manifest. Without one, unfinished claims need
   their original engine state or an explicit continuation, as
   [dk-pr-fix backup boundaries](dk-pr-fix.md#backup-boundaries) describe.
2. It opens probe connections and read transactions across every SQLite store
   in both roots. It keeps the copies only if no store committed during that
   interval (`PRAGMA data_version`), no store appeared or disappeared, and no
   store file was replaced. Otherwise the whole snapshot retries, up to
   `attempts` times. A first namespace marker still being written also retries;
   its unowned staging files are never retained. Stale initialization exhausts
   the same limit instead of producing an incomplete namespace backup. Committed WAL records are included; an uncommitted
   transaction is not. Stores are opened read-write (never created) so SQLite
   can recover a hot rollback journal. Each copy is self-contained.
3. Hashes and inode/timestamp versions of every retained file bracket those
   read transactions and all copies, including rewrites back to the old bytes.
   A changed checkpoint, request, artifact, specialization mode or namespace
   retries the complete snapshot. Each content-addressed file must match its
   name. This establishes a stable application-state cut across the two roots;
   it does not establish an atomic snapshot with a separately captured engine
   database while its writers run. Writer-lease rows, including abandoned
   owners, are copied without being cleared.
4. It copies the saved configuration under its writer lock. The document must
   be a cf-workflows configuration with schema version 1. Configuration is a
   separately locked document; a workflow-wide atomic configuration change
   still needs the stopped-writer boundary.
5. It writes `manifest.json` last, with each file's kind, schema version,
   SHA-256 and, for derived installations, original permission bits. Installed
   package directory paths, empty directories and original modes are recorded
   separately; backup files themselves remain private. A backup
   without a manifest is incomplete. A failed backup removes its directory.

Backups are private: they hold exact requests, authorizations and evidence.

## Restore

`restore(backup, home, engine=..., configuration=..., install=...)` first
verifies everything read-only: the manifest's format and suite, every digest,
no extra or missing file, and each store's integrity, foreign keys, identity,
justified tables and schema version. A store newer than this release refuses;
install the newer release instead of downgrading. Keep all related controllers
and helper writers stopped throughout restore.

Every library and mounted target named by the backup must be absent or empty.
Ancestor links, a nonempty mounted target, an unrelated configuration, missing
engine adapter, or invalid backup refuses before publication. A saved
configuration can be written only where none exists or an identical one does.
Other existing mounted namespaces are left alone.

All roots are copied into private staging directories beside their respective
targets, then checked against the verified digests. Derived-file permissions are
restored from the manifest. Only after every copy succeeds are the roots
published by rename. The engine database and bundle are restored last. If a
publication or engine restore fails, recovery removes the application roots and
new configuration it published, leaving originally empty targets empty, so the
operation can be retried. The real engine adapter also removes bundle entries
it created on failure; its database may already have been replaced after a lost
CLI response, but remains quarantined and can be restored again.

## Engine binding

`recovery.Engine(cli, workspace)` is the engine adapter bound to the
`agent-workflow` CLI of one engine workspace. It uses the maintenance commands
of the pinned Agent Workflow source at
[`a234609`](https://github.com/dk-code-factory/agent-workflow/blob/a2346099c92b62249f5c9e672846922caeed90ee/cmd/agent-workflow/maintenance.go).
No release has them yet.

| Adapter call | Engine side |
| --- | --- |
| `status()` | The controller is `stopped` only when the workspace's `.agent-workflow/owner.lock` is free. `backup`, `bundle` and `restore` take the same lock. The version is from `agent-workflow version`. |
| `stop()` | `agent-workflow stop`, then it waits until the lock is released. |
| `backup(path)`, `bundle(path)` | `agent-workflow backup PATH`, `agent-workflow bundle PATH`. |
| `retained(bundle)` | It reads the bundle's `assets/<origin>/<id>/` trees. Each tree must hold exactly the files its `bundle.json` lists, with their sizes, digests and the modes the engine materializes (`0444`, or `0555` when executable). A tree's `helpers/` files give the same helper-manifest digest that an admitted plan records. |
| `restore(database, bundle)` | It checks the whole bundle first, and then puts its `workspaces/`, `providers/`, `invocations/` and `assets/` trees back. Then it runs `agent-workflow restore DATABASE`. Every entry keeps its exact permission bits from the bundle, because the engine verifies the modes of a retained asset tree (`0444`/`0555` files, `0555` directories) on resume, on use and on the next `bundle`; only setuid, setgid and sticky bits are dropped. It refuses an existing entry at a bundle path, before it changes anything. If extraction or `agent-workflow restore` fails, it removes every entry it created, so a retry starts again. |
| `resume(run, retry_uncertain=...)` | `agent-workflow resume --detach`. This restarts the controller. |

A bundle entry outside these trees refuses. So do a duplicate entry, a path
that escapes, and a link that is outside `workspaces/` or points out of it. An
absolute link refuses too, even one that points inside `workspaces/`: the engine
exports such links verbatim, but they name the old state path, so this fails
closed instead of restoring a link to another place. The engine itself restores the database. It puts
every unfinished run into `needs_attention` with `restore_uncertainty`. The
controller then refuses to resume that run until `retry_uncertain=True`
acknowledges that an uncertain effect can repeat. The engine checks a retained
asset tree's identity again when it uses the tree.

The restore report lists, per logical run:

- unfinished original claims, unsettled publication intents and `applying`
  local Git operations and any original workspace-writer owner;
- for each retained admitted plan, whether its helpers are `installed`,
  `retained` by the engine bundle, or `missing`.

The per-run `assets` result checks the selected `install` and helpers verified
from the engine bundle; the separate `specializations` report does not select a
restored application tree for execution.

A run with unfinished claims whose original helpers are missing is `blocked`.
Its evidence is still restored, but it is never resumed with a replacement
plugin's resources. The installed helpers already refuse a plan whose helper
closure differs ("prepared helper closure differs before dispatch"). Stores
that need a migration are listed under `upgrade`. The `specializations` report
lists retained original supplied-skill installations and missing trees with retained
receipts. `installed_packages` separately lists original dispatcher packages as
`retained` or `missing`; it does not assert engine readiness. Installed staging continues to refuse those missing originals.

After a restore, nothing is replayed. An unsettled publication is reconciled
read-only and never resent. An unfinished claim resumes only through its
original engine execution (the engine quarantines it as `needs_attention`), or
by an explicit continuation. Completed siblings, consumed allowances, ceilings,
grants and absolute deadlines are the backed-up values, so an unchanged fresh
session reuses completed work without a native session.

Installed session intents retain absolute original `derived_root` paths. Restore
to another state home copies evidence without rewriting those identities; actual
same-claim resumption requires the original owned state location and original
workspace binding. A capability, control or input change cannot authorize a new
start for an attempted original correlation. Missing lookup continues to hold
that claim, including after restore. Recovery itself starts no sessions and opens
no questions.

This is a bounded integration for already-produced installed state. It does not
deliver installed saved-configuration operations or positive qualification of the
complete default plan after a proposal. Those issue #13 clauses remain pending;
these fixtures do not close #13 or establish delivery of all 29 entries.

## Upgrade

`upgrade(home, install=..., configuration=...)` moves every store to the
installed release's schema across both roots. Keep application writers stopped
during the upgrade:

1. Before changing anything, it checks every store and the saved configuration.
   A newer or unsupported version, a foreign store or a non-cf-workflows
   configuration refuses the whole upgrade.
2. It records `upgrade.json` (`prepared`): the previous and target release
   (descriptor version, closure digest and helper digest), each store's version
   and the backup location.
3. It takes one pre-upgrade backup under `upgrades/<id>/`, without the engine
   and without the in-progress journal, so restoring it never leaves the state
   mid-upgrade. Each upgrade gets a new `<id>`, so a repeated release
   transition never reuses an older backup.
4. It marks `migrating` and migrates each store. Logical-run ledgers are opened
   by the target installation's own helpers in a separate interpreter, which
   migrate versions 1 and 2 to 3 in one transaction. The other stores are at
   their only version, 1.
5. It marks `applied`.

An interrupted upgrade resumes from its journal. It reuses a complete pre-upgrade
backup and never replaces it, and a store that is already migrated is left
alone. A different target release cannot take over an unfinished upgrade.
Backups are refused while an upgrade is in progress. The saved configuration is
never rewritten. The suite's settings and state are never imported from
dk-workflows.

## Cost evidence

`cost(proxies, usage)` keeps fixture counts (sessions, processes, tokens) apart
from provider-reported dollar cost. `usage` takes the engine's per-run summaries
(`run_id`, nullable `cost_usd`, `known_cost_usd`, `complete`) for the original
run and every later session. The measured total is a sum only when every run
reported a complete cost. Otherwise it is null, with the known subtotal shown.
Nothing is priced or estimated. No fixture produces measured cost.

## Verification

[`tests/unit/test_installed_recovery.py`](../tests/unit/test_installed_recovery.py) exercises
backup, total suite-state loss, restore at the original owned location and
same-claim reopening through fail-closed engine ports. It covers unknown original
starts, successful siblings, retained and answered questions, target reservations,
changed scope/controls/resources, missing original package trees with retained
receipts, receipt-before-rename interruption, executable files and empty-directory modes. Invocation counts show
no replacement starts or configured inspections on original attempted claims.
Foreign schemas, malicious paths, linked state, unsafe modes and archive tampering
refuse before publication. Read-only package directories are removed on staging
or publication rollback, including when a later engine restore fails. These
deterministic cases make no live-provider,
credential, publication or cost claim.

[`tests/unit/test_recovery.py`](../tests/unit/test_recovery.py) uses disposable
repositories, a fresh state home per case and fail-closed fakes. A fake engine
adapter backs up and restores the fixture engine's durable state (claims, gates,
sessions) and retains the admitted helper files. Fake Codex and Claude host
adapters record native dispatches. The cases cover the following:

- **Catalog.** The table catalog equals the tables each real store creates. An
  extra table, a foreign file or a link rejects. Every inventory row names its
  stores, and every store has a recovery case.
- **Backup and restore (both roots).** A concurrent writer commits a parent to one ledger and
  its child to another between snapshots. The snapshot is retaken, and with the
  check disabled the copies disagree. Cross-root cases also change a checkpoint,
  add a mounted namespace, and replace a store between read snapshots. Mounted
  publication failure and engine restore failure roll back both published roots.
  An abandoned writer keeps its original fence after restore. A writer that never pauses fails the
  backup without leaving a partial one. Committed WAL records are captured, and a
  writer killed mid-transaction is not; the hot journal of a rollback-journal
  writer killed mid-commit is rolled back by backup and upgrade. Tampered, extra, incomplete, foreign and
  newer backups and nonempty targets reject before any change. The saved
  configuration is restored only into an empty place, and dk-workflows settings
  reject. The engine bundle needs a stopped controller and is restored together.
- **Partial recovery (both hosts and both layouts, capacity one).** One sibling is complete, one
  has a lost result, and there are a review, a deadline, a continuation grant and
  a publication whose response was lost before its effect. After the backup,
  every local file and engine record is lost, and then restored. A fresh session
  reuses the completed siblings without a dispatch. A fresh claim cannot replace
  the quarantined original, which settles from its retained session. The
  publication is reconciled `unknown` and never resent. Allowances, grants and
  deadlines are unchanged, and the native-session count stays 3.
- **Changed resources after restore.** Only the occurrence bound to a changed
  resource refreshes, and the retained ceiling is never replenished by a new
  configuration or execution.
- **Plugin replacement and deletion.** The replacement's helpers refuse the
  original plan in a separate interpreter. The engine-retained original helpers
  resume it and reuse its completed sibling. Without retained assets, the run is
  reported `blocked`, and its evidence is still restored.
- **Supplied-skill originals.** The actual preparation and staging contract
  creates a derived installation. Backup and restore preserve its full graph,
  captured skill bytes, receipt and executable modes after the original source
  is deleted. A missing or empty tree retains its receipt and continues to
  refuse regeneration. Changed retained file bytes or unsafe recorded modes
  refuse recovery.
- **Upgrade.** Version 1 and 2 ledgers and a current store migrate under a
  journal interrupted after the first store. The resumed upgrade keeps the
  retained backup byte-identical. Windows, allowances and uncertain publications
  survive. A newer store or a foreign or newer configuration refuses with nothing
  changed. A restored pre-upgrade backup reports its needed migrations.
- **Entry stores.** Each entry store is exercised through its own entry's
  harness across a backup, a total loss and a restore: an accepted prose pass and
  draft are reused with no session; a lost decision response settles to its
  original claim; the installed reconciliation record keeps its result and
  request baseline, so a fresh session reuses it and an edit refreshes only what
  it touches; an interrupted commit rewrite reconciles its original refs; a
  settled alternatives stage is reused while an open one resumes its original
  operation; and an uncertain configuration write is settled by readback.
- **Cost.** Proxies stay apart from reported cost, a later session's run is
  counted once, and unknown cost stays null.
- **Engine binding.** `recovery.Engine` runs against a fail-closed fake of the
  pinned maintenance CLI. Synthetic bundles use the engine's own layout (both
  retained-asset formats). The installed helpers in a tree map to the installed
  helper digest. Tampered, unlisted, wrongly-moded, orphaned, stray, foreign,
  duplicate, escaping and linked entries refuse before any change. A restored
  tree keeps the engine's exact modes (`0444`/`0555` files, `0555` directories
  under `files/`, `0700` above). A failed `agent-workflow restore` removes the
  extracted entries, and a retry then succeeds. A held owner lock refuses backup and
  restore, and `stop()` waits for its release. Backup, total loss and restore
  call `version`, `backup`, `bundle` and `restore` once each. A second restore
  over restored engine state refuses. Resume needs the acknowledgement. After a
  plugin replacement, a bundle tree with the original helpers reports the run
  `retained` and resumes it from the restored tree. A tree with only the
  replacement's helpers reports it `blocked`.
- **Engine integration (opt-in).** With `CF_AGENT_WORKFLOW` set to a local
  Agent Workflow clone, a test builds the CLI from the pinned commit, as
  [`scripts/check_package_build.py`](../scripts/check_package_build.py) does. It
  runs a fixture workflow on the host: one command step, then an external-input
  gate. The test backs up the suite and the engine, deletes both, and restores
  them. The restored run is quarantined. A resume without the acknowledgement is
  refused, and the acknowledged resume restarts the controller. After the gate
  is answered, the run succeeds. The completed step does not run again. No
  provider, container or network is used.

## What remains

- Released runtime qualification remains pending for the maintenance commands
  and retained assets used here (Agent Workflow #130). The plugin uses the
  [current development engine pin](packaging.md#current-development-engine-pin).
  `recovery.Engine` was bound to development `main`
  (`a234609`). The opt-in integration test runs only on a source build, so no
  engine version is supported or verified.
- The bundles with retained asset trees are synthetic: the tests build them in
  the layout and modes of `pkg/workflows/bundle.go` at `a234609`. No bundle that
  the real engine exported with an asset tree has been read or restored; the
  opt-in integration bundle has none. The source CLI used by that fixture does
  not include the distributed Linux guardian and checksum manifest. That is a
  packaging boundary; the host-only test does not qualify container admission
  or replace the packaged-engine recovery checks.
- No command or installed workflow calls these operations yet. No provider
  session or host restart has been exercised. The installed dk-pr-fix workflow
  has not been recovered on the engine either: its helpers run as `action-v1`
  steps in container jobs. The current source-built fixture adapter supports
  synthetic secret bindings, scripted approvers recovery, and synthetic read-only
  configuration receipts through completed-run recovery (#188). Selected supplied-skill
  admission and completed-run reuse are exercised with the Codex synthetic profile
  under [#190](https://github.com/dk-code-factory/agent-workflow/issues/190). Broader
  profile and removed-source engine recovery evidence remain separate; the public
  fixture controls never delete caller-owned sources. These fixtures do not
  complete installed-row recovery qualification.
- Live dollar cost is not measured. It needs authorized live runs whose engine
  usage reports cost.
- The entry-store cases cover each store's recovery path once through one
  entry's harness. They are not separate end-to-end recovery scenarios for each
  of the 29 rows. The [acceptance matrix](qualification.md) lists each row's
  own recovery or permission-denial scenarios.

Generated host installations are verified without rewriting their shipped closure.
Recovery checks the original staged source record, allowed descriptor and entry
rewrites, exact declared payload, host manifests, compatibility pin and generated
dispatcher captures. It seals every shipped file and directory mode in the backup
installation identity and retains the exact dispatcher host digests. Restore
checks the same generated installation while preserving original attempts and
helper evidence. A changed generated launcher changes that complete identity;
these checks do not authenticate an engine publisher or qualify a release.
The bounded `generated-installation-recovery` piece covers this installation
boundary and its source/mode/currentness refusals (30 seconds); the generated
host workflow pieces separately cover native execution and retained state.
