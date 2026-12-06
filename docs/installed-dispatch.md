# Installed admission and bounded public procedures

## Public onboarding report

`dk-repo-onboard` accepts its original configuration procedure envelope:
`mode: onboard` (also the declared default), exact original `prompt`, required
`input`, optional text `model` and optional numeric `turns` equal to eight.
The input contains exactly `schema_version: 1`, `request`, `deployment`, and
`configuration: null`, plus optional `phase` (`run` or `inspect`) and `invocation`.
The entry and enclosing scope must both select `dk-repo-onboard`. Invocation
accepts its original prompts field, with no nonempty custom prompts. No path,
provider, task, role, workflow, output coordinate or state selector is accepted.

The host reads the canonical saved configuration through the existing guarded
`ConfigurationStore.read()` path and calls `configuration.onboard()` unchanged.
Saved settings are the report's subject; the bundled `onboard-repository` preset
still governs admission. Invalid or unreadable saved settings become report gaps
without repair. The admitted selected local Claude role receives one tool-free,
read-only configuration session at
`workflows/configure-onboard.yml/jobs/onboard/steps/1`, with the exact model and
eight turns. Pure inspection fixes the policy definition and scoped controls;
configured inspection and the original attempt fence precede the single start.
The original binding embeds discovered source text with its checked digest.

The returned report preserves the library's complete/incomplete decision,
sources, rules, facts, configuration, conflicts, gaps, freshness and evidence.
An engine success alone does not complete onboarding. This route creates no
application configuration/acceptance request, saved preference, input gate or
report history. The existing transport retains only its original scope, package
and session reservation for reconciliation; these records grant no authority and
are never saved settings. Uncertain starts and results reopen lookup of that
same session. Changed source/subject/control/scope or missing retained package
holds rather than replacing an attempted original. Backup/restore admits only
the onboarding configuration coordinate under this entry, with no semantic slots.

`phase: inspect` uses a temporary derived package and returns pure evidence
without configured inspection, start, retained request or completed report.
The separate `cf-workflows-admission` inspect/admit protocol can expose the same
fixed structural admission with `target_execution: not_requested`; its
`phase: run` remains refused for onboarding. The positive protocol is the
mode/prompt/input procedure above.

The focused `test_installed_onboard` pieces cover canonical file-backed state,
report rejection, original-session reentry and real backup/restore. Each generated
Codex and Claude host has a named positive using its captured host sources and
scripted engine ports. Its source-only plugin build uses an explicitly selected
pinned development CLI. This verifies the adapter and source binding; a newly
pinned runtime component proof and exact released engine qualification remain
separate requirements. Source-selection overrides and other configuration
operations are outside this onboarding piece.

## Feedback read adapter (workflow-result API dependency)

After one durable original admission, the first public response reads the
authenticated current workflow status once, then independently reads its result
and final gates. A running original root can return genuine `waiting` before
the foreground command ends. This does not change its retained execution end,
start another root, or turn a canceled/failed command into a pending response.
Repository draft output proof and issue disposal rules apply to this first read.

Later original lookup observation uses `wait_workflow_status(workflow, run_id)`
when the engine bridge exposes it. The wait uses the original caller context
and the same retained workflow and root; it carries no duration, cursor or new
execution allowance. An older bridge keeps its immediate `workflow_status`
read. Both paths validate the returned root and plan identity before reading
the application result or gates. An expired or failed wait leaves the original
attempt reserved for lookup and cannot permit another start.

The engine must authenticate the initial observation and freshly verify the
family, source, policy and owner before returning a changed or terminal status.
The adapter controls prove method selection, identity refusal and uncertain
reentry with scripted ports. Runtime deadline qualification remains pending.

A capable bridge can report an intermediate family change while its root is
still queued or running. The adapter keeps waiting inside the same original
caller end, validating every changed root and plan. It reads current gates after
each active observation and returns promptly for a pending input gate; waiting,
interrupted, needs-attention and terminal roots also end this loop. Consumed gate
history does not hold an active run. A separate final application-result read
and the original final gate read remain mandatory. No duration, cursor, retry,
new reservation, or new caller end is introduced. Cancellation propagates and
expiration preserves the original attempt for later lookup. The historical
bridge without this capability keeps its immediate observation behavior.

The feedback-read adapter accepts `phase: run` for `dk-pr-feedback-read`.
It uses that entry's existing preflight, fixed options and read-only preset,
then preserves the public `workflows/feedback-read.yml` binding and every original
workflow/helper/agent byte. It stages the existing private request in the normal
package state namespace. Supplied skills, custom inputs, effective write
permissions refuse. Requests outside the two fixed public adapters refuse. `inspect` and `admit`
retain their existing behavior.

This adapter requires Agent Workflow's separately reviewed
[`read_workflow_result` API (#333)](https://github.com/dk-code-factory/agent-workflow/pull/333).
The dependency is not included in this adapter change: publication and merge
must wait for a separate engine-pin update to the merged API. A missing result
port refuses before start. Scripted API tests do not qualify an installed
host/helper/native combination. The unchanged native catalog still requires
stock Codex controls; Claude's unsupported reasoning-effort controls remain a
refusal rather than a rewritten definition or guard.

Before the one start, the adapter retains the original enclosing scope,
prepared digest, exact workflow intent and both pure/configured identities.
A lost start acknowledgement remains attempted. Reopening uses lookup of that
original root; missing lookup or a failed result read never permits another
start. Attempted reentry checks a canonical SHA-256 digest of the full raw input
envelope, original scope and retained package identity before fresh admission. It observes the original
configured capture even if workspace configuration, guidance or the current
installation has since changed. A changed user input/capture scope or damaged
retained package holds the request instead of rebinding it. Only fresh or
unattempted requests perform current local/pure preparation.

The private request remains in its existing content-addressed `requests` file;
the reservation stores that reference and the full input digest instead of
duplicating either request payload. Each exact serialized reservation must fit
the existing 1 MiB reader bound before persistence. The attempted record is
checked before private-request staging or start. Only required typed configured
selection fields are retained; unrelated engine report payloads are omitted.

Engine lifecycle, gate reads and readable application outputs remain separate.
Only the trusted result portal's original-root, plan-bound declared boolean
`complete` and `provisional` values set those application fields. A succeeded
workflow with no readable outputs is blocked; `complete: false` remains false,
including a settled provisional result. Empty feedback, pagination, truncation,
source assessment and report acceptance remain the unchanged helpers' contract;
the host never interprets snapshots or manufactures completion from their size.

The existing configuration and inspection procedures follow below.

The development package builder stages the canonical Python sources and
bootstrap data beneath `host/cf_workflows`, then declares the engine-owned
host-dispatcher route for each of the 29 declared entries. The checked-in descriptor
remains a valid workflow project. Staging adds these routes and their
resource closure; it changes no workflow YAML. Agent Workflow generates the
launcher, isolated Python loader and dispatcher record. No Python source is
imported from the target checkout. Legacy direct-workflow fixtures remain
unchanged under `testdata/workflow-fixtures` in staged packages. Their 41
control-flow cases run on the original project; the public host route has its
own mandatory recorded-engine gate. The workflow fixture interpreter cannot
bypass an installed host dispatcher.

The executable procedure is `dk-config` with `mode: explain`. Custom prompts
now pass the shared semantic loop before that explanation. The installed
validator and durable questions use the checked-in `assess-validate.yml` and
`assess-clarify.yml` leaves, under their genuine typed session purposes. The
default eight-turn explanation bound remains fixed; an optional model must
match effective engine controls. Configuration writes and supplied-skill dispatch
remain separate obligations. Other entries expose their existing local admission
contracts through the versioned ingress below; they do not claim substantive
execution or completed semantic assessment when their target procedure is blocked.

The public workflow input envelope contains `mode`, `prompt`, optional `model`
and `turns`, and this private `input` object:

```json
{
  "schema_version": 1,
  "request": {
    "instructions": "Explain this captured configuration.",
    "repository": "github.com/owner/repo"
  },
  "deployment": {"execution": {}, "agents": {}},
  "configuration": null,
  "phase": "inspect",
  "invocation": {"prompts": [{"id": "detail", "slot": "task", "text": "Explain the relevant settings."}]}
}
```

The deployment above is schematic: callers must supply the existing complete
[deployment contract](admission.md), including the pinned helper-image identity
and requested provider roles. No helper is started by this route. `prompt` must
equal the exact original request instruction. `configuration` is a captured
suite configuration document or `null` for defaults, rather than an arbitrary
filesystem path. Inspection never writes it or claims that it reread a saved
file. No remote-write authorization is accepted.

## Admission and execution

Local installation, request, deployment, guidance and resource checks precede
engine queries. The captured source-installation record distinguishes the
toolchain's descriptor rewrite and appended skill guidance from changed
developer resources. Engine-owned package capture then independently verifies
the original and derived package identities and unchanged host closure.

The derived package selects the existing `configure-explain.yml` leaf under the
same public skill. It retains every workflow and host byte and has its own
content-addressed retained identity. It omits only the unused bundled
`agents.yml` deployment template, whose package path would otherwise collide
with the actual workspace configuration captured by the engine. The original
installation retains that template. Derived descriptor and closure metadata
record the selection and omission. No orchestration is generated, and the public
graph for already admitted runs is not replaced.

The first `inspect_plan_pure_v1` call binds the prepared request and exact
selected leaf, definition, runtime, model, tool policy and output contract.
Only the selected role receives scoped evidence; generic provider booleans
grant nothing. The selected native leaf requires a complete admitted occurrence; broader native
tools, broker grants and unrecognized controls reject. The question leaf instead
requires its single bound pending external-input declaration. Pending branches in
a general graph do not establish an unsupported capability. Pure evidence remains `captured-config-only`,
with execution authority `none` and runtime/live checks `not_checked`.

The existing configuration procedure builds its exact assignment with that
binding. A second pure inspection must preserve the same stable source,
configuration, selected role, controls and output identities. Full plan/input
identities and the engine's input-bound role identity remain outside the
assignment's capability snapshot to avoid recursive hashes.
The final exact pure identity is carried unchanged into configured inspection
and session admission.

`phase: inspect` returns `status: inspected` and the final pure report. Its
temporary derived package is removed. It creates no retained target journal,
controller state, session, provider call, helper operation or configuration
write. `inspected` is a structural result, not completion of the explanation.

`phase: run` enters the configured controller only after pure admission. It
reserves the enclosing request before configured inspection and durably records
the original intent before session start. The reservation uses the canonical
workspace, selected skill and enclosing request ID; changed configuration,
instructions or assignment claims cannot select a fresh session for that request.
Pending native work returns `status: waiting`; reopening reconciles the original
session. A lost acknowledgement or a receipt with missing lookup never permits
a replacement start. Missing or changed retained derived bytes hold rather
than regenerate an original. The configured controller independently checks the
pure binding and its own execution identity before current-request work.

Retained state uses `$XDG_STATE_HOME/cf-workflows` (fallback
`~/.local/state/cf-workflows`). Encoded canonical workspace and enclosing request
identities partition this repository and run namespace. Neither mutable request
content nor the derived assignment claim chooses the namespace. State roots
must be absolute, free of symlink components and disjoint from both the installed
package and target checkout. Selecting a root creates no files.

Results require independent retained definition, model, agent, attempt,
invocation and tool-policy evidence. Structured business output cannot supply
those receipts. The existing configuration procedure validates the explanation
and its citations before returning `complete`.

## Shared semantic boundary

`semantic.admit` calls the transport's explicit `structural_admission` callback
on the initial proposal and every answered revision. Local request, saved/local
configuration inputs, option precedence, prompt/resource closure, prohibitions,
role bytes and actual entry presets are prepared before engine inspection.
The fixed validator's captured bootstrap bytes and their literal YAML conversion
must agree. Its assignment embeds exact readable file bytes; native read tools,
broker grants, selected skills and publication are absent. Only the actual
selected `claude-sdk@0.3.332` runtime with the pinned empty-tool read-only profile
is supported. Listing a Claude role in a deployment does not change the engine's
selected runtime or admit Codex's validator policy.

A typed validator result is checked against its retained run, plan, literal
definition, model, agent, attempt and controller policy receipt before its
`accepted`, `rejected` or `needs_clarification` verdict is used. Concrete conflict
and uncertainty paths stay in the shared report. No verdict grants authority or
waives a prohibition. A default proposal performs zero validator/question calls.
A custom `inspect` stops after pure evidence; it never creates acceptance history,
a question, a controller or a provider session.

A clarification is an engine-owned durable question with exact evidence ID and
payload. Re-entry aggregates verified gate records from its original subordinate
sessions. Answers are proposal context, distinct from original native result
references. Each revised proposal repeats structural target/validator/question
admission. Validator slot identity includes the verified answered-gate lifecycle;
returning to a previous proposal cannot reuse a different assessment's intent.
While a known question is queued or its receipt is unavailable, every waiting
response keeps its needs-clarification verdict, concrete paths, original validator
reference, exact current proposal and accumulated answers. Verified earlier gates
are replayed before reporting a later pending question; no gate is invented.
No lost start acknowledgement permits a second start. A missing original session
or changed scope/intent holds for reconciliation.

The reusable acceptance record uses the existing authoritative
`acceptance.locations()['ledger']`: `$XDG_STATE_HOME/cf-workflows/configuration.sqlite3`.
There is no workspace-specific acceptance database. Its existing version and
migration checks remain authoritative. Relevant capability identity binds actual
selected role/runtime, definition, output, model, policy and grants, while exact
request/package/configuration/source capture identities remain in each session's
execution binding outside the assignment. A fresh enclosing request can therefore
reuse current accepted units and their original native evidence. Same-ID session
re-entry and fresh-ID acceptance reuse are separate guarantees.

### Versioned admission ingress

Every generated public entry accepts this additional envelope:

```json
{
  "inputs": {
    "schema_version": 1,
    "kind": "cf-workflows-admission",
    "request": {"pr": "https://github.com/owner/repo/pull/7", "instructions": "The exact request."},
    "deployment": {"controller": {}, "execution": {}, "agents": {}},
    "configuration": null,
    "invocation": {"prompts": [{"id": "detail", "slot": "additional", "text": "Exact added text."}]},
    "entry_inputs": {"options": {}, "controls": {}},
    "phase": "inspect"
  }
}
```

The deployment shown is schematic and must satisfy the complete existing contract.
Required inputs are `schema_version` (integer 1), exact `kind`, `request`,
`deployment`, and `configuration` (captured document or null). Optional fields are
`invocation`, `entry_inputs` and `phase` (`inspect` or `admit`, default `admit`).
`entry_inputs` accepts only `options` and `controls`. Unknown fields reject at
every level. No arbitrary workflow inputs, internal assignment, role, definition,
result coordinate, provider launcher or policy override is accepted.

The registry chooses the existing procedure; these are its exact additional input
rules, including existing option validation and source provenance:

| Public entries | `entry_inputs.options` and invocation contract |
| --- | --- |
| `dk-pr-fix`, `dk-pr-review` | No direct options; existing shared invocation/configuration contract and fixed fix/review preset |
| `dk-ci` | Existing CI option keys; no custom invocation, as in [CI](ci-skills.md) |
| `dk-pr-decisions` | Existing decisions options, including reconciliation text; invocation prompts only ([decisions](decisions.md)) |
| `dk-pr-description`, `dk-commit-message`, `dk-issue` | Existing drafting options; invocation prompts only ([drafting](drafting.md)) |
| `dk-plain-english`, `dk-asd-ste100` | No direct options; existing prose prompt contract ([prose](prose.md)) |
| `dk-commit-split`, `dk-pr-split` | Existing split options and bounded authorization; invocation prompts only ([splitting](splitting.md)) |
| `dk-pr-reviewers-run`, `dk-code-simplify` | Existing ordered reviewer/simplifier options and invocation contract ([reviewers](reviewer-skills.md)) |
| `dk-pr-feedback-read`, `dk-pr-feedback-address`, `dk-pr-feedback-reply` | Existing feedback options and preset; invocation contract is unchanged ([feedback](feedback-skills.md)) |
| `dk-pr-publish`, `dk-pr-review-post`, `dk-ci-approve` | Existing requested-action options and invocation permissions; no custom prompt additions ([publication](publication-skills.md)) |
| `dk-config`, `dk-preferences`, `dk-repo-onboard` | Existing entry options; invocation prompts only, with onboarding's no-prompt rule; `configuration` must be null here ([configuration](configuration-skills.md)) |
| `dk-pr-approvers`, `dk-ci-flakes` | Existing entry options and invocation prompts; `configuration` must be null ([reviewers](reviewer-skills.md), [CI](ci-skills.md)) |
| `dk-issue-alternatives`, `dk-pr-alternatives`, `dk-alternatives-review`, `dk-pr-review-alternatives` | Existing alternatives options and invocation prompts; `configuration` must be null ([alternatives](alternatives.md)) |
| `dk-pr-iter` | No direct options or controls; shared invocation/configuration inputs are checked locally before the verified author/account routing blocker; request-supplied identities cannot select a route |

`controls` is permitted only for configuration-family entries that declare those
controls; other entries reject it. The existing `dk-config` explanation envelope
above is the supported substantive explanation route and is unchanged. The new
ingress requests admission and returns `target_execution: not_requested`.

### Prospective public plans

The admission ingress's `phase: inspect` queries the unchanged public workflow
for `dk-pr-fix`, `dk-pr-review`, `dk-ci`, `dk-plain-english`, `dk-asd-ste100`, and
the three `dk-pr-feedback-*` entries. Local preparation and each entry's fixed
preset, permission, resource and custom-input constraints precede the query.
Fix/review share their declared-input and private-request mapper with executable
preflight. The feedback entries share their narrower declared-input mapper,
including the address entry's checked argument-array validation commands.
The private request remains an exact in-memory document with its
`requests/<sha256>.json` reference; inspection never stages it into a run ledger.

This path requires the actual selected stock `codex-app-server@0.172.0` role.
Its workspace configuration must omit `tools`; an explicit empty list requests
an uncertified subset and the engine rejects it. Reviewer, verifier and fixer
effort remains unchanged. A generated Claude host package can select the same
Codex execution runtime; host selection does not replace runtime selection.
The required `github_token` is an opaque secret-handle reference. Inspection
never resolves it or probes an environment credential.

A temporary derived capture retains the original public workflow binding and
all workflow, definition, helper, preset and host bytes. Only descriptor/closure
metadata and omission of the unused bundled deployment template differ, as in
the explanation capture above. The engine inspects the complete graph and
structural controls, including pending branches. The consumer checks exact
original/derived package, host, request, workspace, configuration and input
identities, the selected role/runtime, source digest and consistent diagnostics,
boundaries and occurrence states. It repeats capture with the first engine-owned
pure identity and checks the unchanged report and derived package identity.

Successful inspection returns `status: inspected`, `structural: bound_pending`,
`execution_authority: none`, and the raw validated `dispatcher-plan-pure-v1`
report. For these helper-driven graphs `bound: true`, `pending: true`, and
`admitted: false` mean the pending execution boundaries are structurally bound.
They do not mean unsupported capability or completed admission. An engine
rejection instead returns `structural: unsupported` with its diagnostics and
without a bound identity. Custom fix/review inputs remain explicitly
`custom_inputs: unassessed`; no semantic assessment or acceptance is inferred.
Inspection removes its scratch package and creates no durable state,
controller, provider/helper process, network call or configuration write.
It checks the original durable enclosing-scope records independently of its
temporary package directory. A changed same-ID request holds before pure capture;
inspection neither creates nor replaces a reservation.

`phase: admit` still returns the precise `target.procedure` blocker before a
main workflow, validator or question starts. Other entry procedures retain their
own local contracts and precise missing-context or target blockers. No arbitrary
workflow-input map is accepted, and no public graph is relabeled as a
configuration session.
[Agent Workflow #258](https://github.com/dk-code-factory/agent-workflow/issues/258)
tracks the bound enclosing-workflow start/completion contract;
[#259](https://github.com/dk-code-factory/agent-workflow/issues/259) tracks the
selected runtime's full semantic-role composition counterpart.
This blocks main execution and full installed semantic qualification for those
targets, alongside the consumer's current target and selected-runtime/profile
support. Generic pure inspection exists; pending or multi-node structure alone
does not make a graph unsupported.

`phase: inspect` uses a temporary derived package removed before return and no
ledger or subordinate index. `admit` may create durable semantic sessions only
for a supported procedure. Phase and input changes require a fresh enclosing
request ID. A common immutable `outer-request.json` record checks the original
raw scope before structural/default/acceptance-reuse shortcuts and before each
semantic or target effect. It also reads prior target reservations and semantic
SQLite scopes created before this guard existed. Re-entry must preserve the exact
raw request digest, so removing prompts, selecting an already accepted proposal,
changing phase or switching envelopes under the same ID blocks. Inspection reads
existing guards/reservations without creating or changing durable state. Authorized
answers revise the internal proposal while keeping the original raw scope and
remain supported; a changed raw digest is never treated as an authorized answer.
The v1 session index uses rollback journals. A foreign WAL-mode index holds for
explicit recovery rather than allowing a read-only SQLite connection to create
WAL/shared-memory files during inspection.

### Subordinate index and recovery boundary

A per-dispatch SQLite index lives at
`installed-sessions/<request-key>/semantic/sessions.sqlite3`, separate from the
canonical acceptance/write ledger. `request-key` binds canonical workspace,
public skill and enclosing request ID. Its schema has `PRAGMA user_version=1`:

| Table | Columns and constraints |
| --- | --- |
| `request_scope` | `singleton INTEGER PRIMARY KEY CHECK(singleton=1)`, `content TEXT NOT NULL` |
| `session_slots` | `sequence INTEGER PRIMARY KEY`, `correlation TEXT UNIQUE NOT NULL`, `content TEXT NOT NULL` |

Scope content is the canonical original engine scope. Each slot contains exactly
`application_request`, `session`, `attempted` and `run_id`. Session contains the
immutable scoped derived-package intent, selected purpose/result coordinate,
correlation and full expected pure identity; configured inspection adds its
expected execution identity. Sequence and correlation never change. Reservation
is committed with `attempted: false` before controller admission; attempted becomes
true before start; the original returned run ID is retained. Response loss is
reconciled through the original correlation and exact session, never a replacement.
`index.lock` serializes reserve/reconcile operations, SQLite transactions persist
them, and file/companion links or foreign/unversioned schemas reject. Validation
checks the actual v1 column types, primary keys, NOT NULL fields, unique
correlation index and singleton CHECK constraint before any index mutation. A
matching current row set cannot make a weaker foreign schema valid.

`outer-request.json` has exactly `schema_version: 1`,
`kind: installed_outer_request` and the canonical original `scope`.
`outer-request.lock` serializes creation; the guard remains immutable. Pure
inspection only reads it. Existing semantic/target reservations remain unchanged
when they establish the original scope during migration to the common guard.

The [backup/restore catalog](recovery.md) retains already-produced
`installed-sessions` guards, target and public feedback-read workflow reservations,
the exact v1 index, original
package receipts, bytes and file/directory modes. Missing original package
receipts remain holds; restore never stages replacement bytes or changes session
identities. Gates and answers remain engine-owned. Actual resumption requires the
original owned state location and engine sessions. This bounded recovery
integration leaves issue #13 open: installed saved-configuration operations and
positive full-default-plan runtime qualification remain separate integration
clauses. No explain task substitutes for that plan.

## Verification limits

`tests/test_installed_dispatch_engine.py` uses the recorded pinned CLI to build
both host targets and invoke the actual public dispatcher from relocated
packages. Command and network sentinels cover pure inspection and rejected
grants. Package bytes and modes remain unchanged. A root-directory mode guard
supplements those assertions; it is not an enforced read-only mount under root.

`tests/test_installed_sessions.py` uses fail-closed engine ports for pending
sessions, lost acknowledgements, original-claim recovery, missing retained
packages and forged independent evidence. These tests establish application
control flow; they do not establish real provider execution or adherence.

`tests/test_installed_session_engine.py` adds actual installed `phase: run`
execution for both generated hosts. A Node standard-library script implements
the pinned provider protocol with synthetic authentication; the SDK itself is
never loaded. The production controller executes and retains the session. The
fixture checks completion, unchanged re-entry and controller restart with the
same run and public evidence reference, one scripted provider turn, unchanged
installed bytes/modes and external suite state. This is a mandatory source-enabled build gate. It supplements the fake-port uncertainty cases with
actual deterministic session/restart evidence. It adds no live-provider or
native skill-adherence claim.

`tests/test_installed_semantic_engine.py` adds independently bounded mandatory
actual-engine cases: accepted custom input and fresh-request acceptance reuse
after restart on the generated Codex host, rejected input with no target on the
Claude host, and a durable clarification reopened after controller restart with exact
revised-proposal reassessment and target completion on the Claude host. A local Node standard-library protocol
fixture counts validator and target turns. Each semantic method retains its
300-second local deadline and an independent 480-second outer gate. It registers
at most two controllers; parameterized 30-second startup/shutdown waits give at
most 75 seconds per cleanup, so 300 + 2 × 75 = 450 seconds leaves margin. The
existing session fixture keeps its ten-second defaults. `tests/test_installed_semantics.py`
covers uncertainty, strict all-29 ingress fields, callback re-admission and stable
capability invalidation through fail-closed ports. The pure recorded-engine gate
also checks custom inspection through both envelopes on both hosts without
controller, provider, acceptance or configuration effects.

The development build remains pinned to unreleased engine source. All 29 skill
rows retain their unfinished qualification status, and no host/provider/engine
combination is verified. Released-engine, complete installed-runtime recovery
and separately authorized native/live/publication qualification remain pending.

The installed admission envelope also accepts `phase: run` for the fixed public
`dk-pr-fix` entry. It preserves the full prepared main inputs and default legacy
assignment contract; semantic custom inputs and supplied skills remain refused.
The original source, request, host, package and configured plan identities bind
one durable attempted root. Reentry and uncertain starts reconcile that original
through lookup rather than start a replacement. Existing publication permission
and explicit authorization guards remain in force.

Its typed `workflow_result.ready` means that the engine can read the declared
result. Main returns the original boolean `complete`, `ready`, `provisional` and
`clean_review` outputs only with that result. Application `ready` remains separate
from engine success and result-readiness; application completion alone does not
establish readiness. Pure scripted-port evidence supports this adapter contract;
actual main execution and the full both-host/default-main fresh repeat remain
separate qualification requirements.

The pinned source includes [Agent Workflow #249](https://github.com/dk-code-factory/agent-workflow/pull/249),
which keeps the scheduler live during dispatcher admission. The actual two-host
session/restart fixture passes against that fix. This deterministic evidence
does not establish complete runtime recovery or real provider qualification.
