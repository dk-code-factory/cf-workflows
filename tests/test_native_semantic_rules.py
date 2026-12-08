"""Native-control semantic shape and edit rules over acquired value records.

Public entry wiring, durable Q/F reassessment and SQLite reuse remain integration
checks. These direct rules confer no execution or native evidence.
"""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import acceptance, admission, dk_pr_fix, reviewers, semantic


REQUEST = {'pr': 'https://github.com/owner/repo/pull/7', 'instructions': 'Review the exact original scope.'}
PATH = 'invocation.options.reviewers[0].agent'


def semantic_values(selected):
    """Construct parsed/source-admitted values and call the actual plan projector."""
    roles = {role: {'root': 'installation', 'path': 'workflows/agents/' + role + '.yaml',
                    'sha256': str(index + 1) * 64} for index, role in enumerate(admission.ADMITTED_ROLES)}
    adapters = {'review': admission.check_adapter('review', {'kind': 'review', 'writes': False,
        'definition': 'reviewer', 'assignment': 'Independently review the supplied scope.'}, 'baseline.review'),
        'address-feedback': admission.check_adapter('address-feedback', {'kind': 'task', 'writes': True,
        'definition': 'fixer', 'assignment': 'Address feedback.'}, 'baseline.address-feedback')}
    options = {name: {'value': copy.deepcopy(value), 'source': 'invocation'} for name, value in
        {'tasks': [{'stage': 'reviews'}], 'finalizers': [], 'reviewers': selected,
         'requirements': [], 'prohibitions': [], 'adapters': {}}.items()}
    tasks, stages = admission.build_plan(options, adapters, roles, {}, {}, {'invocation': 'invocation'})
    custom = {'prompts': [], 'policy_text': [], 'instructions': [], 'adapters': [], 'skills': []}
    controlled = [task['id'] for task in tasks if 'agent' in task]
    if controlled: custom['native_controls'] = controlled
    record = {'scopes': [], 'original': admission.resolve_request(REQUEST),
        'config': {'revision': None, 'digest': 'a' * 64},
        'runtime': {'digest': 'b' * 64}, 'catalog': roles, 'resources': {},
        'options': options, 'effective_permissions': {}, 'tasks': tasks, 'stages': stages,
        'prompts': [], 'preferences': [], 'custom_adapters': [], 'adapters': adapters, 'limits': {},
        'custom': custom, 'validator': {'role': admission.VALIDATOR_ROLE, 'definition_sha256': admission.BOOTSTRAP_SHA256},
        'invocation': {'options': {'reviewers': copy.deepcopy(selected)}}, 'locations': {'invocation': 'invocation'},
        'guidance': {'files': {'AGENTS.md': 'c' * 64}}, 'skills': {}, 'semantic_required': bool(controlled)}
    capabilities = {'bindings': {'validator': {'provider': 'unit-provider'}}}
    admitted = admission._finish(record, capabilities)
    proposal = {'configuration': None, 'invocation': copy.deepcopy(record['invocation'])}
    return admitted, proposal


class GateReadReached(BaseException):
    """Supported native-only input reached the first gate observation."""


class StructuralRead:
    """Read port returning an independently structurally admitted value."""
    def __init__(self, admitted):
        self.admitted = admitted
        self.reads = 0

    def structural_admission(self, **arguments):
        self.reads += 1
        return copy.deepcopy(self.admitted)

    def input_gates(self, request_id):
        raise GateReadReached()

    def validator_session(self, task):
        raise AssertionError('assessment before custom-input rejection')


class NativeSemanticRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('native semantic rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_empty_agent_and_absence_preserve_independence_and_default_shape(self):
        default, _ = semantic_values(['review'])
        self.assertEqual((default['preflight'], default['semantic']), ('admitted', None))
        self.assertEqual(set(default['snapshot']['custom']), {'prompts', 'policy_text', 'instructions', 'adapters', 'skills'})
        self.assertNotIn('native_controls', default['admission_input']['custom'])
        self.assertTrue(all('agent' not in t for t in default['snapshot']['plan']['tasks']))
        empty, proposal = semantic_values([{'task': 'review', 'agent': {}}])
        self.assertEqual(empty['preflight'], 'semantic_required')
        self.assertEqual(empty['snapshot']['plan']['tasks'][0]['id'], default['snapshot']['plan']['tasks'][0]['id'])
        self.assertEqual(empty['admission_input']['custom']['native_controls'][0]['requested'], {})
        self.assertEqual(len(acceptance.units(empty)), 1)
        final = semantic.outcome(empty, proposal, empty['admission']['request_id'], {'verdict': 'accepted',
            'summary': 'Assessment accepted.', 'conflicts': [], 'uncertainties': [], 'resolved': []}, [])
        self.assertEqual((final['preflight'], final['semantic']), ('blocked', 'accepted'))
        self.assertEqual(final['error']['path'], 'custom.native_controls')
        self.assertEqual(semantic_values(['review'])[0], default)

    def test_model_control_characters_refuse_before_assessment_without_changing_valid_defaults(self):
        for code in [127, *range(128, 160), *range(32)]:
            with self.subTest(code=code), self.assertRaises(admission.AdmissionError) as failure:
                reviewers.check_options('dk-pr-reviewers-run', {'reviewers': [
                    {'task': 'review', 'agent': {'model': 'm' + chr(code) + 'x'}}]})
            self.assertEqual(failure.exception.path, 'options.reviewers[0].agent.model')
        selected = [{'task': 'review', 'agent': {'model': 'valid-model_1.2'}}]
        self.assertEqual(reviewers.check_options('dk-pr-reviewers-run', {'reviewers': selected})['reviewers']['value'], selected)
        valid, _ = semantic_values(selected)
        self.assertEqual(valid['admission_input']['custom']['native_controls'][0]['requested'], {'model': 'valid-model_1.2'})
        for selected in (['review'], [{'task': 'review', 'agent': {}}]):
            self.assertEqual(reviewers.check_options('dk-pr-reviewers-run', {'reviewers': selected})['reviewers']['value'], selected)

    def test_closed_agent_and_nonreview_selection_shapes_refuse(self):
        for agent in [None, [], {'provider': 'claude'}, {'model': ''}, {'model': '${{ inputs.model }}'},
                      {'reasoning_effort': 'invented'}, {'model': 'ok', 'temperature': 0}]:
            with self.subTest(agent=agent), self.assertRaises(admission.AdmissionError):
                reviewers.check_options('dk-pr-reviewers-run', {'reviewers': [{'task': 'review', 'agent': agent}]})
        for call in [{'task': 'address-feedback', 'agent': {}}, {'stage': 'reviews', 'agent': {}},
                     {'task': 'review', 'native_controls': []}]:
            with self.subTest(call=call), self.assertRaises(admission.AdmissionError): semantic_values([call])
        admitted, _ = semantic_values([{'task': 'review', 'agent': {}}])
        self.assertEqual(admitted['preflight'], 'semantic_required')

    def test_other_custom_inputs_refuse_before_any_session_or_gate(self):
        admitted, _ = semantic_values([{'task': 'review', 'agent': {}}])
        # Package/role observations are already validated upstream reads. The
        # real public wrappers and their custom=False check execute unchanged.
        def check(value, invocation):
            port = StructuralRead(value)
            result = reviewers.preflight('dk-pr-reviewers-run', request=REQUEST, deployment={},
                repository=Path('/unit/repository'), home=Path('/unit/state'), install=Path('/unit/install'),
                options={'reviewers': [{'task': 'review', 'agent': {}}]}, invocation=invocation, transport=port)
            self.assertEqual(port.reads, 1)
            return result
        with patch.object(dk_pr_fix, 'verify_preflight_installation', return_value='d' * 64), \
                patch.object(dk_pr_fix, 'role_catalog', return_value=admitted['snapshot']['resources']['roles']), \
                patch.object(Path, 'is_dir', return_value=True), \
                patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, **kwargs: path):
            with self.assertRaises(GateReadReached): check(admitted, None)
            cases = [('prompts', ['extra'], {'prompts': [
                {'id': 'extra', 'slot': 'additional', 'text': 'Unrelated custom text.'}]}),
                ('policy_text', ['invocation'], {'options': {'requirements': ['Additional free-text policy.']}})]
            for field, value, invocation in cases:
                changed = copy.deepcopy(admitted)
                changed['snapshot']['custom'][field] = value
                result = check(changed, invocation)
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', 'custom'))

    def test_current_tuple_role_request_and_siblings_are_independently_bound(self):
        selection = [[{'task': 'review', 'agent': {'model': 'one'}}, {'task': 'review', 'agent': {'model': 'two'}}]]
        first, _ = semantic_values(selection); original = acceptance.units(first)
        self.assertEqual(len(original), 2)
        selection[0][0]['agent']['model'] = 'changed'
        changed, _ = semantic_values(selection); current = acceptance.units(changed)
        self.assertNotEqual(original[0]['key'], current[0]['key'])
        self.assertEqual(original[1]['key'], current[1]['key'])
        self.assertEqual([t['id'] for t in first['snapshot']['plan']['tasks']],
                         [t['id'] for t in changed['snapshot']['plan']['tasks']])
        altered = copy.deepcopy(changed)
        altered['admission_input']['custom']['native_controls'][0]['definition_sha256'] = '0' * 64
        self.assertNotEqual(acceptance.units(altered)[0]['key'], current[0]['key'])
        self.assertEqual(acceptance.units(altered)[1]['key'], current[1]['key'])
        moved = copy.deepcopy(changed)
        moved['admission_input']['request']['original_instructions'] += ' New independent requirement.'
        self.assertTrue(all(x['key'] != y['key'] for x, y in zip(acceptance.units(moved), current)))
        # Role content is shared adapter context; a new role changes both units.
        role_changed = copy.deepcopy(changed)
        role_changed['snapshot']['resources']['roles']['reviewer']['sha256'] = 'f' * 64
        self.assertTrue(all(x['key'] != y['key'] for x, y in zip(acceptance.units(role_changed), current)))

    def test_native_assignment_has_closed_subjects_no_skills_and_no_publication(self):
        admitted, _ = semantic_values([{'task': 'review', 'agent': {'model': 'one'}}])
        [control] = admitted['admission_input']['custom']['native_controls']
        [task] = admitted['snapshot']['plan']['tasks']
        self.assertEqual(control, {'task': task['id'], 'adapter': 'review', 'path': PATH, 'definition': 'reviewer',
            'definition_sha256': task['definition_sha256'], 'requested': {'model': 'one'}, 'selected_skill': None})
        assignment = semantic.assignment(admitted, admitted['admission']['request_id'], [],
            {'subjects': acceptance.units(admitted), 'reused': []})
        self.assertEqual(assignment['subjects'], [PATH])
        self.assertEqual(assignment['skills'], [])
        self.assertFalse(assignment['publication'])
        self.assertEqual(assignment['input'], admitted['admission_input'])

    def test_nested_qf_replace_or_authority_edits_cannot_change_requested_controls(self):
        admitted, proposal = semantic_values([{'task': 'review', 'agent': {'model': 'one'}}])
        original = copy.deepcopy(proposal)
        self.assertEqual(semantic.editable(admitted), {PATH: ['remove']})
        revised = semantic.reconcile(proposal, admitted, {'answer': {'answer_id': 'remove-control',
            'value': {'action': 'remove', 'paths': [PATH]}}})
        self.assertEqual(revised['invocation']['options']['reviewers'], [{'task': 'review'}])
        for edit in ({'action': 'replace', 'path': PATH + '.model', 'text': 'another'},
                     {'action': 'replace', 'path': PATH, 'text': 'another'},
                     {'action': 'remove', 'paths': [PATH + '.model']},
                     {'action': 'remove', 'paths': ['permissions.push']},
                     {'action': 'remove', 'paths': ['request.authorizations.push']}):
            with self.subTest(edit=edit), self.assertRaisesRegex(admission.AdmissionError, 'not a supported change'):
                semantic.reconcile(proposal, admitted, {'answer': {'answer_id': 'bad-replacement', 'value': edit}})
        self.assertEqual(proposal, original)

    def test_partial_override_removal_keeps_remaining_occurrence_identity(self):
        selected = [{'task': 'review', 'agent': {'model': 'one'}}, {'task': 'review', 'agent': {'model': 'two'}}]
        admitted, proposal = semantic_values(selected)
        revised = semantic.reconcile(proposal, admitted, {'answer': {'answer_id': 'remove-first',
            'value': {'action': 'remove', 'paths': [PATH]}}})
        current, _ = semantic_values(revised['invocation']['options']['reviewers'])
        self.assertEqual([t['id'] for t in current['snapshot']['plan']['tasks']], ['task_1', 'task_2'])
        self.assertEqual([c['path'] for c in current['admission_input']['custom']['native_controls']],
                         ['invocation.options.reviewers[1].agent'])
        self.assertEqual(len(acceptance.units(current)), 1)
