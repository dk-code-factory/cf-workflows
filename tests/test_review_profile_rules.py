"""Custom incoming-review pass profiles use literal roles, inputs and observations."""
import hashlib
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_review, semantic
from cf_workflows import dk_pr_fix as preflight

PASSES = ('toolkit', 'standards', 'spec')
NAMES = ['code-review-ad-' + name for name in PASSES]


def profile(**changed):
    """One independent required reviewer selection per custom pass."""
    adapters = {name: {'kind': 'review', 'definition': 'reviewer', 'writes': False,
                       'assignment': changed.get(name, 'Execute only the ' + name[len('code-review-ad-'):]
                                                 + ' pass of code-review-ad. Do not coordinate or run other passes.')}
                for name in NAMES}
    return {'options': {'tasks': [{'stage': 'reviews'}], 'reviewers': [list(NAMES)], 'adapters': adapters}}


class ProfileRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('review profile rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def prepared(self, invocation=None):
        roles_bytes = {role + '.yaml': f'name: "{role}"\ndescription: "Role"\ninstructions: "Review the assignment."\n'.encode()
                       for role in admission.ADMITTED_ROLES}
        roles = {role: {'root': 'roles', 'path': role + '.yaml',
                        'sha256': hashlib.sha256(roles_bytes[role + '.yaml']).hexdigest()}
                 for role in admission.ADMITTED_ROLES}
        roots = {'repository': '/unit/repository', 'roles': '/unit/roles'}
        deployment = {'controller': {'run-timeout': '2h'},
            'execution': {'mode': 'container', 'image': 'fixture/helper@sha256:' + 'a' * 64},
            'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}}
        checks = admission._prepare_checks(
            {'pr': 'https://github.com/owner/repo/pull/7', 'instructions': 'Review this PR.', 'logical_run': 'review_profile'},
            None, profile() if invocation is None else invocation, deployment, roles, roots, dk_pr_review.DEFAULTS)
        try:
            demand = next(checks)
            while True:
                if demand[0] in ('roles', 'resources'):
                    reader = admission._role_checks if demand[0] == 'roles' else admission._resource_checks
                    reads = reader(demand[1], roots, demand[2])
                    try:
                        asset = next(reads)
                        while True:
                            asset = reads.send(roles_bytes[asset[1]])
                    except StopIteration as done:
                        response = done.value
                elif demand[0] == 'guidance':
                    response = {'files': {}, 'symlinks': {}}
                else:
                    self.assertEqual(demand[0], 'bootstrap')
                    response = {'role': admission.VALIDATOR_ROLE, 'sha256': 'f' * 64, 'structural': 'accepted',
                                'semantic': None, 'bootstrap': True, 'skills': [], 'prompts': []}
                demand = checks.send(response)
        except StopIteration as done:
            return done.value

    def test_profile_projects_exactly_its_parallel_passes_without_authority(self):
        prepared = self.prepared()
        self.assertIsNone(preflight._constraints({'snapshot': preflight.prepared_snapshot(prepared)},
                                                'review', dk_pr_review.WORKFLOW))
        projected = preflight.prepared_projection(prepared)
        inputs = projected['inputs']
        self.assertEqual((inputs['tasks'], inputs['finalizers'], inputs['reviewers']),
                         ([{'stage': 'reviews'}], [], [NAMES]))
        self.assertEqual(set(inputs['adapters']), set(NAMES))
        for name in NAMES:
            self.assertEqual(inputs['adapters'][name]['assignment'], profile()['options']['adapters'][name]['assignment'])
            self.assertEqual((inputs['adapters'][name]['definition'], inputs['adapters'][name]['writes']), ('reviewer', False))
        self.assertFalse(any(inputs['permissions'].values()))
        self.assertEqual(projected['request_document']['authorizations'], {})
        self.assertFalse({'prompts', 'policy'} & set(inputs))
        self.assertTrue(all(task['required'] for task in prepared['tasks']))

    def test_changed_pass_assignment_leaves_sibling_inputs_untouched(self):
        first = preflight.prepared_projection(self.prepared())['inputs']
        instruction = 'Execute only the spec pass against the linked issue.'
        changed = preflight.prepared_projection(self.prepared(profile(**{NAMES[2]: instruction})))['inputs']
        self.assertEqual(changed['adapters'][NAMES[2]]['assignment'], instruction)
        for name in NAMES[:2]:
            self.assertEqual(changed['adapters'][name], first['adapters'][name])
        self.assertEqual(changed['reviewers'], first['reviewers'])

    def test_reviewer_schema_rejects_writers_reserved_roles_and_malformed_assignment(self):
        adapter = profile()['options']['adapters'][NAMES[0]]
        self.assertEqual(admission.check_adapter(NAMES[0], adapter, 'profile')['definition'], 'reviewer')
        for changes, message in (({'writes': True}, 'reviewers cannot write'),
                                  ({'definition': admission.VALIDATOR_ROLE}, 'reserved'),
                                  ({'assignment': ''}, 'nonempty'), ({'writes': 1}, 'boolean')):
            with self.subTest(changes=changes), self.assertRaisesRegex(admission.AdmissionError, message):
                admission.check_adapter(NAMES[0], {**adapter, **changes}, 'profile')

    def test_configured_briefs_are_not_silently_dropped_from_unmounted_adapters(self):
        snapshot = preflight.prepared_snapshot(self.prepared())
        self.assertIsNone(preflight._constraints({'snapshot': snapshot}, 'review', dk_pr_review.WORKFLOW))
        snapshot['plan']['tasks'][0]['resources'] = ['configuration:passes/toolkit.md']
        self.assertEqual(preflight._constraints({'snapshot': snapshot}, 'review', dk_pr_review.WORKFLOW)[0],
                         'options.adapters.code-review-ad-toolkit.resources')

    def task(self):
        return {'agent': 'selected', 'paths': ['invocation.options.adapters.' + name for name in NAMES],
                'readable': {'repository:AGENTS.md': 'b' * 64}}

    def session(self, **observed):
        return {'result_ref': 'result-profile',
                'output': {'verdict': 'accepted', 'summary': 'The profile respects the request.',
                           'conflicts': [], 'uncertainties': [], 'resolved': []},
                'observation': {'session_id': 'session-profile', 'agent': 'selected',
                    'role': admission.VALIDATOR_ROLE, 'definition_sha256': admission.BOOTSTRAP_SHA256,
                    'skills_loaded': [], 'operations': [{'kind': 'read', 'target': 'repository:AGENTS.md'}], **observed}}

    def test_assessing_a_pass_profile_loads_no_supplied_skill_and_needs_observed_reads(self):
        session, task = self.session(), self.task()
        self.assertEqual(semantic.check_session(session, task, [])[2]['verdict'], 'accepted')
        for changed, path in (({'skills_loaded': ['code-review-ad']}, 'validator.observation.skills_loaded'),
                               ({'operations': None}, 'validator.observation.operations')):
            with self.subTest(changed=changed), self.assertRaises(admission.AdmissionError) as raised:
                semantic.check_session(self.session(**changed), task, [])
            self.assertEqual(raised.exception.path, path)

    def test_rejected_pass_evidence_names_a_concrete_selected_profile_subject(self):
        session, task = self.session(), self.task()
        path = 'invocation.options.adapters.code-review-ad-toolkit'
        session['output'].update(verdict='rejected', conflicts=[{'id': 'writer', 'paths': [path],
                                                               'detail': 'Asks the reviewer to edit source.'}])
        checked = semantic.check_session(session, task, [])[2]
        self.assertEqual(checked['conflicts'][0]['paths'], [path])
        session['output']['conflicts'][0]['paths'] = ['invocation.options.adapters.foreign-pass']
        with self.assertRaises(admission.AdmissionError):
            semantic.check_session(session, task, [])
