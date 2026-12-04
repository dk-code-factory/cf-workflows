# CI test tiers

Ordinary pushes and pull requests run the unit, per-row acceptance and baseline
jobs. They do not start the long package/engine gate. Small pieces can therefore
be checked and repaired without waiting for whole-workflow qualification.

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

The unit jobs retain Python 3.11 and 3.13, package validation and static acceptance
validation. They now plan the catalog's default unit tier and run at most four
pieces concurrently, with each piece's existing timeout. Plans and reports live
under `RUNNER_TEMP`, outside the checkout used for source identity. Required
skips, worker failures and changed source or configuration fail the run; they
are not accepted as passing unit coverage.

Each unit job retains an outcomes-only artifact even after a test failure. It
contains source and configuration identities and each test's ID, outcome and
duration. Child output, traceback text, skip reasons and subtest parameters stay
in the temporary raw report. A missing report is explicitly recorded as missing;
the public artifact is not a reusable full runner receipt.
For failed or errored tests, it can also include validated test-file paths and
line numbers from structured worker frames. Only the test's own source file
is allowed; exception messages, source lines and traceback text remain private.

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
