"""Scripted installed saved changes; genuine application stores, no live providers."""
from collections import Counter
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_scoped_admission import report
from cf_workflows import (acceptance, admission, configuration, configuration_binding, derived_package,
    dk_pr_fix, entry_inspection, installed_configuration, installed_dispatch, installed_plans, package, recovery, scoped_admission,
    semantic, validator_binding, writes)
from cf_workflows.validator_binding import BindingError

PR = 'https://github.com/owner/repo/pull/7'


class Engine:
    """Exact original claims, scripted outputs and strict counters at the engine boundary."""
    def __init__(self):
        self.calls = Counter()
        self.runs = {}
        self.outputs = []
        self.verdicts = []
        self.hidden = set()
        self.lose = set()
        self.result_pending = set()
        self.wrong_result_role = False
        self.wrong_policy_role = False
        self.plan_drift = False
        self.plan_unsupported = False
        self.capability_model = 'reader-model'
        self.questions = {}
        self.tasks = []

    def package_identity(self, *, root):
        self.calls['package_identity'] += 1
        directory = Path(root)
        files, directories = derived_package._files(directory)
        raw = (directory / 'plugin.yaml').read_bytes()
        descriptor = admission.load_json(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
        # Source contains all public entries; a derived capture retains them and
        # changes exactly the selected entry's workflow.
        selected = next(item for item in descriptor['skills'] if item['name'] == self.skill)
        return {'digest': admission.digest({'files': {name: [mode, hashlib.sha256(raw).hexdigest()]
            for name, (mode, raw) in files.items()}, 'directories': directories}),
            'host_digest': '2' * 64, 'name': 'cf-workflows', 'version': descriptor['version'],
            'engine_version': descriptor['engine-version'], 'skill': self.skill, 'workflow': selected['workflow']}

    def read_asset(self, name):
        self.calls['read_asset'] += 1
        if name == 'host/cf_workflows/bootstrap/configuration-validator.toml':
            return admission.bootstrap_bytes()
        if name == 'host/cf_workflows/source-installation.json':
            files, _ = derived_package._files(self.install)
            descriptor = package.parse_descriptor((self.install / 'plugin.yaml').read_bytes())
            return admission.canonical({'version': 1,
                'files': {name: hashlib.sha256(content).hexdigest() for name, (_, content) in files.items()},
                'descriptor': (self.install / 'plugin.yaml').read_text(),
                'entries': {item['path']: (self.install / item['path']).read_text()
                            for item in descriptor['skills']}})
        raise AssertionError('unconfigured asset: ' + name)

    def _scope(self, intent):
        scope = intent['scope']
        return {'original_package_digest': scope['original_digest'],
            'derived_package_digest': intent['derived_digest'], 'host_digest': scope['host_digest'],
            'request_digest': scope['request_digest'],
            'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest()}

    def inspect_plan_pure_v1(self, *, session):
        self.calls['pure_' + session['purpose']] += 1
        self.assert_role(session, 'z-claude')
        definition = (validator_binding.DEFINITION if session['purpose'] == 'validation'
                      else configuration_binding.DEFINITION)
        evidence = report(hashlib.sha256((dk_pr_fix.INSTALL / definition).read_bytes()).hexdigest())
        evidence.update(self._scope(session['intent']), selected_role='z-claude',
                        identity=admission.digest({k:v for k,v in session.items() if k != 'expected_pure_identity'}))
        evidence['occurrences'][0]['coordinate'] = session['result_workflow'] + '/jobs/' + session['result_job'] + '/steps/1'
        evidence['occurrences'][0]['effective_controls']['model'] = self.capability_model
        if session['purpose'] == 'clarification':
            evidence.update(occurrences=[], pending=True, admitted=False, boundaries=[{
                'coordinate': session['result_workflow'] + '/jobs/clarify/steps/0', 'kind': 'external-input',
                'identity': 'e' * 64, 'status': 'pending_execution_admission'}])
        return evidence

    def inspect_entry_plan_pure_v1(self, *, entry):
        workflow = entry
        self.calls['pure_workflow'] += 1
        self.assert_role(workflow, 'a-codex')
        assert not set(workflow) - {'native_role', 'intent', 'expected_identity', 'entry'}
        assert not set(workflow['intent']) - {'scope', 'derived_root', 'derived_digest', 'inputs', 'secret_refs'}
        config = Path(workflow['intent']['scope']['workspace']) / 'agents.yml'
        evidence = report()
        evidence.update(self._scope(workflow['intent']), selected_role='a-codex',
            selected_runtime=installed_plans.CODEX_RUNTIME, pending=True, admitted=False,
            config_sha256=hashlib.sha256(config.read_bytes()).hexdigest(),
            inputs_digest=installed_plans.inputs_digest(workflow['intent']['inputs']),
            identity=admission.digest({k:v for k,v in workflow.items() if k != 'expected_pure_identity'}),
            boundaries=[{'coordinate': 'workflows/main.yml/jobs/root/steps/0', 'kind': 'orchestration',
                         'identity': 'c' * 64, 'status': 'pending_execution_admission'}])
        evidence['occurrences'][0]['coordinate'] = 'workflows/main.yml/jobs/root/steps/1'
        evidence['occurrences'][0].pop('runtime_policy')
        evidence['occurrences'][0]['effective_controls']['effort'] = 'high'
        evidence.update(kind='dispatcher-entry-structural-plan-v1',
                        selection_binding='captured-cross-entry-inspection-only')
        evidence.pop('identity')
        descriptor = admission.load_json((Path(entry['intent']['derived_root']) / 'plugin.yaml').read_bytes())
        result = {'version': 1, 'kind': 'dispatcher-entry-plan-pure-v1',
            'identity': admission.digest({k:v for k,v in workflow.items() if k != 'expected_identity'}),
            'status': 'pending', 'caller_digest': entry_inspection.caller_digest(entry['intent']['scope']),
            'caller_skill': entry['intent']['scope']['skill'], 'entry': entry['entry'],
            'target_digest': 'a' * 64, 'catalog_digest': entry_inspection.catalog_digest(descriptor['skills']),
            'plan': evidence}
        if self.plan_unsupported:
            result['status'] = 'unsupported'
            evidence.update(bound=False, diagnostics=['unsupported_future_control'])
        if self.plan_drift and 'expected_identity' in entry:
            result['identity'] = 'f' * 64
        return result

    def assert_role(self, envelope, name):
        assert envelope['native_role'] == name

    def inspect_plan(self, *, session):
        self.calls['configured_' + session['purpose']] += 1
        self.assert_role(session, 'z-claude')
        return {'bound': True, 'pending': session['purpose'] == 'clarification',
                'admitted': session['purpose'] != 'clarification',
                'selection_binding': 'actual-configured-runner', 'selected_role': 'z-claude',
                'selected_runtime': scoped_admission.RUNTIME,
                'identity': admission.digest(session)}

    def start_session(self, *, session):
        purpose, claim = session['purpose'], session['correlation_key']
        self.calls['start_' + purpose] += 1
        assert claim not in self.runs, 'duplicate original start'
        if purpose == 'configuration':
            assert self.outputs, 'unscripted configuration result'
            output = self.outputs.pop(0)
            if callable(output):
                output = output(session['intent']['inputs']['input']['assignment'])
        elif purpose == 'validation':
            assert self.verdicts, 'unscripted validator result'
            output = self.verdicts.pop(0)
            if callable(output):
                output = output(session['intent']['inputs']['input']['assignment'])
        elif purpose == 'clarification':
            output = None
            inputs = session['intent']['inputs']
            self.questions[claim] = {'gate_id': 'gate-' + claim, 'origin_run_id': 'run-' + claim,
                'job_id': 'clarify', 'step_id': 'question', **copy.deepcopy(inputs), 'state': 'pending', 'answer': None}
        else:
            raise AssertionError('unexpected purpose')
        self.runs[claim] = {'session': copy.deepcopy(session), 'run_id': 'run-' + claim, 'output': output}
        if purpose in self.lose:
            raise OSError('lost original acknowledgement')
        return {'run_id': 'run-' + claim}

    def lookup_session(self, *, session):
        self.calls['lookup_' + session['purpose']] += 1
        claim = session['correlation_key']
        found = claim in self.runs and claim not in self.hidden
        if found:
            assert self.runs[claim]['session'] == session
        return {'found': found, 'retained': {'run_id': 'run-' + claim} if found else None}

    def session_result(self, *, session, run_id):
        purpose, claim = session['purpose'], session['correlation_key']
        self.calls['result_' + purpose] += 1
        run = self.runs[claim]
        assert run['session'] == session and run['run_id'] == run_id
        if purpose in self.result_pending:
            return {'version': 1, 'plan_identity': session['expected_identity'],
                    'session': {'run_id': run_id, 'status': 'running'}, 'ready': False}
        task = session['intent']['inputs']['input']['assignment']
        self.tasks.append(copy.deepcopy(task))
        policy = {'native_role': 'wrong' if self.wrong_policy_role else 'z-claude',
            'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
                      'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
            'agent': 'worker', 'invocation_id': 'invocation-' + claim, 'task_attempt_id': 'attempt-' + claim,
            'session_fingerprint': 'f' * 64, 'formatting_tool': True}
        definition = validator_binding.DEFINITION if purpose == 'validation' else configuration_binding.DEFINITION
        return {'version': 1, 'ready': True, 'plan_identity': session['expected_identity'],
            'session': {'run_id': run_id, 'status': 'succeeded'},
            'selected_role': 'wrong' if self.wrong_result_role else 'z-claude',
            'definition_sha256': hashlib.sha256((dk_pr_fix.INSTALL / definition).read_bytes()).hexdigest(),
            'model': self.capability_model, 'policy': policy, 'agent': 'worker',
            'task_attempt_id': policy['task_attempt_id'], 'invocation_id': policy['invocation_id'],
            'structured': copy.deepcopy(run['output'])}

    def read_gates(self, *, session, run_id):
        self.calls['gates'] += 1
        claim = session['correlation_key']
        return {'version': 1, 'plan_identity': session['expected_identity'],
            'session': {'run_id': run_id, 'status': 'waiting'}, 'gates': [copy.deepcopy(self.questions[claim])]}

    def __getattr__(self, name):
        raise AssertionError('unconfigured engine operation: ' + name)


def proposal(*operations):
    return {'outcome': 'proposal', 'summary': 'Exact saved change.',
            'operations': [json.dumps(item) for item in operations], 'questions': [], 'resolutions': []}


def accepted(task=None):
    return {'verdict': 'accepted', 'summary': 'Compatible.', 'conflicts': [], 'uncertainties': [], 'resolved': []}


class InstalledConfiguration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.workspace = self.base / 'workspace'
        self.workspace.mkdir()
        (self.workspace / 'agents.yml').write_text('actual configured roles fixture\n')
        (self.workspace / 'AGENTS.md').write_text('Preserve original intent.\n')
        self.environment = {'XDG_STATE_HOME': str(self.base / 'state'), 'XDG_CONFIG_HOME': str(self.base / 'config')}
        self.env = patch.dict(os.environ, self.environment)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.install = self.base / 'installed'
        shutil.copytree(dk_pr_fix.INSTALL, self.install)
        (self.install / 'host').mkdir()
        (self.install / 'host/main.py').write_text('def dispatch(context, engine): pass\n')
        descriptor = (self.install / 'plugin.yaml').read_text()
        for workflow in ('workflows/config.yml', 'workflows/preferences.yml'):
            descriptor = descriptor.replace('    workflow: ' + workflow + '\n',
                '    workflow: ' + workflow + '\n    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n')
        (self.install / 'plugin.yaml').write_text(descriptor)
        dk_pr_fix.write_closure(self.install)
        self.engine = Engine()
        self.engine.install = self.install
        self.engine.skill = 'dk-config'
        self.request = {'pr': PR, 'logical_run': 'configuration-original', 'instructions': 'Save these exact settings.'}
        self.deployment = {'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
            'agents': {'a-codex': {'provider': admission.CODEX_PROVIDER}, 'z-claude': {'provider': admission.CLAUDE_PROVIDER}}}
        self.operations = ({'op': 'add_scope', 'scope': 'repo', 'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'}},
                           {'op': 'set_permission', 'scope': 'repo', 'action': 'push', 'value': True})

    def context(self, *, request_id='outer-original', skill='dk-config', request=None, invocation=None):
        self.engine.skill = skill
        payload = {'schema_version': 1, 'request': copy.deepcopy(request or self.request),
            'deployment': copy.deepcopy(self.deployment), 'configuration': None}
        if invocation is not None:
            payload['invocation'] = invocation
        inputs = {'mode': 'change', 'prompt': payload['request']['instructions'], 'input': payload}
        return {'version': 1, 'skill': skill, 'request': {'inputs': inputs}, 'scope': {'version': 1, 'skill': skill,
            'request_id': request_id, 'workspace': str(self.workspace), 'original_root': str(self.install),
            'original_digest': self.engine.package_identity(root=str(self.install))['digest'],
            'host_digest': '2' * 64, 'request_digest': admission.digest(inputs)}}

    def dispatch(self, context=None):
        return installed_dispatch.dispatch(context or self.context(), self.engine)

    def ledger(self):
        return acceptance.Ledger(acceptance.locations()['ledger'])

    def store(self):
        return writes.FileStore(acceptance.locations()['configuration'])

    def test_invalid_inner_operation_json_retains_original_native_without_writing(self):
        malformed = (
            '{"op":"set_permission","scope":"repo","action":"push","value":true,"value":false}',
            r'{"op":"set_permission","scope":"repo","action":"push","value":true,"v\u0061lue":false}',
            '{"op":"add_scope","scope":"another","selector":{"kind":"repository",'
                '"id":"github.com/other/repo","id":"github.com/owner/repo"}}',
            '{"op":"set_permission","scope":"repo","action":"push","value":NaN}',
            '{"op":"set_permission","scope":"repo","action":"push","value":Infinity}',
            '{"op":"set_permission","scope":"repo","action":"push","value":-Infinity}',
            '{"op":"set_permission","scope":"repo","action":"push","value":1e999}',
            '{"op":"set_permission","scope":"repo","action":"push","value":-1e999}',
        )
        for index, operation in enumerate(malformed):
            with self.subTest(operation=operation):
                shutil.rmtree(self.base / 'state', ignore_errors=True)
                shutil.rmtree(self.base / 'config', ignore_errors=True)
                document = configuration.empty_configuration()
                document['scopes'] = [{'id': 'repo',
                    'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'},
                    'options': {}, 'permissions': {'push': True}, 'skills': [], 'preferences': [], 'prompts': []}]
                self.store().write(None, document)
                original = acceptance.locations()['configuration'].read_bytes()
                self.engine = Engine()
                self.engine.install, self.engine.skill = self.install, 'dk-config'
                self.engine.outputs = [{'outcome': 'proposal', 'summary': 'Invalid inner JSON.',
                    'operations': [operation], 'questions': [], 'resolutions': []}]
                context = self.context(request_id='invalid-inner-' + str(index))
                original_write = installed_configuration.ConfigurationStore.write
                with patch.object(installed_configuration.ConfigurationStore, 'write',
                        autospec=True, side_effect=original_write) as write:
                    result = self.dispatch(context)
                    self.assertEqual(result['status'], 'blocked', result)
                    self.assertEqual(result['error']['path'], 'session', result)
                    self.assertIn('BindingError', result['error']['message'])
                    write.assert_not_called()
                    self.assertEqual(acceptance.locations()['configuration'].read_bytes(), original)
                    self.assertEqual((self.engine.calls['start_configuration'], self.engine.calls['configured_configuration'],
                        self.engine.calls['start_validation'], self.engine.calls['pure_workflow']), (1, 1, 0, 0))
                    [claim] = self.engine.runs
                    retained = copy.deepcopy(self.engine.runs[claim])
                    self.assertEqual(retained['output']['operations'], [operation])
                    [database] = list(acceptance.locations()['ledger'].parent.glob(
                        'installed-sessions/*/semantic/sessions.sqlite3'))
                    with sqlite3.connect(database) as connection:
                        [slot] = [json.loads(row[0]) for row in connection.execute('SELECT content FROM session_slots')]
                    self.assertTrue(slot['attempted'])
                    self.assertEqual(slot['run_id'], retained['run_id'])
                    self.assertEqual(slot['session'], retained['session'])
                    repeated = self.dispatch(context)
                    self.assertEqual((repeated['status'], repeated['error']['path']), ('blocked', 'session'), repeated)
                    self.assertEqual(self.engine.runs, {claim: retained})
                    self.assertEqual((self.engine.calls['start_configuration'], self.engine.calls['configured_configuration'],
                        self.engine.calls['lookup_configuration'], self.engine.calls['start_validation']), (1, 1, 1, 0))
                    write.assert_not_called()
                ledger = self.ledger()
                try:
                    self.assertEqual(ledger.writes(), [])
                    for table in ('acceptances', 'assessments', 'questions'):
                        self.assertEqual(ledger.db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)
                finally:
                    ledger.close()

    def test_valid_inner_operation_json_with_escaped_key_keeps_normal_write_and_replay(self):
        self.engine.outputs = [{'outcome': 'proposal', 'summary': 'Valid neighboring operations.',
            'operations': [json.dumps(self.operations[0]),
                r'{"op":"set_permission","scope":"repo","action":"push","v\u0061lue":true}'],
            'questions': [], 'resolutions': []}]
        context = self.context()
        result = self.dispatch(context)
        self.assertEqual(result['status'], 'applied', result)
        self.assertEqual(self.store().read()['scopes'][0]['permissions'], {'push': True})
        repeated = self.dispatch(context)
        self.assertEqual(repeated['write']['intent_id'], result['write']['intent_id'])
        self.assertEqual(self.engine.calls['start_configuration'], 1)
        ledger = self.ledger()
        try:
            self.assertEqual([(row['status'], row['dispatches']) for row in ledger.writes()], [('applied', 1)])
        finally:
            ledger.close()

    def test_exact_revision_applies_once_and_reopens_original_receipt(self):
        self.engine.outputs = [proposal(*self.operations)]
        context = self.context()
        result = self.dispatch(context)
        self.assertEqual(result['status'], 'applied', result)
        self.assertEqual(self.store().read()['scopes'][0]['permissions'], {'push': True})
        self.assertEqual((self.engine.calls['start_configuration'], self.engine.calls['start_validation']), (1, 0))
        self.assertEqual(self.engine.calls['pure_workflow'], 3)
        before = self.engine.calls.copy()
        again = self.dispatch(context)
        self.assertEqual((again['status'], again['write']['intent_id']), ('applied', result['write']['intent_id']))
        self.assertEqual(self.engine.calls['start_configuration'], before['start_configuration'])
        self.assertEqual(self.engine.calls['configured_configuration'], 1)
        ledger = self.ledger()
        try:
            self.assertEqual([row['dispatches'] for row in ledger.writes()], [1])
        finally:
            ledger.close()

    def test_repository_only_target_applies_without_inventing_a_pr(self):
        self.engine.outputs = [proposal(*self.operations)]
        context = self.context(request={'repository': 'github.com/owner/repo', 'instructions': self.request['instructions']})
        captures = []
        inspect = self.engine.inspect_entry_plan_pure_v1
        def observed(*, entry):
            captures.append(copy.deepcopy(entry))
            return inspect(entry=entry)
        with patch.object(self.engine, 'inspect_entry_plan_pure_v1', observed):
            result = self.dispatch(context)
        self.assertEqual(result['status'], 'applied', result)
        self.assertEqual(self.engine.calls['start_configuration'], 1)
        self.assertEqual(self.engine.calls['start_validation'], 0)
        self.assertEqual(len(captures), 3)
        for capture in captures:
            self.assertEqual(capture['intent']['scope'], context['scope'])
            self.assertEqual(capture['entry'], 'dk-pr-fix')
            self.assertFalse(set(capture) & {'purpose', 'correlation_key', 'result_workflow'})
            descriptor = admission.load_json((Path(capture['intent']['derived_root']) / 'plugin.yaml').read_bytes())
            original = package.parse_descriptor((self.install / 'plugin.yaml').read_bytes())
            self.assertEqual(descriptor['skills'], original['skills'])
        self.assertEqual(self.store().read()['scopes'][0]['permissions'], {'push': True})

    def test_malformed_inputs_have_no_engine_or_state_effects(self):
        context = self.context()
        context['request']['inputs']['input']['store'] = '/foreign'
        before = self.engine.calls.copy()
        self.assertEqual(self.dispatch(context)['status'], 'rejected')
        self.assertEqual(self.engine.calls, before)
        for path in acceptance.locations().values():
            self.assertFalse(path.exists())

    def test_nonobject_invocations_reject_before_engine_and_state_effects(self):
        for invocation in (False, [], '', 0):
            with self.subTest(invocation=invocation):
                context = self.context(invocation=invocation)
                before = self.engine.calls.copy()
                result = self.dispatch(context)
                self.assertEqual(result['status'], 'rejected', result)
                self.assertEqual(self.engine.calls, before)
                self.assertFalse((self.base / 'state').exists())

    def test_main_capture_drift_and_wrong_native_role_never_write(self):
        for field in ('plan_drift', 'wrong_result_role', 'wrong_policy_role'):
            with self.subTest(field=field):
                shutil.rmtree(self.base / 'state', ignore_errors=True)
                self.engine = Engine()
                self.engine.install = self.install
                self.engine.skill = 'dk-config'
                setattr(self.engine, field, True)
                self.engine.outputs = [proposal(*self.operations)]
                result = self.dispatch()
                self.assertEqual(result['status'], 'blocked', result)
                self.assertFalse(acceptance.locations()['configuration'].exists())
                self.assertEqual(self.engine.calls['start_validation'], 0)

    def test_uncertain_proposal_start_and_pending_result_reconcile_without_replacement(self):
        self.engine.outputs = [proposal(*self.operations)]
        self.engine.lose.add('configuration')
        context = self.context()
        first = self.dispatch(context)
        self.assertEqual(first['status'], 'waiting', first)
        self.assertTrue(first['session']['uncertain'])
        claim = next(iter(self.engine.runs))
        self.engine.hidden.add(claim)
        again = self.dispatch(context)
        self.assertEqual(again['status'], 'waiting', again)
        self.assertEqual(self.engine.calls['start_configuration'], 1)
        self.assertFalse(acceptance.locations()['configuration'].exists())
        self.engine.hidden.clear()
        self.engine.result_pending.add('configuration')
        self.assertEqual(self.dispatch(context)['status'], 'waiting')
        self.engine.result_pending.clear()
        complete = self.dispatch(context)
        self.assertEqual(complete['status'], 'applied', complete)
        self.assertEqual((self.engine.calls['start_configuration'], self.engine.calls['configured_configuration']), (1, 1))

    def test_proposal_questions_resume_same_gate_and_new_answer_claim(self):
        self.engine.outputs = [{'outcome': 'questions', 'summary': 'Which value?', 'operations': [],
            'questions': [{'question': 'Enable pushes?', 'paths': ['permissions.push']}], 'resolutions': []},
            proposal(*self.operations)]
        context = self.context()
        first = self.dispatch(context)
        self.assertEqual(first['status'], 'waiting', first)
        self.assertEqual((self.engine.calls['start_configuration'], self.engine.calls['start_clarification']), (1, 1))
        again = self.dispatch(context)
        self.assertEqual(again['gate']['gate_id'], first['gate']['gate_id'])
        self.assertEqual(self.engine.calls['start_clarification'], 1)
        question = next(iter(self.engine.questions.values()))
        question.update(state='accepted', answer={'evidence_id': question['evidence_id'],
            'answer_id': 'original-answer', 'value': {'push': True}})
        result = self.dispatch(context)
        self.assertEqual(result['status'], 'applied', result)
        self.assertEqual(self.engine.calls['start_configuration'], 2)
        self.assertEqual(self.engine.calls['start_clarification'], 1)
        self.assertEqual(self.engine.tasks[-1]['clarifications'][0]['answer_id'], 'original-answer')

    def test_lost_question_start_preserves_question_and_never_resends(self):
        self.engine.outputs = [{'outcome': 'questions', 'summary': 'Which value?', 'operations': [],
            'questions': [{'question': 'Enable pushes?', 'paths': ['permissions.push']}], 'resolutions': []}]
        self.engine.lose.add('clarification')
        context = self.context()
        first = self.dispatch(context)
        self.assertEqual(first['status'], 'waiting', first)
        self.assertIn('question', first['session'])
        self.assertEqual(first['session']['question']['payload']['assessment']['summary'], 'Which value?')
        again = self.dispatch(context)
        self.assertEqual(again['status'], 'waiting', again)
        self.assertIn('gate', again)
        self.assertEqual((self.engine.calls['start_configuration'], self.engine.calls['start_clarification']), (1, 1))

    def test_lost_write_response_before_and_after_effect_uses_original_intent(self):
        original_write = installed_configuration.ConfigurationStore.write
        original_read = installed_configuration.ConfigurationStore.read
        for effect in (False, True):
            with self.subTest(effect=effect):
                shutil.rmtree(self.base / 'state', ignore_errors=True)
                shutil.rmtree(self.base / 'config', ignore_errors=True)
                self.engine.runs.clear()
                self.engine.outputs = [proposal(*self.operations)]
                self.engine.calls.clear()
                context = self.context(request_id='write-' + str(effect))
                fault = {'attempted': False, 'read_unavailable': False, 'calls': 0}
                def write(store, expected, document):
                    fault['calls'] += 1
                    fault['attempted'] = True
                    if effect:
                        original_write(store, expected, document)
                    fault['read_unavailable'] = True
                    raise OSError('original write response lost')
                def read(store):
                    if fault['read_unavailable']:
                        raise OSError('readback temporarily unavailable')
                    return original_read(store)
                with patch.object(installed_configuration.ConfigurationStore, 'write', write), \
                        patch.object(installed_configuration.ConfigurationStore, 'read', read):
                    first = self.dispatch(context)
                self.assertEqual(first['status'], 'pending', first)
                ledger = self.ledger()
                try:
                    [intent] = ledger.writes()
                    self.assertEqual((intent['status'], intent['dispatches']), ('pending', 1))
                finally:
                    ledger.close()
                again = self.dispatch(context)
                self.assertEqual(again['status'], 'applied', again)
                self.assertEqual(again['write']['intent_id'], first['write']['intent_id'])
                ledger = self.ledger()
                try:
                    [intent] = ledger.writes()
                    self.assertEqual(intent['dispatches'], 1 if effect else 2)
                    self.assertEqual(intent['status'], 'applied')
                finally:
                    ledger.close()
                self.assertEqual(self.engine.calls['start_configuration'], 1)
                self.assertEqual(self.engine.calls['configured_configuration'], 1)
                self.assertEqual(fault['calls'], 1)

    def test_cas_conflict_and_partial_write_siblings_retain_original_dispositions(self):
        self.engine.outputs = [proposal(*self.operations)]
        first_context = self.context(request_id='first')
        first = self.dispatch(first_context)
        self.assertEqual(first['status'], 'applied', first)
        self.request['instructions'] = 'Disable pushes exactly.'
        self.engine.outputs = [proposal({'op': 'set_permission', 'scope': 'repo', 'action': 'push', 'value': False})]
        second_context = self.context(request_id='second')
        original_write = installed_configuration.ConfigurationStore.write
        def conflict(store, expected, document):
            other = copy.deepcopy(store.read())
            other['scopes'][0]['options']['turns'] = 9
            writes.FileStore.write(store, expected, other)
            return original_write(store, expected, document)
        with patch.object(installed_configuration.ConfigurationStore, 'write', conflict):
            second = self.dispatch(second_context)
        self.assertEqual(second['status'], 'not_applied', second)
        ledger = self.ledger()
        try:
            statuses = [(intent['intent_id'], intent['status'], intent['dispatches']) for intent in ledger.writes()]
            self.assertEqual(statuses[0], (first['write']['intent_id'], 'applied', 1))
            self.assertEqual(statuses[1], (second['write']['intent_id'], 'not_applied', 1))
        finally:
            ledger.close()
        self.assertTrue(self.store().read()['scopes'][0]['permissions']['push'])

    def admit(self, document, *, request_id='assessment'):
        context = self.context(request_id=request_id)
        transport = installed_configuration.ConfigurationTransport(context, self.engine,
            roots={'repository': self.workspace}, install=self.install)
        ledger = transport.open_ledger()
        try:
            return semantic.admit(request=self.request, configuration=copy.deepcopy(document),
                invocation={'options': {key: copy.deepcopy(admission.DEFAULTS[key])
                    for key in ('tasks', 'finalizers', 'reviewers')}}, deployment=self.deployment,
                roles=dk_pr_fix.role_catalog(self.install),
                roots={'repository': self.workspace, dk_pr_fix.INSTALL_ROOT: self.install},
                transport=transport, ledger=ledger)
        finally:
            ledger.close()

    def custom_document(self):
        document = configuration.empty_configuration()
        document['scopes'] = [{'id': 'repo', 'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'},
            'options': {}, 'permissions': {}, 'skills': [], 'preferences': [],
            'prompts': [{'id': 'one', 'slot': 'additional', 'text': 'Keep changes focused.'},
                        {'id': 'two', 'slot': 'additional', 'text': 'Explain retained uncertainty.'}]}]
        return document

    def test_fresh_acceptance_reuse_selective_changes_and_actual_capability_invalidation(self):
        document = self.custom_document()
        self.engine.verdicts = [accepted]
        first = self.admit(document)
        self.assertEqual(first['preflight'], 'admitted', first)
        self.assertEqual(self.engine.calls['start_validation'], 1)
        original_refs = first['admission']['evidence_refs']
        self.assertEqual(self.engine.tasks[-1]['agent'], 'z-claude')
        fresh = self.admit(document, request_id='fresh-assessment')
        self.assertEqual(fresh['preflight'], 'admitted', fresh)
        self.assertEqual([ref for ref in fresh['admission']['evidence_refs'] if ref.startswith('native:')],
                         [ref for ref in original_refs if ref.startswith('native:')])
        self.assertEqual(self.engine.calls['start_validation'], 1)
        changed = copy.deepcopy(document)
        changed['scopes'][0]['prompts'][0]['text'] = 'Keep only the affected changes.'
        self.engine.verdicts = [accepted]
        refreshed = self.admit(changed, request_id='changed-assessment')
        self.assertEqual(refreshed['preflight'], 'admitted', refreshed)
        self.assertEqual(len(refreshed['reuse']['reused']), 1)
        self.assertEqual(len(refreshed['reuse']['subjects']), 1)
        self.assertEqual(len(self.engine.tasks[-1]['accepted']), 1)
        self.assertEqual(self.engine.calls['start_validation'], 2)
        self.engine.capability_model = 'changed-supported-model'
        self.engine.verdicts = [accepted]
        recaptured = self.admit(changed, request_id='changed-capabilities')
        self.assertEqual(recaptured['preflight'], 'admitted', recaptured)
        self.assertEqual(len(recaptured['reuse']['subjects']), 2)
        self.assertEqual(self.engine.calls['start_validation'], 3)

    def test_future_unsupported_diagnostics_do_not_grant_capabilities_or_discard_current_acceptance(self):
        document = self.custom_document()
        self.engine.verdicts = [accepted]
        original = self.admit(document)
        self.assertEqual(original['preflight'], 'admitted', original)
        self.engine.plan_unsupported = True
        current = self.admit(document, request_id='unsupported-future')
        self.assertEqual(current['preflight'], 'admitted', current)
        self.assertEqual(current['prospective_plan']['status'], 'unsupported')
        self.assertEqual(current['prospective_plan']['execution_authority'], 'none')
        self.assertEqual(set(current['snapshot']['capabilities']['bindings']), {'z-claude'})
        self.assertEqual(current['admission']['capability_digest'], original['admission']['capability_digest'])
        self.assertEqual(self.engine.calls['start_validation'], 1)
        self.assertEqual(len(current['reuse']['reused']), 2)

    def test_changed_resource_reassesses_only_its_prompt_and_unrelated_scope_stays_reusable(self):
        document = self.custom_document()
        resource = self.workspace / 'tone.md'
        resource.write_text('Use precise terms.\n')
        document['resources'] = [{'root': 'repository', 'path': 'tone.md',
            'sha256': hashlib.sha256(resource.read_bytes()).hexdigest(), 'purpose': 'prompt', 'owner': 'user'}]
        document['scopes'][0]['prompts'][0] = {'id': 'one', 'slot': 'additional', 'resource': 'repository:tone.md'}
        self.engine.verdicts = [accepted]
        self.assertEqual(self.admit(document)['preflight'], 'admitted')
        unrelated = copy.deepcopy(document)
        unrelated['scopes'].append({'id': 'elsewhere', 'selector': {'kind': 'repository', 'id': 'github.com/owner/elsewhere'},
            'options': {}, 'permissions': {}, 'skills': [], 'preferences': [],
            'prompts': [{'id': 'unused', 'slot': 'additional', 'text': 'Unrelated text.'}]})
        self.assertEqual(self.admit(unrelated, request_id='unrelated')['preflight'], 'admitted')
        self.assertEqual(self.engine.calls['start_validation'], 1)
        resource.write_text('Use precise terms and current evidence.\n')
        changed = copy.deepcopy(unrelated)
        changed['resources'][0]['sha256'] = hashlib.sha256(resource.read_bytes()).hexdigest()
        self.engine.verdicts = [accepted]
        result = self.admit(changed, request_id='changed-resource')
        self.assertEqual(result['preflight'], 'admitted', result)
        self.assertEqual((len(result['reuse']['subjects']), len(result['reuse']['reused'])), (1, 1))
        self.assertEqual(self.engine.calls['start_validation'], 2)

    def test_semantic_work_cannot_change_the_sealed_plan_before_cas(self):
        def drift(task):
            (self.workspace / 'agents.yml').write_text('changed configured role bytes\n')
            return accepted(task)
        self.engine.outputs = [proposal(*self.operations,
            {'op': 'set_prompt', 'scope': 'repo', 'record': {'id': 'tone', 'slot': 'additional', 'text': 'Be precise.'}})]
        self.engine.verdicts = [drift]
        result = self.dispatch()
        self.assertEqual(result['status'], 'blocked', result)
        self.assertEqual(result['error']['path'], 'configuration.plan')
        self.assertFalse(acceptance.locations()['configuration'].exists())
        ledger = self.ledger()
        try:
            self.assertEqual(ledger.writes(), [])
        finally:
            ledger.close()

    def test_missing_or_ambiguous_role_and_unsafe_canonical_state_block_before_effects(self):
        for replacement in ({'a-codex': {'provider': admission.CODEX_PROVIDER}},
                            {**self.deployment['agents'], 'other-claude': {'provider': admission.CLAUDE_PROVIDER}}):
            with self.subTest(agents=replacement):
                context = self.context()
                context['request']['inputs']['input']['deployment']['agents'] = replacement
                before = self.engine.calls.copy()
                result = self.dispatch(context)
                self.assertEqual(result['status'], 'blocked', result)
                self.assertEqual(self.engine.calls, before)
                self.assertFalse((self.base / 'state').exists())
        foreign = self.base / 'foreign.json'
        foreign.write_bytes(b'foreign saved configuration')
        configuration_path = acceptance.locations()['configuration']
        configuration_path.parent.mkdir(parents=True)
        configuration_path.symlink_to(foreign)
        context = self.context()
        before = self.engine.calls.copy()
        result = self.dispatch(context)
        self.assertEqual(result['status'], 'blocked', result)
        self.assertEqual(foreign.read_bytes(), b'foreign saved configuration')
        self.assertEqual(self.engine.calls, before)
        self.assertFalse((self.base / 'state').exists())

    def test_unknown_write_and_saved_document_recover_together_without_duplicate_effect(self):
        self.engine.outputs = [proposal(*self.operations)]
        context = self.context()
        original_write = installed_configuration.ConfigurationStore.write
        original_read = installed_configuration.ConfigurationStore.read
        unavailable = {'value': False}
        def write(store, expected, document):
            original_write(store, expected, document)
            unavailable['value'] = True
            raise OSError('lost write acknowledgement after effect')
        def read(store):
            if unavailable['value']:
                raise OSError('readback unavailable')
            return original_read(store)
        with patch.object(installed_configuration.ConfigurationStore, 'write', write), \
                patch.object(installed_configuration.ConfigurationStore, 'read', read):
            first = self.dispatch(context)
        self.assertEqual(first['status'], 'pending', first)
        backup = self.base / 'backup'
        saved = acceptance.locations()['configuration']
        original_document = self.store().read()
        recovery.backup(self.base / 'state', backup, configuration=saved)
        recovery._discard_tree(self.base / 'state')
        recovery._discard_tree(self.base / 'config')
        recovery.restore(backup, self.base / 'state', configuration=saved)
        self.assertEqual(self.store().read(), original_document)
        before = self.engine.calls.copy()
        resumed = self.dispatch(context)
        self.assertEqual(resumed['status'], 'applied', resumed)
        self.assertEqual(resumed['write']['intent_id'], first['write']['intent_id'])
        self.assertEqual(self.engine.calls['start_configuration'], before['start_configuration'])
        ledger = self.ledger()
        try:
            [intent] = ledger.writes()
            self.assertEqual((intent['dispatches'], intent['status'], intent['receipt']['by']), (1, 'applied', 'readback'))
        finally:
            ledger.close()

    def test_unknown_write_changed_by_another_writer_remains_blocked(self):
        self.engine.outputs = [proposal(*self.operations)]
        context = self.context()
        original_write = installed_configuration.ConfigurationStore.write
        original_read = installed_configuration.ConfigurationStore.read
        unavailable = {'value': False}
        def write(store, expected, document):
            original_write(store, expected, document)
            unavailable['value'] = True
            raise OSError('lost original write acknowledgement')
        def read(store):
            if unavailable['value']:
                raise OSError('readback unavailable')
            return original_read(store)
        with patch.object(installed_configuration.ConfigurationStore, 'write', write), \
                patch.object(installed_configuration.ConfigurationStore, 'read', read):
            first = self.dispatch(context)
        self.assertEqual(first['status'], 'pending', first)
        current = self.store().read()
        other = copy.deepcopy(current)
        other['scopes'][0]['options']['turns'] = 9
        self.store().write(current['revision'], other)
        before = self.engine.calls.copy()
        result = self.dispatch(context)
        self.assertEqual(result['status'], 'blocked', result)
        self.assertEqual(result['write']['intent_id'], first['write']['intent_id'])
        self.assertEqual(self.engine.calls['start_configuration'], before['start_configuration'])
        ledger = self.ledger()
        try:
            [intent] = ledger.writes()
            self.assertEqual((intent['dispatches'], intent['status']), (1, 'blocked'))
        finally:
            ledger.close()
        self.assertEqual(self.store().read()['scopes'][0]['options']['turns'], 9)

    def test_change_coordinates_selected_roles_and_unknown_start_survive_backup_restore(self):
        self.engine.outputs = [proposal(*self.operations)]
        self.engine.lose.add('configuration')
        context = self.context(skill='dk-preferences')
        # Preferences has its own permitted operation domain.
        self.engine.outputs = [proposal({'op': 'add_scope', 'scope': 'repo',
            'selector': {'kind': 'repository', 'id': 'github.com/owner/repo'}},
            {'op': 'set_preference', 'scope': 'repo', 'record': {'text': 'Keep changes focused.',
                'include': [{'type': 'directory', 'path': 'src'}], 'exclude': [], 'condition': None}})]
        first = self.dispatch(context)
        self.assertEqual(first['status'], 'waiting', first)
        backup = self.base / 'backup'
        manifest = recovery.backup(self.base / 'state', backup)
        self.assertTrue(any(row['store'] == 'installed_semantic' for row in manifest['stores'].values()))
        recovery._discard_tree(self.base / 'state')
        recovery.restore(backup, self.base / 'state')
        self.engine.verdicts = [accepted]
        resumed = self.dispatch(context)
        self.assertEqual(resumed['status'], 'applied', resumed)
        self.assertEqual(self.engine.calls['start_configuration'], 1)
        self.assertEqual(self.store().read()['scopes'][0]['preferences'][0]['text'], 'Keep changes focused.')


if __name__ == '__main__':
    unittest.main()
