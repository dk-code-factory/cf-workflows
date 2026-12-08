"""Feedback boundary and evidence rules over literal records and narrow memory ports."""
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission
from scripts import run_test_pieces as runner
from tests import installed_feedback_fixture as fixture
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_feedback_evidence import Closure
from tests import installed_feedback_evidence as evidence


class MemoryPath:
    def __init__(self, name='/memory', files=None):
        self.value = name
        self.files = {} if files is None else files
    def __truediv__(self, name):
        return MemoryPath(self.value + '/' + str(name), self.files)
    def __str__(self): return self.value
    def exists(self): return False
    def as_uri(self): return 'memory:' + self.value
    @property
    def name(self): return self.value.rsplit('/', 1)[-1]
    def write_bytes(self, raw): self.files[self.value] = raw
    def chmod(self, mode):
        if mode != 0o600: raise AssertionError(mode)


class FeedbackPolicyRules(unittest.TestCase):
    def setUp(self):
        for owner, name in ((Path, 'read_text'), (Path, 'read_bytes'),
                            (subprocess, 'Popen'), (sqlite3, 'connect')):
            self.enterContext(patch.object(owner, name, side_effect=AssertionError('unexpected I/O')))

    def component(self):
        value = object.__new__(FeedbackBoundary)
        value.base = MemoryPath()
        value.workspace = value.base / 'workspace'
        value.evidence = value.base / 'evidence'
        value.installed = value.base / 'installed'
        value.forbidden = value.base / 'forbidden'
        value.request_id = 'f03f-feedback-read'
        value.request_path = value.base / 'request.json'
        value.case = self
        value.receipt = {}
        value.deadline = time.monotonic() + 2
        value.completed = False
        value.runtime_ready = False
        value.original = {}
        return value

    def test_public_dispatch_uses_shared_remaining_work_without_reset(self):
        component = self.component()
        component.command = Mock(return_value={'status': 'waiting'})
        component.capture_materials = Mock()
        deadline = component.deadline
        component.dispatch_public('first-start')
        component.dispatch_public('pending-reentry')
        self.assertEqual(component.deadline, deadline)
        self.assertEqual(component.command.call_count, 2)
        for call in component.command.call_args_list:
            self.assertEqual(call.args[:2], ('plugin', 'dispatch'))
            self.assertEqual(call.kwargs, {'limit': 30})

    def test_stop_failure_preserves_reserved_owner_for_current_owner_cleanup(self):
        component = self.component()
        original = object()
        component.controller = original
        component.controller_log = io.BytesIO()
        component.observer_owner = {'pid': 7}
        component.command = Mock(side_effect=TimeoutError('stock stop failed'))
        with patch.object(runner, '_stop') as stop:
            with self.assertRaisesRegex(TimeoutError, 'stock stop failed'):
                component.stop_controller()
        stop.assert_called_once_with(original)
        self.assertIs(component.controller, original)
        self.assertEqual(component.observer_owner, {'pid': 7})
        with self.assertRaisesRegex(ValueError, 'stop and reap'):
            component.start_controller()

    def test_stop_success_reaps_before_resetting_owner_pin(self):
        component = self.component()
        original = object()
        component.controller = original
        component.controller_log = io.BytesIO()
        component.observer_owner = {'pid': 7}
        component.receipt['controller_generations'] = [{}]
        component.command = Mock(return_value={})

        def reap(value):
            self.assertIs(value, original)
            self.assertIs(component.controller, original)
            self.assertTrue(hasattr(component, 'observer_owner'))
        with patch.object(runner, '_stop', side_effect=reap), patch.object(runner, '_leader_exited', return_value=True):
            component.stop_controller()
        self.assertIsNone(component.controller)
        self.assertFalse(hasattr(component, 'observer_owner'))
        component.command.assert_called_once_with('stop', '--workspace', str(component.workspace), limit=3)

    def response(self, status='waiting', run_id='a' * 32):
        terminal = status == 'blocked'
        return {'status': status, 'run_id': run_id, 'target_execution': 'requested', 'engine_status': {'plan_identity': 'b' * 64}, 'workflow_result': {'terminal': terminal, 'ready': False, 'succeeded': False, 'plan_identity': 'b' * 64}, 'error': {'path': 'workflow_result'}}

    def test_independent_restart_reenters_same_root_after_stop_without_new_admission(self):
        component = self.component()
        component.boundary = 'stopped-restart'
        order = []
        component.start_controller = lambda: order.append('start-controller')
        component.stop_controller = lambda: order.append('stock-stop-reap')
        component.dispatch_public = Mock(side_effect=[self.response(), self.response('blocked')])
        saved = {'workflow': {'expected_identity': 'b' * 64}, 'attempted': True}
        component.require_materials = Mock(return_value=saved)
        component.capture_materials = Mock()
        component.capture_stable = lambda label: order.append('stable-' + label)

        def observe(value):
            component.receipt['root_observation'] = {'status': 'running'}
        component.observe_root = observe
        actual = {'roots': [{'id': 'a' * 32, 'workflow_ref': fixture.WORKFLOW, 'status': 'canceled'}], 'admission_root_ids': ['a' * 32], 'counts': {'attempts': 2}, 'provider_observations': []}

        def capture(label):
            order.append(label)
            return actual
        component.runtime_snapshot = capture
        with patch('tests.installed_feedback_component.snapshot', return_value={}):
            component.execute()
        self.assertEqual(order, ['start-controller', 'stock-stop-reap', 'stable-stopped-baseline', 'stopped-baseline', 'start-controller', 'restart-after'])
        self.assertEqual(component.dispatch_public.call_count, 2)
        self.assertTrue(component.completed)
        component.dispatch_public = Mock(side_effect=[self.response(), self.response('blocked', 'c' * 32)])
        with patch('tests.installed_feedback_component.snapshot', return_value={}), self.assertRaises(AssertionError):
            component.execute()

    def test_pending_contract_rejects_forged_readiness_and_cross_root(self):
        component = self.component()
        value = self.response()
        self.assertEqual(component.require_pending(value), 'a' * 32)
        value['workflow_result']['outputs'] = {'complete': True, 'provisional': False}
        with self.assertRaises(AssertionError):
            component.require_pending(value)
        value = self.response()
        value['workflow_result']['ready'] = True
        with self.assertRaises(AssertionError):
            component.require_pending(value)
        with self.assertRaises(AssertionError):
            component.require_pending(self.response(), 'c' * 32)

    def attention_case(self):
        component = self.component()
        component.boundary = 'stopped-attention-reentry'
        order = []
        component.start_controller = lambda: order.append('start-controller')
        component.stop_controller = lambda: order.append('stock-stop-reap')
        second = self.response()
        for name in ('engine_status', 'workflow_result'):
            second[name].update(workflow={'run_id': 'a' * 32, 'status': 'needs_attention'}, terminal=False, succeeded=False)
        component.dispatch_public = Mock(side_effect=[self.response(), second])
        component.require_materials = Mock(return_value={'workflow': {'expected_identity': 'b' * 64}, 'attempted': True})
        component.capture_materials = Mock()
        component.capture_stable = lambda label: order.append('stable-' + label)
        component.observe_root = lambda value: component.receipt.update(root_observation={'status': 'running'})
        baseline = {'roots': [{'id': 'a' * 32, 'workflow_ref': fixture.WORKFLOW, 'status': 'needs_attention'}], 'admission_root_ids': ['a' * 32], 'counts': {'runs': 3, 'attempts': 1, 'workers': 0, 'messages': 0}, 'action_operations': [{'operation': 'snapshot_request'}], 'provider_observations': []}
        after = json.loads(json.dumps(baseline))

        def capture(label):
            order.append(label)
            return baseline if label == 'stopped-baseline' else after
        component.runtime_snapshot = capture
        component.attention_binding = Mock(return_value={'generation': 1, 'original': 'unchanged'})
        return (component, order, baseline, after, second)

    def test_stopped_attention_reentry_is_waiting_same_root_without_new_effects(self):
        component, order, baseline, after, second = self.attention_case()
        with patch('tests.installed_feedback_component.snapshot', return_value={}):
            component.execute()
        self.assertEqual(order, ['start-controller', 'stock-stop-reap', 'stable-stopped-baseline', 'stopped-baseline', 'start-controller', 'attention-after'])
        self.assertEqual(component.dispatch_public.call_args_list, [unittest.mock.call('first-start'), unittest.mock.call('attention-reentry')])
        self.assertEqual(component.attention_binding.call_count, 2)
        self.assertTrue(component.completed)
        self.assertTrue(component.receipt['attention_reentry']['no_new_execution_effects'])

    def test_stopped_attention_reentry_rejects_wrong_status_and_new_effects(self):
        mutations = {'baseline-terminal': lambda c, b, a, s: b['roots'][0].update(status='canceled'), 'response-terminal': lambda c, b, a, s: s['workflow_result'].update(terminal=True), 'response-status': lambda c, b, a, s: s['engine_status']['workflow'].update(status='running'), 'response-root': lambda c, b, a, s: s.update(run_id='c' * 32), 'projected-root': lambda c, b, a, s: s['workflow_result']['workflow'].update(run_id='c' * 32), 'response-output': lambda c, b, a, s: s['workflow_result'].update(outputs={}), 'response-complete': lambda c, b, a, s: s.update(complete=False), 'new-attempt': lambda c, b, a, s: a['counts'].update(attempts=2), 'new-worker': lambda c, b, a, s: a['counts'].update(workers=1), 'new-message': lambda c, b, a, s: a['counts'].update(messages=1), 'new-admission': lambda c, b, a, s: a['admission_root_ids'].append('c' * 32), 'new-action': lambda c, b, a, s: a['action_operations'].append({'operation': 'prepare'}), 'new-provider-turn': lambda c, b, a, s: a['provider_observations'].append({'report_emitted': False, 'task': {'skill': 'read-feedback', 'kind': 'inspection', 'definition': 'leaf'}}), 'changed-binding': lambda c, b, a, s: setattr(c.attention_binding, 'side_effect', [{'generation': 1}, {'generation': 2}])}
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                component, order, baseline, after, second = self.attention_case()
                mutate(component, baseline, after, second)
                with patch('tests.installed_feedback_component.snapshot', return_value={}), self.assertRaises(AssertionError):
                    component.execute()
                self.assertFalse(component.completed)
                self.assertLessEqual(component.dispatch_public.call_count, 2)

    def test_public_cancel_setup_observes_terminal_and_preserves_attention_before_second_control(self):
        for statuses, expected in ((['running', 'canceled'], 1), (['running', 'needs_attention', 'canceled'], 2)):
            with self.subTest(statuses=statuses):
                component = self.component()
                order = []
                component.observer_identity = Mock(return_value={'pid': 123, 'socket': [1, 2]})

                def root(status):
                    return {'id': 'a' * 32, 'status': status, 'jobs': {'original': {'error': 'unsafe retained'}}, 'failure_class': 'action_integrity'}
                values = iter((root(status) for status in statuses))

                def observe(first, *, until):
                    value = next(values)
                    order.append('observe-' + value['status'])
                    return value
                component.observe_root = observe
                component.runtime_snapshot = lambda label, **kwargs: order.append('capture-' + label) or {'saved': label}
                component.command = Mock(side_effect=lambda *args, **kwargs: order.append('cancel') or {'id': 'a' * 32, 'cancellation_requested': True})
                deadline = component.deadline
                component.cancel_original(self.response())
                self.assertEqual(component.deadline, deadline)
                self.assertEqual(component.command.call_count, expected)
                for call in component.command.call_args_list:
                    self.assertEqual(call.args, ('cancel', '--workspace', str(component.workspace), '--timeout', '2s', 'a' * 32))
                    self.assertLessEqual(call.kwargs['limit'], 2)
                setup = component.receipt['public_cancel_setup']
                self.assertLessEqual(setup['deadline_monotonic'], setup['started_monotonic'] + 5)
                self.assertEqual(setup['terminal_root']['status'], 'canceled')
                if expected == 2:
                    self.assertLess(order.index('capture-before-second-cancel'), len(order) - 2)
                    self.assertEqual([v['label'] for v in setup['observations']], ['before-first-cancel', 'after-cancel-1', 'before-second-cancel', 'after-cancel-2'])

    def test_public_cancel_setup_is_shared_bounded_and_never_retries_unknown_or_live_status(self):
        for status, expected_calls in (('running', 1), ('needs_attention', 2), ('succeeded', 1), ('unknown', 1)):
            with self.subTest(status=status):
                component = self.component()
                clock = SimpleNamespace(now=100.0)
                component.deadline = 145.0
                component.observer_identity = Mock(return_value={'pid': 123})
                component.runtime_snapshot = Mock(return_value={'saved': True})
                states = iter(['running'])

                def observe(_first, *, until):
                    self.assertEqual(until, 105.0)
                    return {'id': 'a' * 32, 'status': next(states, status), 'jobs': {}}
                component.observe_root = observe
                component.command = Mock(return_value={'id': 'a' * 32, 'cancellation_requested': True})

                def sleep(seconds):
                    self.assertLessEqual(clock.now + seconds, 105.0)
                    clock.now += seconds
                with patch('tests.installed_feedback_component.time.monotonic', side_effect=lambda: clock.now), patch('tests.installed_feedback_component.time.sleep', side_effect=sleep), self.assertRaises((AssertionError, TimeoutError)):
                    component.cancel_original(self.response())
                self.assertEqual(component.command.call_count, expected_calls)
                self.assertEqual(component.deadline, 145.0)
                self.assertNotIn('terminal_root', component.receipt['public_cancel_setup'])

    def test_public_cancel_setup_rejects_wrong_control_owner_and_changed_unsafe_record(self):
        for wrong in ('response-root', 'ack-type', 'owner', 'unsafe-record'):
            with self.subTest(wrong=wrong):
                component = self.component()
                component.observer_identity = Mock(return_value={'pid': 123})
                if wrong == 'owner':
                    component.observer_identity.side_effect = [{'pid': 123}, {'pid': 456}]
                unsafe = {'id': 'a' * 32, 'status': 'needs_attention', 'jobs': {'original': 'unsafe'}, 'failure_class': 'action_integrity'}
                component.observe_root = Mock(side_effect=[dict(unsafe, status='running'), unsafe, dict(unsafe, status='canceled', jobs={} if wrong == 'unsafe-record' else unsafe['jobs'])])
                component.runtime_snapshot = Mock(return_value={'saved': True})
                component.command = Mock(return_value={'id': 'c' * 32 if wrong == 'response-root' else 'a' * 32, 'cancellation_requested': 1 if wrong == 'ack-type' else True})
                with self.assertRaises(AssertionError):
                    component.cancel_original(self.response())
                self.assertLessEqual(component.command.call_count, 2)

    def test_canceled_restart_stops_only_after_real_terminal_and_reentry_has_no_effects(self):
        for mutation in ('none', 'not-terminal', 'new-attempt', 'new-provider', 'wrong-result-status'):
            with self.subTest(mutation=mutation):
                component, order, baseline, after, second = self.attention_case()
                component.boundary = 'public-canceled-restart'
                baseline['roots'][0]['status'] = after['roots'][0]['status'] = 'canceled'
                second.update(status='blocked')
                for name in ('engine_status', 'workflow_result'):
                    second[name].update(terminal=True)
                    second[name]['workflow'].update(status='canceled')

                def cancel(first):
                    order.append('observed-public-cancel-terminal')
                    if mutation == 'not-terminal':
                        raise TimeoutError('terminal not observed')
                component.cancel_original = cancel
                if mutation == 'new-attempt':
                    after['counts']['attempts'] += 1
                if mutation == 'new-provider':
                    after['provider_observations'].append({'report_emitted': False, 'task': {'skill': 'read-feedback', 'kind': 'inspection', 'definition': 'leaf'}})
                if mutation == 'wrong-result-status':
                    second['workflow_result']['workflow']['status'] = 'needs_attention'
                with patch('tests.installed_feedback_component.snapshot', return_value={}):
                    if mutation == 'none':
                        component.execute()
                    else:
                        with self.assertRaises((AssertionError, TimeoutError)):
                            component.execute()
                if mutation == 'not-terminal':
                    self.assertNotIn('stock-stop-reap', order)
                    self.assertEqual(component.dispatch_public.call_count, 1)
                elif mutation == 'none':
                    self.assertLess(order.index('observed-public-cancel-terminal'), order.index('stock-stop-reap'))
                    self.assertTrue(component.completed)
                    self.assertEqual(component.dispatch_public.call_count, 2)
                    self.assertTrue(component.receipt['canceled_reentry']['no_new_execution_effects'])


    def test_dispatch_capture_error_retains_original_failure(self):
        component = self.component()
        component.command = Mock(side_effect=TimeoutError('original dispatch timeout'))
        component.capture_materials = Mock(side_effect=OSError('evidence unavailable'))
        with self.assertRaisesRegex(TimeoutError, 'original dispatch timeout'):
            component.dispatch_public('capture-error')
        self.assertEqual(component.receipt['material_capture_errors'],
                         [{'label': 'capture-error', 'error_type': 'OSError'}])


class MemoryCursor:
    def __init__(self, rows): self.rows = rows; self.closed = False
    def __iter__(self): return iter(self.rows)
    def close(self): self.closed = True


class MemoryDatabase:
    """The SQL result port; Closure still queries, decodes, scans and binds records."""
    def __init__(self, records, admissions):
        self.records = records
        self.admissions = admissions
        self.closed = False
    def set_progress_handler(self, callback, steps): self.progress = callback
    def execute(self, sql, args=()):
        if sql == 'SELECT run_id FROM admission_requests':
            rows = [(value,) for value in self.admissions]
        elif sql.startswith('SELECT id FROM runs WHERE origin_id!='):
            rows = []
        elif sql.startswith('SELECT CASE WHEN length(CAST(record AS BLOB))'):
            table = sql.split(' FROM ', 1)[1].split()[0]
            rows = [(admission.canonical(value),) if value is not None else (None,)
                    for value in self.records.get(table, [])]
        else:
            raise AssertionError('unexpected SQL result request: ' + sql)
        return MemoryCursor(rows)
    def close(self): self.closed = True


def literal_closure():
    value = object.__new__(Closure)
    value.base = Path('/memory/private')
    value.namespace = value.base / 'namespace'
    value.target = MemoryPath('/memory/evidence')
    value.deadline = time.monotonic() + 2
    value.bytes = value.nodes = value.rows = 0
    value.files, value.pending, value.references = {}, [], set()
    value.preparations, value.logical_runs = set(), set()
    value.snapshot_requests, value.request_coordinates = set(), {}
    value.ledger_producer_seen = False
    return value


class FeedbackEvidenceRules(unittest.TestCase):
    def setUp(self):
        for owner, name in ((Path, 'read_text'), (Path, 'read_bytes'),
                            (subprocess, 'Popen'), (sqlite3, 'connect')):
            self.enterContext(patch.object(owner, name, side_effect=AssertionError('unexpected I/O')))

    @contextmanager
    def capture_ports(self, closure, request, *, bound=True, later=None, worker=False, message=False,
                      prepare=None):
        raw = admission.canonical(request)
        stem = hashlib.sha256(raw).hexdigest()
        request_ref, artifact_ref = 'requests/' + stem + '.json', 'artifacts/' + stem + '.json'
        actions = [{'state': 'completed', 'input': {'operation': 'snapshot_request',
            'payload': {'request': request_ref if bound else 'requests/' + 'e' * 64 + '.json'}}}]
        bodies = {request_ref: raw, artifact_ref: raw}
        if not bound:
            other = admission.canonical({'pr': 'https://github.com/owner/repo/pull/7', 'instructions': 'Unrelated.'})
            other_ref = 'requests/' + hashlib.sha256(other).hexdigest() + '.json'
            actions[0]['input']['payload']['request'] = other_ref
            bodies[other_ref] = other
        if prepare is not None:
            actions.append({'state': prepare, 'input': {'operation': 'prepare',
                'payload': {'snapshot': artifact_ref, 'controls': {}}},
                'result': {'output': {'logical_run': request['logical_run'], 'plan': artifact_ref}} if prepare == 'completed' else {}})
        if later:
            actions.append({'state': 'admitted', 'input': {'operation': later}})
        root = {'id': 'a' * 32, 'status': 'canceled', 'workflow_ref': fixture.WORKFLOW}
        records = {'runs': [root], 'action_attempts': actions,
                   'workers': [{}] if worker else [], 'messages': [{}] if message else []}
        database = MemoryDatabase(records, [root['id']])
        def directory(path, **kwargs):
            return [closure.namespace / artifact_ref] if path.name == 'artifacts' else []
        closure.backup = lambda source, name: MemoryPath('/memory/' + name)
        closure.known_directory = directory
        closure.ci_registry = lambda: None
        def descriptor(path, base):
            self.assertEqual(base, closure.base)
            return io.BytesIO(bodies[str(path.relative_to(closure.namespace))])
        with patch.object(evidence.sqlite3, 'connect', return_value=database), \
             patch.object(evidence, 'owned_descriptor', side_effect=descriptor), \
             patch.object(evidence.os, 'fdopen', side_effect=lambda descriptor, mode: descriptor):
            yield database

    def test_snapshot_exception_rejects_unbound_shape_nested_and_downstream_coordinates(self):
        for problem in ('valid', 'unbound', 'shape', 'nested', 'claim', 'native_accept', 'worker', 'message'):
            with self.subTest(problem=problem):
                closure = literal_closure()
                request = {'pr': 'https://github.com/owner/repo/pull/7',
                           'instructions': 'Inspect the original feedback.', 'logical_run': 'snapshot-only'}
                if problem == 'shape': request['plan'] = 'not a request field'
                if problem == 'nested': request['instructions'] = '{"logical_run":"nested-coordinate"}'
                with self.capture_ports(closure, request, bound=problem != 'unbound',
                        later=problem if problem in ('claim', 'native_accept') else None,
                        worker=problem == 'worker', message=problem == 'message') as database:
                    if problem == 'valid':
                        result = closure.capture(Path('/memory/source.sqlite'), 'a' * 32)
                        self.assertEqual(result['ledgers'], [])
                        self.assertEqual(result['ledger_not_created_yet'][0]['logical_run'], 'snapshot-only')
                        self.assertEqual(len(result['references']), 2)
                        self.assertIn('/memory/evidence/closure.json', closure.target.files)
                    else:
                        with self.assertRaisesRegex(ValueError, 'application ledger missing'):
                            closure.capture(Path('/memory/source.sqlite'), 'a' * 32)
                self.assertTrue(database.closed)

    def test_only_completed_prepare_promises_a_ledger(self):
        request = {'pr': 'https://github.com/owner/repo/pull/7',
                   'instructions': 'Inspect.', 'logical_run': 'snapshot-only'}
        for state in ('admitted', 'running', 'completed'):
            with self.subTest(state=state):
                closure = literal_closure()
                with self.capture_ports(closure, request, prepare=state):
                    if state == 'completed':
                        with self.assertRaisesRegex(ValueError, 'application ledger missing'):
                            closure.capture(Path('/memory/source.sqlite'), 'a' * 32)
                    else:
                        result = closure.capture(Path('/memory/source.sqlite'), 'a' * 32)
                        self.assertEqual(result['ledger_not_created_yet'][0]['logical_run'], 'snapshot-only')

    def test_action_producer_payload_and_completed_prepare_schemas(self):
        reference = 'requests/' + 'a' * 64 + '.json'
        for payload in ({'request': reference}, {'request': reference, 'entry': 'dk-pr-read-feedback'}):
            closure = literal_closure()
            closure.action_producers([{'input': {'operation': 'snapshot_request', 'payload': payload}}])
            self.assertEqual(closure.snapshot_requests, {'a' * 64})
            self.assertFalse(closure.ledger_producer_seen)
        invalid = [None, {}, {'request': reference, 'entry': True}, {'request': reference, 'extra': 1},
                   {'request': reference.replace('requests/', 'artifacts/')}, {'request': '../request.json'},
                   {'request': 1}]
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaisesRegex(ValueError, 'literal owned request'):
                literal_closure().action_producers([{'input': {'operation': 'snapshot_request', 'payload': payload}}])
        for action in (None, {}, {'input': []}):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, 'input must be an object'):
                literal_closure().action_producers([action])
        output = {'logical_run': 'original-root_7', 'plan': 'artifacts/' + 'b' * 64 + '.json'}
        closure = literal_closure()
        closure.action_producers([{'state': 'completed', 'input': {'operation': 'prepare'}, 'result': {'output': output}}])
        self.assertEqual(closure.logical_runs, {hashlib.sha256(b'original-root_7').hexdigest() + '.sqlite'})
        self.assertTrue(closure.ledger_producer_seen)
        for bad in (None, {}, {**output, 'logical_run': '../escape'}, {**output, 'logical_run': True},
                    {**output, 'plan': reference}):
            with self.subTest(output=bad), self.assertRaisesRegex(ValueError, 'ledger/plan evidence'):
                literal_closure().action_producers([{'state': 'completed', 'input': {'operation': 'prepare'},
                                                    'result': {'output': bad}}])

    def test_scan_nested_json_reference_and_coordinate_rules(self):
        closure = literal_closure()
        reference = 'artifacts/' + 'a' * 64 + '.json'
        closure.scan({'body': json.dumps({'reference': reference}), 'duplicate': reference,
                      'preparation': 'b' * 64, 'logical_run': 'run-7'})
        self.assertEqual(closure.references, {reference})
        self.assertEqual(closure.pending, [reference])
        self.assertEqual(closure.preparations, {'b' * 64 + '.json'})
        self.assertEqual(closure.logical_runs, {hashlib.sha256(b'run-7').hexdigest() + '.sqlite'})
        for value in ('artifacts/invalid.json', 'requests/../escape.json', {'logical_run': '../escape'},
                      {'logical_run': 1}, {'logical_run': ''}, {'logical_run': 'a' * 101}):
            with self.subTest(value=value), self.assertRaises(ValueError): literal_closure().scan(value)
        literal_closure().scan('{not json prose')

    def test_resource_limits_are_checked_without_building_a_database(self):
        for field, limit in (('bytes', evidence.MAX_BYTES), ('nodes', evidence.MAX_NODES), ('rows', evidence.MAX_ROWS)):
            closure = literal_closure(); setattr(closure, field, limit); closure.check()
            setattr(closure, field, limit + 1)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'byte/node/row limit'): closure.check()
        closure = literal_closure(); closure.deadline = 0
        with self.assertRaisesRegex(TimeoutError, 'closure deadline'): closure.check()
        for constant, value, pattern in (('MAX_NODES', [1, 2], 'byte/node/row'),
                ('MAX_DEPTH', [[1]], 'depth'), ('MAX_FILES', ['artifacts/' + c * 64 + '.json' for c in 'ab'], 'reference limit')):
            with self.subTest(constant=constant), patch.object(evidence, constant, 1), self.assertRaisesRegex(ValueError, pattern):
                literal_closure().scan(value)
        with patch.object(evidence, 'MAX_BODY', 2), self.assertRaisesRegex(ValueError, 'exceeds 1MiB'):
            literal_closure().decode(b'null')
        closure = literal_closure()
        with patch.object(evidence, 'MAX_FILES', 1), self.assertRaisesRegex(ValueError, 'snapshot request limit'):
            closure.action_producers([{'input': {'operation': 'snapshot_request', 'payload': {'request': 'requests/' + c * 64 + '.json'}}} for c in 'ab'])

    def test_records_decode_strict_json_and_reject_oversized_sql_values(self):
        closure = literal_closure()
        database = MemoryDatabase({'runs': [{'id': 'a' * 32}]}, [])
        self.assertEqual(list(closure.records(database, 'runs')), [{'id': 'a' * 32}])
        self.assertEqual(closure.rows, 1)
        with self.assertRaisesRegex(ValueError, 'oversized SQLite evidence record'):
            list(literal_closure().records(MemoryDatabase({'runs': [None]}, []), 'runs'))
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'[] trailing'):
            with self.subTest(raw=raw), self.assertRaises(ValueError): literal_closure().decode(raw)

    def test_immutable_body_requires_exact_hash_and_canonical_json(self):
        for problem in ('valid', 'hash', 'noncanonical', 'file-limit'):
            with self.subTest(problem=problem):
                closure = literal_closure()
                raw = b'{"evidence":true}' if problem != 'noncanonical' else b'{ "evidence": true }'
                reference = 'artifacts/' + hashlib.sha256(raw).hexdigest() + '.json'
                if problem == 'hash': reference = 'artifacts/' + 'a' * 64 + '.json'
                if problem == 'file-limit': closure.files = {str(n): {} for n in range(evidence.MAX_FILES)}
                with patch.object(evidence, 'owned_descriptor', return_value=io.BytesIO(raw)), \
                     patch.object(evidence.os, 'fdopen', side_effect=lambda descriptor, mode: descriptor):
                    if problem == 'valid':
                        self.assertEqual(closure.copy_json(closure.namespace / reference, 'body.json', reference=reference), {'evidence': True})
                        self.assertEqual(closure.target.files['/memory/evidence/body.json'], raw)
                    else:
                        with self.assertRaisesRegex(ValueError, 'file limit|body differs'):
                            closure.copy_json(closure.namespace / reference, 'body.json', reference=reference)


class MemoryReadFile:
    def __init__(self, path, raw): self.path, self.raw = path, raw
    def as_uri(self): return 'memory:' + str(self.path)
    def open(self, mode):
        if mode != 'rb': raise AssertionError(mode)
        return io.BytesIO(self.raw)


class AttentionRecordRules(unittest.TestCase):
    def test_captured_identity_generation_configuration_and_deadline_rules(self):
        for problem in ('valid', 'generation', 'plan', 'configuration', 'expired', 'origin',
                        'missing-record', 'status', 'duplicate'):
            with self.subTest(problem=problem):
                value = object.__new__(FeedbackBoundary)
                value.case = self
                value.base = Path('/memory/private')
                value.workspace = value.base / 'workspace'
                value.evidence = Path('/memory/evidence')
                value.request_path = value.base / 'request.json'
                value.deadline = time.monotonic() + (-1 if problem == 'expired' else 2)
                value.receipt = {'storage_config_path': str(value.base / 'storage.conf')}
                for key in ('agents', 'request', 'storage_config', 'provider_fixture'):
                    value.receipt[key + '_sha256'] = hashlib.sha256(b'literal owned bytes').hexdigest()
                record = {'id': 'a' * 32, 'origin_run_id': 'a' * 32, 'execution_generation': 1,
                    'native_plan_sha': ('c' if problem == 'plan' else 'b') * 64,
                    'status': 'canceled' if problem == 'status' else 'needs_attention', 'workflow_ref': fixture.WORKFLOW}
                row = (2 if problem == 'generation' else 1,
                       ('c' if problem == 'origin' else 'a') * 32, 'original-owner',
                       None if problem == 'missing-record' else admission.canonical(record))
                database = SimpleNamespace(set_progress_handler=lambda *args: None, close=lambda: None,
                    execute=Mock(return_value=SimpleNamespace(fetchall=lambda: [row] * (2 if problem == 'duplicate' else 1))))
                def owned(path, base):
                    return MemoryReadFile(path, b'changed' if problem == 'configuration' and path.name == 'agents.yml' else b'literal owned bytes')
                with patch.object(Path, 'read_bytes', side_effect=AssertionError('unexpected filesystem read')), \
                     patch.object(Path, 'read_text', side_effect=AssertionError('unexpected filesystem read')), \
                     patch.object(subprocess, 'Popen', side_effect=AssertionError('unexpected process')), \
                     patch.object(evidence.sqlite3, 'connect', return_value=database), \
                     patch('tests.installed_feedback_component.owned_file', side_effect=owned):
                    if problem == 'valid':
                        actual = value.attention_binding({'engine_database': '/memory/evidence/engine.sqlite'}, 'a' * 32, 'b' * 64)
                        self.assertEqual(actual['owner'], 'original-owner')
                        self.assertEqual(actual['generation'], 1)
                        self.assertEqual(set(actual['files']), {'agents', 'request', 'storage', 'provider_fixture'})
                        self.assertEqual(database.execute.call_args.args[1], ('a' * 32,))
                    else:
                        with self.assertRaises((AssertionError, TimeoutError)):
                            value.attention_binding({'engine_database': '/memory/evidence/engine.sqlite'}, 'a' * 32, 'b' * 64)
