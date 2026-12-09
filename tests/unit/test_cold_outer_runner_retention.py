"""Real nested executor cleanup; finite SCRIPTED HOST operations, no engine."""
import base64
import copy
import inspect
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import run_test_pieces as runner
from tests.selected_cold_fixture import cold_fixture, digest
from tests.test_default_preflight_raw_retention import actual_caller
from tests.test_installed_default_preflight_engine_runtime import HOST

PRIMARY = 'SCRIPTED original host refusal after complete response'
REQUEST = {'intent': {'scope': {'skill':'dk-pr-fix'}}, 'exact':['request','é',17]}
RESPONSE = {'bound':False, 'complete':{'raw':['response','é',23]}}


def worker_case():
    class Worker(unittest.TestCase):
        def runTest(self):
            external = Path(os.environ['CF_COLD_RETENTION_CASE'])
            mode = os.environ['CF_COLD_RETENTION_MODE']
            receipt = {'commands':[], 'case':mode}
            # Same test reaches the old real failure/cleanup, without an API TypeError.
            arguments = {'directory':external} if 'directory' in inspect.signature(cold_fixture).parameters else {}
            with cold_fixture(self, prefix='outer-retention-', receipt=receipt, **arguments) as owned:
                base = owned['base']
                (external/'coordinates.json').write_text(json.dumps({'base':str(base),
                    'worker_tmp':os.environ['TMPDIR'], 'work_end':owned['work_end']}))
                destination = external/'receipt.json'
                owned['destination'] = destination
                namespace = {}
                exec(compile(HOST, '<actual-baseline-HOST>', 'exec'), namespace)
                caller = actual_caller(namespace)
                class Scripted:
                    def inspect_workflow_pure_v1(self, *, workflow):
                        self_request = copy.deepcopy(workflow)
                        assert self_request == REQUEST
                        return copy.deepcopy(RESPONSE)
                def stimulus(context, engine, capture):
                    port = caller(context, engine, capture)
                    self.assertEqual(port.inspect_workflow_pure_v1(workflow=REQUEST), RESPONSE)
                    if mode != 'success': raise AssertionError(PRIMARY)
                namespace['_dispatch'] = stimulus
                context = {'scope':{'original_root':str(base/'installed')}}
                if mode == 'receipt-failure':
                    original = Path.open
                    def refused(path, *args, **kw):
                        if path == destination: raise OSError('SCRIPTED external receipt write failure')
                        return original(path, *args, **kw)
                    with patch.object(Path, 'open', refused):
                        # Context exit is inside the patch, so real finish fails its receipt write.
                        owned['destination'] = external/'blocked-receipt'
                        (external/'blocked-receipt').mkdir()
                        namespace['dispatch'](context, Scripted())
                else:
                    namespace['dispatch'](context, Scripted())
                raw = (base/'default-cold-operations.jsonl').read_bytes()
                receipt.update(success=True, operation_journal={'sha256':digest(raw),
                    'base64':base64.b64encode(raw).decode()})
    return Worker()


class OuterLifetime(unittest.TestCase):
    def nested(self, mode):
        external = Path(tempfile.mkdtemp(prefix='cold-outer-'+mode+'-',
            dir=os.environ.get('CF_COLD_RETENTION_WITNESS_ROOT')))
        print('COLD_OUTER_WITNESS', str(external), flush=True)
        piece = {'id':'actual-outer-'+mode, 'tier':'unit',
            'selectors':['test_cold_outer_runner_retention.worker_case'],
            'timeout_seconds':10,'requires_engine':False}
        with patch.dict(os.environ, {'CF_COLD_RETENTION_CASE':str(external),
                                     'CF_COLD_RETENTION_MODE':mode}):
            report = runner.run_pieces([piece], jobs=1, run_id='cold-outer-'+mode)
        (external/'runner-report.json').write_text(json.dumps(report,indent=2)+'\n')
        coordinates = json.loads((external/'coordinates.json').read_bytes())
        self.assertFalse(Path(coordinates['worker_tmp']).exists(), 'genuine outer executor did not clean its TMPDIR')
        return external, report, Path(coordinates['base'])

    def test_failed_host_raw_and_primary_survive_real_outer_runner_cleanup(self):
        external, report, base = self.nested('failure')
        self.assertEqual(report['outcome'], 'failed')
        self.assertIn(PRIMARY, report['pieces'][0]['tests'][0]['error'])
        receipt = json.loads((external/'receipt.json').read_bytes())
        self.assertIn(PRIMARY, receipt['failure'])
        self.assertEqual(receipt['base_disposal'], 'preserved')
        self.assertTrue(base.is_dir(), 'outer runner destroyed the preserved owned fixture')
        raw = (base/'default-cold-operations.jsonl').read_bytes()
        events = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual([e['phase'] for e in events], ['request','response','host_error'])
        self.assertEqual(events[0]['request'], REQUEST)
        self.assertEqual(events[1]['response'], RESPONSE)
        self.assertEqual(events[2]['error'], {'type':'AssertionError','message':PRIMARY})
        self.assertEqual((base/'default-cold-operations.jsonl').stat().st_mode & 0o777, 0o600)
        self.assertEqual(base.parent, external)

    def test_success_disposal_root_refusals_and_failed_receipt_preserve_ownership(self):
        external, report, base = self.nested('success')
        self.assertEqual(report['outcome'], 'passed')
        self.assertFalse(base.exists())
        receipt = json.loads((external/'receipt.json').read_bytes())
        raw = base64.b64decode(receipt['operation_journal']['base64'])
        self.assertEqual(digest(raw), receipt['operation_journal']['sha256'])
        self.assertEqual([json.loads(line)['phase'] for line in raw.splitlines()], ['request','response'])
        external, report, base = self.nested('receipt-failure')
        self.assertEqual(report['outcome'], 'failed')
        self.assertIn(PRIMARY, report['pieces'][0]['tests'][0]['error'])
        self.assertTrue(base.is_dir())
        self.assertEqual(json.loads((base/'default-cold-operations.jsonl').read_bytes().splitlines()[1])['response'], RESPONSE)
        self.assertFalse((external/'receipt.json').exists())
        # Root validation must refuse before yielding/launching; no arbitrary parents created.
        root = Path(tempfile.mkdtemp(prefix='cold-invalid-roots-',
            dir=os.environ.get('CF_COLD_RETENTION_WITNESS_ROOT')))
        linked = root/'linked'; linked.symlink_to(root, target_is_directory=True)
        wrong_mode = root/'wrong-mode'; wrong_mode.mkdir(mode=0o755)
        candidates = [root/'missing', linked, wrong_mode, Path('relative'),
                      Path(__file__).resolve().parents[2], Path(os.environ['TMPDIR'])]
        for candidate in candidates:
            with self.subTest(candidate=str(candidate)), self.assertRaises((ValueError,OSError)):
                with cold_fixture(self, prefix='must-not-allocate-',receipt={'commands':[]},directory=candidate):
                    self.fail('invalid evidence root reached caller')
        self.assertFalse((root/'missing').exists())
        self.assertFalse(list(root.rglob('must-not-allocate-*')))
