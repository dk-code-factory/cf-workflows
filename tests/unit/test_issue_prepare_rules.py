"""Issue subject and compiler association rules with literal source-read ports."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
from prfix import alternatives, capture, core, issue_alternatives as issue, prepare as compiler


class IssuePrepareRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('issue preparation rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        self.request = {'repository': 'github.com/owner/repo', 'instructions': 'Compare the complete issue.\n'}
        self.controls = {'entry': 'dk-issue-alternatives', 'mode': 'review', 'tasks': ['issue-alternatives'],
            'finalizers': [], 'reviewers': [], 'permissions': {}, 'accounts': [], 'turns': 8,
            'adapters': {'issue-alternatives': {'kind': 'alternatives', 'assignment': 'Compare the complete issue.'}},
            'settings': {'alternatives': {'requirements': [{'source': 'issue:27', 'text': 'Keep every constraint.'}]}},
            'resources': ['code.py']}
        self.definitions = {role: ('name: "' + role + '"\ndescription: "Bound role"\n'
            'instructions: "Read the original evidence and preserve the bounded assignment."\n').encode()
            for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
        self.snapshot = {'target': 'a' * 40, 'target_tree': 'b' * 40,
            'pins': {'target': 'a' * 40, 'head': None, 'pr': None, 'changed': [], 'readable': {'git:code.py': 'c' * 64}},
            'guidance': {}, 'resource_digests': {'code.py': 'c' * 64}, 'dirty': False}
        guard = patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, strict=False: path)
        guard.start()
        self.addCleanup(guard.stop)
        def observe(root, controls):
            self.assertEqual(root, self.root)
            self.assertIsInstance(controls, dict)
            return copy.deepcopy(self.snapshot)
        guard = patch.object(issue, 'capture', side_effect=observe)
        self.capture = guard.start()
        self.addCleanup(guard.stop)
        def definition(source, name):
            self.assertTrue(name.startswith('agents/') and name.endswith('.yaml'))
            return self.definitions[Path(name).stem]
        guard = patch.object(compiler, '_definition', side_effect=definition)
        self.definition_reader = guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(compiler, '_helper_manifest', return_value={'prfix/app.py': 'd' * 64})
        guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(alternatives, 'stage_definitions', return_value={'leaf': 'e' * 64, 'verifier': 'f' * 64})
        guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(capture, 'resource_digests', return_value=copy.deepcopy(self.snapshot['resource_digests']))
        guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(compiler, 'Ledger', side_effect=AssertionError('compiler reached storage before artifact boundary'))
        self.ledger = guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(compiler, 'state_directory', side_effect=AssertionError('compiler attempted state creation'))
        guard.start()
        self.addCleanup(guard.stop)

    def subject(self, request=None, controls=None):
        return issue.subject(self.root, self.request if request is None else request,
            self.controls if controls is None else controls, 'exec-issue')

    def compile(self, controls=None):
        selected = self.controls if controls is None else controls
        subject = self.subject(controls=selected)
        stop = BaseException('compiled plan reached artifact write port')
        with patch.object(compiler, 'artifact', side_effect=stop) as writer:
            with self.assertRaises(BaseException) as reached:
                compiler.prepare(self.root, self.request, selected, 'exec-issue', issue_subject=subject)
            self.assertIs(reached.exception, stop)
            self.assertEqual(writer.call_count, 1)
            self.assertEqual(writer.call_args.args[0], self.root)
            plan = copy.deepcopy(writer.call_args.args[1])
        self.ledger.assert_not_called()
        return plan

    def test_closed_controls_and_subject_refuse_before_ledger(self):
        self.assertEqual(self.subject()['kind'], issue.SUBJECT)
        for key, value in [('entry', 'dk-pr-alternatives'), ('mode', 'fix'), ('finalizers', ['issue-alternatives']),
                ('reviewers', ['review']), ('permissions', {'merge': True}),
                ('assignment_contract', 'cf-initial-assignment-v1'), ('prompts', [{'id': 'x'}]),
                ('policy', {'requirements': ['changed']}), ('validation_commands', [['pytest']]),
                ('supplied_bindings', {'selected': {}})]:
            with self.subTest(control=key), self.assertRaises(ValueError):
                self.subject(controls={**self.controls, key: value})
        settings = {'alternatives': {**self.controls['settings']['alternatives'], 'route': 'branch'}}
        with self.assertRaises(ValueError):
            self.subject(controls={**self.controls, 'settings': settings})
        self.ledger.assert_not_called()

    def test_subject_is_detached_and_preserves_exact_request_controls_capture_and_execution(self):
        result = self.subject()
        self.assertEqual(result, {'kind': issue.SUBJECT, 'repository': self.request['repository'],
            'root': str(self.root), 'request': self.request, 'controls': self.controls,
            'execution_fingerprint': 'exec-issue', 'capture': self.snapshot})
        self.capture.assert_called_once_with(self.root, self.controls)
        result['request']['instructions'] = 'Other issue.'
        result['controls']['settings']['alternatives']['requirements'][0]['text'] = 'Changed'
        self.assertEqual(self.request['instructions'], 'Compare the complete issue.\n')
        self.assertEqual(self.controls['settings']['alternatives']['requirements'][0]['text'], 'Keep every constraint.')

    def test_subject_rejects_foreign_or_unsupported_request_before_capture(self):
        for changes in ({'continuations': []}, {'pr': 'https://github.com/owner/repo/pull/7'},
                        {'logical_run': 'a.b'}, {'repository': 'GitHub.com/owner/repo'},
                        {'authorizations': {'merge': {'source': 'chat:1'}}}):
            self.capture.reset_mock()
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.subject(request={**self.request, **changes})
            self.capture.assert_not_called()
        self.assertEqual(self.subject(request={**self.request, 'logical_run': 'exact_run'})['request']['logical_run'], 'exact_run')

    def test_subject_association_requires_exact_repository_execution_and_shape(self):
        subject = self.subject()
        self.assertIs(issue.validate_subject(self.root, self.request, self.controls, 'exec-issue', subject), subject)
        for changes in ({'repository': 'github.com/other/repo'}, {'execution_fingerprint': 'foreign'}, {'extra': True}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'issue subject'):
                compiler.prepare(self.root, self.request, self.controls, 'exec-issue', issue_subject={**subject, **changes})
        self.ledger.assert_not_called()

    def test_compiler_accepts_one_readonly_alternatives_occurrence_and_rejects_duplicates(self):
        plan = self.compile()
        self.assertEqual(plan['kind'], 'issue-alternatives')
        self.assertIsNone(plan['pr'])
        self.assertEqual(plan['repository'], self.request['repository'])
        self.assertEqual(plan['issue_request'], self.request)
        self.assertEqual(plan['definitions'], {role: hashlib.sha256(raw).hexdigest() for role, raw in self.definitions.items()})
        self.assertEqual(len(plan['tasks']), 1)
        self.assertEqual(plan['tasks'][0]['kind'], 'alternatives')
        self.assertFalse(plan['tasks'][0]['writes'])
        self.assertEqual([(stage['kind'], stage['phase']) for stage in plan['stages']], [('alternatives', 'tasks')])
        duplicate = {**self.controls, 'tasks': ['issue-alternatives', 'issue-alternatives']}
        with self.assertRaisesRegex(ValueError, 'exactly one occurrence'):
            subject = self.subject(controls=duplicate)
            compiler.prepare(self.root, self.request, duplicate, 'exec-issue', issue_subject=subject)
        self.ledger.assert_not_called()

    def test_current_plan_identity_rejects_rehashed_request_settings_definition_manifest_or_capture(self):
        plan = self.compile()
        self.assertIs(issue.validate_plan(self.root, plan, 'exec-issue'), plan)
        for key in ('issue_request', 'settings', 'definitions', 'helper_manifest', 'snapshot'):
            changed = copy.deepcopy(plan)
            changed[key] = {}
            changed['fingerprint'] = core.digest({k: v for k, v in changed.items() if k != 'fingerprint'})
            with self.subTest(field=key), self.assertRaises(ValueError):
                issue.validate_plan(self.root, changed, 'exec-issue')
        self.ledger.assert_not_called()

    def test_plan_requires_original_logical_run_execution_and_selected_controls(self):
        plan = self.compile()
        for changes in ({'logical_run': 'foreign'}, {'execution_fingerprint': 'foreign'},
                        {'runtime': {'execution_fingerprint': 'foreign'}}, {'pr': {'url': 'foreign'}},
                        {'repository': 'github.com/other/repo'}):
            changed = {**copy.deepcopy(plan), **changes}
            changed['fingerprint'] = core.digest({k: v for k, v in changed.items() if k != 'fingerprint'})
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                issue.validate_plan(self.root, changed, 'exec-issue')
        changed = copy.deepcopy(plan)
        changed['tasks'][0]['alternatives']['requirements'][0]['text'] = 'Other issue'
        changed['fingerprint'] = core.digest({k: v for k, v in changed.items() if k != 'fingerprint'})
        with self.assertRaisesRegex(ValueError, 'alternatives controls differ'):
            issue.validate_plan(self.root, changed, 'exec-issue')
