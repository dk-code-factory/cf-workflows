# Commit organization and PR splitting

`cf-workflows:dk-commit-split` and `cf-workflows:dk-pr-split` (#34) are thin
entries over the shared workflow.
[`cf_workflows/splitting.py`](../cf_workflows/splitting.py) holds their presets
and adapter procedures. Both entries are also listed in the plugin descriptor
as presets over the installed dk-pr-fix workflow
([Installed workflow](#installed-workflow)). Neither has run through a released
engine (see [What remains](#what-remains)).

## Entries

| Entry | Preset tasks | Adapter | Accepted authorizations | Options (baseline defaults) |
| --- | --- | --- | --- | --- |
| `dk-commit-split` | `inspect-commits`, then `{stage: publication}` | baseline `inspect-commits` | `push` | `policy` (`null`), `max_passes` (5) |
| `dk-pr-split` | `assess-scope`, then `{stage: publication}` | baseline `assess-scope` | `create_pr`, `push` | `added_lines_threshold` (1000), `evacuate_unrelated` and `split_related` (`automatic`) |

Each entry has three parts:

- A preset selection with explicitly empty `finalizers` and `reviewers`.
- The adapter procedure: the admitted `leaf` role, the baseline read-only
  assignment and the helper operations `collect`, `organize` or `partition`,
  `commit` and `publish`. The default dk-pr-fix plan already selects both
  adapters, so no new adapter is admitted.
- The original role prompt and options from the pinned baseline. `config.json`
  and `prompts/default.md` are kept byte for byte, and their digests match
  [the inventory](../baselines/inventory.json).

A default run is admitted from bundled control text. It runs no validator
session and loads no skill. An invocation may add only `prompts`. Tasks,
finalizers, reviewers, permissions, unknown options, other authorizations and a
repository target reject before the engine is contacted. A prompt `policy`
becomes a `cleanup` prompt for `inspect-commits`, so the shared validator
assesses it. A policy provider (`{"skill": ...}`) rejects, because it needs
supplied-skill execution (#16).

## Authority

Local and remote work have separate grants:

- **Local.** `organize` and `partition` take `rewrite`, an explicit user
  authorization (`request_id`, `instruction`, `source`). Without it they
  assess and verify, and write only to a discarded object directory. No ref,
  index or worktree changes.
- **Remote.** `publish` needs the request authorizations and their configured
  permissions. A local grant never stands in for them, and a remote grant never
  stands in for a local one.
- **Manual mode.** When the mode of a moved kind is `manual`, `partition` also
  needs an `approval` that names the plan digest it reported. `disabled` keeps
  that work in the source PR.

## Evidence

`collect` is read-only. The checked-out branch must be at the PR head, and the
PR base and head must be present. Evidence holds the following:

- the unique merge base and every commit up to the head, with its exact author
  and message, its trailers and its changed paths (merge and root commits
  block);
- the final diff, and the added-line count for the size threshold;
- the configured Git identity and dirty paths.

The actor owns the configured identity's email, plus any `owners` the caller
names. Every commit up to and including the last commit by another author is
fixed. It is never rewritten or moved.

## dk-commit-split

`organize` runs up to `max_passes` passes. Each pass is one read-only session,
reused by its binding with no session when nothing changed. The session must
assess every commit with a reason. It returns either `no_change` or a new
series of commits. Each new commit has a message and units of the form
`{commit, paths}`. The helper accepts a series only when all of these hold:

- every path of every rewritable commit is used exactly once, and changes to a
  path keep their original order;
- each new commit has one author, with the date of its latest source commit;
- each message keeps exactly its source trailers (`Signed-off-by`,
  `Co-authored-by`, ...) and adds no tool attribution. The dk-commit-message
  length fallbacks apply only without a policy.

The helper builds the series through a private index and `commit-tree`. A
commit that is unchanged and keeps its original parent keeps its SHA. A
rebuilt series must reproduce the reviewed final tree exactly. The next pass
assesses the rebuilt series. A pass that changes nothing stops the loop. A
series that still changes at `max_passes` is reported as a concern.

| Outcome | Meaning |
| --- | --- |
| `no_op` | Every commit was assessed, and the series stays. |
| `assessed` | A verified series, with no local grant: nothing was written. |
| `prepared` | A recovery ref keeps the original head, and the branch moved to the verified series by compare-and-swap. |
| `blocked`, `rejected` | Nothing was written, and the reason is given. |

The new final tree equals the old one, so moving the branch ref leaves staged,
unstaged and untracked work exactly as it was.

## dk-pr-split

`partition` runs or reuses one session. The session assesses every changed
path as `core`, `unrelated` or `related`. It returns `keep` or `split`, and a
split names its kind, paths, new branch, draft PR title and body, and commit
message. The helper accepts a split only when all of these hold:

- moved paths have the split's kind, and the kind's mode is not `disabled`;
- each path moves at most once, and core work stays in the source PR;
- moved paths are files or symlinks, not submodules, and each new branch name
  is a valid Git ref name;
- no moved path contains another author's work;
- the body links back to the source PR, with no tool attribution, unpinned
  code links or `path:line`;
- messages keep their source trailers and credit any other owned authors as
  co-authors.

The helper builds each split as one commit on the PR target. It also builds a
source commit on top of the head that returns the moved paths to their
merge-base state. The source history is never rewritten. Verification checks
that every changed path is kept with its final state or moved to exactly one
split that holds it. Together, the source and the splits hold the reviewed
work.

A local split records the recovery ref, the split branches and the source
branch update before any of them is written. Then only the moved paths of the
index and worktree are updated.

These cases block before any write:

- a moved path that is dirty in the checkout;
- an existing local split branch;
- a target that changed a moved path since the merge base.

`partition` has the same outcomes as `organize`, plus `kept`, and `proposed`
for manual mode.

## Recovery

The splitting ledger is a versioned SQLite file per logical run
(`runs/<sha256(logical_run)>.splitting.sqlite`) in the suite's state namespace.
It appends accepted session results, rejected claims and local operations, and
never rewrites them.

- **Lost session response.** It is reconciled through the same claim.
- **Rejected result.** It is retained and never redispatched, up to
  `1 + retries_per_task` attempts per binding.
- **Interrupted local operation.** A later call first reconciles each recorded
  ref: a ref at its new value is done, and a ref at its old value is updated.
  Any other value blocks. For a split, the moved paths are then brought to the
  new source commit. No new session runs.
- **Rerun after the work.** It returns the recorded report while the checkout
  and PR show either the original or the resulting head. A branch reset to the
  original after the work blocks; a new logical run starts over.

## Publication

`publish` sends a prepared result through the shared
[exact-intent publisher](publication.md), with `source_validator(ledger, name)`.
That validator accepts only the latest applied local operation. There is no
second journal.

- **dk-commit-split.** One `rewrite` intent, using the PR head as the exact
  lease. Its plan enables `rewrite_commits` only with the `push` grant and
  permission. The installed dk-pr-fix keeps it false.
- **dk-pr-split.** For each split, `split_push` to the new branch (absence
  lease) and then the draft `split_pr`. After every split is applied, one
  fast-forward `push` of the source commit uses the original head as its
  lease. Both `create_pr` and `push` must be effective.

The shared publisher pushes only a clean checkout at the exact head, so dirty
work holds publication without a write. The first step that is not applied
stops the run, and a rerun continues from it. A pending intent is only
reconciled from the service and is never resent.

## Commit on request

`commit` is the committing procedure for a
[dk-commit-message](drafting.md) draft. It needs an explicit local commit
`authorization`. The draft must still be current
(`drafting.current_report`); otherwise it returns `stale` and writes nothing.

`commit` commits exactly the included paths through a private index. It
updates only their index entries, so excluded and unrelated changes, staged or
not, stay as they were. The commit is dated when it is made and ledgered per
draft. A repeated call with the same draft returns the same commit, and a
later draft in the same run commits again.

## Direct and composed use

`organize` and `partition` accept the entry's own preflight, or any admitted
shared plan that selects the adapter exactly once, and run the same procedure.
A composed caller passes the entry options, checked against the same schema. A
composed commit policy comes from the plan's admitted `cleanup` or `commit`
prompts. A plan without the adapter rejects.

## Installed workflow

`workflows/commit-split.yml` and `workflows/pr-split.yml` call `main.yml` with
the entry preset, `mode: fix` and `entry: dk-commit-split` or `dk-pr-split`.
[`prfix/splitting.py`](../cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/splitting.py)
holds the helper side. Its constants, Git plumbing, result checks and builds are
a verbatim copy of the library's, and a test keeps the two identical.

- **Admission.** `splitting.installed(name, ...)` admits a direct run through
  the shared preflight. It returns only the permission inputs the entry's
  intents need: `rewrite_commits` for dk-commit-split under `push`, and
  `create_draft_prs` and `push_commits` for dk-pr-split under `create_pr` and
  `push`. Options set by the invocation, the local `rewrite` grant, further
  `owners` and `validation_commands` go to `settings.splitting.<entry>`.
  A literal commit-policy option goes through the shared semantic validator
  as a targeted cleanup prompt. Both entries forward final admitted prompts
  and governing requirements/prohibitions to the original helper; raw policy
  settings, arbitrary invocation prompts and repository targets still reject.
  Clarification may replace, supplement or remove the policy before admission.
  Applied coverage is reusable only for the governing task of its original
  completed claim; a changed policy cannot reuse it or renew spent passes.
  Policy-provider invocation and full legacy saved-policy resolution remain
  separate work; this bridge does not establish their parity.
- **Plan.** `prepare` requires the exact preset: the adapter, then publication,
  fix mode, only the entry's own authorizations and permission inputs. It marks
  the occurrence and the publication stage with `splitting`. It rejects
  `rewrite_commits` and `settings.splitting` in every other plan. A composed
  dk-pr-fix plan runs `inspect-commits` and `assess-scope` as ordinary
  read-only tasks.
- **Claim and acceptance.** The claim carries the commit and scope evidence of
  the checkout: every commit from the merge base with its author, message,
  trailers, paths and bounded patch, which commits are owned and which are
  fixed, the changed paths and the size. A dk-commit-split claim requires the
  local series to reproduce the reviewed tree; a dk-pr-split claim requires the
  checkout at the PR head. The session returns its result in
  `deliverables.split` and proposes no operations or changes. Acceptance
  applies the library's result checks; a failure is a same-session correction.
- **Build, validate, apply.** The entry's publication stage first runs
  `workflows/splitting.yml`. `split_build` rebuilds the current accepted result
  as objects, under the local grant only. A result that changes nothing, a
  manual-mode split awaiting its original answer, a missing grant and
  dk-commit-split's `max_passes` build nothing. An exact approved manual answer
  reaches this same builder under the existing local grant. The operation,
  with its exact ref updates and recovery ref, is
  recorded in `runs/<run>.split-operations.sqlite` before anything moves.
  `split_validate` then runs once per new intermediate commit (every rebuilt
  commit, or each split commit and the source commit). Each configured command
  runs in a private checkout of that commit's tree. The first failing command
  stops it, and the result is retained, so a replay runs nothing again.
  `split_apply` moves the refs by compare-and-swap only when every commit
  passed. A missing or failed validation fails the step, and nothing is moved
  or listed. A failed operation stays pending for the rest of its logical run:
  each later `split_build` returns it and each `split_apply` fails again, and
  nothing discards it. Only a new logical run assesses and builds again. An
  interrupted apply resumes from the ref values it finds, and a branch moved by
  someone else blocks.
- **Validation is opt-in and trusted.** Without `validation_commands`, the
  series or split is applied with no per-commit validation. The commands run
  the PR's code, including other authors' commits, as the helper in its
  credentialed container. The GitHub token and state-mount variables are
  removed from the command's environment, but this is not isolation: the
  command can still read the helper's credentials (for example from
  `/proc/<ppid>/environ`) and write the state mount, including the retained
  validation results in `runs/<run>.split-operations.sqlite` that gate
  `split_apply`. Configure validation commands only for a PR whose code you
  would run with the helper's GitHub token.
- **Local head.** `capture` accepts the checkout at an applied operation's
  result while the PR shows the head it moved from. The recorded operation
  establishes this, not a caller flag. A dk-commit-split rewrite changes the
  history, so the next cycle runs the next pass on the rebuilt series, until
  `max_passes` passes are applied. Then the last applied pass keeps its
  coverage, and no further session runs. A dk-pr-split keeps the coverage of the assessment it applied, so it is not
  assessed again on its own result.
- **Publication.** The barrier lists only the latest applied operation's
  intents, while the checkout is its result. dk-commit-split lists one
  `rewrite` from the first original head to the final series, once a pass
  changed nothing. After `max_passes` applied passes, each of which changed
  the series, it lists the last applied series at once, with no confirming
  pass, as the library procedure does. The `publication_list` result then
  carries the concern `stopped after max_passes=<n> with the series still
  changing`. The barrier forwards only the items, so the concern appears in
  that helper job's output. dk-pr-split lists each
  `split_push` and draft `split_pr`, then the source `push`.
  `publication_prepare` refuses the source push until every split PR is
  applied. Each intent's source is `splitting:<operation>`, which counts only
  while that operation is the latest applied one and the checkout is its
  result. The audience must be independent of the session that
  produced the result. Without enabled and authorized permissions the local
  result stays unpublished.

## Verification

[`tests/unit/test_splitting.py`](../tests/unit/test_splitting.py) uses a disposable
history with three commits:

- one by another author (Bob), with a `Signed-off-by`;
- a mixed commit and a fixup, both by the actor (Ada);
- a target that moved after the merge base.

It also uses a bare remote, the fail-closed fake engine and the fail-closed
fake GitHub. Unscripted sessions and unconfigured operations fail. Each case
asserts sessions, refs, pushes or writes. It covers:

- **Presets.** Baseline digests, default runs with one capability query,
  rejected expansions, permissions, and a policy prompt assessed once by the
  validator.
- **dk-commit-split.**
  - A no-op that is reused.
  - A tree-preserving reorder that splits the mixed commit and folds the
    fixup. Assessed first with no write, then prepared with zero new
    sessions. Bob's commit, authorship, dates, the recovery ref and dirty
    work are kept.
  - An interrupted ref update reconciled without a session, and a moved branch
    that blocks.
  - Rejected series: a fixed commit, a dropped or duplicated unit, path
    order, mixed authorship and tool trailers.
  - Lost and unscripted sessions.
  - Publication with a missing grant, with dirty work (no push), then exactly
    one push.
  - A composed dk-pr-fix plan.
- **dk-pr-split.**
  - Keep with size reporting.
  - A split built on the target that keeps authorship and dirty work. The
    source and split diffs together equal the reviewed diff.
  - Partial publication failure: a lost draft-PR request stays pending, is
    never resent and is reconciled when it lands. Only then does the source
    push follow.
  - Policy, core-work, other-author, link and branch rejections.
  - Manual approval.
  - Dirty, branch and target collisions.
  - An interrupted checkout update.
  - A composed plan.
- **Commit on request.** Only the included paths are committed. Staged and
  untracked unrelated work is kept, the commit is reused, and a stale draft and
  a missing authorization are refused.

[`tests/unit/test_dk_pr_fix_splitting.py`](../tests/unit/test_dk_pr_fix_splitting.py)
drives the installed helpers in-process, the same way `task.yml`,
`splitting.yml` and the publication stage call them. It uses the same kind of
history, a disposable bare remote, a fresh state namespace and the fail-closed
fake GitHub of the drafting tests, extended with draft-PR routes. It counts
sessions, pushes and writes. It covers:

- **dk-commit-split.** A reorder that is built, validated on both new commits,
  applied with a recovery ref, assessed again by a second pass and then
  published as one rewrite, with Bob's commit and all authorship kept; a relist
  only reconciles. A failing validation command on the intermediate typo-fix
  commit moves and lists nothing, its retained result is not run again, and
  the failed operation stays pending. With `max_passes=1` spent by the one
  applied pass, no second session runs, nothing more is built, and the last
  applied series is listed with its concern. Without a local grant the series
  is only assessed; without push authority it stays local. Same-session corrections for a rewritten fixed commit, a dropped
  unit and a proposed operation. An interrupted apply resumes, and a branch
  moved after the build blocks.
- **dk-pr-split.** A split validated and applied, with the split on the target,
  the source keeping the rest and the moved path updated in the checkout. The
  assessment stays current with no second session. The source push is refused
  until the split PR is applied; a lost draft-PR response is reconciled, never
  resent. Kept and manual-mode results build nothing. Corrections for another
  author's path, a missing back link and lost core work. An existing split
  branch blocks the build.
- **Plans and preflight.** Preset, permission and settings rejections, other
  plans never enabling `rewrite_commits`, the installed preflight against the
  descriptor and entry workflows, and the verbatim procedure.

Nothing starts an engine, provider or host, runs the YAML graph or certifies
GitHub conformance.

The `installed-manual-split-restore` catalog piece runs
[`ManualSplitRestore`](../tests/unit/test_installed_manual_split_restore.py) with a
30-second limit. Its prerequisites are the installed manual-approval helper,
the action result journal and suite backup/restore. It uses disposable Git
repositories and real SQLite/artifact stores, closes all helper writers, backs
up the suite, deletes its original state and restores it. A pending proposal
keeps its original claim, proposal bytes, consumed allowance and deadline; a
decline remains answered after another restore. An applied split and a lost
publication response retain their original operations and reconcile without
another build, assessment or send. Gate answers and GitHub responses are
scripted, so this piece establishes application-state recovery only. Engine,
public-host and native-session recovery still need their own evidence.

The public admission envelope supports `phase: run` for the two fixed splitting
entries. In addition to their existing baseline `options`, these entries alone
accept the original installed procedure's `rewrite`, `owners` and
`validation_commands` parameters in `entry_inputs`. These local parameters are
execution-only; other entries and admission-only phases refuse them. A local
grant does not enable a remote action, and remote grants do not create local
rewrite authority. Only each entry's existing publication actions can be
effective. The original wrapper, assessment adapter, publication stage and
helper Git/manual-approval procedures remain unchanged.

The `installed-public-splitting` catalog piece runs
[`PublicSplitting`](../tests/unit/test_installed_splitting.py) with a 30-second limit.
It requires the workflow-result API and original public-workflow reservation
and recovery contracts. Scripted ports and real package/request/backup files
check each entry's generated Codex and Claude package shapes, local parameters,
separate publication permissions, original lost-start restore and foreign
retained-state refusal. It does not execute Git operations, a real manual gate,
native sessions or publication. Literal/configured policy and supplied-skill
requests stay held at the public boundary until their semantic admission is
connected; existing installed-helper policy tests remain separate evidence.

The `installed-commit-split-recorded-engine` and
`installed-pr-split-recorded-engine` E2E pieces run
[`InstalledSplittingEngine`](../tests/unit/test_installed_splitting_engine.py) on both
generated host packages. Each default entry assesses every original commit or
changed path through the original YAML graph, real helpers and a genuine native
claim/result. These cases accept `no_change` or `keep`, preserve the exact Git
head, tree and author history, and grant no local rewrite or remote action.
After suite host and mounted helper state are backed up, deleted and restored,
the original root, claim and accepted report remain after cold restart with no
second helper execution or native turn.

Each piece has a 420-second E2E limit, a 120-second original-root bound per host
and a 30-second cold readiness bound. They use the explicit `engine393-v1`
component tuple and independently bound CLI/controller described by the
[decisions component](decisions.md), with only owned staged `0.2.19` metadata.
Run individual methods with `PYTHONPATH=tests:. python3 -B -m unittest -v` and
the same explicit engine opt-ins; the unit/component runner refuses E2E pieces.
Provider, GitHub and the local helper/container boundary are scripted. These
components do not establish rewrite execution, manual gate interaction,
container/image conformance, live judgment or release qualification.

The separate `installed-commit-split-rewrite-recorded-engine` and
`installed-pr-split-manual-recorded-engine` pieces exercise the original local
write paths. Each has a 600-second catalog limit for its two host methods and
a captured 240-second root deadline per method; cold readiness stays bounded
at 30 seconds. The rewrite method proposes a reorder in one native session,
requires the helper to build and validate every new intermediate commit before
moving refs, then requires a second native session to assess the actual new
series. Original tree, per-commit author identity and recovery refs must survive
suite-state restore without another rewrite or assessment.

The manual method uses the real engine `input/wait` gate. It stops the controller
only after the original root reports waiting, restores suite host and mounted
helper state, and requires the exact original gate, evidence, payload and claim.
A foreign evidence ID must refuse before any Git change. An explicit answer
through the supported CLI names the original gate and plan digest; only then
may the helper build, validate and apply the local split. No remote permission
is enabled. The original engine database remains in place during this
suite-state restore; total engine-state loss remains a separate recovery gate.

The explicit `engine404398-v1` opt-in identifies a separately verified source
component tuple; it does not change the canonical engine pin. The Codex manual
case completed within its original 240-second deadline on that tuple. The
Codex rewrite case accepted both native reports but reached that deadline
before final completion, so it remains incomplete. The corresponding Claude
cases have not been run on this tuple. Earlier exact393 failures and both
original deadlines are retained; these pieces establish no released host,
container/image or live-provider qualification.

[`test_splitting_remote_boundary.py`](../tests/unit/test_splitting_remote_boundary.py)
provides a separate closed prerequisite for partial remote splitting: Git uses
one disposable bare repository, all API routes are scripted and unlisted routes
refuse. An injected response loss preserves one actual fake split-PR identity;
blocked observation and later reconciliation never create another. These
controls do not yet execute the partial-remote path through the native graph.

## What remains

- **Runtime.** The installed entries are wired and checked structurally with
  Agent Workflow main, which has
  [#129](https://github.com/dk-code-factory/agent-workflow/issues/129) and
  [#130](https://github.com/dk-code-factory/agent-workflow/issues/130). No
  release contains them yet. The source-bound components execute each default
  assessment path through the YAML graph and retain it across restore on both
  generated host packages. The Codex manual component has bounded source-tuple evidence; rewrite
  completion, the remaining host cases and final release acceptance still
  require their own runtime evidence. Both inventory rows stay
  `not_implemented`, and native release qualification stays pending.
- **Installed gaps.** Public policy/custom-input admission still needs its
  semantic authority. Literal and configured cleanup policies reach the installed helper, and
  manual approval reaches its original builder in deterministic tests.
  Arbitrary invocation prompts, policy-provider execution, full legacy
  saved-policy resolution and dirty-checkout workflow execution remain
  separate work. The installed workflow starts from a clean checkout. A
  composed dk-pr-fix plan does not run the splitting procedure.
- **Granularity.** Units and splits are whole paths. A single file's hunks are
  not split, and split PRs are not stacked on each other.
- **Policy providers and supplied skills.** They need #16 and Agent Workflow
  [#139](https://github.com/dk-code-factory/agent-workflow/issues/139).
- **Validation commands.** The installed workflow runs the configured commands
  on every new intermediate commit before any ref moves. The library procedure
  verifies trees, authorship and ownership only. Signed commits are listed,
  and their signatures are not kept on rewritten commits. The commands are not
  isolated from the helper's credentials or state mount (see Build, validate,
  apply); running them in a job without either needs a separate design.
- **Cross-links on the source PR.** Editing the source PR description to link
  the split PRs belongs to dk-pr-description.
- **Live evidence.** Live provider adherence and GitHub publication
  conformance need separate authorization.


Installed manual approval uses the original read-only scope assessment. The helper
retains the full concrete proposal and its library plan digest, then the workflow
opens one durable input gate. An answer must name that exact digest and say
`approve` or `decline`; proposal, evidence, original gate and answer identities
are retained with the result. Before approval, the helper rechecks the current
claim, report, task, policy, source head and branch against the retained proposal.
A changed or missing proposal holds before any Git objects or refs are built.
The full proposal must fit the existing 1 MiB input payload bound.

Approval grants no local rewrite or remote permission. An approved proposal
without the existing explicit rewrite grant remains assessment-only. A decline
returns `proposed` with `approval: declined`, no operation or items, no effects,
and no new question for that same bound proposal across workflow cycles. The
existing completed action journal retains both declined and approved-but-assessed
answers; each reuse validates the original artifact and full current proposal.
Changed policy or source still requires a new proposal. It does not disable splitting
for the whole PR or establish readiness. Failed or canceled questions cannot
reach the follow-up builder or publication barrier. Pending built/applying
operations are recovered before a new assessment proposal or question; original
validation, ref leases, authorship and publication reconciliation still govern.

The portable helper/Git tests use SCRIPTED session and gate-answer ports. They do
not prove actual engine gate pause, restart, user approval or generated-host
qualification; those require separate bounded component evidence.
