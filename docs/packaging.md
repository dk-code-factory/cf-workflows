# Plugin descriptor, resource closure and runtime prerequisites

cf-workflows has one plugin project: the dk-pr-fix installation root,
`cf_workflows/workflows/dk-pr-fix/`. Agent Workflow's shared toolchain builds
the Codex and Claude packages from it. That toolchain is merged on Agent
Workflow's `main` but not released (see
[What remains blocked](#what-remains-blocked)). This repository checks in no
generated package and has no hand-maintained substitute: no host manifests,
launchers, catalogs or archives. Releases publish the generated dual-host ZIP
after the development check
[builds the packages from the unreleased source](#reproducible-builds-against-unreleased-source)
and verifies reproducibility. The release gate checks its checksums, ZIP and
payload against the tagged source closure. See [installation](installation.md).
Package publication and runtime qualification are separate. A numbered version
requires the verified package; it does not make the workflows runnable or
certified. Runtime qualification remains blocked.

## Current development engine pin

The descriptor and development builder pin published Agent Workflow candidate
`57df9e58f77bc056882a8135f023fdcdcc73d874` (embedded version `0.2.15`), Git tree
`29b18d16543734027a1b2ba0ddba850d3eab1585`. Its canonical all-source/mode
fingerprint is `f16e795450cbe9fbf46f5e957b94f47867040a51568f7cc49e7593e95a7d2f5a`.
The candidate is [PR #380](https://github.com/dk-code-factory/agent-workflow/pull/380),
stacked on the compilation prerequisite in
[PR #379](https://github.com/dk-code-factory/agent-workflow/pull/379); it is not a
merged engine release. Its complete tree equals the tested diagnostic source,
with the prerequisite and exact current-main inputs retained. The fingerprint
uses the full sorted stage-0 index-line release recipe, including executable
modes; a separate path-sorted inventory digest is not the canonical fingerprint.

The source retains completed native `StepReuse` provenance and prior-step
bindings from #378, the duplicate helper-bundle verification speedup from #377,
and succeeded-native history reads from #376. It adds bounded fixed startup
phase diagnostics without changing startup calls, validation, recovery or
readiness deadlines. Inherited current-main guards and complete workflow,
profile, assignment and native contracts remain present. The diagnostics do
not identify a retained runtime failure's cause or establish a measured speedup.

One canonical CLI and keyed static guardian bundle has been built from this
exact candidate. The retained build-only result is 6.268883 seconds, three Go
build calls, no produced-output execution and completed owned-child cleanup.
The CLI SHA256 is `e32465096d84c00976f91b0e2c409ba2cbf9acf0fd886a17c6916480322627c8`;
its key is `ceef4ed06d9eaadad35902bf8d45def9fa221b15bf379165a9e947cec9a7c114`.
The bundle key is `11b966d3b9706e87fa00a8b735ceda254414145e9aa9b6bd2b2a1f88112bbd98`.
These identify actual static build artifacts, not controller/provider execution,
image compatibility, supported profiles, public completion or runtime qualification.
There is no build/pull fallback or automatic activation. A runtime proposal must
independently bind the current CF source, exact artifacts and original clocks.

Prior shipping, A, committed-WAL audit and failed B evidence retains its actual
CFb2fa/AW892 source and status; earlier CF014a/AWebde and preceding receipts remain
historical. The failed original authority is preserved and is not reused,
restored or promoted by this pin. Fresh separately authorized shipping, G3 and
remaining public/component boundaries are still required. The A cold-controls
consumer names the same candidate, without claiming that its actual selectors
ran on it. Broader supported profiles, public execution and complete issue12/16
qualification remain separate. No historical receipt is relabeled.

## Descriptor

[`plugin.yaml`](../cf_workflows/workflows/dk-pr-fix/plugin.yaml) uses Agent
Workflow's version 1 descriptor format, as defined in agent-workflow PR #135
(`docs/PLUGIN_AUTHORING.md`):

- `name: cf-workflows` and `version: 0.1.1` are the suite identity from
  [sources.json](../baselines/sources.json). The plugin version is independent of
  the engine version.
- `engine-version: 0.2.15` matches the exact development candidate source
  `57df9e58f77bc056882a8135f023fdcdcc73d874`, as recorded
  [above](#current-development-engine-pin). Release and runtime qualification
  remain pending; the pin claims no support.
- `hosts: [codex, claude]`. Host selection is independent of the execution
  provider that `agents.yml` selects.
- `skills` lists the inventory rows with an installed workflow: `dk-pr-fix`
  (`workflows/main.yml`), `dk-pr-review` (its [review-mode preset](review.md)
  `workflows/review.yml`), `dk-pr-iter` (its [routing entry](review.md#installed-entry)
  `workflows/iter.yml`, which runs one of those two), the three [feedback entries](feedback-skills.md)
  (`workflows/feedback-read.yml`, `feedback-address.yml` and
  `feedback-reply.yml`, which fix their task selection over `main.yml`), the
  [publication entries](publication-skills.md) `dk-pr-publish` and
  `dk-pr-review-post` (`workflows/publish.yml` and `workflows/review-post.yml`),
  the [prose presets](prose.md#installed-workflow) `dk-plain-english` and
  `dk-asd-ste100` (`workflows/plain-english.yml` and `workflows/asd-ste100.yml`),
  the [decisions preset](decisions.md#installed-workflow) `dk-pr-decisions`
  (`workflows/decisions.yml`), the
  [reviewer entries](reviewer-skills.md#installed-workflows)
  `dk-pr-reviewers-run`, `dk-code-simplify` and `dk-pr-approvers`
  (`workflows/reviewers-run.yml`, `workflows/code-simplify.yml` and
  `workflows/approvers.yml`), the
  [drafting presets](drafting.md#installed-workflow) `dk-pr-description`,
  `dk-commit-message` and `dk-issue` (`workflows/description.yml`,
  `commit-message.yml` and `issue.yml`), the
  [splitting presets](splitting.md#installed-workflow) `dk-commit-split` and
  `dk-pr-split` (`workflows/commit-split.yml` and `pr-split.yml`), the
  [configuration presets](configuration-skills.md#installed-workflow)
  `dk-repo-onboard`, `dk-config` and `dk-preferences` (`workflows/onboard.yml`,
  `config.yml` and `preferences.yml`, over `workflows/configure.yml`), the
  [CI entries](ci-skills.md#installed-entries) `dk-ci`, `dk-ci-approve` and
  `dk-ci-flakes` (`workflows/ci.yml`, `ci-approve.yml` and `flakes.yml`), and the
  [alternatives presets](alternatives.md#installed-workflow)
  `dk-issue-alternatives`, `dk-pr-alternatives`, `dk-alternatives-review` and
  `dk-pr-review-alternatives` (`workflows/issue-alternatives.yml`,
  `pr-alternatives.yml`, `alternatives-review.yml` and
  `pr-review-alternatives.yml`).
  Each `SKILL.md`, such as
  [dk-pr-fix's](../cf_workflows/workflows/dk-pr-fix/skills/dk-pr-fix/SKILL.md),
  holds the developer-owned instructions. They state that the plugin is not
  runnable and list the prerequisites below. The shared toolchain adds the
  generated invocation and recovery guidance.
- `resources` declares the files that the workflow closure does not reach:
  `LICENSE`, `agents.yml`, `closure.json` and `request.example.json`.

## Resource closure

[`cf_workflows/package.py`](../cf_workflows/package.py) checks a plugin root.
It writes nothing.

1. It validates the descriptor with the upstream schema 1 rules: exact fields,
   identities and exact semantic versions, unique skills, local workflow paths
   inside a `workflows/` directory, and contained resource paths. It also requires both hosts. The parser accepts
   only the block-style subset this descriptor uses.
2. It collects the declared closure: each `SKILL.md`, whose frontmatter name must
   match its binding; the local reusable-workflow closure from each skill's
   workflow; the helper paths declared under `files:`; the agent definitions
   under `definitions:`, which must be YAML that admission accepts; and the
   declared resources. A called workflow must declare `on.workflow_call`.
   `files:` and `definitions:` must use block form, since the scanner reads no
   flow values. Remote or unsupported references, path traversal, missing
   files, invalid UTF-8 and symlinks reject.
3. The installed files must be exactly that closure. An undeclared file rejects,
   even when `closure.json` is regenerated to include it. So do non-UTF-8 names,
   names that collide after NFC normalization and case folding, Python bytecode
   and special files. A checked-in
   `.codex-plugin`, `.claude-plugin`, `.agents`, `plugin.json`,
   `marketplace.json` or `compatibility.json` rejects, because the toolchain
   generates them. The files must also match `closure.json`.
4. The closure digest is a SHA-256 over each path, content digest and executable
   bit. Location, ownership, timestamps and read-only modes do not change it.

The scanner reads only the reference forms these workflows use and rejects any
other. The engine's own step actions `agent/run` and `input/wait` reference no
plugin file. It is a consistency check of the toolchain's inputs, not a packager. The
upstream `agent-workflow plugin check` is authoritative. The
[build check](#reproducible-builds-against-unreleased-source) runs it from
unreleased source; it is supported only once released.

`python3 -B -m cf_workflows.package` prints the check and the inventory status
as JSON, and exits 1 on a diagnostic. The status:

- rejects a descriptor skill that is not an inventory row, and a plugin name or
  version that differs from the suite identity;
- lists each skill with its inventory parity status (currently
  `not_implemented`);
- reports runtime qualification as `releasable: false` with its blockers: the
  missing engine release,
  the non-runnable suite, every listed row without implemented parity, and the
  [acceptance matrix](qualification.md#release-readiness) blockers (pending live
  procedures, no verified combination, rows without native evidence). Package
  blockers describe observed gaps against the pinned development source. A
  capability shipped and consumed in that source leaves the package's missing
  capability list; released-engine qualification stays a separate blocker.
  Editing the inventory cannot establish qualification or remove that release
  requirement.

Adding a skill to the descriptor needs an inventory row and its installed
workflow. Listing a skill does not claim parity or support.

## Runtime prerequisites

[`cf_workflows/prerequisites.py`](../cf_workflows/prerequisites.py)
`check(repository=..., deployment=..., writes=..., ci_timeout_seconds=...)`
checks the prerequisites inherited from the portable example. `deployment` is
the parsed `agents.yml`. Each check is `ok`, `missing` with guidance, or
`blocked`:

| Check | Requirement |
| --- | --- |
| `python` | Host Python 3.11 or newer |
| `git` | Git on the host PATH |
| `repository` | A self-contained clone with a real `.git` directory: not a linked worktree, submodule or link; no object alternates; not shallow |
| `commit_identity` | For writing plans, a repository-local `user.name` and `user.email`; helper containers do not see global Git configuration |
| `deployment` | `agents.yml` passes structural admission, including a real digest-pinned `execution.image` |
| `container_runtime` | The configured runtime (`docker` by default) on PATH |
| `helper_image` | The pinned image is already present locally and contains Python 3.11 or newer, Git, `gh` and `sleep` |
| `run_timeout` | `controller.run-timeout` of at least `2h` and at least the CI window; the engine default `30m` is too short |
| `engine` | Always `blocked`: no verified exact-engine download path exists yet |
| `state_mount` | `ok`: the installed helper workflows declare the `ledger` persistent-state resource at `/cf-workflows-state` ([Agent Workflow #149](https://github.com/dk-code-factory/agent-workflow/issues/149), merged upstream). This reports the declaration; the separate `engine` check still blocks supported execution until a release exists. |

The check reports guidance; it never repairs anything. It runs only `git config
--local --get`, `IMAGE image inspect` and, for an image that is already present,
`run --rm --pull=never --network none` to list the image's tools. It never logs
in, reads or refreshes credentials, builds, pulls or loads images, installs an
engine, uses an engine found on PATH, grants write authority or writes to the
checkout or installation. Remote writes stay disabled: [preflight](dk-pr-fix.md)
rejects every authorization and effective permission.

The GitHub credential reaches helpers only through the run's declared
`github_token` secret reference. Provider authentication belongs to the
configured runtime. Setting up either is a manual step.

## Verification

[`tests/test_package.py`](../tests/test_package.py) checks two read-only copies of
the plugin root under paths with spaces and with different timestamps. They
yield the same report and closure digest, and the closure equals `closure.json`
plus the manifest itself. It also covers invalid descriptors, undeclared,
unreachable, missing, linked, colliding and bytecode files, hand-maintained
manifests, skill name mismatch, remote references, helper traversal, flow-form
helper and agent lists, called workflows without `workflow_call`, invalid UTF-8,
Unicode normalization collisions, native agent formats, a manifest mismatch, executable modes, unknown inventory rows,
foreign identities and blockers that inventory edits cannot remove. Its
`PackageBuild` cases drive the [build check](#reproducible-builds-against-unreleased-source)
with a scripted fake toolchain that records every invocation and fails any
unconfigured command. They inject a failed `plugin check`, a non-reproducible
report, undeclared, missing and altered payload files, an entry point without
the developer instructions, a generated descriptor that declares other files, an
incomplete checksum list and an incomplete ZIP, and assert the check and build
counts for each.

[`tests/test_prerequisites.py`](../tests/test_prerequisites.py) uses disposable
repositories under paths with spaces: a complete clone, a linked worktree, a
shallow clone and a clone with alternates. A fake host scripts PATH, image
inspection and the tool listing, and any other command fails without a live
fallback. Each case asserts invocation counts, that nothing in the checkout
changed, and that no command pulls, builds, loads, logs in or authenticates.

The relocated execution smoke test is in [dk-pr-fix verification](dk-pr-fix.md#verification).
It runs the installed helpers from a read-only copy, which now includes the
descriptor, against a separate checkout that contains no workflow definitions.

## Reproducible builds against unreleased source

[`scripts/check_package_build.py`](../scripts/check_package_build.py) is a
development check of the first acceptance criterion, identical packages with no
undeclared resources, against the exact development source recorded above:

```sh
python3 scripts/check_package_build.py --agent-workflow /path/to/agent-workflow
CF_AGENT_WORKFLOW=/path/to/agent-workflow python3 -m unittest tests.test_package -v
```

It reads the exact `TOOLCHAIN_COMMIT` (`57df9e58f77b`, the published
Agent Workflow candidate recorded above) from a local clone with `git archive`, never
fetching, checking out or changing the clone. It builds `cmd/agent-workflow`
offline (`GOPROXY=off`, read-only modules), so the Go toolchain and module cache
must already be present. The check verifies every archived path, Git blob and
executable mode against that commit, hashes them in upstream release-builder
index order, and records the exact commit, clean archive and source fingerprint
through the engine's own build metadata fields. It repeats source verification
after compilation. This is an intentionally recorded development build, not a
published release or certified artifact. Then it:

1. copies the plugin root twice, read-only, under different paths with spaces
   and with different timestamps;
2. runs `plugin check --json` and `plugin test --json` on each copy and requires no diagnostics;
3. runs `plugin build` on each copy, with the targets in different orders
   (`codex,claude` and `claude,codex`) and different umasks;
4. requires `SHA256SUMS`, the ZIP, `build.json` and the whole output trees to be
   byte-identical, the checksums to cover exactly the build output, and the ZIP
   to hold exactly the marketplace tree (the payload plus both host catalogs);
5. requires the runtime payload, minus the generated assets
   (`.codex-plugin/plugin.json`, `.claude-plugin/plugin.json`, `plugin.json`,
   `compatibility.json`, `scripts/agent-workflow` and
   `scripts/engine_bootstrap.py`), to equal `closure.json` and the files it
   lists. Each file ships byte for byte with its executable bit, except
   `plugin.yaml`, which the toolchain regenerates with the same identity and a
   resource list of exactly the payload, and each `SKILL.md`, which must start
   with the developer instructions before the generated guidance.

It prints a JSON summary with `released: false`, the fixture case count and the package digest: the
exact toolchain source has no qualified released artifact here. Add `--output /new/build/directory` to
retain the verified output after both builds and all closure checks pass. CI
retains it for version tags and the release job publishes its ZIP and build
report as development assets. The
`tests/test_package.py` case that builds the real CLI is skipped unless
`CF_AGENT_WORKFLOW` names the clone. This verifies unreleased upstream source
only. It is not a supported or released toolchain and installs nothing or runs any live operation.
Publishing its package does not remove any runtime or acceptance
blocker.

## What remains blocked

Agent Workflow
[#130](https://github.com/dk-code-factory/agent-workflow/issues/130) (packaged
execution and shared verified engine setup),
[#131](https://github.com/dk-code-factory/agent-workflow/issues/131)
(`plugin build`), [#132](https://github.com/dk-code-factory/agent-workflow/issues/132)
(`plugin check` and `plugin test`) and
[#133](https://github.com/dk-code-factory/agent-workflow/issues/133) (release
validation) are merged on its `main`, so they are no longer listed as missing
capabilities. Recorded development source `63c5cde219c7` also shipped #149–#152
and synthetic fixture secret bindings (#187).
It also ships synthetic read-only task admission and typed controller receipts
(#188), plus supplied-skill admission and durable evidence (#190). Package
verification consumes these fixture boundaries; broader supplied-skill profiles
and per-entry qualification retain their own issue scope. Native-plan reports
and bound execution (#191), plus the generated dispatcher hook (#193), are now
source capabilities too. Their #226/#227 extensions admit classified native
input controls and expose scoped bound sessions, narrow results/receipts and
durable gate reads. Development builds stage the canonical runtime and wire the
bounded public `dk-config` explanation procedure through the generated host
dispatcher; other entry procedures retain their own integration requirements.
The pin also delivers effect-free installed preflight
([#237](https://github.com/dk-code-factory/agent-workflow/issues/237),
[#239](https://github.com/dk-code-factory/agent-workflow/pull/239)). The
[bounded installed route](installed-dispatch.md) consumes it before configured
controller inspection. Its real-package fixtures establish pure structural
inspection; real native execution and broader installed qualification remain
pending.
The pin includes the loader correction for duplicate JSON keys
([#245](https://github.com/dk-code-factory/agent-workflow/issues/245),
[#248](https://github.com/dk-code-factory/agent-workflow/pull/248)) and keeps the
scheduler live during dispatcher admission
([#247](https://github.com/dk-code-factory/agent-workflow/issues/247),
[#249](https://github.com/dk-code-factory/agent-workflow/pull/249)). The SDK policy
and skill profiles remain bound to Claude SDK `0.3.332` and Codex `0.172.0`.
One packaging gate remains:

- **Engine release qualification.** No released artifact has been qualified for
  this exact development source and consumer package. The `0.2.15` version alone
  does not identify the required tree; setup and supported runtime evidence
  remain pending.
The checked-in `fixtures/smoke.yaml` contains 41 cases. It retains all 34 prior
cases: 32 admission rejections and two helper recovery successes. Rejections
cover required inputs for 26 entries, policy admission for three configuration
entries, a valid PR request with no required secret, and valid explanation inputs
on two runtimes without the explicit synthetic profile. Admission now
requires that profile even for a Claude fixture; it discovers no SDK.

Four added success cases execute the unchanged configuration presets under
`runtime: claude-sdk` and
`native-policy-profile: fixture-local-claude-read-only-v1`: configuration explain,
configuration proposal, preference proposal and onboarding. Each scripts one
schema-valid business result and a separate `task-policy` receipt with an exact
empty native-tool grant. Model output includes forged `tool_policy` metadata to
prove that only the separate typed receipt can reach verified workflow output.
Each case reopens SQLite and resumes the completed graph with one execution and
one retained session. The package verifier checks the recovered mode output's
receipt against the original transcript's worker, invocation and session hash,
plus a nonempty durable task-attempt ID and its formatting flag. Three rejection
cases supply no receipt, a broader grant or a foreign session and reach `needs_attention`.

The synthetic profile is never accepted by the production Python policy checker.
These cases execute engine control flow without the configuration host procedure,
semantic validator, configuration writer or any provider process. Completed-run
recovery establishes no interrupted two-turn continuation. The upstream runner
separately tests that continuation; its native transcript does not expose typed
input, so these fixture reports cannot attest delivery of the assignment bytes.

Two success cases execute the unchanged installed `approvers.yml` graph with
its supported explicit empty recipient override. Each supplies an authored fake
`github_token` and scripts three action-v1 helper responses: `snapshot_request`,
`approvers_collect` and `approvers_check`. The override skips native selection.
The first case reopens SQLite and resumes the completed graph, validates all
three retained checkpoints and keeps the execute count at three. The second
loses the first scripted helper response, reopens the store and reconciles that
completed effect before the remaining calls; the execute count stays three.
The engine performs actual admission, secret forwarding through reusable calls,
workflow data flow, dependency/condition evaluation and action-journal recovery.

The fixture runner supplies response data at the declared container boundary.
It executes no Python helper, container, host credential discovery, provider or
GitHub operation. These are `fixture-control-flow` results, not installed host
entry reachability, helper implementation conformance or native/live acceptance.
All 29 host entries still need consumer integration of #191 and #193 plus the
actual suite runtime bundle.
Configuration-policy fixture execution and completed-run recovery are now
covered. Package verification also runs five generated supplied-skill cases over
a disposable copy of a real specialization: Codex selected/sibling success with
completed recovery, three rejected evidence variants, and Claude catalog-effort
rejection before dispatch. These cases preserve the original graph and
content-addressed specialization; only the disposable fixture inputs change.
Helper implementations keep their separate Python tests. No runtime status is promoted.

`scripts/check_acceptance.py` follows each installed workflow graph to derive
fixture requirements and subtracts capabilities delivered in the exact pinned
source. Required secrets still derive #187 and read-only definitions derive
#188 as requirements. Both capabilities are consumed from this pin and imply no
missing fixture API. The release and host-entry gaps apply to every row
([qualification](qualification.md#consumer-integration-blockers-per-row)).

Package verification additionally runs four internal assessment cases against
the static validation/clarification graphs. Temporary descriptor bindings live
only in a disposable copy, alongside all 41 shipped cases; they are not public
skills or release payloads. This gate runs after the five supplied-skill cases
and before retained build output is copied. It checks internal schema, controller
receipt and durable-gate recovery, while installed host dispatch and independent
assessment API qualification remain pending.

Four additional internal configuration cases exercise the three static mode
leaves using host-binding inputs, synthetic controller receipts and completed-run
recovery. Their temporary descriptor bindings exist only in a disposable copy,
which still runs all 41 shipped cases. This gate follows the five supplied-skill
and four internal assessment cases and must succeed before retained build output
is copied. Static configuration resources ship in the checked closure, while
public skill bindings and the four legacy graph bytes remain unchanged. These
checks establish no public-route inspection, installed host dispatch, per-role
admission attestation or native/live qualification.

The fourth source-enabled gate runs four incoming-review supplied-skill cases,
after the five PR-fix supplied-skill, four assessment and four configuration
cases. They stage the real incoming-review specialization, then script two
reviewer sessions and an independent verifier through its unchanged entry graph.
Only the selected reviewer receives skill evidence. Recovery checks three
stored sessions, remaining budgets, seventeen dispatches and the selected
reviewer identity; ordinary-reviewer/verifier retained identity mappings remain
unverified. Invalid selected evidence stops before the sibling and verifier.
Failure or timeout of this gate prevents build-output retention. The source
payload and its 41 shipped cases stay unchanged; scripted helper/provider
responses establish no installed-host or live-review support.

The fifth source-enabled gate runs eleven captured native-plan
inspections on that recorded CLI: a literal read-only plan and its replays,
definition-change invalidation, same-provider reader/writer selection, unchanged
parameterized assessment/configuration leaves, model/turn overrides, invalid
fractional turns and runtime-dependent controls with and without an envelope.
The literal plan receives source/build-bound
structural evidence with no execution authority or checked runtime. The suite
leaves admit with their supplied classified inputs. An envelope can bind an
explicitly pending runtime branch without admitting its future occurrence;
missing that envelope rejects the same unresolved controls. Inspection
uses stdin with absent workspace/home/state roots and no executable search path.
This gate runs before output retention, with failure and timeout coverage.

### Staged host runtime

The standard build stages the canonical `cf_workflows/*.py` sources and pinned
bootstrap data beneath the declared host dependency root, with a captured source
record for local installation checks. It adds the public `dk-config` host binding
and regenerates the staged resource closure. The repository project remains
checkable without generated runtime files, and workflow bytes stay unchanged.
Legacy workflow fixtures retain their exact bytes under
`testdata/workflow-fixtures` in staged packages. Their 41 synthetic control-flow
cases run on the original project separately: direct admission of a
host-controlled skill correctly rejects. Both relocated build copies derive
from the same staged inputs. Generated
`dispatchers/dk-config.json` must exactly match the expected host manifest with
the toolchain's normalized file and directory modes.

A sixth required gate invokes the [bounded installed route](installed-dispatch.md)
through both generated host packages with the recorded engine. It performs 14
public dispatch scenarios across three tests, including supported inspection,
broader-tool rejection, duplicate-key rejection and valid JSON neighbors. No build is retained before all seven source-enabled gates pass.
This structural fixture adds no native/live or released-engine qualification.

A seventh required gate runs installed explanation sessions through both host
packages, the production controller and a scripted SDK protocol bridge. It
checks completion, unchanged re-entry and controller restart with the original
run and one provider turn per host, plus cleanup of an automatically restarted
controller after a fixture failure. Node is required; the bridge imports only
standard modules and uses synthetic authentication. Failure, timeout, missing
tests or skips prevent output retention. This adds deterministic session and
recovery evidence, without real SDK/provider or released-engine qualification.
