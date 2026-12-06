"""Actual authenticated helper/source/configured controls; no provider/container."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest

from scripts.build_native_control_probe import ENGINE_COMMIT, ENGINE_SOURCE_FINGERPRINT
from scripts.build_retained_source_request import build

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / 'tests/fixtures/retained_source_consumer.py'


class AuthenticatedSource(unittest.TestCase):
    def test_actual_current_capture_source_and_controls_share_original_owner_and_deadline(self):
        selected = os.environ.get('CF_PLAN_ENGINE')
        if not selected:
            self.skipTest('requires the explicit authenticated source component test artifact')
        import tempfile
        # The engine creates a Unix socket beneath TMPDIR; the catalog's full
        # piece path can exceed its platform path bound. Keep only this child
        # service's temporary state beneath a short, independently owned root.
        with tempfile.TemporaryDirectory(prefix='cf-retained-source-') as directory, \
                tempfile.TemporaryDirectory(prefix='cf-src-', dir='/tmp') as socket_directory:
            base = Path(directory)
            prepared = build(base / 'request')
            evidence = base / 'evidence'
            wrapper_sha = hashlib.sha256(WRAPPER.read_bytes()).hexdigest()
            env = {**os.environ, 'AW_CF_SOURCE_REQUEST': str(base / 'request/request.json'),
                'AW_CF_SOURCE_REQUEST_SHA': prepared['request_sha256'], 'AW_CF_SOURCE_WRAPPER': str(WRAPPER),
                'AW_CF_SOURCE_WRAPPER_SHA': wrapper_sha, 'AW_CF_SOURCE_EVIDENCE': str(evidence),
                'TMPDIR': socket_directory}
            result = subprocess.run([selected, '-test.run=^TestAuthenticatedRetainedSourceCFConsumer$',
                '-test.count=1', '-test.timeout=25s', '-test.v'], env=env,
                capture_output=True, text=True, timeout=27)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn('SKIP', result.stdout)
            self.assertIn('--- PASS: TestAuthenticatedRetainedSourceCFConsumer/source', result.stdout)
            self.assertIn('--- PASS: TestAuthenticatedRetainedSourceCFConsumer/controlled', result.stdout)
            self.assertEqual({p.name for p in evidence.iterdir()}, {'source.json', 'controlled.json'})
            request = json.loads((base / 'request/request.json').read_bytes())
            task = request['inputs']['component']['task']
            staged = base / 'request/stage'
            summaries = []
            for mode in ('source', 'controlled'):
                report = json.loads((evidence / (mode + '.json')).read_bytes())
                self.assertEqual(report['engine']['commit'], ENGINE_COMMIT)
                self.assertEqual(report['engine']['source_fingerprint'], ENGINE_SOURCE_FINGERPRINT)
                self.assertEqual(report['engine']['dirty'], 'false')
                self.assertEqual(report['request_sha256'], prepared['request_sha256'])
                self.assertEqual(report['wrapper_sha256'], wrapper_sha)
                self.assertEqual(report['execution_authority'], 'none')
                self.assertEqual(report['provider_calls'], 0)
                self.assertIs(report['actual_container'], False)
                current, deadline, consumer = report['current_run'], report['caller_deadline'], report['consumer']
                self.assertEqual(current['original_action']['workflow'], 'workflows/helper.yml')
                self.assertEqual(current['package']['workflow'], 'workflows/source-consumer-fixture.yml')
                self.assertEqual(current['native_plan_identity'], report['native_plan_identity'])
                self.assertEqual(current['phase'], 'execute')
                self.assertEqual(deadline['version'], 1)
                self.assertEqual(deadline['clock'], 'linux-clock-monotonic-v1')
                self.assertGreater(deadline['end_ns'], 0)
                self.assertEqual(deadline['scope']['runtime_owner'], current['runtime_owner'])
                for key, value in current['original_action'].items():
                    if key != 'workflow': self.assertEqual(deadline['scope']['context'][key], value)
                self.assertEqual(consumer['execution_authority'], 'none')
                self.assertEqual(consumer['source']['native_plan_identity'], current['native_plan_identity'])
                self.assertEqual(consumer['source']['source_manifest_id'], current['provenance']['source_digest'])
                if mode == 'source':
                    self.assertEqual(consumer['file_count'], len(prepared['files']))
                    self.assertEqual(consumer['manifest_sha256'], hashlib.sha256((staged / 'native-controls.json').read_bytes()).hexdigest())
                    self.assertEqual(consumer['native_sha256'], hashlib.sha256((staged / 'workflows/native.yml').read_bytes()).hexdigest())
                else:
                    self.assertEqual(consumer['model'], 'gpt-5.4-mini')
                    self.assertEqual(consumer['effort'], 'low')
                    self.assertEqual(consumer['turns'], 8)
                    self.assertEqual(consumer['skill_status'], 'none')
                    self.assertEqual(consumer['definition_sha256'], task['native_control']['definition_sha256'])
                summaries.append(report)
            # Retain actual identities and caps in the catalog's bounded stdout
            # evidence. The engine reports contain no task-state capability.
            print(json.dumps({'kind': 'cf-authenticated-source-component-results-v1', 'records': summaries}, sort_keys=True))
