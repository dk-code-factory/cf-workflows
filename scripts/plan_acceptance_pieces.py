#!/usr/bin/env python3
"""Emit a piece-runner plan covering acceptance references, without running tests.

The full catalog must cover the current AST test index before selection. Select
the catalog groups that own the referenced methods; a class group may also run
supplemental methods. Default selection permits units and integrations. Components require
both --allow-components and an explicit executable; E2E is always refused.

Consume this JSON with run_test_pieces.py, retaining the plan and invocation ID
for check_acceptance.py --receipts. Receipts remain bound to one interpreter and
configuration: this does not permit reuse across CI's different Python versions.
Engine source/version provenance and acceptance qualification are separate checks.
"""
import argparse
import copy
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cf_workflows import qualification  # noqa: E402
from scripts import test_piece_catalog as catalog  # noqa: E402


class PlanError(ValueError):
    """Acceptance references cannot form an allowed complete piece plan."""


def require(condition, message):
    if not condition:
        raise PlanError(message)


def matrix_references(matrix):
    """Extract references; the acceptance checker retains full matrix validation."""
    try:
        return qualification.references(matrix)
    except (KeyError, TypeError, AttributeError) as error:
        raise PlanError(f'invalid acceptance reference structure: {error}') from error


def build_plan(document, tests, references, *, allow_components=False, engine=None):
    """Preserve owning catalog groups and their declared execution requirements."""
    catalog.validate(document, tests)
    require(type(allow_components) is bool, 'allow_components must be boolean')
    require(engine is None or allow_components, 'an engine requires --allow-components')
    if allow_components:
        require(engine is not None, '--allow-components requires an explicit engine executable')
        engine = Path(engine)
        require(engine.is_file() and os.access(engine, os.X_OK), 'engine must be an executable file')
    refs = list(references)
    require(bool(refs) and all(isinstance(ref, str) for ref in refs),
            'acceptance needs nonempty concrete test references')
    require(len(refs) == len(set(refs)), 'duplicate acceptance test reference')
    missing = sorted(set(refs) - tests.keys())
    require(not missing, 'unknown acceptance test references: ' + ', '.join(missing))
    # Validated catalog selectors name concrete methods or their immediate
    # classes. Index only those two names, preserving reference order for errors.
    by_selector = {}
    for position, ref in enumerate(refs):
        for selector in (ref, ref.rsplit('.', 1)[0]):
            by_selector.setdefault(selector, []).append((position, ref))
    selected = []
    for piece in document['pieces']:
        owned = [ref for _, ref in sorted({item for selector in piece['selectors']
                    for item in by_selector.get(selector.removeprefix('tests.'), ())})]
        if not owned:
            continue
        require(piece['tier'] != 'e2e', 'E2E acceptance references are deferred: ' + ', '.join(owned))
        require(piece['tier'] in ('unit', 'integration') or allow_components,
                'component acceptance references require --allow-components and --engine: '
                + ', '.join(owned))
        require(piece['tier'] not in ('unit', 'integration') or not piece['requires_engine'],
                f'{piece["id"]}: engine-free piece cannot require an engine')
        selected.append(copy.deepcopy(piece))
    # Full catalog validation establishes exactly one owner for each indexed ID.
    return {'schema_version': 1, 'pieces': selected}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT, help='repository containing the test sources')
    parser.add_argument('--catalog', type=Path, help='complete catalog (default: ROOT/tests/pieces.json)')
    parser.add_argument('--matrix', type=Path, help='acceptance matrix (default: ROOT/baselines/acceptance-matrix.json)')
    parser.add_argument('--allow-components', action='store_true')
    parser.add_argument('--engine', type=Path, help='explicit component engine; not a provenance certificate')
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve()
        document = json.loads((args.catalog or root / 'tests/pieces.json').read_text())
        matrix = json.loads((args.matrix or root / qualification.MATRIX).read_text())
        plan = build_plan(document, catalog.index_tests(root / 'tests'), matrix_references(matrix),
                          allow_components=args.allow_components, engine=args.engine)
        print(json.dumps(plan, indent=2))
        return 0
    except (ValueError, OSError, SyntaxError) as error:
        print(f'acceptance piece plan rejected: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
