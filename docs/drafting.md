# PR descriptions, commit messages and issues

Execution now uses the installed workflows. Library-only runners and their
private stores are removed; see [Python runtime](python-runtime.md) for the
current execution boundary and breaking changes. Historical library examples
below describe the previous implementation.

`cf-workflows:dk-pr-description`, `cf-workflows:dk-commit-message` and
`cf-workflows:dk-issue` (#32) are thin entries over the shared workflow.
[`cf_workflows/drafting.py`](../cf_workflows/drafting.py) holds their presets
and admission. The procedure lives in `workflows/helpers/prfix/drafting.py`. The installed dk-pr-fix workflow runs the same procedure
for a pull request, and the plugin descriptor lists the three entries (see
[Installed workflow](#installed-workflow)). Nothing has run through a released
engine (see [What remains](#what-remains)).

## Entries

| Entry | Preset tasks | Adapter | Target | Accepted authorizations |
| --- | --- | --- | --- | --- |
| `dk-pr-description` | `describe-pr`, then `{stage: publication}` | baseline `describe-pr` | PR | `edit_pr` |
| `dk-commit-message` | `draft-commit-message` | bundled entry adapter | PR or repository | none |
| `dk-issue` | `draft-issue`, then `{stage: publication}` | bundled entry adapter | PR or repository | `create_issue`, `edit_issue` |

Each entry has three parts:

- A preset selection with explicitly empty `finalizers` and `reviewers`.
- The adapter procedure that the task runs: the admitted `leaf` role, the
  bundled read-only assignment and the helper operations `collect`, `draft`,
  `propose` and `publish`.
- The original role prompt and options from the pinned baseline. `config.json`
  and `prompts/default.md` are kept byte for byte; their digests match
  [the inventory](../baselines/inventory.json).

| Entry | Options (baseline defaults) |
| --- | --- |
| `dk-pr-description` | `template` (`null`), `update_title` (`true`), `update_body` (`true`), `fallback_sections` (`Issue`, `Fix`) |
| `dk-commit-message` | `subject_target_length` (72), `body_wrap_length` (72), `max_line_length` (80) |
| `dk-issue` | `template` (`null`), `labels` (`[]`), `assignees` (`[]`), `fallback_sections` (`Problem`, `Expected behavior`) |

A default run is admitted from bundled control text. It runs no validator
session and loads no skill. An invocation may add only `prompts`. Tasks,
finalizers, reviewers, permissions, unknown options, other authorizations and a
repository target for a description reject before the engine is contacted. An
accepted authorization also needs the configured permission.

The installed dk-pr-fix runs `describe-pr` and `draft-issue` occurrences
through the [installed drafting procedure](#installed-workflow). It runs
`draft-commit-message` only under the `dk-commit-message` entry, and it rejects
issue authorizations in every plan except the `dk-issue` entry.

## Evidence

`collect` is read-only. It never changes Git, the index or the remote:

- **Description.** The PR's base and head must be present in the checkout.
  Evidence is the `base...head` diff, the PR commits, the current title and
  body, captured linked issues and the bounded Decisions section of the body.
- **Commit message.** Git runs with optional locks, filesystem monitors,
  external diffs and lazy fetches disabled. Evidence is HEAD, the staged and
  unstaged patches, untracked paths, the configured Git identity, recent human
  commits, a commit template inside the checkout and verified commit-policy
  text from commit cleanup. Unresolved conflicts or no changes block. The
  binding also covers the whole patches and the untracked files' content, so a
  change past the text bounds or inside an untracked file makes the draft stale.
- **Issue.** Evidence is the exact ask, verified facts and, for an update, the
  current issue. Labels and assignees are verified against the repository
  listings. Requested ones take precedence over the configured defaults. A
  missing requested name blocks before any session. A missing configured name
  is left out with a note. An update changes labels and assignees only when
  they are requested.
- **All entries.** Every entry also gets the repository guidance and the
  governing templates. A configured `template` must exist. Otherwise the entry
  discovers `pull_request_template.md` (repository root, `.github/` or
  `docs/`) or `.github/PULL_REQUEST_TEMPLATE/*.md` for a description. For an
  issue it discovers `issue_template.md` or the Markdown templates and issue
  forms in `.github/ISSUE_TEMPLATE/`. An issue form's body labels are its
  sections. Callers supply facts as `{id, kind, text, url?}` with kind `fact`,
  `validation` or `reproduction`.

## Drafting

`draft` runs at most one engine-managed native session per call, through the
claim of its binding. The session gets the exact request, the role prompt, the
options, the evidence and the exact wording constraints. It uses read-only
tools, loads no skill and may not write or publish. The helper accepts a draft
only when all of these hold:

- Every claim cites known sources. A validation or testing section, or a
  `Tested:` line, cites a `validation` fact. A reproduction section cites a
  `reproduction` fact. Sections that are already in the current body belong
  to its author.
- Every `#N`, `GH-N`, `owner/repo#N` and issue or PR URL is named by the
  evidence. A closing keyword names a linked issue as `#N` or `GH-N`; one that
  closes an `owner/repo#N` or URL reference must already be in the current
  body. Code links are pinned to a full commit SHA.
- Public text has no `path:line` reference, no template comment and no
  generated-by banner or tool attribution.
- The draft follows the governing template, or the fallback sections when no
  template governs, in order. A left-out section is reported with a reason.
  When several templates exist, the draft names the one it follows.
- Every phrase that the request quotes appears verbatim.
- A disabled `update_title` or `update_body` field is not drafted, and the
  current value is kept. The current Decisions section is kept verbatim (up to
  trailing blank lines, which only the end of the body decides), and a
  description never adds one: `dk-pr-decisions` owns it.
- A commit message accounts for every changed path as included or excluded
  with a reason, and it names no other path. It applies the length fallbacks
  only without commit-policy text. It has no `#` lines. Its `Signed-off-by`
  names the configured Git identity, and every co-author is named by the
  evidence.

The installed run ledger retains draft claims and accepted reports. Content-addressed
artifacts hold the corresponding evidence and draft.

- **Unchanged inputs** reuse the retained draft with no session, also in a
  fresh session. When the current title and body equal the retained draft
  because it was published, the draft is still current.
- **A lost session response** reconciles through the same claim.
- **Inputs that return to an earlier state** draft anew: the claim binds the
  retained draft it supersedes, so a superseded draft is never reused.
- **A rejected draft** is retained and never redispatched. The next attempt
  gets a fresh claim, up to `1 + retries_per_task` attempts per binding.

## Publication

`propose` turns an accepted draft into one exact proposal. `publish` sends it
through the shared [exact-intent publication](publication.md) boundary with
`source_validator(ledger, name)`, which accepts only the current retained draft.
Without an effective permission, `propose` returns a private draft and nothing
is written.

- **Description.** One `edit_pr` with only the enabled fields that differ from
  the current PR. It is bound to the current head and target.
- **Issue.** One `create_issue` with the title, body and verified labels and
  assignees. With an issue number it is one `edit_issue` instead.
- **Commit message.** Never published or committed. `handoff(report)` gives
  the message and scope to the committing procedure that consumes it.

A draft records the fields it may write and the title and body it saw. A
description writes only its enabled fields that differ, so a disabled field is
never reverted. When a field the draft would write changed after the draft,
`propose` returns `stale` and nothing is prepared. After preparation, the
intent's baseline must also equal what the draft saw; otherwise `publish`
returns `stale` and the intent is never dispatched. Drafting again reads the
new text as evidence. After dispatch begins, the shared publisher refuses any
field changed since preparation.

The intent ID binds the logical run and the draft. A pending intent is only
reconciled from the service and never sent again. An applied one returns its
receipt with no write. Issue kinds share the journal, lock, audience and
receipts of every PR kind, so a PR run that both describes its PR and files a
follow-up issue keeps both intents in one journal. See
[issue kinds](publication.md#kinds-and-authority).

## Direct and composed use

`draft` accepts the entry's own preflight or any admitted shared plan that
selects the adapter exactly once, and runs the same procedure. The default
dk-pr-fix plan already selects `describe-pr`. A composed caller may pass the
entry options, checked against the same schema. A plan without the adapter
rejects.

## Installed workflow

The plugin descriptor lists the three entries. Each is a preset over
`workflows/main.yml` that passes its name as the `entry` input:

| Entry | Workflow | Tasks | Permission inputs |
| --- | --- | --- | --- |
| `dk-pr-description` | `workflows/description.yml` | `describe-pr`, then `{stage: publication}` | `edit_pr` |
| `dk-commit-message` | `workflows/commit-message.yml` | `draft-commit-message` | none |
| `dk-issue` | `workflows/issue.yml` | `draft-issue`, then `{stage: publication}` | `create_issue`, `edit_issue` |

`drafting.installed(name, ...)` admits a direct run through the shared dk-pr-fix
preflight with the preset at invocation precedence. It returns the entry
workflow's inputs with only the entry's own permission inputs. An invocation may
enable only those permissions. Entry options set by the invocation, and for
dk-issue the requested labels and assignees (`metadata`) and an issue number to
update (`issue`), are passed as `settings.drafting.<entry>`. A repository
target is admitted for the closed `dk-commit-message` capture described below.
Invocation prompts and other authorizations still reject before the engine is
contacted. `prepare` rejects a different stage shape, task or mode under an
`entry`, issue permissions or authorizations outside `dk-issue`, and
`draft-commit-message` outside `dk-commit-message`. Only the `dk-commit-message`
plan may start from a checkout with uncommitted changes, because those changes
are what it describes.

The public `dk-pr-description` run route retains this exact preset and the
original PR request. It accepts the existing description options and `edit_pr`
authority, with publication still requiring the original explicit authorization.
Its declared result is the exact typed `complete`, `ready` and `provisional`
outputs. Reentry and restored requests look up the original attempt before
reading current configuration or preparing another draft. A missing start
acknowledgment remains uncertain and cannot create a replacement attempt.

`installed-description-public` checks admission, permission and option boundaries,
result types and lost-response recovery. `installed-description-generated-hosts`
checks the generated Codex and Claude entry routes with scripted engine ports.
These source and scripted-port results do not establish native drafting or live
publication.

The helper side is
[`prfix/drafting.py`](../cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/drafting.py).
A drafting occurrence is an ordinary task occurrence (`task.yml`, `native.yml`):
one engine-managed session with the admitted `leaf` role and no skills.

- **Claim.** The assignment gets `drafting`: the evidence that
  [`collect`](#evidence) gathers for a PR target, the role prompt, the options,
  the quoted wording and the result contract. For a description the diff runs
  from the PR base to the checkout head, so unpublished controlled commits are
  described. The guidance is every `AGENTS.md` the capture binds. A missing
  requested label or assignee, a configured template that does not exist or an
  empty change set fails the claim before any session.
- **Accept.** The report returns its draft in `deliverables.draft` and proposes
  no operations. `check` applies the canonical result checks to it. A failure is
  a same-session report-contract correction, within the shared correction
  rounds. The installed helper owns the result checks; the focused policy suite
  keeps the two identical.
- **Reuse.** The claim's coverage binds the diff, the PR title and body without
  this run's own effects, the instructions, `AGENTS.md` and the settings. An
  unchanged occurrence reuses the accepted draft without a session, also after
  its own publication. A changed title or body, such as an author's edit, drafts
  again from the new text.
- **Publish.** The publication stage's listing (`publication_list`) adds the
  intent of each current accepted draft under an enabled and explicitly
  authorized permission: `edit_pr` with only the enabled fields that differ,
  `create_issue` with the verified labels and assignees, or `edit_issue`. A field
  changed since the draft lists nothing. The intent ID binds the logical run and
  the accepted report, so a retained intent is only reconciled. The intents use
  the shared journal, audience and receipts. A `dk-pr-decisions` section is then
  composed into a description body edit, so one intent writes the body.
  dk-commit-message lists nothing.

In a composed dk-pr-fix plan, `describe-pr` now returns a checked draft instead of
its own `edit_pr` operations, and `draft-issue` drafts privately because
dk-pr-fix accepts no issue authorization.

## Verification

[`tests/unit/test_drafting.py`](../tests/unit/test_drafting.py) uses disposable
repositories with and without PR templates, issue templates and issue forms. It
also uses a disposable drafting and run ledger per logical run, the fail-closed
fake engine of the configuration tests and the fail-closed fake GitHub of the
publication tests, with issue, label and assignee routes. Unscripted sessions
and unconfigured operations fail. Each case asserts sessions, transport calls or
writes. It covers:

- **Presets.** Baseline digests, presets, default runs with only a capability
  query, rejection of expanded presets, options and authorizations with zero
  engine calls, permissions, and the installed dk-pr-fix refusals.
- **Description.** A private fallback draft and unchanged reuse, template
  sections, fabricated and supported validation, disabled title, quoted
  wording, the kept Decisions section, an authorized edit with response loss
  before and after the effect and one write, reuse after publication, edits
  after the draft (stale, no write), a disabled title changed after the draft
  (kept), and a dk-pr-fix occurrence.
- **Unsupported claims.** Unknown and closing references, unpinned links,
  `path:line`, banners, template comments and unknown sources reject. The
  author's existing sections are kept.
- **Commit message.** Index, HEAD, refs and status are unchanged. Every path is
  accounted for. The cases also cover subject length, policy text, tool
  co-authors, signers, testing claims, unknown references, a lost session
  response and a composed occurrence.
- **Issue.** Verified, dropped and missing labels and assignees with listing
  counts, no live fallback, issue forms and reproduction evidence, creation with
  response loss before and after the effect, an identical existing issue, a
  label removed after preparation, an update with a concurrent edit, edits
  between the draft and preparation or inside preparation (stale, never
  dispatched, then re-drafted and published once), and one
  journal for a composed PR run. At unit level it covers issue payloads,
  permissions, repository plans and duplicate receipts.

[`tests/unit/test_dk_pr_fix_drafting.py`](../tests/unit/test_dk_pr_fix_drafting.py) drives
the installed helpers in-process, as `task.yml` and the publication stage call
them, on a disposable repository with a fresh state namespace and the
fail-closed fake GitHub of the publication-entry tests with issue, label and
assignee routes. It counts sessions and writes. It covers the claim evidence,
private drafts, reuse, unsupported claims and same-session corrections, a
repository template and quoted wording, an authorized description edit with
response loss before and after the effect, an author's edit after the draft, a
disabled title, a composed run with the Decisions section in one intent, a
commit message that changes no Git state, issue creation with verified metadata
and a lost response, a missing requested label, an issue update, the entry
presets and ownership rules, the installed preflight and the verbatim result
checks. Nothing starts an engine, provider or host or runs the YAML graph.

## What remains

- **Released engine.** The installed entries need native agent tasks and
  packaged execution (Agent Workflow
  [#129](https://github.com/dk-code-factory/agent-workflow/issues/129) and
  [#130](https://github.com/dk-code-factory/agent-workflow/issues/130)). Both are
  on its `main` (checked with `agent-workflow validate` and `plugin check` built
  from 8758775). The descriptor uses the
  [current development engine pin](packaging.md#current-development-engine-pin);
  these entries have no released runtime qualification here. All three inventory
  rows stay `not_implemented`,
  and `native_execution` stays `pending`. `plugin test` cannot run these entries
  because its fixture runner rejects container jobs ([packaging](packaging.md)).
- **Installed scope.** The executable installed entries draft for one pull request the
  actor maintains. The closed repository commit-message entry supports admission
  and capture only; execution remains held. Invocation prompts, caller-verified
  facts, linked issues and commit-policy text run only through the library
  procedure; an installed description treats the issues that a closing keyword
  of the current body names as linked, so a draft may keep that keyword.
- dk-commit-message drafts only. The baseline's "commit only when requested"
  is [`splitting.commit`](splitting.md#commit-on-request) (#34). It commits a
  draft only while `current_report` shows the draft is still current.
- The helper checks citations, references, sections, wording and metadata, not
  meaning. Real native-session judgment, user-supplied skills (#16, Agent
  Workflow [#139](https://github.com/dk-code-factory/agent-workflow/issues/139))
  and GitHub publication conformance need separate authorization.

The internal `drafting_prepare` compiler prerequisite accepts only a closed
repository commit-message request. It uses the original compiler and local
drafting context/readers without a PR identity, retains complete local inputs,
and binds the immutable plan in one existing protocol operations row.
The separate private drafting subject is mutually exclusive with the issue
subject; absent subjects preserve the ordinary PR compiler.

The internal closed repository target now uses the original retained claim,
native-acceptance, checklist/retry and accepted-report machinery for exactly
`claim`, `native_accept`, `check_prepare`, `task_status`, `coverage`,
`alignment_gate` and `completion`. Every successful checkpoint revalidates its
original assignment/native chain against current complete local inputs. Local
completion keeps `ready`, `clean_review` and `verified` false; it is a checked
private draft, not PR readiness. Unknown operations, publication and explicit
continuations remain refused before provider access.

Public repository execution, the complete original main/task graph qualification,
required custom/profile support, actual both-host native qualification and
repository issue drafting/publication remain owed. This internal component
does not enable the public repository entry.

Repository commit-message preparations retain their existing nullable protocol
run through backup, verification, and restore. Recovery recognizes only
the exact canonical drafting ownership row and complete immutable plan/raw input
associations; it neither reloads current source nor grants execution or readiness.


Retained repository drafting main routing
-----------------------------------------

The internal commit-message wrapper now carries its entry through the original
main request snapshot and preparation operations. Only the closed repository
request for dk-commit-message selects the existing local compiler. The original
cycle, stage, batch, group, task, native, checklist and retry graph is retained;
preparation replay still checks the complete initial capture and canonical owner.
Local completion retains the accepted draft with PR readiness fields false.

The focused helper tests use real Git, immutable artifacts and the canonical
ledger, with scripted native delivery envelopes. They do not execute the YAML
graph or qualify either generated host. The public installed repository entry,
required custom/profile semantics, repository issue publication and full original
graph/runtime qualification remain separate required work.


Repository commit-message public admission
------------------------------------------

The fixed `dk-commit-message` installed transport now admits and inspects the
closed repository request through the genuine semantic preflight, source and
role checks, and canonical package projection. Its checked entry options enter
that projection before the pure structural capture. The captured wrapper still
selects the complete original main graph; no PR identity is manufactured.

This component returns bound capture facts and private request inputs only.
`run`, durable workflow reservation and result outputs remain refused pending
the separate original completion proof, current-state and deadline work.
Engine-free tests use the real installed dispatcher and capture implementation
with explicitly scripted low-level pure ports. They do not qualify generated
host execution, native acceptance, custom/profile support or issue publication.


Original repository draft proof and read-only reader
---------------------------------------------------

Internal completion now carries a private original plan/operation/report proof
through the complete main graph and commit-message wrapper. Ordinary PR outputs
accept only an absent or null private field and retain their four public booleans.
The fixed original-source reader joins that proof to the canonical ownership row,
original completion artifact and current accepted native report, then returns only
that report's checked draft. No second acceptance ledger or standalone task graph
is introduced.

Its fresh Linux child applies actual Landlock write denial before opening the
original ledger. Read-only SQLite sees committed WAL while database, WAL, SHM and
artifacts retain their bytes and stable metadata. Missing auxiliaries, stale input,
foreign associations or unsupported kernel policy hold; no copies, checkpoints or
weaker fallback are used. Only the exact verified null character sink permits
writes for original Git reads. The component tests use genuine helper preparation
and acceptance with scripted native delivery; they do not execute a native session.

This is the producer and reader component only. The public repository transport
still refuses run and result activation; a caller carrying the original remaining
physical deadline, public reentry/recovery, the separate staged-request projection
correction, custom/profile support, issue publication and both-host native runtime
qualification remain required.


The fixed repository projection now stages exactly the original repository
request schema. It removes only the confirmed empty authorization object added
by the general PR projection, then recomputes the canonical request reference.
Nonempty authorization and effective writes still refuse before projection;
the original repository validator and general PR projection are unchanged.
The focused handoff test uses genuine host admission and request staging followed
by the original main snapshot operation, without a ledger, native session or run.


The installed repository commit-message run now uses the original main graph and
requires a live Linux caller deadline. A complete result contains a checked local
draft from the original accepted helper report, with `ready=false` and
`clean_review=false`; engine booleans alone cannot establish a draft. The fixed
captured reader validates the original plan/operation/report chain under kernel
read-only protection and observes committed WAL without changing DB/WAL/SHM.
Lost start delivery reconciles only the original lookup. Recovery retains the
original reservation and helper state, and missing read-only auxiliaries hold
until that same original helper reopens its retained ledger.

Finite scripted-port tests establish this source contract, including direct child
group stop/reap, not generated-host or native runtime qualification. Reaping a
Git grandchild on reader cancellation depends on the original dispatcher guardian;
a separate selected Go API conformance control remains required. Custom/profile
inputs, repository issue publication, both-host native execution and the complete
original workflow qualification remain separate requirements.

The bounded `repository-drafting-git-deadline` control starts actual Git and its
child under the fixed reader owner, then verifies that both stop and are reaped
within the same original caller end. This proves that reader boundary; the
original engine dispatcher guardian and complete native graph remain unqualified.

The internal `drafting_prepare` prerequisite can also prepare the original
`dk-issue` preset for a repository without a PR identity. It retains the exact
request, local templates and guidance, raw repository inputs and one canonical
preparation owner. The original publication stage remains present with no grants
or enabled permissions. Nonempty labels, assignees, update targets and custom
controls refuse until their provider-bound capture and lifecycle are implemented.

The original issue helper lifecycle now accepts a checked native draft through
its canonical owner and exposes the original completion proof. Its retained
publication stage lists no intents, recovers interrupted reads and rejects every
publication write. These component tests use scripted native delivery envelopes;
actual native and public host qualification remain required.

Typed recovery now preserves the repository issue preparation owner, original
raw inputs and accepted report through actual backup, verification and restore.
It reads no current source and grants no new execution or publication authority.

Repository issue public execution

The fixed installed `dk-issue` repository route now uses the original issue
wrapper, main snapshot/preparation, task acceptance and empty publication stage.
Its original completion proof reaches the same fixed Landlock reader within the
captured caller deadline. Entry and request digests must match; no PR identity
is fabricated and the result never asserts PR readiness. Public inspect/admit,
lost-response lookup, current-input refusal and actual backup/restore are covered
by `repository-issue-drafting-public-execution` and
`repository-issue-drafting-public-recovery` (30-second caps). Their prerequisites
are the compiler, lifecycle and typed recovery pieces above plus the original
repository public proof/deadline boundary. Engine/native delivery ports remain
scripted; generated-host/native/provider qualification, custom controls and
issue publication remain separate required work.

Canonical repository draft journals

A genuine generated-host run completed the original native draft but exposed
that closing the final helper removes WAL/SHM. The earlier port tests kept a
writer open and therefore did not establish the normal closed-helper case.
Repository preparation and execution now select a canonical rollback journal
through the original Ledger; ordinary PR stores keep their existing WAL mode.
The fixed reader accepts a pinned original SQLite rollback header only with no
journal/WAL/SHM present, and rechecks absence before returning. Mixed headers,
hot journals and a new auxiliary during the read refuse. WAL-format originals
still require the existing exact WAL/SHM pair. The reader opens the canonical
store with mode=ro under Landlock and creates no copy or immutable database.
Verified restore returns the same clean canonical representation, so reentry
needs no helper replay just to make auxiliary files.

`repository-drafting-canonical-journal` checks this boundary within 30 seconds,
with the original preparation/lifecycle/proof pieces as prerequisites. It uses
SQLite APIs present in the required Python 3.11 and 3.13 matrix.


The closed 1f3 authenticated offline description component now passes separately
on generated Codex and Claude packages. Each original PR draft ran one native
turn and nine real helper operations, retained the accepted diff-backed title
and body, and completed with `ready: false`. The original caller end bounded all
helpers. Original-root reentry, cold restart and generated read-only backup and
restore preserved the same 18-run family, claim and native/helper observations.
Only the read of an already-completed restored root received a new bounded
caller context; the original execution end stayed unchanged.

[`component-results.json`](../tests/fixtures/description/component-results.json)
binds the two roots, exact source/CLI/controller receipts, package snapshots,
retained failures and measured durations. The two initial fixture failures remain
historical: a private-context scope comparison and an expired caller context on
a completed-root observation. Their fixes add no execution allowance. These
results use scripted provider/GitHub and a local helper/container boundary;
released closure, live publication and stock-host acceptance remain pending.


The four `repository-drafting-engine-{codex,claude}-{commit,issue}` component
selectors now exercise generated hosts and the genuine original engine/native
lifecycle with the source-bound submitted393 tuple. Each requires one native
session, eight commit or nine issue helper executions, the fixed read-only
reader, original-root reentry, controller restart and actual generated-installation
backup/restore. Each retains a 180-second original root end and a 240-second piece
cap. The explicit component-only 30-second controller setup bound is separate
from the unchanged full-main 10-second gate. Native protocol responses and the
container boundary remain deterministic fixture ports; see
[the fixture scope](../tests/fixtures/repository_drafting/README.md). Final release
qualification still requires the frozen release tuple, custom/profile controls,
active engine recovery and separately authorized live-provider/publication work.
