# Sourced PR decisions and reconciliation

Execution now uses the installed workflows. Library-only runners and their
private stores are removed; see [Python runtime](python-runtime.md) for the
current execution boundary and breaking changes. Historical library examples
below describe the previous implementation.

`cf-workflows:dk-pr-decisions` is a thin entry over the shared workflow (#28).
[`cf_workflows/decisions.py`](../cf_workflows/decisions.py) holds the preset and
the adapter procedure. The installed workflow runs the same procedure through
its helper side,
[`prfix/decisions.py`](../cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/decisions.py)
(see [Installed workflow](#installed-workflow)). Neither has run through a
released engine (see [What remains](#what-remains)).

## Entry

The entry has three parts:

- A preset selection for the shared plan: the bundled `reconcile-decisions`
  task, then the shared `publication` stage, with explicitly empty `finalizers`
  and `reviewers`.
- The adapter procedure that the task runs: the admitted `leaf` role, the
  bundled `reconcile-decisions` assignment and the helper operations
  `collect`, `reconcile`, `handoff`, `draft`, `propose` and `publish`.
- The original role prompt, language-review prompt and options from the pinned
  baseline. `config.json` and `prompts/default.md` are kept byte for byte; their
  digests match [the inventory](../baselines/inventory.json).

| Option | Default | Check |
| --- | --- | --- |
| `reconciliation_prompt` | The baseline prompt | Nonempty text. A changed value becomes a `reconciliation` prompt for the adapter and goes through the shared [semantic assessment](semantic.md). |
| `language_review_passes` | `3` | Integer `1..3`. |
| `section_heading` | `Decisions` | Text without newlines, `#` or surrounding whitespace. |

A default run is admitted from bundled control text, so it runs no validator
session and loads no skill. An invocation may add only `prompts`. Tasks,
finalizers, reviewers, permissions, unknown options and a repository target
reject before the engine is contacted. The only accepted authorization is
`edit_pr`. It must also be enabled by accepted configuration, and a configured
`edit_pr` prohibition rejects it. A `behavior_replacement` prompt for the adapter
replaces the role prompt and suppresses the reconciliation prompt.

Composition: `dk-pr-fix` already selects `reconcile-decisions` by default.
`reconcile` accepts either preflight result and runs the same procedure, so
direct and composed reports have the same shape. A plan without the adapter
rejects. `handoff(report)` is what dependent tasks consume: the settled
commitments, exclusions and pauses, unresolved contradictions, blocking
questions and the result reference they bind.

## Sources

`collect` turns the PR capture, any captured linked issues, the exact request
and the user's recorded gate answers into sources. Each source has a durable
identity (`pr-body`, `comment:<id>`, `review:<id>`, `inline:<id>`,
`issue:<n>`, `issue-comment:<n>:<id>`, `instruction:request`,
`answer:<id>`), its URL when public, the SHA-256 of its exact text and its
discussion order. Pending reviews are skipped. The request and the answers are
private. The request is ordered by when it was issued: the ledger fixes the
fingerprint of each discussion source present at the run's first reconciliation.
The request comes after that unchanged discussion and before any later or
since-edited source, so a later user comment or edit outranks it. The PR's
advised and selected alternatives follow (`alternatives:<scope>:<decision>`,
private, [alternatives](alternatives.md#installed-workflow)). Gate answers come last.

The helper assigns authority; the session cannot raise it:

| Authority | Source |
| --- | --- |
| `user` | The request, gate answers, and comments by the configured immutable `accounts` |
| `maintainer` | `OWNER`, `MEMBER` or `COLLABORATOR` association |
| `participant` | Any other person |
| `bot` | A `Bot` account or a `[bot]` login |
| `advisory` | An advised or selected alternative of the PR's alternatives analysis |

An advisory source never settles, excludes or resolves a decision by itself.
The installed helper reads it from the PR's alignment records, and a new or
refreshed choice changes the occurrence's binding, so the reconciliation runs
again. The record of an alternatives occurrence composed in the same plan is not
a source: its inventory consumes this reconciliation
([composition](alternatives.md#installed-workflow)). The helper carries these sources into the reconciliation context.

The PR body's current decision section is a record, not a source. It is given to
the session, but it cannot settle, restore or revise a decision, and it is not
part of the reuse binding. So publishing the section never invalidates the
result it came from.

## Reconciliation

`reconcile` runs at most one engine-managed native session per call. Its
assignment carries the exact request, the role prompt, the effective
reconciliation prompt, the language-review prompt and limit, configured
requirements and prohibitions, all sources, the published entries, the
subjects, the retained decisions and the previous result. It loads no skill,
uses read-only tools and may not write or publish.

The session returns decisions, contradictions, questions and a language-review
record. The helper accepts the result only when all of these hold:

- Every decision cites known sources. A `settled` decision cites a `user` or
  `maintainer` source; suggestions, bots and the published section alone are
  proposals. Only a `user` source excludes or pauses a decision, and a pause
  keeps its revisit condition.
- A contradiction is resolved only by a `user` source at least as recent as every
  source it involves, including the sources of the decisions it names. An older
  agreement, a maintainer's role or a recommendation never resolves it, and the
  current request outranks earlier discussion.
- A decision that was excluded or paused is settled again only by a user source
  that is later than the exclusion's sources and is itself new or changed. The
  unchanged request or an unrelated new comment cannot revive it.
- An unaffected retained decision or contradiction changes only by citing a
  changed or new source, and every affected one is returned.
- The language review used at most the configured passes and stopped at the
  first unchanged pass.
- The result has no other fields, so it cannot propose operations.

The report keeps `settled`, `proposals`, `excluded`, `paused` and `contested`
decisions apart, with `unresolved` and `resolved` contradictions. A decision
named by an unresolved contradiction is `contested`, never settled. Unresolved
contradictions and blocking questions open one engine input gate per result and
set `dependent_work` to `blocked`. A waiting gate returns with no session. A lost
gate response is reopened from the retained result.

## Reuse and refresh

The installed run ledger retains reconciliation claims. The per-run
`.reconciliation.sqlite` store retains results and clarification answers.

- **Unchanged.** The binding covers the governing inputs and every source
  fingerprint (identity, authority, author and text). An unchanged binding
  reuses the retained result with no session, also in a fresh session.
- **Changed sources.** An edited, new or removed source makes the decisions that
  cite it, the contradictions over them and every unresolved contradiction the
  subjects of one session. The other decisions are retained verbatim.
- **Changed governing inputs.** A changed task, prompt, option other than the
  heading, requirement, prohibition, account list or agent refreshes the whole
  reconciliation, with the previous result as history.
- **Claims.** The claim binds the request and the binding. A lost session
  response reconciles to the original result. A rejected result is retained and
  never redispatched; the next attempt has a fresh claim, up to
  `1 + retries_per_task` attempts per binding. Inputs that revert to an earlier
  binding get a fresh claim against the latest result, since the earlier one is
  no longer current.

## Publication

`draft` changes only the bounded section of the PR body. The section is the one
heading that equals `section_heading`, up to the next heading of the same or a
higher level; several such headings block. CRLF bodies are matched without their
carriage returns; text outside the section keeps its original line endings, and
the section uses the body's own. Each settled decision that cites a public user
or maintainer source is rendered with its public source links and a stable
marker; an HTML comment opener (`<!--`) in its text is escaped, so the text
cannot forge another entry's marker. Others are withheld, so a private request cannot reach the body through
a public question. An existing entry of a decision the user excluded or paused,
or one that a settled decision supersedes, is removed. Contested, unmanaged and other entries are kept verbatim, and nothing
outside the section changes.

`publish` uses the shared [exact-intent publication](publication.md) boundary
with an `edit_pr` intent. The plan from `publication_plan` enables `edit_pr`
only when the permission is effective, and `source_validator(ledger)` accepts
only the current retained result. Without that, `propose` returns a private
draft and nothing is written. `propose` and `publish` take the same linked
`issues` as `reconcile`, so issue sources keep their authority and links. The intent ID binds the logical run, the result
and the heading. A pending intent is only reconciled from the service, never
sent again; this also holds when the body already shows the effect.

## Installed workflow

The plugin descriptor lists `dk-pr-decisions` with the entry
[`workflows/decisions.yml`](../cf_workflows/workflows/dk-pr-fix/workflows/decisions.yml).
It calls `main.yml` in fix mode with the preset: `reconcile-decisions` and the
shared `publication` stage, empty `finalizers` and `reviewers`, the bundled
adapter and only the `edit_pr` permission input. `decisions.installed(...)`
admits a direct run through the shared `dk-pr-fix` preflight and returns those
inputs. Non-default `language_review_passes` and `section_heading` go to
`settings.decisions`. The installed workflow does not run the shared semantic
validator, so it rejects a custom reconciliation prompt and invocation prompts;
`dk-pr-fix` selects
the same adapter by default, so a composed run uses the same helpers.

The occurrence is an ordinary task of kind `decisions` that runs as one native
session per claim. The helper side does the procedure's work:

| Step | Helper | What it does |
| --- | --- | --- |
| Claim | `app.prepare_claim`, `decisions.context` | Collects the sources as above: PR body outside the section, comments, reviews, inline comments, the exact request and recorded answers. This run's own exact effects are removed first. Assigns authority from `accounts` and association. The source bound follows capture's own page bound, so every discussion the run captured is reconciled whole. Adds the retained, affected and changed decisions, the prompts and the result contract to the assignment. |
| Binding | `decisions.binding` | The claim fingerprint binds the discussion, request and repository guidance, settings (the capture's digest of the run's options, so `accounts` too), the agent definition and recorded answers. A changed `accounts` list starts a new claim that refreshes every subject. It does not bind the diff or head, so a fix commit alone reuses the retained result in any later session. |
| Accept | `app.accept`, `decisions.check`, `decisions.retain` | Applies the checks above to `deliverables.decisions`. A failed check is a contract error, corrected in the same session within the shared bound. A report that proposes operations fails the same check and is corrected the same way. The merged result is recorded under the claim before the claim completes. |
| Handoff | `decisions.handoff` | Fix and description occurrences get `assignment.decisions`: commitments, exceptions, proposals, contested decisions, unresolved contradictions, blocking questions and the result reference. Their fingerprints bind that reference, so a refreshed reconciliation reruns them. A writing occurrence does not start while dependent work is blocked. |
| Clarify | `reconciliation.yml`: `decisions_gate`, `input/wait`, `decisions_answer`, `task.yml`, `decisions_status` | Runs after the stage that holds the occurrence. A blocked result opens one engine input gate whose evidence identity is its claim. The answer is recorded once and becomes the newest user source. A new claim then reconciles the contested subjects with it. `decisions_status` fails the stage while dependent work stays blocked. |
| Publish | `publishing.publication_list`, `decisions.compose` | Only under an enabled and authorized `edit_pr`, and only from the current result. If another accepted report lists a body edit (such as `describe-pr`), that one intent carries the section. Otherwise one `edit_pr` intent changes only the section of the current body. The shared stage prepares it, gets the independent audience verdict and reconciles a lost response from the service. The run's own section edit is not new discussion, so it starts no session. |

Prepare puts `decisions` on the tasks stage that holds the occurrence. It rejects
a second occurrence, a fix or description occurrence in the same parallel group,
and invalid `settings.decisions`. The record is a versioned SQLite file per
logical run (`runs/<sha256(logical_run)>.reconciliation.sqlite`) with the
results, the request baseline and the answers ([recovery](recovery.md)).

For a plan that selects decisions, the installed helper captures closing linked
issues with two matching, complete observations of the same GraphQL query. It
admits at most eight issues, each with at most 100 comments, and a 128 KiB
aggregate evidence bound. Repository, PR, issue, comment and actor identities
remain bound to the observed PR head. Incomplete, changed, cross-repository or
oversized evidence blocks reconciliation; a plan without decisions makes no
linked-issue query. Rejected results use the shared same-session correction
rounds.

## Verification

[`tests/unit/test_decisions.py`](../tests/unit/test_decisions.py) uses a disposable
repository and state directory, a disposable ledger per logical run, the
fail-closed fake engine of the configuration tests (durable gates,
claim-reconciled native sessions, scripted validator sessions) and the
fail-closed fake GitHub transport of the publication tests. Unscripted sessions
and unconfigured operations fail. Each case asserts transport calls, sessions,
gates or writes. It covers:

- **Preset.** Baseline digests and options; a default run with only a
  capability query; preset, permission, option, authorization and target
  expansion; `edit_pr` without permission or under a prohibition; a custom
  reconciliation prompt accepted and rejected by the shared validator; and a
  behavior replacement.
- **Reconciliation.** Distinct settled, proposed, contested and excluded
  decisions; a waiting gate with no session; a user answer that refreshes only
  the contested subjects; unchanged reuse in a fresh session; a later request
  that governs an earlier agreement; a later or since-edited user comment that
  outranks the request; an excluded agreement that a later maintainer comment, the unchanged
  request or an unrelated comment cannot restore; edited, removed and linked-issue sources;
  a changed requirement; lost session and gate responses; and unsupported
  results, which are never recorded.
- **Publication.** A private draft without authority; a section update that
  preserves the rest of the body, withholds decisions without a public user or
  maintainer source and removes superseded and paused entries; a CRLF body; contested entries kept verbatim; response loss before and
  after the effect with one write; a superseded result and an ambiguous section.
- **Composition.** A `dk-pr-fix` occurrence with the same report and handoff,
  and a plan without the adapter.

[`tests/unit/test_dk_pr_fix_decisions.py`](../tests/unit/test_dk_pr_fix_decisions.py)
drives the installed helpers in-process, as task.yml, reconciliation.yml and
the publication stage call them. It uses a disposable state namespace, the run
ledger and reconciliation record, and a fail-closed fake GitHub transport that
counts writes. It counts every claim that would dispatch a reconciliation
session. It covers:

- **Entry.** `decisions.installed` maps onto `workflows/decisions.yml`, accepts
  only `edit_pr` and the baseline prompt, and passes the heading and passes as
  settings. The YAML preset, descriptor row, stage and clarification jobs.
- **Reconciliation.** Helper-assigned authority; a bot-only settled decision
  corrected in the same session; distinct settled, proposed and contested
  decisions; a blocked writer and a failing status; one answer, replayed and
  conflicting deliveries; a refresh of only the contested subjects; an older
  user comment that cannot outrank a later maintainer; and released handoff.
- **Reuse and refresh.** A fix commit in a fresh session reuses the result; an
  edited comment refreshes only the decision that cites it; an unaffected
  change and an omitted subject reject; a later user comment governs the
  request; an answer recorded during the turn rejects the report; a changed
  `accounts` list refreshes every subject; a discussion over 256 sources is
  reconciled whole.
- **Composition and publication.** A dependent description reruns after a
  refresh; no write without `edit_pr` permission and authorization; one section
  write that withholds the private request, reconciled after a lost response and
  never relisted; a description body edit that carries the section in one
  intent; and a stale result that lists nothing.
- **Parity and prepare.** The installed checks and section draft give the
  library's verdicts; the stage marker, one occurrence, no parallel dependent
  and checked settings.

[`tests/unit/test_dk_pr_fix_linked_issues.py`](../tests/unit/test_dk_pr_fix_linked_issues.py)
adds bounded scripted GraphQL reads to real local Git, capture, claim and
reconciliation stores. Its `installed-decisions-linked-issues` catalog piece
checks source refresh and removal, authority and chronology, interrupted
acceptance, source-count bounds and unchanged decision reuse after a fix push.
These are installed helper checks; they establish no native judgment, public
host execution or live GitHub conformance.

The public `cf-workflows-admission` envelope now supports `phase: run` for
`dk-pr-decisions`. Its dedicated transport selects the existing
`workflows/decisions.yml`, with one bundled reconciliation occurrence and the
publication stage. Only the existing `edit_pr` authority can be effective.
The installed entry's existing heading and language-pass options reach the
captured inputs; custom prompts and supplied skills still refuse. The shared
workflow lifecycle retains its original scope, package, private request and
configured identity before one start. Reentry and application-state restore
look up that attempt before mutable configuration or installation preparation.
Missing originals and changed requests remain held.

The `installed-public-decisions` catalog piece has a 30-second limit and needs
the captured workflow-result API and shared public-workflow reservation/recovery
contracts. Its scripted-port tests use real package staging, source checks,
request files and backup/restore. They cover both generated host package shapes,
the default and authorized edit projections, original-attempt recovery,
foreign restored presets/permissions and invalid or unreadable results. They
do not execute the reconciliation helper, native session or publication.

The separate `installed-decisions-recorded-engine` selector exercises the
default public entry with actual native execution and installed helpers on
both generated host packages. It uses the reviewed source-bound main-controller
fixture: production controller, executor, worker, result and helper code run,
while the container boundary invokes the real helpers locally and GitHub and
the Codex app-server provider are scripted. It is not container/image or live
provider conformance. One user-sourced decision must survive acceptance and
private retention without `edit_pr` permission or any publication effect.
The original root, native claim, report and helper results must remain after
suite-state backup, deletion, restore and an owned controller restart.

This E2E selector has a 420-second limit and a 120-second original-root bound
per host. Its cold controller readiness bound is 30 seconds; the full-main
fixture keeps its original 10-second default. It requires the immutable source-bound `CF_PLAN_ENGINE`,
`CF_MAIN_CONTROLLER` and independently supplied
`CF_MAIN_CONTROLLER_RECEIPT_SHA256`; optional `CF_MAIN_ARTIFACTS` retains actual
identities and cleanup evidence. `CF_SUPPORT_ENGINE_TUPLE=engine393-v1` selects
the explicitly fixed #393 source component, projecting its exact `0.2.19`
engine metadata into the owned staged package closure. The suite's engine pin
and release qualification stay unchanged. The default tuple checks the current
package-build pin. Select directly with `PYTHONPATH=tests:. python3 -B -m
unittest -v test_installed_decisions_engine.InstalledDecisionsEngine`; the
unit/component piece runner refuses E2E selectors.

## What remains

- The installed workflow runs the procedure as an engine-managed native session
  only through a released engine that ships Agent Workflow
  [#129](https://github.com/dk-code-factory/agent-workflow/issues/129) and
  [#130](https://github.com/dk-code-factory/agent-workflow/issues/130). The
  `input/wait` gate needs the engine's durable external input. The descriptor
  uses the
  [current development engine pin](packaging.md#current-development-engine-pin);
  released runtime qualification remains pending. No local controller
  or launcher stands in. The inventory row stays `not_implemented`.
- The public transport and helper procedure still need qualification against
  the final released engine and package closure on each host. The bounded
  source component above does not qualify live native judgment, authorized
  publication or the real container runtime.
- The helper checks recency and authority, not meaning. Real native-session
  judgment, a user-supplied skill (#16, Agent Workflow
  [#139](https://github.com/dk-code-factory/agent-workflow/issues/139)) and
  GitHub publication conformance need separate authorization.
