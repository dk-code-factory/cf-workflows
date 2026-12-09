# Supplied skills

A user can have one selected task occurrence performed by their own skill
instead of the baseline adapter. [`cf_workflows/skills.py`](../cf_workflows/skills.py)
holds the suite's side of this: which session loads which admitted skill, and
which engine-observed evidence covers the occurrence. Agent Workflow
[#139](https://github.com/dk-code-factory/agent-workflow/issues/139) owns the
rest: capturing the admitted bytes, loading them into an engine-owned plugin,
hiding host, repository and bundled skills, and retaining the provider events.
Its documented profiles and reusable-workflow selection support are on
[Agent Workflow main](https://github.com/dk-code-factory/agent-workflow/blob/a2346099c92b62249f5c9e672846922caeed90ee/docs/AGENT_TASKS.md),
but in no published engine release. Source plans can specialize the installed
graph with exact skill inputs. Runtime qualification stays pending.

Admission checks the shipped provider profiles. The installed specialization
also requires a pinned model and rejects writing occurrences and replacement of
the multi-session alternatives procedure, which the shipped path cannot run.

## Selecting a skill

A scope's `skills` array declares the skill as files pinned by digest (see
[admission](admission.md)). A task selection names it by ID:

```json
{"task": "review", "skill": "lint-skill"}
```

The skill directory must match the upstream `{directory: /absolute/path}`
skill input:

- It contains no symlinks. Its only skill entry is a top-level `SKILL.md`; a
  nested `SKILL.md` or any other `entry` rejects.
- `SKILL.md` frontmatter has exactly `name` and `description`, each a
  single-line YAML string. Authority-changing metadata such as `allowed-tools`
  or `model` rejects, and so do block scalars, flow collections and plain
  values that YAML resolves to a boolean, number or null. Quote such values.
- The frontmatter `name` equals the record's `name`: lowercase words joined by
  single hyphens, at most 64 bytes.
- `SKILL.md` is valid UTF-8 and at most 64 KiB after Go's JSON string escaping.
  `<`, `>` and `&` count six bytes each.
- Every declared file other than `SKILL.md` becomes a selected resource, at
  most 128 of them.

Admission does not accept the upstream `{package: {root, digest, skill}}` form;
a skill is always a directory pinned by its file digests.

The record may add literal `arguments`, a string of at most 64 KiB without NUL
or `${{` expressions. It may also declare `children`: at most one required
child in Agent Workflow's constrained Claude profile.

```json
{"name": "review", "prompt": "Review the retained reference and return the full result.",
 "description": "Review retained reference", "resources": ["refs/rules.md"]}
```

`name` follows the skill-name pattern in at most 48 bytes. `prompt` and
`description` are literal text, and the description is at most 512 bytes.
`resources` lists distinct declared files other than `SKILL.md`, at most 32 of
them. The profile fixes the rest, so a declaration that sets it rejects:
`tools: [Read]`, `model: inherit`, `max-turns: 2`, `max-calls: 1` and
`background: false`. Without a declaration, no child agent is permitted.
Host-installed fields (`host`, `installed_version`, `qualified_name`) reject, so
a skill from the user's Codex or Claude host is never used.

## Runtime profiles

A plan that selects a skill needs semantic assessment ([semantic.md](semantic.md)).
Every deployed runtime may run the selected occurrence, so each one must use a
provider that #139 supports and offer that provider's profile before any claim.
The profile names are the ones upstream pins in `pkg/clirunner/skill.go`:

| Runtime provider | Required profile | Rejects |
| --- | --- | --- |
| `claude-sdk` | `claude-sdk@0.3.332/local-skill-v1` | |
| `claude-sdk`, skill declares a child | `claude-sdk@0.3.332/sonnet46-one-read-child-v1` | |
| `codex-app-server` | `codex-app-server@0.172.0/local-skill-no-delegation-v1` | children, nonempty `arguments`, a `sandbox` other than `read-only` |
| any other provider | none | every supplied skill |

Every skill runtime must declare `execution: {mode: local}`. An agent without
its own `execution` inherits the deployment's container execution upstream
(`pkg/clirunner/config.go`), so it rejects like `execution.mode: container`.
A provider outside the table, a runtime without explicit local execution, a
Codex child, Codex arguments or a Codex `sandbox` other than `read-only` (unset
is allowed) reject before the engine is queried. A missing profile rejects after the one capability query.
The required profiles are recorded per runtime in the snapshot as
`capabilities.skill_profiles`. Plans without supplied skills need none of this.

Structural admission validates an optional literal model declaration and includes
it in the validator input and skill acceptance binding. Installed specialization
requires that model and checks `claude-sonnet-4-6` for the child profile. Its
checked-in role template has no reasoning-effort override. The engine then
admits the effective model, the absence of an effort override and the Claude
role ceiling (only the `Read` tool and no MCP grants).

## Session bindings

`session_plan(admitted)` returns one binding per selected occurrence. It reads
only the admitted snapshot, so changing or removing the skill source after
admission changes nothing. Each binding has:

- `occurrence`: the installed workflow's stable occurrence ID, computed exactly
  as `prepare.py` does;
- `skills`: `[]`, or the one admitted skill with its digest, files, resources
  and arguments. It also names the engine-owned `plugin` (`aw-<name>`) and the
  `qualified` Claude command (`aw-<name>:<name>`);
- `controls`: whether the session gets the skill tool and the agent tool, and
  the permitted child agent type (`aw-child-<name>`);
- `evidence`: the required invocation, child and terminal outcome;
- for a selected occurrence only: `input`, the admitted directory for the
  `type: skill` workflow input, as `{directory: {root, path}}` relative to a
  named root (it is resolved to the upstream absolute `{directory: /abs}` when
  the workflow is wired); `selection`, the `with.skill` block (`input`,
  `arguments`, `resources`, `evidence: {invocation: required, children}`,
  `children`); and `output`, which is `{format: json, repair-attempts: 0}`
  because #139 rejects output repairs for a selected skill;
- `publication: false`: a skill never publishes. Effects go through the helper
  intents;
- `binding`: the digest of all of the above.

Only the selected occurrence loads its skill. Sibling bindings are identical to
the same plan without the skill, so their completed work stays reusable. When a
skill performs a review, `verification` names the separate baseline verifier
session (`finding_verification`, no skills) that must verify its findings.

## Evidence and coverage

`coverage(binding, records)` decides an occurrence from the engine's records of
its sessions: the original one, then every `resume`, `retry` or `checklist`
continuation. Each record (`kind: session_observation`, `source: engine`) carries
the skills loaded into that session, the provider's original events and the
session's terminal outcome. This record envelope is this suite's contract; the
events inside it are the native ones #139 retains. Each loaded skill has a
`name`, `sha256` and `locator`. The admitted skill must be registered in its
engine-owned plugin: as the Claude command `aw-<name>:<name>`, or as an absolute
Codex path ending in `skills/<name>/SKILL.md` under the retained root. The
engine owns that root, so a Codex locator is checked by shape and the admitted
digest identifies the skill. An invocation counts only when its locator equals
that registration, so a same-named host, repository or other plugin skill never
counts. These event sources are read:

| Provider | Invocation | Children |
| --- | --- | --- |
| Claude | `Skill` tool use with only `skill` and `args`, completed by its own successful tool result (`success`, matching `commandName`); `args` must equal the admitted arguments | `Agent` tool use whose `subagent_type`, `prompt`, `description` and `run_in_background: false` equal the declaration, `parent_tool_use_id`, then `task_started`/`task_notification` |
| Codex | the native `skills.selected_skill_instructions` user fragment on the session's thread and turn, with `skills` provenance and the exact admitted `SKILL.md` bytes. A `turn/start` `skill` input is only a request. | none: any `collabAgentToolCall` or `subAgentActivity` fails, because the profile disables delegation |

| Status | Meaning |
| --- | --- |
| `covered` | Every session loaded exactly the admitted skills. The skill was invoked, its latest invocation ran the declared child once to completion, and the last session completed. |
| `incomplete` | Evidence is missing or does not match: no invocation (including a Claude call without its successful result), a missing, duplicate or unfinished child, a failed last session, or only report material. |
| `failed` | An unadmitted or same-named skill with another digest was loaded, the admitted skill was registered outside its plugin or was missing from a session, another locator, other arguments or other instruction bytes were invoked, a malformed Codex fragment was seen, or an undeclared, differently controlled, nested or Codex child started. |
| `reconcile` | The last session was interrupted, its outcome is unknown, or a writing occurrence failed. Its original effects must be reconciled first. |

The result's `reconcile` flag is true whenever reconciliation is needed, even
when a violation in the same session makes the status `failed`.
`attempt_allowed` is false while that flag is set and once the occurrence is
covered.

Records from any other source are ignored, so a report that claims an invocation
or children never establishes coverage. A resumed or checklist session must show
the skill re-registered. Codex needs the retained root registered again on the
new process; it emits no new fragment, so the original invocation still counts.
Claude needs the same plugin. Without it the occurrence fails visibly instead of
completing without the skill. Readiness keeps its own gate in
[dk-pr-fix](dk-pr-fix.md#budgets-occurrences-and-continuation); coverage of a
skill occurrence never implies it.

## Installed graph specialization

The source integration consumes Agent Workflow #152 at `a2346099c92b62249f5c9e672846922caeed90ee`.
That engine admits selections inside reusable workflows and catalog-selected
agents, and retains their binding on ordinary retries and checklist continuations.
No published engine release or verified host/provider combination is implied.

A selected skill must also declare `model`, an explicit pinned model name. The
shipped Claude child profile requires `claude-sonnet-4-6`; neither selected
profile accepts a reasoning-effort override. The source integration accepts
read-only task occurrences only, matching the shipped profiles. A selected
skill cannot replace the multi-session alternatives procedure. Unsupported
shapes reject before staging or target execution.

[`skill-specialization.yaml`](../cf_workflows/workflows/dk-pr-fix/skill-specialization.yaml)
declares the selected initial job, exclusion and acceptance guards, dependencies,
result routing, role definition and every reusable input-forwarding edge.
[`skill_installation.py`](../cf_workflows/skill_installation.py) materializes that
checked-in YAML during preflight using bounded literal substitutions and admitted
list expansion. Python does not define branches, choose stages or discover edges.
Agent Workflow requires literal
skill input names, resources and child controls, and scans selections even in
branches a run skips. Therefore the ordinary installed graph stays unchanged
for plans without skills. A selected plan gets a separate content-addressed
graph under its private state namespace, never in the target checkout or source
installation. Development-time `skill-graph.json` templates contain parsed
source documents and the declarative materialization recipe paired with their
SHA-256 hashes. Preflight rejects a stale template. Changes to reusable callers
must also update the recipe's explicit forwarding list, checked by tests.
Maintainers regenerate them with:

```sh
python3 -B scripts/update_skill_graph.py
python3 -B -m cf_workflows.dk_pr_fix
```

The derived graph is JSON serialized as YAML, using only the standard library
at runtime. It declares each captured skill as an exact `type: skill` input,
forwards it through the reusable graph, and instantiates the declared initial
native branch for each selected occurrence with literal resources, child controls and a pinned model.
Other occurrences retain the ordinary empty-skill branch. Findings still reach
the independent baseline verifier. The helper plan includes the selected
binding and definition digest in its occurrence's local helper projection.
The engine's global runtime fingerprint also binds every task, as described below.
A successful selected initial branch carries its binding outside the model's report;
a report claiming skill success cannot supply that engine branch.

`stage_request(prepared)` stages the request and derived installation and returns
the request reference string. Read `prepared['installation']['root']` for the
derived package path. Staging updates that installation metadata with its separate
closure; `certified` stays `false` and the original package closure remains its
provenance. The version 1 manifest (`schema_version: 1`) declares original files,
every materialized graph and role, and every admitted source byte. Engine admission then captures those retained
sources and owns skill loading, native consumption evidence, child permits,
terminal checks, uncertainty and remaining turn allowances. Application helpers
never launch providers or replace the engine's evidence checks.

Resume the original engine execution using its retained snapshot. Do not repeat
preflight against changed or deleted user skill sources. To inspect retained
application resources, `skill_installation.verify(prepared['specialization'])`
checks the original closure without consulting those sources. Missing or
modified artifacts block. Staging an already retained specialization cannot
recreate a deleted original directory; restore its original backup instead.

## What remains blocked

- Packaged host entry reachability remains pending under #36. The source
  preflight and specialization modules are not yet part of the generated host
  launcher's runtime closure; source tests do not establish that installed path.
- Native execution and live adherence remain unverified. No released engine
  contains the required capabilities; the plugin's released engine pin and
  separate acceptance records still govern supported operation.
- Engine `admittedFingerprint` hashes the entire admitted graph and every skill
  admission (`pkg/workflows/integer_expression.go` at the source pin). Changing
  one skill therefore changes the global helper execution fingerprint. Original
  claims and consumed budgets remain retained. The helper fingerprints every
  task with that global value, so a changed skill graph currently refreshes
  unaffected siblings too. Local helper projection tests hold the runtime value
  fixed and do not establish selective engine reuse. The global safety binding
  stays intact; selective reuse remains an outstanding issue criterion.
- Supplied-skill fixture admission and typed observations are available under
  [Agent Workflow #190](https://github.com/dk-code-factory/agent-workflow/issues/190).
  `test_skill_installation_runtime.Specialization.test_engine_runs_selected_skill_and_plain_sibling_with_completed_recovery`
  stages a real specialization and adds fixture stimuli only to a disposable copy.
  Its actual `dk-pr-fix` entry traverses the unchanged reusable graph: eleven
  scripted helpers and two Codex native responses finish with one selected worker
  and one ordinary sibling. The selected worker's complete observation binds its
  original session, plan and source digest. Completed reopen/resume keeps thirteen
  dispatches and the original two sessions. Missing observations, a foreign
  session and a wrong entry hash stop after five dispatches with incomplete skill
  evidence; successful business text cannot replace it.
- Four incoming-review cases in `tests/unit/test_review_skill_installation.py` stage
  a real `dk_pr_review.preflight` specialization and execute its unchanged
  `review.yml` entry. The review-mode prepare input reaches the scripted helper;
  a review stage with fixes disabled runs a selected reviewer, an ordinary
  reviewer and a separate verifier. Fourteen helper responses and three native
  responses have three distinct worker/session identities in the initial
  invocation records. Only the selected reviewer has a skill observation.
  Completed reopen/resume checks seventeen dispatches, three stored sessions
  and remaining budgets; the recovered skill summary binds the selected
  reviewer identity. The ordinary reviewer and verifier's retained
  worker-to-session mappings are unverified. No fix claim or publication
  operation is dispatched.
  Missing, foreign-session and wrong-digest observations stop after five
  dispatches, before the sibling or verifier starts. These are additional
  scripted graph checks, not execution of the Python review policy or providers.
- Claude's synthetic no-child profile exists, but the unchanged shared graph
  rejects before dispatch: catalog definitions declare `reasoning-effort`, which
  the Claude native-task adapter does not support. The test preserves this
  zero-dispatch rejection. Other profile and per-entry fixture coverage remain
  pending. No alternate graph or changed production role is used to claim success.
- These results remain `fixture-control-flow`. Helper responses and native
  observations are scripted, not Python helper or provider executions. Public
  fixture summaries expose worker/session/plan/source identities and evidence
  completeness, not raw child output, tool rows or usage records. Source-removal
  and child accounting recovery have upstream Go tests; they are not established
  by this consumer's completed-run fixture. Package verification explicitly runs
  the consumer test with its exact source-built CLI.
- Broader Claude child shapes, Codex children and writing skill profiles need
  upstream support. Multi-pass coordinators exceed the shipped one-child profile.
- Real provider-session and user-supplied-skill adherence need separately
  authorized live evidence. None was run for this source integration.
