#!/usr/bin/env python3
"""Four fixed unit CI shards and a complete sanitized union; no test executor."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import run_test_pieces as runner
from scripts import test_piece_catalog as catalog
from scripts import test_piece_summary as summary

COUNT = 4
DIAGNOSTIC = 'test_public_entry_ci_runtime.CIEntryEvidence.test_stopped_registry_capture_precedes_inherited_exact_verdict_and_disposition'
ASSIGNMENT = 'cf-unit-ci-shard-v1'
AGGREGATE = 'cf-unit-shard-outcomes-v1'


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def write(path, value):
    path = Path(path)
    require(not path.resolve().is_relative_to(ROOT), 'CI receipts must remain outside source')
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        json.dump(value, stream, indent=2); stream.write('\n'); stream.flush(); os.fsync(stream.fileno())


def partition(pieces):
    require(type(pieces) is list and len(pieces) >= COUNT, 'four nonempty unit shards required')
    runner._validate(pieces, 4, None)
    require(all(piece['tier'] == 'unit' and piece['requires_engine'] is False for piece in pieces),
            'only the complete engine-free unit selection may be partitioned')
    return [pieces[index::COUNT] for index in range(COUNT)]


def owns_diagnostic(pieces):
    return any(DIAGNOSTIC == selector or DIAGNOSTIC.startswith(selector + '.')
               for piece in pieces for selector in piece['selectors'])


def assignment(pieces, shard, minor, run, attempt, source, catalog_sha256):
    require(type(shard) is int and 0 <= shard < COUNT and minor in ('3.11', '3.13') and
            type(run) is str and re.fullmatch(r'[1-9][0-9]*', run) and
            type(attempt) is str and re.fullmatch(r'[1-9][0-9]*', attempt), 'fixed CI coordinates required')
    parts = partition(pieces)
    require(type(catalog_sha256) is str and re.fullmatch(r'[0-9a-f]{64}', catalog_sha256) and
            type(source) is dict and set(source) == {'commit', 'fingerprint'}, 'source/catalog binding required')
    return {'format': ASSIGNMENT, 'source': source, 'python_minor': minor,
        'run': run, 'attempt': attempt, 'shard': shard, 'count': COUNT,
        'run_id': 'ci-' + run + '-' + attempt + '-py' + minor.replace('.', '') + '-shard' + str(shard),
        'catalog_sha256': catalog_sha256, 'unit_plan_sha256': digest(pieces),
        'shard_plan_sha256': digest(parts[shard]), 'engine': None,
        'diagnostic_required': owns_diagnostic(parts[shard]), 'diagnostic_sha256': None}


def expected_tests(pieces, index):
    result = set()
    for piece in pieces:
        for selector in piece['selectors']:
            selector = selector.removeprefix('tests.')
            result.update(test for test in index if test == selector or test.startswith(selector + '.'))
    return result


def check_piece_results(public, pieces, expected):
    def duration(value):
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    require(public.get('format') == summary.FORMAT and public.get('outcome') == 'passed' and
        public.get('source_unchanged') is True and public.get('context_unchanged') is True,
        'unit shard did not retain a successful unchanged original context')
    require(set(public) == {'format', 'run_id', 'context_unchanged', 'source_unchanged', 'duration_seconds',
        'outcome', 'source', 'python', 'configuration_sha256', 'pieces'} and
        type(public['source']) is dict and set(public['source']) == {'commit', 'fingerprint'} and
        type(public['python']) is dict and set(public['python']) == {'executable', 'version'},
        'closed public unit receipt required')
    require(duration(public['duration_seconds']), 'invalid unit duration')
    actual = public.get('pieces')
    require(type(actual) is list and len(actual) == len(pieces), 'unit shard piece coverage differs')
    ids = []
    for row, piece in zip(actual, pieces):
        require(type(row) is dict and set(row) == {'id', 'tier', 'selectors', 'outcome', 'exit_code',
            'duration_seconds', 'error_count', 'tests'} and row.get('id') == piece['id'] and row.get('tier') == 'unit' and
            row.get('selectors') == piece['selectors'] and row.get('outcome') == 'passed' and
            type(row.get('exit_code')) is int and row['exit_code'] == 0 and
            type(row.get('error_count')) is int and row['error_count'] == 0 and
            type(row.get('tests')) is list and row['tests'], 'failed, missing or foreign unit piece')
        require(duration(row['duration_seconds']), 'invalid piece duration')
        for test in row['tests']:
            require(type(test) is dict and set(test) == {'id', 'outcome', 'duration_seconds'} and
                type(test.get('id')) is str and test.get('outcome') == 'passed',
                    'unit test skipped, failed or incomplete')
            name = test['id'].removeprefix('tests.')
            require(any(name == selector.removeprefix('tests.') or
                name.startswith(selector.removeprefix('tests.') + '.') for selector in piece['selectors']),
                'unit test belongs to another piece')
            require(duration(test['duration_seconds']), 'invalid test duration')
            ids.append(name)
    require(len(ids) == len(set(ids)) and set(ids) == expected, 'unit test union differs from original source index')


def verify_union(receipts, pieces, tests, minor, run, attempt, source, catalog_sha256):
    require(type(receipts) is list and len(receipts) == COUNT, 'four exact unit receipts required')
    parts = partition(pieces); seen = set(); all_ids = []; combined = []; versions = set(); saved = []
    for pair in receipts:
        require(type(pair) in (tuple, list) and len(pair) == 2 and all(type(x) is dict for x in pair),
                'closed shard receipt pair required')
        envelope, public = pair
        shard = envelope.get('shard')
        require(type(shard) is int and shard not in seen and 0 <= shard < COUNT, 'duplicate or foreign shard')
        seen.add(shard)
        expected = assignment(pieces, shard, minor, run, attempt, source, catalog_sha256)
        require(set(envelope) == set(expected) | {'configuration_sha256', 'outcomes_sha256', 'outcome'} and
            {key: envelope[key] for key in expected if key != 'diagnostic_sha256'} ==
            {key: value for key, value in expected.items() if key != 'diagnostic_sha256'} and
            (type(envelope['diagnostic_sha256']) is str and re.fullmatch(r'[0-9a-f]{64}', envelope['diagnostic_sha256'])
             if expected['diagnostic_required'] else envelope['diagnostic_sha256'] is None) and envelope['outcome'] == 'passed' and
            envelope['outcomes_sha256'] == digest(public) and
            envelope['configuration_sha256'] == public.get('configuration_sha256') and
            re.fullmatch(r'[0-9a-f]{64}', str(envelope['configuration_sha256'])) and
            public.get('source') == source and public.get('run_id') == expected['run_id'] and
            type(public.get('python')) is dict and public['python'].get('version', '').startswith(minor + '.'),
            'unit shard source, context, assignment, plan or result differs')
        shard_tests = {test for test in tests if any(test == selector.removeprefix('tests.') or
            test.startswith(selector.removeprefix('tests.') + '.') for piece in parts[shard] for selector in piece['selectors'])}
        check_piece_results(public, parts[shard], shard_tests)
        versions.add(public['python']['version'])
        all_ids.extend(test['id'].removeprefix('tests.') for piece in public['pieces'] for test in piece['tests'])
        combined.extend(public['pieces']); saved.append({'assignment': envelope, 'outcomes': public})
    require(seen == set(range(COUNT)) and len(versions) == 1 and len(all_ids) == len(set(all_ids)) and
            set(all_ids) == tests, 'incomplete or inconsistent full unit union')
    by_id = {piece['id']: piece for piece in combined}
    return {'format': AGGREGATE, 'outcome': 'passed', 'source': source, 'python_minor': minor,
        'run': run, 'attempt': attempt, 'catalog_sha256': catalog_sha256, 'unit_plan_sha256': digest(pieces),
        'context_unchanged': True, 'source_unchanged': True,
        'shards': sorted(saved, key=lambda row: row['assignment']['shard']),
        'pieces': [by_id[piece['id']] for piece in pieces]}


def current():
    checked = catalog.load()
    pieces = catalog.select(checked)['pieces']
    partition(pieces)
    return pieces, catalog.index_tests(ROOT / 'tests'), runner.source_identity(ROOT), hashlib.sha256(catalog.CATALOG.read_bytes()).hexdigest()


def plan(args):
    pieces, index, source, sha = current()
    require(sys.version_info[:2] == tuple(map(int, args.python.split('.'))), 'actual Python minor differs')
    selected = partition(pieces)[args.shard]
    item = assignment(pieces, args.shard, args.python, args.run, args.attempt, source, sha)
    context = runner.receipt_context(selected, 4, root=ROOT, run_id=item['run_id'])
    write(args.plan, {'schema_version': 1, 'pieces': selected})
    write(args.private, {'assignment': item, 'context': context,
        'expected_tests': sorted(expected_tests(selected, index))})
    # Fixed generated coordinates only, no arbitrary shell values.
    print(item['run_id'])


def publish(args):
    try:
        private = json.loads(args.private.read_text()); item = private['assignment']
        raw = json.loads(args.report.read_text()); selected = json.loads(args.plan.read_text())['pieces']
        require({key: raw[key] for key in private['context']} == private['context'] and
            raw.get('engine') is None and raw.get('engine_unchanged') is True and
            raw.get('duplicate_test_ids') == [] and digest(selected) == item['shard_plan_sha256'] and
            raw['source'] == runner.source_identity(ROOT), 'private original runner association changed')
        public = summary.summarize(raw)
        check_piece_results(public, selected, set(private['expected_tests']))
        envelope = {**item, 'configuration_sha256': public['configuration_sha256'],
                    'outcomes_sha256': digest(public), 'outcome': 'passed'}
        if item['diagnostic_required']:
            diagnostic = args.diagnostic
            require(diagnostic is not None and diagnostic.is_file() and not diagnostic.is_symlink() and
                diagnostic.stat().st_size <= 16384, 'original sanitized stopped witness diagnostic missing')
            envelope['diagnostic_sha256'] = hashlib.sha256(diagnostic.read_bytes()).hexdigest()
        write(args.output, public); write(args.assignment, envelope)
        return 0
    except (OSError, ValueError, TypeError, KeyError) as error:
        # Retain the original sanitizer's available failure outcomes, never raw
        # diagnostics or an invented successful empty shard.
        try:
            public = summary.summarize(json.loads(args.report.read_text()))
        except (OSError, ValueError, TypeError, KeyError):
            public = {'format': summary.FORMAT, 'outcome': 'missing', 'pieces': []}
        if not args.output.exists(): write(args.output, public)
        if not args.assignment.exists(): write(args.assignment, {'format': ASSIGNMENT, 'outcome': 'failed'})
        print('unit shard publication refused: ' + type(error).__name__, file=sys.stderr)
        return 1


def verify(args):
    require(args.shards_result == 'success', 'one or more original shard jobs did not succeed')
    pieces, index, source, sha = current(); receipts = []
    expected_artifacts = {'unit-piece-shard-py-' + args.python + '-' + str(n) for n in range(COUNT)}
    require(args.artifacts.is_dir() and {path.name for path in args.artifacts.iterdir()} == expected_artifacts,
            'unknown or missing current unit shard artifact')
    for shard in range(COUNT):
        path = args.artifacts / ('unit-piece-shard-py-' + args.python + '-' + str(shard))
        require(path.is_dir() and not path.is_symlink(), 'exact current shard artifact missing')
        require({p.name for p in path.iterdir()} <= {'assignment.json', 'outcomes.json', 'stopped-witness.json'},
                'unknown unit shard file')
        envelope = json.loads((path / 'assignment.json').read_text())
        public = json.loads((path / 'outcomes.json').read_text())
        receipts.append((envelope, public))
        # The existing original diagnostic is required only on its actual owner.
        if assignment(pieces, shard, args.python, args.run, args.attempt, source, sha)['diagnostic_required']:
            diagnostic = path / 'stopped-witness.json'
            require(diagnostic.is_file() and not diagnostic.is_symlink() and diagnostic.stat().st_size <= 16384,
                    'original sanitized stopped witness diagnostic missing')
            require(hashlib.sha256(diagnostic.read_bytes()).hexdigest() == envelope.get('diagnostic_sha256'),
                    'original sanitized stopped witness diagnostic changed')
            target = args.diagnostic
            require(target is not None and not target.exists(), 'one fresh diagnostic output required')
            target.write_bytes(diagnostic.read_bytes())
    value = verify_union(receipts, pieces, expected_tests(pieces, index), args.python, args.run, args.attempt, source, sha)
    write(args.output, value)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('plan', 'verify'):
        sub = commands.add_parser(name)
        sub.add_argument('--python', choices=('3.11', '3.13'), required=True)
        sub.add_argument('--run', required=True); sub.add_argument('--attempt', required=True)
        if name == 'plan':
            sub.add_argument('--shard', type=int, choices=range(COUNT), required=True)
            sub.add_argument('--plan', type=Path, required=True); sub.add_argument('--private', type=Path, required=True)
        else:
            sub.add_argument('--artifacts', type=Path, required=True); sub.add_argument('--output', type=Path, required=True)
            sub.add_argument('--diagnostic', type=Path, required=True)
            sub.add_argument('--shards-result', choices=('success', 'failure', 'cancelled', 'skipped'), required=True)
    sub = commands.add_parser('publish')
    for name in ('private', 'plan', 'report', 'output', 'assignment'):
        sub.add_argument('--' + name, type=Path, required=True)
    sub.add_argument('--diagnostic', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'plan': plan(args)
        elif args.command == 'publish': return publish(args)
        else: verify(args)
        return 0
    except (OSError, ValueError, TypeError, KeyError) as error:
        if args.command == 'verify' and not args.output.exists():
            write(args.output, {'format': AGGREGATE, 'outcome': 'failed', 'run': args.run,
                'attempt': args.attempt, 'python_minor': args.python, 'failure_category': type(error).__name__})
        print('unit CI shard refused: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
