"""Pure SCRIPTED image-contract controls and explicit genuine current-image scenarios."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import patch

from scripts import current_ci_image as image
from tests.installed_feedback_component import configure_storage
from tests.current_ci_image_component import (CurrentCIRuntimeBoundary, binding, current_receipt,
    engine_binding, current_engine, stage_current_project, deadline_binding, derived_helper,
    verify_deadline_records, RetainedCurrentCIDirectory, current_request, INGRESS)
from tests.installed_feedback_component import FeedbackBoundary
from tests import public_entry_ci_fixture as fixture
from cf_workflows import dk_pr_fix, package, runtime_package
from cf_workflows.installed_sessions import EngineTransport
from scripts import current_ci_artifacts


class CurrentCallerDeadlineContract(unittest.TestCase):
    def test_derived_helper_source_record_passes_real_captured_host_verifier(self):
        with tempfile.TemporaryDirectory() as directory:
            staged=stage_current_project(Path(directory)/'project')
            transport=EngineTransport.__new__(EngineTransport)
            transport.install=staged
            transport.engine=SimpleNamespace(read_asset=lambda name:(staged/name).read_bytes())
            self.assertRegex(transport.verify_installation(),r'^[0-9a-f]{64}$')
            path=staged/runtime_package.MODULES/'source-installation.json'
            original=json.loads(path.read_bytes())
            self.assertEqual(original['files']['workflows/helper.yml'],
                             image.sha((staged/'workflows/helper.yml').read_bytes()))
            self.assertEqual(original['files']['workflows/helpers/current_ci_ingress.py'],image.sha(INGRESS.read_bytes()))
            # Exact causal control for the retained second attempt's refusal.
            injured=copy.deepcopy(original)
            injured['files']['workflows/helper.yml']=deadline_binding()['original_helper_sha256']
            path.write_text(json.dumps(injured))
            with self.assertRaisesRegex(ValueError,'installed source file differs: workflows/helper.yml'):
                transport.verify_installation()
            path.write_text(json.dumps(original))
            (staged/'workflows/helpers/current_ci_ingress.py').write_bytes(b'changed captured ingress')
            with self.assertRaisesRegex(ValueError,'current_ci_ingress.py'):
                transport.verify_installation()

    def test_only_current_component_derives_captured_helper_and_fixed_request(self):
        frozen = deadline_binding()
        original = dk_pr_fix.INSTALL / 'workflows/helper.yml'
        before = original.read_bytes()
        self.assertNotIn(b'caller-deadline:', before)
        self.assertNotIn(b'current_ci_ingress', before)
        self.assertFalse(FeedbackBoundary.propagate_caller_deadline)
        self.assertTrue(CurrentCIRuntimeBoundary.propagate_caller_deadline)
        for name in fixture.CASES:
            self.assertEqual(image.sha(image.canonical(current_request(name))), frozen['requests'][name])
        with tempfile.TemporaryDirectory() as directory:
            staged = stage_current_project(Path(directory) / 'project')
            self.assertEqual((staged / 'workflows/helper.yml').read_bytes(), derived_helper(before))
            self.assertEqual((staged / 'workflows/helpers/current_ci_ingress.py').read_bytes(), INGRESS.read_bytes())
            self.assertEqual(json.loads((staged / dk_pr_fix.CLOSURE).read_bytes())['files'],
                             dk_pr_fix.closure_digests(staged))
        self.assertEqual(original.read_bytes(), before)
        with self.assertRaises(ValueError): derived_helper(derived_helper(before))

    def test_actual_ingress_retains_exact_bytes_private_pair_and_forwards_original_argv(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'current_ci_ingress.py').write_bytes(INGRESS.read_bytes())
            (root / 'action.py').write_text('import sys\nsys.stdout.buffer.write(sys.stdin.buffer.read())\n'
                'sys.stderr.write(repr(sys.argv[1:]))\n')
            raw = b'{ "protocol":"action-v1", "phase":"execute", "context":{}, "input":{"operation":"ci"}, "caller_deadline":{"end_ns":123} }\n'
            env = {'PATH': os.defpath, 'CF_WORKFLOWS_STATE': str(root)}
            result = subprocess.run([os.sys.executable, '-B', str(root / 'current_ci_ingress.py'), 'invoke'],
                input=raw, env=env, capture_output=True, check=True, timeout=2)
            self.assertEqual(result.stdout, raw); self.assertEqual(result.stderr, b"['invoke']")
            capture, = (root / 'current-ci-deadline-ingress').glob('*.request.json')
            self.assertEqual(capture.read_bytes(), raw)
            observed, = (root / 'current-ci-deadline-ingress').glob('*.ingress.json')
            value = json.loads(observed.read_bytes())
            self.assertEqual(value['raw_sha256'], image.sha(raw))
            self.assertLessEqual(value['monotonic_before_ns'], value['monotonic_after_ns'])
            self.assertEqual(capture.stat().st_mode & 0o777, 0o600)
            self.assertEqual(capture.parent.stat().st_mode & 0o777, 0o700)
            overflow = subprocess.run([os.sys.executable, '-B', str(root / 'current_ci_ingress.py'), 'invoke'],
                input=b'x' * 262145, env=env, capture_output=True, timeout=2)
            self.assertNotEqual(overflow.returncode, 0); self.assertEqual(overflow.stdout, b'')
            self.assertEqual(len(list(capture.parent.glob('*.request.json'))), 1)

    def test_no_helper_or_recovery_can_extend_original_cli_end_or_replace_scope(self):
        cli = [dict(end_ns=1000, component_end_monotonic=.000002, timeout_seconds=30,
                    started_monotonic=0.0, monotonic_before_ns=100, monotonic_after_ns=101, boot_id='original')]
        snapshots = [dict(version=1, clock='linux-clock-monotonic-v1', end_ns=999, boot_id='original')]
        context = {'run_id': 'helper', 'execution_fingerprint': 'secret', 'credential_refs': {'x':'y'}}
        request = dict(phase='execute',context=context,runtime_owner=dict(run_id='helper',generation=1))
        request['caller_deadline'] = dict(version=1,clock='linux-clock-monotonic-v1',end_ns=998,
            scope=dict(phase='execute',context={'run_id':'helper'},runtime_owner=request['runtime_owner']))
        observation = dict(caller_deadline=request['caller_deadline'],monotonic_before_ns=500,monotonic_after_ns=501)
        self.assertEqual(verify_deadline_records(cli,snapshots,[(request,observation)])['max_helper_end_ns'],998)
        for changed in (1000, True):
            injured=copy.deepcopy(request);injured['caller_deadline']['end_ns']=changed
            with self.assertRaises(ValueError): verify_deadline_records(cli,snapshots,[(injured,observation)])
        injured=copy.deepcopy(request);injured['caller_deadline']['scope']['runtime_owner']['generation']=2
        with self.assertRaises(ValueError): verify_deadline_records(cli,snapshots,[(injured,observation)])
        with self.assertRaises(ValueError): verify_deadline_records(cli,snapshots+[dict(snapshots[0],end_ns=1000)],[(request,observation)])
        # A real ordered-child snapshot omitted this field in the retained run.
        # Absence is an explicit failed proof, never a skipped row or KeyError.
        for missing in ([None], [snapshots[0], None]):
            with self.subTest(snapshot_schema=missing), self.assertRaisesRegex(ValueError,'admitted original end changed'):
                verify_deadline_records(cli,missing,[(request,observation)])

    def test_full_runtime_allocation_survives_unrelated_worker_temporary_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);root.chmod(0o700)
            with patch.dict(os.environ, {'CF_F03F_RECEIPTS':str(root)}):
                with tempfile.TemporaryDirectory() as worker:
                    owned=RetainedCurrentCIDirectory('control-');base=Path(owned.name)
                    (base/'native-plan.json').write_bytes(b'original complete capture')
                    self.assertFalse(owned.cleanup())
                self.assertEqual((base/'native-plan.json').read_bytes(),b'original complete capture')
                owned.allowed=True;self.assertTrue(owned.cleanup())

    def test_full_capture_binds_original_bytes_and_refuses_file_budget_before_reading(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);root.chmod(0o700)
            with patch.dict(os.environ, {'CF_F03F_RECEIPTS':str(root)}):
                owned=RetainedCurrentCIDirectory('control-');base=Path(owned.name)
                original=base/'native-plan.json';original.write_bytes(b'complete original source')
                component=CurrentCIRuntimeBoundary.__new__(CurrentCIRuntimeBoundary)
                component.base,component.temp,component.receipt=base,owned,{}
                component.retain_full_runtime()
                self.assertEqual(component.receipt['full_runtime_capture']['files']['native-plan.json']['sha256'],
                                 image.sha(original.read_bytes()))
                self.assertFalse(owned.allowed);self.assertTrue(base.exists())
                with original.open('wb') as stream:stream.truncate(64*1024*1024+1)
                with self.assertRaisesRegex(ValueError,'disk budget'):component.retain_full_runtime()
                owned.allowed=True;owned.cleanup()

    def test_closed_shared_cli_receipt_refuses_changed_bytes_and_has_no_builder_call(self):
        frozen=current_ci_artifacts.frozen_input()
        self.assertEqual(frozen['commit'],'1f3c991604866064df7b1d4b0d818578b365bd68')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);cli=root/'agent-workflow';receipt=root/'receipt.json'
            cli.write_bytes(b'SCRIPTED immutable bytes');cli.chmod(0o555)
            raw=image.canonical({'SCRIPTED':'producer receipt'});receipt.write_bytes(raw);receipt.chmod(0o444)
            spec={'receipt_sha256':image.sha(raw),'receipt':json.loads(raw),'cli_sha256':image.sha(cli.read_bytes())}
            self.assertEqual(current_ci_artifacts.shared_cli(cli,receipt,spec),cli.read_bytes())
            spec['cli_sha256']='0'*64
            with self.assertRaisesRegex(ValueError,'CLI bytes'):current_ci_artifacts.shared_cli(cli,receipt,spec)


def scripted():
    return {'schema_version': 1, 'kind': image.FORMAT,
        'parent': {'image_id': image.PARENT_ID, 'reference': image.PARENT_REF},
        'source_files': image.source_files(), 'recipe_sha256': image.sha(image.recipe().encode()),
        'producer_sha256': image.sha(Path(image.__file__).read_bytes()), 'image_id': 'sha256:' + 'a' * 64,
        'reference': 'localhost/cf-ci-grant-current@sha256:' + 'b' * 64,
        'image': {'Id': 'a' * 64, 'RepoDigests': ['localhost/cf-ci-grant-current@sha256:' + 'b' * 64]},
        'podman_info': {'host': {'security': {'rootless': True}, 'serviceIsRemote': False},
            'store': {'graphDriverName': 'overlay', 'graphOptions': {}}},
        'content_files': image.content_files(image.source_files()), 'network': 'none', 'transport_executed': False}


class CurrentImageContract(unittest.TestCase):
    def test_stable_original_sources_and_fixed_consumer_require_actual_current_bytes(self):
        first = image.source_files(); self.assertEqual(image.source_files(), first)
        self.assertEqual(len(first), 4); compile(image.PROBE, 'content-probe', 'exec')
        self.assertEqual(binding()['source_files'], first)
        self.assertEqual(image.PARENT_ID, 'sha256:bad5d4c4cbff3ef5d4f470d213b133e7f65ab4e40a987e2d02b94dde0821b1f9')
        self.assertNotEqual(first[image.SOURCE + 'fake_gh.py']['sha256'],
            '2fa3c3f1bfcc3a249e52c559e7b288e260951e61590471ac9eaea07cee492e32')

    def test_exact_engine_component_and_historical_default_remain_distinct(self):
        expected = engine_binding()['engine_identity']
        self.assertEqual(expected['commit'], '1f3c991604866064df7b1d4b0d818578b365bd68')
        self.assertEqual(expected['version'], '0.2.19')
        historical = FeedbackBoundary.__new__(FeedbackBoundary)
        historical.public_fixture = lambda: fixture
        self.assertEqual(historical.engine_identity()['commit'],
                         '892388848493d3b76b6b58beb7bb285e7b3100c4')
        self.assertEqual(historical.engine_identity()['version'], '0.2.15')
        original = (package.ROOT / 'plugin.yaml').read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            project = stage_current_project(Path(directory) / 'staged')
            package.check(project)
            self.assertEqual(package.parse_descriptor((project / 'plugin.yaml').read_bytes())['engine-version'],
                             expected['version'])
            descriptor = (project / 'plugin.yaml').read_text()
            record = json.loads((project / runtime_package.MODULES / 'source-installation.json').read_bytes())
            self.assertEqual(record['descriptor'], descriptor)
            self.assertEqual(json.loads((project / dk_pr_fix.CLOSURE).read_bytes())['files'],
                             dk_pr_fix.closure_digests(project))
        self.assertEqual((package.ROOT / 'plugin.yaml').read_bytes(), original)
        with patch.dict(os.environ, {'CF_F03F_BUNDLE': '/SCRIPTED-unavailable'}):
            with self.assertRaises(FileNotFoundError): current_engine()

    def test_closed_SCRIPTED_source_recipe_and_content_injuries_refuse(self):
        value = scripted(); self.assertEqual(image.checked(value), value)
        for mutate in (lambda v: v.update(extra=True), lambda v: v.update(network='host'),
            lambda v: v.update(transport_executed=True), lambda v: v.update(recipe_sha256='0' * 64),
            lambda v: v['source_files'][image.SOURCE + 'fake_gh.py'].update(sha256='0' * 64),
            lambda v: v['content_files']['/bin/gh'].update(mode=0o777),
            lambda v: v['podman_info']['host']['security'].update(rootless=False),
            lambda v: v['image'].update(RepoDigests=[])):
            changed = copy.deepcopy(value); mutate(changed)
            with self.assertRaises(ValueError): image.checked(changed)

    def test_private_receipt_changed_hash_mode_and_links_refuse(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); root.chmod(0o700); path = root / 'receipt.json'
            raw = image.canonical(scripted()) + b'\n'; path.write_bytes(raw); path.chmod(0o600)
            self.assertEqual(image.read_receipt(path, image.sha(raw)), scripted())
            with self.assertRaises(ValueError): image.read_receipt(path, '0' * 64)
            link = root / 'linked.json'; link.symlink_to(path)
            with self.assertRaises(ValueError): image.read_receipt(link, image.sha(raw))
            path.chmod(0o644)
            with self.assertRaises(ValueError): image.read_receipt(path, image.sha(raw))
        with patch.dict(os.environ, {'CF_CURRENT_CI_IMAGE_RECEIPT': '/SCRIPTED-unavailable'}):
            with self.assertRaises(FileNotFoundError): current_receipt()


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
        with patch('tests.current_ci_image_component.engine_binding', return_value=changed):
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
