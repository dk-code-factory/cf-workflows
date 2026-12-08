"""Retained repository issue identity rules using literal plans and SQL read ports."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, recovery


def plan_value():
    request = {'repository': 'github.com/owner/repo', 'instructions': 'Compare the original complete issue.',
               'logical_run': 'repository_run', 'authorizations': {}}
    controls = {'entry': 'dk-issue-alternatives', 'mode': 'review', 'tasks': ['issue-alternatives'],
                'settings': {'alternatives': {'requirements': [{'source': 'issue:27', 'text': 'Retain constraints.'}]}}}
    capture = {'target': 'a' * 40, 'target_tree': 'b' * 40,
        'pins': {'target': 'a' * 40, 'head': 'a' * 40, 'pr': None, 'changed': [],
                 'readable': {'git:code.py': 'c' * 40}, 'gaps': []},
        'guidance': {'AGENTS.md': {'text': 'Preserve source evidence.',
            'sha256': hashlib.sha256(b'Preserve source evidence.').hexdigest()}},
        'resource_digests': {'code.py': 'd' * 64}, 'dirty': False}
    subject = {'kind': 'issue-alternatives-subject-v1', 'repository': request['repository'],
        'root': '/original/unavailable-checkout', 'request': copy.deepcopy(request),
        'controls': controls, 'execution_fingerprint': 'original-execution', 'capture': copy.deepcopy(capture)}
    hashes = {'prfix/app.py': 'e' * 64}
    definitions = {role: 'f' * 64 for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
    task = {'id': 'task-original', 'kind': 'alternatives', 'writes': False, 'skill': 'issue-alternatives',
        'alternatives': {'entry': 'dk-issue-alternatives', 'delegate': 'dk-issue-alternatives',
                         'scope': 'whole-problem', 'through': 'analysis', 'caller': None},
        'stage_definitions': {'leaf': '1' * 64, 'verifier': '2' * 64},
        'implementation': admission.digest(hashes), 'runtime_fingerprint': 'original-execution',
        'definition': 'leaf', 'definition_digest': definitions['leaf']}
    value = {'format': 'cf-workflows-dk-pr-fix-v1', 'mode': 'review', 'logical_run': 'repository_run',
        'pr': None, 'instructions': request['instructions'], 'options': {}, 'settings': copy.deepcopy(controls['settings']),
        'runtime': {'execution_fingerprint': 'original-execution'}, 'execution_fingerprint': 'original-execution',
        'turns': 8, 'authorizations': {}, 'limits': {}, 'tasks': [task],
        'stages': [{'kind': 'alternatives', 'phase': 'tasks'}], 'resources': copy.deepcopy(capture['resource_digests']),
        'definitions': definitions, 'review_contract': admission.digest([]), 'kind': 'issue-alternatives',
        'repository': request['repository'], 'issue_request': request, 'issue_subject': subject,
        'helper_manifest': hashes, 'snapshot': copy.deepcopy(capture)}
    value['fingerprint'] = admission.digest(value)
    return value


class IssueRecoveryRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('issue recovery rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.plan = plan_value()
        self.namespace = Path('/unit/repositories/' + '0' * 32)
        self.path = self.namespace / 'runs' / (hashlib.sha256(b'repository_run').hexdigest() + '.sqlite')
        self.reference = 'artifacts/' + 'a' * 64 + '.json'
        self.marker = (admission.digest(['issue_prepare_binding', 'repository_run']), 'issue_prepare_binding',
                       self.plan['fingerprint'], 'complete', self.reference)
        self.runs, self.markers = [], [self.marker]
        self.db = Mock()
        self.db.execute.side_effect = self.query

    def query(self, sql):
        if sql == 'SELECT id FROM groups':
            return [(run,) for run in self.runs]
        if sql == "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'":
            return SimpleNamespace(fetchone=lambda: (1,))
        self.assertEqual(sql, "SELECT id,kind,input,state,result FROM operations WHERE kind IN ('issue_prepare_binding','drafting_prepare_binding')")
        return SimpleNamespace(fetchall=lambda: self.markers)

    def changed(self, mutate):
        value = copy.deepcopy(self.plan)
        mutate(value)
        value['fingerprint'] = admission.digest({k: v for k, v in value.items() if k != 'fingerprint'})
        return value

    def test_owner_and_complete_plan_associations_refuse_corruption(self):
        self.assertEqual(recovery._issue_identity(self.plan), 'repository_run')
        for key, value in [('repository', 'github.com/foreign/repo'), ('logical_run', 'foreign'),
                          ('pr', {'url': 'https://github.com/o/r/pull/7'}), ('kind', 'future-issue'),
                          ('runtime', {'execution_fingerprint': 'foreign'}), ('helper_manifest', {})]:
            changed = self.changed(lambda p: p.update({key: value}))
            with self.subTest(field=key), self.assertRaises(ValueError):
                recovery._issue_identity(changed)

    def test_subject_request_capture_pins_and_required_schema_remain_bound_when_rehashed(self):
        mutations = [lambda p: p['issue_subject']['controls'].update(entry='dk-commit-message'),
            lambda p: p['issue_subject']['request'].update(instructions='foreign'),
            lambda p: p['issue_subject']['capture'].update(dirty=True),
            lambda p: p['snapshot']['pins'].update(head='f' * 40), lambda p: p.pop('definitions'),
            lambda p: p.update(extra=True)]
        self.assertEqual(recovery._issue_identity(self.plan), 'repository_run')
        for index, mutate in enumerate(mutations):
            with self.subTest(injury=index), self.assertRaises(ValueError):
                recovery._issue_identity(self.changed(mutate))

    def test_source_guidance_readable_and_resource_digests_require_original_shapes_and_bytes(self):
        mutations = [lambda p: p['issue_subject']['capture']['guidance']['AGENTS.md'].update(text='Changed guidance'),
            lambda p: p['issue_subject']['capture']['pins']['readable'].update({'code.py': 'c' * 40}),
            lambda p: p['issue_subject']['capture']['resource_digests'].update({'code.py': 'bad'})]
        self.assertEqual(recovery._issue_identity(self.plan), 'repository_run')
        for index, mutate in enumerate(mutations):
            changed = self.changed(mutate)
            changed['snapshot'] = copy.deepcopy(changed['issue_subject']['capture'])
            changed['resources'] = copy.deepcopy(changed['issue_subject']['capture']['resource_digests'])
            changed['fingerprint'] = admission.digest({k: v for k, v in changed.items() if k != 'fingerprint'})
            with self.subTest(injury=index), self.assertRaises(ValueError):
                recovery._issue_identity(changed)

    def test_retained_task_role_stage_definition_and_implementation_associations_refuse_substitution(self):
        self.assertEqual(recovery._issue_identity(self.plan), 'repository_run')
        for change in ({'writes': True}, {'skill': 'pr-alternatives'}, {'implementation': '0' * 64},
                       {'runtime_fingerprint': 'foreign'}, {'definition_digest': '0' * 64},
                       {'stage_definitions': {'leaf': '1' * 64}}):
            changed = self.changed(lambda p: p['tasks'][0].update(change))
            with self.subTest(change=change), self.assertRaisesRegex(recovery.RecoveryError, 'compiler association'):
                recovery._issue_identity(changed)

    def test_run_marker_joins_real_plan_identity_and_rejects_foreign_marker_fields(self):
        with patch.object(recovery, '_issue_plan', return_value=self.plan) as reader:
            self.assertEqual(recovery._run_identity(self.db, self.path, self.namespace), 'repository_run')
            reader.assert_called_once_with(self.namespace, self.reference)
            for index, value in ((0, 'foreign'), (2, 'foreign'), (3, 'uncertain')):
                marker = list(self.marker)
                marker[index] = value
                self.markers = [tuple(marker)]
                with self.subTest(field=index), self.assertRaisesRegex(recovery.RecoveryError, 'ownership marker'):
                    recovery._run_identity(self.db, self.path, self.namespace)
            marker = list(self.marker)
            marker[1] = 'drafting_prepare_binding'
            self.markers = [tuple(marker)]
            with self.assertRaises(ValueError):
                recovery._run_identity(self.db, self.path, self.namespace)

    def test_missing_duplicate_and_mixed_pr_repository_owners_are_refused_before_plan_read(self):
        with patch.object(recovery, '_issue_plan') as reader:
            for runs, markers in (([], []), ([], [self.marker, self.marker]),
                                  (['repository_run'], [self.marker]), (['a', 'b'], [])):
                self.runs, self.markers = runs, markers
                with self.subTest(runs=runs, markers=markers), self.assertRaisesRegex(recovery.RecoveryError, 'one original group'):
                    recovery._run_identity(self.db, self.path, self.namespace)
            reader.assert_not_called()
            self.runs, self.markers = ['repository_run'], []
            self.assertEqual(recovery._run_identity(self.db, self.path, self.namespace), 'repository_run')
            reader.assert_not_called()

    def test_repository_and_original_pr_owner_must_match_hashed_store_filename(self):
        with patch.object(recovery, '_issue_plan', return_value=self.plan):
            self.assertEqual(recovery._run_identity(self.db, self.path, self.namespace), 'repository_run')
            for runs, markers in (([], [self.marker]), (['repository_run'], [])):
                self.runs, self.markers = runs, markers
                with self.subTest(runs=runs), self.assertRaisesRegex(recovery.RecoveryError, 'identity differs from its name'):
                    recovery._run_identity(self.db, self.path.with_name('foreign.sqlite'), self.namespace)

    def test_plan_reference_and_namespace_grammar_refuse_before_opening_source(self):
        stop = BaseException('valid plan reference reached owned artifact read port')
        opened = Mock(side_effect=stop)
        port = SimpleNamespace(open=opened, O_RDONLY=0, O_DIRECTORY=1, O_NOFOLLOW=2)
        with patch.object(recovery, 'os', port):
            for reference in ('/outside/plan.json', '../plan.json', 'artifacts/short.json', None):
                with self.subTest(reference=reference), self.assertRaises(recovery.RecoveryError):
                    recovery._issue_plan(self.namespace, reference)
            for namespace in ('relative/path', '/unit/../outside'):
                with self.subTest(namespace=namespace), self.assertRaises(recovery.RecoveryError):
                    recovery._issue_plan(namespace, self.reference)
            opened.assert_not_called()
            with self.assertRaises(BaseException) as reached:
                recovery._issue_plan(self.namespace, self.reference)
            self.assertIs(reached.exception, stop)
            opened.assert_called_once_with('/', 3)
