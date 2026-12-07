"""SCRIPTED allowed ports/finite Python CLI only; no actual cold qualification."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import package
from tests import test_installed_selected_controls_engine as cold
from tests.selected_cold_fixture import cold_fixture

ROOT = Path(__file__).resolve().parents[1]


def finite_cli(mode, args):
    """Finite source copy, never a canonical CLI/generator or accepted report."""
    if args == ['version']:
        print(json.dumps({'commit': cold.ENGINE_COMMIT, 'source_fingerprint': 'a' * 64, 'dirty': 'false'}))
        return
    if args[:2] == ['plugin', 'build']:
        source = Path(args[-1]); output = Path(args[args.index('--output') + 1])
        install = output / 'cf-workflows/plugins/cf-workflows'
        shutil.copytree(source, install)
        descriptor = package.parse_descriptor((source / 'plugin.yaml').read_bytes())
        binding = next(item for item in descriptor['skills'] if item['name'] == 'dk-pr-fix')
        (install / 'dispatchers').mkdir(exist_ok=True)
        (install / 'dispatchers/dk-pr-fix.json').write_text(json.dumps(package.dispatcher_manifest(source, binding, build_modes=True)))
        return
    if args[:2] != ['plugin', 'dispatch']:
        raise AssertionError('unknown SCRIPTED finite CLI call')
    workspace = Path(args[args.index('--workspace') + 1])
    install = Path(args[args.index('--plugin-root') + 1])
    document = json.loads(Path(args[args.index('--request-file') + 1]).read_bytes())
    # Inspect the actual authored configuration emitted by _case, not a copied dictionary.
    auth = [line.strip() for line in (workspace / 'agents.yml').read_text().splitlines()
            if line.strip().startswith('authentication:')]
    assert auth == ['authentication: {mode: native, credential-file: absent-cold-native-auth-reference}',
                    'authentication: {mode: native, credential-file: absent-auth.json}'], auth
    assert not (workspace / 'absent-cold-native-auth-reference').exists()
    assert not (workspace / 'absent-auth.json').exists()
    namespace = {'__name__': 'scripted_actual_A_HOST'}
    exec(compile(cold.HOST, 'actual-A-HOST', 'exec'), namespace)
    class Port:
        def read_asset(self, name):
            return b'complete SCRIPTED original asset\x00'
        def package_identity(self, **kw):
            return {'SCRIPTED_NONAUTHORITY': {'original': True, 'input': kw}}
        def inspect_component_controls_v1(self, **kw):
            if mode == 'port-error':
                raise RuntimeError('SCRIPTED original A port failure')
            if mode == 'pending':
                os.write(2, b'SCRIPTED original A pending port\n')
                os._exit(7)
            return {'SCRIPTED_NONAUTHORITY': 'full component response', 'input': kw}
        def inspect_plan_pure_v1(self, **kw):
            return {'SCRIPTED_NONAUTHORITY': 'full pure response', 'input': kw}
    class Transport:
        def __init__(self, context, port, **kw):
            self.port = port
        def structural_admission(self, **kw):
            self.port.read_asset('host/cf_workflows/source-installation.json')
            self.port.package_identity(original='SCRIPTED original package')
            self.port.inspect_component_controls_v1(component={'original': 'SCRIPTED component'})
            self.port.inspect_plan_pure_v1(session={'purpose': 'validation', 'native_role': 'configuration-validator'})
            raise AssertionError('SCRIPTED original A HOST primary')
    # Keep the complete actual HOST and its original port caller. Only the
    # underlying transport/ports are finite data; no accepted graph is returned.
    namespace['SelectedSemanticTransport'] = Transport
    namespace['dispatch']({'scope': {'original_root': str(install), 'workspace': str(workspace)},
                           'request': document}, Port())


def run_inner():
    parent = Path(os.environ['CF_A_RAW_CASE_ROOT']); mode = os.environ['CF_A_RAW_MODE']
    source = Path(cold.__file__).resolve().parents[1]
    destination = parent / 'receipt.json'
    binding = {'engine_commit': cold.ENGINE_COMMIT, 'source_fingerprint': 'a' * 64,
        'engine_sha256': hashlib.sha256(Path(sys.executable).resolve().read_bytes()).hexdigest(),
        'consumer_tree': subprocess.check_output(['git', 'rev-parse', 'HEAD^{tree}'], cwd=source).decode().strip(),
        'test_source_sha256': hashlib.sha256(Path(cold.__file__).read_bytes()).hexdigest()}
    (parent / 'binding.json').write_text(json.dumps(binding))
    original = subprocess.Popen
    def launch(argv, **kw):
        if argv[0] != str(Path(sys.executable).resolve()):
            return original(argv, **kw)
        base = Path(kw['cwd'])
        if argv[1:] == ['version']:
            info = base.stat()
            (parent / 'owned-base.json').write_text(json.dumps({'path': str(base), 'device': info.st_dev, 'inode': info.st_ino}))
        program = 'import sys;sys.path[:0]=' + repr([str(ROOT / 'tests'), str(ROOT)]) + ';import test_selected_controls_raw_retention as w;w.finite_cli(' + repr(mode) + ',sys.argv[1:])'
        return original([sys.executable, '-B', '-c', program, *argv[1:]], **kw)
    with patch.dict(os.environ, CF_PLAN_ENGINE=str(Path(sys.executable).resolve()),
            CF_SELECTED_CONTROLS_BINDING=str(parent / 'binding.json'),
            CF_SELECTED_CONTROLS_RECEIPT=str(destination)), patch.object(cold.subprocess, 'Popen', side_effect=launch):
        cold.SelectedControlsEngine()._case('codex')


def inner_case():
    return unittest.FunctionTestCase(run_inner)


class RawRetention(unittest.TestCase):
    def setUp(self):
        self.witness_root = os.environ.get('CF_A_RAW_WITNESS_ROOT')
        if self.witness_root is None:
            owned = tempfile.TemporaryDirectory(prefix='A-raw-witness-', dir='/tmp')
            self.addCleanup(owned.cleanup)
            self.witness_root = owned.name

    def test_real_outer_cleanup_keeps_actual_HOST_raw_and_original_failure(self):
        for mode in ('primary', 'port-error', 'pending'):
            with self.subTest(mode=mode):
                parent = Path(tempfile.mkdtemp(prefix='A-raw-outer-', dir=self.witness_root))
                plan = {'schema_version': 1, 'pieces': [{'id': 'scripted-A-original-case', 'tier': 'unit',
                    'selectors': ['test_selected_controls_raw_retention.inner_case'], 'timeout_seconds': 8, 'requires_engine': False}]}
                (parent / 'plan.json').write_text(json.dumps(plan))
                environment = dict(os.environ, CF_A_RAW_CASE_ROOT=str(parent), CF_A_RAW_MODE=mode)
                result = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/run_test_pieces.py'), '--plan',
                    str(parent / 'plan.json'), '--jobs', '1', '--report', str(parent / 'report.json')],
                    cwd=ROOT, env=environment, capture_output=True, timeout=10)
                (parent / 'outer.stdout').write_bytes(result.stdout); (parent / 'outer.stderr').write_bytes(result.stderr)
                self.assertEqual(result.returncode, 1)
                report = json.loads((parent / 'report.json').read_bytes())
                self.assertEqual(report['outcome'], 'failed')
                error = report['pieces'][0]['tests'][0]['error']
                expected = {'primary': 'AssertionError: SCRIPTED original A HOST primary',
                    'port-error': 'RuntimeError: SCRIPTED original A port failure',
                    'pending': 'SCRIPTED original A pending port'}[mode]
                self.assertIn(expected, error)
                self.assertNotIn('AttributeError', error)
                identity = json.loads((parent / 'owned-base.json').read_bytes()); base = Path(identity['path'])
                self.assertTrue(base.is_dir(), 'real outer runner removed original A failure base')
                self.assertEqual((base.stat().st_dev, base.stat().st_ino), (identity['device'], identity['inode']))
                self.assertEqual(base.parent, parent)
                self.assertFalse(Path(report['pieces'][0]['argv'][0]).is_relative_to(base)) if 'argv' in report['pieces'][0] else None
                journal = base / 'selected-cold-operations.jsonl'; raw = journal.read_bytes()
                self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
                events = [json.loads(line) for line in raw.splitlines()]
                requests = [x for x in events if x['phase'] == 'request']
                responses = [x for x in events if x['phase'] == 'response']
                self.assertEqual([x['operation'] for x in requests], ['read_asset', 'package_identity',
                    'inspect_component_controls_v1'] + (['inspect_plan_pure_v1'] if mode == 'primary' else []))
                self.assertEqual(len(responses), 4 if mode == 'primary' else 2)
                self.assertEqual(base64.b64decode(responses[0]['response']['base64']), b'complete SCRIPTED original asset\x00')
                if mode == 'pending':
                    self.assertEqual(events[-1]['phase'], 'request')
                else:
                    self.assertEqual(events[-1]['phase'], 'host_error')
                    self.assertIn('SCRIPTED original A', events[-1]['error']['message'])
                receipt = json.loads((parent / 'receipt.json').read_bytes())
                self.assertFalse(receipt['success']); self.assertEqual(receipt['base_disposal'], 'preserved')
                self.assertEqual(len(receipt['commands']), 3)
                self.assertEqual(receipt['commands'][-1]['returncode'], 7 if mode == 'pending' else 1)
                for command in receipt['commands']:
                    self.assertTrue(command['stopped']); self.assertTrue(command['capture_complete'])
                    self.assertEqual((base / command['stdout_path']).read_bytes().decode(errors='replace'), command['stdout'])
                    self.assertEqual((base / command['stderr_path']).read_bytes().decode(errors='replace'), command['stderr'])
                self.assertFalse(Path(os.environ.get('TMPDIR', tempfile.gettempdir())).is_relative_to(base))

    def test_success_disposal_and_capture_refusals_keep_original_bytes(self):
        for mode in ('success', 'receipt-failure', 'source-bound', 'journal-bound', 'symlink'):
            with self.subTest(mode=mode):
                parent = Path(tempfile.mkdtemp(prefix='A-raw-control-', dir=self.witness_root))
                destination = parent / 'receipt.json'
                receipt = {'commands': []}; primary = RuntimeError('SCRIPTED original receipt control primary')
                original_open = Path.open
                def opened(path, *args, **kw):
                    if path == destination and mode == 'receipt-failure':
                        raise OSError('SCRIPTED receipt write refused')
                    return original_open(path, *args, **kw)
                try:
                    with patch.object(Path, 'open', opened), cold_fixture(self, prefix='A-finite-control-',
                            receipt=receipt, directory=parent) as owned:
                        base = owned['base']; owned['destination'] = destination
                        owned['environment'] = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_CTYPE': 'C.UTF-8'}
                        owned['command']([sys.executable, '-c', "print('SCRIPTED full successful child')"], base, 1)
                        source = base / 'source'; source.mkdir(); (source / 'original').write_bytes(b'complete original source\x00')
                        if mode == 'source-bound':
                            (source / 'original').write_bytes(b'x' * ((8 << 20) + 1))
                        if mode == 'symlink':
                            (source / 'link').symlink_to(source / 'original')
                        journal = base / 'selected-cold-operations.jsonl'
                        journal.write_bytes(b'{"phase":"response","SCRIPTED_NONAUTHORITY":true}\n'); journal.chmod(0o600)
                        if mode == 'journal-bound':
                            journal.write_bytes(b'x' * ((16 << 20) + 1))
                        receipt.update(cold.retain_controls(base, {'source': source}))
                        if mode == 'receipt-failure':
                            raise primary
                        receipt['success'] = True
                except BaseException as error:
                    if mode == 'success': raise
                    if mode == 'receipt-failure': self.assertIs(error, primary)
                    else: self.assertIsInstance(error, ValueError)
                    self.assertTrue(base.is_dir()); self.assertTrue((base / 'command-0.stdout').is_file())
                    self.assertTrue(journal.is_file())
                    if mode != 'receipt-failure': self.assertIn('exceed' if mode.endswith('bound') else 'regular', str(error))
                else:
                    self.assertFalse(base.exists(), 'success may dispose only after durable full receipt')
                    saved = json.loads(destination.read_bytes())
                    data = saved['retained_source_bytes']['source/original']
                    self.assertEqual(base64.b64decode(data['base64']), b'complete original source\x00')
                    self.assertEqual(saved['retained_source_total_bytes'], sum(len(base64.b64decode(row['base64']))
                        for row in saved['retained_source_bytes'].values() if row['kind'] == 'file'))
                    self.assertEqual(saved['operation_journal']['sha256'], hashlib.sha256(base64.b64decode(saved['operation_journal']['base64'])).hexdigest())
                    self.assertEqual(saved['base_disposal'], 'eligible')

    def test_lossless_content_dedup_preserves_all_roots_and_explicit_bounds(self):
        # Ordinary owned files and a finite child exercise the genuine collector
        # and durable disposal; no accepted graph or engine output is supplied.
        unit = 1 << 20
        modes = ('duplicates', 'unique-overflow', 'logical-overflow', 'entry-overflow',
                 'exact-unique-bound', 'exact-logical-bound', 'hardlink')
        for mode in modes:
            with self.subTest(mode=mode):
                parent = Path(tempfile.mkdtemp(prefix='A-lossless-', dir=self.witness_root))
                base = None
                receipt = {'commands': []}
                destination = parent / 'receipt.json'
                try:
                    with cold_fixture(self, prefix='A-lossless-owned-', receipt=receipt, directory=parent) as owned:
                        base = owned['base']; owned['destination'] = destination
                        owned['environment'] = {'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'LC_CTYPE': 'C.UTF-8'}
                        roots = {name: base / name for name in ('installed', 'derived', 'workspace', 'retained')}
                        # A nested root also appears in retained: path suppression
                        # must remain distinct from equal-content deduplication.
                        roots['derived'] = roots['retained'] / 'derived'
                        for root in roots.values(): root.mkdir(parents=True, exist_ok=True)
                        expected = {}
                        def original(path, raw, permissions=0o600):
                            path.write_bytes(raw); path.chmod(permissions)
                            expected[path.relative_to(base).as_posix()] = (raw, permissions)
                        if mode == 'duplicates':
                            raw = b'captured-original\x00' * ((9 * unit // 4) // 18) + b'x' * ((9 * unit // 4) % 18)
                            self.assertEqual(len(raw), 9 * unit // 4)
                            for name in ('installed', 'derived', 'workspace', 'retained'):
                                original(roots[name] / 'original', raw, 0o640 if name == 'workspace' else 0o600)
                            owned['command']([sys.executable, '-c', "print('complete finite original output')"], base, 1)
                        elif mode == 'unique-overflow':
                            original(roots['installed'] / 'original', b'x' * (8 * unit))
                            original(roots['workspace'] / 'different', b'y')
                        elif mode == 'logical-overflow':
                            for name in ('installed', 'derived', 'workspace'):
                                original(roots[name] / 'original', b'x' * (8 * unit))
                        elif mode == 'entry-overflow':
                            for number in range(4097): original(roots['installed'] / str(number), b'')
                        elif mode == 'exact-unique-bound':
                            original(roots['installed'] / 'original', b'x' * (8 * unit))
                            original(roots['workspace'] / 'empty', b'')
                        elif mode == 'exact-logical-bound':
                            original(roots['installed'] / 'original', b'x' * (8 * unit))
                            original(roots['workspace'] / 'same', b'x' * (8 * unit), 0o640)
                        else:
                            original(roots['installed'] / 'original', b'original hardlinked bytes')
                            os.link(roots['installed'] / 'original', roots['workspace'] / 'hardlink')
                        journal = base / 'selected-cold-operations.jsonl'
                        journal.write_bytes(b'{"phase":"response","SCRIPTED_NONAUTHORITY":true}\n'); journal.chmod(0o600)
                        receipt.update(cold.retain_controls(base, roots))
                        receipt['success'] = True
                except ValueError as error:
                    if base is None: raise
                    self.assertTrue(base.is_dir(), 'capture refusal must preserve original base')
                    self.assertTrue(journal.is_file())
                    if mode in ('duplicates', 'exact-unique-bound', 'exact-logical-bound'):
                        # On the old collector this is the genuine aggregate-byte
                        # guard, after actual owned-file reads, not fixture setup.
                        self.assertEqual(str(error), 'cold capture exceeds byte bound')
                        raise AssertionError('lossless required original bytes must fit the bounded deduplicated receipt; '
                                             'original collector refused: ' + str(error)) from error
                    self.assertIn({'unique-overflow': 'unique byte bound', 'logical-overflow': 'logical byte bound',
                                   'entry-overflow': 'file bound', 'hardlink': 'regular files'}[mode], str(error))
                    self.assertFalse(receipt.get('success', False))
                else:
                    self.assertIn(mode, ('duplicates', 'exact-unique-bound', 'exact-logical-bound'))
                    self.assertFalse(base.exists(), 'only a durable lossless receipt permits original disposal')
                    saved = json.loads(destination.read_bytes())
                    entries = saved['retained_source_bytes']
                    expanded, unique, seen = 0, 0, {}
                    for relative, row in entries.items():
                        if row['kind'] != 'file': continue
                        self.assertEqual(set(row), {'kind', 'mode', 'sha256', 'bytes',
                                                    'same_as' if 'same_as' in row else 'base64'})
                        if 'same_as' in row:
                            first = row['same_as']
                            self.assertIn(first, seen, 'references must point to an earlier full row')
                            self.assertIn('base64', entries[first], 'reference chains are forbidden')
                            raw = seen[first]
                        else:
                            raw = base64.b64decode(row['base64'], validate=True)
                            seen[relative] = raw; unique += len(raw)
                        expanded += len(raw)
                        self.assertEqual((len(raw), hashlib.sha256(raw).hexdigest()), (row['bytes'], row['sha256']))
                        if relative in expected: self.assertEqual((raw, row['mode']), expected.pop(relative))
                    self.assertFalse(expected, 'every original path, mode and complete byte string is required')
                    self.assertEqual(saved['retained_source_total_bytes'], expanded)
                    self.assertEqual(saved['retained_source_unique_bytes'], unique)
                    self.assertLessEqual(unique, 8 * unit); self.assertLessEqual(expanded, 16 * unit)
                    self.assertEqual(set(saved['retained_source_roots']), set(roots) | {
                        'raw-' + row[name] for row in saved['commands'] for name in ('stdout_path', 'stderr_path')})
                    self.assertEqual(base64.b64decode(saved['operation_journal']['base64']),
                                     b'{"phase":"response","SCRIPTED_NONAUTHORITY":true}\n')
                    self.assertEqual(saved['base_disposal'], 'eligible')
                    if mode == 'duplicates':
                        self.assertGreater(expanded, 8 * unit)
                        self.assertLess(unique, 3 * unit)
                        self.assertTrue(all(row['stopped'] and row['capture_complete'] for row in saved['commands']))
