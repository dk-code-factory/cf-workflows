# Issue and PR alternatives

Execution now uses the installed workflows. Library-only runners and their
private stores are removed; see [Python runtime](python-runtime.md) for the
current execution boundary and breaking changes. Historical library examples
below describe the previous implementation.

`cf-workflows:dk-issue-alternatives`, `cf-workflows:dk-pr-alternatives`, the
`cf-workflows:dk-alternatives-review` compatibility entry and the manual
`cf-workflows:dk-pr-review-alternatives` entry are thin entries over the shared
workflow (#27). [`cf_workflows/entries.py`](../cf_workflows/entries.py) defines
their presets and [`cf_workflows/alternatives.py`](../cf_workflows/alternatives.py)
holds their adapter procedures. The stages, settled analysis, current alignment
and allowances are the ones of [current alignment](alignment.md). The
[installed workflow](#installed-workflow) runs the same procedure through
`workflows/alternatives.yml`; it has never run through a released engine (see
[What remains](#what-remains)).

## Entries

Each entry is a preset selection for the shared plan (one bundled adapter task,
explicitly empty `finalizers` and `reviewers`), the adapter procedure that task
runs and the entry's original role prompt and options.

| Entry | Adapter | Scope | Original options | Runs |
| --- | --- | --- | --- | --- |
| `dk-issue-alternatives` | `issue-alternatives` | Whole problem | `assessment_prompt`, `evaluation_prompt`, `scoring`, `selection` | Assessment to interactions |
| `dk-pr-alternatives` | `pr-alternatives` | Branch | The same, configured independently | Assessment to interactions |
| `dk-pr-review-alternatives` | `pr-alternatives` (delegate `dk-pr-alternatives`) | Branch | None; the delegate's options are passed separately | A fresh requested review, current alignment and verification |
| `dk-alternatives-review` | The routed delegate's | Routed | None; the delegate's options are passed separately | The delegate, under this entry's identity |

The role prompts and the seven stage prompts are the baseline texts, byte for
byte. The role prompt digests match [the inventory](../baselines/inventory.json).
The adapters have the `alternatives` kind, are read-only and run the admitted
`leaf` role; verification runs the admitted `verifier` role. A default run has no
custom input, so it runs no validator session and loads no skill. A non-default
prompt option (`assessment_prompt`, `evaluation_prompt`, `scoring` prompts and
`selection.prompt`) becomes an invocation prompt for the adapter and passes the
shared [semantic assessment](semantic.md). Tasks, finalizers, reviewers,
permissions, skills, unknown options and request authorizations reject before
the engine is contacted.

A single generic task would conceal the staged procedure, so the installed
workflows never run an alternatives adapter as one. They run it through its
staged procedure ([installed workflow](#installed-workflow)).

## Saved options

The options of `dk-issue-alternatives` and `dk-pr-alternatives` can be saved per
configuration scope, under the scope's `entries` object:

```json
{"id": "repo", "selector": {"kind": "repository", "id": "github.com/owner/repo"},
 "options": {}, "permissions": {}, "prompts": [], "skills": [], "preferences": [],
 "entries": {"dk-pr-alternatives": {"selection": {"mode": "automatic"}}}}
```

`run(..., configuration=document)` applies the matching scopes in the shared
precedence (personal, repository, upstream, PR), then the invocation options.
Nested options merge key by key, so a PR scope can change `min_score_gap` and
keep the repository's `mode`. Each option keeps the source of the last layer
that set it, and `sources` names the layer of each part when several did. Two
scopes at the same precedence that set different values reject, as they do for
workflow options. Every scope is checked in full, including scopes that do not
apply. Only these two entries take saved options; any other name under
`entries`, an unknown option or an invalid value rejects before the engine is
contacted. The compatibility and manual entries apply their delegate's saved
options, the same way they pass its invocation options. A non-default saved
prompt option is custom input like an invoked one and passes the shared
semantic assessment. `dk-config` saves them with `set_entry_option` and
`unset_entry_option`, and its `view()` shows them
([configuration skills](configuration-skills.md#saved-changes)).

## Stages

Every stage is one engine-managed native session with an exact typed assignment:
the stage prompt, the pinned target and head, the requirements, the original
instructions, `skills: []`, read-only tools and the files of the pinned head that
it may read. The engine observation must show the claim, role, digest and agent,
no loaded skill and only reads of those files. The helper then checks the output
before the [alignment ledger](alignment.md#ledger) accepts it. Evidence must cite
a requirement source or a file of the pinned head, optionally with a line range.
Past 4096 files, the changed paths and the guidance files stay readable first.

A rejected output or observation closes its attempt: the result never becomes
current, the reservation stays consumed, and the next call starts a new attempt.
An issue-only run keeps no record of a rejection, so it retries in the same call,
up to three attempts per stage; later calls replay those claims without a new
session. A lost transport response keeps the claim open, so the next call
resumes it and the engine returns the original result.

| Stage | Checks |
| --- | --- |
| `assessment` | Purpose, scope, work type, mandatory constraints and rubrics: positive integer weights totaling 100, 0/50/100 anchors per criterion, no change-volume criteria in a feature rubric |
| `inventory` | Decisions with origin, scope, an assessment rubric, `questionable` and evidence. The branch scope covers `introduced` and `inherited` decisions, and an introduced or materially changed decision cites a changed path. The whole-problem scope has `whole_problem` decisions that cite the requirements |
| `comparison` | The decision's rubric, the pinned target revision and complete solution fields. The branch scope retains the current implementation (`pr`) and includes `smallest`. The whole-problem scope includes `smallest` and `alternative`, and a `pr` candidate only when a PR exists |
| `selection` | The selection policy below, against helper totals |
| `interactions` | `compatible`; required changes when incompatible |
| `alignment`, `verification` | The [alignment contract](alignment.md#gate); verification in a different session |

The helper computes each option's total as `sum(weight × rating) / 100` under the
persisted rubric and rejects a stated total that differs.

## Scope

- **Whole problem** (`dk-issue-alternatives`). The analysis starts from issue
  requirements. Without a PR it targets a repository and a pinned target commit.
  It persists nothing: the stages run on a temporary ledger that is removed
  afterwards, and no PR identity is invented. Engine claims alone make a repeated
  or interrupted call reusable. With a PR, the PR is an optional candidate and
  the analysis is kept in its own record (`.whole-problem.alignment.sqlite`).
- **Branch** (`dk-pr-alternatives`). The inventory covers the whole branch: the
  session may read every file of the pinned head, and it receives the paths that
  the branch changed. Only questionable decisions are compared.

With a PR, each scope's record is keyed by the PR, not by the logical run. The
analysis is therefore settled once per PR across the fix, review and manual
routes, sessions, heads and guidance versions.

The two records of a PR share one assessment. When a record has no assessment
and no open assessment claim, it adopts the other record's own settled
assessment instead of running a session. The origin must be bound to this run's
assessment inputs: the same requirements, original instructions, guidance,
prompts, `assessment_prompt`, `scoring` and `evaluation_prompt` (its binding
equals this record's). The adopted result must also pass this run's assessment
checks, for example cite files of its pinned head. Otherwise the scope runs its
own; for example, saved per-entry options that give the two scopes different
scoring profiles keep their assessments separate. Adoption reserves no allowance.
The adopted attempt's reference names its origin
(`assessment@shared:<scope>:<operation>`), and from then on it is this record's
settled assessment. An issue-only run has no PR identity and shares nothing.

## Reconciled decisions

`decisions` takes the sourced reconciliation handoff of
[`cf-workflows:dk-pr-decisions`](decisions.md) (`decisions.handoff(report)`):
settled commitments, user exceptions, unresolved contradictions, blocking
questions and `dependent_work`. It is checked before the engine is contacted:
decision IDs are distinct, every decision keeps its sources, and `dependent_work`
is `blocked` exactly while contradictions or blocking questions remain.

- The inventory and current alignment receive the handoff in their assignment
  context, and each commitment or exception is citable as `decision:<id>`. An
  inventory that cites any other `decision:` reference rejects. A whole-problem
  decision must still cite an issue requirement; a reconciled decision does not
  count as one. Requirement sources cannot use the `git:` or `decision:` prefixes.
- The handoff binds the inventory and current alignment. The inventory is
  settled like the rest of the analysis, so a new reconciliation refreshes only
  current alignment. Commitments that a later reconciliation adds never reach the
  settled inventory; only current alignment sees them.
- On the fix route, an unresolved reconciliation blocks dependent
  implementation, not the analysis. The result is `decisions_blocked` with the
  unresolved contradictions and questions and no `handoff`. A resolved handoff
  then releases it with only an alignment session.
- The result names the consumed reconciliation (`decisions`, its `result_ref`).

## Selection

`selection.mode` defaults to `semi-manual`.

| Mode | Behavior |
| --- | --- |
| `automatic` | The session may pick a winner that passes the checks. Otherwise the choice stays pending. Nothing asks the user, and a repeated call starts no session |
| `manual` | An automatic pick never settles the choice. A pending choice opens one engine input gate with the evaluated options |
| `semi-manual` | Like `automatic`, but a pending choice opens the gate |

An automatic pick that fails the checks is recorded with no choice, keeping the
session's original output and the reason, so no later session settles it by
repetition.

An automatic pick must be feasible and confident, have no material doubts, and
lead every other feasible option strictly, by at least `min_score_gap` (a tie
never qualifies). A sole feasible option substantiates every rejection.
`enabled: false` disables automatic picks.
Every settled choice explains why each other option was rejected. A manual
choice must cite the recorded gate answer and match it, and once a gate is
answered only a manual choice settles the selection. Gates are found by their
own identity (the comparison, request and question round), so issue-only runs
without a record find them too. A waiting gate returns `waiting` with no new
session or gate. An answer that names no evaluated feasible option is never
dispatched (an answer must be text); the next round asks again and lists the
rejected answers. A valid
answer refreshes only that selection.
A choice grants no edit or publication permission.

## Settled analysis and fresh comparison

The procedures reuse a settled stage whose consumed results are unchanged,
whatever its own inputs have become. Changed requirements, guidance,
instructions, options or heads do not repeat it. When a settled stage's consumed
results have changed (for example after an interrupted manual refresh), an
automatic route returns `authorization_required` with the
`cf-workflows:dk-pr-review-alternatives` skill and starts no session.

`manual_review` is the only route to a fresh comparison. It needs the retained
direct user request (`id`, `source`, `instruction`, `skill`, `origin: user`).
Its `instruction` must be the invocation's exact instruction. A downstream call,
an agent origin, another skill or extra fields reject. The request binds the
inventory, comparisons, selections and interactions, so each runs once under
that request. The shared assessment is reused. Replaying the request repeats
nothing, and an interrupted request resumes its open claim and reuses completed
siblings. A new request never renews the retained `architecture` allowance; only
`grant()` adds capacity. The entry then runs current alignment and independent
verification, returns the [gate](alignment.md#gate) outcome and stops. It never
claims ordinary review or readiness.

Current alignment binds the head, the requirements, the instructions, the
guidance and new evidence. A later head or new evidence refreshes alignment (and
verification of a mismatch) without any architectural session. The architectural
allowance is kept per PR, because that analysis is settled per PR. Alignment and
verification keep their allowance per logical run, as in [alignment](alignment.md):
a new logical run of the same PR gets its own alignment count.

An automatic route never supersedes an open attempt of an interrupted direct
request. It returns `authorization_required`, and the request resumes its claim.

## Composition

`run(..., caller=...)` composes an entry into a coordinator's route. No caller
authorizes a fresh comparison.

- `cf-workflows:dk-pr-fix` composes `dk-issue-alternatives` on its PR. After the
  analysis it runs current alignment and returns a `handoff`: the settled
  choices, the alignment and its required changes, which authorized
  implementation tasks apply and test. A retained approach needs no edit.
- `cf-workflows:dk-pr-review` composes `dk-pr-alternatives`. After the analysis
  it runs current alignment, independent verification of a mismatch and the
  alignment gate.

A coordinator composes only its own scope.

## Compatibility entry

`compatibility(route=...)` runs `dk-issue-alternatives` (`whole-problem`) or
`dk-pr-alternatives` (`branch`). The route is explicit, never inferred from the
ask. Every assignment and the result keep this entry's identity, the delegate's
skill and role prompt, the exact original instruction and both role prompt
digests. On a PR the entry reuses the same settled analysis as its delegate, and
it cannot authorize a fresh comparison. A retained dk-workflows assignment
(`legacy`) returns `unsupported` with no session: no earlier state is imported,
and a new comparison never stands in for its original result. A missing or
unknown route rejects before the engine is contacted.

## Installed workflow

The stage checks, totals, selection policy and the walk over the stages live in
the installed helpers as
[`prfix/alternatives.py`](../cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/alternatives.py),
and the writing ledger in
[`prfix/alignment.py`](../cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/alignment.py).
Both use only the standard library. The installed workflow owns the stage walk.
`cf_workflows/alternatives.py` supplies entry options;
`cf_workflows/alignment.py` loads the shared records in memory.

**Stage loop.** A plan's alternatives occurrence gets its own stage kind,
`alternatives`. `stage.yml` runs it through
[`alternatives.yml`](../cf_workflows/workflows/dk-pr-fix/workflows/alternatives.yml),
which repeats
[`alternatives-stage.yml`](../cf_workflows/workflows/dk-pr-fix/workflows/alternatives-stage.yml)
until the procedure settles:

1. `alternatives_next` walks the record at the current snapshot. It returns the
   next stage assignment (the same typed assignment as above, with the stage
   prompt), an input gate for a selection, or the settled outcome.
2. For a stage, one `agent/run` step starts a native session with the `leaf`
   definition, or `verifier` for verification. Its report is
   `{stage, result}`, where `result` is the stage output as one JSON-encoded
   object.
3. `alternatives_accept` checks that result against the open claim and records
   it. The session's identity is the engine's agent reference, so verification
   runs in a different session from the alignment it checks. A rejected result,
   a report for another stage or a session that ended without a result closes
   the attempt. Its reservation stays consumed, and this run's procedure stops;
   the next run starts a new attempt.
4. For a selection, one `input/wait` step asks the user, with the gate request
   as its evidence identity. `alternatives_answer` records the answer once in
   the record's `answers` table, and only for the question the procedure is
   asking. The next walk uses it as the selection's user source. An answer that
   names no feasible option is never dispatched; the next round asks again.

`alternatives_status` then completes the occurrence with a helper record and no
further session, or fails the stage if the procedure did not settle (for
example `choice_pending`, `authorization_required` or `exhausted`). The
occurrence's coverage binds the record's settled stages, the analyzed head and
the consumed decisions handoff, so a later head walks the procedure again:
settled analysis is reused and only current alignment refreshes. The generic
task path (`claim`) refuses an alternatives occurrence.

**Entries.** The plugin descriptor lists the four entries. Each is a preset over
`main.yml`: one alternatives occurrence, no finalizers, no reviewers, no
permission input and no authorization. They run in review mode, because they
read a PR without maintaining it, with no reviewer stage.

| Entry | Workflow | Adapter | Runs to |
| --- | --- | --- | --- |
| `dk-issue-alternatives` | `issue-alternatives.yml` | `issue-alternatives` | Interactions |
| `dk-pr-alternatives` | `pr-alternatives.yml` | `pr-alternatives` | Interactions |
| `dk-alternatives-review` | `alternatives-review.yml` | The route's delegate adapter | Interactions |
| `dk-pr-review-alternatives` | `pr-review-alternatives.yml` | `pr-alternatives` | The alignment gate |

`settings.alternatives` carries `requirements` (required for the whole-problem
scope), `options` and, for the compatibility entry only, `route`. Its adapter
must be the route's delegate adapter. The installed workflow runs the baseline
prompts only: a custom prompt option needs the shared semantic validator, so it
rejects, as `dk-pr-decisions` does. A retained `legacy` assignment rejects
before any session. The manual entry's staged request is its direct user
request: its identity is the request's digest, and its instruction is the
request's exact instruction. Replaying the same staged request repeats nothing.

**Composition.** `dk-pr-fix` may select `issue-alternatives` and `dk-pr-review`
may select `pr-alternatives`, each once and alone in its stage; preflight
rejects the other scope. A composed `dk-pr-fix` run walks through current
alignment and hands its fix occurrences the report (`assignment.alternatives`:
settled choices, alignment and required changes). Their fingerprints bind that
report, but only while its coverage is current, and a writer does not start
before the procedure settled. When the run also selects `reconcile-decisions`,
that stage must come first: the inventory consumes the reconciled decisions, and
preflight rejects the reverse order. A composed
`dk-pr-review` run walks through verification and the gate, and the installed
[alignment gate](alignment.md#installed-gate) then reads the same record.

**Decision source.** Advised and selected alternatives are a
[decision source kind](decisions.md#sources), `alternatives`, in the library and
the installed helper. `selections(state, pr)` reads both scopes' records,
read-only: for each current comparison, its recommended options and, once
chosen, the selected option and its approach. Each becomes one private source,
`alternatives:<scope>:<decision>`, with `advisory` authority. It follows the
discussion and the request and comes before recorded answers. A settled decision
cannot rest on it alone, and only a later user source resolves a contradiction
with it. A new or refreshed choice changes the installed reconciliation's
binding, so `dk-pr-decisions` reconciles again. The one exception is the record
of an alternatives occurrence composed in the same plan: its inventory consumes
that reconciliation and its choices were made against it, so they are not a
source of it (`alternatives_consumer`). Otherwise each binding would make the
other stale, and the run would reconcile, align and fix again in the next
cycle; both now settle in the cycle where the analysis first settles.

## Verification

[`tests/unit/test_alternatives.py`](../tests/unit/test_alternatives.py) uses a disposable
Git repository with real target, head and later-head commits, a disposable state
namespace and a fail-closed fake engine. The engine has durable gates and native
sessions scripted per stage, and it reconciles a known claim to its original
result. Any unscripted session or unconfigured operation fails. Each case
asserts its transport call counts or new sessions per stage.

- **Saved options.** Saved entry options layered by precedence with per-part
  provenance and invocation overrides; a saved automatic mode that never asks;
  the compatibility entry applying its delegate's saved options; invalid,
  foreign, inapplicable and same-precedence contradictory scopes rejected with no
  transport call; `dk-config` saving, showing and clearing them, and rejecting
  an unknown key or invalid value when it is set.
- **Presets.** Baseline role and stage prompt digests, options with provenance,
  no skill, rejected authority expansion, custom prompt options through the
  shared validator, and installed preflight composing only each coordinator's
  own scope.
- **Scope.** Issue-only analysis that persists nothing, invents no PR and reuses
  engine claims; separate whole-problem and branch records; each scope's
  inventory and comparison contract; inherited decisions inventoried and compared;
  one assessment shared by both records in either order, reserving no allowance,
  and not adopted when this run cannot cite it or its assessment inputs (such as
  the scoring profile) differ.
- **Reconciled decisions.** The handoff in the inventory and alignment context,
  `decision:` citations, alignment-only refresh on a new reconciliation,
  rejected unknown citations and malformed handoffs, and a fix handoff blocked
  by unresolved reconciliation and then released.
- **Selection.** Automatic mode that never prompts and never chooses over time,
  an unqualified pick recorded with no choice, manual and semi-manual questions
  instead of an unqualified pick, manual gates asked once and resumed, answers
  that name no feasible option or are not text asked again, issue-only questions
  asked once, issue-only rejections retried without a record, and an invented
  user source.
- **Boundary.** Analysis settled across requirements, guidance, options, heads
  and routes; dk-workflows#241 and #239 alignment refresh with no architectural
  session; independent verification; fresh comparison once per direct request
  with retained allowances and an explicit grant; rejected agent, delegated,
  composed and mismatched requests; interrupted automatic and manual work
  resumed through its claim; an automatic route that does not supersede an
  interrupted direct request; rejected outputs that start a new attempt;
  alignment allowances per logical run; changed paths and guidance readable past
  the bound; exhausted allowances never renewed.
- **Composition.** The fix handoff and its alignment refresh at a later head;
  coordinators limited to their scope.
- **Compatibility.** Both routes under the entry's identity, reuse of the
  delegate's settled analysis, no authorization, and unsupported legacy, route
  and target cases with no transport call.

[`tests/unit/test_dk_pr_fix_alternatives.py`](../tests/unit/test_dk_pr_fix_alternatives.py)
drives the installed helpers in-process, the way `alternatives.yml` and
`alternatives-stage.yml` call them, on a disposable repository, a fresh state
namespace and the fail-closed fake GitHub transport of the incoming-review
fixtures. A test hands `alternatives_accept` the report each native session
would return and counts every dispatch per stage:

- **Entries.** The descriptor rows and presets; each stage as its own read-only
  `leaf` assignment with the baseline prompts and no skill; the generic claim
  path refusing the occurrence; a later run reusing the settled analysis with
  no session; the whole-problem record and its required requirements; rejected
  authority, other tasks, custom prompts and invalid options before any session.
- **Selection.** A semi-manual question asked once through one gate, an answer
  naming no feasible option asked again, a sourced manual choice, a replayed
  answer, a question nobody asked, and automatic mode that never asks.
- **Boundary.** A rejected output, a report for another stage and a session
  without a result each closing their attempt; an interrupted stage resuming
  its claim; the manual entry refreshing everything but the shared assessment
  once per staged request and stopping at the gate; new requirements refreshing
  only current alignment in a composed review; settled analysis never repeated
  on an automatic route.
- **Compatibility and composition.** The explicit route under the entry's
  identity, a refused legacy assignment, the delegate reusing what the route
  settled, the fix handoff reaching a fix occurrence, a composed reconciliation
  whose binding the analysis it feeds leaves unchanged (and the reverse order
  rejected), a stale analysis report never bound by a fix fingerprint, and each
  coordinator's scope.
- **Sources.** Advised and selected alternatives as advisory decision sources,
  in the library and the helper; one shared procedure for both.
  [`tests/unit/test_decisions.py`](../tests/unit/test_decisions.py) runs the library's
  `reconcile(..., alternatives=...)`: an alternative alone never settles a
  decision, and a refreshed choice refreshes only the decisions that cite it.

## What remains

- The installed workflow has never run through an engine. Its native stage
  sessions and `input/wait` gates need Agent Workflow
  [#129](https://github.com/dk-code-factory/agent-workflow/issues/129) and
  [#130](https://github.com/dk-code-factory/agent-workflow/issues/130), which
  are on its `main`. The descriptor uses the
  [current development engine pin](packaging.md#current-development-engine-pin),
  without released runtime qualification here. Its `plugin test` runner rejects
  container jobs
  ([packaging](packaging.md#what-remains-blocked)), so no packaged fixture runs
  the YAML graph. The tests above call the helpers in-process. No local
  controller or launcher stands in for the engine.
- The installed helpers cannot observe which files a native session read or
  which skills it loaded; the engine's admitted definitions bound them. The
  library procedure checks the engine's observation of each session.
- Issue-only analysis without a PR stays a library procedure: installed plans
  bind one PR.
- Custom prompt options need the shared semantic validator in the installed
  path, as for `dk-pr-decisions`.
- No equivalent yet: per-entry native controls for the alternatives stages. The
  configuration entries admit them at library level
  ([native controls](configuration-skills.md#native-controls)); managed control
  parity across providers waits for Agent Workflow
  [#134](https://github.com/dk-code-factory/agent-workflow/issues/134).
- Real native-session adherence needs separate authorization. These fixtures do
  not establish it.

The internal `prepare_issue` helper compiles a retained repository-only request
for the fixed issue whole-problem entry (or its explicit compatibility route).
It pins the clean checkout's observed commit/tree, readable files, complete
consumed guidance, resources and original requirements. It uses the existing
compiler and protocol Ledger with `pr=None`; one fixed operation row binds the
complete immutable plan, repository, original request and admitted execution.
A foreign logical run or an existing unbound database refuses. The ordinary
PR compiler remains the default when its private issue subject is absent.

This is a compiler prerequisite. Generic actions, continuations, native
execution, issue Walk/status/disposal and public routing reject this plan.
Recovery needs the separate repository identity prerequisite; the current
PR-group recovery path is not qualified for this plan. Custom prompt semantics,
all four original procedures and complete public issue execution remain owed.

The repository-only issue helper now retains the complete staged Walk in one
private occurrence assessment. Its closed operations are `alternatives_next`,
`alternatives_accept`, `alternatives_answer`, `alternatives_status` and
`issue_alternatives_dispose`. The helper requires the current compiled plan and
an independently staged original native reservation; a first helper response
cannot establish that reservation. The public producer and stopped-writer
cleanup callback remain required before enabling this repository route.

The existing protocol Ledger serializes the assessment. Owner metadata lives
in ordinary immutable artifacts, and the temporary occurrence contains only its
SQLite database and the named SQLite sidecars. Status retains every stage
result, native input, answer and allowance before disposition. A committed
prepared intent fences new effects before any deletion; the same intent alone
can resume a partial disposition. The normal protocol/result artifacts remain
after the exact scratch directory is removed. Read-only reconciliation never
opens a writable assessment database. Active or uncertain scratch remains held;
terminal recovery uses the unchanged recognized artifact namespace.

This helper support preserves the original complete Walk, questions, bounds
and four procedures. It does not qualify installed execution, custom semantic
options, either native host, or the original public admission/cleanup bridge.


The `issue-assessment-finalization` component uses the retained issue compiler,
original-owner binding and canonical protocol gate as prerequisites. Its
15-second catalog piece observes real SQLite connections: interrupted session
adapter or Walk construction and failed terminal accounting close the opened
assessment, retain uncertain operation records and preserve completed history.
A permission failure while setting the database mode also closes its newly
opened connection before the original error propagates.
The complete manual-selection Walk also closes every assessment before the
existing terminal disposition procedure removes its exact scratch directory.
A separate process holds an active assessment writer under the canonical gate;
a concurrent disposition waits, then proceeds after that writer closes its
assessment connection.
This component uses the scripted original-owner RPC from the existing fixture;
it does not establish the still-required public owner producer or native host
qualification.


The private O2 root, `workflows/issue-alternatives-repository.yml`, now stops at
original-owner binding. It snapshots the retained repository request, uses the
existing issue compiler and joins the O1 journal retained before the first
start to authenticated `get_current_run` evidence. The complete original
request, nonce, logical run, projected YAML controls, structural capture,
configured root identity, package and provenance must agree. Only the fixed
root's all-false permission projection narrows to the compiler's empty map.
Bindings, checkpoint validation and reconciliation remain read-only; execution
serializes one ordinary owner artifact in the existing protocol Ledger and
rechecks the journal/current root before commit. A missing, partial, changed,
foreign or stale original stays held. Reentry never starts another workflow.

The `issue-original-owner` catalog piece has a 15-second limit and requires O1,
the original issue compiler and the authenticated current-run interface. Its
local checks use real retained journals and protocol Ledgers with scripted
engine metadata; they never insert a positive owner row manually. The public
skill descriptors retain their existing routes. This component neither invokes
the Walk nor enables native execution or disposal. Genuine root execution and
lost-response/recovery qualification against the settled engine are required
before activating the public issue-only workflow.


The original `dk-alternatives-review` whole-problem route retains its own entry
identity in the private root, journal, package, provenance and compiled
occurrence; its delegate remains `dk-issue-alternatives`. The only added root
selector names one of those two original entries and must equal the captured
scope. An absent selector retains the canonical issue default; a retained
compatibility attempt without its original identity stays held. The
`issue-original-owner-compatibility` 15-second piece requires O2 and verifies
both the explicit compatibility route and refusal of canonical substitution.
The PR branch route and public descriptor bindings remain unchanged.


Successful O2 binding retains the exact original journal as an immutable
ordinary artifact. One completed source operation and the owner operation
commit in the same existing protocol transaction. Reentry requires that exact
original capture; even a changed preparation digest cannot relabel the retained
owner evidence. Interrupted binding commits neither operation, while immutable
partial artifacts remain historical.


The issue-only public installed bridge now selects the fixed authored repository
root for `dk-issue-alternatives` and the explicit `dk-alternatives-review`
whole-problem route. The original PR descriptor routes remain available. Its
`entry_inputs.requirements` uses the original sourced requirement array, with
`route: whole-problem` required for compatibility. Scalar alternatives options
retain the original bounds; custom prompts and PR/write requests stay refused
before engine start. The root binds O2, then invokes the original 64-iteration
`alternatives.yml` Walk with the original turns and retained allowances. Reentry
reads the original attempted journal before preparation and only looks it up.

The complete public-execution proof requires all nine explicit catalog pieces
below, each with its original 20-second cap and O1, O2 and original Walk
prerequisites. `issue-public-execution` now names only its first method; it is
not an alias for the full proof.

- `issue-public-execution`
- `issue-public-execution-foreign-terminal-projection-cannot-complete-the-public-result`
- `issue-public-execution-lost-response-preserves-one-original-and-completed-work-before-lookup`
- `issue-public-execution-missing-requirements-custom-prompts-pr-and-write-requests-refuse-before-start`
- `issue-public-execution-public-path-runs-original-full-walk-and-retains-disposal-hold`
- `issue-public-execution-relocated-host-imports-original-procedure-from-the-shipped-closure`
- `issue-public-execution-root-projects-the-genuine-terminal-object-through-the-original-child-output`
- `issue-public-execution-branch-or-missing-route-is-not-inferred-as-whole-problem`
- `issue-public-execution-own-entry-whole-problem-delegate-original-walk-and-reentry`

Together they use the installed ingress, real Git, compiler, assessment and protocol Ledgers
with scripted low-level engine/native ports. These tests observe five analysis stages,
a terminal artifact, one original start, lost-response lookup and completed
backup/restore. The complete retained-assessment proof requires all four explicit
pieces below, each with its original 15-second cap. The old
`issue-public-retained-assessment` ID now names only its first method.

- `issue-public-retained-assessment`
- `issue-public-retained-assessment-extra-assessment-table-and-nonprivate-directory-refuse-retention`
- `issue-public-retained-assessment-original-owned-assessment-tables-classifier-and-purposes-are-complete`
- `issue-public-retained-assessment-uncertain-original-owner-and-unowned-scratch-cannot-be-adopted`

Together they admit scratch only through the exact compiler/owner/original-capture
join and original alignment schema; foreign subjects, uncertain owners and unsafe
files refuse.
Recovery retains that scratch while disposal is held. These component results
do not qualify the real controller/native boundary, provider conformance or
runnable/parity claims. The public graph contains no disposal job: actual
terminal evidence for every original native handle remains a prerequisite.


Partial issue assessment restore now appends explicit `issue_assessment_restore`
authority in the existing protocol journal while verified copied roots are still
unpublished. The original owner, marker, journal, claims, deadlines, allowances
and completed stage evidence remain unchanged. An immutable proof binds the
verified backup manifest, both copied store digests, original marker and new
physical directory identities. Repeated verified restores form one bounded
predecessor chain. A copied/replaced directory, changed root, uncertain or
foreign proof cannot authorize a writer. No public helper operation issues this
authority. Restore failures before publication discard the staged authority.

`issue-partial-restore-authority` (20 seconds; O1/O2/public Walk and typed scratch
retention prerequisites) reproduces the original directory-identity failure,
then proves actual helper writers resume partial work after one and repeated
suite restores, reuse an open original claim, complete exactly five native
stages, preserve original deadlines/budget rows and retain uncertainty. These
checks still script the low-level authenticated engine/native boundary. Actual
engine restore and terminal-handle closure remain required before disposal.


The original public owner also enforces the disposal hold inside the helper,
before writable Ledger access. A direct helper request cannot enable disposal
using only submitted assessment/status fields. The restored-writer concurrency
check observes a real writer hold the canonical protocol gate, proves a terminal
status contender waits until its assessment connection closes, and proves public
disposal refuses while that writer remains active. The earlier private disposition
component retains the positive serialized writer/disposer proof; public disposal
still requires authenticated engine terminal-handle evidence.


The fixed issue derived package opts its original physical helper action into
`caller-deadline: original-context-v1` and archives the original helper source.
Installed shared YAML and other routes remain unchanged. The issue action uses
the shared exact carrier decoder (models prerequisite a9aec5d2), intersects its
existing finite helper/RPC/process/SQLite limits with that absolute end, and
never reads an allowance from the payload. Git uses the existing bounded pipe
reader and process-group cleanup. Expired work rolls back a pending protocol or
assessment transaction; uncertainty already journaled stays retained.

The complete original-caller deadline proof requires all seven explicit pieces
below, each with its original 15-second cap and engine dbb2de17, shared decoder
and issue public graph prerequisites. `issue-original-caller-deadline` now names
only its first method.

- `issue-original-caller-deadline`
- `issue-original-caller-deadline-expired-or-foreign-carrier-rejects-before-issue-scratch-or-rpc`
- `issue-original-caller-deadline-expiry-rolls-back-the-helper-result-and-retains-original-uncertainty`
- `issue-original-caller-deadline-git-descendants-are-terminated-within-the-existing-original-caller-end`
- `issue-original-caller-deadline-git-fixture-setup-delay-precedes-the-original-command-end`
- `issue-original-caller-deadline-private-carrier-clips-every-authenticated-read-and-stays-out-of-payload`
- `issue-original-caller-deadline-sqlite-wait-uses-original-end-and-cannot-renew-it`

Together they check original-scope/type refusal, bounded RPC reads, a real Git
descendant timeout, SQLite writer contention, no renewed window and historical
absence behavior. Scripted engine-envelope tests establish the consumer contract;
a genuine opt-in engine/helper run remains required.


The original staged child continues to expose its status string and also forwards
the complete terminal helper result object. The issue root's boolean completion
and analysis artifact outputs select that object, preserving its actual types.

Original alternatives native stages now select two finite authored definitions,
`agents/alternatives-leaf.yaml` and `agents/alternatives-verifier.yaml`. Their
instructions agree with the existing `{stage,result}` schema and stage prompt.
They retain the existing role aliases, configured model inheritance, verifier
high effort, read-only task/tool constraints and empty supplied skills. The
five generic PR maintenance definitions remain unchanged. The compiler records
both stage source digests on the alternatives occurrence; each helper Walk
checks those exact fixed sources and puts the applicable digest in its native
assignment. Changed or missing source bindings refuse before another dispatch.
Historical recovery records retain their original definitions and evidence.

`alternatives-native-stage-contract` (10 seconds; original issue compiler and
helper package prerequisites) verifies both authored graph bindings, exact
leaf/verifier assignment digests, stage output contract, unchanged model/effort
selection, read-only constraints and source-binding drift refusal. Earlier real
native results remain historical. The corrected definitions require a fresh
native component run on the settled engine tuple before live qualification.
