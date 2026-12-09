# Configuration, preferences and repository onboarding

`cf-workflows:dk-repo-onboard`, `cf-workflows:dk-config` and
`cf-workflows:dk-preferences` are thin entries over the shared workflow
(#26). [`cf_workflows/entries.py`](../cf_workflows/entries.py) defines them and
[`cf_workflows/configuration.py`](../cf_workflows/configuration.py) holds their
adapter procedures. The procedures run on the host. Each native session runs
through the entry's [installed workflow](#installed-workflow), and none of them
has run through a released engine yet (see [What remains](#what-remains)).

## Entries

Each entry has these parts:

- A preset selection for the shared plan: one bundled adapter task, plus
  explicitly empty `finalizers` and `reviewers`.
- The adapter procedure that the task runs: the admitted `leaf` role, a bundled
  assignment and the helper operations in `configuration.py`.
- The entry's original role prompt and options from the pinned baseline.

| Entry | Adapter | Original options | Helper operations | Saves |
| --- | --- | --- | --- | --- |
| `dk-repo-onboard` | `onboard-repository` (inspection) | none | `discover`, `view`, `check_report` | Nothing |
| `dk-config` | `configure` (configuration) | none | `view`, `explain`, `apply_operations`, admit, write, readback | Settings, prompts and prompt resources |
| `dk-preferences` | `admit-preferences` (configuration) | `default_applies_to` | `view`, `apply_operations`, `overlaps`, admit, write, readback, `resolve` | Preferences |

The role prompts are the baseline `prompts/default.md` texts, byte for byte. Their
digests match [the inventory](../baselines/inventory.json). The bundled adapters
are control text in `admission.ENTRY_ADAPTERS`, like the baseline adapters. So an
entry's default plan has no custom input, runs no validator session and loads no
skill. A `dk-config` or `dk-preferences` invocation may add only `prompts`;
these pass the shared [semantic assessment](semantic.md). `dk-repo-onboard`
takes none, because a clarification would open a durable gate. Tasks, finalizers, reviewers, permissions,
skills and unknown entry options reject before the engine is contacted. A
remote-write authorization in the request rejects too: enabling a permission is a
saved setting, not an authorization.

Each entry run may also choose [native controls](#native-controls).

The entry's own run is admitted from bundled defaults and invocation prompts
only. Saved configuration is what the entry inspects or changes, not its governing
input. So an invalid saved document can still be reported and repaired.

A request targets a pull request (`pr`) or a whole repository (`repository`,
canonical `host/owner/name`). A repository target has no invented PR: `pr`
scopes do not match it, and `dk-pr-fix` preflight rejects it.

Composition: a `dk-pr-fix` plan may select `onboard-repository` as a read-only
task. It is admitted like any baseline adapter and passed to the installed
workflow's inputs. The two configuration adapters reject outside their entries.

## Installed workflow

The plugin descriptor lists the three entries. Each is a preset over the shared
session graph [`workflows/configure.yml`](../cf_workflows/workflows/dk-pr-fix/workflows/configure.yml):

| Entry | Workflow | Modes | JSON schema |
| --- | --- | --- | --- |
| `dk-repo-onboard` | `workflows/onboard.yml` | `onboard` | `onboard`: the report sections |
| `dk-config` | `workflows/config.yml` | `explain`, `change` | `explain`; `change`: outcome, summary, operations, questions, resolutions |
| `dk-preferences` | `workflows/preferences.yml` | `change` | `change` |

`configure.yml` has one job per mode. Each job runs one `agent/run` on the
literal `agents/configuration.yaml`, with no `skill` selection, the mode's named schema,
`repair-attempts: 0` and `with.model` from the `model` input. The graph has no
helper container, PR capture, publication stage, gate or secret, and no
request or PR input: the target (a repository or a PR) travels in the typed
assignment, so a repository target needs no invented PR. A preset runs the
shared graph only for its own modes.

The procedure stays on the host: discovery, the configuration view, the report
and proposal checks, the shared structural and semantic admission, and the
configuration write through [`writes.py`](acceptance.md#configuration-writes)
with its readback. So the installed graph carries no second writer or
validator, and the configuration store never enters a helper container. This is
the same split as the installed `dk-pr-fix` preflight, which recovers and writes
back configuration on the host ([acceptance reuse](acceptance.md#installed-preflight)).

### Engine binding

[`configuration_binding.EngineTransport`](../cf_workflows/configuration_binding.py)
implements the procedures' transport over an engine port. It extends the
[validator binding](semantic.md#engine-binding), so `capabilities()`, the
shared validator and the clarification gates (`input_gates`, `open_input_gate`)
use the static assessment graphs described below. New `native_session(task)`
calls run a static internal mode workflow directly:

- The assignment's entry and mode select `workflows/configure-onboard.yml`,
  `workflows/configure-explain.yml` or `workflows/configure-change.yml`. Each has
  one unconditional job and one native task, with the exact original mode schema,
  model forwarding, eight-turn default and zero output repairs. There is no
  reusable-workflow call into the conditional public graphs. Another mode, another
  entry or another role blocks. The logical `leaf` definition is still admitted
  by its original SHA-256. The dedicated `workflows/agents/configuration.yaml`
  must equal those exact leaf bytes plus `tool-policy: "read-only"`; a changed
  leaf or policy definition blocks before dispatch. Writable tasks continue to
  use the original leaf definition.
- The typed input holds the assignment and the exact text of every readable
  file, read again and checked against its admitted digest, so the session needs
  no file access. An input larger than the engine's task mailbox (1 MiB less a
  64 KiB reserve) blocks before any run.
- The run is correlated by the assignment's unchanged claim. The host engine
  port must reconcile that key to its original admitted workflow before admitting
  the new static reference. A replay returns the old receipt and result with their
  original identities; it never starts a replacement session. The four public
  graphs and their descriptor bindings remain byte-identical for retained runs.
- The `model` control is the step's `with.model`, and the engine must report the
  same model. A per-run `reasoning_effort` has no engine parameter (it is an
  agent definition field), so it blocks before any run.
- Proposal operations arrive as JSON strings, as the leaf role's report contract
  asks for operation objects. The binding decodes them before the procedure
  applies them; a string that is not JSON blocks.

The inherited optional keyword-only `read_asset(name)` reader supplies captured
leaf and policy definition bytes to the active configuration check, and supplies
bootstrap and validator bytes to inherited semantic validation. Explicit reader
failures block before dispatch without filesystem fallback. With no reader,
the existing filesystem definition checks remain. Readable proposal files
continue to use their declared roots and admitted digests; this reader adds no
host dispatch or admission authority.

| Observation field | Source |
| --- | --- |
| `session_id` | Observed: the step's opaque `agent` reference |
| `agent` | Observed provider, which must be the assigned agent's |
| `role`, `definition_sha256` | The admitted logical leaf role and digest; the binding verifies the dedicated policy definition is exactly those bytes plus the fixed policy |
| `skills_loaded` | Fixed by the step and the engine: no `skill` selection, and managed sessions exclude discovered skills |
| `claim` | The correlation key of the run |
| `native` | Observed `model`, when a model was chosen |
| `tool_policy` | Controller-issued grant receipt, forwarded separately from structured output |
| `operations` | No operation log is inferred from the grant; the installed binding returns `null` |

The binding requests Agent Workflow #151's `tool-policy: read-only`, supported
by the pinned local Claude SDK profile only. This policy permits arbitrary
native reads when the workspace role grants `Read`, `Glob` or `Grep`. To
preserve the entry's assignment-only boundary, the host accepts only the exact
`claude-sdk@0.3.332/native-task-read-only-v1` grant with `native_tools: []`.
Configure that runtime role without native file tools: all permitted source text
already arrives in typed input. The schema formatting tool is required; shell,
network, writes, delegation, MCP tools and supplied skills remain excluded.

The shared policy checker validates the controller receipt's exact profile,
empty native grant, opaque agent binding, original invocation and task-attempt
identities, session fingerprint and formatting-tool flag. The receipt is included
in the retained result reference. Missing, malformed, foreign or broader grants
block before a report or configuration proposal is used. A structured business
result or hypothetical operations list cannot supply this receipt. Unsupported
providers reject in the binding before `engine.run`; generic host transports may
still supply a separately observed read-only operations log.

This integration uses unreleased source. It establishes no supported host,
provider adherence or released-engine qualification.

## Per-task preference handoff

Installed `dk-pr-fix` passes accepted preferences to occurrences with their
scope ([semantic assessment](semantic.md#installed-workflow)).
[`prfix/preferences.py`](../cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/preferences.py)
narrows them per task:

- **Prepare.** A scoped preference reaches only the occurrences of its modes:
  writers implement, review adapters review. A read-only occurrence of another
  kind gets none. An unscoped preference reaches every occurrence, as before.
- **Claim.** The claim adds `preferences` when the occurrence has a scoped
  preference: the mode, the PR paths the capture lists, the selected scoped
  preferences with the captured paths each one selects and whether it needs its
  condition, and a `rule`. A reviewer reviews exactly the captured paths, so it
  gets only the preferences that select one of them. A writer may change paths
  the PR does not change yet, so it gets every scoped preference of its mode;
  one that selects no captured path is listed with no paths, and the rule
  applies each listed preference to any path the writer changes that its scope
  includes and does not exclude. A prompt-only preference (empty `include`) is
  kept as conditional. The `binding` covers only the selected records.

The selectors are a verbatim copy of `configuration.py` (a test keeps them
identical). A test checks that a reviewer's records (id, text, scope, paths,
condition) are the ones `resolve()` selects for the captured paths, and that a
writer's are those plus the other preferences of its mode with no paths.
Prompt ids are unique within an occurrence, so ordering by id needs no
`source`. The captured paths and the occurrence's prompts are both in the claim
fingerprint, so an unchanged occurrence keeps its accepted result, and a
changed preference that the occurrence does not receive leaves the binding
unchanged.

## Sessions

Every procedure builds one typed assignment and calls the engine transport's
`native_session(task)`. The assignment holds the exact ask, the role prompt, the
admitted role and digest, `skills: []`, read-only tools, no writes or
publication, the files the session may read and a claim. The engine's observation
must show that claim, role, digest and agent, no loaded skill and either the
verified tool-free controller policy or only observed reads of listed files.
Any operation evidence accompanying a tool-free grant must be absent or empty;
contradictory evidence blocks. Anything else blocks the procedure, and nothing
is applied. A
known claim is reconciled to its original result, so a lost response never starts
a second session.

## Native controls

Agent Workflow agent definitions take an optional `model` and
`reasoning-effort` (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`;
`docs/AGENT_TASKS.md` at agent-workflow main). The three configuration entries
accept the same two choices per run as `controls`: `onboard()`, `explain()`,
`configure()` and `entries.preflight()` take
`controls={'model': ..., 'reasoning_effort': ...}`, each optional.

- `model` is a provider model identifier (`[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}`),
  never free text. `reasoning_effort` must be one of the engine's values.
- Unknown controls, and controls for any other entry, reject before the engine
  is contacted.
- `claude-sdk` rejects a definition reasoning effort, so `reasoning_effort`
  rejects when the session's agent uses that provider. A model alone is
  accepted.
- The session assignment carries the controls as `native`. The engine's
  observation must report the same `native` value; a session that ran without
  them blocks, and nothing is applied.
- Controls are part of the onboarding and explanation claims and of the saved
  request ID, so the same ask with other controls is another claim. Without
  controls, claims and request IDs are unchanged.

Controls choose how the session runs. They are not saved settings and grant no
authority.

## Onboarding

`onboard()` is read-only. It calls the store's `read()` only. It creates no
configuration, ledger, request or gate, and it returns its report without
persisting it.

1. `discover()` inventories `AGENTS.md` and `CLAUDE.md` in any directory (scoped to
   that directory), `CONTRIBUTING.md` in the root, `.github/` and `docs/`,
   `.github/copilot-instructions.md`, `.github/instructions/*.instructions.md`,
   `.cursorrules` and `.cursor/rules/*`. It also includes every file in the
   guidance closure that admission consumes.
2. A source is `selected` when admission consumes it for every run. Other
   sources are `unselected`, and their rules are evidence only. This suite has no
   saved source-selection override yet.
3. The helper sets each source's status: `inspected`, `unreadable` (too large,
   not UTF-8 or not a regular file; reads are non-blocking and bounded) or `unsafe` (a symlink that leaves the repository). The session can
   mark a source `uninspected`, but it cannot upgrade a status.
4. `view()` reads the saved configuration for the target: each effective option,
   permission and saved entry option (`entries.<entry>.<option>`) with its source
   and configuration path, the prompts and preferences of matching scopes, and
   the inactive scopes.

`check_report()` then checks the session's report:

- Every discovered source is accounted for.
- Every rule cites an inspected source line, or a saved preference's
  configuration path.
- Only selected sources yield a `selected repository rule`.
- Documented facts cite a source line.
- Configuration entries and conflicts cite known paths.

The report is `complete` only when every source was read and the saved
configuration is valid. Otherwise it is `incomplete` and its gaps say why. A root
guidance symlink that leaves the repository rejects the run, as it does for every
admitted run. The outcome records that nothing was saved and that no authority
was granted. `freshness` binds the target, the discovery inventory, the
configuration view and the admission snapshot.

## Explanation

`explain()` is a transient `dk-config` assignment over the configuration view. It
has no request ID, ledger or gate. Its citations must be existing configuration
paths.

## Saved changes

`configure('dk-config' | 'dk-preferences', ...)` runs these steps:

1. Read back every unsettled configuration write in the shared ledger
   ([writes.py](acceptance.md#configuration-writes)) before reading the store.
2. Bind the exact ask to a request ID. The ID covers the entry, target, logical
   run, instructions, entry options and invocation prompts, never the store
   revision. The same words in another logical run are a new request. If the
   ledger holds an `applied` write for this request and the store still has its
   revision, return the receipt with no session; after any later change the ask
   is assessed again. An uncertain (`blocked`) write is never retried in its run.
3. Read the engine's input gates for the request. A waiting gate returns
   `waiting` with no new session or gate. Answered gates become clarifications.
4. Run one session. Its claim binds the request, base revision and answers. The
   session returns `questions` (one gate is opened), `cancelled`, or a
   `proposal` with an exact typed operation list.
5. `apply_operations()` applies only the entry's operations to a copy of the
   saved document:
   - `dk-config`: `add_scope`, `remove_scope` (empty scopes only),
     `set_option`/`unset_option`, `set_permission`/`unset_permission`,
     `set_prompt`/`remove_prompt`, `set_resource`/`remove_resource` and
     `set_entry_option`/`unset_entry_option`. The last pair changes one
     top-level option of an entry with [saved options](alternatives.md#saved-options)
     in the scope's `entries` (currently `dk-issue-alternatives` and
     `dk-pr-alternatives`). The key and value are checked against that entry's
     option schema when the change is applied.
   - `dk-preferences`: `add_scope`, `set_preference` and `remove_preference`, in
     personal scopes or the target repository's scope only.

   Other operations, unknown scopes and invalid values reject, and nothing is
   written. See [resource-backed prompts](#resource-backed-prompts).
6. Admit the exact revision through the shared [structural](admission.md) and
   [semantic](semantic.md) pipeline, against the bundled default plan, with
   [acceptance reuse](acceptance.md). Custom prompts and preferences therefore get
   the shared validator session. Its clarification gates resume as usual.
7. Write exactly the admitted document through `writes.commit()` with the
   request marker and native result in its `admission.evidence_refs`, then read
   it back. If another writer changed the store, compare-and-swap settles the
   intent as `not_applied`. A later call reads the new revision and assesses it
   with a new claim.

### Resource-backed prompts

A saved prompt can take its text from a file (`resource` instead of `text`), as
admission already allows. `dk-config` can now declare that file:

- `set_resource` takes `{root, path, purpose, owner}` and an optional
  `sha256`. The root must be `repository`, the target checkout. The helper reads
  the file without following symlinks and pins its current SHA-256. A proposed
  `sha256` that differs rejects as a changed file. Paths that leave the
  checkout, symlinks and missing files reject.
- `remove_resource` takes `{root, path}`. It rejects while a saved prompt or
  preference still names the file, so remove or change those in the same
  proposal.

The revision then goes through the same admission: the resource digest is
verified against the same bytes, a Markdown resource must declare its local
link closure, and a prompt that uses it is custom input for the shared
validator, which reads the pinned file. `dk-preferences` cannot declare
resources.

A configuration change never grants an effect: a saved permission stays
non-effective until a request authorizes the action.

## Scoped preferences

A saved preference record may declare `applies_to` (`implementation`,
`review`), `include` and `exclude` selectors and a `condition`. Selectors are
`file` (exact), `directory` (recursive, `.` is the repository) or `glob`
(root-anchored; `*` stays within a path component and `**` must be a whole
component). An empty `include` is prompt-only and requires a condition. A record
that declares none of these fields keeps its original meaning: every task and
path.

- **New records.** `dk-preferences` writes the modes explicitly. Omitted modes
  take the entry's `default_applies_to`.
- **Updates.** An update keeps the saved modes, so a changed default never
  reinterprets a saved record.
- **IDs and duplicates.** New records get a stable `pref-` ID, never one
  another saved record holds (an updated record keeps its original ID). An
  exact duplicate reuses the saved record.
- **Overlaps.** `overlaps()` finds changed records whose modes and selectors may
  overlap another applicable record. It is conservative: globs compare by their
  literal prefix, and conditions are never evaluated. The proposal must settle
  every overlap as `compatible`, with a reason, or as `resolved` by citing the
  user's recorded answers. Otherwise the helper opens a gate that lists both
  records, and nothing is saved. No precedence is ever invented.

These are the invalidation boundaries:

- **Admission.** A scoped preference is a custom input only when the selected
  plan exercises one of its modes: writers implement, review adapters review. A
  review-only preference adds no validator session to a plan without reviewers.
- **Acceptance.** A preference unit binds its scope. Other units keep their
  acceptance when it changes.
- **Task binding.** `resolve(preferences, mode, paths)` selects records for one
  task's mode and paths and returns matched paths and conditional records. Its
  `binding` covers only the selected records, so changing an unrelated preference
  leaves the task's binding unchanged.

## Manual equivalents

Nothing is imported from dk-workflows: no settings, preferences, source choices,
request history or journals. To carry an old setting over, read it in the old
installation and restate it as a new ask:

- For settings and prompts, ask `dk-config`.
- For preferences, ask `dk-preferences`, with concrete selectors and modes.
- Re-establish each permission deliberately. A saved permission still needs a
  per-request authorization.

Old instruction-source overrides have no equivalent yet. Onboarding reports
which sources admission consumes. An old prompt kept in a file can be restated
as a [resource-backed prompt](#resource-backed-prompts) of the target
repository.

## Verification

[`tests/unit/test_configuration_skills.py`](../tests/unit/test_configuration_skills.py)
uses a disposable repository, the real configuration file store and SQLite
ledger, and a fail-closed fake engine. The engine has durable gates, native
claims that reconcile on replay and scripted validator sessions. Any unscripted
session or unconfigured operation fails. Each case asserts its transport call
counts and, where it matters, the number of distinct sessions.

- **Onboarding.** Fresh discovery saves nothing: no configuration or state
  directory, gate or checkout change. The tests also cover unreadable, unsafe
  and uninspected sources; a session that upgrades a status, governs with
  evidence, cites a line outside its source, writes, runs a command, loads a
  skill or runs another role; existing and invalid configuration; and preset,
  permission, skill and authorization expansion.
- **Presets.** The role prompts and options match the baseline. Invocation
  prompts go through the shared validator. `onboard-repository` composes into a
  `dk-pr-fix` plan, and the configuration adapters and repository targets reject
  there.
- **dk-config.** A transient explanation; an exact write with readback; a
  settled request that runs again with no session; clarification and resume
  with no new session; a lost session response reconciled through its claim; a
  lost write response settled by readback; a concurrent writer; a custom prompt
  accepted and rejected by the shared validator; out-of-entry or invalid
  operations that are never written; a resource-backed prompt pinned, assessed
  by the validator on the pinned bytes and read back, a referenced resource
  that cannot be removed alone, and stale, foreign-root, traversing, linked,
  missing and malformed resource declarations; and saved entry options set,
  shown and cleared (in [`tests/unit/test_alternatives.py`](../tests/unit/test_alternatives.py)).
- **dk-preferences.** Explicit modes, stable IDs and readback; duplicate reuse;
  saved modes kept on update; overlaps that need the user, with invented answers
  rejected; disjoint and compatible additions; the personal and repository scope
  limit; and composed PR admission that consumes and then reuses a saved scoped
  preference.
- **Native controls.** Controls reach the assignment and must match the
  engine observation; they change the onboarding claim and the saved request
  ID; a session that ignores them blocks; unknown, malformed and other-entry
  controls reject; and `claude-sdk` rejects only a reasoning effort.
- **Selection.** Mode, path, exclusion, glob and condition selection; a binding
  that stays unchanged when an unrelated preference changes; conservative
  overlap detection; and malformed scopes and request targets.

[`tests/unit/test_configuration_binding.py`](../tests/unit/test_configuration_binding.py)
runs the same procedures through `configuration_binding.EngineTransport` over a
fake engine port. The port records every installed-workflow run, keeps one run
per correlation key and keeps gate records; an unscripted session or validator
run fails. It covers the descriptor rows, `SKILL.md` files and the preset and
`configure.yml` shapes and its dedicated policy definition; onboarding that
blocks without controller evidence and saves nothing; with the pinned tool-free
controller grant, onboarding from exact source text, a saved change written once on the host
and settled again with no run, a lost response reconciled to the retained run,
questions through one engine gate resumed with a new claim, and the
`dk-preferences` and explanation presets; the model control and a blocked
reasoning effort; and definition, mode, mailbox, provider and output checks.
It also checks exact public graph hashes, static-job/schema equivalence and
reconciliation of each permitted entry/mode pair to its original legacy run.

[`tests/unit/test_configuration_engine.py`](../tests/unit/test_configuration_engine.py)
uses the pinned development CLI with temporary descriptor bindings of the three
unchanged static leaves. Four cases use inputs prepared by the actual host
binding: onboarding, explanation, a configuration proposal and a preference
proposal. Each scripts a separate typed synthetic receipt, reopens the completed
run and resumes with exactly one invocation and one session. Recovered outputs
retain the original worker, invocation, session fingerprint and schema result.
The synthetic fixture profile still rejects at production host policy checking.
These cases are a required package-build gate before output retention; they do
not change the 41 shipped fixtures or create public internal skills. They do not
verify assignment delivery from the native transcript, interrupted continuation,
provider adherence or the generated host dispatch route.

[`tests/unit/test_installed_preferences_engine.py`](../tests/unit/test_installed_preferences_engine.py)
adds the preference entry's own installed component. With `CF_PLAN_ENGINE` set
to the exact package-build pin, it builds both host packages, relocates them
read-only and dispatches `dk-preferences` against an isolated repository target.
The real controller runs the configuration and independent assessment sessions;
the canonical writer saves one preference with the requested review mode and
include/exclude selectors. Pending and completed reentry retain the original
claims. After the controller stops, the test backs up and deletes suite state
and the saved configuration, restores them, performs an idempotent upgrade at
the current schema, and cold-starts the controller. The original write and two
native results remain, with no additional provider turn. This checks current
schema upgrade recovery; it does not replace the separate legacy migrations.
Actual package, configuration, write and native-run identities remain in the
selected test log, along with controller cleanup. The SDK provider protocol is
scripted and offline. No released combination or live provider is qualified.

The bounded catalog selectors are `installed-preferences-provider-oracle`
(30 seconds, Node required) and `installed-preferences-recorded-engine`
(900 seconds, the exact `CF_PLAN_ENGINE` pin and Node required). The runtime
case belongs to the E2E catalog tier and can be selected directly with
`python3 -B -m unittest -v test_installed_preferences_engine.InstalledPreferencesEngine`
using `PYTHONPATH=tests:.`; the unit/component piece runner refuses that tier.

[`tests/unit/test_installed_onboard_engine.py`](../tests/unit/test_installed_onboard_engine.py)
provides the onboarding entry's own recorded-engine component. Both generated
read-only host packages deliver the exact discovered source text to a native
session and return selected rules, evidence-only rules and saved settings as
read-only subject evidence. The test deletes and restores suite state and the
saved settings with the controller stopped; reentry after a cold restart keeps
the original report, native result and one provider turn. A separate incomplete
report keeps an uninspected source and its gap across the same restore. No
configuration ledger, setting change or input gate is created. The local SDK
protocol is scripted; actual native-run/report identities and controller
cleanup remain in the selected log, with release and live qualification pending.
The selectors are `installed-onboard-provider-oracle` (30 seconds) and
`installed-onboard-recorded-engine` (1200 seconds, E2E). They require Node; the
runtime case also requires the exact `CF_PLAN_ENGINE` pin and is selected with
`python3 -B -m unittest -v test_installed_onboard_engine.InstalledOnboardEngine`
under `PYTHONPATH=tests:.`.

`tests/unit/test_dk_pr_fix.py` covers the [handoff](#per-task-preference-handoff):
the verbatim selectors, agreement with `resolve()`, a writer keeping a
preference that selects no captured path while a reviewer drops it, mode
narrowing at prepare, and a writer's claim from a relocated read-only install
that receives both implementation preferences, one with its changed path and
one with none, and no review preference.

## What remains

- These procedures run as engine-managed native sessions only once a released
  engine ships Agent Workflow
  [#129](https://github.com/dk-code-factory/agent-workflow/issues/129) and
  [#130](https://github.com/dk-code-factory/agent-workflow/issues/130). Both are
  closed on upstream main, but no release contains them. No local controller or
  launcher stands in for either.
- Agent Workflow [#151](https://github.com/dk-code-factory/agent-workflow/issues/151)
  is implemented on upstream main. Its local Claude SDK policy is integrated
  here; Codex, container native sessions and broader read grants are unsupported
  by this binding. An actual engine host port must attest suite capabilities
  separately; generic provider booleans do not establish them.
- A per-run `reasoning_effort` blocks in the binding: the engine takes it only
  from an agent definition. A `model` is passed and must be reported back; no
  provider is shown to honor either.
- Package fixtures now admit the unchanged configuration workflow under an
  explicit synthetic local-Claude profile from
  [Agent Workflow #188](https://github.com/dk-code-factory/agent-workflow/issues/188).
  Four success cases cover explanation, configuration proposal, preference
  proposal and onboarding. Their typed controller receipts are separate from
  scripted business output; reopening and resuming each completed one-turn graph
  retains the original invocation with no redispatch. Missing receipts, broader
  grants and foreign sessions reject. This profile is deliberately different
  from the production SDK profile accepted by the Python host binding; it is
  not added to that allowlist. The fixtures run neither the host procedure nor
  its validator or writer, and establish no provider adherence or live session.
  See [packaging](packaging.md#what-remains-blocked) for the exact evidence limits.
- Saved instruction-source overrides have no equivalent yet. Admission consumes
  the root guidance closure for every run, so an override changes what governs
  all runs and needs its own admission design.
- The per-task handoff selects preferences by the PR's captured paths. A
  writer's preference that selects no captured path is applied by the session
  to the paths it changes; nothing checks that. A condition is passed to the
  session, never evaluated.
- Real configuration-agent and validator adherence needs separate authorization.

Clarification now uses the static `workflows/assess-clarify.yml` graph inherited
from `validator_binding.EngineTransport`. New semantic assessments of proposed
custom inputs use `workflows/assess-validate.yml`. Both preserve the existing
request/evidence identities. Legacy `assess.yml` remains unchanged for retained
runs; the host port must reconcile original correlation keys before admitting
new work. See [assessment recovery and verification limits](semantic.md#engine-binding).

The staged development package now connects the public `dk-config` explanation
route to the existing host procedure through the engine's generated dispatcher.
It selects the shipped static leaf with an immutable derived descriptor, binds
only the actual selected occurrence through pure inspection, and verifies the
final exact assignment before configured session admission. The public workflow
bytes remain unchanged for retained runs. See [installed configuration
inspection](installed-dispatch.md) for its versioned request envelope, pending
session and recovery behavior, captured-source checks and verification limits.

Changes, custom prompts, supplied skills, other entry procedures and complete
installed-runtime qualification remain pending. The delivered #226/#227/#237
APIs are consumed within this bounded route; a source pin or pure report alone
establishes no live-provider or released-engine compatibility.

The default acceptance CI plan runs the onboarding and preferences unit
references. Their explicit installed runtime selectors remain in the E2E
catalog for separately bound engine qualification; unit receipts do not
establish native or release parity.
