"""Closed issue execution authority and terminal association rules using literal records."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
from prfix import issue_alternatives as issue, runtime_controls as runtime
from prfix.core import digest


class IssueExecutionRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('issue execution rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        self.plan = {'fingerprint': 'a' * 64, 'repository': 'github.com/owner/repo', 'logical_run': 'original-run',
            'issue_request': {'repository': 'github.com/owner/repo', 'instructions': 'Compare the complete original issue.'},
            'execution_fingerprint': 'e' * 64, 'tasks': [{'id': 'task-original', 'kind': 'alternatives'}],
            'snapshot': {'target': 'f' * 40}}
        self.context = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
            'attempt_id': 'original-attempt', 'attempt': 1, 'generation': 1,
            'execution_fingerprint': 'e' * 64, 'operation_key': 'original-operation'}
        self.current = {'version': 1, 'phase': 'execute',
            'original_action': {'workflow': 'workflows/helper.yml', **{k: v for k, v in self.context.items()
                if k not in ('execution_fingerprint', 'operation_key')}},
            'runtime_owner': {'run_id': 'b' * 32, 'generation': 2}, 'root_run_id': 'c' * 32,
            'native_plan_identity': 'd' * 64,
            'package': {'name': 'cf-workflows', 'version': 'fixture', 'engine_version': 'fixture',
                'skill': 'dk-issue-alternatives', 'workflow': 'workflows/issue-alternatives.yml',
                'digest': '1' * 64, 'host_digest': '2' * 64},
            'provenance': {'version': 1, 'request_id': 'original-reservation', 'request_digest': '3' * 64,
                'workspace_digest': '4' * 64, 'source_digest': '5' * 64, 'host_digest': '2' * 64,
                'skill': 'dk-issue-alternatives', 'purpose': 'workflow'}}
        self.owner = {'version': 1, 'kind': 'issue-alternatives-original-owner',
            'plan': self.plan['fingerprint'], 'repository': self.plan['repository'],
            'request': digest(self.plan['issue_request']), 'logical_run': self.plan['logical_run'],
            'occurrence': 'task-original', 'execution_fingerprint': 'e' * 64,
            **{k: copy.deepcopy(self.current[k]) for k in ('root_run_id', 'native_plan_identity', 'package', 'provenance')}}
        self.owner_ref = 'artifacts/' + '1' * 64 + '.json'
        self.owner_id = digest(['issue_original_owner', self.plan['fingerprint']])
        self.owner_row = {'id': self.owner_id, 'kind': 'issue_original_owner', 'state': 'complete',
                          'input': digest(self.owner), 'result': self.owner_ref}
        self.rows, self.artifacts = {self.owner_id: self.owner_row}, {self.owner_ref: self.owner}
        self.ledger = SimpleNamespace(db=Mock())
        def query(sql, parameters):
            self.assertEqual(sql, 'SELECT * FROM operations WHERE id=?')
            self.assertEqual(len(parameters), 1)
            return SimpleNamespace(fetchone=lambda: copy.deepcopy(self.rows.get(parameters[0])))
        self.ledger.db.execute.side_effect = query
        def read(root, reference):
            self.assertEqual(root, self.root)
            return copy.deepcopy(self.artifacts[reference])
        guard = patch.object(issue, 'read_artifact', side_effect=read)
        self.reader = guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(runtime, '_rpc', side_effect=lambda *args: copy.deepcopy(self.current))
        self.rpc = guard.start()
        self.addCleanup(guard.stop)
        self.envelope = {'protocol': 'action-v1', 'phase': 'execute', 'context': self.context,
            'runtime_owner': copy.deepcopy(self.current['runtime_owner']),
            'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'f' * 64},
            'input': {'operation': 'alternatives_next', 'payload': {'plan': 'plan-reference', 'task': 'task-original'}}}

    def original_owner(self):
        return issue.original_owner(self.root, self.ledger, self.plan, self.envelope)

    def test_closed_owner_and_current_identity_refuse_before_scratch(self):
        self.assertEqual(self.original_owner(), (self.owner, self.owner_ref))
        descriptor, query, deadline = self.rpc.call_args.args
        self.assertEqual(descriptor, self.envelope['task_state'])
        self.assertEqual(query, {'operation': 'get_current_run'})
        self.assertIsInstance(deadline, float)
        original = copy.deepcopy(self.current)
        variants = [('root_run_id', '0' * 32), ('native_plan_identity', '0' * 64),
            ('package', {**original['package'], 'digest': '0' * 64}),
            ('provenance', {**original['provenance'], 'source_digest': '0' * 64}),
            ('version', 2), ('original_action', {**original['original_action'], 'step_id': 'foreign'}),
            ('package', {**original['package'], 'name': 'foreign'}),
            ('provenance', {**original['provenance'], 'request_id': 'other'})]
        for key, value in variants:
            self.current = {**copy.deepcopy(original), key: value}
            with self.subTest(identity=key), self.assertRaises(ValueError):
                self.original_owner()
        self.current = original
        self.assertEqual(self.original_owner(), (self.owner, self.owner_ref))
        self.assertEqual(self.ledger.db.execute.call_args_list,
                         [call('SELECT * FROM operations WHERE id=?', (self.owner_id,))] * 10)

    def test_missing_uncertain_or_substituted_retained_owner_never_queries_current_runtime(self):
        for row in (None, {**self.owner_row, 'kind': 'foreign'}, {**self.owner_row, 'state': 'uncertain'},
                    {**self.owner_row, 'input': 'foreign'}):
            self.rows[self.owner_id] = row
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.original_owner()
        self.rpc.assert_not_called()
        self.rows[self.owner_id] = self.owner_row
        for key in ('plan', 'repository', 'request', 'logical_run', 'occurrence', 'execution_fingerprint'):
            self.artifacts[self.owner_ref] = {**self.owner, key: 'foreign'}
            with self.subTest(field=key), self.assertRaises(ValueError):
                self.original_owner()
        self.rpc.assert_not_called()
        self.artifacts[self.owner_ref] = self.owner
        self.assertEqual(self.original_owner(), (self.owner, self.owner_ref))

    def test_closed_issue_route_rejects_pr_operations_before_validation_or_state(self):
        stop = BaseException('admitted issue operation reached plan validator')
        with patch.object(issue, 'validate_plan', side_effect=stop) as validator:
            for operation in ('claim', 'native_accept', 'completion', 'ci', 'decisions_status', 'publication_execute', 'continue'):
                envelope = {**self.envelope, 'input': {**self.envelope['input'], 'operation': operation}}
                with self.subTest(operation=operation), self.assertRaisesRegex(ValueError, 'closed issue'):
                    issue.handle(self.root, self.plan, envelope['input']['payload'], envelope)
            validator.assert_not_called()
            with self.assertRaises(BaseException) as reached:
                issue.handle(self.root, self.plan, self.envelope['input']['payload'], self.envelope)
            self.assertIs(reached.exception, stop)
            validator.assert_called_once_with(self.root, self.plan, 'e' * 64)
        self.ledger.db.execute.assert_not_called()
        self.rpc.assert_not_called()

    def retained_values(self):
        request = {'plan': self.plan['fingerprint'], 'owner': self.owner_ref, 'inputs': {'task': 'task-original'}}
        fingerprint = digest([request['plan'], request['owner'], request['inputs']])
        result = {'output': {'invoke': True}, 'evidence': {'operation': 'operation-original', 'input': fingerprint}}
        self.artifacts['request-reference'] = request
        self.artifacts['operation-reference'] = {'operation': 'operation-original', 'input': fingerprint,
            'request': 'request-reference', 'result': result}
        return {'id': 'operation-original', 'kind': 'alternatives_status', 'state': 'complete',
                'input': fingerprint, 'result': 'operation-reference'}, fingerprint

    def test_retained_result_requires_exact_operation_input_request_and_evidence(self):
        row, fingerprint = self.retained_values()
        expected = copy.deepcopy(self.artifacts['operation-reference']['result'])
        expected['evidence']['artifact'] = 'operation-reference'
        self.assertEqual(issue._retained(self.root, row, row['id'], fingerprint), expected)
        original = copy.deepcopy(self.artifacts['operation-reference'])
        for field in ('operation', 'input'):
            self.artifacts['operation-reference'] = {**copy.deepcopy(original), field: 'foreign'}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'artifact association'):
                issue._retained(self.root, row, row['id'], fingerprint)
        self.artifacts['operation-reference'] = copy.deepcopy(original)
        self.artifacts['operation-reference']['result']['evidence']['input'] = 'foreign'
        with self.assertRaisesRegex(ValueError, 'artifact association'):
            issue._retained(self.root, row, row['id'], fingerprint)
        self.artifacts['operation-reference'] = copy.deepcopy(original)
        self.artifacts['request-reference']['owner'] = 'foreign'
        with self.assertRaisesRegex(ValueError, 'artifact association'):
            issue._retained(self.root, row, row['id'], fingerprint)
        self.ledger.db.execute.assert_not_called()

    def closure_values(self):
        value = {'version': 1, 'kind': 'issue-alternatives-terminal-v1', 'complete': True,
            'plan': self.plan['fingerprint'], 'owner': self.owner_ref, 'key': digest(self.owner),
            'persisted': False, 'ready': False, 'clean_review': False, 'publication': False,
            'source': 'source-reference', 'record': 'record-reference', 'operations': ['operation-reference'],
            'attempts': ['attempt-reference']}
        self.artifacts.update({'terminal-reference': value,
            'source-reference': {'plan': self.plan, 'owner': self.owner, 'snapshot': self.plan['snapshot']},
            'record-reference': {'meta': [], 'requests': [], 'reservations': [], 'grants': [], 'answers': []},
            'operation-reference': {'request': 'request-reference'},
            'request-reference': {'plan': self.plan['fingerprint'], 'owner': self.owner_ref},
            'attempt-reference': {'state': 'complete', 'result': {'accepted': True}}})
        return value

    def test_terminal_closure_preserves_original_plan_owner_and_nonpublication_flags(self):
        value = self.closure_values()
        self.assertEqual(issue._closure(self.root, self.plan, self.owner, self.owner_ref, 'terminal-reference'), value)
        for field, foreign in (('kind', 'foreign'), ('complete', False), ('plan', 'foreign'), ('owner', 'foreign'),
                               ('key', 'foreign'), ('persisted', True), ('ready', True),
                               ('clean_review', True), ('publication', True)):
            self.artifacts['terminal-reference'] = {**value, field: foreign}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'terminal association'):
                issue._closure(self.root, self.plan, self.owner, self.owner_ref, 'terminal-reference')
        self.ledger.db.execute.assert_not_called()

    def test_terminal_closure_requires_original_native_requests_results_and_record_rows(self):
        for injury in ('owner', 'plan', 'result', 'record-fields', 'record-references', 'record-row'):
            self.closure_values()
            if injury in ('owner', 'plan'):
                self.artifacts['request-reference'][injury] = 'foreign'
            elif injury == 'result':
                self.artifacts['attempt-reference']['result'] = None
            elif injury == 'record-fields':
                self.artifacts['record-reference'].pop('meta')
            elif injury == 'record-references':
                self.artifacts['record-reference']['meta'] = 'foreign'
            else:
                self.artifacts['record-reference']['meta'] = ['row-reference']
                self.artifacts['row-reference'] = []
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                issue._closure(self.root, self.plan, self.owner, self.owner_ref, 'terminal-reference')
        value = self.closure_values()
        self.assertEqual(issue._closure(self.root, self.plan, self.owner, self.owner_ref, 'terminal-reference'), value)
