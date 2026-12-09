#!/usr/bin/env python3
"""Four fixed shards per engine-free test tier and a sanitized union."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import run_test_pieces as runner
from scripts import test_piece_catalog as catalog
from scripts import test_piece_summary as summary

COUNT = 4
WORKERS = 1
FAIL_FAST = True
DIAGNOSTIC = 'test_public_entry_ci_runtime.CIEntryEvidence.test_stopped_registry_capture_precedes_inherited_exact_verdict_and_disposition'
ASSIGNMENT = 'cf-unit-ci-shard-v1'
AGGREGATE = 'cf-unit-shard-outcomes-v1'
TIERS = ('unit', 'integration')
PROC_TEST = 'test_main_fixture_reports.MainCleanup.test_unrelated_process_exits_after_proc_stat_open_without_aborting_normal_stop'
PROC_FILE = 'main-proc-cleanup.json'
PROC_SOURCE = 'tests/unit/test_main_fixture_reports.py'
PROC_FORMAT = 'cf-main-proc-cleanup-diagnostic-v1'
PROC_ERRORS = {'identity', 'address_identity', 'peer_identity', 'stop_response',
    'graceful_bound', 'survivors', 'stale_address', 'stale_socket', 'errno_2',
    'errno_3', 'errno_13', 'errno_32', 'errno_104', 'other'}


def proc_diagnostic(value, run_id, source_sha256):
    """A diagnostic is evidence of a failure, never permission to pass it."""
    require(type(value) is dict and set(value) == {'format', 'selector', 'run_id',
        'source_sha256', 'ownership_before', 'procfd_observed', 'victim_reaped',
        'stop_outcome', 'receipt_status', 'error_categories', 'stages', 'survivors',
        'owner_receipt_match'}, 'closed proc cleanup diagnostic required')
    require(value['format'] == PROC_FORMAT and value['selector'] == PROC_TEST and
        value['run_id'] == run_id and type(run_id) is str and
        re.fullmatch(r'[A-Za-z0-9_-]{1,120}', run_id) and
        value['source_sha256'] == source_sha256 and type(source_sha256) is str and
        re.fullmatch(r'[0-9a-f]{64}', source_sha256), 'proc diagnostic source/test/run differs')
    require(value['ownership_before'] in ('exact', 'absent', 'changed', 'unavailable') and
        value['stop_outcome'] in ('passed', 'failed', 'error') and
        value['receipt_status'] in ('present', 'missing', 'invalid') and
        value['survivors'] in ('none', 'present', 'unknown') and
        all(type(value[k]) is bool for k in ('procfd_observed', 'victim_reaped', 'owner_receipt_match')),
        'proc diagnostic finite observation differs')
    for key, allowed in [('error_categories', PROC_ERRORS),
                         ('stages', {'shutdown_ok', 'shutdown_failed', 'term', 'kill'})]:
        values = value[key]
        require(type(values) is list and len(values) <= len(allowed) and
            all(type(x) is str and x in allowed for x in values) and
            len(values) == len(set(values)), 'proc diagnostic finite category differs')
    return value


def _proc_bytes(path, *, published=False):
    path = Path(path)
    require(not any(parent.is_symlink() for parent in path.parents), 'proc diagnostic linked ancestry')
    info = path.lstat()
    lease = lambda value: (value.st_dev, value.st_ino, value.st_mode, value.st_uid,
        value.st_gid, value.st_nlink, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and
        info.st_nlink == 1 and stat.S_IMODE(info.st_mode) in ((0o600, 0o644) if published else (0o600,)) and
        info.st_size <= 8192,
        'private bounded regular proc diagnostic required')
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        require(lease(os.fstat(descriptor)) == lease(info), 'proc diagnostic changed at open')
        raw = os.read(descriptor, 8193)
        require(len(raw) <= 8192 and lease(os.fstat(descriptor)) == lease(info) and lease(path.lstat()) == lease(info),
            'proc diagnostic changed during read')
    finally:
        os.close(descriptor)
    return raw


def read_proc_diagnostic(path, run_id):
    raw = _proc_bytes(path)
    value = proc_diagnostic(json.loads(raw), run_id,
        hashlib.sha256((ROOT / PROC_SOURCE).read_bytes()).hexdigest())
    return value, raw


def retain_proc_diagnostic(path, pieces, public, run_id):
    """Only the selected original test's actual observation may be published."""
    require(any(PROC_TEST == selector or PROC_TEST.startswith(selector + '.')
        for piece in pieces for selector in piece['selectors']), 'foreign proc diagnostic shard')
    observed = [test for piece in public['pieces'] for test in piece['tests'] if test['id'] == PROC_TEST]
    require(len(observed) == 1 and observed[0]['outcome'] in ('passed', 'failed', 'error'),
        'proc diagnostic original test did not execute')
    return read_proc_diagnostic(path, run_id)


def publish_proc_diagnostic(path, destination, item, pieces, public):
    if path is None or not os.path.lexists(path):
        return
    require(public.get('source') == item['source'] and public.get('run_id') == item['run_id'],
        'proc diagnostic original observation context differs')
    value, _ = retain_proc_diagnostic(path, pieces, public, item['run_id'])
    write(destination, {'format': 'cf-unit-proc-cleanup-evidence-v1',
        'context': {k: item[k] for k in ('source', 'run_id', 'shard', 'shard_plan_sha256')},
        'observation': value})


def verify_proc_diagnostic(path, item, pieces, public):
    # The artifact service restores public files as0644; source capture and
    # publication require0600. No other mode, link or byte rewrite is accepted.
    value = json.loads(_proc_bytes(path, published=True))
    require(type(value) is dict and set(value) == {'format', 'context', 'observation'} and
        value['format'] == 'cf-unit-proc-cleanup-evidence-v1' and
        value['context'] == {k: item[k] for k in ('source', 'run_id', 'shard', 'shard_plan_sha256')},
        'proc diagnostic owning source/shard context differs')
    require(public.get('source') == item['source'] and public.get('run_id') == item['run_id'],
        'proc diagnostic owning original observation differs')
    observed = [test for piece in public['pieces'] for test in piece['tests'] if test['id'] == PROC_TEST]
    require(any(PROC_TEST == selector or PROC_TEST.startswith(selector + '.')
        for piece in pieces for selector in piece['selectors']) and len(observed) == 1 and
        observed[0]['outcome'] in ('passed', 'failed', 'error'),
        'proc diagnostic belongs to another shard/test')
    proc_diagnostic(value['observation'], item['run_id'],
        hashlib.sha256((ROOT / PROC_SOURCE).read_bytes()).hexdigest())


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


def suite_tier(pieces):
    tiers = {piece['tier'] for piece in pieces}
    require(len(tiers) == 1 and tiers <= set(TIERS), 'one engine-free test tier required')
    return next(iter(tiers))


def partition(pieces):
    require(type(pieces) is list and len(pieces) >= COUNT, 'four nonempty shards required')
    runner._validate(pieces, WORKERS, None)
    suite_tier(pieces)
    require(all(piece['requires_engine'] is False for piece in pieces),
            'only a complete engine-free selection may be partitioned')
    # Place the largest declared budgets first. Catalog order and shard index
    # break ties, so every planner/verifier computes the same complete partition
    # without downloaded timings or machine-dependent state.
    parts = [[] for _ in range(COUNT)]
    budgets = [0] * COUNT
    for piece in sorted(pieces, key=lambda piece: -piece['timeout_seconds']):
        shard = min(range(COUNT), key=lambda index: (budgets[index], index))
        parts[shard].append(piece)
        budgets[shard] += piece['timeout_seconds']
    return parts


def owns_diagnostic(pieces):
    return any(DIAGNOSTIC == selector or DIAGNOSTIC.startswith(selector + '.')
               for piece in pieces for selector in piece['selectors'])


def assignment(pieces, shard, minor, run, attempt, source, catalog_sha256):
    require(type(shard) is int and 0 <= shard < COUNT and minor in ('3.11', '3.13') and
            type(run) is str and re.fullmatch(r'[1-9][0-9]*', run) and
            type(attempt) is str and re.fullmatch(r'[1-9][0-9]*', attempt), 'fixed CI coordinates required')
    parts = partition(pieces)
    tier = suite_tier(pieces)
    require(type(catalog_sha256) is str and re.fullmatch(r'[0-9a-f]{64}', catalog_sha256) and
            type(source) is dict and set(source) == {'commit', 'fingerprint'}, 'source/catalog binding required')
    prefix = 'ci-' if tier == 'unit' else 'ci-integration-'
    return {'format': ASSIGNMENT.replace('unit', tier), 'source': source, 'python_minor': minor,
        'run': run, 'attempt': attempt, 'shard': shard, 'count': COUNT,
        'run_id': prefix + run + '-' + attempt + '-py' + minor.replace('.', '') + '-shard' + str(shard),
        'catalog_sha256': catalog_sha256, tier + '_plan_sha256': digest(pieces),
        'shard_plan_sha256': digest(parts[shard]), 'engine': None,
        'diagnostic_required': owns_diagnostic(parts[shard]), 'diagnostic_sha256': None}


def expected_tests(pieces, index):
    selectors = {selector.removeprefix('tests.') for piece in pieces for selector in piece['selectors']}
    # Test IDs have finitely many dotted ancestors. Look those up instead of
    # scanning the full source inventory once for every selected class/method.
    result = set()
    for test in index:
        candidate = test
        while candidate:
            if candidate in selectors:
                result.add(test)
                break
            candidate = candidate.rpartition('.')[0]
    return result


def check_piece_results(public, pieces, expected):
    def duration(value):
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    require(public.get('format') == summary.FORMAT and public.get('outcome') == 'passed' and
        public.get('source_unchanged') is True and public.get('context_unchanged') is True,
        'test shard did not retain a successful unchanged original context')
    require(set(public) == {'format', 'run_id', 'context_unchanged', 'source_unchanged', 'duration_seconds',
        'outcome', 'source', 'python', 'configuration_sha256', 'pieces'} and
        type(public['source']) is dict and set(public['source']) == {'commit', 'fingerprint'} and
        type(public['python']) is dict and set(public['python']) == {'executable', 'version'},
        'closed public test receipt required')
    require(duration(public['duration_seconds']), 'invalid unit duration')
    actual = public.get('pieces')
    require(type(actual) is list and len(actual) == len(pieces), 'test shard piece coverage differs')
    ids = []
    for row, piece in zip(actual, pieces):
        require(type(row) is dict and set(row) == {'id', 'tier', 'selectors', 'outcome', 'exit_code',
            'duration_seconds', 'error_count', 'tests'} and row.get('id') == piece['id'] and row.get('tier') == piece['tier'] and
            row.get('selectors') == piece['selectors'] and row.get('outcome') == 'passed' and
            type(row.get('exit_code')) is int and row['exit_code'] == 0 and
            type(row.get('error_count')) is int and row['error_count'] == 0 and
            type(row.get('tests')) is list and row['tests'], 'failed, missing or foreign test piece')
        require(duration(row['duration_seconds']), 'invalid piece duration')
        for test in row['tests']:
            require(type(test) is dict and set(test) == {'id', 'outcome', 'duration_seconds'} and
                type(test.get('id')) is str and test.get('outcome') == 'passed',
                    'test skipped, failed or incomplete')
            name = test['id'].removeprefix('tests.')
            require(any(name == selector.removeprefix('tests.') or
                name.startswith(selector.removeprefix('tests.') + '.') for selector in piece['selectors']),
                'test belongs to another piece')
            require(duration(test['duration_seconds']), 'invalid test duration')
            ids.append(name)
    require(len(ids) == len(set(ids)) and set(ids) == expected, 'test union differs from original source index')


def verify_union(receipts, pieces, tests, minor, run, attempt, source, catalog_sha256):
    require(type(receipts) is list and len(receipts) == COUNT, 'four exact tier receipts required')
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
            'test shard source, context, assignment, plan or result differs')
        shard_tests = expected_tests(parts[shard], tests)
        check_piece_results(public, parts[shard], shard_tests)
        versions.add(public['python']['version'])
        all_ids.extend(test['id'].removeprefix('tests.') for piece in public['pieces'] for test in piece['tests'])
        combined.extend(public['pieces']); saved.append({'assignment': envelope, 'outcomes': public})
    require(seen == set(range(COUNT)) and len(versions) == 1 and len(all_ids) == len(set(all_ids)) and
            set(all_ids) == tests, 'incomplete or inconsistent full tier union')
    by_id = {piece['id']: piece for piece in combined}
    tier = suite_tier(pieces)
    return {'format': AGGREGATE.replace('unit', tier), 'outcome': 'passed', 'source': source, 'python_minor': minor,
        'run': run, 'attempt': attempt, 'catalog_sha256': catalog_sha256, tier + '_plan_sha256': digest(pieces),
        'context_unchanged': True, 'source_unchanged': True,
        'shards': sorted(saved, key=lambda row: row['assignment']['shard']),
        'pieces': [by_id[piece['id']] for piece in pieces]}


def current(tier='unit'):
    checked, index = catalog.load_with_index()
    pieces = catalog.select(checked, tier=tier)['pieces']
    partition(pieces)
    return pieces, index, runner.source_identity(ROOT), hashlib.sha256(catalog.CATALOG.read_bytes()).hexdigest()


def plan(args):
    pieces, index, source, sha = current(args.tier)
    require(sys.version_info[:2] == tuple(map(int, args.python.split('.'))), 'actual Python minor differs')
    selected = partition(pieces)[args.shard]
    item = assignment(pieces, args.shard, args.python, args.run, args.attempt, source, sha)
    context = runner.receipt_context(selected, WORKERS, root=ROOT, run_id=item['run_id'], fail_fast=FAIL_FAST)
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
        publish_proc_diagnostic(getattr(args, 'proc_diagnostic', None), args.output.parent / PROC_FILE, item, selected, public)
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
        print('test shard publication refused: ' + type(error).__name__, file=sys.stderr)
        return 1


def verify(args):
    require(args.shards_result == 'success', 'one or more original shard jobs did not succeed')
    pieces, index, source, sha = current(args.tier); receipts = []
    prefix = args.tier + '-piece-shard-py-'
    expected_artifacts = {prefix + args.python + '-' + str(n) for n in range(COUNT)}
    require(args.artifacts.is_dir() and {path.name for path in args.artifacts.iterdir()} == expected_artifacts,
            'unknown or missing current test shard artifact')
    for shard in range(COUNT):
        path = args.artifacts / (prefix + args.python + '-' + str(shard))
        require(path.is_dir() and not path.is_symlink(), 'exact current shard artifact missing')
        require({p.name for p in path.iterdir()} <= {'assignment.json', 'outcomes.json', 'stopped-witness.json', PROC_FILE},
                'unknown test shard file')
        envelope = json.loads((path / 'assignment.json').read_text())
        public = json.loads((path / 'outcomes.json').read_text())
        receipts.append((envelope, public))
        if os.path.lexists(path / PROC_FILE):
            verify_proc_diagnostic(path / PROC_FILE,
                assignment(pieces, shard, args.python, args.run, args.attempt, source, sha),
                partition(pieces)[shard], public)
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
        sub.add_argument('--tier', choices=TIERS, default='unit')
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
    sub.add_argument('--proc-diagnostic', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'plan': plan(args)
        elif args.command == 'publish': return publish(args)
        else: verify(args)
        return 0
    except (OSError, ValueError, TypeError, KeyError) as error:
        if args.command == 'verify' and not args.output.exists():
            write(args.output, {'format': AGGREGATE.replace('unit', args.tier), 'outcome': 'failed', 'run': args.run,
                'attempt': args.attempt, 'python_minor': args.python, 'failure_category': type(error).__name__})
        print('CI test shard refused: ' + type(error).__name__, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
