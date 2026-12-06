"""Genuine selected helper capability/source/controls; no native execution."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.build_selected_source_request import build

ENGINE_COMMIT = '002bb499323cbb3a46be41f95602a127e3b8854f'
ENGINE_FINGERPRINT = 'f756b603463c9fe29b7b04d3272f918bae7f4c9d390ada6742a141d7c6866322'
WRAPPER = Path(__file__).resolve().parent / 'fixtures/selected_source_consumer.py'
MODES = ('selected', 'selected-stale-owner', 'selected-expired', 'selected-remap', 'selected-final-revoked')


class SelectedAuthenticated(unittest.TestCase):
    def test_codex_source_controls_original_owner_and_refusals(self):
        engine = os.environ.get('CF_PLAN_ENGINE')
        if not engine: self.skipTest('requires explicit authenticated selected component test artifact')
        self.qualify(False, engine)

    def test_claude_read_child_source_controls_original_owner_and_refusals(self):
        engine = os.environ.get('CF_PLAN_ENGINE')
        if not engine: self.skipTest('requires explicit authenticated selected component test artifact')
        self.qualify(True, engine)

    def qualify(self, child, engine):
        with tempfile.TemporaryDirectory(prefix='cf-selected-component-') as directory, \
                tempfile.TemporaryDirectory(prefix='cf-sel-', dir='/tmp') as socket_directory:
            base = Path(directory)
            prepared = build(base / 'request', child=child)
            wrapper_sha = hashlib.sha256(WRAPPER.read_bytes()).hexdigest()
            env = {**os.environ, 'TMPDIR': socket_directory, 'AW_CF_SELECTED_REQUEST': str(base / 'request/request.json'),
                'AW_CF_SELECTED_REQUEST_SHA': prepared['request_sha256'], 'AW_CF_SELECTED_WRAPPER': str(WRAPPER),
                'AW_CF_SELECTED_WRAPPER_SHA': wrapper_sha, 'AW_CF_SELECTED_EVIDENCE': str(base / 'evidence')}
            result = subprocess.run([engine, '-test.run=^TestAuthenticatedSelectedSourceCFConsumer$',
                '-test.count=1', '-test.timeout=25s', '-test.v'], env=env, capture_output=True, text=True, timeout=27)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn('SKIP', result.stdout)
            self.assertEqual({p.name for p in (base / 'evidence').iterdir()}, {mode + '.json' for mode in MODES})
            records = []
            for mode in MODES:
                report = json.loads((base / 'evidence' / (mode + '.json')).read_bytes())
                self.assertEqual(report['engine']['commit'], ENGINE_COMMIT)
                self.assertEqual(report['engine']['source_fingerprint'], ENGINE_FINGERPRINT)
                self.assertEqual(report['engine']['dirty'], 'false')
                self.assertEqual(report['request_sha256'], prepared['request_sha256'])
                self.assertEqual(report['wrapper_sha256'], wrapper_sha)
                self.assertEqual(report['execution_authority'], 'none')
                self.assertEqual(report['provider_calls'], 0)
                self.assertIs(report['actual_container'], False)
                current, deadline, consumer = report['current_run'], report['caller_deadline'], report['consumer']
                self.assertEqual(current['original_action']['workflow'], 'workflows/helper.yml')
                self.assertEqual(current['native_plan_identity'], report['native_plan_identity'])
                self.assertEqual(deadline['scope']['runtime_owner'], current['runtime_owner'])
                for key, value in current['original_action'].items():
                    if key != 'workflow': self.assertEqual(deadline['scope']['context'][key], value)
                self.assertEqual(consumer['execution_authority'], 'none')
                if mode == 'selected':
                    self.assertEqual([r['operation'] for r in report['operations']], ['get_current_run',
                        'get_current_source_closure_v1', 'inspect_selected_component_controls_v1', 'get_current_run'])
                    self.assertTrue(all(r['status'] == 200 for r in report['operations']))
                    self.assertEqual(consumer['source']['native_plan_identity'], current['native_plan_identity'])
                    self.assertEqual(consumer['source']['source_manifest_id'], current['provenance']['source_digest'])
                    controls = consumer['controls']; skill = controls['selected_skill']
                    self.assertEqual(controls['scoped']['skill_status'], 'admitted')
                    self.assertEqual(controls['effective_controls']['model'], 'claude-sonnet-4-6' if child else 'gpt-5.4')
                    self.assertEqual(skill['effective_parent_tools'], ['Read'] if child else [])
                    self.assertEqual(skill['resolved_effort'], 'high' if child else '')
                    self.assertTrue(skill['continuation_requires_evidence'])
                    reader = consumer['reader']
                    self.assertLess(reader['finished_ns'], reader['end_ns'])
                    self.assertLessEqual(reader['end_ns'], deadline['end_ns'])
                    self.assertLessEqual(reader['end_ns'] - reader['started_ns'], 2_000_000_000)
                    self.assertEqual(reader['cap_ns'], 2_000_000_000)
                else:
                    self.assertIs(consumer['refused'], True)
                    self.assertEqual(consumer['injury'], mode)
                    if mode == 'selected-expired': self.assertEqual(report['operations'], [])
                    elif mode == 'selected-stale-owner': self.assertEqual(len(report['operations']), 1)
                    else:
                        last = report['operations'][-1]
                        self.assertEqual(last['status'], 409 if mode == 'selected-remap' else 401)
                        if mode == 'selected-remap':
                            self.assertEqual(json.loads(last['error']), {'error': 'helper_selected_component_source_mapping_differs'})
                        else: self.assertEqual(last['error'], 'inactive task-state capability\n')
                records.append(report)
            print(json.dumps({'kind': 'cf-selected-authenticated-component-results-v1', 'required_child': child,
                              'records': records}, sort_keys=True))
