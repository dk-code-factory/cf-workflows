# Testing small pieces

`scripts/test_piece_catalog.py` plans independently selectable test groups. It
parses test sources without importing them or executing their tests, decorators,
engine commands or package gates. A test group is a selection boundary, not a
claim that the containing feature is complete.

```sh
# Inspect the default unit groups without running them.
python3 -B scripts/test_piece_catalog.py --list

# Produce one explicit plan for a runner.
python3 -B scripts/test_piece_catalog.py --piece package-descriptor --json

# Inspect integrations without running an engine.
python3 -B scripts/test_piece_catalog.py --tier integration --list

# Inspect engine components deliberately; this still runs no tests.
python3 -B scripts/test_piece_catalog.py --tier component --list

# Check that every current concrete test ID is assigned exactly once.
python3 -B scripts/test_piece_catalog.py --check

# Verify fast catalog checks independently from the import-only oracle.
python3 -B -m unittest -v tests.test_test_piece_catalog.Catalog
python3 -B -m unittest -v tests.test_test_piece_catalog.DiscoveryOracle
```

Repeat `--piece` to select several groups. `--tier` restricts the selection; a
conflicting piece and tier, unknown ID, empty selector, missing test or duplicate
coverage fails with exit status 2. With no selection, the plan contains only
`unit` groups. `--tier e2e` is an explicit planning operation, never an implicit
extension of the default plan.

The checked-in catalog is `tests/pieces.json`. Its plan format is:

```json
{
  "schema_version": 1,
  "pieces": [
    {
      "id": "package-descriptor",
      "tier": "integration",
      "selectors": ["test_package.Descriptor"],
      "timeout_seconds": 30,
      "requires_engine": false
    }
  ]
}
```

Selectors are explicit unittest classes or methods; module prefixes are rejected.
Homogeneous classes may use a class selector; mixed classes use method selectors so selecting their unit
methods cannot activate another method's whole package gate. The catalog checks
local TestCase inheritance using Python's C3 method resolution order, including
concrete inherited method IDs. Noncallable shadows such as `test_method = None`
remove inherited methods. Local mixins and local class-method aliases can be
resolved without importing them. Unknown test ancestry is rejected even when a
class has no methods of its own; unknown test/setup bindings and inconsistent
inheritance also fail instead of dropping coverage. The AST index supports the
repository's static test classes; dynamically generated tests need an explicit
indexing extension before they can be represented safely.

The indexed filename pattern matches unittest's default `test*.py`, including
names such as `testextra.py`. Nested test directories must contain `__init__.py`
at every level below the test root; other matching layouts are rejected rather
than indexed differently from discovery.

The supported declaration subset is deliberately static: module-scope classes,
resolvable local bases/mixins, directly declared methods, literal noncallable
shadows and resolvable local class-method aliases. Class control flow and
test/lifecycle-hook tuple or list unpacking are rejected. Conditional or nested
module class declarations are rejected; classes inside functions remain local
fixtures and are not added to the module test inventory. Non-test helper
unpacking is retained as an unknown binding, so aliasing it into a test or hook
also fails. Module fixtures must be direct function declarations: imports that
bind those hook names and wildcard imports are rejected. Class-scope imports
are also rejected. Direct or inherited `runTest` is indexed only when unittest
would use its fallback because no callable `test*` methods exist; an unknown or
noncallable fallback binding is rejected.
Each module class name and each root name used by a class base may be bound only
once in module scope. Duplicate class declarations, later assignment/import or
other static rebinding are rejected; the index does not model historical class
objects retained by an already declared child. Function-local bindings do not
rebind those module names.
Module bindings that shadow builtin base names `object` or `BaseException` are
rejected explicitly, including local classes and imported aliases.

Unknown ancestry is rejected for every indexed module class, including a child
with no methods of its own. The only audited non-TestCase external helper bases
are `prfix.publication.Publication` and `prfix.capture.GitHub`, declared in
`cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/publication.py` and
`capture.py`. Their source is checked before exemption: each must remain one
plain base-less, undecorated class with ordinary methods/docstrings and no test,
`runTest` or lifecycle declaration. A new base or unsupported class declaration
also fails that guard. The builtin `BaseException` supports the existing local
interruption fixture; these exceptions do not permit arbitrary unknown bases.

Requirements include literal engine opt-ins in class decorators, test bodies,
`setUpModule`/`tearDownModule` and all six synchronous/asynchronous class lifecycle
hooks. Both positional keys and literal `key=` arguments in `os.getenv` and
`os.environ.get` are recognized. Hook requirements are conservatively combined across the MRO so a
cooperative `super()` call cannot hide its parent's engine. This can defer an
override that does not call its parent. Test factories, `exec`, monkeypatching
and other arbitrary runtime test generation are outside this declaration
contract; they need an explicit indexing extension and review before adoption.
The source index is not an interpreter or a proof about arbitrary Python code.

When adding a method to an existing class selector, that method is included
automatically. Adding a class, removing a selected method or changing a method's
engine requirement requires updating the catalog. Run `--check` after either
source or catalog changes: unassigned, missing or multiply assigned IDs fail.
The focused selftests check these cases against synthetic sources and validate
the actual checked-in catalog. This source coverage check does not run the
catalog's selected tests.
One independent selftest also compares the index with unique IDs from a bounded
unittest discovery subprocess. That oracle imports test modules with engine
opt-ins cleared and private home/temp directories, then flattens IDs only. It
never runs cases or lifecycle hooks; the planner itself remains import-free.
The oracle has its own `test-piece-discovery-oracle` integration piece. Supported
Python 3.11 CI exceeded its former nested 10-second import-only limit, so real
discovery now has a 20-second child budget. A two-second synthetic negative
control verifies that runtime-only IDs are detected. The parent piece remains
30 seconds, leaving headroom for indexing and process setup; this budget
correction does not claim a performance gain or change any E2E limit.

## Unit and integration selection

`tests/unit-tests.json` lists concrete methods reviewed for isolation, including
setup, inherited fixtures and helper calls. A mocked engine alone does not make
a test a unit test. Tests that create a real repository or database, stage a
package, start a process or exercise a persisted workflow belong to integration.
The current unit inventory is deliberately conservative; other engine-free tests
remain covered by integration until their isolation is reviewed.

Write field, schema, identity, copying, policy and size-limit permutations against
the production rule using in-memory values. Replace only an I/O boundary, such
as a retained-record reader or session-result port. Do not run an accepted
workflow to obtain a fixture for these checks, or mock the rule being checked.
Keep valid-input cases alongside rejection cases so a broken fixture cannot
make every test pass by failing early. `test_selected_semantic_rules.py` applies
this pattern to projection associations, original/revised input markers,
planning identities, validator results and sealed constructors.

Integration tests cover publication, persisted state, source changes, recovery
and the connection between these rules and the workflow. Keep representative
failure-propagation checks there; additional field permutations belong with the
isolated rule tests. Changing a tier label alone does not remove fixture cost.

Engine scheduling, native session lifecycle and generic engine recovery belong
to agent-workflow. Test this package's request mapping and interpretation of
engine responses through narrow ports. Actual engine execution belongs in the
explicit component and E2E selections.

Build unit inputs as explicit in-memory values at the production rule's read
boundary. Do not obtain them by running an accepted workflow, staging a package
or importing an integration fixture. Keep the real validator, parser and policy
decision; replace only the reader, command or result port. Test counter and
deadline decisions with retained values and a controlled clock, and reserve real
database tests for persistence, atomicity and restart behavior. The admission,
semantic, drafting and checklist-history rule modules demonstrate this split.
Unit checks can be verified with file access, subprocesses, sockets and SQLite
connections forbidden during execution, after importing their code dependencies.

New engine-free methods default to integration. To classify one as unit, add
its exact concrete ID to the inventory and update its catalog piece. New methods
on a unit class do not inherit unit status, and an inherited method with a new
concrete class ID must be reviewed separately. Stale IDs, duplicate IDs and
engine-dependent IDs in the unit inventory fail catalog validation. Mixed
classes and groups must use separate method selectors for each tier. Piece IDs
are retained where possible, including historical IDs beginning with `unit-`;
the `tier` field determines selection.

Run each suite explicitly, retaining outputs outside the checkout:

```sh
test_results=$(mktemp -d)
python3 -B scripts/test_piece_catalog.py --tier unit --json > "$test_results/unit-plan.json"
python3 -B scripts/run_test_pieces.py --plan "$test_results/unit-plan.json" --jobs 1 --report "$test_results/unit-report.json"
python3 -B scripts/test_piece_catalog.py --tier integration --json > "$test_results/integration-plan.json"
python3 -B scripts/run_test_pieces.py --plan "$test_results/integration-plan.json" --jobs 1 --report "$test_results/integration-report.json"
```

Direct `unittest discover` still finds all tiers and is not a unit-only command.

## Tier boundaries

| Tier | Intended boundary | Selection rule |
| --- | --- | --- |
| `unit` | Isolated parsing, policy, codecs and validation with in-memory inputs and mocked ports | Default; reviewed concrete IDs in `tests/unit-tests.json` |
| `integration` | Multiple real components, package staging, local Git/SQLite, filesystem, processes and recovery with fake external ports | Explicit local tier; automatic separate CI suite; no engine opt-ins |
| `component` | Cold CLI inspection or one bounded native leaf/minigraph using a verified engine | Explicit piece or tier; record the engine identity before execution |
| `e2e` | Whole main, whole package gate, full recovery or broad composition | Final explicit qualification after required component evidence |

Unit and integration plans exclude `CF_AGENT_WORKFLOW` opt-ins, the pinned full-package gate and
`test_recovery.EngineIntegration`. A runner must clear inherited
`CF_AGENT_WORKFLOW` and `CF_*_ENGINE` variables for unit and integration children. The currently
bounded component fixtures use `CF_PLAN_ENGINE`; a selected fixture must receive
the verified engine through its own opt-in. Planning does not verify or invoke
that engine.

Initial classification conservatively retains the installed session, semantic,
configuration and recovery engine classes in E2E until their native leaves or
minigraphs have explicit independent selectors. A fresh controller alone does
not make a small minigraph E2E. The assessment, configuration, review-skill and
skill-specialization fixtures currently execute a copied plugin root containing
many fixture cases. Their `CF_ASSESS_ENGINE`, `CF_CONFIG_ENGINE`,
`CF_REVIEW_SKILL_ENGINE` and `CF_SKILL_ENGINE` opt-ins therefore remain E2E until
narrower execution is extracted separately. The source-only `CF_AGENT_WORKFLOW`
checks also remain deferred until they can consume a separately verified source artifact.
The pinned persistent-state source check and `EngineVocabulary` use `git show`
only, so their deferred entries have `requires_engine: false`: a source checkout
is not an executable engine requirement. This explicit source-only annotation
must be reviewed if those checks gain runtime work.
Engine-free oracle classes in those modules remain independently selected
integration groups unless a concrete method is in the reviewed unit inventory. A planned future test
class must not be added as an existing selector before it exists in this
checkout.

Two installed-session components now select one generated host each:
`installed-session-leaf-codex` and `installed-session-leaf-claude`. Both use the
scripted local Claude SDK protocol; the Codex target identifies its generated
host package, not a Codex provider. Each builds and relocates that host, enters
the real installed `dk-config` dispatcher, and executes the unchanged
`workflows/configure-explain.yml`: one controller, run, worker, message, native
session and SDK turn, with no output repair. They inspect the controller's typed
structured receipt and durable invocation records. They do not reopen, restart
or repeat the completed request. The original both-host recovery E2E class and
its selector remain unchanged.

Before execution, check the narrow source/selection contract without an engine:

```sh
python3 -B -c 'from tests.installed_session_component import check_contract; print(check_contract())'
python3 -B scripts/test_piece_catalog.py --piece installed-session-leaf-codex --piece installed-session-leaf-claude --json
```

Each component has a 45-second local work deadline inside its 60-second piece
cap, reserving time for real engine stop and owned foreground process cleanup.
The scripted bridge expires after eight seconds. Each case creates fresh host,
workspace and user state, verifies the current engine version/source fingerprint,
and emits an `INSTALLED_LEAF_RECEIPT` with source, binary, Node, host, SDK fixture,
inputs, runtime-state and typed-result identities, counts, duration and cleanup.
Cleanup always sends a bounded stop request to the unique workspace's current
owner, including when the original foreground leader has exited. A deterministic
local socket-owner regression checks this replacement-owner path after an
assertion failure without an engine or provider. Only reserved direct process
groups receive signals; read-only leftover checks
fail the case instead of signalling discovered process IDs. These components
establish installed execution against a controlled protocol, not live-provider
or whole-workflow qualification.

The catalog's 30-second unit/integration, 60-second component and 5,400-second E2E limits are
initial caps, not measured runtimes. Pure checks should take seconds and bounded
engine checks tens of seconds. Record actual test IDs, outcomes and durations;
split slow cases instead of treating a larger timeout as a speed improvement.
Skipped, absent, timed-out or failing required tests do not establish success.

## Unit grouping and fixture boundaries

Cheap method groups from one class are combined within a 30-second piece by
adding their existing timeout budgets. Explicitly referenced group names and
component/E2E selectors remain separate. Every concrete test ID still appears
exactly once in the catalog. Individual methods remain selectable directly
through unittest; new inexpensive checks should normally use a class selector
instead of introducing another process per field permutation.

Native checklist history field checks build one genuine predecessor chain per
class, validate the unchanged observation, then copy and injure that observation
at the native validator boundary. They share no mutable ledger with integration
cases. Fresh-state formatter, transaction, source-fence and recovery scenarios
continue to exercise the complete operation.

Completed workers release their private caches and temporary fixtures as soon
as the owned process group has stopped and their test outcomes and bounded logs
have been copied into the report. Launch failures release their private work
directories too. Disk use therefore tracks active workers rather than the
number of completed pieces.

## Private Python caches

Each runner piece starts with its own `PYTHONPYCACHEPREFIX`; nested Python helpers
inherit that prefix and `PYTHONDONTWRITEBYTECODE=1`. First-party source therefore
does not read ignored checkout bytecode, including same-size edits that preserve
the integer source timestamp.

Before startup, the runner copies existing normal stdlib cache entries for a
fixed list of startup modules into that private prefix and makes each copy
read-only. It probes those paths directly, without traversing interpreter trees;
optional stdlib tests, tools and unrelated modules add no scan or copy work.
Each optional cache copy is limited to 1 MiB. Other Python modules compile from source.
This avoids recompiling trusted interpreter code on every helper startup without
sharing mutable cache files between pieces. Both resolved source and cache paths
must remain in the actual interpreter's stdlib locations and outside the checkout.
Site/dist packages are excluded. Cache entries come from normal stdlib locations,
not from an inherited `PYTHONPYCACHEPREFIX`.
If an optional stdlib entry is absent, unreadable or oversized, Python compiles
its readable source without writing a cache. Optional metadata and path-resolution
errors also skip seeding. An input read failure or size limit
removes any partial copy; failures to create or protect the private destination
remain errors.
External interpreter contents retain their existing trust boundary; the copies
do not establish dependency provenance. Receipts record the cache-policy version
and stdlib locations, selected source paths and copy-size limit; random private
cache paths remain outside reusable context.

## Delivery order

Each deliverable below belongs in a separate small PR. Independent work may run
concurrently in isolated worktrees and processes.

1. S01: catalog, safe default tier and source coverage checks (this change).
2. S02: bounded parallel processes and complete per-test timing/outcome receipts.
3. S03: fast CI lanes and explicit deferral of long E2E gates.
4. S04: immutable, verified build-once engine artifacts for component checks.
5. S05: reuse exact fresh per-test acceptance receipts; run only missing IDs.
6. S06: independent upstream metadata lookup speedup with a focused benchmark.
7. S07: explicit host/scenario component selectors and bounded setup helpers.
8. S08: pure qualification proof aggregation from exact reports.

S01/S02 and S06 can proceed concurrently; S03 can prepare against their fixed
interface. S04 must bind source, flags and binary identity to the actual checkout
pin. Runtime directories, databases, sessions and captured authority stay fresh;
only immutable verified build artifacts are shared.

Feature delivery also remains split: package/closure; admission; installed
execution; continuation; supplied skills; feedback; alignment; routing/review;
findings/publication; configuration entries; alternatives; decisions; prose;
drafting; Git organization; CI; recovery; and acceptance are separate families.
Within each family, isolate one policy function, helper operation, native leaf,
entry behavior or minigraph per PR. These feature pieces differ from catalog
test groups and may require several explicit groups. Each named skill entry
still needs its own direct and composed evidence; an aggregate result or alias
does not replace that evidence.

Preserve earlier partial work and failed qualification evidence. Run complete
original both-host/default-main scenarios and the independent fresh repeat only
after all required pieces have current passing evidence. Component success does
not establish full workflow, live-provider/publication behavior or release
qualification. This catalog change supplies selection and coverage only; runner,
CI, engine artifact verification and receipt reuse are separate deliverables.

The `address-current-engine-artifact-binding` component requires the pinned Go
source, its locked module cache, and the pinned Go toolchain. The engine CI job
runs it before the full package gate through
`scripts/check_address_artifacts.py --agent-workflow PATH --cache PATH --report PATH`.
The producer reuses verified immutable CLI and guardian bundles, stages an
independent consumer copy, and runs only the 30-second component selector. Its
result must contain one executed passing test: both guardian architectures and
the CLI match the original bundle, the CLI reports the suite's current source
pin, and the artifacts remain unchanged after inspection.

`address-historical-engine-artifact-binding` separately retains the original
fixed `892388` artifact tuple and needs `CF_ADDRESS_HISTORICAL_ARTIFACTS=1` plus
those original files. Its result remains attributed to that historical tuple.
Neither artifact selector starts an application workflow or provider session.

The `installed-session-expired-work-alarm` integration piece reproduces imminent and
pending duplicate work-alarm reporting with registered cleanup. Its five-second
bound checks that the original expired deadline consumes only its owned alarm;
a replacement handler and timer remain untouched. No runtime deadline changes.

`native-control-delivery-carrier`, `native-control-delivery-refusals` and
`native-control-delivery-boundary` select the source-bound pure native-call
projection, complete original call injuries and legacy/strict producer controls.
They use real local preparation, Git, original compiler/assignment readers and
SQLite with scripted remote capture only. They grant no controlled execution;
the absolute preclaim HOLD and all B2b/B2s/B3 requirements remain.

### Current-source public CI components

The `current-ci-image-source-contract` (30s) and
`current-ci-caller-deadline-contract` (10s) pure pieces bind the existing finite
CI worlds, original request, helper derivation and raw deadline proof. Only the
component's staged helper opts into `original-context-v1`; the shipped helper
and historical 892388 fixtures retain their bytes and behavior. The staged
source record includes the derived helper and ingress bytes before closure
regeneration. Current consumed-source hashes describe this checkout; historical
image and failed runtime receipts retain their original identities.

`scripts/current_ci_image.py` is the unchanged offline producer for the verified
seven-file current read image. `current-ci-image-content` (30s) requires its exact
private receipt and actual read-only image content; `current-ci-engine-artifact-binding`
(30s) separately checks the closed local CLI, guardians and immutable bundle.
`scripts/current_ci_artifacts.py` accepts only the fixed shared CLI receipt and
source archive and reuses that binary. These component artifacts do not change
the shipped engine pin or establish a release.

`current-public-ci-codex-success`, `current-public-ci-codex-five-cycle-failure`,
`current-public-ci-codex-configured-exception` and `current-public-ci-claude-success`
each retain a60s outer bound,45s original work,30s public dispatch and15s cleanup.
Their actual execution needs separate approval and exact source/engine/image
inputs; skipped or timed-out cases remain incomplete. The full five-cycle
failure case is preserved. A failed first success attempt stays failed; source
checks or a changed engine cannot retroactively qualify it.

The component records paired monotonic/wall clocks at CLI/helper ingress and
requires each raw helper end to fit the captured original root/CLI end. Every
retained family snapshot participates, including missing-deadline failures. Full
private source assets, SQLite/journals and original evidence survive failure
and successful owned cleanup under the existing256MiB capture bound. The
`installed-session-expired-work-alarm` (5s) piece proves that only the matching
expired work alarm is drained; it adds no execution allowance.

### Full Reply local service prerequisite

`public-reply-full-helper-source` (30s) preserves the98 historical calls and
14 captures around the single original `comment:400` response obligation. It
checks the exact one-reply REST effect, independent audience, original helper
completion and lost-acknowledgement reconciliation without another write,
including after permission/grant withdrawal. Unknown writes retain a refused
witness; thread resolution remains forbidden. Full success/recovery transcripts
have233 calls, within the original256-row/128KiB journal bound.

`public-reply-full-image-producer` has a120s producer deadline and150s outer
bound, using a fresh `CF_REPLY_FULL_IMAGE_OUTPUT` evidence directory. Its frozen
six-file child image changes no CI image or engine input, executes no gh
transport and uses no network. Original producer/build receipts remain bound
to their original source, even when current helper preparation is refreshed.
`public-feedback-terminal-source-preparation` (30s) checks the explicit pending
engine/image/staged-package bindings. `public-read-claude-terminal` and the two
`public-reply-{codex,claude}-terminal` selectors retain60s outer bounds and the
original45s work/30s dispatch/15s cleanup. Their prepared drivers refuse before
runtime effects until closed preparation is reviewed. A refusal or skip is no
full terminal qualification; both hosts and live conformance remain incomplete.
