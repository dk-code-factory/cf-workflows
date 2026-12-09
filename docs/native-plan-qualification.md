# Native-plan qualification fixture

This fixture makes the compatibility inputs for
[Agent Workflow #480](https://github.com/dk-code-factory/agent-workflow/issues/480)
reproducible without changing the product's engine pin or historical source
witnesses. It qualifies a derived deterministic fixture, with its own recorded
source identity.

The current development builder independently pins the same engine source.
Its current package and integration gates remain separate from this archived
derived result. This fixture's original consumer base, compatibility patch,
manifest and qualification limits remain unchanged; its recorded pass does
not qualify the current consumer or any released toolchain.

## Exact inputs

The raw consumer base is `8e4fd87a887b703d373ef7407dfc68dbed62ba43`, tree
`1fbb13f39c4f9ba7822db9f30bd8712040b50496`. The runner requires a clean committed
descendant containing only the five qualification tooling/fixture additions
and their exact integration-catalog registration. Every other original path, mode and
Git object must still equal the reviewed base.
Later product changes require a newly reviewed fixture binding.

The derived fixture pins Agent Workflow
`4a743e8143761ed683509c52527d52a9b6c97221`, tree
`8cabb93287b572c20e25f0f10ffee39007b1b44d`, embedded version `0.2.20` and
all-source/mode fingerprint
`d41a780d51a51d3b1ff39b0685db5a8c8288e59fabce3abd032278608adcf037`.
This identifies development source; it does not establish a released or certified
engine combination.

The supplied engine clone is an object repository. The existing builder archives
the exact selected commit, verifies its archived bytes/modes and builds only
that archive. Its checkout HEAD and uncommitted work are not execution inputs.
Evidence directories must be outside both consumer and engine checkouts.

The checked-in [compatibility patch](../tests/fixtures/native_plan_qualification/compatibility.patch)
has SHA-256 `b4b73ac7f1d25f91e76b2c3d63e61c20e2b748528611427c22374138709fe1dc`.
The [manifest](../tests/fixtures/native_plan_qualification/manifest.json) records
each changed file's original and derived SHA-256. The runner binds the manifest
hash, validates every input before applying the patch, and checks the exact
changed-path set, output hashes and unchanged modes afterward.

## Compatibility diff

- Bind the derived builder/admission fixtures to the exact engine commit,
  fingerprint and embedded version; update the derived package descriptor and
  its closure hash.
- Match fake Codex `0.173.0` and Claude SDK `0.3.334` protocol metadata. No real
  provider is used.
- Supply repository requests for the already-existing `dk-issue` and
  `dk-commit-message` prospective entries. Their two-host additions make 24
  positive dispatches and 42 total positive/negative cases.
- Keep exact binding/checkpoint read-phase counts for the pinned engine in the
  supplied-skill/incoming-review fixtures. Helper execution, native session,
  independent-review and completed-recovery assertions remain separate. Match
  the pinned Claude refusal for unsupported catalog effort controls.

The patch changes no installed workflow orchestration, main-root harness,
deadline, helper execution or native-session assertion. The current scenario
requires 11 native sessions and 57 helper executions per original root within
3,600 seconds, plus root lookup, repeat dispatch, restart, discovery isolation,
source preservation and forbidden-effect checks. Existing null drafting-output
and foreign-proof/top-level-leakage refusal controls stay intact.

## Historical evidence boundary

[Agent Workflow #455](https://github.com/dk-code-factory/agent-workflow/pull/455)
records four passing roots and eight controller cleanups. Those results belong
to engine `14f8b6ff259b43baa83fe0d26e855675f8894e38`, consumer
`8192932570b518e377576a2d187f3ea07e622542` and retained overlay SHA-256
`0d32ee48304d209e9b3e5cdbe5f8cf0898e313a25f20154f7e2b20d016d406f2`.
They do not qualify this newer source.

At the raw consumer base, `workflows/main.yml` and the main fixture's
`reports.py`, `helper.py`, `controller.go` and `provider.py` are byte-identical
to that `8192932` baseline. Current selected-skill recovery helpers and the
bounded runtime JSON validator are also included in the new source closure.
Their presence must not be omitted when identifying the new candidate.

The historical consumer revision `152df53aba955aef359ea58440c77c894a70f580`
from [#310](https://github.com/dk-code-factory/agent-workflow/issues/310) is absent
from the current object database. Retained historical notes describe 10 native/
56 helper calls, with the earlier harness unavailable. A current 11/57 pass does
not prove equality with that graph or close its historical evidence gap.

## Run and retain evidence

Use the locked consumer test prerequisites, Node and the required Go toolchain
with cached modules. Set `PATH` to the intended Go compiler before running.
Use the preserved corrected-collector revision below in a clean consumer clone;
later main can contain changes outside this fixture's exact source binding.
Choose two new evidence directories outside the consumer checkout:

```sh
git fetch origin refs/pull/370/head
git switch --detach 3f03cc0a1a144b24160478ec1acec5d2cca4a4d0
python3 -B scripts/native_plan_qualification.py --agent-workflow "$ENGINE_CLONE" \
  --gate package --output "$EVIDENCE/package" --scratch-parent /dev/shm
python3 -B scripts/native_plan_qualification.py --agent-workflow "$ENGINE_CLONE" \
  --gate repeat --output "$EVIDENCE/repeat" --scratch-parent /dev/shm
```

`--gate prepare` validates and retains inputs without running the gate. Omit
`--scratch-parent` to use the platform's normal temporary directory. Scratch
directories are disposable and unique. The runner rejects existing evidence directories.

The ordinary gate runs `scripts/check_package_build.py` and retains its packages.
The repeat starts a fresh process running the original source-enabled package
unittest, with a fresh build and roots. Its wrapper copies the unchanged gate
summary to retain package/source digests; it does not replace the test's
assertions. Each prepared fixture records raw committed consumer SHA/tree,
runner/manifest/patch hashes and complete raw and derived file inventories.
Gate attempts record elapsed time and exception diagnostics when they fail.
Launched gates also retain their command, process status, log and generated
root/controller artifacts. Prelaunch failures can have no command, process
status or gate log. Failed attempts remain failed. The root proof does not record individual
root elapsed times; each root's bound is enforced by the unchanged monotonic
3,600-second assertion. The builder captures successful child-test stdout
internally; the retained outer log and root/controller records remain available.

Passing establishes only the exact derived deterministic scenario. It does not
qualify unmodified consumer main, the missing historical graph, live providers,
publication conformance or release readiness.

## Recorded outcome

On 8 December 2026, the ordinary package gate passed at consumer
`c90add7112482ef44373f4237b240a6ed285b00b`, tree
`5ca1b01132ebc7cee23428f0748e3552079f9cc9`. The independent repeat's original
source-enabled unittest passed. Its original collector failed to retain the
summary; that failed receipt is preserved. All four roots completed with 11
native sessions and 57 helper executions, and all eight controller cleanups passed.

Later collector/lifecycle corrections passed 38 focused controls, including
10 qualification controls. Exhaustive byte/mode comparison against both recorded
fixtures found five changed tooling/documentation/catalog files and 1,320 unchanged
files. All 14 projected targets, the compatibility patch, engine and existing
runtime/gate assertions remained identical. The corrected runner has no complete
end-to-end qualification result.

[Agent Workflow #481](https://github.com/dk-code-factory/agent-workflow/pull/481)
records the complete root, proof, cleanup, package identity and timing matrix.
