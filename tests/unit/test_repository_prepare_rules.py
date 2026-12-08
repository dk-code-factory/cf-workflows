"""Repository drafting preparation policy with literal capture, source and SQL ports."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
import action
from prfix import app, capture, drafting, prepare as compiler, repository_drafting as local
from prfix.core import digest


class RepositoryPrepareRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('repository preparation rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        self.request = {'repository': 'github.com/owner/repo', 'instructions': 'Describe only my local changes.',
                        'logical_run': 'unit_repository'}
        self.controls = {'entry': 'dk-commit-message', 'mode': 'fix', 'tasks': ['draft-commit-message'],
            'finalizers': [], 'reviewers': [], 'permissions': {}, 'accounts': [], 'turns': 8,
            'adapters': {'draft-commit-message': {'kind': 'task', 'assignment': 'Describe the original local changes.'}},
            'settings': {'drafting': {'dk-commit-message': {'subject_target_length': 60}}}, 'resources': ['code.py']}
        self.target = {'version': 1, 'kind': 'repository_drafting', 'entry': 'dk-commit-message',
            'repository': self.request['repository'], 'request': copy.deepcopy(self.request), 'request_digest': digest(self.request)}
        self.definitions = {role: ('name: "' + role + '"\ndescription: "Bound role"\n'
            'instructions: "Retain the original local change evidence and bounded assignment."\n').encode()
            for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
        self.snapshot = {'kind': 'repository_drafting_snapshot', 'target': self.target,
            'instructions': self.request['instructions'], 'settings': self.controls['settings'],
            'definitions': {role: hashlib.sha256(raw).hexdigest() for role, raw in self.definitions.items()},
            'resource_digests': {'code.py': 'a' * 64}, 'paths': ['code.py'],
            'local_tree': 'b' * 64, 'head': 'c' * 40, 'local_head': 'c' * 40,
            'drafting': {'kind': 'drafting', 'entry': 'dk-commit-message'}}
        for target, name, value in ((Path, 'resolve', lambda path, strict=False: path),
                (compiler, '_definition', lambda source, name: self.definitions[Path(name).stem]),
                (local, 'capture', lambda root, plan: copy.deepcopy(self.snapshot))):
            guard = patch.object(target, name, autospec=target is Path, side_effect=value)
            guard.start()
            self.addCleanup(guard.stop)
        guard = patch.object(compiler, '_helper_manifest', return_value={'prfix/app.py': 'd' * 64})
        guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(capture, 'resource_digests', return_value=copy.deepcopy(self.snapshot['resource_digests']))
        guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(compiler, 'Ledger', side_effect=AssertionError('preparation reached protocol Ledger'))
        self.ledger = guard.start()
        self.addCleanup(guard.stop)
        guard = patch.object(compiler, 'state_directory', side_effect=AssertionError('preparation created state'))
        guard.start()
        self.addCleanup(guard.stop)

    def subject(self, controls=None):
        return local.subject(self.root, self.request, self.controls if controls is None else controls, 'exec-repository')

    def compile(self):
        subject = self.subject()
        stop = BaseException('valid compiled plan reached artifact write port')
        with patch.object(compiler, 'artifact', side_effect=stop) as writer:
            with self.assertRaises(BaseException) as reached:
                compiler.prepare(self.root, self.request, self.controls, 'exec-repository', drafting_subject=subject)
            self.assertIs(reached.exception, stop)
            self.assertEqual(writer.call_count, 1)
            self.assertEqual(writer.call_args.args[0], self.root)
            return copy.deepcopy(writer.call_args.args[1])

    def test_closed_subject_controls_and_context_refuse_before_ledger(self):
        self.assertEqual(self.subject()['target'], self.target)
        for key, value in [('entry', 'dk-issue'), ('mode', 'review'),
                ('tasks', ['draft-commit-message', 'draft-commit-message']), ('permissions', {'push_commits': True}),
                ('finalizers', ['draft-commit-message']), ('reviewers', ['review']),
                ('assignment_contract', 'cf-initial-assignment-v1'), ('prompts', [{'id': 'custom'}]),
                ('supplied_bindings', {'foreign': {}})]:
            controls = {**self.controls, key: value}
            with self.subTest(control=key), self.assertRaises(ValueError):
                subject = self.subject(controls)
                compiler.prepare(self.root, self.request, controls, 'exec-repository', drafting_subject=subject)
        self.ledger.assert_not_called()

    def test_subject_association_and_private_subject_exclusivity_are_checked_before_storage(self):
        subject = self.subject()
        self.assertIs(local.validate_subject(self.root, self.request, self.controls, 'exec-repository', subject), subject)
        for changes in ({'execution_fingerprint': 'foreign'}, {'root': '/foreign'}, {'extra': True}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'subject association'):
                compiler.prepare(self.root, self.request, self.controls, 'exec-repository', drafting_subject={**subject, **changes})
        with self.assertRaisesRegex(ValueError, 'exclusive'):
            compiler.prepare(self.root, self.request, self.controls, 'exec-repository', issue_subject={}, drafting_subject=subject)
        self.ledger.assert_not_called()

    def test_repository_request_forbids_pr_authority_continuations_and_noncanonical_run(self):
        self.assertIs(local.validate_request(self.request), self.request)
        for changes in ({'authorizations': {}}, {'pr': 'https://github.com/owner/repo/pull/7'},
                        {'logical_run': 'not.allowed'}, {'continuations': []}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                local.subject(self.root, {**self.request, **changes}, self.controls, 'exec-repository')

    def test_context_rejects_substituted_target_entry_digest_and_shape_before_local_change_capture(self):
        plan = {'pr': None, 'target': self.target, 'instructions': self.request['instructions'], 'settings': {}}
        stop = BaseException('valid target reached local source read port')
        with patch.object(drafting, '_guidance', return_value=[]) as guidance, \
             patch.object(drafting, 'local_changes', side_effect=stop) as changes:
            for change in ({'entry': 'dk-issue'}, {'request_digest': 'foreign'}, {'extra': True}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    drafting.context(self.root, None, {**plan, 'target': {**self.target, **change}},
                                     {'skill': 'draft-commit-message'}, {'paths': []})
            changes.assert_not_called()
            with self.assertRaises(BaseException) as reached:
                drafting.context(self.root, None, plan, {'skill': 'draft-commit-message'}, {'paths': []})
            self.assertIs(reached.exception, stop)
            changes.assert_called_once_with(self.root, retain_untracked=True)
            self.assertEqual(guidance.call_args_list, [call(self.root, [])] * 4)

    def test_compiler_keeps_fixed_local_target_and_rejects_rehashed_plan_inputs(self):
        plan = self.compile()
        self.assertIsNone(plan['pr'])
        self.assertEqual(plan['target'], self.target)
        self.assertEqual(plan['logical_run'], 'unit_repository')
        self.assertEqual([task['skill'] for task in plan['tasks']], ['draft-commit-message'])
        self.assertIs(plan['tasks'][0]['writes'], False)
        self.assertIs(local.validate_plan(self.root, plan, 'exec-repository'), plan)
        for field in ('target', 'definitions', 'helper_manifest', 'snapshot'):
            bad = copy.deepcopy(plan)
            bad[field] = {}
            bad['fingerprint'] = digest({k: v for k, v in bad.items() if k != 'fingerprint'})
            with self.subTest(field=field), self.assertRaises(ValueError):
                local.validate_plan(self.root, bad, 'exec-repository')
        self.ledger.assert_not_called()

    def test_currentness_compares_capture_using_the_changed_selected_settings(self):
        plan = self.compile()
        changed = copy.deepcopy(plan)
        changed['settings'] = {}
        changed['fingerprint'] = digest({k: v for k, v in changed.items() if k != 'fingerprint'})
        observed = copy.deepcopy(self.snapshot)
        observed['settings'] = {}
        with patch.object(local, 'capture', return_value=observed) as capture_reader:
            with self.assertRaisesRegex(ValueError, 'local drafting inputs changed'):
                local.validate_plan(self.root, changed, 'exec-repository')
            capture_reader.assert_called_once_with(self.root, {**changed, '_resources': ['code.py']})
        self.assertIs(local.validate_plan(self.root, plan, 'exec-repository'), plan)

    def test_missing_fixed_task_refuses_in_each_action_phase_before_protocol_ledger(self):
        plan = self.compile()
        reference = 'artifacts/' + 'e' * 64 + '.json'
        with patch.object(app, 'load_plan', return_value=plan) as reader, \
             patch.object(local, 'verify_binding') as binding, patch.object(action, 'verify_closure') as closure, \
             patch.object(action, 'Ledger') as ledger:
            for phase in ('bindings', 'execute', 'reconcile', 'validate_checkpoint'):
                request = {'protocol': 'action-v1', 'phase': phase, 'input': {'operation': 'claim', 'payload': {'plan': reference}},
                    'context': {'operation_key': 'claim', 'execution_fingerprint': 'exec-repository'}}
                with self.subTest(phase=phase), self.assertRaisesRegex(ValueError, '^repository drafting claim differs from fixed task$'):
                    action._handle('invoke', request, self.root)
            binding.assert_not_called()
            closure.assert_not_called()
            ledger.assert_not_called()
            request['phase'] = 'bindings'
            request['input']['payload']['task'] = plan['tasks'][0]['id']
            self.assertEqual(action._handle('invoke', request, self.root)['bindings']['logical_run'], 'unit_repository')
            binding.assert_called_once_with(self.root, plan, reference)
            closure.assert_called_once_with(self.root, plan, 'exec-repository')
            self.assertEqual(reader.call_args_list, [call(self.root, reference)] * 5)
            ledger.assert_not_called()

    def test_malformed_owner_fields_require_exact_original_row_and_artifact(self):
        plan = {'logical_run': 'owner_negative', 'fingerprint': 'a' * 64}
        reference = 'artifacts/' + 'b' * 64 + '.json'
        ident = digest(['drafting_prepare_binding', 'owner_negative'])
        original = {'id': ident, 'kind': 'drafting_prepare_binding', 'input': plan['fingerprint'],
                    'state': 'complete', 'result': reference}
        owner = copy.deepcopy(original)
        def query(sql, parameters=()):
            if sql == 'SELECT * FROM operations WHERE id=?':
                self.assertEqual(parameters, (ident,))
                return SimpleNamespace(fetchone=lambda: owner)
            self.assertEqual(sql, 'SELECT 1 FROM groups LIMIT 1')
            self.assertEqual(parameters, ())
            return SimpleNamespace(fetchone=lambda: None)
        ledger = SimpleNamespace(root=self.root, db=Mock())
        ledger.db.execute.side_effect = query
        with patch.object(local, 'read_artifact', return_value=plan) as reader:
            self.assertEqual(local._owner(ledger, plan, reference), (ident, original))
            reader.assert_called_once_with(self.root, reference)
            for changes in ({'kind': 'issue_prepare_binding'}, {'input': 'foreign'}, {'state': 'uncertain'},
                            {'result': ''}, {'id': 'foreign'}, {'extra': True}):
                owner = {**original, **changes}
                reader.reset_mock()
                with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'another drafting plan'):
                    local._owner(ledger, plan, reference)
                reader.assert_not_called()
            owner = copy.deepcopy(original)
            reader.return_value = {**plan, 'foreign': True}
            with self.assertRaisesRegex(ValueError, 'another drafting plan'):
                local._owner(ledger, plan, reference)
