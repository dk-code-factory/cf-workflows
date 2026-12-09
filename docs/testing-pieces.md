# Running tests

Tests are selected by directory, with separate infrastructure for offline tests
and real Agent Workflow integration. See [Test infrastructure](testing-ci.md)
for CI, reports and engine prerequisites.

```sh
# All offline tests, with an automatic CPU/memory worker budget (up to eight).
python3 -B scripts/run_unit_tests.py

# Run serially for debugging.
python3 -B scripts/run_unit_tests.py --workers 1

# Inspect discovery without running tests.
python3 -B scripts/run_unit_tests.py --list
python3 -B scripts/run_integration_tests.py --list

# Run an explicit real-engine boundary.
python3 -B scripts/run_integration_tests.py \
  --engine /path/to/agent-workflow --source /path/to/source \
  --test test_installed_session_component_runtime.InstalledSessionCodexLeaf
```

Put offline tests in `tests/unit/` and engine-dependent tests in
`tests/integration/`. Shared fixtures live outside both suites. A new test is
selected automatically; there is no reviewed unit-ID list. Keep field and policy
permutations in memory where practical, and use disposable local state when the
persistence or filesystem behavior itself is under test.

The old `tests/pieces.json`, `scripts/test_piece_catalog.py` and
`scripts/run_test_pieces.py` support retained qualification selectors and their
historical receipts. They are not the default unit runner. A historical piece
is a bounded qualification group, not a separate kind of test or the unit of
ordinary CI scheduling. Component/native and whole-workflow fixtures now both
live in `tests/integration/`; their separate qualification limits still apply.
