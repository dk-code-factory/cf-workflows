# Test infrastructure

The suites live in separate directories and use separate entry points:

- `tests/unit/`: everything that runs without Agent Workflow. These tests use
  in-memory ports, scripted providers and disposable local files, Git repositories,
  SQLite databases or helper processes as needed. They never require a running
  engine, provider credentials or a remote service.
- `tests/integration/`: tests against the actual Agent Workflow CLI, controller,
  generated packages and native sessions, plus compatibility checks against its
  pinned source. The source-only compatibility checks do not start a controller.

Shared assets and fixture helpers remain under `tests/fixtures/` and `tests/`.
Mixed classes are split so offline discovery cannot select an engine test.

Run the offline suite:

```sh
python3 -B scripts/run_unit_tests.py
```

The runner discovers files and their locally declared unittest classes directly.
New files and methods need no ID inventory or catalog edit. A local invocation
runs in one Python process; test fixtures still own their temporary state and
any helper processes. Inherited engine opt-ins are removed before discovery.
Skipped tests fail the runner rather than silently establishing success.

Ordinary PR and main-branch CI runs only Python 3.11, the oldest supported
version, with four shards. Acceptance, baselines and the optional engine job
also use Python 3.11. Before release, the typed `pre_release` input expands the
unit matrix to Python 3.11 and the newest stable Python (`3.x`). The newest job
checks for the latest version instead of accepting an older runner cache.
Files are assigned deterministically by their relative path. Each shard uses
one interpreter for its suite, with no process launched per catalog group.
The fixture-contract tests are included once through normal discovery.

Per-test reports contain outcomes and durations, without exception messages or
captured child output. CI retains them even after failure. Acceptance consumes
all four Python 3.11 reports, checks their commit, interpreter and CI attempt,
and requires their exact complete test-ID union before reusing any pass.

Engine integration uses its own executable and source prerequisites:

```sh
python3 -B scripts/run_integration_tests.py \
  --engine /path/to/agent-workflow \
  --source /path/to/agent-workflow-source
```

Use `--list` to inspect either suite without running tests. Integration execution
refuses missing engine/source inputs. Repeat `--test module.Class.test_method`
to select a smaller engine scenario. Selected tests can require additional
closed artifacts or explicit fixture opt-ins; a refusal, skip or missing
prerequisite is a failed run, not a successful integration result.

Ordinary pushes and PRs run units, acceptance and upstream baseline checks.
The separate integration job is enabled by the existing typed `run_e2e` input;
it builds the pinned engine, runs the bounded package/engine verification and
checks source compatibility through the integration runner. Releases enable it
explicitly because they consume its verified package artifact. The release
workflow always enables `pre_release` before publishing any release or prerelease.

```sh
gh workflow run ci.yml --ref <reviewed-ref> -f run_e2e=true

# Run release preparation without publishing a release.
gh workflow run ci.yml --ref <reviewed-ref> -f run_e2e=true -f pre_release=true
```

The historical piece catalog and receipt utilities remain available for explicit
qualification fixtures. They do not classify or schedule the ordinary unit
suite. Their original timeout, source and artifact constraints remain applicable
to callers that explicitly select them.
