"""Repository issue preset and permission rules with literal source/capture ports."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
from prfix import capture, prepare as compiler, repository_drafting as local
from prfix.core import digest

ADAPTER = {'kind': 'task', 'writes': False, 'definition': 'leaf',
    'assignment': 'Draft one GitHub issue title and body from the exact ask and the verified facts in the assignment, '
        'using the governing repository template or the fallback sections. Cite sources for every claim; include '
        'reproduction steps, logs or validation only when the evidence shows them. Do not create, edit or publish.',
    'checklist': [{'id': 'assignment', 'text': 'Keep the exact ask and its wording constraints.'},
                  {'id': 'evidence', 'text': 'Cite verified facts; invent no reproduction, version or result.'},
                  {'id': 'scope', 'text': 'Follow the governing template; publish nothing.'}]}


class RepositoryIssuePrepareRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('repository issue preparation rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        self.request = {'repository': 'github.com/owner/repo', 'instructions': 'Draft an issue asking for the missing test.',
                        'logical_run': 'repository_issue_original'}
        self.controls = {'entry': 'dk-issue', 'mode': 'fix', 'tasks': ['draft-issue', {'stage': 'publication'}],
            'adapters': {'draft-issue': copy.deepcopy(ADAPTER)}, 'permissions': {'create_issue': False, 'edit_issue': False},
            'finalizers': [], 'reviewers': [], 'accounts': [], 'turns': 8,
            'settings': {'drafting': {'dk-issue': {'template': '.github/issue_template.md'}}}}
        self.target = {'version': 1, 'kind': 'repository_drafting', 'entry': 'dk-issue',
            'repository': self.request['repository'], 'request': copy.deepcopy(self.request), 'request_digest': digest(self.request)}
        self.definitions = {role: ('name: "' + role + '"\ndescription: "Bound role"\n'
            'instructions: "Retain original issue evidence and preserve the bounded assignment."\n').encode()
            for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
        self.snapshot = {'kind': 'repository_drafting_snapshot', 'target': self.target,
            'instructions': self.request['instructions'], 'settings': self.controls['settings'],
            'definitions': {role: hashlib.sha256(raw).hexdigest() for role, raw in self.definitions.items()},
            'resource_digests': {}, 'paths': [], 'head': 'a' * 40, 'local_head': 'a' * 40,
            'local_tree': 'b' * 64, 'drafting': {'kind': 'drafting', 'entry': 'dk-issue'}}
        for target, name, value in ((Path, 'resolve', lambda path, strict=False: path),
                (compiler, '_definition', lambda source, name: self.definitions[Path(name).stem])):
            guard = patch.object(target, name, autospec=target is Path, side_effect=value)
            guard.start()
            self.addCleanup(guard.stop)
        guard = patch.object(local, 'capture', return_value=self.snapshot)
        self.capture = guard.start()
        self.addCleanup(guard.stop)
        for target, name, value in ((compiler, '_helper_manifest', {'prfix/app.py': 'c' * 64}),
                                    (capture, 'resource_digests', {})):
            guard = patch.object(target, name, return_value=value)
            guard.start()
            self.addCleanup(guard.stop)
        guard = patch.object(compiler, 'Ledger', side_effect=AssertionError('issue policy reached protocol Ledger'))
        self.ledger = guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(compiler, 'state_directory', side_effect=AssertionError('issue policy created state'))
        guard.start()
        self.addCleanup(guard.stop)

    def subject(self, controls=None):
        return local.subject(self.root, self.request, self.controls if controls is None else controls,
                             'exec-repository', entry='dk-issue')

    def compile(self):
        subject = self.subject()
        stop = BaseException('validated issue plan reached artifact write port')
        with patch.object(compiler, 'artifact', side_effect=stop) as writer:
            with self.assertRaises(BaseException) as reached:
                compiler.prepare(self.root, self.request, self.controls, 'exec-repository', drafting_subject=subject)
            self.assertIs(reached.exception, stop)
            writer.assert_called_once()
            self.assertEqual(writer.call_args.args[0], self.root)
            return copy.deepcopy(writer.call_args.args[1])

    def test_remote_metadata_update_authority_and_entry_substitution_refuse_before_new_owner(self):
        self.assertEqual(self.subject()['target'], self.target)
        original = self.controls
        cases = [{**original, 'permissions': {'create_issue': True}},
            {**original, 'permissions': {'create_issue': 0}}, {**original, 'prompts': [{'text': 'custom'}]},
            {**original, 'settings': {'drafting': {'dk-issue': {'labels': ['bug']}}}},
            {**original, 'settings': {'drafting': {'dk-issue': {'metadata': {'assignees': ['owner']}}}}},
            {**original, 'settings': {'drafting': {'dk-issue': {'issue': 17}}}},
            {**original, 'entry': 'dk-pr-description'},
            {**original, 'tasks': [{'task': 'draft-issue', 'instructions': 'replacement'}, {'stage': 'publication'}]},
            {**original, 'adapters': {'draft-issue': {**original['adapters']['draft-issue'], 'history': 0}}},
            {**original, 'adapters': {'draft-issue': {**original['adapters']['draft-issue'], 'assignment': 'replacement'}}}]
        self.capture.reset_mock()
        for index, controls in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(ValueError):
                self.subject(controls)
        self.capture.assert_not_called()
        self.ledger.assert_not_called()

    def test_original_readonly_issue_preset_compiles_and_rejects_rehashed_nonboolean_permission(self):
        plan = self.compile()
        self.assertEqual(digest(ADAPTER), local.ISSUE_ADAPTER)
        self.assertIsNone(plan['pr'])
        self.assertEqual(plan['target'], self.target)
        self.assertEqual([stage['kind'] for stage in plan['stages']], ['tasks', 'publication'])
        self.assertEqual([(task['skill'], task['writes']) for task in plan['tasks']], [('draft-issue', False)])
        self.assertIs(local._validate_immutable(self.root, plan, 'exec-repository'), plan)
        for permission in ('create_issue', 'edit_issue'):
            for invalid in (0, 1, None, 'false'):
                changed = copy.deepcopy(plan)
                changed['options']['permissions'][permission] = invalid
                changed['fingerprint'] = digest({k: v for k, v in changed.items() if k != 'fingerprint'})
                with self.subTest(permission=permission, value=invalid), self.assertRaises(ValueError):
                    local._validate_immutable(self.root, changed, 'exec-repository')
        self.ledger.assert_not_called()

    def test_subject_copies_controls_and_keeps_exact_template_and_original_request(self):
        subject = self.subject()
        self.assertEqual(subject['controls'], self.controls)
        self.assertEqual(subject['target']['request'], self.request)
        self.assertEqual(subject['controls']['settings']['drafting']['dk-issue']['template'], '.github/issue_template.md')
        self.capture.assert_called_once_with(self.root, {'pr': None, 'target': self.target,
            'instructions': self.request['instructions'], 'settings': self.controls['settings'], '_resources': []})
        subject['controls']['settings']['drafting']['dk-issue']['template'] = 'foreign-template'
        subject['target']['request']['instructions'] = 'Other ask.'
        self.assertEqual(self.controls['settings']['drafting']['dk-issue']['template'], '.github/issue_template.md')
        self.assertEqual(self.request['instructions'], 'Draft an issue asking for the missing test.')

    def test_repository_issue_target_cannot_select_a_pr_publication_entry(self):
        self.assertEqual(local.target(self.request, entry='dk-issue'), self.target)
        for entry in ('dk-pr-description', 'dk-pr-publish', 'dk-pr-review', ''):
            with self.subTest(entry=entry), self.assertRaisesRegex(ValueError, 'unsupported repository drafting entry'):
                local.target(self.request, entry=entry)
        self.capture.assert_not_called()
