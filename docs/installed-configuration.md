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

The current installed change boundary requires an actual PR target. A
repository-only request returns an explicit unsupported-plan hold before package
capture, controller inspection, native sessions, ledger creation or writes.
The existing main workflow projection requires a real PR. This route never
invents one and never assesses an explanation leaf in place of the default plan.
Repository-only changes remain an open issue #13 integration requirement.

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

After a proposal, the unchanged main graph is captured with the engine's distinct
`inspect_workflow_pure_v1(workflow=...)` operation under the configured Codex role.
The envelope preserves the original configuration-request scope and exact
projected inputs. It has no subsidiary purpose, correlation or native result
coordinate. The bridge validates and repeats the pure capture, retaining the
identity as a prospective evidence reference. Pending graph boundaries remain
pending execution admission; this is structural evidence for the proposed saved
configuration, with no main-workflow start authority. No configured main
inspection, main start, provider launcher or publication operation is performed.
The pure capture, package and configuration bytes are checked again after semantic
work and immediately before the existing CAS writer.

Current semantic acceptances remain per unit in the canonical ledger. Unchanged
fresh requests preserve their original native references. A changed prompt or
referenced resource refreshes its affected unit; another unchanged unit remains
accepted context. Actual capability changes invalidate the units bound to those
controls. Baseline-generated control text does not become a semantic subject.

`tests/test_installed_configuration.py` uses scripted fail-closed engine ports and
real disposable application stores. It covers public change routing, exact CAS
writes, pre/post-effect acknowledgement loss, uncertainty and concurrent writers,
original questions and answers, selective reuse, changed capabilities/resources,
role mismatches, pre-write drift and recovery of original change state. Counts
are deterministic fixture evidence. Actual source-qualified installed-engine
coverage for this route remains pending coordinated integration with the updated
engine pin and its required gate. These fixtures establish no real-provider,
credential, container or GitHub publication conformance and do not close #13.
