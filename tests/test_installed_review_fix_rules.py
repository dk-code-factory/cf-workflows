"""Pending question, index schema and captured scope rules over memory ports."""
import copy
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission, installed_semantics as installed, semantic
from cf_workflows.validator_binding import BindingError


class GateReaderRules(unittest.TestCase):
    def setUp(self):
        self.parent = Path('/unit/semantic'); self.calls = []
        self.slots = [{'application_request': 'application', 'attempted': True, 'run_id': 'run-' + str(number),
            'session': {'correlation_key': 'question-' + str(number), 'purpose': 'clarification',
                'intent': {'inputs': {'prompt': 'Question.', 'evidence_id': 'evidence-' + str(number),
                    'payload': {'request_id': 'application', 'assessment': {}}}}}} for number in (1, 2)]
        self.earlier = {'gate_id': 'original-gate', 'evidence_id': 'evidence-1', 'status': 'answered',
            'answer': {'answer_id': 'answer-1', 'value': {'action': 'reject'}}}
        def index(): self.calls.append('index'); return self.parent, self.parent / 'sessions.sqlite3'
        def load(path): self.assertEqual(path, self.parent / 'sessions.sqlite3'); return {'slots': copy.deepcopy(self.slots)}
        def read(slot):
            self.calls.append(slot['run_id'])
            if slot['run_id'] == 'run-1': return [copy.deepcopy(self.earlier)], []
            raise semantic.SessionPending('waiting', {'phase': 'question', 'run_id': 'run-2'})
        self.port = SimpleNamespace(inspect_only=False, _index=index, _load_index=load, _read_slot=read)
        @contextmanager
        def lock(path): self.assertEqual(path, self.parent / 'index.lock'); yield
        port = patch.object(installed.derived_package, 'lock', side_effect=lock); port.start(); self.addCleanup(port.stop)

    def test_gate_reader_preserves_verified_earlier_records_when_later_question_is_pending(self):
        with self.assertRaises(semantic.SessionPending) as raised: installed.SemanticTransport.input_gates(self.port, 'application')
        self.assertEqual(raised.exception.evidence['gates'], [self.earlier])
        self.assertEqual(raised.exception.evidence['question'], self.slots[1]['session']['intent']['inputs'])
        self.assertEqual(self.calls, ['index', 'run-1', 'run-2'])

    def test_inspect_foreign_and_unattempted_slots_never_read_a_subordinate(self):
        self.port.inspect_only = True
        self.assertEqual(installed.SemanticTransport.input_gates(self.port, 'application'), []); self.assertEqual(self.calls, [])
        self.port.inspect_only = False
        self.slots = [self.slots[0], {**self.slots[1], 'attempted': False},
            {**self.slots[1], 'application_request': 'foreign'},
            {**self.slots[1], 'session': {**self.slots[1]['session'], 'purpose': 'validation'}}]
        self.assertEqual(installed.SemanticTransport.input_gates(self.port, 'application'), [self.earlier])
        self.assertEqual(self.calls, ['index', 'run-1'])
        self.assertEqual(self.port._answered_gates, {('original-gate', 'answer-1'): {'gate_id': 'original-gate',
            'evidence_id': 'evidence-1', 'answer_id': 'answer-1', 'value': {'action': 'reject'}}})


class IndexSchemaRules(unittest.TestCase):
    def setUp(self):
        self.tables = {
            'request_scope': 'CREATE TABLE request_scope (singleton INTEGER PRIMARY KEY CHECK(singleton=1), content TEXT NOT NULL)',
            'session_slots': 'CREATE TABLE session_slots (sequence INTEGER PRIMARY KEY, correlation TEXT UNIQUE NOT NULL, content TEXT NOT NULL)'}
        self.objects = [('table', name, sql) for name, sql in self.tables.items()] + [('index', 'sqlite_autoindex_session_slots_1', None)]
        self.rows = {'PRAGMA user_version': [(1,)],
            'PRAGMA table_info(request_scope)': [(0, 'singleton', 'INTEGER', 0, None, 1), (1, 'content', 'TEXT', 1, None, 0)],
            'PRAGMA table_info(session_slots)': [(0, 'sequence', 'INTEGER', 0, None, 1), (1, 'correlation', 'TEXT', 1, None, 0), (2, 'content', 'TEXT', 1, None, 0)],
            'PRAGMA index_list(request_scope)': [], 'PRAGMA index_list(session_slots)': [(0, 'sqlite_autoindex_session_slots_1', 1, 'u', 0)],
            'PRAGMA index_info(sqlite_autoindex_session_slots_1)': [(0, 1, 'correlation')]}
        def execute(sql):
            if sql == 'SELECT type, name, sql FROM sqlite_master': rows = self.objects
            else: rows = self.rows[sql]
            return SimpleNamespace(fetchone=lambda: copy.deepcopy(rows[0]), fetchall=lambda: copy.deepcopy(rows))
        self.database = SimpleNamespace(execute=execute)

    def validate(self): return installed.SemanticTransport._validate_index_schema(self.database)

    def test_declared_types_and_constraints_are_required_independently_of_row_values(self):
        self.validate(); original = copy.deepcopy(self.objects)
        for mutate in (lambda sql: sql.replace('INTEGER', 'TEXT', 1), lambda sql: sql.replace(' PRIMARY KEY', ''),
                lambda sql: sql.replace(' CHECK(singleton=1)', ''), lambda sql: sql.replace(' NOT NULL', ''), lambda sql: sql.replace(' UNIQUE', '')):
            self.objects = [(kind, name, mutate(sql) if sql else sql) for kind, name, sql in original]
            with self.subTest(objects=self.objects), self.assertRaises(BindingError): self.validate()

    def test_version_objects_columns_and_exact_unique_correlation_index_are_closed(self):
        self.validate(); original = copy.deepcopy(self.rows)
        for sql, value in (('PRAGMA user_version', [(2,)]), ('PRAGMA table_info(request_scope)', []),
                ('PRAGMA index_list(request_scope)', [(0, 'foreign', 1, 'u', 0)]), ('PRAGMA index_list(session_slots)', []),
                ('PRAGMA index_list(session_slots)', [(0, 'sqlite_autoindex_session_slots_1', 0, 'c', 0)]),
                ('PRAGMA index_info(sqlite_autoindex_session_slots_1)', [(0, 2, 'content')])):
            self.rows = {**original, sql: value}
            with self.subTest(sql=sql), self.assertRaises(BindingError): self.validate()
        self.rows = original; self.objects.append(('trigger', 'foreign', 'CREATE TRIGGER foreign'))
        with self.assertRaisesRegex(BindingError, 'schema differs'): self.validate()

    def test_scope_requires_one_exact_original_record(self):
        scope = {'version': 1, 'skill': 'dk-config', 'request_id': 'outer-1', 'workspace': '/unit/repo',
            'original_root': '/unit/install', 'original_digest': '1' * 64, 'host_digest': '2' * 64, 'request_digest': '3' * 64}
        port = SimpleNamespace(context={'scope': scope}); count = 1; value = (admission.canonical(scope).decode(),)
        def execute(sql):
            if sql == 'SELECT count(*) FROM request_scope': return SimpleNamespace(fetchone=lambda: (count,))
            self.assertEqual(sql, 'SELECT content FROM request_scope WHERE singleton=1'); return SimpleNamespace(fetchone=lambda: value)
        database = SimpleNamespace(execute=execute)
        installed.SemanticTransport._check_index_scope(port, database)
        for count in (0, 2):
            with self.subTest(count=count), self.assertRaises(BindingError): installed.SemanticTransport._check_index_scope(port, database)
        count = 1
        for value in (None, (admission.canonical({**scope, 'request_digest': 'f' * 64}).decode(),)):
            with self.subTest(value=value), self.assertRaises(BindingError): installed.SemanticTransport._check_index_scope(port, database)


class PendingQuestionRules(unittest.TestCase):
    def setUp(self):
        path = 'invocation.prompts[0]'
        self.admitted = {'snapshot': {'admission_input_digest': 'a' * 64,
                'resources': {'configured': {}, 'guidance': {'files': {}}}, 'prompts': [{'path': path, 'resource': None}], 'preferences': []},
            'admission_input': {'request': {'authorizations': {}}, 'requirements': [], 'prohibitions': [],
                'custom': {'skills': {}, 'adapters': {}, 'prompts': [{'path': path}], 'instructions': []}},
            'admission': {'evidence_refs': []}, 'preflight': 'admitted'}
        self.proposal = {'invocation': {'prompts': [{'id': 'local', 'slot': 'additional', 'text': 'Revised.'}]}}
        self.verdict = {'verdict': 'needs_clarification', 'summary': 'Clarify the limit.', 'conflicts': [],
            'uncertainties': [{'id': 'u1', 'paths': [path + '.text'], 'question': 'Which limit?'}], 'resolved': []}
        self.validator = {'role': admission.VALIDATOR_ROLE, 'definition_sha256': admission.BOOTSTRAP_SHA256,
            'agent': 'validator', 'session_id': 'original-session', 'result_ref': 'original-result', 'claim': 'original-claim'}
        self.question = {'prompt': 'Clarify.', 'evidence_id': semantic.evidence_id(self.admitted),
            'payload': {'request_id': 'application', 'assessment': {'verdict': self.verdict, 'validator': self.validator}}}
        self.answers = [{'gate_id': 'gate-1', 'answer_id': 'answer-1', 'value': {'action': 'replace', 'path': path + '.text', 'text': 'Revised.'}}]

    def pending(self, question):
        failure = semantic.SessionPending('waiting', {'phase': 'question', 'gates': [], 'question': question})
        return semantic.pending_question(self.admitted, self.proposal, 'application', self.answers, failure, None)

    def test_known_pending_question_preserves_revised_proposal_answers_and_native_evidence(self):
        result = self.pending(self.question)
        self.assertEqual((result['preflight'], result['semantic']), ('waiting', 'needs_clarification'))
        self.assertEqual(result['proposal'], self.proposal); self.assertEqual(result['clarifications'], self.answers)
        self.assertEqual(result['assessment']['validator'], self.validator); self.assertEqual(result['assessment']['uncertainties'], self.verdict['uncertainties'])
        self.assertEqual(result['admission']['evidence_refs'], ['native:original-result']); self.assertNotIn('gate', result)

    def test_foreign_pending_question_cannot_replace_original_proposal_or_validator(self):
        self.pending(self.question)
        for mutate in (lambda value: value.update(evidence_id='foreign'), lambda value: value['payload'].update(request_id='foreign'),
                lambda value: value.update(extra=True), lambda value: value['payload']['assessment']['validator'].update(role='foreign'),
                lambda value: value['payload']['assessment'].update(verdict={'verdict': 'accepted', 'summary': 'Accepted.', 'conflicts': [], 'uncertainties': [], 'resolved': []})):
            question = copy.deepcopy(self.question); mutate(question); result = self.pending(question)
            with self.subTest(question=question):
                self.assertEqual((result['preflight'], result['semantic']), ('blocked', 'blocked'))
                self.assertEqual(result['error']['path'], 'pending_question'); self.assertIsNone(result['assessment']['validator'])
