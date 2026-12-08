# CI test tiers

Ordinary pushes and pull requests run the unit, per-row acceptance and baseline
jobs. They do not start the long package/engine gate. Small pieces can therefore
be checked and repaired without waiting for whole-workflow qualification.

New pull request revisions and ordinary pushes to `main` cancel an older CI run
for the same ref and event. Only the newest main commit needs the push checks.
The event and E2E selection have separate concurrency groups, so an ordinary push
cannot cancel a manual check or an explicit package/engine run. Tag/release runs
retain their non-canceling behavior.

The `engine` job is the final tier. Both manual and reusable CI invocations
declare the boolean `run_e2e` input, which defaults to `false`. Selecting it waits
for the unit, acceptance and baseline jobs before starting the existing complete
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

Python 3.11 and 3.13 each use four runner shards. Each shard uses one worker
to reduce contention within the original piece timeouts. Independent methods in
the affected baseline, checklist predecessor and disposition groups have their
own catalog pieces; their test identities, assertions and limits are preserved.
The complete default unit selection is partitioned by placing the largest declared
timeout budgets first on the least-loaded shard. Catalog order breaks equal-budget
ties, and shard index breaks equal-load ties. The planner uses no saved timings
and does not skip or split catalog pieces. Package validation and static acceptance validation run once
per Python version on shard zero. The shard planner validates the complete
catalog against a fresh source index before writing its plan; shards do not run
a separate duplicate catalog check. Invalid coverage stops the shell before the
test runner starts. Plans and raw reports remain under
`RUNNER_TEMP`, outside the source checkout.

The required `Unit tests (Python 3.11)` and `Unit tests (Python 3.13)` checks are
independent always-run aggregators. Each requires all four corresponding shard
jobs to succeed and checks their exact source, catalog, assignment and test-ID
union. Missing or duplicate shards, skips, failures, changed source or runner
context and failed package/static validation prevent a passing required check.

Each shard retains the original sanitized `cf-test-piece-outcomes-v1` outcome
file plus its checked assignment, including after failure. The existing
`unit-piece-receipts-py-<version>` artifact contains all four v1 files and a new
`cf-unit-shard-outcomes-v1` union. It preserves four distinct runner contexts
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

The Python 3.12 acceptance job validates the matrix, then plans the catalog groups
that own its exact test references. It executes those groups once with four
workers and their existing timeouts. The per-row checker consumes the resulting
receipt with the same plan, run ID, worker count and interpreter. Production and
consumption run in one shell step with explicit shared settings because Actions
provides different environment values to separate steps. Missing coverage,
skips, failed suites, timeouts or changed receipt context fail acceptance. No
fallback or additional missing-test plan is enabled in CI.

Acceptance plans and raw reports stay under `RUNNER_TEMP`. An always-run step
uses the same whitelist summary helper as unit CI, and retains only the public
outcome artifact, including after failure. Acceptance cannot reuse the Python
3.11 or 3.13 unit receipts. Catalog groups may include supplemental methods;
each acceptance row still depends on its own exact references passing. Shared
verified builds and final host/repeat lanes remain separate changes. No unit
or acceptance piece starts the whole package gate or final E2E.
