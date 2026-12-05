"""Controlled reader unit checks: scripted RPC is never runtime qualification."""
import copy
import importlib
import json
from pathlib import Path
import shutil
import time
from unittest.mock import patch

from test_native_control_contract import ContractFixture
from test_runtime_component_controls import envelope, current


class ControlledReader(ContractFixture):
    def fixture(self, agents=None):
        staged, app, controls, _, core, plan, result, ledger = self.compiled(agents or [
            {'model': 'fixture-model', 'reasoning_effort': 'low'}])
        task = next(t for t in plan['tasks'] if t['kind'] == 'review')
        assignment, inputs, call = self.delivery(app, core, plan, result, ledger, task)
        source = Path(staged['root']); actions = self.base / 'actions'; actions.mkdir()
        for relative in ('helpers', 'agents', 'native.yml'):
            path = source / 'workflows' / relative
            if path.is_dir(): shutil.copytree(path, actions / relative)
            else: shutil.copyfile(path, actions / relative)
        for path in actions.rglob('*'):
            if path.is_file(): path.chmod(0o555 if path.stat().st_mode & 0o111 else 0o444)
        module = importlib.import_module(controls.__package__ + '.controlled_runtime')
        self.module, self.rc, self.source, self.actions = module, module.rc, source, actions
        self.args = (plan, task, assignment, call)
        self.kwargs = {'original_inputs': inputs, '_source_root': source, '_actions_root': actions}
        self.projection = controls.project_call(plan, task, assignment, call, original_inputs=inputs)
        return ledger

    def port(self, *, carried=True, operation='claim'):
        value = envelope()
        value['input']['operation'] = operation
        if carried:
            value['caller_deadline'] = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
                'end_ns': time.monotonic_ns() + 5_000_000_000,
                'scope': {'phase': value['phase'], 'context': {key: item for key, item in value['context'].items()
                    if key not in ('execution_fingerprint', 'credential_refs')}, 'runtime_owner': value['runtime_owner']}}
        return self.rc.RuntimeComponentPort.from_engine_envelope(value)

    def evidence(self, query):
        rc = self.rc; component = query['component']; inputs = component['inputs']
        contract = json.loads((self.actions / 'helpers/prfix/native_control_contract.json').read_bytes())
        raw = (self.actions / ('agents/' + inputs['definition'] + '.yaml')).read_bytes()
        return {'version': 1, 'kind': 'helper-component-controls-v1', 'execution_authority': 'none',
            'task_payload': 'not_validated', 'current_run': current(), 'coordinate':
                component['workflow'] + '/jobs/' + component['job'] + '/steps/' + str(component['step']),
            'component_file_sha256': contract['native_sha256'],
            'inputs_digest': rc._digest(rc._QUERY_DOMAIN, rc.go_json(inputs)),
            'controls': {'status': 'controls_admitted', 'definition_sha256': self.projection['definition_sha256'],
                'definition_digest': rc.definition_digest(raw), 'output_digest': rc.output_digest({
                    'format': 'json', 'schema': contract['output_contract']}),
                'selected_role': 'reader', 'selected_runtime': 'fixture-runtime@1',
                'effective_controls': {'model': 'fixture-model', 'effort': 'low', 'native_tools': ['read'],
                    'broker_grants': [], 'turns': inputs['turns'], 'turn_ceiling': 16, 'formatting_tool': True},
                'scoped': {'version': 1, 'status': 'admitted', 'skill_status': 'none',
                    'identity': '6' * 64, 'runtime_identity': '7' * 64, 'workspace_identity': '8' * 64}}}

    def test_closed_controlled_fence_seals_only_read_evidence_with_one_original_end(self):
        ledger = self.fixture(); calls = []; port = self.port()
        def rpc(descriptor, query, deadline):
            calls.append((copy.deepcopy(query), deadline))
            return current() if query['operation'] == 'get_current_run' else self.evidence(query)
        with patch.object(self.rc, '_rpc', side_effect=rpc):
            checked = self.module.inspect(port, *self.args, **self.kwargs)
        self.assertIs(type(checked), self.module.ControlledInitialEvidence)
        self.assertEqual(self.rc.strict_json(checked.projection_json), self.projection)
        self.assertEqual(self.rc.strict_json(checked.source_json)['execution_authority'], 'none')
        self.assertEqual(self.rc.strict_json(checked.evidence_json)['execution_authority'], 'none')
        self.assertEqual([row[0]['operation'] for row in calls],
                         ['get_current_run', 'inspect_component_controls_v1', 'get_current_run'])
        self.assertEqual(calls[1][0]['component']['inputs'], self.projection['delivery_call'])
        self.assertEqual(len({row[1] for row in calls}), 1)
        self.assertLessEqual(calls[0][1], port._caller_end_ns / 1_000_000_000)
        with self.assertRaises(self.rc.RuntimeUnavailable):
            self.module.ControlledInitialEvidence(b'{}', b'{}', b'{}')
        self.assertFalse(hasattr(checked, 'reuse_allowed'))
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 0)

    def test_missing_original_deadline_source_or_original_assignment_refuses_before_rpc(self):
        self.fixture()
        with patch.object(self.rc, '_rpc', side_effect=AssertionError('RPC before prerequisites')):
            with self.assertRaises(self.rc.RuntimeUnavailable):
                self.module.inspect(self.port(carried=False), *self.args, **self.kwargs)
            for injury in ('assignment', 'source', 'mounted-mode', 'selected-skill'):
                args = copy.deepcopy(self.args)
                path = self.source / '.native-control-originals/workflows/native.yml'
                raw = path.read_bytes()
                try:
                    if injury == 'assignment': args[2]['payload']['foreign'] = True
                    elif injury == 'source': path.unlink()
                    elif injury == 'mounted-mode': (self.actions / 'native.yml').chmod(0o644)
                    else: args[1]['supplied_skill'] = {'directory': 'foreign'}
                    with self.subTest(injury=injury), self.assertRaises(self.rc.RuntimeUnavailable):
                        self.module.inspect(self.port(), *args, **self.kwargs)
                finally:
                    if not path.exists(): path.write_bytes(raw)
                    (self.actions / 'native.yml').chmod(0o444)

    def test_foreign_controls_owner_and_source_changes_refuse(self):
        self.fixture()
        for injury in ('coordinate', 'native', 'inputs', 'version', 'authority', 'role', 'definition',
                       'output', 'model', 'effort', 'profile', 'null-profile', 'turns', 'skill', 'current', 'after', 'source-after'):
            calls = []
            def rpc(descriptor, query, deadline):
                calls.append(query)
                if query['operation'] == 'get_current_run':
                    result = current()
                    if injury == 'after' and len(calls) == 3: result['runtime_owner']['generation'] += 1
                    if injury == 'source-after' and len(calls) == 3:
                        path = self.actions / 'native.yml'; path.chmod(0o644)
                    return result
                result = self.evidence(query); controls = result['controls']
                if injury == 'coordinate': result['coordinate'] += 'foreign'
                elif injury == 'native': result['component_file_sha256'] = '0' * 64
                elif injury == 'inputs': result['inputs_digest'] = '0' * 64
                elif injury == 'version': result['version'] = True
                elif injury == 'authority': result['execution_authority'] = 'execute'
                elif injury == 'role': controls['selected_role'] = 'foreign role'
                elif injury == 'definition': controls['definition_sha256'] = '0' * 64
                elif injury == 'output': controls['output_digest'] = '0' * 64
                elif injury == 'model': controls['effective_controls']['model'] = 'foreign'
                elif injury == 'effort': controls['effective_controls']['effort'] = 'high'
                elif injury == 'profile': controls['effective_controls']['effort_profile'] = 'foreign'
                elif injury == 'null-profile': controls['effective_controls']['effort_profile'] = None
                elif injury == 'turns': controls['effective_controls']['turns'] += 1
                elif injury == 'skill': controls['scoped']['skill_status'] = 'admitted'
                elif injury == 'current': result['current_run']['native_plan_identity'] = '0' * 64
                return result
            try:
                with self.subTest(injury=injury), patch.object(self.rc, '_rpc', side_effect=rpc), \
                        self.assertRaises(self.rc.RuntimeUnavailable):
                    self.module.inspect(self.port(), *self.args, **self.kwargs)
            finally:
                (self.actions / 'native.yml').chmod(0o444)
