"""Runtime consumer rules with literal contracts, definitions and query responses.

No installed package, workflow fixture or socket server is created. Production
contract and response validators execute with only file/query ports replaced.
"""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import capture, runtime_controls as rc
from scripts import check_runtime_component_contract as generator
import yaml

ROOT = Path('/unit/runtime-contract')
RESOURCE = 'helpers/prfix/native_contract.json'
DEFINITION = b'name: leaf\ndescription: Unit definition\ninstructions: Read the assignment.\n'
NATIVE = b'unit native source bytes'


def envelope():
    return {'protocol': 'action-v1', 'phase': 'execute',
            'context': {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
                        'attempt_id': 'fixture-attempt', 'attempt': 1, 'generation': 1,
                        'operation_key': 'fixture-operation', 'execution_fingerprint': 'f' * 64},
            # Legitimate recovery owner need not equal original run/generation.
            'runtime_owner': {'run_id': 'b' * 32, 'generation': 3},
            'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'c' * 64},
            'input': {'operation': 'claim', 'payload': {}}}


def current():
    original = {key: value for key, value in envelope()['context'].items()
                if key not in ('execution_fingerprint', 'operation_key')}
    return {'version': 1, 'phase': 'execute', 'original_action': {'workflow': 'workflows/helper.yml', **original},
            'runtime_owner': envelope()['runtime_owner'], 'root_run_id': 'd' * 32, 'native_plan_identity': 'e' * 64,
            'package': {'name': 'cf-workflows', 'version': '1.0', 'engine_version': '0.2.15', 'skill': 'dk-pr-fix',
                        'workflow': 'workflows/main.yml', 'digest': '1' * 64, 'host_digest': '2' * 64},
            'provenance': {'version': 1, 'purpose': 'workflow', 'request_id': 'fixture-request',
                           'request_digest': '3' * 64, 'workspace_digest': '4' * 64,
                           'source_digest': '5' * 64, 'host_digest': '2' * 64, 'skill': 'dk-pr-fix'}}


def native_inputs():
    return {'plan': 'sha256:fixture-plan', 'claim': 'fixture-claim', 'mode': 'initial', 'definition': 'leaf',
            'agent': '', 'prompt': 'Inspect <source> & café 😀', 'task_input': {'task': {'writes': False},
                'numbers': rc.strict_json(b'[9007199254740993,-0.0,1.0,1e-07,1e+20]')},
            'round': 0, 'publication': '', 'turns': 8}


def contract_values():
    raw_hash = hashlib.sha256(DEFINITION).hexdigest()
    contract = {'version': 1, 'coordinate': 'workflows/native.yml/jobs/initial/steps/1',
        'native_sha256': hashlib.sha256(NATIVE).hexdigest(),
        'inputs': {'plan': {'type': 'string', 'required': True}, 'claim': {'type': 'string', 'required': True},
            'mode': {'type': 'string', 'default': 'initial'}, 'definition': {'type': 'string', 'default': ''},
            'agent': {'type': 'string', 'default': ''}, 'prompt': {'type': 'string', 'default': ''},
            'task_input': {'type': 'object', 'default': {}}, 'round': {'type': 'number', 'default': 0},
            'publication': {'type': 'string', 'default': ''}, 'turns': {'type': 'number', 'default': 8}},
        'definitions': {name: {'path': 'agents/' + name + '.yaml', 'sha256': raw_hash}
                        for name in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')},
        'output_contract': {'format': 'json', 'schema': {'type': 'object', 'properties': {'complete': {'type': 'boolean'}}}}}
    return contract, rc.DefinitionBindings(raw_hash, raw_hash, raw_hash)


def component_evidence(inputs):
    contract, _ = contract_values()
    return {'version': 1, 'kind': 'helper-component-controls-v1', 'execution_authority': 'none',
        'task_payload': 'not_validated', 'current_run': current(),
        'coordinate': 'workflows/native.yml/jobs/initial/steps/1',
        'component_file_sha256': contract['native_sha256'],
        'inputs_digest': rc._digest(rc._QUERY_DOMAIN, rc.go_json(inputs)),
        'controls': {'status': 'controls_admitted', 'definition_sha256': hashlib.sha256(DEFINITION).hexdigest(),
            'definition_digest': rc.definition_digest(DEFINITION), 'output_digest': rc.output_digest(contract['output_contract']),
            'selected_role': 'reader', 'selected_runtime': 'fixture-runtime@1', 'effective_controls': {
                'model': 'fixture-model', 'effort': '', 'native_tools': ['read'],
                'broker_grants': [{'server': 'fixture', 'tool': 'inspect'}],
                'turns': 8, 'turn_ceiling': 16, 'formatting_tool': True},
            'scoped': {'version': 1, 'status': 'admitted', 'skill_status': 'none',
                'identity': '6' * 64, 'runtime_identity': '7' * 64, 'workspace_identity': '8' * 64}}}


class RuntimeContractRules(unittest.TestCase):
    def setUp(self):
        self.contract, self.bindings = contract_values()
        self.reads = []
        def read(root, relative):
            self.assertEqual(root, ROOT)
            self.reads.append(relative)
            if relative == RESOURCE:
                return rc.go_json(self.contract)
            if relative == 'native.yml':
                return NATIVE
            if relative in ('agents/leaf.yaml', 'agents/reviewer.yaml'):
                return DEFINITION
            raise AssertionError('unexpected asset read: ' + relative)
        reader = patch.object(rc, '_read_file', side_effect=read)
        reader.start(); self.addCleanup(reader.stop)

    def test_valid_contract_reads_the_exact_retained_assets(self):
        self.assertEqual(rc._contract(ROOT, 'leaf', self.bindings), (self.contract, DEFINITION))
        self.assertEqual(self.reads, [RESOURCE, 'native.yml', 'agents/leaf.yaml'])

    def test_all_three_bindings_and_unsupported_definition(self):
        self.assertEqual(rc._contract(ROOT, 'leaf', self.bindings), (self.contract, DEFINITION))
        for key in ('task', 'plan', 'snapshot'):
            with self.subTest(key=key), self.assertRaises(rc.RuntimeUnavailable):
                rc._contract(ROOT, 'leaf', rc.DefinitionBindings(**{**self.bindings.__dict__, key: '0' * 64}))
        for name in ('fixer', 'verifier', 'audience', '../leaf', 'custom'):
            with self.subTest(name=name), self.assertRaises(rc.RuntimeUnavailable):
                rc._contract(ROOT, name, self.bindings)

    def test_contract_schema_coordinates_defaults_and_output_are_closed(self):
        changes = [('version', True), ('coordinate', 'workflows/native.yml/jobs/retry/steps/1'),
            ('native_sha256', '0' * 64), ('unknown', True), ('inputs.turns.default', 9),
            ('inputs.round.type', 'string'), ('definitions.leaf.path', 'agents/fixer.yaml'),
            ('definitions.leaf.sha256', '0' * 64), ('definitions.reviewer.unknown', True),
            ('output_contract.format', 'text'), ('output_contract.schema', {}), ('output_contract.unknown', True)]
        original = copy.deepcopy(self.contract)
        for path, value in changes:
            self.contract = copy.deepcopy(original)
            parts = path.split('.')
            target = self.contract
            for key in parts[:-1]:
                target = target[key]
            target[parts[-1]] = value
            with self.subTest(path=path), self.assertRaises(rc.RuntimeUnavailable):
                rc._contract(ROOT, 'leaf', self.bindings)


class RuntimeResponseRules(unittest.TestCase):
    def setUp(self):
        self.port = rc.RuntimeComponentPort.from_engine_envelope(envelope())
        self.contract, self.bindings = contract_values()
        self.assets = {RESOURCE: rc.go_json(self.contract), 'native.yml': NATIVE,
                       'agents/leaf.yaml': DEFINITION, 'agents/reviewer.yaml': DEFINITION}
        def read(root, relative):
            self.assertEqual(root, ROOT)
            return self.assets[relative]
        reader = patch.object(rc, '_read_file', side_effect=read)
        reader.start(); self.addCleanup(reader.stop)
        clock = patch.object(rc.time, 'monotonic', return_value=100)
        clock.start(); self.addCleanup(clock.stop)

    def peer(self, transform=None):
        peer = SimpleNamespace(calls=[], close=lambda: None)
        def query(descriptor, value, deadline):
            self.assertEqual(descriptor, self.port._descriptor)
            peer.calls.append(copy.deepcopy(value))
            result = current() if value['operation'] == 'get_current_run' else component_evidence(value['component']['inputs'])
            if transform:
                transform(result, len(peer.calls))
            return result
        patcher = patch.object(rc, '_rpc', side_effect=query)
        patcher.start(); self.addCleanup(patcher.stop)
        return peer

    def inspect(self, inputs=None, **kwargs):
        return self.port.inspect_initial(native_inputs() if inputs is None else inputs, self.bindings,
                                         _actions_root=ROOT, _timeout=.4, **kwargs)

    def test_valid_response_keeps_exact_query_and_immutable_result(self):
        peer = self.peer()
        result = self.inspect()
        self.assertIs(type(result), rc.VerifiedInitialRuntime)
        self.assertEqual([query['operation'] for query in peer.calls],
                         ['get_current_run', 'inspect_component_controls_v1', 'get_current_run'])
        self.assertEqual(peer.calls[1], {'operation': 'inspect_component_controls_v1', 'component': {
            'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1,
            'inputs_classification': 'nonsecret', 'inputs': native_inputs()}})
        self.assertEqual(result.inputs_json, rc.go_json(native_inputs()))
        with self.assertRaises(AttributeError):
            result.evidence_json = b'changed'
        with self.assertRaises(rc.RuntimeUnavailable):
            rc.VerifiedInitialRuntime(result.inputs_json, result.evidence_json)

    def test_untrusted_private_envelope_fields_and_input_transport(self):
        changes = [('task_state.socket', '/tmp/forged.sock'), ('task_state.token', 'bad\r\nheader'),
                   ('runtime_owner.generation', True), ('context.attempt', True), ('context.iteration', 1.0),
                   ('context.job_id', 'foreign'), ('context.execution_fingerprint', 'not-a-sha'),
                   ('protocol', 'other'), ('phase', 'reconcile'), ('input.operation', 'accept')]
        for path, value in changes:
            modified = envelope()
            selected = modified
            parts = path.split('.')
            for key in parts[:-1]:
                selected = selected[key]
            selected[parts[-1]] = value
            with self.subTest(path=path), self.assertRaises(rc.RuntimeUnavailable):
                rc.RuntimeComponentPort.from_engine_envelope(modified)
        for field in ('task_state', 'runtime_owner', 'context'):
            modified = envelope()
            modified['input']['payload'][field] = modified.pop(field)
            with self.assertRaises(rc.RuntimeUnavailable):
                rc.RuntimeComponentPort.from_engine_envelope(modified)
        modified = envelope()
        modified['task_state']['receipt'] = 'copied'
        with self.assertRaises(rc.RuntimeUnavailable):
            rc.RuntimeComponentPort.from_engine_envelope(modified)

    def test_unknown_fixed_fields_and_exact_types_fail(self):
        levels = [(), ('current_run',), ('controls',), ('controls', 'effective_controls'),
                  ('controls', 'scoped'), ('current_run', 'package'), ('current_run', 'provenance'),
                  ('current_run', 'original_action'), ('current_run', 'runtime_owner')]
        for level in levels:
            def change(value, call, level=level):
                if call == 2:
                    for key in level:
                        value = value[key]
                    value['unknown'] = True
            with self.subTest(level=level):
                peer = self.peer(transform=change)
                with self.assertRaises(rc.RuntimeUnavailable):
                    self.inspect()
                peer.close()

    def test_wrong_source_query_coordinate_output_and_controls_rejected(self):
        changes = [('version', True), ('kind', 'native-component-controls-v1'),
                   ('execution_authority', 'execute'), ('task_payload', 'validated'),
                   ('coordinate', 'workflows/native.yml/jobs/retry/steps/1'),
                   ('component_file_sha256', '0' * 64), ('inputs_digest', '0' * 64),
                   ('controls.definition_sha256', '0' * 64), ('controls.definition_digest', '0' * 64),
                   ('controls.output_digest', '0' * 64), ('controls.selected_role', ''),
                   ('controls.selected_runtime', ''), ('controls.status', 'pending'),
                   ('controls.status', 'inactive'), ('controls.status', 'unsupported'),
                   ('controls.effective_controls.turns', True), ('controls.effective_controls.turns', 7),
                   ('controls.effective_controls.turn_ceiling', 7), ('controls.effective_controls.formatting_tool', 1),
                   ('controls.effective_controls.broker_grants', [{'server': 'x', 'tool': 'y', 'extra': 1}]),
                   ('controls.scoped.version', True), ('controls.scoped.skill_status', 'selected'),
                   ('controls.scoped.skill_identity', '0' * 64), ('controls.scoped.identity', 'A' * 64),
                   ('controls.scoped.workspace_identity', None), ('controls.reason', 'unsupported')]
        for path, replacement in changes:
            def change(value, call, path=path, replacement=replacement):
                if call == 2:
                    parts = path.split('.')
                    for key in parts[:-1]:
                        value = value[key]
                    value[parts[-1]] = replacement
            with self.subTest(path=path, replacement=replacement):
                peer = self.peer(transform=change)
                with self.assertRaises(rc.RuntimeUnavailable):
                    self.inspect()
                peer.close()

    def test_current_owner_action_provenance_and_package_mismatch(self):
        changes = [('original_action.run_id', '9' * 32), ('original_action.job_id', 'wrong'),
                   ('original_action.step_id', 'wrong'), ('original_action.iteration', True),
                   ('original_action.attempt_id', 'wrong'), ('original_action.attempt', 2),
                   ('original_action.generation', 3), ('original_action.workflow', 'workflows/foreign.yml'),
                   ('runtime_owner.run_id', '9' * 32), ('runtime_owner.generation', True),
                   ('root_run_id', 'wrong'), ('native_plan_identity', 'wrong'), ('version', True),
                   ('phase', 'bindings'), ('package.host_digest', '0' * 64), ('package.name', 'foreign'),
                   ('package.digest', 'BAD'), ('package.workflow', '../escape.yml'),
                   ('provenance.version', True), ('provenance.skill', 'foreign'),
                   ('provenance.request_digest', 'BAD'), ('provenance.request_id', 'line\nfeed'),
                   ('provenance.correlation_key', 'unbound-session')]
        for path, replacement in changes:
            def change(value, call, path=path, replacement=replacement):
                if call == 1:
                    parts = path.split('.')
                    for key in parts[:-1]:
                        value = value[key]
                    value[parts[-1]] = replacement
            with self.subTest(path=path):
                peer = self.peer(transform=change)
                with self.assertRaises(rc.RuntimeUnavailable):
                    self.inspect()
                self.assertEqual(len(peer.calls), 1)
                peer.close()

    def test_owner_changes_during_or_after_component_read(self):
        for when in (2, 3):
            def change(value, call, when=when):
                if call == when:
                    if call == 2:
                        value = value['current_run']
                    value['runtime_owner']['generation'] += 1
            with self.subTest(when=when):
                peer = self.peer(transform=change)
                with self.assertRaises(rc.RuntimeUnavailable):
                    self.inspect()
                peer.close()

    def test_bound_subsidiary_provenance_and_selected_role(self):
        def change(value, call):
            if call == 2:
                value = value['current_run']
            provenance = value['provenance']
            provenance.update(correlation_key='fixture-session', native_role='reader', purpose='validation',
                              admission_id='dispatch-session-' + hashlib.sha256(rc.go_json(
                                  [provenance['request_id'], 'fixture-session'])).hexdigest(),
                              result_workflow='workflows/assess.yml', result_job='validate', result_step='task')
        self.peer(transform=change)
        self.assertIs(type(self.inspect()), rc.VerifiedInitialRuntime)

    def test_wrong_selected_role_from_actual_provenance(self):
        def change(value, call):
            if call == 2:
                value = value['current_run']
            value['provenance']['native_role'] = 'different'
        self.peer(transform=change)
        with self.assertRaises(rc.RuntimeUnavailable):
            self.inspect()

    def test_secret_overlong_and_incomplete_calls_decline_before_rpc(self):
        peer = self.peer()
        inputs = native_inputs()
        cases = []
        for key in ('plan', 'claim', 'mode', 'definition', 'agent', 'prompt', 'task_input', 'round', 'publication', 'turns'):
            changed = copy.deepcopy(inputs)
            del changed[key]
            cases.append(changed)
        for key, value in [('mode', 'retry'), ('agent', 'old-session'), ('publication', 'public'), ('round', True),
                           ('turns', True), ('turns', 0), ('definition', 'fixer'),
                           ('prompt', 'ghp_' + 'a' * 20), ('prompt', 'Bearer\t' + 'a' * 20),
                           ('prompt', 'x' * (rc.MAX_BYTES + 1))]:
            cases.append({**inputs, key: value})
        cases.append({**inputs, 'task_input': {'github_pat_' + 'a' * 20: 'value'}})
        for changed in cases:
            with self.assertRaises(rc.RuntimeUnavailable):
                self.inspect(changed)
        self.assertEqual(peer.calls, [])

    def test_timeout_precedes_connect_and_socket_closes_on_connect_failure(self):
        events = []

        class FailingSocket:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                events.append('closed')

            def settimeout(self, value):
                self.timeout = value
                events.append('timeout')

            def connect(self, path):
                self.assert_timeout = 0 < self.timeout <= .400001
                events.append('connect')
                raise TimeoutError('bounded connect failure')

        sock = FailingSocket()
        with patch.object(rc.socket, 'socket', return_value=sock), self.assertRaises(rc.RuntimeUnavailable):
            self.port.inspect_initial(native_inputs(), self.bindings, _actions_root=ROOT, _timeout=.4)
        self.assertTrue(sock.assert_timeout)
        self.assertEqual(events, ['timeout', 'connect', 'closed'])

    def test_internal_fixture_skill_keeps_exact_provenance_binding(self):
        def change(value, call):
            if call == 2:
                value = value['current_run']
            value['package']['skill'] = 'f04g2-read-only-probe'
            value['provenance']['skill'] = 'f04g2-read-only-probe'
        self.peer(transform=change)
        self.assertIs(type(self.inspect()), rc.VerifiedInitialRuntime)



def source_documents():
    """Minimal source declarations accepted by the contract generator."""
    contract, _ = contract_values()
    definitions = {name: 'agents/' + name + '.yaml' for name in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
    native = {'on': {'workflow_call': {'inputs': copy.deepcopy(contract['inputs'])}},
        'jobs': {'initial': {'if': "${{ inputs.mode == 'initial' }}", 'outputs': {}, 'steps': [
            {'id': 'task', 'uses': 'agent/run', 'with': {
                'agent': {'select': '${{ inputs.definition }}', 'definitions': definitions},
                'turns': '${{ inputs.turns }}', 'prompt': '${{ inputs.prompt }}', 'input': '${{ inputs.task_input }}',
                'output': {'format': 'json', 'repair-attempts': 0, 'schema': 'task-report'}},
                'continue-on-error': True}]},
            **{job: {'if': "${{ inputs.mode == '" + mode + "' }}"}
               for job, mode in (('prepare', 'checklist'), ('retry', 'retry'), ('checklist', 'checklist'))},
            'accept': {'container': {'files': ['helpers/', 'agents/', 'native.yml']}}},
        'schemas': {'task-report': {'type': 'object', 'required': ['complete'],
                                  'properties': {'complete': {'type': 'boolean'}}}}}
    helper = {'jobs': {'action': {'container': {'files': ['helpers/', 'agents/', 'native.yml']}}}}
    task = {'on': {'workflow_call': {'inputs': {'turns': {'type': 'number', 'default': 8}}}},
        'jobs': {'prepare': {'uses': 'workflows/helper.yml', 'with': {'operation': 'claim',
            'payload': {'turns': '${{ inputs.turns }}'}}},
            'native': {'uses': 'workflows/native.yml', 'with': {
                'plan': '${{ inputs.plan }}', 'claim': '${{ needs.prepare.outputs.result.claim }}',
                'publication': '${{ inputs.publication }}', 'definition': '${{ needs.prepare.outputs.result.definition }}',
                'prompt': '${{ needs.prepare.outputs.result.prompt }}',
                'task_input': '${{ needs.prepare.outputs.result.task_input }}', 'turns': '${{ inputs.turns }}'}}}}
    return {'native.yml': native, 'helper.yml': helper, 'task.yml': task}


class RuntimeSourceRules(unittest.TestCase):
    def derive(self, documents):
        assets = {ROOT / name: yaml.safe_dump(document, sort_keys=False).encode()
                  for name, document in documents.items()}
        assets.update({ROOT / ('agents/' + name + '.yaml'): DEFINITION
                       for name in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')})
        def read(path):
            if path not in assets:
                raise AssertionError('unexpected source read: ' + str(path))
            return assets[path]
        with patch.object(Path, 'read_bytes', read):
            return generator.derive(ROOT)

    def test_native_guard_selector_default_unknown_output_and_schema_drift(self):
        original = source_documents()
        baseline = self.derive(original)
        self.assertEqual(baseline['coordinate'], 'workflows/native.yml/jobs/initial/steps/1')
        cases = [('guard', ('jobs', 'initial', 'if'), "${{ inputs.mode == 'retry' }}"),
            ('selector', ('jobs', 'initial', 'steps', 0, 'with', 'agent', 'definitions', 'leaf'), 'agents/fixer.yaml'),
            ('default', ('on', 'workflow_call', 'inputs', 'turns', 'default'), 9),
            ('repair', ('jobs', 'initial', 'steps', 0, 'with', 'output', 'repair-attempts'), False),
            ('unknown', ('jobs', 'initial', 'steps', 0, 'unknown'), True),
            ('format', ('jobs', 'initial', 'steps', 0, 'with', 'output', 'format'), 'text'),
            ('schema', ('schemas', 'task-report', 'required'), ['extra'])]
        for name, path, replacement in cases:
            modified = copy.deepcopy(original)
            target = modified['native.yml']
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = replacement
            with self.subTest(name=name):
                try:
                    changed = self.derive(modified)
                except ValueError:
                    continue
                self.assertNotEqual(changed, baseline)

    def test_helper_capture_path_drift(self):
        source = source_documents()
        self.derive(source)
        source['helper.yml']['jobs']['action']['container']['files'].remove('native.yml')
        with self.assertRaisesRegex(ValueError, 'helper must capture actual native.yml'):
            self.derive(source)

    def test_native_accept_capture_path_drift(self):
        source = source_documents()
        self.derive(source)
        source['native.yml']['jobs']['accept']['container']['files'].remove('native.yml')
        with self.assertRaisesRegex(ValueError, 'native accept must capture actual native.yml'):
            self.derive(source)
