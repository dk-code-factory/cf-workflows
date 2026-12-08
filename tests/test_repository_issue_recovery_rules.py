"""Repository issue recovery rules over a literal clean-repository plan."""
import copy
import hashlib
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401 (exposes original producer constants without fixtures)
from prfix import drafting
from cf_workflows import admission, recovery


def plan_value():
    request = {'repository': 'github.com/owner/repo', 'instructions': 'Draft an issue asking for the missing test.',
               'logical_run': 'repository_issue_original'}
    target = {'version': 1, 'kind': 'repository_drafting', 'entry': 'dk-issue',
        'repository': request['repository'], 'request': request, 'request_digest': admission.digest(request)}
    empty = {'encoding': 'base64', 'bytes': 0, 'sha256': hashlib.sha256(b'').hexdigest(), 'data': ''}
    changes = {'head': 'a' * 40, 'staged': '', 'unstaged': '', 'untracked': [], 'paths': [], 'truncated': False,
        'content': '3c80648b8610c8810c57c5a1c6ab180950f40681028b2e6eea7552c647aa9a9f',
        'raw': {'staged': copy.deepcopy(empty), 'unstaged': copy.deepcopy(empty), 'untracked': []}}
    context = {'schema_version': 1, 'kind': 'drafting_context', 'entry': 'dk-issue', 'adapter': 'draft-issue',
        'writes': False, 'publication': False, 'tools': 'read-only', 'skills': [],
        'options': {'template': None, 'labels': [], 'assignees': [], 'fallback_sections': ['Problem', 'Expected behavior']},
        'role_prompt': drafting.ENTRIES['dk-issue']['role_prompt'], 'contract': drafting.CONTRACT,
        'evidence': {'changes': None, 'current': None, 'number': None, 'sources': [
            {'id': 'instruction:request', 'text': request['instructions'],
             'sha256': hashlib.sha256(request['instructions'].encode()).hexdigest()}]}}
    definitions = {role: 'b' * 64 for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
    hashes = {'prfix/app.py': 'c' * 64}
    task = {'id': 'task-original', 'skill': 'draft-issue', 'kind': 'task', 'writes': False, 'definition': 'leaf',
        'definition_digest': definitions['leaf'], 'implementation': admission.digest(hashes),
        'runtime_fingerprint': 'original-execution'}
    snapshot = {'version': 1, 'kind': 'repository_drafting_snapshot', 'target': target, 'head': 'a' * 40,
        'local_head': 'a' * 40, 'local_tree': changes['content'], 'paths': [], 'instructions': request['instructions'],
        'settings': {}, 'resource_digests': {}, 'definitions': definitions, 'drafting': context, 'repository_changes': changes}
    plan = {'format': 'cf-workflows-dk-pr-fix-v1', 'mode': 'fix', 'logical_run': 'repository_issue_original',
        'pr': None, 'instructions': request['instructions'], 'options': {'permissions': {'create_issue': False, 'edit_issue': False}},
        'settings': {}, 'runtime': {'execution_fingerprint': 'original-execution'}, 'execution_fingerprint': 'original-execution',
        'turns': 8, 'authorizations': {}, 'limits': {}, 'tasks': [task],
        'stages': [{'kind': 'tasks', 'phase': 'tasks', 'review': False,
                    'groups': [{'id': 'group_1', 'tasks': [{'id': 'task-original'}], 'concurrency': 1}]},
                   {'id': 'stage_2', 'kind': 'publication', 'phase': 'tasks'}],
        'resources': {}, 'definitions': definitions, 'review_contract': admission.digest([]),
        'target': target, 'helper_manifest': hashes, 'snapshot': snapshot}
    plan['fingerprint'] = admission.digest(plan)
    return plan


class RepositoryIssueRecoveryRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('issue recovery rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.plan = plan_value()

    def changed(self, mutate):
        value = copy.deepcopy(self.plan)
        mutate(value)
        value['fingerprint'] = admission.digest({k: v for k, v in value.items() if k != 'fingerprint'})
        return value

    def test_rehashed_permission_type_remote_context_and_raw_source_injuries_refuse_recovery(self):
        self.assertEqual(recovery._drafting_identity(self.plan), 'repository_issue_original')
        mutations = [lambda p: p['options']['permissions'].update(create_issue=0),
            lambda p: p['snapshot']['drafting']['evidence'].update(current={'title': 'foreign'}),
            lambda p: p['snapshot']['repository_changes']['raw']['staged'].update(sha256='0' * 64)]
        for index, mutate in enumerate(mutations):
            with self.subTest(injury=index), self.assertRaises(ValueError):
                recovery._drafting_identity(self.changed(mutate))
        self.assertEqual(recovery._drafting_identity(self.plan), 'repository_issue_original')

    def test_issue_context_requires_local_templates_empty_metadata_and_exact_effective_options(self):
        context = self.plan['snapshot']['drafting']
        self.assertIsNone(recovery._drafting_context(context, {}))
        valid = copy.deepcopy(context)
        valid['options']['template'] = '.github/issue_template.md'
        settings = {'drafting': {'dk-issue': {'template': '.github/issue_template.md'}}}
        self.assertIsNone(recovery._drafting_context(valid, settings))
        for overrides in ({'template': '../outside'}, {'template': '/outside'}, {'labels': ['bug']},
                          {'assignees': ['owner']}, {'metadata': {'assignees': ['owner']}}, {'issue': 17},
                          {'fallback_sections': ['Problem', 'Problem']}, {'fallback_sections': True}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                recovery._drafting_context(context, {'drafting': {'dk-issue': overrides}})

    def test_issue_recovery_keeps_original_publication_barrier_role_and_remote_context_absence(self):
        self.assertEqual(recovery._drafting_identity(self.plan), 'repository_issue_original')
        mutations = [lambda p: p['stages'].pop(), lambda p: p['stages'][1].update(id='foreign'),
            lambda p: p['tasks'][0].update(skill='draft-commit-message'),
            lambda p: p['snapshot']['drafting']['evidence'].update(changes={}),
            lambda p: p['snapshot']['drafting']['evidence'].update(number=17),
            lambda p: p['snapshot']['drafting'].update(publication=True),
            lambda p: p['options']['permissions'].update(edit_issue=True)]
        for index, mutate in enumerate(mutations):
            with self.subTest(injury=index), self.assertRaises(ValueError):
                recovery._drafting_identity(self.changed(mutate))
