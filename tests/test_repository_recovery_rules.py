"""Repository drafting recovery associations using literal retained values and SQL ports."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import dk_pr_fix  # noqa: F401 (exposes original producer constants without fixtures)
from prfix import drafting
from cf_workflows import admission, recovery


def plan_value():
    request = {'repository': 'github.com/owner/repo', 'instructions': 'Describe only the original local changes.',
               'logical_run': 'repository_run'}
    target = {'version': 1, 'kind': 'repository_drafting', 'entry': 'dk-commit-message',
        'repository': request['repository'], 'request': request, 'request_digest': admission.digest(request)}
    empty = {'encoding': 'base64', 'bytes': 0, 'sha256': hashlib.sha256(b'').hexdigest(), 'data': ''}
    raw = {'staged': copy.deepcopy(empty), 'unstaged': copy.deepcopy(empty), 'untracked': [
        {'path_base64': 'bmV3LnR4dA==', 'kind': 'regular', 'content': {'encoding': 'base64', 'bytes': 24,
         'sha256': 'e7af4485ca3e1f49ea4483d5e0b5af9884ac8265e2e755042209104d3a665811',
         'data': 'dW50cmFja2VkIG9yaWdpbmFsIG5vdGUK'}}]}
    changes = {'head': 'a' * 40, 'staged': '', 'unstaged': '', 'untracked': ['new.txt'], 'paths': ['new.txt'],
        'truncated': False, 'content': '0696d601a0b575a50a49c85db4e6b5d53946f59a258cf9bb47b2b97e54dde574', 'raw': raw}
    def source(ident, text):
        return {'id': ident, 'text': text, 'sha256': hashlib.sha256(text.encode()).hexdigest()}
    context = {'schema_version': 1, 'kind': 'drafting_context', 'entry': 'dk-commit-message',
        'adapter': 'draft-commit-message', 'writes': False, 'publication': False, 'tools': 'read-only', 'skills': [],
        'options': {'subject_target_length': 72, 'body_wrap_length': 72, 'max_line_length': 80},
        # The original producer is distinct from recovery's frozen expectation.
        'role_prompt': drafting.ENTRIES['dk-commit-message']['role_prompt'], 'contract': drafting.CONTRACT,
        'evidence': {'changes': changes, 'sources': [source('instruction:request', request['instructions']),
            source('diff:staged', ''), source('diff:unstaged', ''), source('untracked', 'new.txt')]}}
    definitions = {role: 'b' * 64 for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
    hashes = {'prfix/app.py': 'c' * 64}
    task = {'id': 'task-original', 'skill': 'draft-commit-message', 'kind': 'task', 'writes': False,
        'definition': 'leaf', 'definition_digest': definitions['leaf'], 'implementation': admission.digest(hashes),
        'runtime_fingerprint': 'original-execution'}
    snapshot = {'version': 1, 'kind': 'repository_drafting_snapshot', 'target': target,
        'head': 'a' * 40, 'local_head': 'a' * 40, 'local_tree': changes['content'], 'paths': ['new.txt'],
        'instructions': request['instructions'], 'settings': {}, 'resource_digests': {},
        'definitions': definitions, 'drafting': context}
    plan = {'format': 'cf-workflows-dk-pr-fix-v1', 'mode': 'fix', 'logical_run': 'repository_run', 'pr': None,
        'instructions': request['instructions'], 'options': {}, 'settings': {},
        'runtime': {'execution_fingerprint': 'original-execution'}, 'execution_fingerprint': 'original-execution',
        'turns': 8, 'authorizations': {}, 'limits': {}, 'tasks': [task],
        'stages': [{'kind': 'tasks', 'phase': 'tasks', 'review': False,
                    'groups': [{'id': 'group_1', 'tasks': [{'id': 'task-original'}], 'concurrency': 1}]}],
        'resources': {}, 'definitions': definitions, 'review_contract': admission.digest([]),
        'target': target, 'helper_manifest': hashes, 'snapshot': snapshot}
    plan['fingerprint'] = admission.digest(plan)
    return plan


class RepositoryRecoveryRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('repository recovery rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.plan = plan_value()

    def changed(self, mutate):
        value = copy.deepcopy(self.plan)
        mutate(value)
        value['fingerprint'] = admission.digest({k: v for k, v in value.items() if k != 'fingerprint'})
        return value

    def test_owner_and_complete_plan_associations_refuse_corruption(self):
        self.assertEqual(recovery._drafting_identity(self.plan), 'repository_run')
        for key, value in [('target', {}), ('logical_run', 'foreign'), ('pr', {'url': 'https://github.com/o/r/pull/7'}),
                          ('kind', 'future-issue'), ('runtime', {'execution_fingerprint': 'foreign'}), ('helper_manifest', {})]:
            with self.subTest(field=key), self.assertRaises(ValueError):
                recovery._drafting_identity(self.changed(lambda p: p.update({key: value})))

    def test_rehashed_target_capture_raw_content_path_and_required_fields_stay_bound(self):
        self.assertEqual(recovery._drafting_identity(self.plan), 'repository_run')
        mutations = [lambda p: p['target'].update(entry='dk-issue'),
            lambda p: p['target']['request'].update(instructions='foreign'),
            lambda p: p['snapshot'].update(head='f' * 40),
            lambda p: p['snapshot']['drafting']['evidence']['changes']['raw']['untracked'][0]['content'].update(data='Zm9yZWlnbg=='),
            lambda p: p['snapshot']['drafting']['evidence']['changes']['raw']['untracked'][0].update(path_base64='Li4vZXNjYXBl'),
            lambda p: p['snapshot']['drafting']['evidence']['changes'].pop('raw'), lambda p: p.pop('definitions')]
        for index, mutate in enumerate(mutations):
            with self.subTest(injury=index), self.assertRaises(ValueError):
                recovery._drafting_identity(self.changed(mutate))

    def test_displayed_source_cannot_be_substituted_with_a_self_consistent_text_hash(self):
        self.assertEqual(recovery._drafting_identity(self.plan), 'repository_run')
        def injure(plan):
            source = plan['snapshot']['drafting']['evidence']['sources'][1]
            source['text'] = 'foreign staged source with a self-consistent text hash'
            source['sha256'] = hashlib.sha256(source['text'].encode()).hexdigest()
        with self.assertRaisesRegex(recovery.RecoveryError, 'raw and displayed source'):
            recovery._drafting_identity(self.changed(injure))

    def test_effective_context_is_bound_to_settings_fixed_prompt_and_contract(self):
        self.assertEqual(recovery._drafting_identity(self.plan), 'repository_run')
        mutations = [lambda p: p['snapshot']['drafting']['options'].update(max_line_length=900),
            lambda p: p['snapshot']['drafting'].update(options=[]),
            lambda p: p['snapshot']['drafting'].update(role_prompt='foreign governing role'),
            lambda p: p['snapshot']['drafting'].update(contract='foreign report contract'),
            lambda p: p.update(settings={'future': {}}),
            lambda p: p.update(settings={'drafting': {'dk-issue': {}}}),
            lambda p: p.update(settings={'drafting': {'dk-commit-message': {'subject_target_length': True}}}),
            lambda p: p.update(settings={'drafting': {'dk-commit-message': {'subject_target_length': 0}}}),
            lambda p: p.update(settings={'drafting': {'dk-commit-message': {'subject_target_length': 1001}}}),
            lambda p: p.update(settings={'drafting': {'dk-commit-message': {'future': 3}}})]
        for index, mutate in enumerate(mutations):
            changed = self.changed(mutate)
            changed['snapshot']['settings'] = copy.deepcopy(changed['settings'])
            changed['fingerprint'] = admission.digest({k: v for k, v in changed.items() if k != 'fingerprint'})
            with self.subTest(injury=index), self.assertRaises(ValueError):
                recovery._drafting_identity(changed)

    def test_context_options_keep_integer_types_for_defaults_and_boundary_values(self):
        original = self.plan['snapshot']['drafting']
        self.assertIsNone(recovery._drafting_context(original, {}))
        boundary = {**copy.deepcopy(original), 'options': {'subject_target_length': 1,
            'body_wrap_length': 1000, 'max_line_length': 1000}}
        settings = {'drafting': {'dk-commit-message': copy.deepcopy(boundary['options'])}}
        self.assertIsNone(recovery._drafting_context(boundary, settings))
        for context, selected, value in ((original, {}, 72.0), (boundary, settings, True)):
            changed = copy.deepcopy(context)
            changed['options']['subject_target_length'] = value
            with self.subTest(value=value), self.assertRaisesRegex(recovery.RecoveryError, 'effective context'):
                recovery._drafting_context(changed, selected)

    def test_raw_codec_checks_encoding_length_hash_canonical_base64_and_path(self):
        changes = self.plan['snapshot']['drafting']['evidence']['changes']
        self.assertIsNone(recovery._drafting_raw(changes))
        for change in ({'encoding': 'hex'}, {'bytes': True}, {'bytes': 23}, {'sha256': '0' * 64},
                       {'data': '*not-base64*'}, {'data': 'Zm9yZWlnbg=='}):
            value = copy.deepcopy(changes)
            value['raw']['untracked'][0]['content'].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                recovery._drafting_raw(value)
        for path in ('Li4vZXNjYXBl', 'L2Fic29sdXRl', '', 'bmV3Ly90eHQ='):
            value = copy.deepcopy(changes)
            value['raw']['untracked'][0]['path_base64'] = path
            with self.subTest(path=path), self.assertRaises(ValueError):
                recovery._drafting_raw(value)

    def test_run_ownership_marker_joins_original_plan_without_a_pr_group(self):
        namespace = Path('/unit/repositories/' + '0' * 32)
        path = namespace / 'runs' / (hashlib.sha256(b'repository_run').hexdigest() + '.sqlite')
        reference = 'artifacts/' + 'a' * 64 + '.json'
        marker = (admission.digest(['drafting_prepare_binding', 'repository_run']), 'drafting_prepare_binding',
                  self.plan['fingerprint'], 'complete', reference)
        markers = [marker]
        def query(sql):
            if sql == 'SELECT id FROM groups':
                return []
            if sql == "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'":
                return SimpleNamespace(fetchone=lambda: (1,))
            self.assertEqual(sql, "SELECT id,kind,input,state,result FROM operations WHERE kind IN ('issue_prepare_binding','drafting_prepare_binding')")
            return SimpleNamespace(fetchall=lambda: markers)
        db = SimpleNamespace(execute=Mock(side_effect=query))
        with patch.object(recovery, '_issue_plan', return_value=self.plan) as reader:
            self.assertEqual(recovery._run_identity(db, path, namespace), 'repository_run')
            reader.assert_called_once_with(namespace, reference)
            for index, value in ((0, 'foreign'), (2, 'foreign'), (3, 'uncertain'), (1, 'issue_prepare_binding')):
                changed = list(marker)
                changed[index] = value
                markers = [tuple(changed)]
                with self.subTest(field=index), self.assertRaises(ValueError):
                    recovery._run_identity(db, path, namespace)
