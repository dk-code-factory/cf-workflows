# CI test tiers

Ordinary pushes and pull requests run separate unit and integration suites,
per-row acceptance and baseline jobs. They do not start the long package/engine gate. Small pieces can therefore
be checked and repaired without waiting for whole-workflow qualification.

New pull request revisions and ordinary pushes to `main` cancel an older CI run
for the same ref and event. Only the newest main commit needs the push checks.
The event and E2E selection have separate concurrency groups, so an ordinary push
cannot cancel a manual check or an explicit package/engine run. Tag/release runs
retain their non-canceling behavior.

The `engine` job is the final tier. Both manual and reusable CI invocations
declare the boolean `run_e2e` input, which defaults to `false`. Selecting it waits
for both unit and integration suites, acceptance and baseline jobs before starting the existing complete
package build and engine checks. The commands, pinned source and 90-minute job
budget remain intact.

Enable this tier only after the required component pieces have current passing
evidence. It does not run automatically after the first small PR. From a reviewed
ref, the explicit manual command is:

```sh
gh workflow run ci.yml --ref <reviewed-ref> -f run_e2e=true
```

Reusable callers select the same typed input:

```yaml
jobs:
  ci:
    uses: ./.github/workflows/ci.yml
    with:
      run_e2e: true
```

The release workflow selects it explicitly because release assembly consumes
the verified package artifact produced by the engine job. Component-only success
does not establish full-workflow, provider or release qualification.

Check the scheduling contract locally without starting an engine:

```sh
python3 -B -m unittest -v tests.test_ci_test_tiers
```

Python 3.11 and 3.13 each use four unit shards and four integration shards.
The default local selection runs only unit tests. Integration tests run on every
push and pull request in their own jobs, including real Git, SQLite, package,
filesystem, process and recovery scenarios with scripted external ports.
No engine opt-in is needed for integration.
Each tier has its own complete plan and isolated receipts. Each shard uses one worker
to reduce contention within the original piece timeouts. Compatible, unreferenced method groups from the same class share a piece up to
30 seconds, using the sum of their existing budgets. Each piece still has a
fresh interpreter and private state. Named groups, engine boundaries and
individual test identities are preserved. The read-only checklist history
permutations share one genuine predecessor fixture; SQL, source-fence and
formatter integration scenarios continue to use fresh state.
Each complete tier selection is partitioned by placing the largest declared
timeout budgets first on the least-loaded shard. Catalog order breaks equal-budget
ties, and shard index breaks equal-load ties. The planner uses no saved timings
and does not skip or split catalog pieces. Package validation and static acceptance validation run once
per Python version on integration shard zero. The fast fixture contracts also
run only in integration shards. The shard planner validates the complete
catalog against a fresh source index before writing its plan; shards do not run
a separate duplicate catalog check. Invalid coverage stops the shell before the
test runner starts. Plans and raw reports remain under
`RUNNER_TEMP`, outside the source checkout.

The `Unit tests (Python 3.11)`, `Unit tests (Python 3.13)`,
`Integration tests (Python 3.11)` and `Integration tests (Python 3.13)` checks
are independent always-run aggregators. Each requires all four corresponding shard
jobs to succeed and checks their exact source, catalog, assignment and test-ID
union. Missing or duplicate shards, skips, failures, changed source or runner
context and failed package/static validation prevent a passing required check.

Each shard retains the original sanitized `cf-test-piece-outcomes-v1` outcome
file plus its checked assignment, including after failure. The existing
`unit-piece-receipts-py-<version>` artifact contains all four v1 files and a
`cf-unit-shard-outcomes-v1` union. Integration retains
`integration-piece-receipts-py-<version>` with its own
`cf-integration-shard-outcomes-v1` union and distinct run IDs. A receipt from
one tier cannot substitute for the other. The process cleanup and stopped
witness diagnostics belong to the integration artifacts. It preserves four distinct runner contexts
rather than fabricating one reusable runner receipt. Consumers expecting a
single v1 JSON must use the included shard files or understand the union format.
Child output, traceback text, skip reasons and subtest parameters stay private.
Missing or invalid reports are explicit failures, never empty successful shards.
For failed or errored tests, it can also include validated test-file paths and
line numbers from structured worker frames. Only the test's own source file
is allowed; exception messages, source lines and traceback text remain private.

The aggregators and baseline verifier use only the Python standard library, so
those jobs omit pip caching and dependency installation. Jobs that execute tests
still install the pinned test requirements.

The acceptance job waits for both Python 3.13 aggregates and consumes the
original four shard contexts from each tier. It independently validates the matrix, current
source/catalog, CI run and attempt, exact interpreter version, both complete tier unions
and each referenced test outcome. It never synthesizes a single runner context
or executes the tests again. Missing references, skipped/failed tests, altered
aggregates or stale source/run/attempt/interpreter evidence fail acceptance.
Both Python 3.11 and 3.13 execute both complete selections. Tests moved to
integration are neither dropped nor executed again by acceptance.

Only the per-row acceptance summary is uploaded. The original sanitized shard
outcomes and assignments remain in their respective tier artifacts. The standalone acceptance
planner and piece-receipt path remain available for explicit local selections;
CI does not use a missing-test fallback or start components/E2E.

The current repository drafting fixture pins the complete product plus its
runtime drivers, imported helpers and fixture assets. Its source-only manifest
no longer pins unrelated test modules, the test catalog or CI runner scripts.
Product drift still refuses and the intrinsic runtime HOLD remains in place.
