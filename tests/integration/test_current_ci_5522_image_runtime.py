"""Explicit real-engine scenarios, separate from offline fixture controls."""
from test_current_ci_5522_image import *
import unittest


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_BUNDLE'),
                     'explicit exact local current engine component inputs required')
class CurrentEngineArtifact(unittest.TestCase):
    def test_exact_current_CLI_guardians_and_reported_identity_match_closed_tuple(self):
        frozen = current_engine()
        observed = subprocess.run([os.environ['CF_PLAN_ENGINE'], 'version'], capture_output=True,
            check=True, timeout=3, env={'PATH': os.defpath, 'LANG': 'C.UTF-8'})
        actual = json.loads(observed.stdout)
        self.assertEqual({key: actual[key] for key in frozen['engine_identity']}, frozen['engine_identity'])
        self.assertIs(frozen['released'], False)
        self.assertIs(frozen['application_runtime_qualified'], False)
        self.assertEqual(current_engine(), frozen)
        changed = copy.deepcopy(frozen)
        changed['bundle']['build']['commit'] = '0' * 40
        with patch('tests.current_ci_5522_component.engine_binding', return_value=changed):
            with self.assertRaisesRegex(ValueError, 'differs from fixed component'):
                current_engine()



@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_CURRENT_CI_IMAGE_RECEIPT'),
                     'explicit genuine current-source image inputs required')
class CurrentImageContent(unittest.TestCase):
    def test_actual_seven_image_files_match_frozen_current_source_without_transport_execution(self):
        value = current_receipt(); podman = shutil.which('podman'); self.assertIsNotNone(podman)
        environment = {key: os.environ[key] for key in ('PATH', 'HOME', 'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME',
            'XDG_DATA_HOME', 'TMPDIR') if key in os.environ}
        configure_storage(environment, value['podman_info']['store'], Path(os.environ['CF_F03F_RUNTIME_DIR']))
        name = 'cf-current-ci-content-' + uuid.uuid4().hex
        try:
            observed = subprocess.run([podman, 'run', '--rm', '--name', name, '--network=none',
                '--read-only', '--user=0', '--entrypoint', '/usr/local/bin/python3',
                value['image_id'], '-c', image.PROBE],
                env=environment, capture_output=True, check=True, timeout=5)
        finally:
            subprocess.run([podman, 'rm', '--ignore', '--force', name], env=environment,
                capture_output=True, check=True, timeout=3)
        self.assertEqual(json.loads(observed.stdout), value['content_files'])
        self.assertIs(value['transport_executed'], False)
        self.assertEqual(current_receipt(), value)



@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'explicit original public CI current-image runtime inputs required')
class CurrentPublicCIRuntime(unittest.TestCase):
    def test_codex_exact_head_success_and_lookup_reentry(self):
        component = CurrentCIRuntimeBoundary(self, 'success'); component.prepare(); component.execute()

    def test_codex_five_cycle_failed_attempt_and_lookup_reentry(self):
        component = CurrentCIRuntimeBoundary(self, 'failure'); component.prepare(); component.execute()

    def test_codex_configured_exception_and_lookup_reentry(self):
        component = CurrentCIRuntimeBoundary(self, 'configured-exception'); component.prepare(); component.execute()

    def test_claude_exact_head_success_and_lookup_reentry(self):
        component = CurrentCIRuntimeBoundary(self, 'success', 'claude'); component.prepare(); component.execute()
