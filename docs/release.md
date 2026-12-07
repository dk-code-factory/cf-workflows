# CI and releases

## CI

[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs on every push to
`main`, every pull request and on demand. The suite needs only the standard
library; a few tests also need PyYAML from
[`requirements-test.txt`](../requirements-test.txt). Its jobs:

| Job | What it runs |
| --- | --- |
| `unit_shards_311` / `unit_shards_313`, then `unit_311` / `unit_313` | Four runner shards per Python, each with one local worker, execute the complete unit selection, balanced by declared timeout budgets. Shard zero runs package and static acceptance validation once per Python. Independent required aggregators verify all four sanitized receipts and exact coverage. |
| `acceptance` | `scripts/check_acceptance.py --run`: every test the acceptance matrix references, on its own |
| `baselines` | `scripts/check_baselines.py` against fresh clones of dk-workflows and Agent Workflow |
| `engine` | `scripts/check_package_build.py` and the `CF_AGENT_WORKFLOW` tests against the pinned, unreleased Agent Workflow `TOOLCHAIN_COMMIT` |

The `engine` job downloads the toolchain's Go modules in a separate step, so the
build check itself still builds offline (`GOPROXY=off`). It verifies unreleased
upstream source only, as described in
[packaging](packaging.md#reproducible-builds-against-unreleased-source).
For version tags it retains the verified output as a tar archive so CI artifact
transport preserves executable modes. The release job consumes that same build.

## Releasing

The release version is the plugin version in
[`plugin.yaml`](../cf_workflows/workflows/dk-pr-fix/plugin.yaml), which must
equal the suite version in [`sources.json`](../baselines/sources.json). To
release, push the tag `v<version>` on a commit of `main`:

```sh
git tag -a v0.1.1 -m 'cf-workflows 0.1.1'
git push origin v0.1.1
```

[`.github/workflows/release.yml`](../.github/workflows/release.yml) runs the
whole CI on the tag, then
[`scripts/release_gate.py`](../scripts/release_gate.py):

- rejects a tag that is not `v` plus the plugin version, a tag that does not
  point at the checked-out commit and a failing package check;
- for a numbered version (no prerelease part), uses `--require-functional`:
  requires a verified dual-host package, `releasable: true`, no runtime blockers,
  all 29 implemented entries and current acceptance evidence for every entry
  and procedure on both Codex and Claude before publishing a normal release;
- for a prerelease version, marks the GitHub release as a prerelease and never
  marks it latest; source-only snapshots remain available through the gate;
- for every version, reports runtime qualification and lists all its blockers
  in the notes and package-check asset. Prerelease snapshots may retain gaps.

Functional mode revalidates the acceptance matrix's existing records against
the exact staged runtime closure, suite version and pinned engine release.
Each host needs its own per-entry provider, supplied-skill and publication
evidence, and a verified host/engine combination. One host's evidence cannot
qualify the other. Tracked source must match the tag, and source/evidence
directories must contain no untracked inputs. Build outputs stay outside those
directories. It reads separately authorized conformance results; invoking
the gate does not authorize or execute those scenarios. The complete original
workflow and fresh-session qualification still precede tagging as described in
[verification](verification.md#preserved-complete-default-main-fixture).

The assets are the tagged source (`git archive`), package check report,
dual-host marketplace ZIP, toolchain build report and `SHA256SUMS`. The release
gate rechecks the build's checksums, archive and payload against the tagged
plugin closure before writing any asset. It refuses a nonempty output directory
so an older package cannot leak into the release.

The ZIP is installable through [these steps](installation.md). Its exact engine
pin still has no released download, and workflow execution has additional
[blockers](packaging.md#what-remains-blocked). The previously published `0.1.1`
numbered package claims no runtime support. Direct gate invocations without
`--require-functional` preserve that historical distribution-only behavior;
the release pipeline now requires functional mode for every numbered version.
The package check's legacy `releasable` field remains the
runtime qualification result; `distribution_ready` in the release summary is
true only after the supplied package passes verification. A numbered release
without `--package-dir` fails. The release workflow requires the verified build
artifact and always supplies it.

To start the next version, change the version in `plugin.yaml` and
`sources.json` and in the places that quote it (README, packaging guide,
contracts README, installation guide and tests). `closure.json` digests `plugin.yaml`, so
regenerate it with `python3 -B -m cf_workflows.dk_pr_fix`.
