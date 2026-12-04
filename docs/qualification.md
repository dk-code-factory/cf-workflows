# Acceptance matrix and release evidence

[`baselines/acceptance-matrix.json`](../baselines/acceptance-matrix.json) traces
each of the 29 [inventory](inventory.md) rows to the code that implements it,
its own deterministic scenarios and its compatibility status. It also maps the
nine inherited dk-workflows defects to deterministic tests with merge
provenance, lists the configuration-admission cases, and holds the places for
separately authorized live evidence. Nothing in it is a support claim: no row
is implemented, no host/provider/engine combination is verified and no live
acceptance has been performed.

The recorded `InstalledProspectivePlans` gate covers both generated host packages
through the real public CLI: unchanged fix/review, CI, both prose and all three
feedback graphs, exact prepared private-request references and input identities,
repeat capture, custom-input non-assessment and rejection of unknown inputs,
runtime mismatch, uncertified stock-Codex tools and changed role bytes. Its two
tests assert 38 dispatches and no target/install/state writes, controller,
provider/helper/secret execution or network effect. This is prospective
structural evidence only: helper boundaries remain pending and not admitted.
It qualifies neither all 29 rows nor any runtime, native host or release.

## What each row records

| Field | Meaning |
| --- | --- |
| `skill` | The exact inventory name. A name that is not an inventory row is rejected as an alias |
| `delivery_issues` | The cf-workflows issues that deliver it; must include the inventory's delivery issue |
| `behavior`, `documentation` | The implementing modules or installed workflow files, and the entry guide |
| `direct` | Scenarios that drive this entry on its own. At least one is cited by no other row |
| `composed` | Scenarios that run it inside a shared `dk-pr-fix`/`dk-pr-review` plan, or show the boundary |
| `recovery` | Recovery (lost responses, interruption, restore) or permission-denial scenarios |
| `composition` | `shared_workflow` (runs in a shared plan), `delegate` (a compatibility entry running its delegate) or `boundary` (the shared plan refuses it, so its composed scenario is that refusal) |
| `status` | `parity` (equals the inventory), `deterministic`, `installed_workflow` (equals the plugin descriptor), `native_execution`, `live_acceptance` |
| `remaining` | What stands between the row and supported behavior |

Intentional differences stay in the inventory row (`intentional_differences`)
and must be non-empty. Each reference is one test method in unittest form,
`module.Class.test_name`, relative to `tests/`.

## Checker

```sh
python3 -B scripts/check_acceptance.py          # static checks
python3 -B scripts/check_acceptance.py --run    # also runs each referenced test on its own
```

[`scripts/check_acceptance.py`](../scripts/check_acceptance.py) uses
[`cf_workflows/qualification.py`](../cf_workflows/qualification.py), the standard
library and local Git only. It rejects:

- a missing, duplicate or extra row, a row named by an alias, and any field
  outside the schema (for example `same_as`), so a row cannot point at another;
- a reference to a module, class, suite or count instead of one test method, a
  row with no direct, composed or recovery scenario, and a row whose direct
  scenarios are all cited by other rows;
- a reference to a test method that does not exist (parsed from the sources,
  not imported);
- a parity status that differs from the inventory, an `installed_workflow` that
  differs from `plugin.yaml`, and a `native_execution` or `live_acceptance`
  status that the recorded evidence does not support;
- a defect list that is not exactly the nine inherited defects, a defect test
  that does not name its defect (`dk-workflows#N` in its body or docstrings, or
  `test_N_` in its name), and a defect test that is absent from its class in
  every listed merge commit or whose merge commit is not an ancestor of `HEAD`;
- an admission-case list that is not exactly the required cases;
- an installed, not yet implemented row whose `remaining` does not name the
  missing engine release or universal host admission/entry gap, omits a current
  [fixture blocker](#consumer-integration-blockers-per-row)
  its installed workflow graph has, cites a fixture blocker absent from that
  graph, or represents delivered engine features as current missing capabilities;
- a missing implementing path or guide, a path outside the repository, and row
  names, composition or native statuses below that differ from the matrix.

With `--run`, every referenced test runs once on its own and the report names
each failing row, defect and case. A skipped, erroring, unloadable or not-run
test fails like a failing one. The full suite passing does not count for any
row. The checker never contacts a network.

## Rows

All 29 rows have deterministic direct, composed and recovery or denial
scenarios. No row has qualifying native-session evidence from its installed host entry, so every row's
native execution and live acceptance are `pending` and every parity status is
`not_implemented`.

| Skill | Composition | Native execution | Delivery | Plugin descriptor | Direct / composed / recovery |
| --- | --- | --- | --- | --- | --- |
| `cf-workflows:dk-pr-iter` | shared_workflow | pending | #24, #25 | listed | 4 / 2 / 4 |
| `cf-workflows:dk-pr-fix` | shared_workflow | pending | #14, #15, #16, #23, #27 | listed | 13 / 4 / 22 |
| `cf-workflows:dk-pr-review` | shared_workflow | pending | #23, #24, #25, #27 | listed | 4 / 7 / 7 |
| `cf-workflows:dk-repo-onboard` | shared_workflow | pending | #26 | listed | 4 / 2 / 5 |
| `cf-workflows:dk-config` | boundary | pending | #26 | listed | 5 / 2 / 7 |
| `cf-workflows:dk-preferences` | shared_workflow | pending | #26 | listed | 4 / 3 / 4 |
| `cf-workflows:dk-issue-alternatives` | shared_workflow | pending | #27 | listed | 4 / 3 / 3 |
| `cf-workflows:dk-pr-alternatives` | shared_workflow | pending | #27 | listed | 6 / 3 / 5 |
| `cf-workflows:dk-alternatives-review` | delegate | pending | #27 | listed | 4 / 1 / 1 |
| `cf-workflows:dk-pr-review-alternatives` | boundary | pending | #27 | listed | 3 / 2 / 2 |
| `cf-workflows:dk-plain-english` | shared_workflow | pending | #33 | listed | 5 / 4 / 4 |
| `cf-workflows:dk-asd-ste100` | shared_workflow | pending | #33 | listed | 4 / 2 / 3 |
| `cf-workflows:dk-code-simplify` | shared_workflow | pending | #29 | listed | 3 / 2 / 3 |
| `cf-workflows:dk-pr-reviewers-run` | shared_workflow | pending | #29 | listed | 4 / 3 / 3 |
| `cf-workflows:dk-pr-approvers` | boundary | pending | #29 | listed | 6 / 2 / 5 |
| `cf-workflows:dk-pr-feedback-read` | shared_workflow | pending | #30 | listed | 2 / 1 / 2 |
| `cf-workflows:dk-pr-feedback-address` | shared_workflow | pending | #30 | listed | 3 / 1 / 2 |
| `cf-workflows:dk-pr-feedback-reply` | shared_workflow | pending | #30 | listed | 2 / 1 / 2 |
| `cf-workflows:dk-pr-review-post` | shared_workflow | pending | #31 | listed | 4 / 1 / 3 |
| `cf-workflows:dk-pr-description` | shared_workflow | pending | #32 | listed | 5 / 2 / 5 |
| `cf-workflows:dk-pr-decisions` | shared_workflow | pending | #27, #28 | listed | 4 / 4 / 5 |
| `cf-workflows:dk-commit-split` | shared_workflow | pending | #34 | listed | 5 / 2 / 6 |
| `cf-workflows:dk-pr-split` | shared_workflow | pending | #34 | listed | 4 / 2 / 5 |
| `cf-workflows:dk-pr-publish` | shared_workflow | pending | #31 | listed | 3 / 1 / 3 |
| `cf-workflows:dk-ci-approve` | boundary | pending | #35 | listed | 3 / 2 / 5 |
| `cf-workflows:dk-ci` | shared_workflow | pending | #35 | listed | 7 / 5 / 11 |
| `cf-workflows:dk-ci-flakes` | boundary | pending | #35 | listed | 5 / 2 / 4 |
| `cf-workflows:dk-commit-message` | shared_workflow | pending | #32 | listed | 4 / 2 / 2 |
| `cf-workflows:dk-issue` | shared_workflow | pending | #32 | listed | 5 / 2 / 5 |

`dk-pr-iter`, `dk-pr-fix`, `dk-pr-review`, the three feedback entries,
`dk-pr-publish`, `dk-pr-review-post`, `dk-plain-english`, `dk-asd-ste100`,
`dk-pr-decisions`, the three reviewer entries, `dk-pr-description`,
`dk-commit-message`, `dk-issue`, `dk-commit-split`, `dk-pr-split`,
`dk-repo-onboard`, `dk-config`, `dk-preferences`, the four alternatives entries
and the three CI entries are the 29 rows in the plugin descriptor. `dk-pr-iter` routes to the `dk-pr-fix` or
`dk-pr-review` workflow ([routing](review.md#installed-entry)). The two prose
entries are presets over the installed workflow
([prose cleanup](prose.md)), `dk-pr-decisions` presets reconciliation and
publication ([decisions](decisions.md#installed-workflow)), the three drafting
entries preset one drafting occurrence ([drafting](drafting.md#installed-workflow)),
the two splitting entries preset one assessment and its local operation
([splitting](splitting.md#installed-workflow)), the three configuration
entries are presets over `configure.yml`, which defines their native session
for the repository host-side procedure ([configuration](configuration-skills.md#installed-workflow)),
and `dk-ci` and `dk-ci-approve` preset observation and fork approval while
`dk-ci-flakes` runs its own evidence, report and check ([CI entries](ci-skills.md#installed-entries)),
and the four alternatives entries are presets over the shared workflow
([alternatives](alternatives.md)).
These are source workflow compositions. All 29 generated host launchers bypass
the repository admission procedures: the runtime closure currently ships helper
Python, while admission, configuration and specialization modules remain in the
repository. The descriptor has no custom dispatch hook and its generated script
is reserved. Listing a row establishes no runnable installed host procedure or
released-engine compatibility.

### Consumer integration blockers per row

Every installed row still needs a published engine release and its own runtime
and live evidence. Two additional gaps apply to all 29 host entries:

- [Agent Workflow #191](https://github.com/dk-code-factory/agent-workflow/issues/191):
  integrate the delivered captured-plan report and identity-bound execution
  contract, including the parameterized controls and explicit orchestration
  envelope delivered by [#226](https://github.com/dk-code-factory/agent-workflow/issues/226).
  Runtime-dependent work stays pending until imminent admission. Provider-wide
  doctor booleans still cannot stand in for exact role/occurrence evidence.
- [Agent Workflow #193](https://github.com/dk-code-factory/agent-workflow/issues/193):
  package the suite runtime and connect its generated dispatcher route to
  admission, results and durable gates. The scoped sessions, bound start,
  independent result receipts and gate reads delivered by
  [#227](https://github.com/dk-code-factory/agent-workflow/issues/227) need consumer
  wiring across the full suite. The effect-free installed inspection API from
  [#237](https://github.com/dk-code-factory/agent-workflow/issues/237) is delivered
  by [#239](https://github.com/dk-code-factory/agent-workflow/pull/239). The
  [bounded installed configuration explanation route](installed-dispatch.md)
  consumes pure admission and bound sessions, with actual-package pure fixtures
  and fake-port execution/recovery evidence. Full installed-entry qualification
  remains pending.

The checker requires both citations on each unfinished installed row. It derives
neither host gap from YAML and infers no runtime compatibility from source.

Fixture requirements remain separate from current missing capabilities. The
checker follows each descriptor workflow through local `uses:` calls and reads
required-secret declarations (#187) and literal or catalog-selected definitions
with a root `tool-policy: read-only` field (#188). The policy check reads actual
definition bytes; a role or workflow name alone establishes no policy.
Both fixture capabilities are consumed from the exact pinned development source,
so none of the installed graphs currently derives a missing fixture API. Their
issue numbers belong in delivered source provenance, not unfinished rows' lists
of absent capabilities. Optional secrets and forwarded values are not required
secret declarations. Future missing fixture capabilities must still be cited
only on the rows whose graphs require them. These are deterministic boundaries,
not evidence of live runtime behavior.

The scanner reads the package's structurally checked block-form YAML with the
standard library. It follows direct declarations and literal definition paths,
including catalog choices, and ignores comments. Package and engine structural
checks own YAML admission; this scanner is not a general YAML parser and runs no
engine. A passed scan proves only consistent recording of current fixture gaps.

A row must also name the missing release as `after a released engine ships` or
`no release contains`; `never run through a released engine` alone does not
qualify. Agent Workflow [#134](https://github.com/dk-code-factory/agent-workflow/issues/134)
(managed provider parity) stays capability-specific. Supplied-skill fixture support under
[#190](https://github.com/dk-code-factory/agent-workflow/issues/190) is consumed
by a specialized Codex PR-fix graph with an ordinary sibling and completed-run
recovery. Claude catalog admission still rejects its reasoning-effort controls;
broader profiles and per-entry coverage remain pending.

Changing skill bytes changes the engine-wide execution fingerprint. The suite
currently stamps that fingerprint on every task, so changed graphs rerun sibling
tasks while retaining their budgets. Resuming the original retained graph can
reuse its own evidence. Dropping the fingerprint would also discard actual model,
policy, grant and provider changes; selective sibling reuse needs scoped attested
bindings under #191. These supplied-skill criteria do not block the default
no-skill path.

### Delivered source capabilities

The development build pins Agent Workflow
`8b9104cf2dceb3e203301a53e87a8aac2f1cf412` (embedded version `0.2.15`), recorded
in the [current development pin](packaging.md#current-development-engine-pin).
Existing fixture evidence keeps its recorded source attribution; this pin change
supplies no new fixture or released-runtime qualification. The optional completed
container revalidation from [PR #334](https://github.com/dk-code-factory/agent-workflow/pull/334)
requires a separate helper declaration; this pin makes no speed claim. Native
Claude high effort from [PR #335](https://github.com/dk-code-factory/agent-workflow/pull/335)
is limited to the pinned local SDK `0.3.332` / CLI `2.1.332` / canonical
`claude-sonnet-4-6` high profile, with original-session readback and Stop evidence.
It preserves the original catalogs and controls. This source capability and its
separate offline bridge evidence do not establish cap enforcement, live-provider,
Go final-adapter/durable-worker integration or original both-host qualification.
That source contains:

| Delivered upstream issue | Capability in the pinned source | Evidence boundary |
| --- | --- | --- |
| [#149](https://github.com/dk-code-factory/agent-workflow/issues/149) | Declared persistent package state mounted in helper containers | Local declarations and namespace staging still need installed execution and recovery evidence |
| [#150](https://github.com/dk-code-factory/agent-workflow/issues/150) | Scripted container and action-v1 helper boundaries in plugin fixtures | Installed approvers fixtures exercise scripted dispatch and recovery; helper Python does not execute |
| [#151](https://github.com/dk-code-factory/agent-workflow/issues/151) | Controller evidence for `tool-policy: read-only` in the pinned local Claude SDK profile | Suite bindings require an empty native-tool grant because all permitted source bytes arrive in typed input; Codex and broader grants reject |
| [#152](https://github.com/dk-code-factory/agent-workflow/issues/152) | Admitted skill selections through reusable workflows and catalog agents | Optional skill profiles, native fixture support, retained artifacts and changed-skill reuse still need their own evidence |
| [#187](https://github.com/dk-code-factory/agent-workflow/issues/187) | Explicit synthetic fixture secret bindings, forwarded to reusable calls and reopen/resume, with report redaction | Installed approvers fixtures exercise the unchanged graph with scripted action-v1 responses; no host credentials or helper process |
| [#188](https://github.com/dk-code-factory/agent-workflow/issues/188) | Explicit synthetic read-only task policy with separate typed controller receipts | Four installed configuration success fixtures verify original receipt identities after completed-run recovery; three receipt failures reject; the production Python host procedure and provider do not execute |
| [#190](https://github.com/dk-code-factory/agent-workflow/issues/190) | Explicit synthetic skill profiles, typed skill observations and durable child fixture evidence | Consumer fixtures cover selected Codex occurrences in PR-fix and incoming review, ordinary siblings, completed recovery and rejected evidence variants; Claude catalog effort and broader profiles remain gaps |
| [#191](https://github.com/dk-code-factory/agent-workflow/issues/191) | Side-effect-free captured-plan CLI reports and identity-bound execution/recovery | Parameterized controls and explicit orchestration boundaries are delivered by #226; runtime-dependent work remains pending, and complete suite bound-execution integration remains pending |
| [#193](https://github.com/dk-code-factory/agent-workflow/issues/193) | Generated host dispatcher hook with captured asset reads and identity/lookup/start/inspect bridge | Scoped bound sessions, narrow results/receipts and gate reads are delivered by #227, and pure inspection by #237/#239; only the bounded installed dk-config explanation procedure is connected, with broader qualification pending |

The pin also includes the installed-loader duplicate-key rejection from
[#248](https://github.com/dk-code-factory/agent-workflow/pull/248), addressing
[#245](https://github.com/dk-code-factory/agent-workflow/issues/245), and the
scheduler liveness correction during dispatcher admission from
[#249](https://github.com/dk-code-factory/agent-workflow/pull/249), addressing
[#247](https://github.com/dk-code-factory/agent-workflow/issues/247). These are
delivered source corrections; their presence does not establish installed
session execution or live acceptance for this suite.

The seven fixture issue numbers (#149–#152, #187, #188 and #190) are source
provenance, not current missing engine features, so the row checker rejects
them in `remaining`. The host issue numbers #191 and #193 identify consumer
integration gaps in those rows, rather than absent upstream APIs. No released
artifact has been qualified here against the exact required source. Source availability, integration tests and
structural checks cannot establish released-engine compatibility, native
adherence or any live acceptance record.

The source package check includes a recorded-build captured-plan gate. It admits
one literal read-only occurrence through `plan-admission --request -`, checks
its actual commit/source identity and exact native-tool intersection, then
admits the unchanged assessment/configuration leaves with classified inputs.
Eleven inspections also check effective model/turn overrides, fractional-turn
rejection and the distinction between a bound pending branch and an admitted
occurrence. A bound pending identity still carries no execution authority.
Neither a plan report nor this deterministic gate grants execution authority;
local runtime availability and live conformance remain `not_checked`.

## Inherited defects

| Upstream | Delivery | Deterministic coverage (merge provenance) | Live evidence still required |
| --- | --- | --- | --- |
| dk-workflows#244 | #4, #20, #30 | `test_feedback.RejectedSuggestions`, `test_feedback.MixedThreads` (PR #45) | GitHub publication |
| dk-workflows#255 | #4, #21 | `test_dk_pr_fix_responses.BeforeReview` (PR #52) | GitHub publication, live provider |
| dk-workflows#253 | agent-workflow#138, #5, #19 | `test_dk_pr_fix_publication.MergeGating` (PR #50) | GitHub publication |
| dk-workflows#260 | #5, #18 | `test_dk_pr_fix_pending_review.PendingReviews` (PR #49) | GitHub publication |
| dk-workflows#254 | #14, #24, agent-workflow#139, #16 | `test_dk_pr_review.Helpers` (PR #54), `test_skills.IncomingReviewCoordinator` (PR #46) | live provider, user-supplied skill |
| dk-workflows#259 | #6, #22 | `test_dk_pr_fix_provisional.Provisional` (PR #51) | GitHub publication, live provider |
| dk-workflows#239 | #6, #23 | `test_alignment.CurrentAlignmentTest` (PR #53) | live provider |
| dk-workflows#241 | #6, #23, #27 | `test_alignment.CurrentAlignmentTest` (PR #53), `test_alternatives.Boundary` (PR #59) | live provider |
| dk-workflows#240 | #7, #25 | `test_dk_pr_review_findings.BodyAndInline` (PR #56) | GitHub publication |

The matrix names the exact test methods and the full merge commits. The
coverage is deterministic: fail-closed fake GitHub, engine and provider
transports. For example, the 422 body that GitHub returns for dk-workflows#260
is a fixture, not observed conformance.

## Configuration admission

The matrix lists these cases, each with its own tests: a default plan admitted
structurally with no validator session and no skills; structural rejection
before any engine operation; each semantic verdict; clarification and
reconciliation; prohibitions that no prompt, skill, answer or verdict can
waive; permission denial; unsupported capabilities; supplied skills rejected
until supported; selective reuse of acceptance; configuration-write recovery;
no import of dk-workflows settings or state; the bootstrap validator boundary;
and fail-closed unconfigured fixture operations.

## Verified combinations

**None.** No host, provider and engine combination has been verified, and
`verified_combinations` is empty. The following historical status snapshot is
from 2026-12-01. The
[current development pin](packaging.md#current-development-engine-pin) does not
change its recorded evidence or establish a verified combination:

- The plugin pins `engine-version: 0.2.12` and exact merged source
  `63c5cde219c723439f089cf715ec61ca3c0fb1b8`. The `v0.2.12` tag identifies its
  parent. No released artifact or runtime combination is qualified here.
- The plugin toolchain, provider-neutral sessions, relocated packages, portable
  merge guard and supplied-skill admission are present in development source.
  The [delivered source capabilities](#delivered-source-capabilities) also
  include persistent package state, container fixtures, the restricted native
  policy and reusable skill selections. A reproducible development build
  verifies none of these as a supported released combination.
- Required-secret PR helper fixtures can dispatch scripted action-v1 boundaries
  using explicit synthetic bindings from the pinned source (#187). Configuration
  presets also admit synthetic read-only tasks and retain verified controller
  receipts through completed-run recovery (#188). Their fixture-only profile
  establishes neither Python host admission nor actual native-session evidence.
- All 29 installed host entries need consumer integration of native-plan
  admission and bound execution under [#191](https://github.com/dk-code-factory/agent-workflow/issues/191)
  and the dispatcher hook under [#193](https://github.com/dk-code-factory/agent-workflow/issues/193).
  Both upstream contracts and their #226/#227 extensions are in the pin.
  Parameterized leaves now admit, and scoped dispatcher sessions/results/gates
  and pure installed inspection (#237/#239) are available. The bounded
  `dk-config` explanation route is connected; other entry procedures and full
  installed-entry qualification remain pending. A release alone does not supply
  those integrations.
- Agent Workflow [#134](https://github.com/dk-code-factory/agent-workflow/issues/134)
  is closed upstream managed-parity provenance; this suite's exact provider,
  host and live qualification remains pending. Supplied-skill
  fixture APIs are present under [#190](https://github.com/dk-code-factory/agent-workflow/issues/190);
  Codex PR-fix control flow is exercised, while Claude catalog effort and broader
  profiles remain consumer gaps.
  Changed graphs currently rerun siblings because task identity includes the
  global engine fingerprint; retained budgets survive. Default plans load no skill.

A combination becomes verified only through an accepted `live_provider` record
(below) for that exact host, provider and published engine release, bound to
the current plugin closure digest. Hosts and providers are separate
selections: a verified Codex host with one provider says nothing about another
provider or about Claude.

## Setup, manual configuration and recovery boundaries

- **Setup.** The runtime prerequisites, credentials and helper image are in
  [packaging](packaging.md#runtime-prerequisites). The checks never log in,
  refresh tokens, pull images, install an engine or grant write authority.
  Provider authentication and the GitHub token are manual steps. Remote writes
  stay disabled until a scoped permission and an explicit authorization admit
  them.
- **Manual configuration equivalents.** Start with empty configuration and
  state. Nothing is imported from dk-workflows. Restate reviewers, prompts,
  task and finalizer selections, instruction sources and options in a new
  configuration request that passes normal admission. Grant each scoped
  permission again on purpose. See
  [fresh setup and manual equivalents](contracts/v1/README.md#fresh-setup-and-manual-equivalents)
  and the [configuration entries](configuration-skills.md).
- **Recovery boundaries.** Backups, restores and upgrades of this suite's state
  are in [recovery](recovery.md). An unfinished claim resumes only through its
  original engine execution or an explicit continuation. A restore whose
  original admitted helpers are missing is reported `blocked`, and it never
  resumes with replacement resources. An unsettled publication is reconciled
  read-only and never resent. An old dk-workflows run is never resumed here.
  The engine adapter is bound to the backup, bundle and restore commands of
  unreleased Agent Workflow `main`. It is not supported until a released
  engine provides them.

## Live acceptance procedures

Three procedures stay separate from deterministic verification. Each needs its
own explicit authorization, given by the repository owner for that run. The
authorization names the procedure, the hosts and providers, the disposable
target and the permitted effects. A request to implement, test or release does
not authorize them. They are **pending**: none has been authorized or performed,
and this repository contains no record.

Before any procedure runs:

1. A published Agent Workflow release must equal the plugin's `engine-version`.
   Its verified download is the engine, never a build from source or a binary
   found on PATH.
2. Run the deterministic suite, `python3 -B -m cf_workflows.package` and
   `scripts/check_acceptance.py --run` on the exact commit under test.
3. Use a disposable GitHub repository and a fresh state namespace. Grant only
   the scoped permissions the procedure lists.

| Procedure | Scenarios a record must pass |
| --- | --- |
| `user_supplied_skill` | `admitted_by_content_digest`, `loaded_only_into_selected_occurrence`, `engine_observed_invocation`, `declared_children_observed`, `host_installed_skill_never_discovered`, `report_only_claim_rejected`, `default_plan_loads_no_skill` |
| `live_provider` | `engine_managed_native_sessions`, `independent_verification_session`, `same_session_continuation`, `claim_and_result_loss_reconciled`, `capacity_one`, `native_sessions_never_publish`, `semantic_validator_session`, `measured_dollar_cost` |
| `github_publication` | `exact_intent_receipts_per_write_kind`, `lost_response_reconciled_without_resend`, `pending_review_rejection_settles_not_applied`, `outstanding_review_requests_hold_merge`, `body_only_findings_published`, `replies_settled_before_review`, `fork_ci_approval_per_attempt` |

Run `live_provider` once per host and provider pair that is to be listed as
verified.

### Evidence record format

A record is a JSON file committed under `baselines/evidence/` and listed in
the matrix under `live_acceptance.<procedure>.records`. Each listed record must
be accepted. A listed record that is missing or invalid rejects the whole
matrix; it is never ignored. A record path outside the repository (absolute,
with `..`, or a symlink leading out) is never read and counts as missing.

```json
{
  "schema_version": 1,
  "kind": "acceptance_evidence",
  "suite": "cf-workflows",
  "procedure": "live_provider",
  "authorization": {"granted_by": "", "granted_at": "", "reference": "", "scope": ""},
  "plugin": {"version": "", "closure_digest": ""},
  "engine": {"version": "", "release": "https://github.com/dk-code-factory/agent-workflow/releases/tag/v…"},
  "host": {"name": "codex", "version": ""},
  "provider": {"name": "", "model": "", "service_tier": ""},
  "target": {"repository": "", "disposable": true},
  "recorded_at": "",
  "skill": "dk-pr-fix",
  "scenarios": [{"id": "engine_managed_native_sessions", "result": "passed",
                 "evidence_refs": ["session:…", "claim:…"]}],
  "cost": {"complete": true, "usd": 0.0}
}
```

A record is accepted only when:

- the authorization fields are all present;
- the host version, plugin version, target repository and `recorded_at` are
  nonblank strings;
- `plugin.closure_digest` equals the current package closure digest;
- `engine.version` equals the pinned engine version, and `engine.release` is
  that version's Agent Workflow release URL;
- the target is disposable;
- it covers exactly one row (`skill`), so one shared run never verifies every
  row it touched;
- every required scenario passed with distinct evidence references of the form
  `session:`, `claim:`, `receipt:`, `intent:`, `run:`, `gate:` or `usage:`
  followed by the original ID (empty or free-text references reject);
- a `live_provider` record has complete measured dollar cost, a finite
  nonnegative number.

Evidence references point to the engine's original session and claim
references and to GitHub receipts. They are not transcripts. An evidence
reference cited for one row cannot be cited for another row, so a separate
record per row must rest on its own observations. A change to the
plugin closure or the engine pin makes earlier records stale. A
`verified_combinations` entry must match an accepted `live_provider` record. A
row's `native_execution` is `verified` only when such a record is for that
row. A row's `live_acceptance` is `recorded` only when all three procedures have
accepted records for it.

## Release readiness

`python3 -B -m cf_workflows.package` reports `releasable: false`. This legacy
field records runtime qualification, separately from [package publication](release.md).
Its reported blockers include the following. The matrix separately records the
universal host admission and dispatch gaps (#191 and #193); a package check alone
cannot prove either procedure runs.

- the missing engine release; required-secret/native-policy fixture APIs are delivered;
- the non-runnable suite and every listed row without parity;
- the matrix: each live procedure without an accepted record, the absence of
  any verified combination, and the rows without native-execution evidence.

Editing the inventory, the descriptor or the matrix status fields cannot remove
these evidence requirements. A changed status fails the checker unless the
recorded evidence supports it. Removing a delivered source feature from the list
of current fixture gaps does not waive released-engine or live qualification.

Runtime qualification follows Agent Workflow's supported pipeline:

1. `plugin build` creates both host packages from this one project.
2. `plugin check` and `plugin test` run with deterministic fixtures.
3. Release validation checks the artifacts, checksums and compatibility against
   the exact released engine.

No hand-built package, launcher or manifest stands in for any of these steps.
A release advertises only the verified combinations and the rows that the
accepted records list. Numbered package releases publish the reproducibly built
dual-host ZIP with every runtime qualification blocker still reported. They do
not establish a verified combination or change the matrix status.

## What remains

- Consumer integration of the delivered native-plan admission/bound-execution
  API (Agent Workflow #191) and dispatcher hook (Agent Workflow #193), including
  the selected runtime/control and scoped session evidence, plus packaging the
  admission, configuration and specialization runtime for all 29 host entries.
- Consumer qualification of the delivered effect-free installed plan inspection
  API (Agent Workflow #237/#239).
- Each row's native execution through its installed workflow on the exact
  released engine, with independent sessions, retained state, recovery and
  applicable permission boundaries evidenced for that row.
- A published engine release equal to the pin and the shared toolchain's build,
  check, test and release validation from that release. Reproducible packages
  for both hosts are shown only against development source
  ([build check](packaging.md#reproducible-builds-against-unreleased-source)).
- Broader installed PR orchestration beyond the scripted approvers override
  success and recovery paths and the synthetic configuration-policy fixtures.
  Scripted responses do not execute Python helpers, the configuration host
  procedure, containers or native provider sessions.
- For admitted supplied-skill paths, broader per-entry/profile fixture coverage,
  compatible Claude catalog controls and retained-resource recovery evidence. Changed graphs currently
  rerun siblings; scoped attested task identities are needed to preserve unaffected
  siblings without ignoring real runtime changes. Broad write or child profiles rejected by admission remain unsupported.
- All three live procedures, each under its own explicit authorization, plus
  the open parent-criteria accounting in #37 and the other delivery issues.
