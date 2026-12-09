"""Public CI verifier decisions with literal evidence and narrow read ports."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix
from cf_workflows import admission, dk_ci
from prfix.core import digest
from tests import public_entry_ci_fixture as fixture
from tests.ci_grant_witness import WitnessBoundary
from tests.public_entry_ci_component import EMPTY_TABLES, verify_engine_records, verify_helper_state, verify_result
from tests.test_public_entry_ci_runtime_runtime import scripted_result

OPERATIONS = ['snapshot_request', 'prepare', 'alignment_gate', 'alignment', 'ci', 'publication_list', 'coverage', 'completion']
LITERAL = {'request': {'pr': 'https://github.com/fixture/one-leaf/pull/17', 'instructions': 'Observe original CI.', 'authorizations': {}},
           'limits': {'review_cycles': 5}, 'default_ci': {'timeout_seconds': 1800},
           'configuration_for_exception': {'scopes': [{'options': {'ci': {'classifications': [], 'exceptions': []}}}]}}


def helper_values():
    logical = admission.resolve_request(LITERAL['request'])['logical_run']
    plan = {'logical_run': logical, 'instructions': LITERAL['request']['instructions'], 'authorizations': {},
            'tasks': [], 'options': {'permissions': {}, 'ci': copy.deepcopy(LITERAL['default_ci'])},
            'limits': copy.deepcopy(LITERAL['limits']), 'mode': 'fix', 'stages': [{'kind': 'ci', 'phase': 'tasks'}],
            'pr': {'url': LITERAL['request']['pr']}, 'execution_fingerprint': 'f' * 64, 'fingerprint': 'e' * 64}
    plan_raw = fixture.canonical(plan)
    plan_ref = 'artifacts/' + fixture.digest(plan_raw) + '.json'
    artifacts, preparations, actions, completed, ci_results = {plan_ref: plan_raw}, {}, [], [], []
    for index, operation in enumerate(OPERATIONS):
        key = 'original-' + str(index)
        context = {'operation_key': key, 'execution_fingerprint': plan['execution_fingerprint']}
        payload = {'plan': plan_ref} if index > 1 else {'original': operation}
        if index < 2:
            proof = {'preparation': digest([operation, key]),
                     'input': digest([operation, payload, plan['execution_fingerprint']])}
            output = {'plan': plan_ref} if operation == 'prepare' else {'snapshot': 'original-snapshot'}
        else:
            proof = {'operation': digest([logical, operation, key]), 'input': digest([plan['fingerprint'], payload])}
            output = {}
            if operation == 'ci':
                output = {'head': 'a22d2a7aa9bf18290c4acb61f601eee6c950c355', 'repair': False, 'pending': False,
                    'extended': False, 'deadline': 17, 'original_deadline': 17, 'operation': proof['operation'],
                    'ready': True, 'failed': False, 'outcome': 'success', 'classifications': [],
                    'checks': [{'run_id': 701, 'job_id': 801, 'attempt': 1, 'conclusion': 'success'}]}
                ci_results.append(output)
            elif operation == 'publication_list': output = {'items': []}
            elif operation == 'completion': output = {'complete': True, 'ready': False}
        result = {'output': output, 'evidence': proof}
        retained = {'result': copy.deepcopy(result), 'input': proof['input']}
        raw = fixture.canonical(retained)
        reference = 'artifacts/' + fixture.digest(raw) + '.json'
        artifacts[reference] = raw
        if index < 2:
            preparations[proof['preparation'] + '.json'] = {'input': proof['input'], 'artifact': reference}
        else:
            proof['artifact'] = reference
            completed.append({'id': proof['operation'], 'kind': operation, 'input': proof['input'],
                              'result': reference, 'state': 'complete'})
        actions.append({'input': {'operation': operation, 'payload': payload}, 'context': context,
                        'state': 'completed', 'result': result})
    ledger = {table: [] for table in EMPTY_TABLES}
    ledger.update(groups=[{'id': logical, 'pr': plan['pr']['url']}], operations=completed,
                  ci_observations=[{'operation': row['operation'], 'result': json.dumps(row)} for row in ci_results],
                  deadlines=[{'name': 'ci:original'}])
    registry = {'schema_version': 0, 'source': 'registry/ci-tests.sqlite', 'reads': [],
                'counts': {'observations': 0, 'reads': 0}, 'observations': []}
    return {'plan': plan, 'ledger': ledger, 'registry': registry, 'actions': actions,
            'artifacts': artifacts, 'preparations': preparations}


class ReachedAdmission(BaseException):
    pass


class PublicCIRuntimeRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen',
                       'subprocess.run', 'sqlite3.connect', 'socket.socket'):
            guard = patch(target, side_effect=AssertionError('public CI rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_grants_permissions_custom_tasks_and_entry_options_refuse(self):
        request = copy.deepcopy(LITERAL['request'])
        changes = [{'invocation': {'tasks': []}}, {'invocation': {'permissions': {'merge': True}}},
            {'invocation': {'skills': ['read-feedback']}}, {'options': {'arbitrary': 1}},
            {'request': {**request, 'authorizations': {'merge': {'request_id': 'forbidden', 'instruction': 'Do not merge', 'source': 'fixture'}}}}]
        args = {'request': request, 'deployment': {}, 'configuration': None,
                'repository': Path('/unit/workspace'), 'transport': Mock(spec=[])}
        with patch.object(dk_ci.dk_pr_fix, 'preflight', side_effect=ReachedAdmission) as port:
            for change in changes:
                with self.subTest(change=change):
                    self.assertEqual(dk_ci.preflight(**{**args, **change})['preflight'], 'rejected')
            port.assert_not_called()
            with self.assertRaises(ReachedAdmission):
                dk_ci.preflight(**args)
            port.assert_called_once()

    def verify_helper(self, value):
        with patch.object(fixture, 'contract', return_value={'inputs': LITERAL}), \
                patch.object(fixture, 'transcript', return_value={'operations': OPERATIONS, 'cycle_count': 1}):
            verify_helper_state(self, 'success', value['plan'], value['ledger'], value['registry'],
                                value['actions'], value['artifacts'], value['preparations'])

    def test_shared_actual_engine_associations_refuse_foreign_attempt_run_and_native_ports(self):
        proof = {'actions': helper_values()['actions']}
        # Explicit SCRIPTED engine read dictionaries wrap genuine helper output;
        # these are never inserted as accepted engine/native SQLite records.
        root = {'id':'a'*32, 'workflow_ref':fixture.WORKFLOW}
        attempts, actions = [], []
        for i, actual in enumerate(proof['actions']):
            attempt = {'id':'SCRIPTED-attempt-' + str(i), 'run_id':root['id'], 'job_id':'helper',
                'step_id':'execute', 'iteration':i, 'number':1, 'started_at':str(i).zfill(3)}
            context = {**actual['context'], **{k:attempt[k] for k in ('run_id','job_id','step_id','iteration')},
                'attempt_id':attempt['id'], 'attempt':1}
            attempts.append(attempt); actions.append({**actual, 'attempt':attempt, 'context':context})
        encode = lambda rows:[{'record':fixture.canonical(r)} for r in rows]
        engine = {'runs':encode([root]), 'attempts':encode(attempts), 'action_attempts':encode(actions),
            'workers':[], 'messages':[]}
        self.assertEqual(len(verify_engine_records(self, engine)), 8)
        for injury in ('attempt','run','worker','native','duplicate'):
            changed = copy.deepcopy(engine)
            if injury == 'attempt':
                action_record = json.loads(changed['action_attempts'][0]['record'])
                action_record['context']['attempt_id'] = 'foreign'
                changed['action_attempts'][0]['record'] = fixture.canonical(action_record)
            if injury == 'run': changed['runs'] = []
            if injury == 'worker': changed['workers'] = [{'record':b'{}'}]
            if injury == 'native':
                attempt = {**attempts[0], 'agent_task':{'input':{}}}; changed['attempts'][0]['record'] = fixture.canonical(attempt)
            if injury == 'duplicate': changed['action_attempts'].append(changed['action_attempts'][0])
            with self.subTest(injury=injury), self.assertRaises((AssertionError,KeyError)):
                verify_engine_records(self, changed)

    def test_shared_helper_joins_reject_foreign_keys_head_registry_grants_and_missing_cycles(self):
        value = helper_values()
        self.verify_helper(value)
        for injury in ('key','head','grant','worker','registry','missing','artifact'):
            changed = copy.deepcopy(value)
            if injury == 'key': changed['actions'][3]['context']['operation_key'] = 'foreign'
            if injury == 'head': changed['actions'][4]['result']['output']['head'] = 'b'*40
            if injury == 'grant': changed['plan']['authorizations'] = {'merge':{}}
            if injury == 'worker': changed['ledger']['claims'] = [{'id':'foreign-worker-claim'}]
            if injury == 'registry': changed['registry']['counts']['observations'] = 1
            if injury == 'missing': changed['actions'].pop(3)
            if injury == 'artifact': changed['artifacts'][next(iter(changed['artifacts']))] += b' '
            with self.subTest(injury=injury), self.assertRaises((AssertionError,KeyError)):
                self.verify_helper(changed)
        # A genuine recursively retained plan is not a direct action-result artifact.
        # Its bytes must still be checked, independently of content-hash ordering.
        reference = next(a['result']['output']['plan'] for a in value['actions']
                         if a['input']['operation'] == 'prepare')
        changed = copy.deepcopy(value['artifacts']); changed[reference] += b' '
        with self.assertRaises(AssertionError):
            self.verify_helper({**value, 'artifacts': changed})

    def test_actual_result_consumer_distinguishes_readiness_attention_and_terminal_failure(self):
        for name, attention in (('success',False),('configured-exception',False),('failure',True),('failure',False)):
            value = scripted_result(name, attention=attention)
            verify_result(self, name, value, 'a'*32, 'SCRIPTED-plan')
            for injury in ('root','readability','outputs','terminal','type'):
                changed = copy.deepcopy(value)
                if injury == 'root': changed['workflow_result']['workflow']['run_id'] = 'b'*32
                if injury == 'readability': changed['workflow_result']['ready'] = name == 'failure'
                if injury == 'outputs': changed['workflow_result'].setdefault('outputs', {})['foreign'] = True
                if injury == 'terminal': changed['workflow_result']['terminal'] = not value['workflow_result']['terminal']
                if injury == 'type':
                    if name == 'failure': changed['complete'] = False
                    else: changed['complete'] = 1
                with self.subTest(name=name,attention=attention,injury=injury), self.assertRaises(AssertionError):
                    verify_result(self, name, changed, 'a'*32, 'SCRIPTED-plan')


    def test_witness_permutations_validate_exact_literal_record_sequence(self):
        component = object.__new__(WitnessBoundary)
        expected = [('api', '--hostname', 'github.com', '--method', 'GET', 'user'),
                    ('api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17')]
        component.reservation = {'case': 'ci-success-v1', 'descriptor_sha256': 'd' * 64, 'expected': expected}
        rows = [{'accepted': True, 'case': 'ci-success-v1', 'descriptor_sha256': 'd' * 64,
                 'argv_sha256': fixture.digest(admission.canonical(list(argv))), 'category': 'api', 'method': 'GET',
                 'route_sha256': fixture.digest(argv[5].encode())} for argv in expected]
        original = b''.join(admission.canonical(row) + b'\n' for row in rows)
        record = {'status': 'captured', 'complete': True, 'path': '/unit/witness.jsonl', 'sha256': fixture.digest(original)}
        def verdict(raw, saved=None):
            def read(path):
                self.assertEqual(path, Path('/unit/witness.jsonl'))
                return raw
            with patch.object(Path, 'read_bytes', read):
                return component.verdict({**record, 'sha256': fixture.digest(raw)} if saved is None else saved)
        self.assertEqual(verdict(original), original)
        altered = copy.deepcopy(rows[0]); altered['accepted'] = False
        foreign = copy.deepcopy(rows[0]); foreign['case'] = 'ci-failure-v1'
        for raw in (admission.canonical(rows[0]) + b'\n', original + admission.canonical(rows[0]) + b'\n',
                    admission.canonical(altered) + b'\n' + admission.canonical(rows[1]) + b'\n',
                    admission.canonical(foreign) + b'\n' + admission.canonical(rows[1]) + b'\n',
                    admission.canonical(rows[1]) + b'\n' + admission.canonical(rows[0]) + b'\n'):
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError):
                verdict(raw)
        with self.assertRaisesRegex(ValueError, 'framing'):
            verdict(original[:-1], record)
