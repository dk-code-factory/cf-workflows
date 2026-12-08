"""Actual RPC component fixture validators over literal calls and observations.

No claimed_assignment, Git repository, SQLite store, installed package or
socket is needed to validate verifier fields, invocation domains or arguments.
"""
import copy
import importlib.util
import unittest
from unittest.mock import Mock, call, patch

from tests import installed_component_rpc_component as component
from tests import installed_component_rpc_fixture as fixture
from tests.test_runtime_contract_rules import contract_values, current, envelope, native_inputs
from prfix import runtime_controls as rc

PROBE = fixture.probe_module()
_host_spec = importlib.util.spec_from_file_location('component_rpc_rule_host', fixture.FIXTURE / 'host.py')
HOST = importlib.util.module_from_spec(_host_spec)
_host_spec.loader.exec_module(HOST)


def negative_values():
    original = current()
    before = copy.deepcopy(original)
    before['original_action'].update(workflow=PROBE.WORKFLOW, run_id='b' * 32, attempt_id='fixture-probe-attempt')
    before['runtime_owner'] = {'run_id': 'b' * 32, 'generation': 1}
    wire = envelope()
    wire['context'].update({key: value for key, value in before['original_action'].items() if key != 'workflow'})
    wire['runtime_owner'] = copy.deepcopy(before['runtime_owner'])
    native = native_inputs()
    native['turns'] = 9
    contract, _ = contract_values()
    evidence = {'version': 1, 'kind': 'helper-component-controls-v1', 'execution_authority': 'none',
        'task_payload': 'not_validated', 'current_run': before, 'coordinate': rc._COORDINATE,
        'component_file_sha256': contract['native_sha256'],
        'inputs_digest': rc._digest(rc._QUERY_DOMAIN, rc.go_json(native)),
        'controls': {'status': 'unsupported', 'reason': 'unsupported_turn_controls',
                     'selected_role': 'native', 'selected_runtime': 'codex-app-server@0.172.0'}}
    return wire, original, before, native, evidence, contract


class ComponentRPCRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen',
                       'subprocess.run', 'sqlite3.connect', 'socket.socket'):
            guard = patch(target, side_effect=AssertionError('component RPC rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_negative_verifier_requires_exact_unsupported_evidence_without_authority(self):
        wire, original, before, native, evidence, contract = negative_values()
        self.assertIsNone(PROBE.refused(evidence, native, before, contract))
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
                PROBE.refused(altered, native, before, contract)

    def test_probe_owner_action_and_original_capture_must_match_current_context(self):
        wire, original, before, native, evidence, contract = negative_values()
        self.assertIsNone(PROBE.current(before, wire, original))
        for path in ('original_action', 'runtime_owner', 'root_run_id', 'native_plan_identity', 'provenance'):
            altered = copy.deepcopy(before)
            altered[path] = {} if isinstance(altered[path], dict) else 'foreign'
            with self.subTest(current=path), self.assertRaises((ValueError, KeyError)):
                PROBE.current(altered, wire, original)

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


    def test_fixed_host_request_validation_precedes_asset_state_or_engine_access(self):
        context = {'skill': fixture.SKILL, 'request': {'fixture_version': 1, 'case': 'positive'},
                   'scope': {'workspace': '/unit/workspace', 'original_root': '/unit/package'}}
        class ReachedAsset(BaseException):
            pass
        engine = Mock(spec=['read_asset'])
        engine.read_asset.side_effect = ReachedAsset
        for case in ('positive', 'unsupported-turns'):
            with self.subTest(case=case), self.assertRaises(ReachedAsset):
                HOST.dispatch({**context, 'request': {'fixture_version': 1, 'case': case}}, engine)
        self.assertEqual(engine.read_asset.call_args_list, [
            call('host/fixed-input.json'), call('host/fixed-input.json')])
        engine.reset_mock()
        for request in ({'fixture_version': 1, 'case': 'arbitrary'},
                        {'fixture_version': True, 'case': 'positive'},
                        {'fixture_version': 1, 'case': 'positive', 'endpoint': '/forged'}, None):
            with self.subTest(request=request), self.assertRaisesRegex(ValueError, 'fixed internal fixture request required'):
                HOST.dispatch({**context, 'request': request}, engine)
        with self.assertRaises(ValueError):
            HOST.dispatch({**context, 'skill': 'another-skill'}, engine)
        engine.read_asset.assert_not_called()
