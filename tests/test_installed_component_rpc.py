"""Pure fixture prechecks; actual installed RPC cases require explicit opt-in.

Synthetic protocol replies in these tests qualify only the fixture validators,
not actual engine authentication. Neither component selector runs by default.
"""
import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import yaml

from scripts import run_test_pieces as runner
from tests import installed_component_rpc_fixture as fixture
from tests import installed_component_rpc_component as component
import dk_pr_fix  # noqa: F401
import test_initial_runtime as application_fixture
from prfix import runtime_controls as rc


@contextmanager
def claimed_assignment():
    case = application_fixture.InitialRuntime()
    case.setUp()
    try:
        def inspected(port, native, bindings):
            verified = case.inspected(port, native, bindings)
            evidence = rc.strict_json(verified.evidence_json)
            evidence['controls']['effective_controls']['turn_ceiling'] = 8
            return rc.VerifiedInitialRuntime(verified.inputs_json, rc.go_json(evidence), _seal=rc._VALIDATED)
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=inspected):
            claimed = case.handle(case.envelope('fixture-association'))
        yield case, claimed
    finally:
        case.doCleanups()


class ComponentRPCFixture(unittest.TestCase):
    def test_frozen_graph_stages_original_sources_and_never_schedules_native(self):
        manifest = fixture.check_contract()
        image = json.loads((fixture.FIXTURE / 'image-context.json').read_bytes())
        with tempfile.TemporaryDirectory(prefix='g2c-staging-') as directory:
            root = Path(directory)
            self.assertEqual(fixture.seed(root / 'workspace'), image['commits'])
            project = fixture.stage(root / 'project', root / 'namespace')
            for name, sha in manifest['original_source'].items():
                self.assertEqual(fixture.digest((project / 'workflows' / name).read_bytes()), sha)
            catalog = yaml.safe_load((project / 'workflows/f04g2c-minigraph.yml').read_text())['jobs']['catalog']
            self.assertEqual(catalog['if'], '${{ false }}')
            native = yaml.safe_load((project / 'workflows/native.yml').read_text())
            self.assertIn('initial', native['jobs'])
            self.assertIn('retry', native['jobs'])
            self.assertIn('checklist', native['jobs'])
            self.assertNotIn('workflows/main.yml', (project / 'plugin.yaml').read_text())
        self.assertEqual(manifest['native_turns'], 0)
        self.assertEqual(manifest['execute_operations'], ['snapshot_request', 'prepare', 'claim'])
        catalog = json.loads((Path(__file__).parent / 'pieces.json').read_bytes())
        pieces = [value for value in catalog['pieces'] if value['id'].startswith('installed-component-rpc-')]
        self.assertEqual(len(pieces), 2)
        self.assertTrue(all(value['tier'] == 'component' and value['requires_engine']
                            and value['timeout_seconds'] == 60 for value in pieces))

    def test_production_assignment_not_a_copied_receipt_is_the_positive_source(self):
        with claimed_assignment() as (case, claimed):
            claim = dict(case.ledger.db.execute('SELECT * FROM claims').fetchone())
            assignment = case.retained(claimed)
            record = application_fixture.read_artifact(case.root, assignment['runtime_component']['reference'])
            current = rc.strict_json(record['runtime_evidence_json'].encode())['current_run']
            action = {'input': {'operation': 'claim', 'payload': {'plan': case.reference}},
                      'result': {'output': claimed}, 'context': {key: val for key, val in current['original_action'].items()
                                                                if key != 'workflow'}}
            retained = {'workflow': {'expected_identity': current['native_plan_identity']},
                        'projection': {'provenance': current['provenance'], 'package': current['package']},
                        'owners': {current['runtime_owner']['run_id']: {
                            'generation': current['runtime_owner']['generation'], 'origin_id': current['root_run_id']}}}
            namespace = application_fixture.state_directory(case.root)
            original = component.verify_assignment(self, case.root, namespace, claim, action,
                fixture.package.ROOT, retained, current['root_run_id'])
            self.assertEqual(original['record'], record)
            # A forged delivery cannot be excused by a valid original receipt.
            altered = copy.deepcopy(action)
            altered['result']['output']['task_input']['payload'] = {'forged': True}
            with self.assertRaises(AssertionError):
                component.verify_assignment(self, case.root, namespace, claim, altered,
                    fixture.package.ROOT, retained, current['root_run_id'])
            # Source/current owner/provenance bind the observed action independently.
            for path in ('generation', 'attempt_id'):
                altered = copy.deepcopy(action)
                altered['context'][path] = 999 if path == 'generation' else 'foreign-attempt'
                with self.subTest(field=path), self.assertRaises(AssertionError):
                    component.verify_assignment(self, case.root, namespace, claim, altered,
                        fixture.package.ROOT, retained, current['root_run_id'])

    def negative_fixture(self, case, claimed):
        probe = fixture.probe_module()
        record = application_fixture.read_artifact(case.root, case.retained(claimed)['runtime_component']['reference'])
        original = rc.strict_json(record['runtime_evidence_json'].encode())['current_run']
        before = copy.deepcopy(original)
        before['original_action'].update(workflow=probe.WORKFLOW, run_id='b' * 32, attempt_id='fixture-probe-attempt')
        before['runtime_owner'] = {'run_id': 'b' * 32, 'generation': 1}
        envelope = case.envelope('not-the-claim-envelope')
        envelope['input'] = {'plan': case.reference, 'claim': claimed['claim']}
        envelope['context'].update({key: value for key, value in before['original_action'].items() if key != 'workflow'})
        envelope['runtime_owner'] = copy.deepcopy(before['runtime_owner'])
        native = rc.strict_json(record['native_inputs_json'].encode())
        native['turns'] = 9
        contract = json.loads((fixture.package.ROOT / 'workflows/helpers/prfix/native_contract.json').read_bytes())
        evidence = {'version': 1, 'kind': 'helper-component-controls-v1', 'execution_authority': 'none',
            'task_payload': 'not_validated', 'current_run': before, 'coordinate': rc._COORDINATE,
            'component_file_sha256': contract['native_sha256'],
            'inputs_digest': rc._digest(rc._QUERY_DOMAIN, rc.go_json(native)),
            'controls': {'status': 'unsupported', 'reason': 'unsupported_turn_controls',
                         'selected_role': 'native', 'selected_runtime': 'codex-app-server@0.172.0'}}
        return probe, envelope, before, native, evidence, contract

    def test_negative_hook_uses_own_context_and_exact_complete_call_with_no_admission(self):
        with claimed_assignment() as (case, claimed):
            probe, envelope, before, native, evidence, _ = self.negative_fixture(case, claimed)
            real_contract = rc._contract
            calls = []
            def rpc(descriptor, request, deadline):
                self.assertEqual(descriptor, envelope['task_state'])
                self.assertLessEqual(deadline - time.monotonic(), 2)
                calls.append(request)
                return evidence if request['operation'] == 'inspect_component_controls_v1' else before
            with patch.object(rc, '_rpc', side_effect=rpc), \
                    patch.object(rc, '_contract', side_effect=lambda _root, name, bindings:
                                 real_contract(fixture.package.ROOT / 'workflows', name, bindings)), \
                    patch.object(rc, 'VerifiedInitialRuntime', side_effect=AssertionError('unsupported is never sealed')):
                output = probe.handle(envelope, case.root)['result']['output']
            self.assertEqual([value['operation'] for value in calls],
                             ['get_current_run', 'inspect_component_controls_v1', 'get_current_run'])
            self.assertEqual(calls[1]['component'], {'workflow': 'workflows/native.yml', 'job': 'initial',
                'step': 1, 'inputs_classification': 'nonsecret', 'inputs': native})
            self.assertEqual(output['before'], output['after'])
            self.assertNotIn(b'/engine-task-state', rc.go_json(output))
            self.assertNotIn(envelope['task_state']['token'].encode(), rc.go_json(output))
            self.assertEqual((case.count('claims'), case.count('reservations')), (1, 0))
            claim = dict(case.ledger.db.execute('SELECT * FROM claims').fetchone())
            original_record = application_fixture.read_artifact(case.root,
                case.retained(claimed)['runtime_component']['reference'])
            association = {'claim': claim['id'], 'assignment': claim['assignment'],
                'native_inputs': rc.strict_json(original_record['native_inputs_json'].encode()),
                'evidence': rc.strict_json(original_record['runtime_evidence_json'].encode())}
            owners = {before['runtime_owner']['run_id']: {'generation': before['runtime_owner']['generation'],
                                                        'origin_id': before['root_run_id']}}
            component.verify_refusal(self, output, association, envelope['context'], owners)
            with self.assertRaises(AssertionError):
                component.verify_refusal(self, output, association,
                    {**envelope['context'], 'attempt_id': 'foreign'}, owners)
            with patch.object(rc, '_rpc') as rpc:
                binding = probe.handle({**envelope, 'phase': 'bindings'}, case.root)
                self.assertEqual(set(binding['bindings']), {'assignment', 'runtime_record'})
                rpc.assert_not_called()

    def test_negative_verifier_rejects_admitted_forged_source_owner_and_unknown_fields(self):
        with claimed_assignment() as (case, claimed):
            probe, envelope, before, native, evidence, contract = self.negative_fixture(case, claimed)
            probe.refused(evidence, native, before, contract)
            for path, replacement in [('controls.status', 'controls_admitted'),
                ('controls.reason', 'component_inactive'), ('controls.extra', 'unknown'),
                ('component_file_sha256', '0' * 64), ('inputs_digest', '0' * 64),
                ('execution_authority', 'execute'), ('task_payload', 'validated'),
                ('coordinate', 'workflows/native.yml/jobs/retry/steps/1'), ('version', True),
                ('current_run.runtime_owner.generation', 99)]:
                altered = copy.deepcopy(evidence)
                selected = altered
                parts = path.split('.')
                for part in parts[:-1]:
                    selected = selected[part]
                selected[parts[-1]] = replacement
                with self.subTest(mutation=path), self.assertRaises(ValueError):
                    probe.refused(altered, native, before, contract)
            for path in ('original_action', 'runtime_owner', 'root_run_id', 'native_plan_identity', 'provenance'):
                altered = copy.deepcopy(before)
                altered[path] = {} if isinstance(altered[path], dict) else 'foreign'
                with self.subTest(current=path), self.assertRaises((ValueError, KeyError)):
                    original = copy.deepcopy(before)
                    # Only unchanged retained root/provenance is shared; the
                    # original claim action is never substituted for this hook.
                    original['original_action']['workflow'] = 'workflows/helper.yml'
                    probe.current(altered, envelope, original)

    def test_native_attempt_detection_is_fatal_without_any_provider_execution(self):
        component.verify_no_native(self, [{'step_id': 'action', 'result': {}}])
        for value in ({'workflow': 'workflows/native.yml'}, {'agent_task': {'agent': 'native'}},
                      {'task_attempt_id': 'attempt'}, {'worker_id': 'worker'},
                      {'conversation': {'provider': 'codex'}}, {'result': {'session_id': 'native-session'}}):
            with self.subTest(value=value), self.assertRaises(AssertionError):
                component.verify_no_native(self, [value])

    def test_exact_helper_invocation_domains_and_paired_wrappers_preserve_native_refusal(self):
        records = [{'logical_invocation_id': 'helper-bindings-' + 'a' * 32,
                    'kind': 'container-api', 'cleanup_state': 'cleaned'}]
        for number in range(3):
            identity = str(number) * 32
            records += [{'logical_invocation_id': 'job-container/helper-execute-' + identity,
                         'kind': 'container-api', 'cleanup_state': 'cleaned'},
                        {'logical_invocation_id': 'helper-execute-' + identity,
                         'kind': 'container-exec', 'cleanup_state': 'cleaned'}]
        records = [dict(value, run_id='e' * 32, execution_generation=1) for value in records]
        component.verify_invocations(self, records, 3, 'e' * 32)
        variants = [records + [records[0]], records[:-1],
                    [dict(value, kind='native') if index == 1 else value for index, value in enumerate(records)],
                    [dict(value, cleanup_state='pending') if index == 1 else value for index, value in enumerate(records)],
                    [dict(value, run_id='f' * 32) if index == 1 else value for index, value in enumerate(records)],
                    [dict(value, execution_generation=True) if index == 1 else value for index, value in enumerate(records)],
                    [dict(value, execution_generation=2) if index == 1 else value for index, value in enumerate(records)]]
        for logical in ('native-execute-' + '0' * 32, 'job-container/helper-bindings-' + '0' * 32,
                        'helper-execute-' + '0' * 31, 'helper-execute-' + 'A' * 32,
                        'helper-execute-' + '0' * 32 + '/extra'):
            variants.append([dict(records[0], logical_invocation_id=logical), *records[1:]])
        variants.append([dict(value, logical_invocation_id='job-container/helper-execute-' + '9' * 32)
                         if index == 1 else value for index, value in enumerate(records)])
        for number, altered in enumerate(variants):
            with self.subTest(mutation=number), self.assertRaises(AssertionError):
                component.verify_invocations(self, altered, 3, 'e' * 32)

    def retained_component(self, root, case, claimed):
        value = self.failure_component(root)
        value.namespace = value.base / 'namespace'
        value.namespace.mkdir()
        source = application_fixture.state_directory(case.root)
        shutil.copytree(source / 'artifacts', value.namespace / 'artifacts')
        ledger = value.namespace / 'runs' / (component.digest(fixture.REQUEST['logical_run'].encode()) + '.sqlite')
        ledger.parent.mkdir()
        original = dict(case.ledger.db.execute('SELECT * FROM claims').fetchone())
        with sqlite3.connect(ledger) as database:
            database.execute('CREATE TABLE claims(id TEXT, assignment TEXT)')
            database.execute('INSERT INTO claims VALUES(?,?)', (claimed['claim'], original['assignment']))
        engine = value.workspace / '.agent-workflow/state.db'; engine.parent.mkdir()
        with sqlite3.connect(engine) as database:
            database.execute('CREATE TABLE action_attempts(record TEXT)')
            database.execute('INSERT INTO action_attempts VALUES(?)',
                (json.dumps({'input': {'operation': 'claim', 'payload': {'plan': case.reference}}}),))
        return value, ledger, original

    def test_known_actual_artifact_bytes_survive_observer_failure_and_teardown(self):
        from tests.installed_session_component import Leaf
        with claimed_assignment() as (case, claimed), tempfile.TemporaryDirectory(prefix='g2c-retain-precheck-') as directory:
            value, _ledger, _claim = self.retained_component(Path(directory), case, claimed)
            target = value.evidence / 'retained-claim'
            index = value.retain_claim_artifacts(target, time.monotonic() + 1)
            self.assertTrue(index['complete'])
            self.assertEqual(set(index['files']), {'assignment', 'runtime', 'plan'})
            source = application_fixture.state_directory(case.root)
            for name, entry in index['files'].items():
                self.assertEqual((target / (name + '.json')).read_bytes(), (source / entry['reference']).read_bytes())
            def stop(_value):
                captured = value.evidence / 'failure/retained-claim'
                self.assertTrue(json.loads((captured / 'index.json').read_text())['complete'])
                shutil.rmtree(value.base)
            class Failure(unittest.TestCase):
                def runTest(inner):
                    inner.addCleanup(value.finish)
                    inner.fail('observer failure after capture')
            result = unittest.TestResult()
            with patch.object(Leaf, 'finish', stop):
                Failure().run(result)
            self.assertEqual(result.errors, [])
            self.assertIn('observer failure after capture', result.failures[0][1])
            self.assertFalse(value.base.exists())
            for name in index['files']:
                self.assertEqual((target / (name + '.json')).read_bytes(),
                                 (value.evidence / 'failure/retained-claim' / (name + '.json')).read_bytes())

    def test_missing_corrupt_or_expired_artifact_capture_is_explicit_without_backfill(self):
        with claimed_assignment() as (case, claimed), tempfile.TemporaryDirectory(prefix='g2c-missing-precheck-') as directory:
            value, ledger, claim = self.retained_component(Path(directory), case, claimed)
            assignment = copy.deepcopy(case.retained(claimed)); assignment.pop('runtime_component')
            raw = application_fixture.canonical(assignment)
            reference = 'artifacts/' + application_fixture.digest(assignment) + '.json'
            (value.namespace / reference).write_bytes(raw)
            with sqlite3.connect(ledger) as database:
                database.execute('UPDATE claims SET assignment=?', (reference,))
            missing = value.retain_claim_artifacts(value.evidence / 'missing', time.monotonic() + 1)
            self.assertFalse(missing['complete'])
            self.assertEqual(missing['files']['runtime'], {'status': 'missing'})
            self.assertEqual(missing['files']['assignment']['status'], 'captured')
            self.assertEqual(missing['files']['plan']['status'], 'captured')
            # The source assignment remains byte-identical; asking for evidence
            # cannot fabricate a marker or mutate an application artifact.
            self.assertEqual((value.namespace / reference).read_bytes(), raw)
            expired = value.retain_claim_artifacts(value.evidence / 'expired', time.monotonic() - 1)
            self.assertFalse(expired['complete'])
            self.assertEqual(expired['error_type'], 'TimeoutError')
            path = value.namespace / reference
            path.write_bytes(b'{}')
            corrupt = value.retain_claim_artifacts(value.evidence / 'corrupt', time.monotonic() + 1)
            self.assertFalse(corrupt['complete'])
            self.assertEqual(corrupt['error_type'], 'ValueError')
            path.unlink(); path.symlink_to(value.workspace / 'never-read')
            unsafe = value.retain_claim_artifacts(value.evidence / 'symlink', time.monotonic() + 1)
            self.assertFalse(unsafe['complete'])
            self.assertEqual(unsafe['error_type'], 'OSError')
            self.assertFalse((value.workspace / 'never-read').exists())

    def test_staged_probe_main_argv_returns_bindings_and_only_safe_failure_coordinates(self):
        with claimed_assignment() as (case, claimed), tempfile.TemporaryDirectory(prefix='g2c-entrypoint-precheck-') as directory:
            project = fixture.stage(Path(directory) / 'project', Path(directory) / 'staged-state')
            graph = yaml.safe_load((project / 'workflows/f04g2c-probe.yml').read_text())
            [hook] = graph['jobs']['action']['steps']
            self.assertEqual(hook['argv'], ['python3', '-B', '/actions/fixture_probe.py'])
            # Resolve only the declared /actions mount into its independent pure
            # staged directory. Run the actual __main__, not imported handle().
            command = [sys.executable, *hook['argv'][1:-1],
                       str(project / 'workflows' / Path(hook['argv'][-1]).name)]
            environment = {'PATH': os.defpath, 'PYTHONPATH': str(project / 'workflows/helpers'),
                           'CF_WORKFLOWS_STATE': str(application_fixture.state_directory(case.root))}
            envelope = case.envelope('entrypoint-bindings')
            envelope.update(phase='bindings', input={'plan': case.reference, 'claim': claimed['claim']})
            result = subprocess.run(command, input=json.dumps(envelope).encode(), cwd=case.root,
                env=environment, capture_output=True, timeout=2)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(result.stderr, b'')
            response = json.loads(result.stdout)
            self.assertEqual((response['protocol'], response['phase']), ('action-v1', 'bindings'))
            self.assertEqual(set(response['bindings']), {'assignment', 'runtime_record'})
            for phase in ('bindings', 'untrusted-secret-phase'):
                refused = copy.deepcopy(envelope)
                refused['phase'] = phase
                refused['input']['plan'] = 'artifacts/' + '9' * 64 + '.json'
                result = subprocess.run(command, input=json.dumps(refused).encode(), cwd=case.root,
                    env=environment, capture_output=True, timeout=2)
                self.assertEqual(result.returncode, 72)
                self.assertEqual(result.stdout, b'')
                self.assertLessEqual(len(result.stderr), 4096)
                diagnostic = json.loads(result.stderr)
                self.assertEqual(set(diagnostic), {'kind', 'phase', 'exception_class', 'frames'})
                self.assertEqual(diagnostic['phase'], phase if phase == 'bindings' else 'unknown')
                self.assertTrue(diagnostic['frames'])
                self.assertLessEqual(len(diagnostic['frames']), 8)
                for frame in diagnostic['frames']:
                    self.assertEqual(set(frame), {'file', 'function', 'line'})
                    self.assertEqual(Path(frame['file']).name, frame['file'])
                    self.assertIs(type(frame['line']), int)
                for forbidden in (refused['input']['plan'], refused['task_state']['token'],
                                  refused['task_state']['socket'], 'untrusted-secret-phase', str(case.root)):
                    self.assertNotIn(forbidden.encode(), result.stderr)

    def failure_component(self, root):
        value = component.ComponentRPC.__new__(component.ComponentRPC)
        value.base = root / 'private'; value.base.mkdir()
        value.workspace = value.base / 'workspace'; value.workspace.mkdir()
        value.evidence = root / 'evidence'; value.evidence.mkdir()
        value.environment = {'XDG_STATE_HOME': str(value.base / 'state')}
        value.receipt = {}; value.case = self
        return value

    def test_failure_capture_precedes_cleanup_and_preserves_original_error(self):
        from tests.installed_session_component import Leaf
        with tempfile.TemporaryDirectory(prefix='g2c-failure-precheck-') as directory:
            value = self.failure_component(Path(directory))
            engine = value.workspace / '.agent-workflow/state.db'; engine.parent.mkdir()
            with sqlite3.connect(engine) as database:
                database.execute('CREATE TABLE retained(value TEXT)')
                database.execute("INSERT INTO retained VALUES ('original failure')")
            def stop(_value):
                self.assertTrue((value.evidence / 'failure/engine.sqlite').exists())
                shutil.rmtree(value.base)
            class Failure(unittest.TestCase):
                def runTest(inner):
                    inner.addCleanup(value.finish)
                    inner.fail('original fixture failure')
            result = unittest.TestResult()
            with patch.object(Leaf, 'finish', stop):
                Failure().run(result)
            self.assertEqual(result.errors, [])
            self.assertEqual(len(result.failures), 1)
            self.assertIn('original fixture failure', result.failures[0][1])
            with sqlite3.connect(value.evidence / 'failure/engine.sqlite') as database:
                self.assertEqual(database.execute('SELECT value FROM retained').fetchone()[0], 'original failure')

    def test_stalled_failure_backup_respects_the_local_capture_deadline(self):
        with tempfile.TemporaryDirectory(prefix='g2c-stalled-precheck-') as directory:
            value = self.failure_component(Path(directory))
            engine = value.workspace / '.agent-workflow/state.db'; engine.parent.mkdir()
            with sqlite3.connect(engine) as database:
                database.execute('CREATE TABLE retained(value TEXT)')
            real_connect = sqlite3.connect
            class Stalled:
                def backup(self, _target, *, pages, progress, sleep):
                    while True:
                        progress(0, 1, 2)
                def close(self): pass
            def connect(source, **kwargs):
                return Stalled() if str(source).startswith('file:') else real_connect(source, **kwargs)
            started = time.monotonic()
            with patch.object(sqlite3, 'connect', side_effect=connect):
                value.capture_failure_evidence(limit=1)
            self.assertLess(time.monotonic() - started, 1)
            self.assertEqual(value.receipt['failure_capture']['records']['engine.sqlite']['error_type'], 'TimeoutError')

    def test_private_short_socket_root_is_unique_and_removal_requires_owned_identity(self):
        with tempfile.TemporaryDirectory(prefix='g2c-short-precheck-') as directory:
            root = Path(directory)
            value = self.failure_component(root)
            value.configure_short_tmp()
            original = value.short_tmp
            moved = original.with_name(original.name + '-held')
            original.rename(moved); original.mkdir(mode=0o700)
            marker = original / 'unowned'; marker.write_text('preserve')
            try:
                value.receipt['cleanup'] = {'address_removed': True, 'leftover_pids': []}
                value.cleanup_short_tmp()
                self.assertEqual(marker.read_text(), 'preserve')
                self.assertFalse(value.receipt['short_tmp']['removed'])
            finally:
                marker.unlink(); original.rmdir(); moved.rmdir()

    def test_fixed_host_rejects_arbitrary_input_and_uncertain_start_never_restarts(self):
        spec = importlib.util.spec_from_file_location('g2c_host', fixture.FIXTURE / 'host.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        class Engine:
            starts = 0
            def read_asset(self, _name): return b'{"request_reference":"requests/fixed.json"}'
            def package_identity(self, **_kwargs): return {'digest': 'a' * 64}
            def inspect_workflow_pure_v1(self, **_kwargs): return {'bound': True, 'identity': 'b' * 64}
            def inspect_workflow(self, **_kwargs): return {'bound': True, 'identity': 'c' * 64,
                'selection_binding': 'actual-configured-runner', 'selected_role': 'native',
                'selected_runtime': 'codex-app-server@0.172.0'}
            def start_workflow(self, **_kwargs):
                self.starts += 1
                raise RuntimeError('uncertain start')
            def lookup_workflow(self, **_kwargs): return {'found': False}
        with tempfile.TemporaryDirectory(prefix='g2c-host-precheck-') as directory:
            root = Path(directory); workspace = root / 'workspace'; workspace.mkdir()
            context = {'skill': fixture.SKILL, 'request': {'fixture_version': 1, 'case': 'positive'},
                       'scope': {'workspace': str(workspace), 'original_root': str(root / 'package')}}
            engine = Engine()
            with patch.dict(os.environ, {'XDG_STATE_HOME': str(root / 'state')}):
                with self.assertRaisesRegex(RuntimeError, 'uncertain start'):
                    module.dispatch(context, engine)
                self.assertEqual(module.dispatch(context, engine), {'status': 'waiting', 'uncertain': True})
                self.assertEqual(engine.starts, 1)
                for request in ({'fixture_version': 1, 'case': 'arbitrary'},
                                {'fixture_version': True, 'case': 'positive'},
                                {'fixture_version': 1, 'case': 'positive', 'endpoint': '/forged'}):
                    with self.subTest(request=request), self.assertRaises(ValueError):
                        module.dispatch({**context, 'request': request}, engine)


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F04G2C_RUN_RPC') == '1',
    'reviewed actual27 bundle/image and explicit post-review execution authorization required')
class InstalledComponentRPCPositive(unittest.TestCase):
    def test_original_installed_claim_retains_actual_rpc_evidence_without_native(self):
        value = component.ComponentRPC(self)
        value.prepare()
        value.execute()


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F04G2C_RUN_RPC') == '1',
    'reviewed actual27 bundle/image and explicit post-review execution authorization required')
class InstalledComponentRPCUnsupported(unittest.TestCase):
    def test_actual_private_inspector_refuses_unsupported_turns_without_extra_claim(self):
        value = component.ComponentRPC(self, negative=True)
        value.prepare()
        value.execute()
