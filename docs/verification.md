# Contracts and inventory verification

The three `public-ci-contract`, `public-ci-helper-composition` and
`public-ci-evidence` unit pieces exercise the closed dk-ci adapter without an
engine, each with cap30 and jobs1/no retry. Literal transcripts were signed before
the first helper proof. Real original Git/helpers/Ledger/Registry execute all8
success/configured helpers and64/70 gh reads, or all24 helpers and216 reads over
the unchanged five-cycle failure. Only the low-level gh port is scripted by the
fixed fixture; engine read examples are explicitly SCRIPTED contract evidence.
The incomplete failure completion, empty versus deduplicated Registry, retained
deadlines, per-action artifact/key joins, zero native state and D2 stopped-capture
before witness disposition are checked independently of engine acceptance.

The separate `public-ci-success-codex`, `public-ci-failure-codex`,
`public-ci-configured-exception-codex` and `public-ci-success-claude` component
selectors remain UNRUN and require a later exact-pin runtime proposal. They
retain45 seconds work plus15 cleanup/cap60 and lookup-only reentry. The default
failure owes all five cycles before its incomplete completion; early timeout or
attention is not qualification. The inherited development6770 pin has not been
updated here. The finite P1 image hook verifies original content-only receipts;
it supplies no application runtime qualification. See the
[closed CI contract](../tests/fixtures/public_entry_ci/README.md).

The `ci-grant-image-prerequisite` unit piece checks the default-preserving
`FeedbackBoundary.image_prerequisite()` seam and one fixed P1 content-only
producer. Seven verbatim historical JSON documents (143,107 bytes) retain their
original hashes; they qualify only the seven image files, not application or
runtime behavior. The fixed loader checks private owned evidence, original
producer/ROOT cleanup and source identities, current source equivalence and an
independently pinned seed contract. The old original prepare path fails on the
authentic content-only receipt's absent `passed` field; the same causal method
reaches checked facts through the new seam. Pure refusal cases and a scripted
current-image Config mismatch preserve the remaining parent preparation guards.
No image, controller, engine, provider or runtime probe runs in this piece.
CI/reply overrides and actual runtime qualification remain separate. The raw
producer-info JSON preserves two original trailing-space lines for byte identity;
code-only whitespace validation is recorded separately from that raw evidence.

The two `public-reply-runtime-*` unit groups exercise the original granted reply
helper sequence and a closed responder/audience MODEL protocol. The exact nine
helpers leave one genuine prepared intent and an independent audience claim held,
with no accepted audience, publication effect, receipt or lock. Their literal gh
transcript is frozen from source before proof. The separately selected
`public-entry-reply-codex-granted-audience-held` component retains45s work plus15s
cleanup and inherited D2 ownership. It has not run and refuses until the inherited
6770/current014a pin/bundle/runtime prerequisite receives a separate reviewed
binding. Its finite image hook now checks the original seven P1/ROOT receipts,
producer/source equivalence and content identity through the accepted validator;
the added pure positive/refusal check supplies no runtime qualification.
Default empty-reply terminal/Claude, address, CI and final Main remain separate.
See [the reply fixture](../tests/fixtures/public_entry_reply/README.md).

The `public-read-runtime-codex-terminal` and `public-read-runtime-claude-ingress`
component pieces reuse the owned F03f boundary and the unchanged original public
read graph. The first requires eight actual helper executes, one native
worker/message, genuine accepted report and a readable complete public result,
followed by lookup-only reentry with unchanged execution rows and artifacts.
The second checks the Claude generated package's pending ingress/reentry using
the existing scripted Codex HOLD role; it does not qualify Claude SDK or terminal
completion. Both retain jobs 1, 45 seconds work plus 15 cleanup, cap 60, and the
existing explicit F03f execution prerequisites. The old HOLD/canceled selectors
remain independently selected. `public-read-runtime-contract` checks only the
closed protocol, original helper acceptance and refusal controls without an
engine. These new actual selectors have not run; current engine/pin/bundle/image
and runtime proposals must be bound and approved separately. See
[the closed fixture](../tests/fixtures/public_entry_read/README.md).

The pure installed main-adapter cases in `tests/unit/test_installed_main_adapter.py`
exercise the fixed `dk-pr-fix` run ingress, full prepared inputs, original-root
reservation and uncertain-start lookup, typed declared-result readback, and
backup/restore through a scripted engine port. Four separately selected groups
retain the existing 30-second unit cap. They preserve the feedback-read contract
and distinguish engine result-readiness from application readiness. They execute
no engine, helper, native session, container or provider and establish no full
default-main completion, both-host runtime, live or release qualification.

`tests/unit/test_installed_plans.py` checks prospective-plan evidence scope and state
consistency, exact input digest encoding, local constraints and capture drift.
With `CF_PLAN_ENGINE` set to the recorded pinned CLI,
`tests/unit/test_installed_plans_engine.py` exercises both generated host packages
through their real public dispatcher (two tests, 38 dispatches). The package
build gate requires both tests without skips before retaining output. These
checks establish no main execution, semantic acceptance or live qualification;
see [the installed boundary](installed-dispatch.md#prospective-public-plans).

Run the standard-library-only verifier from this repository with local source
clones that contain the exact pinned objects:

```sh
python3 scripts/check_baselines.py \
  --dk-workflows /path/to/dk-workflows \
  --agent-workflow /path/to/agent-workflow
python3 -B -m cf_workflows.package
python3 -B scripts/check_acceptance.py
python3 -m pip install -r requirements-test.txt  # PyYAML, used by some tests
python3 -m unittest discover -s tests -v
```

If necessary, fetch the exact commits into those source clones separately; the
verifier never fetches, checks out, executes or mutates upstream source. It checks
the exact two host manifests and skill directory sets, all 29 distinct inventory
rows and required fields, entry/direct-reference paths and SHA-256 hashes,
portable source existence, exact copied license bytes and local Markdown file
targets. It does not validate remote URLs, Markdown anchors, transitive runtime
resource closure or semantic correctness of the descriptions. Review the latter
against the pinned entries and [contracts](contracts/v1/README.md).
The regression test verifies that missing or extra host-manifest entries reject
before any source-object reads, instead of silently checking a partial host set.
The checker also verifies the [dk-pr-fix extraction](dk-pr-fix.md). Every file of
the pinned `examples/pr-fix/` must be copied or excluded with a reason. Each copied
file must match its recorded upstream digest. `verbatim` files must be identical,
and the YAML roles must equal the canonical conversion of the pinned TOML.
Each consumed upstream correction must come from a descendant of the pin, match
its recorded digest there, and keep its listed definitions identical to that
commit's.

[dk-pr-fix tests](dk-pr-fix.md#verification) (`tests/unit/test_dk_pr_fix.py`, plus the
ported example tests in `tests/dk_pr_fix/`) use disposable repositories, a fresh
state namespace per test, a fail-closed fake engine transport and a fail-closed
fake GitHub transport. They assert invocation counts and run the installed helpers
from a relocated read-only copy against a separate checkout.
`tests/unit/test_dk_pr_fix_continuation.py` counts native dispatches while it replaces
runs, deletes checkpoints and changes configuration, and checks the
[retained budgets, occurrences and continuation](dk-pr-fix.md#budgets-occurrences-and-continuation).
`tests/unit/test_dk_pr_fix_publication.py` injects response loss before and after the
effect of every supported write kind and counts dispatches, as described in
[exact-intent publication](publication.md#verification).
`tests/unit/test_dk_pr_fix_pending_review.py` ports the dk-workflows#260
[pending-review](publication.md#pending-reviews) scenarios on the same
fail-closed transport and counts review submissions.
`tests/unit/test_dk_pr_fix_pending_review_helpers.py` invokes the production action
entrypoint in separate processes against one SQLite ledger. It interrupts after
the original error, recovers without another submission, and exercises a fresh
preparation and audience for the later attempt. Ambiguous failures and missing
drafts remain uncertain; a later matching review never supplies the rejected
original's receipt. These process fixtures do not qualify engine containers or
live GitHub behavior.

`tests/unit/test_dk_pr_fix_provisional.py` covers
[provisional analysis](provisional.md#verification) under lagging PR metadata,
with native-dispatch and transport-call counts.
[Current alignment](alignment.md#verification) tests (`tests/unit/test_alignment.py`)
cover dk-workflows#239 and #241 with a disposable repository and ledger and a
fake native-session transport whose unscripted dispatches fail. They count
dispatches per stage, so no settled comparison repeats, and check partial
COMMENT eligibility separately from the alignment gate.
`tests/unit/test_dk_pr_fix_alignment.py` drives the
[installed gate](alignment.md#installed-gate) on the incoming-review fixtures. It
counts stage sessions in the retained record, reviewer and verifier dispatches,
and GitHub writes.
[Structural admission](admission.md) tests (`tests/unit/test_admission.py`) use
disposable Git repositories and resource roots plus a fake engine transport. Any
operation other than the configured `capabilities()` query fails without a live
fallback. Every rejection asserts zero capability queries when it comes from a
local structural check and zero skill, session or publication operations in all
cases. [Semantic assessment](semantic.md) tests (`tests/unit/test_semantic.py`) script
every verdict through fake validator sessions and a durable fake gate store that
outlives helper restarts. They cover interrupted clarification, changed and
revised proposals, attempted prohibition waivers, validator attempts to run or
publish, and a default plan with zero validator sessions. Each asserts its
capability, gate and session counts. [Acceptance reuse](acceptance.md) tests
(`tests/unit/test_acceptance.py`) add a disposable SQLite ledger and the real file
store with injected faults. They change each relevant input in turn and assert
which units are assessed and which are reused with their original evidence, and
that unrelated changes and fresh sessions run no session or gate read. They cover
clarified acceptances, lost gate responses, lost write responses, interruption
before and after a write, another writer, compare-and-swap rejection, a
preserved earlier sibling, backup and restore, and refusal of foreign state.
[Feedback obligation](feedback.md) tests (`tests/unit/test_feedback.py`) cover
dk-workflows#244 with a disposable ledger per test and a fake GitHub transport
whose only operation is a counted `capture()`: rejected bot and style
suggestions, mixed threads, questions for other participants, already answered
and optional sources, edited sources, deleted replies and denied permissions.
[Packaging](packaging.md) tests (`tests/unit/test_package.py`,
`tests/unit/test_prerequisites.py`) check the plugin descriptor and declared resource
closure on read-only relocated copies under paths with spaces, and the runtime
prerequisites against disposable clones with a fake host whose unconfigured
commands fail. `python3 -B -m cf_workflows.package` checks the source plugin
root and prints its inventory status; it builds no package.
`python3 scripts/check_package_build.py --agent-workflow /path/to/agent-workflow`
builds the CLI from the pinned, unreleased Agent Workflow commit and the Codex
and Claude packages twice from relocated read-only copies, then compares them
byte for byte and the payload against `closure.json`
([reproducible builds](packaging.md#reproducible-builds-against-unreleased-source)).
It verifies unreleased upstream source, not a supported release; its fake
toolchain cases run in the default suite and the real build only with
`CF_AGENT_WORKFLOW` set. With it set, `PersistentState` in
`tests/unit/test_dk_pr_fix.py` also reads the pinned engine's state binding and
container launch. The suite declares `ledger` at `/cf-workflows-state` and
stages requests under the same workspace/package/resource namespace
([state namespace](dk-pr-fix.md#state-namespace)). Python tests check checkout
isolation, canonical path aliases, invalid state roots and fresh-interpreter
preparation reuse. They do not run a real container mount.
[Response stage](responses.md) tests (`tests/unit/test_dk_pr_fix_responses.py`) cover
dk-workflows#255 with the installed helpers and a fake GitHub transport that
counts captures and writes: replies settled before a failing review and kept on
resume, reply response loss, changed comments, disabled resolution, denied
reply authority and custom or empty plans.
[Incoming review and routing](review.md#verification) tests
(`tests/unit/test_dk_pr_review.py`, `tests/unit/test_routing.py`) drive the installed
helpers in review mode, the router, its `routing.preflight()` admission and the
installed `iter_route` check with fail-closed fake GitHub and engine
transports. They count native dispatches and identity reads, and cover
dk-workflows#254 report-only pass claims. `tests/unit/test_dk_pr_review_profile.py`
admits a code-review-ad pass profile through the review preflight's semantic
assessment and acceptance ledger, counting validator tasks, and runs each pass
as its own occurrence in the installed helpers.
[Finding publication](review.md#finding-publication) tests
(`tests/unit/test_dk_pr_review_findings.py`) cover dk-workflows#240 body-only and
mixed findings with summaries disabled, partial `COMMENT` reviews, unchanged
reruns, uncertain submissions, existing pending drafts and conclusive
rejection through the shared publication journal, counting review writes and
native dispatches on a fail-closed fake GitHub. Their `InstalledRoute` cases
read the installed YAML that the fixture barrier stands in for (the `findings`
job, its selector and gate, the barrier and the per-item publication order);
no engine runs it.
[Supplied-skill](skills.md) tests (`tests/unit/test_skills.py`) build session bindings
from admitted plans and decide coverage from records of fake Codex and Claude
gateways. They cover the Agent Workflow #139 admission profile (SKILL.md
metadata and size, one entry, no symlinks, one constrained Claude child, no
Codex children or arguments, per-runtime profiles), Claude calls without their
successful result, Codex fragments with other bytes or provenance, missing,
duplicate, undeclared, differently controlled and nested children, digest
mismatch, same-named and host skills, report-only claims, resumed and checklist
sessions without the skill, interrupted and failed writers, and occurrence IDs
equal to the installed helper's.
[Configuration entry](configuration-skills.md#verification) tests
(`tests/unit/test_configuration_skills.py`) drive dk-repo-onboard, dk-config and
dk-preferences with a disposable repository, the real configuration store and
ledger, and a fake engine with durable gates and claim-reconciled native sessions.
They count sessions, gates and writes across clarification, lost responses and
concurrent writers. `tests/unit/test_configuration_binding.py` runs the same
procedures through their installed presets over a fake engine port and counts
the installed-workflow runs.
[Decision](decisions.md#verification) tests (`tests/unit/test_decisions.py`) drive
dk-pr-decisions directly and from a dk-pr-fix plan with the same fake engine and
the fail-closed fake GitHub transport. They count sessions, gates and writes across
conflicting and later instructions, changed sources, clarification, unchanged
reuse and uncertain section publication. `tests/unit/test_dk_pr_fix_decisions.py`
drives the same cases through the installed helpers with the fake GitHub
transport and counts claims that would dispatch a session.
[Prose cleanup](prose.md#verification) tests (`tests/unit/test_prose.py`) drive
dk-plain-english and dk-asd-ste100 with a disposable repository, the real
acceptance and prose ledgers, and a fake engine whose claim-reconciled sessions
edit the checkout. They count sessions across rejected edits, lost responses,
interrupted commits and selective source, preference and reference refreshes.
`tests/unit/test_prose_finalizer.py` drives the installed prose finalizer
through the run ledger and the controlled Git helper with scripted session edits.
[Alternatives entry](alternatives.md#verification) tests
(`tests/unit/test_alternatives.py`) drive the four alternatives entries with a
disposable repository and state namespace and a fake engine with durable gates
and claim-reconciled native sessions scripted per stage. They count new sessions
per stage across settled reuse, fresh direct requests, interruptions and
exhausted allowances. `tests/unit/test_dk_pr_fix_alternatives.py` drives the same
procedure through the installed helpers in-process, counting every native
stage dispatch and gate.
[Feedback entry](feedback-skills.md#verification) tests
(`tests/unit/test_feedback_skills.py`) drive dk-pr-feedback-read, -address and -reply
from their preflight inputs through the installed helpers. They use a paginated
fake behind the real gh capture and fail-closed capture and publication fakes,
and count sessions, pages, commits and writes across resume and composed runs.
[Reviewer entry](reviewer-skills.md#verification) tests
(`tests/unit/test_reviewer_skills.py`) drive dk-pr-reviewers-run and dk-code-simplify
through the installed helpers at capacity one and uncapped, and dk-pr-approvers
with a disposable repository, a fake GitHub transport and a fake engine, both as
a library procedure and through the installed `approvers_collect` and
`approvers_check` helper operations. They count native dispatches, sessions and
GitHub reads, and check that each installed entry workflow declares exactly its
preflight inputs.
[Publication entry](publication-skills.md#verification) tests
(`tests/unit/test_publication_skills.py`) drive dk-pr-publish and dk-pr-review-post
directly and from dk-pr-fix and dk-pr-review plans on a fail-closed fake GitHub.
They count review, edit, request and merge writes and native dispatches across
denial, payload drift, pending drafts, body-only findings, approval and lost
effects. They also check that the installed `publish.yml` and `review-post.yml`
routing rejects misrouted actions and preset overrides before any effect.
[Drafting entry](drafting.md#verification) tests (`tests/unit/test_drafting.py`)
drive dk-pr-description, dk-commit-message and dk-issue directly and from
shared plans, with repositories with and without templates. They use the fake
engine and a fail-closed fake GitHub with issue, label and assignee routes. They
count sessions, listings and writes across fabricated claims, unchanged Git
state, metadata validation and uncertain issue creation and PR edits.
`tests/unit/test_dk_pr_fix_drafting.py` drives the installed drafting helpers on a
disposable repository and fail-closed fake GitHub: claims, same-session
corrections, reuse, the publication stage's issue and PR edits with lost
responses, entry presets and the installed preflight.
[CI entry](ci-skills.md#verification) tests (`tests/unit/test_ci_skills.py`) cover
dk-ci deadlines and the pending-only extension across direct, composed and
resumed observations, issue-backed flake matches and mismatches per exact
attempt, dk-ci-approve fork approvals with denied, uncertain and lost effects,
and dk-ci-flakes discovery, plus the installed entries' routing and the
installed flake helpers. `tests/unit/test_ci_recovery.py` drives the installed CI
failure diagnosis and reruns: handoffs, same-session corrections, the
`ci_rerun` listing, stale diagnoses, lost responses, the per-head allowance and
a user retry. They use the real ledger and fail-closed fake GitHub and engine
transports, and count reads, writes and sessions.
[Splitting entry](splitting.md#verification) tests (`tests/unit/test_splitting.py`)
drive dk-commit-split and dk-pr-split directly and from dk-pr-fix plans on
disposable histories with mixed authors, a moved target, unrelated dirty files
and a bare remote. They count sessions, ref updates, pushes and writes across
tree-preserving reorders, collisions, interrupted local work and partial
publication failure.
`tests/unit/test_dk_pr_fix_splitting.py` drives the installed splitting helpers the
same way: claims, same-session corrections, reuse, the build, per-commit
validation and apply of `workflows/splitting.yml` with a failing command and an
interrupted apply, the publication stage's rewrite, split pushes, draft PRs and
source push with a lost response, entry presets and the installed preflight.
[Recovery](recovery.md#verification) tests (`tests/unit/test_recovery.py`) back up,
lose and restore the whole suite state home with a fake engine adapter and fake
Codex and Claude host adapters. They cover concurrent writers between snapshots,
killed writers, tampered and foreign backups, plugin replacement and deletion,
interrupted upgrades and each entry store's recovery path, and count native
dispatches and sessions. They keep fixture proxies apart from reported cost.
These tests do not certify any engine, provider or host. Future runtime
issues must use disposable repositories and explicit fake
GitHub/provider/native-host/configuration-agent transports. Unknown fixture
operations must fail without falling back to network/model execution. Assert
invocation counts for changed-input selective reuse, capacity-one execution,
claim/result loss, interruptions, concurrent writers, uncertain publication and
exhausted budgets. Keep original outputs/claims/effects and absolute deadlines.

The [inventory](inventory.md) is a list of obligations. The
[acceptance matrix](qualification.md) traces each row to its own direct,
composed and recovery or permission-denial scenarios. It also maps the nine
inherited defects, with merge provenance, and the configuration-admission
cases:

```sh
python3 -B scripts/check_acceptance.py --run
```

The checker rejects missing rows, aliases, aggregate or dangling test
references and statuses that the evidence does not support. With `--run` it
runs each referenced test on its own. Its own tests are in
`tests/unit/test_qualification.py`. Deterministic coverage does not establish
supported-host capability. Real native-host adherence, live providers, GitHub
publication conformance and release certification stay separate and pending
until explicitly authorized and verified. The
[live acceptance procedures](qualification.md#live-acceptance-procedures)
define them and their evidence records.

The source-enabled package check also runs the supplied-skill engine test in
`tests/unit/test_skill_installation.py` with `CF_SKILL_ENGINE` bound to that exact CLI.
It adds five scripted cases only to a disposable copy of a real specialization:
one Codex selected-occurrence/sibling success with completed reopen/resume, three
skill-evidence rejections, and Claude catalog-effort rejection before dispatch.
The original specialization remains byte-identical and verifies. The public
report exposes durable skill summaries, not raw child/tool/usage records; no
provider, helper implementation or generated host launcher executes.

The source-enabled package gate also runs four internal assessment cases from
`tests/unit/test_assessment_engine.py`, through disposable descriptor bindings of the
unchanged static validation/clarification graphs. Its copy retains all 41 shipped
cases; the source package gains no fixture-only skills. Schema/receipt failure,
one-invocation native recovery and stale/current gate answers across reopen are
checked. The gate must pass before build output is retained. Run it directly
with `CF_ASSESS_ENGINE=/path/to/pinned/agent-workflow python3 -B -m unittest discover
-s tests -p test_assessment_engine.py`. It proves internal graph control flow;
independent assessment API, installed host entry, per-role admission and live
provider evidence remain pending.

The same package check requires four internal configuration scenarios from
`tests/unit/test_configuration_engine.py`. Run them directly with
`CF_CONFIG_ENGINE=/path/to/pinned/agent-workflow python3 -B -m unittest
tests.test_configuration_engine`. Temporary descriptor bindings expose the
unchanged static mode leaves without editing public workflow presets or the
source descriptor. Host-binding inputs and original controller receipt identities
are checked after completed-run reopen/resume. No fixture-only skill is shipped;
production policy never accepts the synthetic fixture profile. Public inspection,
host dispatch and native/live qualification remain separate pending evidence.

The fourth source-enabled package gate adds four incoming-review supplied-skill
cases from `tests/unit/test_review_skill_installation.py`. Run it directly with
`CF_REVIEW_SKILL_ENGINE=/path/to/pinned/agent-workflow python3 -B -m unittest
tests.test_review_skill_installation`. A real incoming-review preflight selects
the specialized `review.yml` graph. Scripted boundaries exercise review mode,
two independent reviewers, a separate verifier, selected-only skill evidence,
completed reopen/resume and missing/foreign/wrong-digest evidence rejection.
Recovery checks session cardinality, remaining budgets, dispatch count and the
selected skill identity; ordinary-reviewer/verifier retained identity mappings
remain unverified. No fix claim or publication operation is dispatched. This
gate must pass before output retention and adds no fixture-only skill to the package. Helpers and
providers remain fake; installed dispatch and native/live qualification remain
pending.

The fifth source-enabled package gate requires eleven read-only
captured-plan inspections in `tests/unit/test_plan_admission_engine.py`. Run directly with
`CF_PLAN_ENGINE=/path/to/recorded/pinned/agent-workflow python3 -B -m unittest
tests.test_plan_admission_engine`. The recorded build must carry the exact
reviewed source commit and upstream source fingerprint. A literal native plan
admits with the exact read-only tool intersection and no runtime or execution
authority. The unchanged assessment/configuration expressions admit with
classified inputs. Effective overrides, invalid fractional turns and bound
pending runtime controls retain their distinct admission outcomes.
The request, workspace, home and state remain untouched. This is source contract
qualification, not provider execution, installed admission or a released engine.

The sixth source-enabled package gate runs four tests in
`tests/unit/test_installed_dispatch_engine.py`: supported and rejected configuration
inspection, duplicate-key rejection and valid JSON neighbors through the
generated public route for each host, plus custom inspection through both
envelopes on both hosts: 18 dispatches in total. It uses staged canonical Python and captured bootstrap data, exact
generated host manifests, relocated packages and the real pure engine operation.
Workspace/package snapshots, isolated imports, executable sentinels and a
rejecting loopback gateway check that no controller/provider/helper effects
occur. The final output remains unavailable unless this gate passes. The
[installed route](installed-dispatch.md) documents the separate fake-port
asynchronous/reconciliation evidence and remaining runtime qualification.

The eighth source-enabled package gate runs
`tests/unit/test_installed_session_engine.py`. Run it directly with
`CF_PLAN_ENGINE=/path/to/recorded/pinned/agent-workflow python3 -B -m unittest
tests.test_installed_session_engine`. Node must be available. The bridge uses only Node standard modules,
synthetic authentication and a fixed explanation result; no SDK is installed
or loaded. Both generated host packages use the actual public dispatch route,
production controller and retained session/result implementation. The fixture
checks completion, unchanged re-entry and a stopped/joined controller followed
by restart, retaining one original run and one scripted provider turn per host.
Installed file bytes and modes stay unchanged; suite recovery state is external
to the checkout. Public commands and polling have local deadlines, and owned
controllers are stopped and joined on failure. A separate regression kills the
tracked controller, lets the public CLI start a detached replacement, and checks
workspace cleanup after an assertion failure. Cleanup waits for the controller
address to disappear after supervised work has stopped. This gate must pass without
skips before output retention. The eighth gate runs its two test methods in
separate subprocesses, each with a 480-second outer bound around its own
300-second local deadline and controller cleanups. The two-host method registers
at most four controller cleanups; each has at most 35 seconds of bounded stop,
wait and fallback work. Its 300 + 4 × 35 = 440-second bound fits within 480
seconds. The replacement-cleanup method registers at most two such cleanups. Lost acknowledgements remain covered by the
separate fake-port tests; this fixture establishes no live-provider, real SDK
adherence or released-engine qualification.

The installed semantic gate additionally executes the recorded engine against
generated host packages with a local Node standard-library protocol fixture.
Three separately bounded methods cover accepted input and fresh enclosing-request
acceptance reuse after restart, rejection without a target turn, and a durable
question reopened after controller restart and answered through the real CLI followed by exact revised-proposal
assessment. The mandatory build gate rejects skips. Pure custom inspection is
checked through both installed envelopes on both hosts with zero controller,
provider, acceptance-ledger or configuration effects. These are deterministic
control-flow/recovery cases; all 29 acceptance statuses and live/native/provider/
GitHub-publication qualification remain unchanged.

Installed request-guard regressions retain pending validator and question runs
while trying default inputs, a previously accepted proposal, another phase and
another envelope under the same enclosing ID. The actual engine must return the
scope blocker with the original run set and provider/target counts unchanged;
the unchanged original still completes or accepts its recorded gate answer.
Focused transient-gate tests keep known verdict paths, validator references,
revised proposals and earlier answers before a gate materializes. Hostile SQLite
fixtures remove each v1 type/constraint while keeping populated rows valid and
assert rejection before mutation. Per-entry fixtures pin actual task presets,
fix/review request projections and representative specialized option provenance.


Installed saved changes are covered by
`tests.test_installed_configuration_engine.InstalledConfigurationEngine`.
The required package check runs all eight named cases independently: both hosts,
both PR/repository-only targets, and saved-write/restart plus question/answer.
Each fresh case retains its 300-second local deadline and a separate finite
480-second outer process bound; a failure, timeout, missing case or skip fails
the gate. The package check runs once directly in CI and again through the
source-enabled package test, so the engine job executes sixteen fresh saved-change
cases. Ordinary source-free tests skip this class explicitly; they do not supply
this evidence. Cross-request acceptance coupling and partial siblings are checked
separately with real SQLite/CAS stores and scripted engine transports.

The engine CI job retains both package-check invocations and every earlier
gate. Its subprocess counts are:

| Required subprocess group | Per package check | Per engine CI job | Outer limit per subprocess |
| --- | ---: | ---: | ---: |
| Saved-configuration cases | 8 | 16 | 480 seconds |
| Earlier supplied-skill, assessment, configuration, review, plan, pure-entry and prospective-plan gates | 7 | 14 | 180 seconds |
| Installed explanation-session cases | 2 | 4 | 480 seconds |
| Installed semantic cases | 3 | 6 | 480 seconds |

CLI builds, package checks, reproducibility fixtures and the source-enabled unit
tests add work outside those rows. A local eight-case saved-configuration run
took 1,104.6 seconds; repeating that work alone takes about 36.8 minutes. The
engine job therefore has a finite 90-minute overall limit. This overall limit
can stop a job before every subprocess reaches its individual maximum; it does
not increase a fixture deadline. The timing calibrates the job budget and does
not replace validation against the final source revision.


## Preserved complete default-main fixture

The restored full-main fixture comes from committed8539f223 source. Its custom
source-bound Go controller executes current real Python action helpers in fresh
processes through the engine's deterministic execution boundary. Both generated
Codex and Claude package targets use the same synthetic Codex app-server and
exhaustive local GitHub responses. This does not qualify containers, stock
Claude, live providers or release behavior.

The unchanged scenario requires57 distinct helper executes,11 native turns and
accepted agents, original discovery isolation, independent review/verification,
full default controls, actual complete AND ready, original-root public reentry
and completed-controller restart with no replay. Typed declared-result readback
must agree with the independently accepted completion artifact's four public
booleans and the declared nullable `repository_drafting` output. Ordinary main
requires that proof to be null and excludes it from the public response. The
fast report-acceptance preflight checks the shipped YAML declarations against
the fixture projection before either full root starts, so a changed output
contract fails without waiting for a complete workflow.
Default assignment remains legacy; strict initial read-only components cannot
substitute for the complete publication/CI graph or supply routing authority.

Before invoking the CLI or spawning a controller, the fixture requires
`CF_MAIN_CONTROLLER_RECEIPT_SHA256` to match the complete raw controller JSON
sidecar. The package gate supplies the SHA256 of the receipt freshly produced by
its trusted controller build. A separately authorized direct invocation must
independently pin that exact reviewed build receipt SHA256, alongside the CLI
and controller paths. Computing a replacement pin from an untrusted sidecar is
not validation. The full receipt binding covers compiler settings/tool hashes,
flags and environment hash; the core source/CLI/binary identity checks remain.
These checks bind the trusted producer's provenance, without independently
proving that a compiler with merely well-formed metadata was trustworthy.

The Decisions and prose fixtures keep their initial public dispatch and final
public completion read. Between them, they observe the retained original root
through `/dispatcher/wait-workflow-status` on the private controller socket.
Each wait carries the same captured scope and absolute component end. Quiet
socket reads are canceled after at most 20 seconds, below the controller's
30-second response-write bound; another wait retains the original end. A timed
out read supplies no status. Public reentry, publication and backup/restore
assertions still run through their existing paths.

Each ordinary CI unit shard first runs `Fast fixture contracts`: the report
acceptance/output-declaration check and the current repository source controls,
under a one-minute step limit. Stale output expectations and source records fail
before catalog planning and the full shard. These same pieces remain in the
complete unit suite; this early check does not replace their coverage receipts
or select a reduced suite. It requires no engine build or provider access.

The 25 qualification matrix, admission, defect and evidence-validation unit
checks share one 30-second catalog piece. Their existing read-only test-source
index cache is then reused within that worker instead of rebuilt by five
workers. Every original selector remains explicit. The fresh-index cache test,
engine-blocker checks and per-test outcome checks keep their separate pieces;
engine and full-workflow tests keep their existing isolation and limits.

Unit CI also selects the piece runner's `--fail-fast` option. After a failed,
skipped, timed-out or unlaunchable piece, the runner stops launching more pieces
and lets active pieces finish within their existing bounds and cleanup rules.
The partial report remains failed and cannot satisfy complete-coverage checks.
Successful runs still require every planned test. The selected failure policy
is bound into the receipt configuration; local runs keep collecting results by
default when the option is omitted.

Pure report, observation, cleanup and package-gate contracts are separate catalog
pieces. The exact Codex and Claude full-main selectors each retain3780-second
outer bounds,3600-second root work and5-second polling; those catalog selectors
are diagnostic seams. Final qualification requires the ordinary package script
running both hosts, then the separately authorized source-enabled
package test plus validator/recovery/dk-pr-fix modules using genuinely fresh
packages and roots. An earlier lane failure stops the gate. The existing5400s
package-catalog aggregate cap stays unchanged; hitting it is a failure.

On a machine with capacity for two independent controllers, set
`CF_MAIN_HOST_JOBS=2` for the package script or source-enabled package test to run
Codex and Claude in separate processes at the same time. The default is `1`,
which retains sequential fail-fast execution for small runners. Only immutable
CLI/controller artifacts are shared; both hosts still create fresh installed
packages, workspaces and roots. The fast report preflight and controller build
finish before either host starts. Each host keeps its own original deadline,
restart checks, exact test count and no-skip requirement. A parallel failure
joins the other bounded worker so its controller cleanup can finish, then fails
the gate; output is retained only after both pass. The returned
`installed_main_host_jobs` records the selected concurrency. This overlaps host
execution without changing the independent source-enabled repeat or increasing
any test or aggregate time limit.

This restoration is prepared against a signed main-adapter candidate. Its pure
evidence does not qualify the final merged main or authorize a controller build
or either complete gate. Exact accepted source/pins, build receipts and ROOT
ordinary-then-repeat approval remain required. No historical checkpoint replay,
claim synthesis, reduced graph, raised cap or full-main success is implied.

The public address fixture has separate `public-address-fixture-contract`, `public-address-helper-contract`,
`public-address-capture-contract` and `public-address-default-hook` unit pieces. They exercise the original
three-task no-change helper composition and bounded reconciliation evidence capture with scripted command/model
ports; they do not qualify an engine. `public-address-terminal-codex` and `public-address-ingress-claude` are
separate opt-in component selectors (45s work +15s cleanup, cap60, jobs1, no retry). Neither has run. Codex
requires the genuine original16-helper/three-native terminal result and lookup; Claude requires its own generated
address target's pending HOLD ingress/lookup, without application completion or Claude SDK claims. Original read
HOLD cases, workflows, roles and production guards remain unchanged. Current pin integration and a reviewed
exact runtime proposal are required before execution. Ordinary task_status null diagnostic outputs are resolved
nonblocking; no extra production output gate is introduced.
