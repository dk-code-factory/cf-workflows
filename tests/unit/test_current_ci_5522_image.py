"""Pure SCRIPTED image-contract controls and explicit genuine current-image scenarios."""
import copy
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import struct
import tempfile
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import patch

from scripts import current_ci_image as image
from tests.installed_feedback_component import configure_storage
from tests.current_ci_5522_component import (CurrentCIRuntimeBoundary, binding, current_receipt,
    engine_binding, current_engine, stage_current_project, deadline_binding, derived_helper,
    verify_deadline_records, RetainedCurrentCIDirectory, current_request, INGRESS)
from tests.installed_feedback_component import FeedbackBoundary
from tests import public_entry_ci_fixture as fixture
from cf_workflows import dk_pr_fix, package, runtime_package
from cf_workflows.installed_sessions import EngineTransport
from scripts import current_ci_5522_artifacts as current_ci_artifacts


def scripted_stage_current_project(path):
    frozen = copy.deepcopy(engine_binding())
    frozen['engine_identity']['version'] = '0.2.20'
    with patch('tests.current_ci_5522_component.engine_binding', return_value=frozen):
        return stage_current_project(path)


class CurrentCIOriginalWorkCarrier(unittest.TestCase):
    def test_reentry_carries_original_work_end_while_foreground_stays_separate(self):
        component = CurrentCIRuntimeBoundary.__new__(CurrentCIRuntimeBoundary)
        component.deadline, component.receipt = 45.125, {}
        args = ('plugin', 'dispatch', '--request-id', 'same-original')
        with patch('tests.current_ci_5522_component.time.clock_gettime_ns', return_value=1):
            first = component._dispatch_argv(args, 1., 30.)
            later = component._dispatch_argv(args, 40., 5.)
        self.assertEqual(first, later)
        self.assertEqual(int(first[3]), 45_125_000_000)
        records = component.receipt['caller_deadline_cli_ingresses']
        self.assertEqual([r['foreground_end_ns'] for r in records], [31_000_000_000,45_000_000_000])
        self.assertEqual([r['timeout_seconds'] for r in records], [30., 5.])
        self.assertEqual(component.deadline, 45.125)
        self.assertEqual(component._dispatch_argv(('version',), 40., 5.), ('version',))
        with patch('tests.current_ci_5522_component.time.clock_gettime_ns', return_value=45_125_000_000):
            with self.assertRaises(TimeoutError): component._dispatch_argv(args, 46., 30.)
        self.assertEqual(len(records), 2)

    def test_proof_refuses_renewed_work_or_overstated_foreground_and_accepts_independent_caps(self):
        request = dict(phase='execute',context={},runtime_owner=dict(run_id='original',generation=1))
        request['caller_deadline'] = dict(version=1,clock='linux-clock-monotonic-v1',end_ns=44_000_000_000,
            scope=dict(phase='execute',context={},runtime_owner=request['runtime_owner']))
        observed = dict(caller_deadline=request['caller_deadline'],monotonic_before_ns=1,monotonic_after_ns=2)
        snapshots = [dict(version=1,clock='linux-clock-monotonic-v1',end_ns=44_000_000_001,boot_id='original')]
        first = dict(end_ns=45_000_000_000,component_end_monotonic=45.,foreground_end_ns=31_000_000_000,
            started_monotonic=1.,timeout_seconds=30.,monotonic_before_ns=1,monotonic_after_ns=2,boot_id='original')
        later = dict(first,started_monotonic=40.,timeout_seconds=5.,foreground_end_ns=45_000_000_000)
        self.assertEqual(verify_deadline_records([first,later],snapshots,[(request,observed)])['cli_end_ns'],45_000_000_000)
        for bad in (dict(later,end_ns=46_000_000_000,component_end_monotonic=46.),
                    dict(first,foreground_end_ns=31_000_000_001),dict(first,timeout_seconds=31.)):
            with self.assertRaises(ValueError): verify_deadline_records([first,bad],snapshots,[(request,observed)])


class CurrentCallerDeadlineContract(unittest.TestCase):
    def test_derived_helper_source_record_passes_real_captured_host_verifier(self):
        with tempfile.TemporaryDirectory() as directory:
            staged=scripted_stage_current_project(Path(directory)/'project')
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
            staged = scripted_stage_current_project(Path(directory) / 'project')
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
        cli = [dict(end_ns=1_000_000_000, component_end_monotonic=1., foreground_end_ns=1_000_000_000, timeout_seconds=30,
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
        self.assertEqual(frozen['commit'], '5522b98b4cd79b1a5e26eab1bb3e6ba5ac641a81')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);cli=root/'agent-workflow';receipt=root/'receipt.json'
            cli.write_bytes(b'SCRIPTED immutable bytes');cli.chmod(0o555)
            raw=image.canonical({'SCRIPTED':'producer receipt'});receipt.write_bytes(raw);receipt.chmod(0o444)
            spec={'receipt_sha256':image.sha(raw),'receipt':json.loads(raw),'cli_sha256':image.sha(cli.read_bytes())}
            self.assertEqual(current_ci_artifacts.shared_cli(cli,receipt,spec),cli.read_bytes())
            spec['cli_sha256']='0'*64
            with self.assertRaisesRegex(ValueError,'CLI bytes'):current_ci_artifacts.shared_cli(cli,receipt,spec)


    @contextmanager
    def scripted_artifact_inputs(self):
        # Only source/archive and fixed external identities are SCRIPTED. Bundle
        # decoding, byte/mode checks, staging and consumer admission stay real.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = copy.deepcopy(current_ci_artifacts.frozen_input())
            frozen = copy.deepcopy(engine_binding())
            record = frozen['bundle']
            raw = b'SCRIPTED fixed CLI; never executed'
            shared['cli_sha256'] = image.sha(raw)
            shared['receipt']['binary_sha256'] = image.sha(raw)
            receipt_raw = image.canonical(shared['receipt'])
            shared['receipt_sha256'] = image.sha(receipt_raw)
            record['build']['cli']['sha256'] = image.sha(raw)
            record['sha256']['agent-workflow'] = image.sha(raw)
            binaries = {}
            for arch, machine in current_ci_artifacts.bundles.MACHINES.items():
                data = bytearray(120)
                data[:7] = b'\x7fELF\x02\x01\x01'
                struct.pack_into('<HHI', data, 16, 2, machine, 1)
                struct.pack_into('<Q', data, 32, 64)
                struct.pack_into('<HHH', data, 52, 64, 56, 1)
                struct.pack_into('<I', data, 64, 1)
                binaries[arch] = bytes(data)
                record['sha256']['guardians/linux-' + arch] = image.sha(data)
            checksums = image.canonical({'linux-' + arch: image.sha(data)
                                        for arch, data in binaries.items()}) + b'\n'
            record['sha256']['guardians/checksums.json'] = image.sha(checksums)
            key = current_ci_artifacts.bundles._digest(current_ci_artifacts.artifacts._json(record['build']))
            bundle = root / key
            (bundle / 'guardians').mkdir(parents=True)
            (bundle / 'agent-workflow').write_bytes(raw)
            (bundle / 'bundle.json').write_bytes(image.canonical(record) + b'\n')
            (bundle / 'guardians/checksums.json').write_bytes(checksums)
            for arch, data in binaries.items(): (bundle / 'guardians' / ('linux-' + arch)).write_bytes(data)
            current_ci_artifacts.bundles._seal(bundle)
            cli = root / 'agent-workflow'; cli.write_bytes(raw); cli.chmod(0o555)
            receipt = root / 'receipt.json'; receipt.write_bytes(receipt_raw); receipt.chmod(0o444)
            image_receipt = root / 'image.json'; image_receipt.write_bytes(b'SCRIPTED fixed image receipt')
            source = root / 'source'; source.mkdir()
            archive_calls = []
            @contextmanager
            def archive(repository, commit):
                self.assertEqual(commit, shared['commit'])
                archive_calls.append('enter')
                try: yield source, shared['source_fingerprint']
                finally: archive_calls.append('exit')
            try:
                with ExitStack() as patches:
                    patches.enter_context(patch.object(current_ci_artifacts, 'frozen_input', return_value=shared))
                    patches.enter_context(patch.object(current_ci_artifacts, 'engine_binding', return_value=frozen))
                    patches.enter_context(patch('tests.current_ci_5522_component.engine_binding', return_value=frozen))
                    patches.enter_context(patch.object(current_ci_artifacts, 'current_receipt', return_value={'image_id':'SCRIPTED'}))
                    patches.enter_context(patch.object(current_ci_artifacts.artifacts, '_archive', side_effect=archive))
                    patches.enter_context(patch.object(current_ci_artifacts.bundles, 'source_fingerprint', return_value=shared['source_fingerprint']))
                    for module, name in ((current_ci_artifacts.artifacts, 'build_once'),
                            (current_ci_artifacts.bundles, 'build_bundle'), (subprocess, 'run')):
                        patches.enter_context(patch.object(module, name, side_effect=AssertionError('no build or process allowed')))
                    patches.enter_context(patch.dict(os.environ, {'CF_CURRENT_CI_IMAGE_RECEIPT':str(image_receipt)}))
                    patches.enter_context(patch('builtins.print'))
                    yield SimpleNamespace(root=root, bundle=bundle, record=record, shared=shared,
                        frozen=frozen, cli=cli, receipt=receipt, archive_calls=archive_calls)
            finally:
                for path in [root, *root.rglob('*')]:
                    if path.is_dir() and not path.is_symlink(): path.chmod(0o700)

    def test_frozen_bundle_reuse_roundtrips_admission_at_distinct_outputs_without_builds(self):
        with self.scripted_artifact_inputs() as inputs:
            before = {str(path.relative_to(inputs.bundle)):path.read_bytes()
                      for path in inputs.bundle.rglob('*') if path.is_file()}
            for name in ('first-output', 'different-output'):
                value = current_ci_artifacts.produce(inputs.root / name, inputs.root / 'repository',
                    inputs.cli, inputs.receipt, inputs.bundle)
                self.assertEqual(value['bundle'], inputs.record)
                self.assertEqual(value['original_cli_producer_receipt'], inputs.shared['receipt'])
                self.assertFalse(value['cli_rebuilt'])
                self.assertFalse(value['released']); self.assertFalse(value['application_runtime_qualified'])
                with patch.dict(os.environ, {'CF_F03F_BUNDLE':value['bundle_path'], 'CF_PLAN_ENGINE':value['cli_path']}):
                    self.assertEqual(current_engine(), inputs.frozen)
                self.assertNotEqual(Path(value['cli_path']).stat().st_ino, inputs.cli.stat().st_ino)
            self.assertEqual(inputs.archive_calls, ['enter','exit','enter','exit'])
            self.assertEqual({str(path.relative_to(inputs.bundle)):path.read_bytes()
                for path in inputs.bundle.rglob('*') if path.is_file()}, before)

    def test_frozen_bundle_refuses_missing_foreign_tampered_and_unsafe_inputs_before_output(self):
        for injury in ('missing','provenance','guardian','cli','link','hardlink','mode','size','extra','shared-cli','receipt'):
            with self.subTest(injury=injury), self.scripted_artifact_inputs() as inputs:
                bundle = inputs.bundle
                if injury == 'missing': bundle = inputs.root / 'absent'
                elif injury == 'provenance':
                    changed = copy.deepcopy(inputs.record)
                    changed['build']['guardians']['environment_sha256']['amd64'] = '0' * 64
                    (bundle / 'bundle.json').chmod(0o600)
                    (bundle / 'bundle.json').write_bytes(image.canonical(changed))
                    (bundle / 'bundle.json').chmod(0o444)
                    destination = bundle.with_name(current_ci_artifacts.bundles._digest(
                        current_ci_artifacts.artifacts._json(changed['build'])))
                    bundle.rename(destination); bundle = destination
                elif injury == 'extra':
                    bundle.chmod(0o700); (bundle / 'extra').write_bytes(b'undeclared'); bundle.chmod(0o555)
                elif injury in ('guardian','link','hardlink','mode','size'):
                    target = bundle / 'guardians/linux-amd64'
                    if injury == 'link':
                        target.parent.chmod(0o700); target.unlink(); target.symlink_to(inputs.cli)
                        target.parent.chmod(0o555)
                    elif injury == 'hardlink': os.link(target, inputs.root / 'linked-guardian')
                    elif injury == 'mode': target.chmod(0o755)
                    else:
                        target.chmod(0o600)
                        if injury == 'size':
                            with target.open('wb') as stream: stream.truncate(128 * 1024 * 1024 + 1)
                        else: target.write_bytes(b'tampered guardian')
                        target.chmod(0o555)
                elif injury == 'cli':
                    (bundle / 'agent-workflow').chmod(0o600)
                    (bundle / 'agent-workflow').write_bytes(b'changed CLI')
                    (bundle / 'agent-workflow').chmod(0o555)
                else:
                    target = inputs.cli if injury == 'shared-cli' else inputs.receipt
                    mode = target.stat().st_mode & 0o777; target.chmod(0o600)
                    target.write_bytes(b'changed original input'); target.chmod(mode)
                output = inputs.root / 'unpublished'
                with self.assertRaises((ValueError, current_ci_artifacts.bundles.ArtifactError, OSError)):
                    current_ci_artifacts.produce(output, inputs.root / 'repository',
                        inputs.cli, inputs.receipt, bundle)
                self.assertFalse(output.exists())

    def test_frozen_bundle_reuse_rechecks_archive_and_shared_inputs_before_receipt(self):
        for injury in ('archive', 'archive-fingerprint', 'source-fingerprint', 'shared-cli', 'bundle'):
            with self.subTest(injury=injury), self.scripted_artifact_inputs() as inputs:
                original = current_ci_artifacts.bundles.stage_bundle
                def changed(*args, **options):
                    value = original(*args, **options)
                    if injury in ('shared-cli','bundle'):
                        path = inputs.cli if injury == 'shared-cli' else inputs.bundle / 'guardians/linux-amd64'
                        path.chmod(0o600); path.write_bytes(b'changed during reuse'); path.chmod(0o555)
                    return value
                @contextmanager
                def failed_archive(*args):
                    yield inputs.root / 'source', ('0'*64 if injury == 'archive-fingerprint'
                        else inputs.shared['source_fingerprint'])
                    if injury == 'archive': raise ValueError('archive changed at exit')
                with ExitStack() as patches:
                    patches.enter_context(patch.object(current_ci_artifacts.bundles, 'stage_bundle', side_effect=changed))
                    if injury in ('archive','archive-fingerprint'): patches.enter_context(patch.object(current_ci_artifacts.artifacts,
                        '_archive', side_effect=failed_archive))
                    if injury == 'source-fingerprint': patches.enter_context(patch.object(current_ci_artifacts.bundles,
                        'source_fingerprint', return_value='0'*64))
                    with self.assertRaises((ValueError, current_ci_artifacts.bundles.ArtifactError)):
                        current_ci_artifacts.produce(inputs.root / 'output', inputs.root / 'repository',
                            inputs.cli, inputs.receipt, inputs.bundle)
                self.assertFalse((inputs.root / 'output/current-ci-artifacts.json').exists())



class PendingCurrentArtifacts(unittest.TestCase):
    def test_missing_actual_tuple_refuses_before_bundle_or_environment_access(self):
        frozen = copy.deepcopy(engine_binding())
        self.assertIsNotNone(frozen['bundle'])
        self.assertFalse(frozen['application_runtime_qualified'])
        self.assertFalse(frozen['released'])
        frozen['bundle'] = None
        with patch('tests.current_ci_5522_component.engine_binding', return_value=frozen), \
             patch('tests.current_ci_5522_component.engine_artifacts._load') as read:
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(ValueError, 'artifacts missing'):
                    current_engine()
            read.assert_not_called()

    def test_missing_shared_tuple_refuses_before_image_or_process_or_output(self):
        frozen = copy.deepcopy(current_ci_artifacts.frozen_input())
        for key in ('cli_sha256', 'receipt_sha256', 'receipt', 'tuple_sha256', 'orchestration_sha256'):
            self.assertIsNotNone(frozen[key])
            frozen[key] = None
        with patch.object(current_ci_artifacts, 'frozen_input', return_value=frozen), \
             patch.object(current_ci_artifacts, 'current_receipt') as read_image:
            with patch.object(current_ci_artifacts, 'shared_cli') as read_cli:
                with self.assertRaisesRegex(ValueError, 'artifacts missing'):
                    current_ci_artifacts.produce('/unopened/output', '/unopened/source',
                        '/unopened/cli', '/unopened/receipt', '/unopened/bundle')
                read_cli.assert_not_called()
            read_image.assert_not_called()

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
        self.assertEqual(expected['commit'], '5522b98b4cd79b1a5e26eab1bb3e6ba5ac641a81')
        self.assertEqual(expected['version'], '0.2.20')
        historical = FeedbackBoundary.__new__(FeedbackBoundary)
        historical.public_fixture = lambda: fixture
        self.assertEqual(historical.engine_identity()['commit'],
                         '892388848493d3b76b6b58beb7bb285e7b3100c4')
        self.assertEqual(historical.engine_identity()['version'], '0.2.15')
        original = (package.ROOT / 'plugin.yaml').read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            project = scripted_stage_current_project(Path(directory) / 'staged')
            package.check(project)
            self.assertEqual(package.parse_descriptor((project / 'plugin.yaml').read_bytes())['engine-version'],
                             '0.2.20')
            descriptor = (project / 'plugin.yaml').read_text()
            record = json.loads((project / runtime_package.MODULES / 'source-installation.json').read_bytes())
            self.assertEqual(record['descriptor'], descriptor)
            self.assertEqual(json.loads((project / dk_pr_fix.CLOSURE).read_bytes())['files'],
                             dk_pr_fix.closure_digests(project))
        self.assertEqual((package.ROOT / 'plugin.yaml').read_bytes(), original)
        with patch.dict(os.environ, {'CF_F03F_BUNDLE': '/SCRIPTED-unavailable'}):
            with self.assertRaises(FileNotFoundError):
                current_engine()

    def test_mixed_shared_CLI_and_engine_source_refuses_before_artifact_read(self):
        changed = copy.deepcopy(engine_binding())
        changed['engine_identity']['commit'] = '0' * 40
        # SCRIPTED non-null geometry reaches the existing independent source fence.
        # No bytes or artifact proof is admitted by this negative control.
        if changed['bundle'] is None:
            changed['bundle'] = {'sha256': {'agent-workflow': None}}
        with patch('tests.current_ci_5522_component.engine_binding', return_value=changed):
            with patch('tests.current_ci_5522_component.engine_artifacts._load') as reader:
                with self.assertRaisesRegex(ValueError, 'shared CLI source differ'):
                    current_engine()
                reader.assert_not_called()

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


def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
