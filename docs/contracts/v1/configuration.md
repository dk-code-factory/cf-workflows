# Configuration contract v1

Back to the [contract index](README.md). `kind` is `configuration`. This contract
is the input to admission. [Structural admission](../../admission.md),
[semantic assessment](../../semantic.md) and
[acceptance reuse with configuration writes](../../acceptance.md) are implemented
as library operations.

## Required shape and resolution

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version`, `kind` | integer, string | `1`, `configuration` |
| `suite` | string | Exactly `cf-workflows` |
| `revision` | string | Observed store revision used for compare-and-swap writes |
| `scopes` | ordered array of objects | Each has `id`, `selector`, `options`, `permissions`, `prompts`, `skills`, `preferences` |
| `resources` | array of objects | Each has immutable `root`, normalized `path`, `sha256`, `purpose`, `owner` |
| `admission` | object | `structural`, `semantic`, `request_id`, `context_digest`, `resource_digest`, `capability_digest`, `evidence_refs` |

Selectors identify personal, repository, upstream, PR or invocation scope with
canonical stable identities; path selectors include explicit includes/excludes
and optional applicability conditions. Define option precedence as bundled suite
defaults, personal settings, repository settings, explicit upstream scope when
supplied, PR settings, then invocation-local options. Apply only matching scopes.
Within the same precedence, overlapping contradictory values require resolution,
not arbitrary order. Preserve explicit empty lists and null: an empty selected
plan means no tasks in that slot; null has only the option schema's declared
meaning and never silently restores an omitted task. Original additional user
instructions remain separate from behavior replacement and additions.
Preferences have no automatic priority winner; resolve contradictory applicable
instructions before admission. Omitted preference application modes default only
for new records, never reinterpret existing records after defaults change.
The implemented selectors and modes are described in
[configuration skills](../../configuration-skills.md#scoped-preferences).

Prompts include custom task text, reviewer text, finalizers, assessment/evaluation,
selection, reconciliation, reply/cleanup/commit policy, behavior replacements and
additions, completion instructions and all other prompt-bearing options.
Resolve transitive prompt/skill inputs, not just strings with recognized option
names. Missing resources, unknown options, invalid types, cycles, unsafe paths
and incomplete closures reject structural admission. Retain provenance for every
effective value.

## Entry identity and supplied skills

The 29 bundled `cf-workflows:NAME` entry points have suite/package and pinned
baseline identities in the [inventory](../../inventory.md). Their task names
select adapter assignments and admitted roles; they do not load skills. By
default every session loads no skills. A user may instead supply a skill for one
selected task occurrence through Agent Workflow's session-scoped skill input.
Host-installed Codex or Claude skills are unsupported and are never discovered.

A supplied skill record in saved or invocation-local `skills` has the following
complete input shape, implemented by
[`resolve_skill()`](../../../cf_workflows/admission.py) and bounded by the
[Agent Workflow #139 profile](../../skills.md#selecting-a-skill):

| Field | Required | Meaning |
| --- | --- | --- |
| `id`, `name` | yes | Configuration selection ID and unqualified portable skill name; `name` matches the entry's frontmatter |
| `root`, `path` | yes | Named resource root and normalized relative directory path; no symlinks |
| `sha256`, `files` | yes | Content digest of the canonical JSON `{path: sha256}` map, and the exact file list as `{path, sha256}` records; every file is pinned and the entry's transitive local Markdown closure is complete |
| `entry` | no | Fixed `SKILL.md`; omission has the same meaning |
| `arguments` | no | Literal argument string, empty when omitted, subject to the selected runtime profile |
| `children` | no | Explicit required-child declarations, empty when omitted; the supported profile permits at most one constrained Claude child and no Codex children |
| `model` | no | Literal pinned model name; optional in structural resolution and required by installed specialization |

The directory's only skill entry is top-level `SKILL.md`, whose frontmatter has
only `name` and `description`. The resolved snapshot retains the entry and every
file digest, derives selected `resources` from every other declared file, and
retains arguments, model when supplied and the complete profile-bound child
controls. Each child input has `name`, `prompt`, `description` and `resources`;
the profile fixes its tools, model inheritance, turn/call limits and foreground
execution. The [skill profile](../../skills.md) defines the exact bounds and
provider restrictions. Unknown record fields reject, including `qualified_name`,
`installed_version` and `host`; bundled entry/package identity is not metadata
for a supplied skill record.

Coordinator procedure, lifecycle, required passes and deeper-look instructions,
when present, remain in the exact captured `SKILL.md` and referenced resource
bytes. They are semantic assessment inputs, not additional typed fields or
implicit execution capabilities. Typed `children` declarations and runtime
controls still bound execution; source instructions cannot grant undeclared
children or other unsupported behavior. A procedure that exceeds the supported
profile cannot establish supported execution by importing its prompt text.
Structural resolution captures and validates these inputs without loading or
executing the skill. Semantic acceptance, engine loading and observed adherence
remain separate gates as described in [supplied skills](../../skills.md).

## Bootstrap, semantic admission and clarification

Bundled typed read-only discovery/default inspection may run before an accepted
configuration. It grants no substantive prompt execution or remote write. The
bundled configuration agent and its fixed transport contract form the bootstrap
boundary: user-selected replacement instructions cannot validate themselves or
weaken the admission rules. Resolve its actual supported native capability before
claiming a semantic attempt; no helper model launcher substitutes for the host.

Every custom prompt and selected skill passes structural checks and a fresh
native configuration-agent semantic assessment before acceptance or substantive
execution. Assessment consumes the exact original ask, all effective inputs,
permitted/required behavior, explicit prohibitions, relevant repository/host/user
instructions, earlier decisions and capability/resource bindings. Verdict is one
of `accepted`, `needs_clarification`, `rejected`, `blocked`; structural status is
`pending`, `accepted`, `rejected`. The configuration agent must explain concrete
contradictions/uncertainty with source references; acceptance is not a claim that
a model verdict can override prohibitions. Prompt text, selected skills and
validator verdicts cannot grant authority or waive a prohibition.

A durable `request_id` binds the exact ask and proposed changes to their observed
store revision and input/context/resource/capability digests. Retain questions,
answers and original native result references. Clarify through supplemental
instructions, a supported configuration change or rejection. Resume the same
request after interruption; reconcile an existing native claim before dispatch.
Once concrete intent and contradictions are settled, apply the exact admitted
revision without an additional routine approval step. Concurrent/stale revision
requires rereading/reassessment of affected inputs, not blind retry. Reconcile
uncertain writes by readback before a new write.

Reusable acceptance requires all relevant bindings to remain current, including
original instructions and consumed repository sources, effective configuration,
selected supplied-skill contents, bundled package/resource identities and required
capabilities. Refresh only changed dependencies; preserve completed unaffected
work, earlier decisions and consumed budgets. A different session is neither new authority nor new budget.

## Permissions

All remote-write permissions default false. Separate action keys are `push`,
`edit_pr`, `reply`, `resolve_thread`, `request_review`, `create_pr`, `create_issue`,
`edit_issue`, `post_findings`, `approve_fork_ci`, `rerun_ci`, `approve_pr`, `merge`.
An enabled setting is not a blanket dispatch grant. Each effect also requires an
accepted scoped authorization from an explicit request or saved authorized
policy, binding action, canonical target, actor, payload constraints and head
where applicable. Prohibitions and later narrower instructions remain effective.
An iteration, analysis task, selected finalizer, selection result or cached clean
review grants no additional write scope. Local edits, commits and history rewrites
also require their applicable user authorization, independently of remote writes.
PR approval, CI execution approval, deployment gates, CI success and merge are
separate. Merge requires current clean independent review/verification, exact-head
CI, satisfied repository requirements and no outstanding applicable user/team
review requests, including renewed requests after same-head approval. No setting
or direct merge request bypasses readiness. A separately explicit merge request
is retained across routed workflows under default no-automatic-merge settings;
no repeated confirmation is required merely because the workflow resumed.
