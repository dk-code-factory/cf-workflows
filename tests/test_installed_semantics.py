"""Scoped semantic controls, immutable subsidiary reservations and shared ingress."""
import copy
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_admission import Fixture
from test_installed_dispatch import ClosedEngine, RejectedRequest
from test_scoped_admission import report
from test_semantic import Engine, Transport, UNCERTAIN, verdict
from cf_workflows import (acceptance, admission, dk_pr_fix, entries, installed_admission,
                          installed_dispatch, scoped_admission, semantic)
from cf_workflows.installed_semantics import DeferredLedger, SemanticTransport
from cf_workflows.validator_binding import BindingError


class EnginePort:
    def __init__(self):
        self.starts = 0
        self.lookups = 0
        self.lost = False
        self.found = True

    def inspect_plan(self, *, session):
        return {'bound': True, 'selection_binding': 'actual-configured-runner',
                'selected_role': 'reader', 'selected_runtime': scoped_admission.RUNTIME,
                'admitted': True, 'pending': False, 'identity': 'b' * 64}

    def start_session(self, *, session):
        self.starts += 1
        if self.lost:
            raise OSError('lost acknowledgement')
        return {'run_id': 'original-run'}

    def lookup_session(self, *, session):
        self.lookups += 1
        return {'found': self.found, 'retained': {'run_id': 'original-run'}}


class InstalledSemantics(Fixture):
    def port(self, *, skill='dk-config', engine=None, inspect=False):
        context = {'version': 1, 'skill': skill, 'scope': {'version': 1, 'skill': skill,
            'request_id': 'outer-1', 'workspace': str(self.repo), 'original_root': str(dk_pr_fix.INSTALL),
            'original_digest': '1' * 64, 'host_digest': '2' * 64, 'request_digest': '3' * 64}}
        return SemanticTransport(context, engine or EnginePort(), roots=self.roots,
            install=dk_pr_fix.INSTALL, retained_root=self.base / 'retained', inspect_only=inspect,
            read_asset=lambda name: admission.bootstrap_bytes())

    def arguments(self, invocation=None):
        return dict(request=self.request, configuration=None, invocation=invocation,
                    deployment=self.deployment, roles=self.roles, roots=self.roots)

    def test_local_rejection_and_actual_target_blocker_precede_every_query(self):
        port = self.port(skill='dk-pr-fix', engine=ClosedEngine())
        invalid = port.structural_admission(**self.arguments({'options': {'unknown': 1}}))
        self.assertEqual(invalid['preflight'], 'rejected')
        invocation = {'prompts': [{'id': 'custom', 'slot': 'task', 'text': 'Exact custom prompt.'}]}
        blocked = port.structural_admission(**self.arguments(invocation))
        self.assertEqual(blocked['error']['path'], 'target.procedure', blocked)
        projection = blocked['target_preparation']['declared_input_projection']
        self.assertEqual(projection['request_document']['instructions'], self.request['instructions'])
        self.assertEqual(projection['inputs']['prompts'][0]['text'], 'Exact custom prompt.')
        self.assertFalse((self.base / 'retained').exists())
        changed = port.structural_admission(**self.arguments({'options': {'turns': 9}}))
        self.assertNotEqual(blocked['target_preparation']['controls_digest'],
                            changed['target_preparation']['controls_digest'])
        prepared = admission.prepare(**self.arguments(invocation))['prepared']
        admitted = admission._finish(prepared, {'engine': 'fixture', 'bindings': {}, 'required': [], 'engine_required': []})
        self.assertEqual(dk_pr_fix.prepared_projection(prepared), dk_pr_fix.workflow_projection(admitted['snapshot']))

    def test_reusable_controls_exclude_outer_provenance_but_retain_model_and_grants(self):
        evidence = report()
        scope = {name: evidence[name] for name in scoped_admission.SCOPE_FIELDS}
        original = scoped_admission.binding(evidence, scope=scope)
        changed = copy.deepcopy(evidence)
        for name in (*scoped_admission.SCOPE_FIELDS, 'identity', 'config_sha256', 'sources_digest', 'inputs_digest'):
            changed[name] = 'f' * 64
        changed['occurrences'][0]['role_identity'] = 'e' * 64
        newer = scoped_admission.binding(changed)
        self.assertEqual(SemanticTransport.capability(original), SemanticTransport.capability(newer))
        changed['occurrences'][0]['effective_controls']['model'] = 'new-model'
        self.assertNotEqual(SemanticTransport.capability(original),
                            SemanticTransport.capability(scoped_admission.binding(changed)))
        changed['occurrences'][0]['effective_controls']['native_tools'] = ['Read']
        with self.assertRaises(admission.AdmissionError):
            scoped_admission.binding(changed)

    def test_reserve_reopen_uncertain_start_and_original_binding_guard(self):
        engine = EnginePort()
        engine.lost = True
        port = self.port(engine=engine)
        session = {'intent': {'inputs': {'assignment': 'exact'}}, 'correlation_key': 'claim-1', 'purpose': 'validation'}
        pure = report()
        with self.assertRaises(semantic.SessionPending):
            port._send(session, pure, 'application-1')
        self.assertEqual(engine.starts, 1)
        parent, path = port._index()
        with closing(sqlite3.connect(path)) as database:
            self.assertEqual(database.execute('PRAGMA user_version').fetchone()[0], 1)
        reopened = self.port(engine=engine)
        original, run = reopened._send(session, pure, 'application-1')
        self.assertEqual(run['run_id'], 'original-run')
        self.assertEqual(original['expected_pure_identity'], pure['identity'])
        self.assertEqual(engine.starts, 1)
        engine.found = False
        with self.assertRaises(semantic.SessionPending):
            reopened._send(session, pure, 'application-1')
        self.assertEqual(engine.starts, 1)
        with self.assertRaises(BindingError):
            reopened._send({**session, 'intent': {'inputs': {'assignment': 'changed'}}}, pure, 'application-1')
        with self.assertRaises(BindingError):
            reopened._send(session, pure, 'application-2')
        changed = copy.deepcopy(port.context)
        changed['scope']['request_digest'] = 'e' * 64
        reopened.context = changed
        with self.assertRaises(BindingError):
            reopened._load_index(path)

    def test_pure_send_creates_no_index_and_companion_links_are_rejected(self):
        port = self.port(engine=ClosedEngine(), inspect=True)
        with self.assertRaises(semantic.SessionPending) as raised:
            port._send({'correlation_key': 'one'}, {'identity': 'a' * 64}, 'application')
        self.assertEqual(raised.exception.status, 'inspected')
        self.assertFalse(port.retained_root.exists())
        parent = self.base / 'database'
        parent.mkdir()
        path = parent / 'sessions.sqlite3'
        Path(str(path) + '-journal').symlink_to(self.repo / 'AGENTS.md')
        with self.assertRaises(BindingError):
            port._load_index(path)
        self.assertFalse(path.exists())

    def test_semantic_index_closes_handles_and_rolls_back_failed_slot_update(self):
        port = self.port()
        _, path = port._index()
        connected, connect = [], sqlite3.connect
        def tracked(*args, **kwargs):
            database = connect(*args, **kwargs)
            connected.append(database)
            return database
        with patch('cf_workflows.installed_semantics.sqlite3.connect', side_effect=tracked):
            index = port._load_index(path)
            def slot(correlation):
                return {'session': {'correlation_key': correlation}, 'application_request': 'application',
                        'attempted': False, 'run_id': None}
            index['slots'] = [slot('original')]
            port._write_index(path, index)
            changed = copy.deepcopy(index)
            changed['slots'][0]['attempted'] = True
            # A duplicate correlation fails after the first row was updated.
            # The whole write must roll back before its handle closes.
            changed['slots'].append(slot('original'))
            with self.assertRaises(sqlite3.IntegrityError):
                port._write_index(path, changed)
            self.assertEqual(port._load_index(path), index)
            port.check_enclosing_scope()
            port.context['scope']['request_digest'] = 'e' * 64
            with self.assertRaises(BindingError):
                port.check_enclosing_scope()
            with self.assertRaises(BindingError):
                port._load_index(path)
        self.assertEqual(len(connected), 7)
        for database in connected:
            with self.assertRaisesRegex(sqlite3.ProgrammingError, 'closed database'):
                database.execute('SELECT 1')

    def test_deferred_acceptance_opens_only_after_structural_custom_admission(self):
        opened = []
        def opener():
            opened.append('opened')
            return acceptance.Ledger(self.base / 'acceptance.sqlite3')
        ledger = DeferredLedger(opener)
        self.addCleanup(ledger.close)
        transport = Transport(Engine(), [verdict('accepted')])
        plain = semantic.admit(**self.arguments(), transport=transport, ledger=ledger)
        self.assertEqual(plain['preflight'], 'admitted')
        self.assertEqual(opened, [])
        invalid = semantic.admit(**self.arguments({'options': {'unknown': True}}), transport=transport, ledger=ledger)
        self.assertEqual(invalid['preflight'], 'rejected')
        self.assertEqual(opened, [])
        arguments = self.arguments({'prompts': [{'id': 'custom', 'slot': 'task', 'text': 'Exact subject.'}]})
        accepted = semantic.admit(**arguments, transport=transport, ledger=ledger)
        self.assertEqual(accepted['preflight'], 'admitted')
        self.assertEqual(opened, ['opened'])
        reused = Transport(Engine())
        result = semantic.admit(**arguments, transport=reused, ledger=ledger)
        self.assertEqual(result['preflight'], 'admitted')
        self.assertEqual(reused.calls['validator_session'], 0)
        self.assertTrue(result['reuse']['reused'])
        self.assertEqual(set(result['reuse']['reused'].values()),
                         {accepted['assessment']['validator']['result_ref']})

    def test_validator_slot_changes_only_from_verified_answer_lifecycle(self):
        port = self.port()
        port._validator_binding = {'exact': True}
        task = {'provider': admission.CLAUDE_PROVIDER, 'claim': 'same-proposal', 'request_id': 'application',
                'clarifications': [{'gate_id': 'gate-1', 'evidence_id': 'evidence-1',
                                    'answer_id': 'answer-1', 'value': {'action': 'supplement', 'text': 'Clarified.'}}]}
        with patch('cf_workflows.installed_semantics.validator_binding.validate_inputs', return_value={}):
            with self.assertRaisesRegex(BindingError, 'original answered gate'):
                port.validator_session(task)
            keys = []
            def session(inputs, correlation, purpose):
                keys.append(correlation)
                return {'purpose': purpose}, {}
            with patch.object(port, '_semantic_session', side_effect=session), \
                    patch.object(port, '_inspect_semantic', return_value=({'identity': 'a' * 64}, port._validator_binding)), \
                    patch.object(port, '_send', side_effect=semantic.SessionPending('waiting', {})):
                for number in (1, 2):
                    answer = {**task['clarifications'][0], 'answer_id': 'answer-' + str(number)}
                    task['clarifications'] = [answer]
                    port._answered_gates = {(answer['gate_id'], answer['answer_id']): answer}
                    with self.assertRaises(semantic.SessionPending):
                        port.validator_session(task)
            self.assertNotEqual(*keys)

    def test_ready_validator_reference_survives_enclosing_status_finalization(self):
        engine = EnginePort()
        port = self.port(engine=engine)
        port._validator_binding = {'exact': True}
        pure = report()
        task = {'provider': admission.CLAUDE_PROVIDER, 'agent': 'reader', 'claim': 'proposal',
                'request_id': 'application', 'clarifications': []}
        status, reads = 'running', []
        policy = {'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
            'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
            'agent': 'worker-1', 'invocation_id': 'invocation-1', 'task_attempt_id': 'attempt-1',
            'session_fingerprint': 'f' * 64, 'formatting_tool': True}
        def result(*, session, run_id):
            value = {'version': 1, 'session': {'run_id': run_id, 'status': status},
                'plan_identity': session['expected_identity'], 'ready': True,
                'definition_sha256': pure['occurrences'][0]['definition_sha256'],
                'model': 'reader-model', 'agent': 'worker-1', 'task_attempt_id': 'attempt-1',
                'invocation_id': 'invocation-1', 'policy': copy.deepcopy(policy),
                'structured': {'verdict': 'accepted', 'summary': 'Retained assessment.',
                               'conflicts': [], 'uncertainties': [], 'resolved': []}}
            reads.append(copy.deepcopy(value))
            return value
        def session(inputs, correlation, purpose):
            return {'intent': {'inputs': inputs}, 'correlation_key': correlation, 'purpose': purpose}, {}
        with patch('cf_workflows.installed_semantics.validator_binding.validate_inputs', return_value={}), \
                patch.object(port, '_semantic_session', side_effect=session), \
                patch.object(port, '_inspect_semantic', return_value=(pure, port._validator_binding)), \
                patch.object(engine, 'session_result', side_effect=result, create=True):
            running = port.validator_session(task)
            status = 'succeeded'
            succeeded = port.validator_session(task)
        self.assertEqual(engine.starts, 1)
        self.assertEqual(engine.lookups, 1)
        self.assertEqual([item['session']['status'] for item in reads], ['running', 'succeeded'])
        self.assertEqual(succeeded, running)

    def test_acceptance_uses_one_canonical_ledger_and_rejects_unsafe_location_before_creation(self):
        port = self.port()
        ledger_path = self.base / 'suite-state' / 'cf-workflows' / 'configuration.sqlite3'
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(ledger_path.parent.parent)}):
            first = port.open_ledger()
            self.assertEqual(first.path, acceptance.locations()['ledger'])
            first.close()
            second = self.port(skill='dk-pr-review').open_ledger()
            self.assertEqual(second.path, ledger_path)
            second.close()
        unsafe = self.repo / 'absent-state'
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(unsafe)}), self.assertRaises(BindingError):
            port.open_ledger()
        self.assertFalse(unsafe.exists())

    def test_question_envelope_accepts_pending_boundary_without_authority(self):
        evidence = report()
        scope = {name: evidence[name] for name in scoped_admission.SCOPE_FIELDS}
        evidence.update(admitted=False, pending=True, occurrences=[], boundaries=[{
            'coordinate': 'workflows/assess-clarify.yml/jobs/clarify/steps/0', 'kind': 'external-input',
            'identity': 'e' * 64, 'status': 'pending_execution_admission'}])
        scoped_admission.question_binding(evidence, scope=scope, providers={'reader': admission.CLAUDE_PROVIDER})
        for field, value in (('bound', False), ('execution_authority', 'execution'), ('selected_runtime', 'codex')):
            candidate = {**evidence, field: value}
            with self.subTest(field=field), self.assertRaises(admission.AdmissionError):
                scoped_admission.question_binding(candidate, scope=scope, providers={'reader': admission.CLAUDE_PROVIDER})

    def test_each_revised_proposal_reenters_exact_structural_target_admission(self):
        gate_engine = Engine()
        invocation = {'prompts': [{'id': 'local', 'slot': 'additional', 'text': 'Initial.'}]}
        initial = Transport(gate_engine, [verdict('needs_clarification', uncertainties=UNCERTAIN)])
        seen = []
        def structural(**arguments):
            seen.append(copy.deepcopy(arguments['invocation']))
            return admission.admit(**arguments, transport=initial)
        arguments = self.arguments(invocation)
        first = semantic.admit(**arguments, transport=initial, structural_admission=structural)
        self.assertEqual(first['preflight'], 'waiting')
        gate_engine.answer(first['gate']['gate_id'], 'answer-1',
                           {'action': 'replace', 'path': 'invocation.prompts[0].text', 'text': 'Revised.'})
        second = Transport(gate_engine)
        def deny_revision(**arguments):
            seen.append(copy.deepcopy(arguments['invocation']))
            if arguments['invocation']['prompts'][0]['text'] == 'Revised.':
                return {'preflight': 'blocked', 'error': {'path': 'target.procedure', 'message': 'unsupported revision'}}
            return admission.admit(**arguments, transport=initial)
        result = semantic.admit(**arguments, transport=second, structural_admission=deny_revision)
        self.assertEqual(result['preflight'], 'blocked')
        self.assertEqual(seen[-1]['prompts'][0]['text'], 'Revised.')
        self.assertEqual(second.calls['validator_session'], 0)


class AdmissionProtocol(RejectedRequest):
    def envelope(self, name):
        context = self.context()
        payload = context['request']['inputs']['input']
        context['skill'] = context['scope']['skill'] = name
        context['request']['inputs'] = {**payload, 'kind': 'cf-workflows-admission', 'phase': 'inspect'}
        return context

    def test_all_public_routes_reject_unknown_fields_and_internal_authority_inputs(self):
        from cf_workflows import package
        self.assertEqual(set(installed_admission.PROCEDURES), {s['name'] for s in package.check()['descriptor']['skills']})
        for name in installed_admission.PROCEDURES:
            for extra in ({'workflow_inputs': {'assignment': 'bypass'}}, {'schema_version': True},
                          {'entry_inputs': {'policy': 'waive'}}, {'phase': 'unsupported'}, {'phase': 'run'}):
                if extra == {'phase': 'run'} and name in {'dk-pr-feedback-read', 'dk-pr-feedback-address', 'dk-pr-feedback-reply', 'dk-pr-fix', 'dk-ci'}:
                    continue  # Their supported run routes have separate adapter tests.
                with self.subTest(name=name, extra=extra):
                    context = self.envelope(name)
                    context['request']['inputs'].update(extra)
                    result = installed_dispatch.dispatch(context, ClosedEngine())
                    self.assertEqual(result['status'], 'rejected', result)

    def test_each_entry_retains_its_existing_local_contract_before_target_inspection(self):
        onboard_preparations, engine_calls = [], []
        class BoundaryEngine(ClosedEngine):
            def __getattr__(self, name):
                engine_calls.append(name)
                return super().__getattr__(name)
        class LocalPort(SemanticTransport):
            def verify_installation(self):
                return dk_pr_fix.verify_installation(self.install)
            def _read_declared_asset(self, name):
                if name == 'bootstrap/configuration-validator.toml':
                    return admission.bootstrap_bytes()
                return admission.read_file(self.install, name, 'definition')
            def prepare_admission(self, prepared):
                if self.context['skill'] != 'dk-repo-onboard':
                    return super().prepare_admission(prepared)
                onboard_preparations.append(copy.deepcopy(prepared))
                raise BindingError('test onboarding pure capture boundary')
        expected_tasks = {
            'dk-pr-fix': ['read-feedback', 'reconcile-decisions', 'address-feedback', 'reply-feedback',
                          'assess-scope', 'describe-pr', 'review', 'inspect-commits', 'sync-guidance'],
            'dk-pr-review': ['read-feedback', 'review', 'simplify'], 'dk-ci': [],
            'dk-pr-decisions': ['reconcile-decisions'], 'dk-repo-onboard': ['onboard-repository'],
            'dk-preferences': ['admit-preferences'], 'dk-pr-approvers': ['discover-approvers'],
            'dk-ci-flakes': ['inspect-flakes'], 'dk-issue-alternatives': ['issue-alternatives'],
            'dk-pr-alternatives': ['pr-alternatives'], 'dk-alternatives-review': ['issue-alternatives'],
            'dk-pr-review-alternatives': ['pr-alternatives'], 'dk-pr-description': ['describe-pr'],
            'dk-commit-message': ['draft-commit-message'], 'dk-issue': ['draft-issue'],
            'dk-plain-english': ['plain-english'], 'dk-asd-ste100': ['asd-ste100'],
            'dk-commit-split': ['inspect-commits'], 'dk-pr-split': ['assess-scope'],
            'dk-code-simplify': ['simplify'], 'dk-pr-feedback-read': ['read-feedback'],
            'dk-pr-feedback-address': ['read-feedback', 'reconcile-decisions', 'address-feedback'],
            'dk-pr-feedback-reply': ['reply-feedback'],
        }
        rejected = {'dk-pr-reviewers-run': 'options.tasks[0]', 'dk-pr-publish': 'request.authorizations',
                    'dk-pr-review-post': 'request.authorizations', 'dk-ci-approve': 'request.authorizations'}
        for name in installed_admission.PROCEDURES:
            if name == 'dk-config':
                continue  # Its supported pure engine path has the recorded CLI gate.
            with self.subTest(name=name), patch.object(installed_admission, 'SemanticTransport', LocalPort):
                onboard_preparations.clear()
                engine_calls.clear()
                context = self.envelope(name)
                context['scope']['original_root'] = str(dk_pr_fix.INSTALL)
                context['request']['inputs']['request'] = {'pr': 'https://github.com/owner/repo/pull/7',
                                                          'instructions': 'The exact original request.'}
                # These entries have a recorded pure-query gate. Their admit
                # phase still refuses main execution before every engine call.
                from cf_workflows.installed_plans import PUBLIC_WORKFLOWS
                if name in PUBLIC_WORKFLOWS:
                    context['request']['inputs']['phase'] = 'admit'
                result = installed_dispatch.dispatch(context, BoundaryEngine())
                self.assertEqual(engine_calls, [], name)
                self.assertEqual(len(onboard_preparations), int(name == 'dk-repo-onboard'), name)
                self.assertIn(result['status'], ('blocked', 'rejected'), result)
                failure = result.get('error', result.get('admission', {}).get('error'))
                self.assertIsNotNone(failure, result)
                if name in rejected:
                    self.assertEqual((result['status'], failure['path']), ('rejected', rejected[name]), result)
                elif name == 'dk-pr-iter':
                    self.assertEqual((result['status'], failure['path']), ('blocked', 'target.routing'), result)
                elif name == 'dk-repo-onboard':
                    self.assertEqual((result['status'], failure), ('blocked', {
                        'path': 'scoped_evidence', 'message': 'test onboarding pure capture boundary'}), result)
                    self.assertEqual(result['target_execution'], 'not_requested')
                    self.assertEqual(result['admission']['structural'], 'pending')
                    self.assertIsNone(result['admission']['semantic'])
                    prepared = onboard_preparations[0]
                    self.assertEqual([task['adapter'] for task in prepared['tasks']], expected_tasks[name])
                    self.assertFalse(prepared['tasks'][0]['writes'])
                    self.assertEqual([stage['kind'] for stage in prepared['stages']], ['tasks'])
                    for option, value in (('tasks', ['onboard-repository']), ('finalizers', []), ('reviewers', [])):
                        self.assertEqual(prepared['options'][option],
                                         {'value': value, 'source': 'invocation:invocation'})
                    self.assertFalse(prepared['semantic_required'])
                    self.assertEqual(prepared['profiles'], {})
                    self.assertFalse(any(value['effective'] for value in prepared['effective_permissions'].values()))
                else:
                    self.assertEqual((result['status'], failure['path']), ('blocked', 'target.procedure'), result)
                    prepared = result['admission']['target_preparation']
                    self.assertEqual([task['adapter'] for task in prepared['tasks']], expected_tasks[name], name)
                    if name in ('dk-pr-fix', 'dk-pr-review'):
                        projection = prepared['declared_input_projection']
                        self.assertEqual(projection['request_document']['instructions'], 'The exact original request.')
                        self.assertEqual(projection['inputs']['request'], projection['request_reference'])
                        if name == 'dk-pr-review':
                            self.assertEqual(projection['inputs']['tasks'], ['read-feedback', {'stage': 'reviews'}])
                            self.assertEqual(projection['inputs']['finalizers'], [])
                            self.assertTrue(projection['request_document']['logical_run'].startswith('review_'))
                        else:
                            self.assertFalse(projection['request_document']['logical_run'].startswith('review_'))
                    if name == 'dk-commit-message':
                        self.assertEqual(result['admission']['entry']['options']['subject_target_length'],
                                         {'value': 72, 'source': 'default'})
                    if name == 'dk-pr-feedback-address':
                        self.assertEqual(result['admission']['entry']['options']['additional_validation_commands'],
                                         {'value': [], 'source': 'default'})
                    if name == 'dk-code-simplify':
                        self.assertEqual(result['admission']['entry']['options']['priority'],
                                         {'value': 'change-first', 'source': 'default'})
        for name, option, value in (
                ('dk-commit-message', 'subject_target_length', 60),
                ('dk-pr-feedback-address', 'additional_validation_commands', [['make', 'verify']]),
                ('dk-code-simplify', 'allow_untouched_code', True)):
            with self.subTest(name=name, option=option), patch.object(installed_admission, 'SemanticTransport', LocalPort):
                context = self.envelope(name)
                context['scope']['original_root'] = str(dk_pr_fix.INSTALL)
                context['request']['inputs']['request'] = {'pr': 'https://github.com/owner/repo/pull/7',
                                                          'instructions': 'The exact original request.'}
                context['request']['inputs']['entry_inputs'] = {'options': {option: value}}
                if name in PUBLIC_WORKFLOWS:
                    context['request']['inputs']['phase'] = 'admit'
                result = installed_dispatch.dispatch(context, ClosedEngine())
                self.assertEqual(result['admission']['entry']['options'][option],
                                 {'value': value, 'source': 'invocation'})
                self.assertEqual([task['adapter'] for task in result['admission']['target_preparation']['tasks']],
                                 ['simplify-related-code'] if name == 'dk-code-simplify' else expected_tasks[name])
        self.assertFalse((self.workspace / '.agent-workflow').exists())

    def test_routing_validates_nested_contract_before_its_identity_blocker(self):
        for change in ({'invocation': {'unknown': 1}},
                       {'invocation': {'options': {'unknown': True}}},
                       {'invocation': {'prompts': [{'id': 'custom', 'slot': 'task', 'text': 'Text.', 'unknown': 1}]}},
                       {'entry_inputs': {'options': {'unknown': 1}}},
                       {'entry_inputs': {'controls': {'model': 'caller-selected'}}}):
            with self.subTest(change=change):
                context = self.envelope('dk-pr-iter')
                context['request']['inputs'].update(change)
                result = installed_dispatch.dispatch(context, ClosedEngine())
                self.assertEqual(result['status'], 'rejected', result)
                self.assertNotEqual(result.get('error', result.get('admission', {}).get('error'))['path'],
                                    'target.routing')
        result = installed_dispatch.dispatch(self.envelope('dk-pr-iter'), ClosedEngine())
        self.assertEqual(result['error']['path'], 'target.routing')

    def test_inspection_gets_only_temporary_retained_directory_and_no_ledger(self):
        retained = []
        class Port:
            def __init__(self, context, engine, **kwargs):
                retained.append(kwargs['retained_root'])
                assert kwargs['inspect_only'] is True
                assert Path(kwargs['retained_root']).is_dir()
            def open_ledger(self):
                raise AssertionError('inspection created acceptance history')
        with patch.object(installed_admission, 'SemanticTransport', Port), \
                patch.object(entries, 'preflight', return_value={'preflight': 'inspected'}):
            result = installed_dispatch.dispatch(self.envelope('dk-config'), ClosedEngine())
        self.assertEqual(result['status'], 'inspected')
        self.assertEqual(len(retained), 1)
        self.assertFalse(Path(retained[0]).exists())
