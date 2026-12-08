# Exact-intent publication

Every remote write of [`cf-workflows:dk-pr-fix`](dk-pr-fix.md) goes through one
boundary: [`prfix/publication.py`](../cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/publication.py).
Native sessions, including sessions that load user-supplied skills, only propose
operations in their reports. They receive no GitHub credentials, and no other
helper sends a write. This implements the exact-intent part of the
[application-state contract](contracts/v1/state.md#exact-intent-publication).

## Kinds and authority

| Kind | Contract action | Workflow permission input |
| --- | --- | --- |
| `push`, `rewrite` | `push` | `push_commits`, `rewrite_commits` |
| `edit_pr` | `edit_pr` | `edit_pr` |
| `reply`, `reply_inline` | `reply` | `reply_to_feedback` |
| `resolve_thread` | `resolve_thread` | `resolve_threads` |
| `split_push`, `split_pr` | `create_pr` | `create_draft_prs` |
| `request_review` | `request_review` | `request_review` |
| `ci_rerun` | `rerun_ci` | `rerun_ci` |
| `submit_review` (`COMMENT` or `REQUEST_CHANGES`) | `post_findings` | `post_findings` |
| `approve_pr` (`APPROVE`, incoming review only) | `approve_pr` | `approve_pr` |
| `approve_fork_ci` (incoming review only) | `approve_fork_ci` | `approve_fork_ci` |
| `merge` | `merge` | `merge` |

A write needs both the permission input and an explicit request authorization
for its contract action. Every permission defaults to false, and an iteration
or another action's grant never stands in.

Preflight enables a permission input only when the action is enabled by
accepted configuration and explicitly authorized. An authorization without the
enabled permission rejects instead of being dropped. The installed workflow keeps
`rewrite_commits` false. Only [dk-commit-split](splitting.md#publication) enables
it, for its own verified series, with a `push` grant and permission;
`prepare` rejects it in every other plan (`workflows/commit-split.yml`). These actions
belong to one entry. The installed workflow declares their permission inputs, but
preflight and `prepare` reject them in every other plan:

| Action | Owner |
| --- | --- |
| `create_issue`, `edit_issue` | `cf-workflows:dk-issue` (#32, `workflows/issue.yml`) |

**Extension contract.** A new kind needs all of the following before it is
supported: its contract action and permission input, an exact payload schema,
one dispatch call, a read-only observation that recognizes only the exact
effect, an effect key when it creates a unique object, and preparation,
dispatch and reconciliation fixtures with response loss before and after the
effect. Until then it stays in `EXTENSIONS` and denies.

**Issue kinds.** `create_issue` and `edit_issue` follow that contract (#32) in
the same journal, lock, audience and receipt states. Each is its own contract
action and permission. An issue intent binds the numeric repository, actor and
(for an edit) issue instead of a PR head, so a repository plan with no PR
publishes issue kinds only. Preparation and dispatch both check that every
label and assignee exists in the repository. An edit never overwrites a field
that changed after preparation. A creation records the actor's existing issues
first. An identical open issue by the actor settles the intent without a
write, and observation accepts only one new exact issue. Its effect key is the
issue number, so one created issue never settles two intents. See
[drafting entries](drafting.md#publication).

`approve_pr` follows that contract (#31). Its proposal comes only from
`approval_proposal`, which needs current complete clean independent review of
the exact head. Dispatch rechecks that through the `approval` callback and never
approves the actor's own PR. It shares the review kinds' pending-review checks,
and its receipt is the actor's exact `APPROVED` review. See
[publication entries](publication-skills.md#approval).

`approve_fork_ci` follows it too (#35). Its proposals come only from the
`fork_ci` listing: one per run attempt of the exact head that still waits for
fork approval, after complete current incoming review. Dispatch rechecks that
review through the `fork_ci` callback and the attempt's gate, jobs and
deployments. Its receipt is the same attempt executing jobs, and its effect key
is the run and attempt. See [fork workflow approval](ci-skills.md#fork-workflow-approval).

`ci_rerun` reruns only the failed jobs of one exact failed attempt at the
intent's head; its receipt is the next attempt of that run, and an uncertain
rerun is reconciled, never resent. A rerun of a maintained PR's diagnosed
unrelated retryable failure comes only from the `ci_rerun` listing and cites
the current accepted diagnosis (see
[failure diagnosis and reruns](ci-skills.md#failure-diagnosis-and-reruns)).
Before dispatch it reserves the retained per-head allowance
(`ci-reruns:<head>`, `limits.ci_reruns_per_head`) once per exact attempt. A
`user_retry` payload field, which must equal the retained `rerun_ci`
authorization, is a user's explicit retry: it reserves its own one-shot slot
for one exact attempt per run and request identity and leaves the automatic
allowance as it is.

Replies to feedback sources and thread resolutions come from the selected
[response stage](responses.md) through the `responses` listing. Incoming
review's verified findings come only from the `findings` listing, as one
`submit_review` per run and head (see
[finding publication](review.md#finding-publication)); in review mode no other
listing or native proposal is publishable. Its intent `source` records each
published finding's identity and its exact location-and-text key, and
dispatch accepts that source only on a review submission. A review submission
with inline comments may have an empty body; review text is bounded to 65536
characters. When that stage
is selected, the ordinary barrier skips native reply proposals that name a
feedback source.

## Intents

Preparation records an immutable intent in the logical run's SQLite ledger. The
intent holds:

- the numeric actor ID and numeric PR ID;
- head, lease, target, branch and head repository pins;
- the exact payload and the accepted source reports;
- the authorization and the contract action and permission input it relies on;
- the pre-dispatch baseline, such as existing comment, review or PR numbers.

The ID is stable. Preparing the same ID again returns the original intent, and
any change to the kind, pins, payload or sources is a conflict. An existing
actor-owned pending review refuses a review submission before any intent is
recorded (see [pending reviews](#pending-reviews)).

## Dispatch

Dispatch rechecks everything against the current plan and the live service:
authority, permission, sources, actor, PR identity, pins, incoming discussion,
remote branch lease, and the PR fields an edit would overwrite. Drift moves the
intent to `blocked` without a write. A merge also needs current readiness;
completing the selected plan never implies it (see [Merge readiness](#merge-readiness)).

The independent audience assessment of the exact intent fingerprint is
retained in the same transaction that takes the run's publication lock and
moves the intent to `pending`. Only then is the write sent.

## Merge readiness

Merge needs its own `merge` permission and authorization, and admission requires
the engine's `merge_guard` capability. Readiness, when the merge is proposed and
again at dispatch, needs all of the following:

- complete selected work, with current review and independent verification of
  the exact clean published head;
- successful CI for that exact head;
- an open, clean, mergeable, non-draft PR at the pinned head and target;
- a review decision of `APPROVED` or explicit `null`;
- a complete, paginated enumeration of review requests with none outstanding.

The repository check is Agent Workflow #138's corrected guard, consumed
unchanged (dk-workflows#253). Any pending user or team request holds merge,
including a request renewed after an approval of the same head, whatever the
aggregate decision. The hold names the pending users and teams and never
withdraws a request. A missing, malformed, unsupported or partial enumeration,
or an omitted or unknown decision, also holds.

At dispatch, the readiness callback recaptures coverage and CI, and the
repository read follows it immediately before the lock and the write. A
request, CI change or missing readiness found there keeps the intent `prepared`
with no write, so it can dispatch once requirements hold again. Head, target,
authority or permission drift blocks it. A request added after that final read
is not visible to the helper; the merge call still pins the head.

A merge whose response is lost stays `pending`. Reconciliation only looks for
the exact merge commit. Its first parent is the prepared target or, when the
base branch advanced before the merge, a commit that GitHub's compare reports
strictly ahead of it. An open PR, restarted helpers, a lost checkpoint and
unavailable request data never cause a second merge request.

## Journal

| State | Meaning |
| --- | --- |
| `prepared` | Never dispatched. Reconciliation reports `no_effect`. |
| `pending` | Dispatch may have happened. The intent holds the lock. |
| `applied` | The exact effect was observed. Its receipt is retained. |
| `not_applied` | The transport reported a conclusive refusal, with evidence, before any effect. |
| `blocked` | A dispatch-time recheck found drift. Never dispatched. |

Each intent also has an append-only event history: preparation, dispatch with
its audience, the acknowledged response, errors, rejection evidence, blocking
and the receipt. A lost response keeps the original intent and its acknowledged
response, if any.

## Reconciliation

Reconciliation is read-only. It settles a `pending` intent only when it
observes the exact effect: the comment with the acknowledged ID, the branch at
the exact head, the review with its exact inline comments, the merge commit
with the exact parents, and so on. An unchanged branch, a missing comment or
reviewer, a timeout or a generic error keeps the intent `pending`. Executing a
`pending` intent again only reconciles; it never sends the write again. A PR
body that GitHub reports as null matches an empty edited body, and requested
reviewer logins and team slugs match without regard to case.

A reply receipt stays valid after the reply itself changes. Validation compares
the reply's ID, body, author and parent, not reactions or `updated_at`. The
discussion baseline also uses those fields to strip the run's own replies.
Likewise, `ci_rerun`, `approve_fork_ci`, `merge` and `split_pr` receipts keep
only the stable fields of the run or PR, so later status, comments or
`updated_at` changes do not invalidate them.

While an intent is `pending`, no other write of the run can dispatch. There is
no automatic override.

`not_applied` needs conclusive evidence from the original dispatch: a
transport that raises `Rejected` with evidence, or the
[pending-review rejection](#pending-reviews). Every other real failure stays
`pending`.

A `not_applied` or `blocked` intent is never resent. Preparing its ID again
creates a fresh attempt, `<id>.r<n>`. The attempt records which intent it
supersedes, takes a new baseline and needs its own audience assessment. At most
three fresh attempts follow an original.

## Pending reviews

GitHub allows one pending (draft) review per actor and PR. A pending review
owned by the authenticated actor is never submitted, deleted, overwritten or
adopted. Another account's draft is not the actor's pending review.

- **Preflight.** Preparing a `submit_review` captures the PR first. An
  actor-owned pending review refuses with `PendingReview`, which names the
  review IDs and the recovery step: submit or delete the draft on GitHub, then
  prepare again. No intent is recorded.
- **Dispatch.** The dispatch recheck repeats the check. A draft that appeared
  after preparation blocks the intent without a write.
- **Rejection.** A draft can still appear between the recheck and the request.
  For writes, the GitHub transport runs `gh api --include` and raises
  `HTTPFailure` with the exact status and JSON body; headers and standard
  error are dropped. Dispatch retains that failure in an `error` event before
  classifying it. Only HTTP 422 whose body is exactly `message: Unprocessable
  Entity` with `errors: ["User can only have one pending review per pull
  request"]` (and optionally `status: "422"` and `documentation_url`) is
  conclusive. It settles the intent `not_applied` with a `rejected` event that
  holds the classifier, the intent fingerprint and the body.
- **Uncertain.** Timeouts, transport errors, other or additional 422 errors,
  malformed bodies, other statuses, and the presence or absence of a draft now
  keep the intent `pending`. Reconciliation then needs the exact review, and
  nothing is resent.
- **Resumed recovery.** If the process stops after the failure was retained but
  before settlement, reconciliation (still read-only) reports `no_effect` from
  that retained original evidence, and executing the intent settles it
  `not_applied`. This needs exactly one dispatch, no acknowledged response and
  exactly one retained failure. It is decided before any observation, so the
  rejected intent never adopts a review that exists later, even one with the
  same text. The fresh `publication_recover` helper performs that same local
  settlement before observing GitHub. It reports the terminal rejection rather
  than a publication receipt; the selected publication has not succeeded.
  Repeating recovery preserves the rejection without appending another event.
- **Later attempts.** A `not_applied` intent is never resent and never gets a
  receipt. Preparing its ID again refuses while the draft remains. Afterwards
  it creates a fresh attempt with the original, unchanged payload, a new
  baseline and its own audience assessment.

## Receipts

A receipt binds the intent ID, fingerprint, run, kind, PR, head, actor and the
observed result. An effect that creates a unique object (a comment, review,
branch head, draft PR, merge commit or CI attempt) can settle only one intent.
A second intent that observes the same object stays unsettled. Recording a
different receipt for an applied intent is refused.

## Ledger

Ledger schema version 3 adds the `audience` column, `publication_events`,
`publication_effects` and the single-row `publication_lock`. Opening a version 2
ledger migrates it in place: `uncertain` becomes `pending` and takes the lock,
`completed` becomes `applied`, and a retained acknowledged response moves into
the event history. Version 2 reset some dispatched writes to `prepared` with a
no-effect proof from absence. Such a write was sent, so it also becomes
`pending`, and its proof is kept only as history. A migrated ledger can hold
several pending intents. Dispatch refuses while any of them is pending, and
settling the lock holder hands the lock to the next one.

The lock belongs to one logical run. Two logical runs on the same PR do not
share it. For them, the head lease, `--force-with-lease`, the discussion
baseline and the unique-effect check remain the guards.

## Verification

[`tests/unit/test_dk_pr_fix_publication.py`](../tests/unit/test_dk_pr_fix_publication.py)
uses a fresh state namespace and a fake GitHub transport that fails every
unmodeled route. Git kinds push to disposable bare repositories. For every
supported kind, it prepares, dispatches and reconciles with no fault, with
response loss before the effect and with response loss after it. It asserts the
dispatch count, the journal state, the lock and that reconciliation does not
write to the ledger. It also covers:

- each drift class blocking without a write;
- payload conflicts and bounded fresh attempts;
- conclusive rejection, and rejection without evidence;
- pending reviews, in
  [`tests/unit/test_dk_pr_fix_pending_review.py`](../tests/unit/test_dk_pr_fix_pending_review.py),
  which ports the dk-workflows#260 scenarios. Its fake review endpoint refuses
  like GitHub while the actor owns a draft. It covers preflight, a draft
  created before the dispatch recheck and one created after it, representative
  HTTP, timeout and transport failures with a draft present, a timeout with no draft, conclusive
  rejection after the draft is gone, resumed recovery in a fresh process next
  to an identical later review, a fresh attempt that cannot reuse the original
  identity or receipt. Isolated tests in
  [`tests/unit/test_pending_review_rules.py`](../tests/unit/test_pending_review_rules.py)
  cover all eleven ambiguous failure shapes, retained event counts, actor
  filtering and the transport's status and body parsing with in-memory values
  and a replaced command port;
- duplicate receipts;
- a second writer refused by the lock;
- a restart that keeps the intent and its audience;
- preserved pending reviews;
- merge without readiness;
- merge readiness (`MergeGating`): renewed same-head user and team requests
  under `APPROVED`, `null`, empty and `REVIEW_REQUIRED` decisions; missing,
  malformed and unavailable enumeration; incomplete review, verification and
  CI; head, target, authority and permission drift; requests and CI changes
  after preparation, including a request that lands after the readiness
  recapture; no-request paths; and lost merge responses with a lost
  checkpoint. Each asserts zero or one writes and the number of request reads;
- unavailable kinds and disabled defaults denied with no service call;
- the version 2 ledger migration;
- writes only inside the publication dispatch and no credentials in native-session steps.

[`tests/unit/test_dk_pr_fix.py`](../tests/unit/test_dk_pr_fix.py) covers the preflight
mapping of permissions and authorizations. The ported example tests carry the
upstream #138 fixtures for the guard itself.

## What remains

- Running the workflow through a released engine needs separately qualified
  native-session, package and action support. The plugin's release pin and
  installed source evidence are described in [qualification](qualification.md).
- The installed `publish` job and the `publication_recover` helper are
  separate container launches. The ledger that retains the original dispatch
  and its rejection evidence lives in the
  [state namespace](dk-pr-fix.md#state-namespace) at `/cf-workflows-state`.
  `test_dk_pr_fix_pending_review_helpers` runs the production action entrypoint
  in separate Python processes against a shared SQLite ledger and fake GitHub.
  It proves original rejection settlement, conservative ambiguity and fresh
  preparation; it does not exercise engine container mounts or qualify the
  installed `publication.yml` execution path.
- The pending-review classifier matches the exact 422 body reported
  in dk-workflows#260. Live conformance of that body needs separate
  authorization.
- Approval (#31), issue kinds (#32) and fork-CI approval (#35) are supported;
  see [publication entries](publication-skills.md#approval),
  [drafting entries](drafting.md#publication) and
  [CI entries](ci-skills.md#fork-workflow-approval).
- While analysis is [provisional](provisional.md), nothing is listed, prepared
  or dispatched.
- GitHub publication conformance needs separate authorization; these fixtures
  do not establish it.


A recovered `publication_proof` checkpoint checks its original intent and the
current remote effect once within that checkpoint callback. Artifact-backed
publication checkpoints also require that current validation. A later callback
performs its own fresh check; the local result never authorizes another write.
The `publication-checkpoint-current-read-once` unit component (15s) exercises a
real local publication journal and captured fixture service, with no engine or
network execution. It verifies one fresh capture per callback, false current
effects, foreign operation/input evidence, changed receipts and private-state
ownership refusal. This correction does not relax unfinished-claim freshness,
completion readiness or original uncertain-effect reconciliation.
