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

# Force a smaller pool or run serially when debugging.
python3 -B scripts/run_unit_tests.py --workers 2
python3 -B scripts/run_unit_tests.py --workers 1
```

The runner discovers files and their locally declared unittest classes directly.
New files and methods need no ID inventory or catalog edit. Local execution
automatically chooses up to eight worker processes from available CPU and
memory. CPU capacity respects affinity and Linux cgroup v2 ancestor quotas.
The memory budget uses available host memory and remaining cgroup headroom,
reserving 512 MiB for the coordinator and allowing 1 GiB per worker. Unknown
memory availability falls back to one worker. `--workers N` overrides this
choice for values from one to eight. The async scheduler starts larger modules
first and assigns the next module when a worker becomes free. Each module
stays together to preserve module and class fixtures. Each worker batch gets disposable home, Git, XDG and temporary state;
test fixtures still own any helper processes. Inherited engine opt-ins are
removed before discovery and worker execution.
Skipped tests fail the runner rather than silently establishing success.

Ordinary PR and main-branch CI runs only Python 3.11, the oldest supported
version, with two file shards on separate runners, each with an automatically
sized worker pool (currently four workers on a four-core hosted runner).
Acceptance, baselines and the optional engine job also use Python 3.11. Before release, the typed
`pre_release` input expands the unit matrix to Python 3.11 and the newest stable
Python (`3.x`). The newest job checks for the latest version instead of accepting an older runner cache.
Each shard reuses its worker processes, with no process launched per module or
catalog group. The existing file-path hash assigns whole modules to two shards;
new files and methods need no shard inventory. Run a shard locally with
`--shard 0 --shards 2` or `--shard 1 --shards 2`.
The fixture-contract tests are included once through normal discovery.

For a complete same-revision one-runner comparison, dispatch the same reviewed
ref with `-f unsharded=true`; the default is two runners. Compare complete passing
unions, resource measurements and total time through coverage and acceptance,
including runner queues, setup and artifact transfer. Different hosted VMs can
vary substantially in speed, so a single pair is an observation rather than a
guaranteed speedup. Adding worker processes on one VM does not add CPU capacity;
two runners provide separate CPU and memory allocations.

Each CI unit run also retains a separate `unit-capacity-py-*` measurement. CPU
usage is the delta of user and system CPU seconds for the coordinator and its
waited-for descendants, divided by real elapsed time. `average_cpu_cores` is
that ratio; `cpu_capacity_percent` normalizes it against affinity and the actual
fractional cgroup quota. The integer CPU budget used to choose workers remains
separate. A busy worker can be waiting on a child process, a lock or storage;
elapsed test durations do not establish CPU utilization.

The measurement includes block I/O operations, major page faults and context
switches. Linux I/O pressure is retained as shared cgroup or host context; it is
not attributed test I/O wait time. RSS is sampled once per second from the live
process tree in parallel mode. The sum counts shared pages for each process and
can miss short-lived peaks. The separate lifetime RSS peak is the largest
individual process, not a process-tree peak. Serial tests can patch process
globals, so serial mode collects CPU and resource counters without a sampler.

Compare complete suites with four, eight and four workers on one runner:

```sh
gh workflow run ci.yml --ref <reviewed-ref> -f benchmark_capacity=true

# Equivalent local Linux comparison; output must be a new directory.
python3 -B scripts/unit_capacity.py --output /path/to/new-capacity-results

# A smaller smoke check is explicitly labelled as selected tests.
python3 -B scripts/unit_capacity.py --output /path/to/new-smoke-results \
  --workers 1 2 1 --test test_unit_capacity
```

The optional comparison job has a 90-minute budget and runs all three suites
sequentially on the same VM, interpreter and commit. It checks the complete
expected test-ID set, passing outcomes and exact CI context for every run, and
retains each outcome report, resource measurement and comparison summary. It
refuses a candidate that exceeds the ordinary runner's memory budget. The
four-worker repeat helps expose warm-cache and host-load variation; it is not a
statistical guarantee. Eight workers on a four-core runner remain four-core
hardware. Defaults stay automatic until measured full-suite results support a
change. The optional job is disabled for ordinary PRs, pushes and releases.

Per-test reports merge all worker results into the same format as serial runs.
They contain outcomes and durations, without exception messages or
captured child output. CI retains each shard's outcomes and resource measurements
even after failure. Package validation runs once before Python 3.11 shard zero.
A separate summary job for each Python downloads the original outcome artifacts
and requires their exact, disjoint and complete test-ID union. Missing, duplicate,
nonpassing, foreign-commit, foreign-interpreter and different-CI-attempt results
fail verification. Resource files remain outside the outcome-report tree.
Python 3.11 acceptance then reuses that verified union without rerunning tests;
the newest-Python release-preparation job verifies complete coverage as well.
The optional engine job requires every unit shard, every summary and baselines.
`--failfast` stops assigning modules after the first failed batch; modules
already running finish and the incomplete report remains failed. A crashed
worker or missing result also fails the run.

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

The optional engine job caches only Go module dependencies. Its exact key binds
both pinned module files, the source commit, the installed Go version and the
runner/Go OS and architecture. Every run still downloads missing modules,
verifies cached module contents and checks that the pinned module files stayed
unchanged. Compiler caches and built executables are excluded from the Actions
cache; the existing fresh compiler and package checks retain their behavior.

For a dependency-cache measurement, dispatch the same reviewed ref twice with
`-f run_e2e=true -f benchmark_go_modules=true`. Each run first times an uncached
download and verification in its own empty temporary module directory. This
control does not populate the module cache used by the builds. Compare that
control against cache identification, restore, normal download/verification and
post-job save time. Check the logged key, Go settings and exact miss/hit before
calling the pair cold and warm. Include cache transfer overhead and hosted VM
variation; a hit alone does not establish a speed improvement. This diagnostic
is disabled by default, including during releases.

The historical piece catalog and receipt utilities remain available for explicit
qualification fixtures. They do not classify or schedule the ordinary unit
suite. Their original timeout, source and artifact constraints remain applicable
to callers that explicitly select them.
