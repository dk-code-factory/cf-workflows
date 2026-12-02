"""Regression proofs for immutable enclosing requests and pending evidence."""
import copy
import os
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_admission import Fixture
from test_installed_dispatch import ClosedEngine
from test_installed_semantics import EnginePort
from test_semantic import Engine, Transport, UNCERTAIN, verdict
from test_scoped_admission import report
from cf_workflows import admission, dk_pr_fix, installed_dispatch, semantic
from cf_workflows.installed_semantics import INDEX_SCHEMA, SemanticTransport
from cf_workflows.validator_binding import BindingError


class PendingReports(Fixture):
    def arguments(self):
        return dict(request=self.request, configuration=None,
                    invocation={'prompts': [{'id': 'local', 'slot': 'additional', 'text': 'Initial.'}]},
                    deployment=self.deployment, roles=self.roles, roots=self.roots)

    def question(self, request):
        return {'prompt': request['prompt'], 'evidence_id': request['evidence_id'],
                'payload': {'request_id': request['request_id'], 'assessment': request['payload']}}

    def test_known_clarification_survives_queued_gate_and_initial_reentry(self):
        engine = Engine()
        transport = Transport(engine, [verdict('needs_clarification', uncertainties=UNCERTAIN)])
        captured = []
        def queued(request):
            captured.append(copy.deepcopy(request))
            raise semantic.SessionPending('waiting', {'phase': 'question', 'run_id': 'original-question'})
        transport.configured['open_input_gate'] = queued
        first = semantic.admit(**self.arguments(), transport=transport)
        self.assertEqual((first['preflight'], first['semantic']), ('waiting', 'needs_clarification'))
        self.assertEqual(first['assessment']['uncertainties'], UNCERTAIN)
        self.assertEqual(first['proposal']['invocation'], self.arguments()['invocation'])
        self.assertNotIn('gate', first)
        original = first['assessment']['validator']
        self.assertIn('native:' + original['result_ref'], first['admission']['evidence_refs'])
        reentry = Transport(engine)
        def read(_request_id):
            raise semantic.SessionPending('waiting', {'phase': 'question', 'gates': [],
                'question': self.question(captured[0])})
        reentry.configured['input_gates'] = read
        second = semantic.admit(**self.arguments(), transport=reentry)
        self.assertEqual(second['assessment'], first['assessment'])
        self.assertEqual(second['proposal'], first['proposal'])
        self.assertEqual(second['admission']['evidence_refs'], first['admission']['evidence_refs'])
        self.assertEqual(reentry.calls['validator_session'], 0)
        self.assertEqual(reentry.calls['open_input_gate'], 0)
        foreign = self.question(captured[0])
        foreign['evidence_id'] = 'another-proposal'
        reentry.configured['input_gates'] = lambda _request_id: (_ for _ in ()).throw(
            semantic.SessionPending('waiting', {'question': foreign, 'gates': []}))
        rejected = semantic.admit(**self.arguments(), transport=reentry)
        self.assertEqual((rejected['preflight'], rejected['semantic']), ('blocked', 'blocked'))
        self.assertEqual(rejected['error']['path'], 'pending_question')
        self.assertIsNone(rejected['assessment']['validator'])

    def test_later_pending_question_keeps_revised_proposal_answers_and_original_results(self):
        engine = Engine()
        first_transport = Transport(engine, [verdict('needs_clarification', uncertainties=UNCERTAIN)])
        first = semantic.admit(**self.arguments(), transport=first_transport)
        engine.answer(first['gate']['gate_id'], 'answer-1',
                      {'action': 'replace', 'path': 'invocation.prompts[0].text', 'text': 'Revised.'})
        second_transport = Transport(engine, [verdict('needs_clarification', uncertainties=UNCERTAIN)])
        captured = []
        def queued(request):
            captured.append(copy.deepcopy(request))
            raise semantic.SessionPending('waiting', {'phase': 'question', 'run_id': 'later-question'})
        second_transport.configured['open_input_gate'] = queued
        second = semantic.admit(**self.arguments(), transport=second_transport)
        self.assertEqual(second['proposal']['invocation']['prompts'][0]['text'], 'Revised.')
        self.assertEqual(second['clarifications'][0]['answer_id'], 'answer-1')
        self.assertEqual(second['assessment']['uncertainties'], UNCERTAIN)
        third_transport = Transport(engine)
        def read(_request_id):
            raise semantic.SessionPending('waiting', {'phase': 'question', 'gates': copy.deepcopy(engine.gates),
                'question': self.question(captured[0])})
        third_transport.configured['input_gates'] = read
        third = semantic.admit(**self.arguments(), transport=third_transport)
        for field in ('assessment', 'proposal', 'clarifications'):
            self.assertEqual(third[field], second[field], field)
        self.assertEqual((third['preflight'], third['semantic']), ('waiting', 'needs_clarification'))
        self.assertEqual(third_transport.calls['validator_session'], 0)
        self.assertEqual(third_transport.calls['open_input_gate'], 0)


class ScopedState(Fixture):
    def context(self, *, request_id='outer-1', subject='Pending.'):
        inputs = {'mode': 'explain', 'prompt': 'Explain.', 'input': {'schema_version': 1,
            'request': {'pr': self.request['pr'], 'instructions': 'Explain.'},
            'deployment': {**self.deployment, 'agents': {'reader': {'provider': admission.CLAUDE_PROVIDER,
                                                                   'sandbox': 'read-only'}}},
            'configuration': None, 'invocation': {'prompts': [{'id': 'local', 'slot': 'task', 'text': subject}]}}}
        return {'version': 1, 'skill': 'dk-config', 'request': {'inputs': inputs}, 'scope': {
            'version': 1, 'skill': 'dk-config', 'request_id': request_id, 'workspace': str(self.repo),
            'original_root': str(dk_pr_fix.INSTALL), 'original_digest': '1' * 64, 'host_digest': '2' * 64,
            'request_digest': admission.digest(inputs)}}

    def port(self, context, engine=None):
        return SemanticTransport(context, engine or EnginePort(), roots=self.roots,
            install=dk_pr_fix.INSTALL, read_asset=lambda name: admission.bootstrap_bytes())

    def test_public_default_cached_phase_and_envelope_shortcuts_cannot_replace_pending_originals(self):
        class LocalPort(SemanticTransport):
            def verify_installation(self):
                return dk_pr_fix.verify_installation(self.install)
            def _read_declared_asset(self, name):
                return admission.bootstrap_bytes() if name.startswith('bootstrap/') else admission.read_file(self.install, name, 'definition')
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(self.base / 'state')}), \
                patch('cf_workflows.installed_semantics.SemanticTransport', LocalPort), \
                patch('cf_workflows.installed_admission.SemanticTransport', LocalPort):
            for purpose in ('validation', 'clarification'):
                context = self.context(request_id='pending-' + purpose)
                port = self.port(context)
                session = {'intent': {'scope': context['scope'], 'inputs': {'exact': purpose}},
                           'correlation_key': 'original-' + purpose, 'purpose': purpose}
                # Retain the actual production index before an unacknowledged
                # start. The same missing receipt cannot authorize another start.
                port.engine.lost = True
                with self.assertRaises(semantic.SessionPending):
                    port._send(session, report(), 'application-' + purpose)
                self.assertEqual(port.engine.starts, 1)
                # Cover reservations from the prior implementation, which did
                # not have the new common outer-request record.
                (port.enclosing_root / 'outer-request.json').unlink()
                before = {p.relative_to(port.enclosing_root).as_posix(): p.read_bytes()
                          for p in port.enclosing_root.rglob('*') if p.is_file()}
                changes = []
                default = copy.deepcopy(context)
                default['request']['inputs']['input'].pop('invocation')
                changes.append(default)
                cached = copy.deepcopy(context)
                cached['request']['inputs']['input']['invocation']['prompts'][0]['text'] = 'Previously accepted.'
                changes.append(cached)
                inspected = copy.deepcopy(default)
                inspected['request']['inputs']['input']['phase'] = 'inspect'
                changes.append(inspected)
                versioned = copy.deepcopy(default)
                versioned['request']['inputs'] = {**versioned['request']['inputs']['input'],
                    'kind': 'cf-workflows-admission', 'phase': 'admit'}
                changes.append(versioned)
                for changed in changes:
                    changed['scope']['request_digest'] = admission.digest(changed['request']['inputs'])
                    result = installed_dispatch.dispatch(changed, ClosedEngine())
                    self.assertEqual(result['status'], 'blocked', result)
                    failure = result.get('error', result.get('admission', {}).get('error'))
                    self.assertIn('scope', failure['message'])
                    self.assertEqual(port.engine.starts, 1)
                    self.assertEqual({p.relative_to(port.enclosing_root).as_posix(): p.read_bytes()
                                      for p in port.enclosing_root.rglob('*') if p.is_file()}, before)
                port.engine.found = False
                with self.assertRaises(semantic.SessionPending):
                    port._send(session, report(), 'application-' + purpose)
                self.assertEqual(port.engine.starts, 1)

    def test_gate_reader_preserves_verified_earlier_records_when_later_question_is_pending(self):
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(self.base / 'state')}):
            port = self.port(self.context())
            slots = [
                {'application_request': 'application', 'attempted': True, 'run_id': 'run-' + str(number),
                 'session': {'correlation_key': 'question-' + str(number), 'purpose': 'clarification',
                             'intent': {'inputs': {'prompt': 'Question.', 'evidence_id': 'evidence-' + str(number),
                                                  'payload': {'request_id': 'application', 'assessment': {}}}}}}
                for number in (1, 2)]
            earlier = {'gate_id': 'original-gate', 'status': 'answered'}
            def read(slot):
                if slot['run_id'] == 'run-1':
                    return [earlier], []
                raise semantic.SessionPending('waiting', {'phase': 'question', 'run_id': 'run-2'})
            with patch.object(port, '_load_index', return_value={'slots': slots}), \
                    patch.object(port, '_read_slot', side_effect=read):
                with self.assertRaises(semantic.SessionPending) as raised:
                    port.input_gates('application')
            self.assertEqual(raised.exception.evidence['gates'], [earlier])
            self.assertEqual(raised.exception.evidence['question'], slots[1]['session']['intent']['inputs'])

    def test_prior_target_reservation_is_guarded_even_without_semantic_or_outer_record(self):
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(self.base / 'state')}):
            context = self.context()
            port = self.port(context)
            directory = port.enclosing_root / 'sessions'
            directory.mkdir(parents=True)
            target = directory / (port.request_key + '.json')
            target.write_bytes(admission.canonical({'schema_version': 1, 'kind': 'installed_session_request',
                'session': {'intent': {'scope': context['scope']}}, 'attempted': True}))
            original = target.read_bytes()
            changed = self.port({**context, 'scope': {**context['scope'], 'request_digest': 'f' * 64}})
            with self.assertRaisesRegex(BindingError, 'target reservation'):
                changed.check_enclosing_scope(reserve=True)
            self.assertEqual(target.read_bytes(), original)
            self.assertFalse((directory.parent / 'outer-request.json').exists())

    def test_foreign_schema_constraints_reject_before_mutation_even_when_current_rows_fit(self):
        mutations = [
            lambda sql: sql.replace('INTEGER', 'TEXT', 1),
            lambda sql: sql.replace(' PRIMARY KEY', ''),
            lambda sql: sql.replace(' CHECK(singleton=1)', ''),
            lambda sql: sql.replace(' NOT NULL', ''),
            lambda sql: sql.replace(' UNIQUE', ''),
        ]
        for number, mutate in enumerate(mutations):
            with self.subTest(number=number), patch.dict(os.environ, {'XDG_STATE_HOME': str(self.base / str(number))}):
                port = self.port(self.context())
                parent, path = port._index()
                scope_sql = mutate(INDEX_SCHEMA['request_scope'])
                slots_sql = mutate(INDEX_SCHEMA['session_slots'])
                with sqlite3.connect(path) as database:
                    database.execute(scope_sql)
                    database.execute(slots_sql)
                    database.execute('INSERT INTO request_scope VALUES (1, ?)', (admission.canonical(port.context['scope']).decode(),))
                    database.execute('PRAGMA user_version=1')
                original = path.read_bytes()
                with self.assertRaises(BindingError):
                    port._load_index(path)
                with self.assertRaises(BindingError):
                    port.check_enclosing_scope(reserve=True)
                self.assertEqual(path.read_bytes(), original)
                self.assertFalse((parent.parent / 'outer-request.json').exists())

    def test_scope_inspection_never_creates_sqlite_wal_or_shared_memory_files(self):
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(self.base / 'state')}):
            port = self.port(self.context())
            parent, path = port._index()
            port._load_index(path)
            with sqlite3.connect(path) as database:
                database.execute('PRAGMA journal_mode=WAL')
            before = {item.name: item.read_bytes() for item in parent.iterdir()}
            with self.assertRaisesRegex(BindingError, 'rollback-journal recovery'):
                port.check_enclosing_scope()
            self.assertEqual({item.name: item.read_bytes() for item in parent.iterdir()}, before)

    def test_exact_schema_reopens_original_records_without_rewriting_them(self):
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(self.base / 'state')}):
            port = self.port(self.context())
            parent, path = port._index()
            first = port._load_index(path)
            original = path.read_bytes()
            self.assertEqual(port._load_index(path), first)
            port.check_enclosing_scope()
            self.assertEqual(path.read_bytes(), original)
