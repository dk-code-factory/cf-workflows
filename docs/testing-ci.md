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

Parallel piece execution, shared verified build artifacts, acceptance receipt
reuse and splitting final qualification into host/repeat lanes are separate
changes. This change only separates the existing long gate from ordinary CI.
