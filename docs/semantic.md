# Semantic assessment

[`cf_workflows/semantic.py`](../cf_workflows/semantic.py) assesses custom inputs
after [structural admission](admission.md) and before their first dispatch.
`dk-pr-fix` and `dk-pr-review` preflight run it ([installed workflow](#installed-workflow)),
and [`cf_workflows/validator_binding.py`](../cf_workflows/validator_binding.py)
binds its transport to Agent Workflow ([engine binding](#engine-binding)).

## Routing

`semantic.admit()` takes the same inputs as `admission.admit()` and runs it first.
Only a result with preflight `semantic_required` goes further. The default plan
has no custom inputs, so it returns after structural admission with
`semantic: null` and makes no gate read or validator session. Structural
rejections, a blocked engine query and supplied skills (rejected until Agent
Workflow #139) also return unchanged.

A proposal with custom inputs also needs the engine-level `durable_input`
capability for clarification gates. Without it, structural admission rejects
the proposal before any session.

## Validator session

Each call starts at most one engine-managed native session through the
transport's `validator_session(assignment)`. The assignment fixes:

- the bundled `configuration-validator` role and its pinned definition digest;
- `skills: []`, read-only tools and no publication;
- the deployment agent that runs it (the first agent by name);
- the exact `admission_input` and the earlier clarification answers;
- the files it may read, with their admitted digests: configured resources,
  repository guidance and a supplied skill's declared files;
- every path a verdict may cite;
- the `subjects` that need a verdict and the `accepted` units reused as context,
  with their original result references ([acceptance.md](acceptance.md));
- a claim derived from the proposal's evidence ID, so the engine can reconcile an
  interrupted session.

The engine's observation must show that role and digest, the assigned agent, no
loaded skills, and only reads of the listed files. Any other operation discards
the verdict and blocks preflight. Examples are running a command or a skill,
writing, publishing, or reading anything else.

## Verdicts

The validator returns `verdict`, `summary`, `conflicts`, `uncertainties` and
`resolved`. Every item names at least one known path: a custom input, a
requirement or prohibition, a permission, the request or a readable file.
Unknown fields reject the output, so a verdict cannot carry waivers, permissions
or capabilities.

| Verdict | Requires | Preflight |
| --- | --- | --- |
| `accepted` | No open conflicts or uncertainties; each resolved item cites recorded answers | `admitted` |
| `needs_clarification` | At least one conflict or uncertainty | `waiting` on a durable gate |
| `rejected` | At least one conflict | `rejected` |
| `blocked` | A reason in `summary` | `blocked` |

`needs_clarification` is the contract's name for the issue's
"reconciliation-required". A verdict that breaks these rules blocks preflight,
as does a transport or session failure. Neither is a structural rejection.

Acceptance changes only `semantic` and adds the native result reference to
`evidence_refs`. The admitted snapshot, including permissions, prohibitions and
capability requirements, stays exactly the structural one. Acceptance cannot
supply a missing capability such as `merge_guard`; structural admission rejects
that before any session.

## Clarification

The gate follows the engine's durable external input model. The helper opens
one gate through `open_input_gate(request)`, bound to the original
`request_id` and pinned to the proposal's evidence ID. The gate payload holds
the full verdict, the validator reference and the editable paths. A gate payload
whose verdict is not `needs_clarification`, or whose validator reference is
malformed, blocks; a gate never admits, rejects or settles a proposal.

If gate opening fails or its receipt is malformed, preflight stays `blocked`.
The result retains the validated summary, conflicts, uncertainties and validator
reference. It does not claim a gate was created or retry opening one in the same
call. With an acceptance ledger, a later call reads the durable gates before
resuming the retained question.

On every call the helper reads `input_gates(request_id)` and replays the gates
in creation order. Each gate is consumed at most once. The next gate for the
current proposal is the first unconsumed gate pinned to its evidence ID:

- A waiting gate returns `waiting` again, with no new session or gate.
- `supplement` adds the answer text as an invocation-local `additional` prompt.
- `remove` deletes custom prompts, preferences, task instructions, skill
  references or overrides of baseline adapters. A newly named adapter can't be
  removed this way, because its selections would have nothing to run.
- `replace` rewrites inline prompt text or task instructions.
- `reject` settles the proposal as `rejected`.

Answers can never edit requirements, prohibitions, permissions or the original
request. The revised proposal is admitted structurally again. If the answer
can't be applied, or the revision fails structural admission, the proposal and
verdict stand. One new gate then asks again with the reason, and later replays
reuse that gate instead of opening another. Otherwise the exact revised proposal
gets a fresh validator session. If a revision returns to an earlier proposal,
its consumed gates are not reused, so it is assessed afresh. Dialogues have no
round limit; each answered round costs one read-only capability query on replay.
Removing every custom input returns to the default path without a session.

A changed proposal has a different `request_id` and evidence ID, so earlier
gates and answers do not apply to it. Answers are recorded in `clarifications`,
apart from `evidence_refs`. The result also carries the exact `proposal` that was
assessed.

## Installed workflow

[`dk_pr_fix.preflight()`](../cf_workflows/dk_pr_fix.py) calls `semantic.admit()`
instead of structural admission alone. Before any gate read or validator task,
the installed-workflow limits apply to the structural result and to every
revision: a repository-only target, configuration and entry-only adapters, an
alternatives adapter outside the coordinator's own scope or selected twice, an untargeted or repeated `behavior_replacement`, adapters, prompts
or preferences that declare resources (or a resource-backed prompt), and
unsupported authorizations reject. The workflow mounts no configured resource,
so such an input would reach its occurrence without the files it names. Only
an `admitted` result is mapped and staged. A
`waiting` result carries its gate and maps nothing; the next preflight call
replays the answered gate and admits the revision again.

After acceptance the custom inputs reach the shared workflow through declared
inputs of `main.yml` and `review.yml` (and `iter.yml`, which passes them to one of
the two):

| Custom input | Workflow input | In the plan |
| --- | --- | --- |
| Per-task instructions | `tasks`, `finalizers`, `reviewers` selections | Appended to the adapter assignment |
| Custom adapters without resources | `adapters` | The adapter definition |
| Inline prompts and preferences without resources | `prompts`: `{id, slot, target, text}` plus a preference's `scope` | `prompts` of each targeted occurrence; a `behavior_replacement` replaces its adapter's assignment |
| Free-text requirements and prohibitions | `policy`: `{requirements, prohibitions}` | `policy` of every occurrence |

An untargeted prompt reaches every occurrence. The `task`, `reviewer`,
`finalizer` and `reply` slots narrow it to task-phase non-review occurrences,
reviewers, finalizers and the responder; other slots apply to any occurrence.
The helpers pass a preference's scope as data and do not narrow it to matching
paths. Action names in `prohibitions` stay permission denials and are not
policy text. `prompts` and `policy` are present only for accepted custom inputs,
so the default plan's inputs, occurrences and fingerprints are unchanged.

Preset entries over the shared workflow (feedback, publication, prose, CI and
reviewer entries) pass `custom=False`: their entry workflows declare no prompt
inputs, so custom inputs reject before any gate read. With the suite's
configuration ledger and store, preflight reuses current acceptances and
recovers configuration writes before reading the saved configuration
([acceptance.md](acceptance.md#installed-preflight)); without them each
preflight assesses again.

## Engine binding

`validator_binding.EngineTransport` implements the transport over an engine
port with two installed static graphs:
[`workflows/assess-validate.yml`](../cf_workflows/workflows/dk-pr-fix/workflows/assess-validate.yml)
and [`workflows/assess-clarify.yml`](../cf_workflows/workflows/dk-pr-fix/workflows/assess-clarify.yml):

| Transport operation | Engine primitive |
| --- | --- |
| `capabilities()` | The engine's contract list; `durable-external-input-v1` maps to `durable_input`. An engine `ProviderCapabilities` record maps to no suite provider capability ([admission.md](admission.md#engine-capability-vocabulary)) |
| `validator_session(assignment)` | `assess-validate.yml`: one `agent/run` on the literal `workflows/validator/configuration-validator.yaml`, no `skill`, the verdict schema and `repair-attempts: 0`, correlated by the assignment's claim |
| `open_input_gate(request)` | `assess-clarify.yml`: one `input/wait` with the proposal's evidence ID; the payload holds the request ID and the semantic payload |
| `input_gates(request_id)` | The engine's `ExternalInputGate` records for the request: `pending` is waiting, `accepted` and `consumed` are answered, `canceled` and `replaced` are skipped |

New dispatch has one unconditional job per graph and exposes only that mode's
outputs; it never calls the conditional legacy graph. The mode is selected by
`EngineTransport`, not an evaluated YAML job condition. Validator claim IDs,
clarification request IDs, payloads and evidence IDs remain unchanged.
`ASSESSMENT` retains its historical `workflows/assess.yml` value and that asset's
bytes remain unchanged for previously admitted runs. A host engine port must
reconcile an existing correlation key to its original retained admission before
considering a new workflow reference. No conversion, replacement dispatch or
migration of old resources is performed here. Existing durable gate records
remain readable through `input_gates` regardless of which graph created them.

The validator definition is the engine's canonical YAML conversion of the
pinned bootstrap TOML; any other bytes block the task. The task input carries
the assignment and the exact text of every readable file, read again and
checked against its admitted digest, so the validator needs no file access. An
input larger than the engine's 1 MiB task mailbox (less a 64 KiB reserve)
blocks before any run. An answer whose evidence ID differs from its gate blocks.

The transport accepts an optional keyword-only `read_asset(name)` reader for
captured definition bytes. It passes that reader to the bootstrap and validator
definition checks before dispatch; missing, invalid or changed captured assets
block without falling back to the installation directory. Omitting the reader
keeps filesystem definition verification. This changes only definition reads:
the proposal's readable files are still read from their declared roots and
checked against their admitted digests. The reader supplies bytes, not admission
or execution authority; an installed host route remains separate work.

The validator YAML adds `tool-policy: read-only` to the pinned bootstrap
instructions. [Agent Workflow #151](https://github.com/dk-code-factory/agent-workflow/issues/151),
whose current profile was inspected at source `75967c38611ee6fcb17956a7c637a0f0264802c7`,
implements this policy only for the local
`claude-sdk@0.3.332/native-task-read-only-v1` profile. Codex and container
provider runtimes reject it. The helper container used elsewhere in a workflow
is separate from the native provider runtime.

`assess-validate.yml` exports the controller's `outputs.tool_policy` separately from the
structured verdict. The binding compares the observed provider with the
assigned provider and binds `tool_policy.agent` to the task's opaque agent
reference. It checks the exact grant mode/provider/profile, nonempty original
invocation and task-attempt identities, the session fingerprint and the
structured-output formatting-tool flag. The evidence and verdict both enter
the retained result reference. Model text, verdict fields and a claimed
`operations` list cannot supply this proof.

The upstream policy limits tools to the workspace role's intersection with
`Read`, `Glob` and `Grep`; it does **not** restrict read paths or record operations.
The validator's stricter proposal-only boundary therefore requires
`grant.native_tools: []`. Configure the native runtime role without those three
tools. The exact permitted file bytes already travel in `input.files`, checked
again against admitted digests. The SDK's schema-only `StructuredOutput` tool
is permitted for the verdict. A read-only grant containing even `Read` blocks:
it cannot prove that only the proposal was read. Unsupported providers block
before the assessment run. Default plans still run zero validator sessions.

Generic test/host transports may instead provide a trusted engine-observed
operation log, which `check_session` continues to validate against the readable
paths. The installed Agent Workflow binding never invents that log. If a generic
transport supplies a tool-free policy receipt alongside nonempty or malformed
operation evidence, the verdict blocks: the receipt cannot hide contradictory
observations, including reads that would otherwise be permitted by an operation
log alone.

## Not established here

- Real-engine execution and reuse: fixtures exercise the new grant receipt, but
  no live provider session has been run. A blocked verdict is never retained
  ([acceptance.md](acceptance.md#installed-preflight)).
- Supplied-skill execution: preflight still rejects it ([skills.md](skills.md), Agent Workflow #139).
- A real engine port. The binding runs nothing itself, and running an installed
  workflow needs Agent Workflow #130 in a released engine. The validator's
  read-only boundary requires the enforcing profile and empty native-tool grant
  described above. Generic provider capability booleans still do not attest that
  grant, so a real host port must supply validated suite capabilities.

The Python transport tests use scripted sessions and a fake engine port. A
separate source-enabled engine test binds the unchanged internal static leaves
to temporary descriptor entries, adds four cases only to that disposable copy,
and executes all 41 shipped cases alongside them. It checks a schema-valid
validator verdict with a separate controller receipt, completed-run reopen and
resume with one original native invocation, schema failure without repair,
missing controller evidence, and a real `input/wait` gate with stale/current
answers and reopen/resume. Its policy profile is synthetic and is deliberately
rejected by the production semantic checker. Scripted provider identity and
business data do not establish provider adherence.

This demonstrates internal graph control flow on pinned development source,
not an installed host entry, independent assessment API, per-role plan
inspection, or live validator support. The clarification-only graph has no
native occurrence and does not itself supply native-plan admission evidence.
Consumer integration of Agent Workflow #191/#193 and their #226/#227 extensions
remains pending. This pin admits parameterized leaves and supplies scoped bound
sessions, results and gates. The effect-free installed preflight API from
#237/#239 is also delivered; consumer integration and installed-entry
qualification remain pending. Standalone plan inspection remains memory-only.

Configuration entry sessions (`dk-config`, `dk-preferences`, `dk-repo-onboard`)
use their dedicated read-only definition and the same grant checks
([configuration-skills.md](configuration-skills.md#engine-binding)). Their
clarification calls inherit the static `assess-clarify.yml` route. The shared
`leaf` definition remains available to writable task occurrences.

## Installed scoped sessions

The [installed ingress](installed-dispatch.md#shared-semantic-boundary) uses an
explicit structural callback on the initial and every revised proposal. It obtains
pure selected-occurrence evidence before any configured controller call, rather
than granting provider capabilities. The supported `dk-config` explanation route
uses typed validator results and durable external-input questions, a separate
SQLite subordinate-session index, and the canonical acceptance ledger.

Default runs make zero validator/question calls; pure custom inspection creates
no durable application or controller state. Main-target procedures retain their
actual local presets and stop before the validator with the precise #258 binding
blocker. This infrastructure and the bounded explanation evidence do not complete
issue #12's full installed all-entry acceptance or qualify a real provider.

The internal native-control source projection can retain an effort definition for
one original reviewer occurrence. It preserves the requested model and effort,
base role, original task identity and current package bytes. This projection is
inspection data: its manifest has `execution_authority: false`, and both public
semantic admission and the retained helper's preclaim boundary keep controlled
execution on HOLD. It does not prove that a provider applied the request. Native
worker/attempt/message acceptance, continuation and specialization recovery
support require separate evidence and integration before that HOLD can change.
