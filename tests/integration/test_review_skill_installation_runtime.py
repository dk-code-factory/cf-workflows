"""Tests that require the real agent-workflow engine."""
from test_review_skill_installation import *
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from cf_workflows import admission, dk_pr_fix, dk_pr_review, skill_installation, skills
from test_admission import Fixture, skill_offering
from test_semantic import Engine, Transport, verdict
import test_skill_installation_runtime as skill_fixture
import test_review_skill_installation as _offline

class ReviewFixtures(Fixture):
    def setUp(self):
        super().setUp()
        self.install = self.base / 'installed source'
        shutil.copytree(dk_pr_fix.INSTALL, self.install)
        self.home = self.base / 'state home'

    def prepared(self):
        transport = Transport(Engine(), [verdict('accepted')],
                              skill_offering('codex-app-server', admission.CODEX_SKILL_PROFILE))
        return dk_pr_review.preflight(request=self.request, configuration=None,
            invocation={'skills': [self.skill(model='claude-sonnet-4-6')], 'options': {
                'tasks': [{'stage': 'reviews'}],
                'reviewers': [[{'task': 'review', 'skill': 'lint-skill'}, 'review']], 'finalizers': []}},
            deployment=self.skill_deployment('codex-app-server'), repository=self.repo,
            install=self.install, roots={'skills': self.skills_root}, home=self.home, transport=transport)

    @staticmethod
    def operations(selected, sibling):
        operations = skill_fixture.Specialization._skill_fixture_operations(selected, sibling)
        helpers = [item for item in operations if item['uses'] == 'action-v1' and item['phase'] == 'execute']
        stage = helpers[1]['result']['stages'][0]
        stage.update(kind='reviews', review=True, fix=False)
        claim = copy.deepcopy(helpers[3]['result'])
        claim.update(claim='fixture-claim-verifier', definition='verifier', prompt='Verify the reviewers independently.',
                     task_input={'task': {'id': 'finding_verification'}})
        accepted = copy.deepcopy(helpers[4]['result'])
        status = {'complete': True, 'agent': 'fixture-verifier', 'structured': {}}
        results = [item['result'] for item in helpers[:9]] + [claim, accepted, status] + [
            item['result'] for item in helpers[9:]]
        operations = [{'uses': 'action-v1', 'phase': 'execute', 'call': number, 'result': result,
                       'evidence': {'fixture': number}, 'receipt': {'id': str(number)}}
                      for number, result in enumerate(results, 1)]
        # Nested scheduling plus completed reopen/resume must not replay any operation.
        operations.extend({'uses': 'action-v1', 'phase': 'bindings', 'call': number, 'result': {'target': 'fixture'}}
                          for number in range(1, 191))
        operations.extend({'uses': 'action-v1', 'phase': 'validate_checkpoint', 'call': number}
                          for number in range(1, 163))
        native = [item for item in skill_fixture.Specialization._skill_fixture_operations(selected, sibling)
                  if item['uses'] == 'agent/run']
        operations.extend(native + [{**copy.deepcopy(native[1]), 'call': 3}])
        return operations

    def test_engine_review_checks_independent_dispatch_and_selected_skill_recovery(self):
        engine = os.environ.get('CF_REVIEW_SKILL_ENGINE')
        if not engine:
            self.skipTest('set CF_REVIEW_SKILL_ENGINE to pinned development CLI for incoming-review skill fixtures')
        result = self.prepared()
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual(result['workflow'], dk_pr_review.WORKFLOW)
        dk_pr_fix.stage_request(result)
        retained = Path(result['installation']['root'])
        original = {str(path.relative_to(retained)): path.read_bytes()
                    for path in retained.rglob('*') if path.is_file()}
        root = self.base / 'incoming review fixture installation'
        shutil.copytree(retained, root)
        selected = next(iter(result['inputs']['supplied_bindings']))
        sibling = next(item['occurrence'] for item in skills.session_plan(result)['occurrences'] if not item['skills'])
        inputs = copy.deepcopy(result['inputs'])
        inputs['turns'] = 2
        case = {'name': 'incoming-review-selected-and-verifier', 'skill': 'dk-pr-review',
                'runtime': 'codex-app-server', 'skill-profile': 'fixture-local-codex-skill-v1',
                'inputs': inputs, 'secrets': {'github_token': 'synthetic-review-fixture-never-a-credential'},
                'operations': self.operations(selected, sibling),
                'controls': [{'action': 'reopen', 'expect-state': 'succeeded', 'invocation-count': 17},
                             {'action': 'resume', 'expect-state': 'succeeded', 'invocation-count': 17}],
                'expect': {'state': 'succeeded', 'invocation-count': 17, 'sessions': 3,
                           'worker-remaining': [1, 1, 1]}}
        import yaml
        descriptor = yaml.safe_load((root / 'plugin.yaml').read_text())
        workflows = {item['name']: item['workflow'] for item in descriptor['skills']}
        for path in (root / 'fixtures').glob('*.yaml'):
            suite = yaml.safe_load(path.read_text())
            for existing in suite['cases']:
                declared = yaml.safe_load((root / workflows[existing['skill']]).read_text())['on']['workflow_call']['inputs']
                existing.setdefault('inputs', {}).update({key: value for key, value in inputs.items()
                                                         if key.startswith('supplied_') and key in declared})
            path.write_text(json.dumps(suite))
        cases = [case]
        for variant in ('missing', 'foreign-session', 'wrong-digest'):
            negative = copy.deepcopy(case)
            negative.update(name='incoming-review-' + variant, controls=[],
                            expect={'state': 'needs_attention', 'error': 'skill', 'invocation-count': 5, 'sessions': 1})
            native = next(item for item in negative['operations'] if item['uses'] == 'agent/run')
            if variant == 'missing':
                del native['skill-events']
            elif variant == 'foreign-session':
                native['skill-events'][0]['session'] = 'foreign-session'
            else:
                native['skill-events'][0]['body-sha256'] = '0' * 64
            negative['operations'] = [item for item in negative['operations']
                if (item['uses'] == 'agent/run' and item['call'] == 1)
                or (item['uses'] == 'action-v1' and item['call'] <= {
                    'execute': 4, 'bindings': 31, 'validate_checkpoint': 23}[item['phase']])]
            cases.append(negative)
        (root / 'fixtures' / 'review-selected.yaml').write_text(json.dumps({'schema-version': 1, 'cases': cases}))
        completed = subprocess.run([engine, 'plugin', 'test', '--json', str(root)], capture_output=True,
                                   text=True, timeout=120,
                                   env={'PATH': os.environ.get('PATH', ''), 'HOME': str(self.base / 'empty home')})
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        report = json.loads(completed.stdout)
        actual = next(item for item in report['cases'] if item['name'] == case['name'])
        self.assertEqual((report['passed'], report['evidence'], report['diagnostics']),
                         (True, 'fixture-control-flow', []))
        self.assertEqual(len(report['cases']), 45)  # All 41 shipped cases plus four incoming-review cases.
        native = [item for item in actual['invocations'] if item['uses'] == 'agent/run']
        self.assertEqual(len(native), 3)
        # Historical invocations establish initial dispatch independence. Public
        # recovery checks expose session cardinality and remaining budgets, not
        # the retained ordinary-reviewer/verifier worker-to-session mapping.
        self.assertEqual(len({item['worker'] for item in native}), 3)
        self.assertEqual(len({item['session'] for item in native}), 3)
        self.assertTrue(native[2]['prompt'].startswith('Verify the reviewers independently.'))
        self.assertEqual(actual['invocation-count'], 17)
        self.assertEqual(actual['worker-remaining'], [1, 1, 1])
        # The recovered skill summary separately binds the selected identity.
        [observation] = actual['skills']
        self.assertEqual((observation['worker'], observation['session']),
                         (native[0]['worker'], native[0]['session']))
        self.assertEqual((observation['profile'], observation['observations'], observation['complete']),
                         ('fixture-local-codex-skill-v1', 1, True))
        self.assertNotEqual(observation['profile'], admission.CODEX_SKILL_PROFILE)
        for field in ('plan', 'source-digest'):
            self.assertRegex(observation[field], r'^[0-9a-f]{64}$')
        executed = [item['input'] for item in actual['invocations']
                    if item['uses'] == 'action-v1' and item['phase'] == 'execute']
        prepare = next(item for item in executed if item.get('operation') == 'prepare')
        self.assertEqual(prepare['payload']['controls']['mode'], 'review')
        self.assertTrue(all(not value for value in prepare['payload']['controls']['permissions'].values()))
        self.assertEqual([item['payload']['task'] for item in executed if item.get('operation') == 'claim'],
                         [selected, sibling, 'finding_verification'])
        self.assertEqual([item.get('operation') for item in executed], [
            'snapshot_request', 'prepare', 'alignment_gate', 'claim', None, 'task_status',
            'claim', None, 'task_status', 'claim', None, 'task_status', 'coverage', 'completion'])
        for item, worker in zip((item for item in executed if 'results' in item), native):
            [completed_branch] = [branch for branch in item['results'].values() if branch['status'] == 'succeeded']
            self.assertEqual(completed_branch['output']['agent'], worker['worker'])
        by_name = {item['name']: item for item in report['cases']}
        for variant in ('missing', 'foreign-session', 'wrong-digest'):
            rejected = by_name['incoming-review-' + variant]
            self.assertEqual((rejected['passed'], rejected['state'], rejected['invocation-count']),
                             (True, 'needs_attention', 5))
            rejected_native = [item for item in rejected['invocations'] if item['uses'] == 'agent/run']
            self.assertEqual(len(rejected_native), 1)
            [incomplete] = rejected['skills']
            self.assertFalse(incomplete['complete'])
            self.assertEqual((incomplete['worker'], incomplete['session']),
                             (rejected_native[0]['worker'], rejected_native[0]['session']))
        self.assertEqual(original, {str(path.relative_to(retained)): path.read_bytes()
                                   for path in retained.rglob('*') if path.is_file()})
        self.assertTrue(skill_installation.verify(result['specialization']))
