"""Original action wire and journal-binding rules using literal values."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Helper import paths only, without integration fixtures.
import action
from prfix import capture, core, native_accept_source, ordinary_action as route, runtime_controls as rc

ROOT = Path('/unit/action-route')
JOB = 'initial_' + '1' * 20


def native_wire():
    output = {'agent': 'agent_' + '2' * 32, 'report': {'complete': True},
        'status': 'succeeded', 'error': '', 'failure_class': '', 'unsafe_failure_class': ''}
    return {'plan': 'artifacts/' + '3' * 64 + '.json', 'claim': 'claim-original',
        'mode': 'initial', 'round': 0, 'publication': '', 'results': {
            **{key: {'status': 'skipped', 'output': {}} for key in ('initial', 'retry', 'checklist')},
            JOB: {'status': 'succeeded', 'output': output}}}


def envelope(operation='native_accept', phase='execute'):
    context = {'run_id': 'a' * 32, 'job_id': 'accept' if operation == 'native_accept' else 'action',
        'step_id': 'accepted' if operation == 'native_accept' else 'action', 'iteration': 0,
        'attempt_id': 'original-attempt', 'attempt': 1, 'generation': 1,
        'operation_key': 'original-operation', 'execution_fingerprint': 'b' * 64}
    owner = {'run_id': 'c' * 32, 'generation': 2}
    wire = native_wire() if operation == 'native_accept' else {
        'operation': 'claim', 'payload': {'plan': 'artifacts/' + '3' * 64 + '.json',
            'task': 'review-original', 'turns': 8, 'cycle': 1, 'publication': ''}}
    return {'protocol': 'action-v1', 'phase': phase, 'context': context,
        'runtime_owner': owner, 'input': wire,
        'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'd' * 64},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 102_000_000_000,
            'scope': {'phase': phase, 'context': {key: item for key, item in context.items()
                if key != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(owner)}}}


class Row:
    """SQLite's named access and ordered tuple projection, without SQLite."""
    def __init__(self, **values):
        self.data = values

    def __getitem__(self, key):
        return self.data[key]

    def __setitem__(self, key, value):
        self.data[key] = value

    def __iter__(self):
        return iter(self.data.values())

    def keys(self):
        return self.data.keys()

    def get(self, key, default=None):
        return self.data.get(key, default)


class ActionRouteRules(unittest.TestCase):
    def setUp(self):
        self.clock = SimpleNamespace(monotonic=Mock(return_value=100),
            monotonic_ns=Mock(return_value=100_000_000_000))
        clock = patch.object(rc, 'time', self.clock)
        clock.start(); self.addCleanup(clock.stop)

    def test_original_wire_payload_and_scope_injuries_refuse_without_claim_or_budget(self):
        original = envelope('claim')['input']['payload']
        normalized = route._claim_inputs(original, 'operation-original')
        self.assertEqual(normalized, {'plan': original['plan'], 'task': 'review-original',
            'turns': 8, 'payload': {}, '_operation': 'operation-original'})
        for injury in ('publication', 'cycle', 'turns', 'extra', 'missing'):
            inputs = copy.deepcopy(original)
            if injury == 'publication': inputs['publication'] = 'audience'
            elif injury == 'cycle': inputs['cycle'] = 0
            elif injury == 'turns': inputs['turns'] = True
            elif injury == 'extra': inputs['payload'] = {}
            else: inputs.pop('cycle')
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                route._claim_inputs(inputs, 'operation-original')
        with self.assertRaises(ValueError): route.ActionBinding(None, None, None, None, None, None, None, None, None)

    def test_separate_native_original_parser_preserves_private_wrapped_parser_strictness(self):
        value = envelope(); cls = native_accept_source.NativeAcceptPort
        direct = cls.from_original_envelope(value)
        self.assertEqual(direct._operation, 'native_accept')
        self.assertEqual(direct._caller_end_ns, 102_000_000_000)
        with self.assertRaises(ValueError): cls.from_engine_envelope(value)
        wrapped = copy.deepcopy(value); wrapped['input'] = {'operation': 'native_accept', 'payload': value['input']}
        cls.from_engine_envelope(wrapped)
        with self.assertRaises(ValueError): cls.from_original_envelope(wrapped)
        for injury in ('missing', 'extra', 'coordinate', 'expired'):
            changed = copy.deepcopy(value)
            if injury == 'missing': changed['input'].pop('results')
            elif injury == 'extra': changed['input']['operation'] = 'native_accept'
            elif injury == 'coordinate': changed['context']['job_id'] = 'foreign'
            else: changed['caller_deadline']['end_ns'] = 1
            with self.subTest(injury=injury), self.assertRaises(ValueError): cls.from_original_envelope(changed)

    def test_original_command_selects_flat_native_or_wrapped_claim_wire(self):
        for operation in ('claim', 'native_accept'):
            value = envelope(operation)
            expected = value['input']['payload'] if operation == 'claim' else value['input']
            self.assertEqual(route._original_input(value, operation), expected)
            for wrong_operation in ('invoke', 'unknown', 'claim' if operation == 'native_accept' else 'native_accept'):
                with self.subTest(operation=operation, wrong=wrong_operation), self.assertRaises(ValueError):
                    route._original_input(value, wrong_operation)
        wrapped = envelope(); wrapped['input'] = {'operation': 'native_accept', 'payload': wrapped['input']}
        with self.assertRaises(ValueError): route._original_input(wrapped, 'native_accept')

    def test_native_result_selection_requires_one_successful_original_branch_and_clean_status(self):
        wire = native_wire(); normalized, selected = route._native_inputs(wire)
        self.assertEqual(selected, JOB)
        self.assertEqual(normalized, {'plan': wire['plan'], 'claim': wire['claim'],
            'agent': wire['results'][JOB]['output']['agent'], 'report': {'complete': True}, 'round': 0})
        selected_output, turn_inputs = action.native_acceptance(wire)
        self.assertEqual(selected_output['accept_operation'], 'turn_result')
        self.assertEqual(turn_inputs, {**normalized, 'publication': '', 'status': 'succeeded',
            'error': '', 'failure_class': '', 'unsafe_failure_class': '', 'retried': False})
        for injury in ('missing-branch', 'foreign-branch', 'none', 'two', 'retry', 'failed',
                'row-extra', 'output-extra', 'output-status', 'error', 'failure_class', 'unsafe_failure_class',
                'round', 'mode', 'publication'):
            changed = copy.deepcopy(wire); results = changed['results']; output = results[JOB]['output']
            if injury == 'missing-branch': del results['retry']
            elif injury == 'foreign-branch': results['foreign'] = results.pop(JOB)
            elif injury == 'none': results[JOB]['status'] = 'skipped'
            elif injury == 'two': results['initial'] = copy.deepcopy(results[JOB])
            elif injury == 'retry': results['retry'] = results.pop(JOB)
            elif injury == 'failed': results[JOB]['status'] = 'failed'
            elif injury == 'row-extra': results[JOB]['extra'] = True
            elif injury == 'output-extra': output['extra'] = True
            elif injury == 'output-status': output['status'] = 'failed'
            elif injury in ('error', 'failure_class', 'unsafe_failure_class'): output[injury] = 'failure'
            elif injury == 'round': changed['round'] = True
            elif injury == 'mode': changed['mode'] = 'checklist'
            else: changed['publication'] = 'audience'
            with self.subTest(injury=injury), self.assertRaises(ValueError): route._native_inputs(changed)

    def test_original_result_shape_selects_checklist_continuation_without_retry_or_feedback(self):
        inputs, _ = route._native_inputs(native_wire())
        for complete in (False, True):
            result = route._shape(inputs, {'complete': complete, 'feedback': 'private', 'evidence': ['source']})
            self.assertEqual(result, {'complete': complete, 'evidence': ['source'], 'checklist': not complete,
                'retry': False, 'prompt': '', 'task_input': {}, 'agent': inputs['agent'], 'native_report': inputs['report']})

    def test_foreign_uncertain_outer_record_refuses_before_original_budget(self):
        value = envelope('claim'); inputs = value['input']['payload']
        plan = {'logical_run': 'original-run', 'fingerprint': 'e' * 64}
        ident = core.digest([plan['logical_run'], 'claim', value['context']['operation_key']])
        fingerprint = core.digest([plan['fingerprint'], inputs])
        ledger = object.__new__(core.Ledger); ledger.read_only = False
        response = None
        def execute(sql, parameters):
            self.assertEqual(sql, 'SELECT kind,input,state,result FROM operations WHERE id=?')
            self.assertEqual(parameters, (ident,))
            return SimpleNamespace(fetchone=lambda: response)
        ledger.db = SimpleNamespace(in_transaction=False, execute=Mock(side_effect=execute))
        def bind(): return route.bind(value, ROOT, ledger, plan, inputs, ident, fingerprint, operation='claim')
        for retained in (None, Row(kind='claim', input=fingerprint, state='uncertain', result=''),
                Row(kind='claim', input=fingerprint, state='complete', result='artifacts/' + 'f' * 64 + '.json')):
            response = retained
            bound = bind()
            self.assertIs(bound.ledger, ledger); self.assertEqual(bound.ident, ident)
            self.assertEqual(rc.strict_json(bound.normalized_json), route._claim_inputs(inputs, ident))
        for field, replacement in (('kind', 'native_accept'), ('input', '0' * 64),
                ('state', 'pending'), ('result', 'artifacts/' + '0' * 64 + '.json')):
            response = Row(kind='claim', input=fingerprint, state='uncertain', result='')
            response[field] = replacement
            with self.subTest(field=field), self.assertRaises(ValueError): bind()

    def test_readonly_port_requires_original_phase_coordinate_deadline_and_command(self):
        for operation in ('claim', 'native_accept'):
            for phase in ('reconcile', 'validate_checkpoint'):
                value = envelope(operation, phase)
                port = route._read_port(value, operation)
                self.assertEqual((port._operation, port._phase, port._caller_end_ns), (operation, phase, 102_000_000_000))
                for injury in ('deadline', 'coordinate', 'phase', 'token'):
                    changed = copy.deepcopy(value)
                    if injury == 'deadline': changed.pop('caller_deadline')
                    elif injury == 'coordinate': changed['context']['step_id'] = 'foreign'
                    elif injury == 'phase': changed['phase'] = 'execute'
                    else: changed['task_state']['token'] = 'foreign'
                    with self.subTest(operation=operation, phase=phase, injury=injury), self.assertRaises(ValueError):
                        route._read_port(changed, operation)
                    ledger = object.__new__(core.Ledger); ledger.read_only = True
                    ledger.db = SimpleNamespace(in_transaction=False, execute=Mock())
                    refused = route.recover(changed, ROOT, ledger, {}, route._original_input(changed, operation), 'original-operation',
                        'e' * 64, operation=operation)
                    self.assertEqual(refused, {'valid': False} if changed['phase'] == 'validate_checkpoint'
                        else {'outcome': 'unknown', 'proof': {'ordinary_action_unresolved': 'original-operation'}})
                    ledger.db.execute.assert_not_called()

    def test_retained_source_replay_allows_only_same_owner_and_monotonic_generation(self):
        capsule = {key: key + '-original' for key in ('key', 'input_identity', 'base_manifest',
            'prepared_digest', 'request_reference')}
        capsule['provenance'] = {'request_id': 'original-request'}
        current = {'phase': 'reconcile', 'runtime_owner': {'run_id': 'c' * 32, 'generation': 3},
            'root_run_id': 'a' * 32, 'original_action': {'attempt_id': 'original-attempt'}}
        context = SimpleNamespace(capsule_json=rc.go_json(capsule),
            association_json=rc.go_json({'capture_identity': 'd' * 64}), before_json=rc.go_json(current))
        historical = copy.deepcopy(current); historical['phase'] = 'execute'
        historical['runtime_owner']['generation'] = 2
        for claim in (False, True):
            record = {'ordinary_inputs': copy.deepcopy(capsule),
                'source': {'authenticated_source': {'capture_identity': 'd' * 64}} if claim else {'capture_identity': 'd' * 64},
                'inspection' if claim else 'native': {'current_run': copy.deepcopy(historical)}}
            self.assertEqual(route._old_source(record, context, claim), capsule)
            for injury in ('receipt', 'source', 'owner', 'future-generation', 'zero-generation', 'bool-generation', 'family'):
                changed = copy.deepcopy(record)
                old = changed['inspection' if claim else 'native']['current_run']
                if injury == 'receipt': changed['ordinary_inputs']['key'] = 'foreign'
                elif injury == 'source':
                    association = changed['source']['authenticated_source'] if claim else changed['source']
                    association['capture_identity'] = 'foreign'
                elif injury == 'owner': old['runtime_owner']['run_id'] = '0' * 32
                elif injury == 'future-generation': old['runtime_owner']['generation'] = 4
                elif injury == 'zero-generation': old['runtime_owner']['generation'] = 0
                elif injury == 'bool-generation': old['runtime_owner']['generation'] = True
                else: old['root_run_id'] = '0' * 32
                with self.subTest(claim=claim, injury=injury), self.assertRaises(ValueError):
                    route._old_source(changed, context, claim)
