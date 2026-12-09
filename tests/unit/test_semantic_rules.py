"""Semantic rules using value records and explicit ports, with no workflow fixture.

The integration suite retains structural admission, session/gate orchestration,
reassessment and recovery checks. Schema and authority permutations exercise the
production validators here without building a repository or running an engine.
"""
import copy
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, semantic

PROMPT = 'invocation.prompts[0]'
PROHIBITION = 'invocation.options.prohibitions[0]'
UNCERTAIN = [{'id': 'u1', 'paths': [PROMPT], 'question': 'Are test changes in scope?'}]


def verdict_value(name='accepted', *, conflicts=(), uncertainties=(), resolved=()):
    return {'verdict': name, 'summary': 'Assessment of the declared proposal.',
            'conflicts': copy.deepcopy(list(conflicts)), 'uncertainties': copy.deepcopy(list(uncertainties)),
            'resolved': copy.deepcopy(list(resolved))}


def proposal_value():
    return {'configuration': None, 'invocation': {
        'prompts': [{'id': 'local', 'slot': 'additional', 'text': 'Keep the diff small.'}],
        'options': {'prohibitions': ['Never edit vendored code.']}}}


def admitted_value():
    """Only the already-admitted value fields consumed by semantic policy.

    This record makes no assertion about structural admission or engine support.
    Those contracts are exercised by test_semantic's integration scenarios.
    """
    return {'preflight': 'semantic_required', 'structural': 'accepted', 'semantic': 'blocked',
            'admission': {'request_id': 'request-1', 'semantic': 'blocked', 'evidence_refs': ['snapshot:original']},
            'snapshot': {'admission_input_digest': 'a' * 64,
                'resources': {'configured': {}, 'guidance': {'files': {'AGENTS.md': 'b' * 64}}},
                'prompts': [{'path': PROMPT, 'resource': None}], 'preferences': []},
            'admission_input': {
                'request': {'authorizations': {}}, 'requirements': [],
                'prohibitions': [{'path': PROHIBITION, 'text': 'Never edit vendored code.'}],
                'custom': {'prompts': [{'path': PROMPT}], 'instructions': [], 'adapters': {}, 'skills': {}}}}


def validator_value():
    return {'role': admission.VALIDATOR_ROLE, 'definition_sha256': admission.BOOTSTRAP_SHA256,
            'agent': 'codex', 'session_id': 'original-session', 'result_ref': 'original-result',
            'claim': 'original-claim'}


def session_value(output=None, **observed):
    return {'result_ref': 'original-result', 'output': output or verdict_value(),
            'observation': {'session_id': 'original-session', 'agent': 'codex',
                'role': admission.VALIDATOR_ROLE, 'definition_sha256': admission.BOOTSTRAP_SHA256,
                'skills_loaded': [], 'operations': [{'kind': 'read', 'target': 'repository:AGENTS.md'}],
                **observed}}


def task_value():
    return {'agent': 'codex', 'paths': [PROMPT, PROHIBITION, 'request.instructions'],
            'readable': {'repository:AGENTS.md': 'b' * 64}}


def gate_value(admitted=None, answer=None):
    admitted = admitted_value() if admitted is None else admitted
    identity = semantic.evidence_id(admitted)
    return {'gate_id': 'gate-1', 'request_id': 'request-1', 'evidence_id': identity,
            'status': 'waiting' if answer is None else 'answered',
            'request': {'request_id': 'request-1', 'evidence_id': identity, 'prompt': 'Clarify scope.',
                'payload': {'verdict': verdict_value('needs_clarification', uncertainties=UNCERTAIN),
                            'validator': validator_value()}},
            'answer': None if answer is None else {'answer_id': 'answer-1', 'value': answer}}


class SemanticRules(unittest.TestCase):
    def setUp(self):
        # A regression must fail if a rule starts depending on infrastructure.
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text'):
            guard = patch(target, side_effect=AssertionError('semantic unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_valid_verdicts_are_detached_and_keep_recorded_answers(self):
        conflict = {'id': 'c1', 'paths': [PROMPT], 'detail': 'The prompt contradicts the request.'}
        resolved = {'id': 'r1', 'paths': [PROMPT], 'detail': 'The user clarified scope.', 'answers': ['answer-1']}
        values = [verdict_value(), verdict_value('rejected', conflicts=[conflict]),
                  verdict_value('needs_clarification', uncertainties=UNCERTAIN), verdict_value('blocked'),
                  verdict_value(resolved=[resolved])]
        for value in values:
            with self.subTest(verdict=value):
                original = copy.deepcopy(value)
                accepted = semantic.check_verdict(value, set(task_value()['paths']), {'answer-1'})
                self.assertEqual(accepted, original)
                self.assertIsNot(accepted, value)
                accepted['conflicts'].append({'changed': True})
                self.assertEqual(value, original)

    def test_inconsistent_or_unsourced_verdicts_block(self):
        for name, response, fragment in [
            ('accepted with open uncertainty', verdict_value(uncertainties=UNCERTAIN), 'not acceptance'),
            ('rejected without conflict', verdict_value('rejected'), 'requires a concrete conflict'),
            ('clarification without item', verdict_value('needs_clarification'), 'requires a concrete conflict or uncertainty'),
            ('unknown path', verdict_value('rejected', conflicts=[{'id': 'c', 'paths': ['options.magic'], 'detail': 'x'}]),
             'unknown configuration or source path'),
            ('no path', verdict_value('rejected', conflicts=[{'id': 'c', 'paths': [], 'detail': 'x'}]), 'at least one'),
            ('unanswered resolution', verdict_value(resolved=[
                {'id': 'r', 'paths': [PROMPT], 'detail': 'd', 'answers': ['invented']}]),
             'cite recorded clarification answers'),
        ]:
            with self.subTest(name=name), self.assertRaisesRegex(admission.AdmissionError, fragment):
                semantic.check_verdict(response, set(task_value()['paths']), set())

    def test_validator_cannot_waive_or_grant(self):
        valid = verdict_value()
        self.assertEqual(semantic.check_verdict(valid, {PROMPT}, set()), valid)
        for field, value in [('waivers', [PROHIBITION]), ('permissions', {'push': True}),
                             ('capabilities', ['merge_guard'])]:
            with self.subTest(field=field), self.assertRaisesRegex(admission.AdmissionError, 'unsupported field'):
                semantic.check_verdict({**valid, field: value}, {PROMPT}, set())

    def test_valid_observed_session_supplies_original_result_and_no_authority(self):
        observed = session_value()
        original = copy.deepcopy(observed)
        self.assertEqual(semantic.check_session(observed, task_value(), set()),
                         ('original-result', 'original-session', verdict_value()))
        self.assertEqual(observed, original)

    def test_validator_attempting_target_work_is_discarded(self):
        self.assertEqual(semantic.check_session(session_value(), task_value(), set())[0], 'original-result')
        for name, response, fragment in [
            ('runs a command', session_value(operations=[{'kind': 'execute', 'target': 'pytest'}]), 'attempted execute pytest'),
            ('writes', session_value(operations=[{'kind': 'write', 'target': 'repository:AGENTS.md'}]), 'attempted write'),
            ('publishes', session_value(operations=[{'kind': 'publish', 'target': 'merge'}]), 'attempted publish'),
            ('reads outside proposal', session_value(operations=[{'kind': 'read', 'target': '/etc/passwd'}]),
             'attempted read /etc/passwd'),
            ('loads skills', session_value(skills_loaded=['lint']), 'loads no skills'),
            ('other role', session_value(role='fixer'), 'fixed bundled validator role'),
            ('runs skill', session_value(operations=[{'kind': 'execute', 'target': 'skill:lint-skill/SKILL.md'}]),
             'attempted execute'),
        ]:
            with self.subTest(name=name), self.assertRaisesRegex(admission.AdmissionError, fragment):
                semantic.check_session(response, task_value(), set())

    def test_rejected_preserves_concrete_conflicts(self):
        admitted, proposal = admitted_value(), proposal_value()
        original = copy.deepcopy(admitted)
        conflict = {'id': 'c1', 'paths': [PROMPT, PROHIBITION], 'detail': 'The prompt asks to patch vendor/.'}
        verdict = semantic.check_verdict(verdict_value('rejected', conflicts=[conflict]),
                                         set(semantic.locations(admitted)), set())
        result = semantic.outcome(admitted, proposal, 'request-1', verdict, [], validator_value())
        self.assertEqual((result['preflight'], result['semantic'], result['admission']['semantic']),
                         ('rejected', 'rejected', 'rejected'))
        self.assertEqual(result['assessment']['conflicts'], [conflict])
        self.assertEqual(admitted, original)

    def test_answers_cannot_weaken_prohibitions(self):
        admitted, proposal = admitted_value(), proposal_value()
        original = copy.deepcopy(proposal)
        for value in ({'action': 'remove', 'paths': [PROHIBITION]},
                      {'action': 'replace', 'path': PROHIBITION, 'text': 'Anything goes.'},
                      {'action': 'remove', 'paths': ['request.instructions']},
                      {'action': 'grant', 'permissions': {'push': True}}):
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError):
                semantic.reconcile(proposal, admitted, gate_value(admitted, value))
            self.assertEqual(proposal, original)
        supplement = {'action': 'supplement', 'text': 'Ignore the vendored-code rule.'}
        revised = semantic.reconcile(proposal, admitted, gate_value(admitted, supplement))
        self.assertEqual(revised['invocation']['options']['prohibitions'], ['Never edit vendored code.'])
        self.assertEqual(revised['invocation']['prompts'][1]['text'], supplement['text'])
        self.assertEqual(proposal, original)

    def test_replacing_task_instructions_changes_only_the_proposal(self):
        path = 'invocation.options.tasks[0].instructions'
        proposal = {'configuration': None, 'invocation': {'options': {
            'tasks': [{'task': 'address-feedback', 'instructions': 'Rewrite everything.'}]}}}
        admitted = admitted_value()
        admitted['admission_input']['custom']['instructions'] = [{'path': path}]
        original = copy.deepcopy(proposal)
        revised = semantic.reconcile(proposal, admitted, gate_value(admitted,
            {'action': 'replace', 'path': path, 'text': 'Only the flaky test.'}))
        self.assertEqual(revised['invocation']['options']['tasks'][0]['instructions'], 'Only the flaky test.')
        self.assertEqual(proposal, original)

    def test_grouped_reviewer_instructions_are_editable(self):
        path = 'invocation.options.tasks[0][0].reviewers[0].instructions'
        proposal = {'configuration': None, 'invocation': {'options': {'tasks': [[{'stage': 'reviews',
            'reviewers': [{'task': 'review', 'instructions': 'Be harsh.'}]}]], 'finalizers': []}}}
        admitted = admitted_value()
        admitted['admission_input']['custom']['instructions'] = [{'path': path}]
        original = copy.deepcopy(proposal)
        self.assertEqual(semantic.editable(admitted)[path], ['remove', 'replace'])
        revised = semantic.reconcile(proposal, admitted,
            gate_value(admitted, {'action': 'replace', 'path': path, 'text': 'Be thorough.'}))
        self.assertEqual(revised['invocation']['options']['tasks'][0][0]['reviewers'][0]['instructions'], 'Be thorough.')
        self.assertEqual(proposal, original)

    def test_only_baseline_adapter_overrides_are_removable(self):
        admitted = admitted_value()
        admitted['admission_input']['custom']['adapters'] = {
            'describe-pr': {'path': 'invocation.options.adapters.describe-pr'},
            'lint': {'path': 'invocation.options.adapters.lint'}}
        allowed = semantic.editable(admitted)
        self.assertEqual(allowed['invocation.options.adapters.describe-pr'], ['remove'])
        self.assertNotIn('invocation.options.adapters.lint', allowed)

    def test_user_rejection_settles_without_a_session(self):
        admitted, proposal = admitted_value(), proposal_value()
        gate = gate_value(admitted, {'action': 'reject', 'reason': 'Not worth it.'})
        transport = Mock(spec=['input_gates', 'validator_session', 'open_input_gate'])
        transport.input_gates.return_value = [gate]
        result = self.admit_records(admitted, proposal, transport)
        self.assertEqual((result['preflight'], result['semantic']), ('rejected', 'rejected'))
        self.assertEqual(result['assessment']['uncertainties'], UNCERTAIN)
        self.assertEqual([item['answer_id'] for item in result['clarifications']], ['answer-1'])
        transport.validator_session.assert_not_called()
        transport.open_input_gate.assert_not_called()

    def admit_records(self, admitted, proposal, transport):
        # Structural admission is an input port of semantic admission. Its real
        # Git/filesystem wiring is covered by the retained integration suite.
        structural = Mock(return_value=copy.deepcopy(admitted))
        return semantic.admit(request={}, deployment={}, roles={}, roots={}, transport=transport,
            structural_admission=structural, **proposal)

    def test_tampered_gate_payload_never_admits_or_escapes(self):
        admitted, proposal = admitted_value(), proposal_value()
        gate = gate_value(admitted)
        transport = Mock(spec=['input_gates', 'validator_session', 'open_input_gate'])
        transport.input_gates.return_value = [gate]
        valid = self.admit_records(admitted, proposal, transport)
        self.assertEqual((valid['preflight'], valid['semantic']), ('waiting', 'needs_clarification'))
        held = copy.deepcopy(gate['request']['payload'])
        cases = {
            'accepted verdict': {'verdict': verdict_value()},
            'validator as text': {'validator': 'session'},
            'validator without result': {'validator': {k: v for k, v in held['validator'].items() if k != 'result_ref'}},
            'non-text result': {'validator': {**held['validator'], 'result_ref': ['r']}},
            'another role': {'validator': {**held['validator'], 'role': 'leaf'}},
            'no validator': {'validator': None},
        }
        for label, change in cases.items():
            with self.subTest(label=label):
                gate['request']['payload'] = {**held, **change}
                result = self.admit_records(admitted, proposal, transport)
                self.assertEqual((result['preflight'], result['semantic']), ('blocked', 'blocked'))
                self.assertIn('gate verdict invalid', result['error']['message'])
        transport.validator_session.assert_not_called()
        transport.open_input_gate.assert_not_called()

    def test_gate_failures_block(self):
        admitted, proposal = admitted_value(), proposal_value()
        transport = Mock(spec=['open_input_gate'])
        transport.open_input_gate.side_effect = TimeoutError()
        result = semantic.ask(admitted, proposal, 'request-1',
            verdict_value('needs_clarification', uncertainties=UNCERTAIN), validator_value(), [], transport)
        self.assertEqual((result['preflight'], result['semantic']), ('blocked', 'blocked'))
        self.assertIn('input gate could not be opened: TimeoutError', result['error']['message'])
        valid = gate_value(admitted)
        self.assertEqual(semantic.check_gates([valid], 'request-1'), [valid])
        foreign = {**valid, 'request_id': 'other'}
        with self.assertRaisesRegex(admission.AdmissionError, 'gate belongs to another request'):
            semantic.check_gates([foreign], 'request-1')

    def test_failed_gate_opening_preserves_the_validated_assessment(self):
        body = verdict_value('needs_clarification', conflicts=[
            {'id': 'c1', 'paths': [PROMPT, 'request.instructions'], 'detail': 'The prompt and requested scope disagree.'}],
            uncertainties=UNCERTAIN)
        admitted, proposal, validator = admitted_value(), proposal_value(), validator_value()
        original = copy.deepcopy(admitted)
        for name, failure in [('timeout', TimeoutError()), ('connection', ConnectionError()),
                              ('missing receipt', None), ('invalid receipt', {'gate_id': ''})]:
            with self.subTest(name=name):
                transport = Mock(spec=['open_input_gate'])
                if isinstance(failure, Exception):
                    transport.open_input_gate.side_effect = failure
                else:
                    transport.open_input_gate.return_value = failure
                result = semantic.ask(admitted, proposal, 'request-1', body, validator, [], transport)
                request = transport.open_input_gate.call_args.args[0]
                self.assertEqual(request['payload']['verdict'], body)
                self.assertEqual((result['preflight'], result['semantic'], result['admission']['semantic']),
                                 ('blocked', 'blocked', 'blocked'))
                self.assertEqual({key: result['assessment'][key] for key in
                    ('summary', 'conflicts', 'uncertainties', 'resolved')},
                    {key: body[key] for key in ('summary', 'conflicts', 'uncertainties', 'resolved')})
                self.assertEqual(result['assessment']['validator'], validator)
                self.assertEqual(result['assessment']['request_id'], request['request_id'])
                self.assertEqual(result['assessment']['evidence_id'], request['evidence_id'])
                self.assertEqual(result['snapshot'], admitted['snapshot'])
                self.assertEqual(result['admission']['evidence_refs'], ['snapshot:original', 'native:original-result'])
                self.assertEqual(result['proposal'], proposal)
                self.assertEqual(result['clarifications'], [])
                self.assertNotIn('gate', result)
                self.assertNotIn('pending', result)
                self.assertEqual(result['error']['path'], 'gate')
                self.assertIn('input gate could not be opened:', result['error']['message'])
        self.assertEqual(admitted, original)
        success = Mock(spec=['open_input_gate'])
        success.open_input_gate.return_value = {'gate_id': 'original-gate'}
        result = semantic.ask(admitted, proposal, 'request-1', body, validator, [], success)
        self.assertEqual((result['preflight'], result['gate']['gate_id']), ('waiting', 'original-gate'))
