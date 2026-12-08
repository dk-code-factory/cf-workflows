"""Incoming review selection, ownership, authority and outcomes with literal records."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (installed helper import path only)
from cf_workflows import admission, dk_pr_review
from cf_workflows import dk_pr_fix as preflight
from prfix import app, capture
from prfix.core import identity
from prfix.prepare import prepare

PR_URL = 'https://github.com/owner/repo/pull/7'
PR = identity(PR_URL)
HEAD, BASE = 'a' * 40, 'b' * 40
GRANT = {'request_id': 'review-1', 'instruction': 'Publish this verified review.', 'source': 'chat:1'}


def adapter_values():
    return {name: copy.deepcopy(admission.BASELINE_ADAPTERS[name])
            for name in ('read-feedback', 'review', 'simplify', 'address-feedback', 'reply-feedback')}


def snapshot_value():
    return {'plan': {'tasks': [{'adapter': 'review', 'kind': 'review', 'writes': False,
                              'resources': [], 'path': 'invocation.options.reviewers'}],
                     'stages': [{'kind': 'reviews'}]},
            'prompts': [], 'preferences': [], 'permissions': {},
            'request': {'pr': PR_URL, 'logical_run': 'review_literal', 'authorizations': {}}}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('review rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class PreparationRules(IsolatedRules):
    def compile(self, **changes):
        controls = {'tasks': ['read-feedback', {'stage': 'reviews'}], 'finalizers': [],
                    'reviewers': [['review', 'simplify']], 'adapters': adapter_values(),
                    'settings': {}, 'resources': [], 'turns': 8, 'mode': 'review',
                    'limits': {'review_cycles': 1}, **changes}
        with patch.object(Path, 'resolve', lambda path, **kwargs: path), \
                patch('prfix.prepare.state_directory'), patch('prfix.prepare.Ledger'), \
                patch('prfix.prepare._helper_manifest', return_value={}), \
                patch('prfix.capture.capture', return_value={'author_id': 2, 'actor_id': 1}), \
                patch('prfix.capture.resource_digests', return_value={}), \
                patch('prfix.prepare.artifact', side_effect=lambda root, plan: plan):
            return prepare(Path('/unit/repository'),
                {'pr': PR_URL, 'instructions': 'Review this PR.', 'authorizations': {}},
                controls, 'execution', Mock(), {role: b'literal role' for role in admission.ADMITTED_ROLES})['plan']

    def test_review_compiles_independent_verification_without_fixes_or_writes(self):
        plan = self.compile()
        self.assertEqual([task['id'] for task in plan['tasks'] if task['kind'] == 'verification'],
                         ['finding_verification'])
        self.assertFalse(any(task['writes'] or task['kind'] == 'fix' for task in plan['tasks']))
        self.assertTrue(all(stage['fix'] is False for stage in plan['stages']))
        self.assertEqual(self.compile(permissions={'post_findings': True})['options']['permissions'],
                         {'post_findings': True})

    def test_review_rejects_writers_nonreview_stages_and_branch_publication_permissions(self):
        for tasks, message in ((['address-feedback', {'stage': 'reviews'}], 'cannot write'),
                               ([{'stage': 'reviews'}, {'stage': 'publication'}], 'task and reviewer stages'),
                               ([{'stage': 'responses'}, {'stage': 'reviews'}], 'task and reviewer stages'),
                               ([{'stage': 'reviews'}, {'stage': 'ci'}], 'task and reviewer stages'),
                               (['read-feedback'], 'requires a selected reviewer stage')):
            with self.subTest(tasks=tasks), self.assertRaisesRegex(ValueError, message):
                self.compile(tasks=tasks)
        for permission in ('push_commits', 'reply_to_feedback', 'edit_pr', 'resolve_threads'):
            with self.subTest(permission=permission), self.assertRaisesRegex(ValueError, 'no branch or feedback publication'):
                self.compile(permissions={permission: True})
        with self.assertRaisesRegex(ValueError, 'immutable numeric identities'):
            self.compile(accounts=['contributor'])


class OwnershipRules(IsolatedRules):
    def capture(self, accounts=(), *, mode='fix', author=77, actor=1, authority=None):
        evidence = {'metadata': {'html_url': PR_URL, 'number': 7, 'state': 'open', 'merged': False,
            'user': {'id': author, 'login': 'renamed-login'},
            'head': {'sha': HEAD, 'ref': 'feature', 'repo': {'full_name': 'contributor/repo'}},
            'base': {'sha': BASE, 'ref': 'main'}}, 'viewer': {'id': actor, 'login': 'renamed-login'},
            'comments': [], 'reviews': [], 'inline': [], 'threads': []}
        provider = Mock(spec=['capture'])
        provider.capture.return_value = evidence
        plan = {'pr': PR, 'logical_run': 'literal', 'mode': mode, 'instructions': 'Review this PR.',
                'options': {'accounts': list(accounts)}, 'authorizations': {'maintain_other': authority} if authority else {}}
        def git(root, *args, raw=False):
            if raw:
                return b''
            if args[0] == 'rev-parse':
                return HEAD if args[-1] == 'HEAD^{commit}' else 'c' * 40
            if args[0] == 'merge-base':
                return BASE
            if args[0] == 'check-ref-format':
                return ''
            raise AssertionError('unexpected Git read: ' + repr(args))
        with patch.object(Path, 'resolve', lambda path, **kwargs: path), \
                patch.object(Path, 'exists', return_value=False), \
                patch.object(Path, 'is_symlink', return_value=False), \
                patch.object(Path, 'is_file', return_value=False), \
                patch.object(capture, '_git', side_effect=git), \
                patch.object(capture, 'state_directory', return_value=None), \
                patch.object(capture, 'resource_digests', return_value={}):
            return capture.capture(Path('/unit/repository'), provider, plan)

    def test_identities_route_ownership_by_numeric_id_not_login(self):
        snapshot = self.capture([{'host': 'github.com', 'id': 77}])
        self.assertEqual((snapshot['author_id'], snapshot['actor_id']), (77, 1))
        self.assertEqual(self.capture(author=1)['author_id'], 1)
        for accounts in ([{'host': 'ghe.example.com', 'id': 77}], [], [{'host': 'github.com', 'id': 88}]):
            with self.subTest(accounts=accounts), self.assertRaisesRegex(ValueError, 'explicit authority'):
                self.capture(accounts)
        self.assertEqual(self.capture(mode='review')['author_id'], 77)
        self.assertEqual(self.capture(authority=GRANT)['author_id'], 77)


class OutcomeRules(IsolatedRules):
    def outcome(self, *, tasks=None, covered=None, failed=(), originals=(), verification=None, missing=(), gate=None):
        tasks = tasks if tasks is not None else [
            {'id': 'ordinary', 'skill': 'review', 'kind': 'review', 'required': True},
            {'id': 'simplify', 'skill': 'simplify', 'kind': 'review', 'required': True},
            {'id': 'verify', 'skill': 'finding_verification', 'kind': 'verification', 'required': True}]
        covered = set(covered if covered is not None else [task['id'] for task in tasks])
        ledger = Mock()
        ledger.db.execute.side_effect = lambda sql, args: Mock(fetchone=lambda:
            {'state': 'optional_failed'} if args[0] in failed else None)
        current = {task['id']: {'agent': 'agent_' + str(index + 1) * 32}
                   for index, task in enumerate(tasks) if task['id'] in covered}
        with patch.object(app, '_current', side_effect=lambda ledger, snapshot, task: current.get(task['id'])):
            return app.review_outcome(ledger, {'tasks': tasks}, {'head': HEAD}, list(originals),
                                      verification or {}, list(missing), gate)

    def test_simplification_never_substitutes_for_ordinary_review(self):
        tasks = [{'id': 'simplify', 'skill': 'simplify', 'kind': 'review', 'required': True},
                 {'id': 'verify', 'skill': 'finding_verification', 'kind': 'verification', 'required': True}]
        review = self.outcome(tasks=tasks)
        self.assertTrue(review['complete'])
        self.assertFalse(review['ordinary_covered'])
        self.assertEqual((review['outcome'], review['clean_review'], review['partial']), ('incomplete', False, True))
        self.assertEqual(self.outcome()['outcome'], 'clean')

    def test_clean_review_requires_each_occurrence_and_independent_verification_record(self):
        clean = self.outcome()
        self.assertEqual(clean['outcome'], 'clean')
        self.assertEqual({item['role'] for item in clean['occurrences']}, {'ordinary', 'simplification', 'verification'})
        self.assertFalse(clean['approve'] or clean['ready'])
        for covered, absent in ((['ordinary', 'simplify'], ['verify']), (['ordinary', 'verify'], ['simplify'])):
            with self.subTest(covered=covered):
                review = self.outcome(covered=covered)
                self.assertEqual(review['required_missing'], absent)
                self.assertFalse(review['complete'] or review['clean_review'])
        self.assertFalse(self.outcome(missing=['read-feedback'])['complete'])

    def test_verified_dispositions_settle_analysis_without_hiding_confirmed_findings(self):
        originals = [{'id': 'finding-1'}, {'id': 'finding-2'}]
        review = self.outcome(originals=originals)
        self.assertEqual(review['findings']['unverified'], ['finding-1', 'finding-2'])
        self.assertFalse(review['complete'])
        review = self.outcome(originals=originals, verification={'finding-1': 'confirmed', 'finding-2': 'rejected'})
        self.assertEqual(review['findings'], {'confirmed': ['finding-1'], 'rejected': ['finding-2'], 'unverified': []})
        self.assertEqual((review['outcome'], review['clean_review'], review['complete']), ('findings', False, True))
        self.assertEqual(self.outcome(originals=originals,
            verification=dict.fromkeys(('finding-1', 'finding-2'), 'rejected'))['outcome'], 'clean')

    def test_optional_failures_are_reported_without_blocking_required_coverage(self):
        tasks = [{'id': 'ordinary', 'skill': 'review', 'kind': 'review', 'required': True},
                 {'id': 'simplify', 'skill': 'simplify', 'kind': 'review', 'required': False},
                 {'id': 'verify', 'skill': 'finding_verification', 'kind': 'verification', 'required': True}]
        review = self.outcome(tasks=tasks, covered=['ordinary', 'verify'], failed=['simplify'])
        self.assertEqual(review['outcome'], 'clean')
        self.assertEqual(review['required_missing'], [])
        self.assertEqual(review['optional_omitted'], [{'id': 'simplify', 'status': 'failed'}])
        self.assertEqual(self.outcome(tasks=tasks, covered=['ordinary', 'verify'])['optional_omitted'],
                         [{'id': 'simplify', 'status': 'missing'}])
        tasks[1]['required'] = True
        review = self.outcome(tasks=tasks, covered=['ordinary', 'verify'], failed=['simplify'])
        self.assertEqual(review['required_missing'], ['simplify'])
        self.assertFalse(review['clean_review'])

    def test_alignment_gate_keeps_settled_review_partial_and_grants_no_authority(self):
        review = self.outcome(gate={'gated': True, 'outcome': 'alternatives-required'})
        self.assertTrue(review['complete'])
        self.assertTrue(review['partial'])
        self.assertFalse(review['clean_review'] or review['approve'] or review['ready'])


class PreflightRules(IsolatedRules):
    def prepare_record(self, invocation=None):
        data = {role + '.yaml': f'name: "{role}"\ndescription: "Role"\ninstructions: "Review the evidence."\n'.encode()
                for role in admission.ADMITTED_ROLES}
        roles = {role: {'root': 'roles', 'path': role + '.yaml', 'sha256': hashlib.sha256(data[role + '.yaml']).hexdigest()}
                 for role in admission.ADMITTED_ROLES}
        roots = {'repository': '/unit/repository', 'roles': '/unit/roles'}
        deployment = {'controller': {'run-timeout': '2h'},
            'execution': {'mode': 'container', 'image': 'fixture/helper@sha256:' + 'a' * 64},
            'agents': {'selected': {'provider': admission.CODEX_PROVIDER, 'sandbox': 'read-only'}}}
        checks = admission._prepare_checks(
            {'pr': PR_URL, 'instructions': 'Review this PR.', 'logical_run': dk_pr_review.logical_run(PR_URL)},
            None, invocation, deployment, roles, roots, dk_pr_review.DEFAULTS)
        try:
            demand = next(checks)
            while True:
                if demand[0] in ('roles', 'resources'):
                    reader = admission._role_checks if demand[0] == 'roles' else admission._resource_checks
                    reads = reader(demand[1], roots, demand[2])
                    try:
                        asset = next(reads)
                        while True:
                            asset = reads.send(data[asset[1]])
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

    def test_configured_scopes_still_apply_above_the_preset(self):
        record = self.prepare_record({'options': {'reviewers': ['review']}})
        snapshot = preflight.prepared_snapshot(record)
        self.assertEqual(snapshot['options']['reviewers']['value'], ['review'])
        self.assertEqual(snapshot['options']['reviewers']['source'], 'invocation:invocation')
        self.assertEqual(snapshot['options']['tasks']['source'], 'default')
        self.assertEqual(preflight.prepared_projection(record)['inputs']['reviewers'], ['review'])

    def test_review_constraints_reject_writer_and_stage_shapes(self):
        positive = snapshot_value()
        self.assertIsNone(preflight._constraints({'snapshot': positive}, 'review', dk_pr_review.WORKFLOW))
        for stage in ('ci', 'responses', 'publication'):
            snapshot = copy.deepcopy(positive)
            snapshot['plan']['stages'].append({'kind': stage})
            self.assertEqual(preflight._constraints({'snapshot': snapshot}, 'review', dk_pr_review.WORKFLOW)[0],
                             'plan.stages')
        snapshot = copy.deepcopy(positive)
        snapshot['plan']['stages'] = [{'kind': 'tasks'}]
        self.assertIn('requires a selected reviewer stage', preflight._review_plan(snapshot)[1])
        snapshot['plan']['tasks'][0]['writes'] = True
        self.assertEqual(preflight._review_plan(snapshot),
                         ('invocation.options.reviewers', 'incoming review tasks cannot write'))

    def test_review_authorizations_require_allowed_action_and_enabled_permission(self):
        for action in ('push', 'reply', 'edit_pr', 'post_findings', 'merge'):
            snapshot = snapshot_value()
            snapshot['request']['authorizations'] = {action: GRANT}
            snapshot['permissions'] = {action: {'effective': True}}
            result = preflight._constraints({'snapshot': snapshot}, 'review', dk_pr_review.WORKFLOW)
            if action in ('post_findings', 'merge'):
                self.assertIsNone(result)
                snapshot['permissions'][action]['effective'] = False
                self.assertIn('not enabled', preflight._constraints({'snapshot': snapshot},
                              'review', dk_pr_review.WORKFLOW)[1])
            else:
                self.assertEqual(result[0], 'request.authorizations.' + action)
                self.assertIn('never writes', result[1])

    def test_wrapper_sets_review_entry_defaults_and_a_distinct_logical_run(self):
        with patch.object(preflight, 'preflight', return_value={'preflight': 'captured'}) as port:
            request = {'pr': PR_URL, 'instructions': 'Review this PR.'}
            self.assertEqual(dk_pr_review.preflight(request=request, configuration=None, invocation=None,
                deployment={}, repository='/unit/repository', transport=Mock()), {'preflight': 'captured'})
        values = port.call_args.kwargs
        self.assertEqual((values['mode'], values['workflow'], values['entry']),
                         ('review', dk_pr_review.WORKFLOW, 'workflows/review.yml'))
        self.assertEqual(values['defaults'], dk_pr_review.DEFAULTS)
        self.assertEqual(values['request']['logical_run'], dk_pr_review.logical_run(PR_URL))
        self.assertNotEqual(values['request']['logical_run'], 'pr_' + admission.digest(PR)[:32])
        self.assertNotIn('logical_run', request)
