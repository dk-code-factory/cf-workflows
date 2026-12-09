# Installed saved-configuration changes

`installed_configuration.dispatch()` connects the installed `dk-config` and
`dk-preferences` change mode to the existing `configuration.configure()`
procedure. The public dispatcher selects it for `mode: change`; the explanation
and admission-only routes retain their existing contracts.

The change envelope contains `mode`, the exact original `prompt`, and `input`
with `schema_version: 1`, `request`, `deployment` and `configuration: null`.
Optional `input.invocation` accepts only prompts; optional `input.options` uses
the selected entry's existing option schema. Optional top-level `model` selects
an admitted model; the declared turn bound remains eight. It accepts no store
path, workflow, definition, provider settings or assigned role.

Both PR and repository-only requests use the same saved-change procedure. A
repository-only proposal retains its repository identity and never invents a PR.
Its future PR workflow is inspected as a declared cross-entry target, without
starting that workflow or treating a diagnostic capture as execution admission.

The only configuration and acceptance locations come from
`acceptance.locations()`. Existing paths must be regular files without symlinks
or hard links, and their canonical parents must be separate from the workspace
and installation. The canonical `configuration.sqlite3` ledger, `writes.FileStore`
compare-and-swap implementation and `writes.commit()` remain authoritative.
A captured configuration document cannot replace the actual store's readback.

`configuration.configure()` reconciles original write effects first, admits the
entry's fixed preset, obtains an engine-owned configuration proposal, applies
only its supported typed operations, admits the exact proposed revision and
writes that document. An applied original remains settled. Uncertain writes
retain their intent and are read back before another write: intended content
settles applied without dispatch, unchanged base permits the original CAS
intent, and another writer's content leaves the original uncertainty blocked.

The proposal uses the unchanged `workflows/configure-change.yml` native leaf,
with purpose `configuration` and result coordinate `change/session`. Successive
claims for different observed revisions or verified answer generations occupy
separate immutable slots in the existing semantic index. An attempted original
whose lookup is missing stays held. Configuration questions and validator
questions retain their original engine sessions, evidence and answers.
Backup/restore retains these change coordinates and configured-role selectors.

The deployment must name exactly one local Claude role and one Codex role.
These declarations select candidates; the actual engine capture must establish
the independently configured roles and their controls. Configuration/validation
subsidiaries carry the Claude `native_role`; typed results and controller policy
receipts must report that same role. Purpose-specific assignment keeps the
validator on its admitted Claude role even if the Codex role sorts first.
Provider grants are never combined. Legacy receipts without explicit selection
remain readable through their existing route.

After a proposal, the unchanged main graph is captured with
`inspect_entry_plan_pure_v1(entry=...)` under the configured Codex role. The
original configuration-request scope and all 29 public catalog bindings remain
unchanged. The inspection retains exact package, configuration, projected-input,
source and transitive target identities. It has no subsidiary purpose,
correlation or native result coordinate. Pending or unsupported future execution
is reported honestly and grants no main-workflow start authority.

Saved-configuration acceptance instead binds the positively admitted controls
of its reachable configuration proposal, fixed validator and question boundary.
Future-workflow diagnostics are retained separately from these capabilities;
an unrelated unsupported future task does not discard a current assessment.
The engine repeats the cross-entry capture with its own identity comparison.
The exact capture, package and configuration bytes are checked again after
semantic work and immediately before the existing CAS writer. No configured
main inspection, main start, provider launcher or publication operation occurs.

Current semantic acceptances remain per unit in the canonical ledger. Unchanged
fresh requests preserve their original native references. A changed prompt or
referenced resource refreshes its affected unit; another unchanged unit remains
accepted context. Actual capability changes invalidate the units bound to those
controls. Baseline-generated control text does not become a semantic subject.

`tests/unit/test_installed_configuration.py` uses scripted fail-closed engine ports and
real disposable application stores. It covers public change routing, exact CAS
writes, pre/post-effect acknowledgement loss, uncertainty and concurrent writers,
original questions and answers, selective reuse, changed capabilities/resources,
role mismatches, pre-write drift and recovery of original change state. Counts
are deterministic fixture evidence. Recorded-engine fixtures use exact
development source
`63c5cde219c723439f089cf715ec61ca3c0fb1b8` (version `0.2.12`). Each host and target
kind has independent saved-write/restart and question/answer cases, each with
its original 300-second local deadline. The question case starts with explicit
configuration-file content, without fabricated acceptance or native receipts,
and assesses the exact revised prompt before changing the file. Real SQLite/CAS
scripted tests separately cover coupling between successive accepted requests
and partially successful siblings. These fixtures establish no real-provider,
credential, container or GitHub publication conformance. Supported runtime
qualification remains separate.
