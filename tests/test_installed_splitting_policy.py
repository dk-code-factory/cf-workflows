"""Installed policy contract, using real Git/helpers and SCRIPTED semantic ports.

No engine, provider, native-session or remote conformance is claimed. Completed
claims and applied operations below are created only by the original helpers.
"""
import copy
import json
from pathlib import Path
import unittest

from test_dk_pr_fix_splitting import Fixture, LOCAL, PR_URL, reorganize, split
from test_dk_pr_fix import PreflightFixture, CAPABILITIES
from test_semantic import Engine, Transport, verdict
from prfix import app, splitting
from prfix.core import read_artifact, state_directory
from prfix.prepare import prepare
from cf_workflows import admission, dk_pr_fix, splitting as library


class PolicyFixture(Fixture):
    def setUp(self):
        super().setUp()
        self.host = PreflightFixture()
        self.host.setUp()
        self.addCleanup(self.host.doCleanups)
        self.engine = Engine()
        self.request = {'pr': PR_URL, 'instructions': 'Organize this PR.', 'logical_run': 'policy_fixture'}

    def admitted(self, name, policy=None, *, installed=True, sessions=None, configuration=None, **extra):
        sessions = [verdict('accepted')] if sessions is None else sessions
        self.transport = Transport(self.engine, sessions, CAPABILITIES)
        options = extra.pop('options', {})
        invocation = extra.pop('invocation', None)
        if policy is not None:
            if name == 'dk-commit-split':
                options = {**options, 'policy': {'prompt': policy}}
            else:
                # The PR entry has no policy option: its existing configured
                # cleanup prompt goes through the same original semantic chain.
                configuration = self.configuration(name, policy)
        call = library.installed if installed else library.preflight
        return call(name, request=self.request, configuration=configuration, deployment=self.host.deployment,
                    repository=self.root, transport=self.transport, invocation=invocation, options=options,
                    install=self.host.clean, **({'home': self.host.home} if installed else {}), **extra)

    def configuration(self, name, policy):
        scope = {'id': 'me', 'selector': {'kind': 'personal', 'id': 'me'}, 'options': {},
                 'permissions': {}, 'prompts': [{'id': 'repository-policy', 'slot': 'cleanup',
                    'target': library.ENTRIES[name]['adapter'], 'text': policy}], 'skills': [], 'preferences': []}
        return {'schema_version': 1, 'kind': 'configuration', 'suite': 'cf-workflows', 'revision': 'rev-1',
                'scopes': [scope], 'resources': [], 'admission': {'structural': 'pending', 'semantic': None,
                    'request_id': None, 'context_digest': None, 'resource_digest': None,
                    'capability_digest': None, 'evidence_refs': []}}

    def retained_plan(self, name, result, *, max_passes=1):
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        projected = result if 'inputs' in result else dk_pr_fix.workflow_projection(result['snapshot'])
        controls = copy.deepcopy(projected['inputs'])
        controls.pop('request')
        controls.update(mode='fix', entry=name)
        controls['permissions'] = {setting: False for setting in library.INSTALLED_PERMISSIONS[name].values()}
        controls['settings'] = self.local(name, **({'max_passes': max_passes} if name == 'dk-commit-split' else {}))
        request = copy.deepcopy(projected.get('request_document', result.get('state', {}).get('request_document')))
        output = prepare(self.root, request, controls, 'exec-policy', self.github, self.definitions)
        return read_artifact(self.root, output['plan'])


class Admission(PolicyFixture):
    def test_literal_policy_reaches_original_retained_assignment(self):
        text = 'Preserve every author; explain each proposed boundary.'
        result = self.admitted('dk-commit-split', text)
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual(self.transport.calls['validator_session'], 1)
        self.assertEqual(result['inputs']['prompts'], [{'id': 'commit-policy', 'slot': 'cleanup',
                         'target': 'inspect-commits', 'text': text}])
        self.assertNotIn('policy', result['inputs']['settings'].get('splitting', {}).get('dk-commit-split', {}))
        self.assertEqual(result['state']['request_document'], {**self.request, 'authorizations': {}})
        plan = self.retained_plan('dk-commit-split', result)
        claimed = self.claim(plan, self.ledger(plan))
        self.assertTrue(claimed['invoke'])
        assignment = claimed['task_input']
        self.assertEqual(assignment['splitting']['policy'], text)
        self.assertEqual(assignment['task']['prompts'], [{'id': 'commit-policy', 'slot': 'cleanup', 'text': text}])
        self.assertEqual((self.head(), self.pushes()), (self.commit, 0))

    def test_configured_policy_and_governing_text_are_declared_by_both_entries(self):
        for name in library.ENTRIES:
            with self.subTest(entry=name):
                config = self.configuration(name, 'Keep all source trailers.')
                config['scopes'][0]['options'] = {'requirements': ['Assess every commit.'],
                                                 'prohibitions': ['Never change another author.']}
                result = self.admitted(name, configuration=config)
                self.assertEqual(result['preflight'], 'admitted', result.get('error'))
                self.assertEqual(result['inputs']['policy'], {'requirements': ['Assess every commit.'],
                                                            'prohibitions': ['Never change another author.']})
                import yaml
                wrapper = yaml.safe_load((self.host.clean / library.ENTRY_WORKFLOWS[name]).read_text())
                declared = wrapper['on']['workflow_call']['inputs']
                forwarded = wrapper['jobs']['splitting']['with']
                for key, kind, empty in [('prompts', 'array', []), ('policy', 'object', {})]:
                    self.assertEqual(declared[key], {'type': kind, 'default': empty})
                    self.assertEqual(forwarded[key], '${{ inputs.' + key + ' }}')
                plan = self.retained_plan(name, result)
                task = splitting.occurrence(plan)
                self.assertEqual(task['prompts'][0]['text'], 'Keep all source trailers.')
                self.assertEqual(task['policy'], result['inputs']['policy'])


class Coverage(PolicyFixture):
    def applied_policy(self, name):
        original = self.admitted(name, 'Explain all boundaries.', installed=False)
        plan = self.retained_plan(name, original)
        # Both immutable proposals are genuinely prepared while the checkout
        # is still the PR head. Later currentness must honor the changed task
        # on the original operation's applied local result.
        changed = self.admitted(name, 'Preserve the complete series; explain all boundaries.', installed=False)
        changed_plan = self.retained_plan(name, changed)
        ledger = self.ledger(plan)
        claimed = self.assessed(plan, ledger, reorganize if name == 'dk-commit-split' else split)
        self.assertEqual(claimed['task_input']['splitting']['policy'], 'Explain all boundaries.')
        operation = self.stage(plan, ledger)[1]
        self.assertIn(operation['status'], ('applied', 'prepared'))
        snapshot = app._snapshot(self.root, self.github, plan)
        task = splitting.occurrence(plan)
        saved = splitting.binding(ledger, task, snapshot)
        self.assertTrue(saved)
        self.assertIsNotNone(app._current(ledger, snapshot, task))
        changed_task = splitting.occurrence(changed_plan)
        self.assertEqual(task['id'], changed_task['id'])
        self.assertNotEqual(task['prompts'], changed_task['prompts'])
        self.assertEqual(dk_pr_fix.workflow_projection(original['snapshot'])['request_document'],
                         dk_pr_fix.workflow_projection(changed['snapshot'])['request_document'])
        current_snapshot = app._snapshot(self.root, self.github, changed_plan)
        self.assertIsNone(splitting.binding(ledger, changed_task, current_snapshot),
                          'old applied coverage survived a changed admitted governing task')
        self.assertIsNone(app._current(ledger, current_snapshot, changed_task))
        self.assertEqual(splitting.listing(self.root, self.github, ledger, changed_plan, current_snapshot)['items'], [])
        if name == 'dk-commit-split':
            self.assertEqual(splitting.build(self.root, self.github, ledger, changed_plan, {})['status'], 'exhausted')
        self.assertEqual((self.sessions[library.ENTRIES[name]['adapter']], self.pushes()), (1, 0))
        return plan, ledger, task, snapshot, claimed

    def test_exhausted_commit_coverage_requires_original_governing_task(self):
        self.applied_policy('dk-commit-split')

    def test_applied_pr_split_coverage_requires_original_governing_task(self):
        self.applied_policy('dk-pr-split')

    def test_missing_or_foreign_original_assignment_holds(self):
        plan, ledger, task, snapshot, claimed = self.applied_policy('dk-pr-split')
        # Injure only the original immutable assignment fixture after genuine
        # acceptance/apply; no accepted claim/operation rows are manufactured.
        row = ledger.db.execute('SELECT assignment FROM claims WHERE id=?', (claimed['claim'],)).fetchone()
        path = state_directory(self.root) / row['assignment']
        original = path.read_bytes()
        assignment = json.loads(original)
        for kind in ('claim', 'task', 'missing'):
            with self.subTest(injury=kind):
                try:
                    if kind == 'missing':
                        path.unlink()
                    else:
                        changed = copy.deepcopy(assignment)
                        if kind == 'claim': changed['claim'] = 'foreign-claim'
                        else: changed['task']['id'] = 'foreign-task'
                        path.write_text(json.dumps(changed))
                    with self.assertRaises((ValueError, OSError)):
                        splitting.binding(ledger, task, snapshot)
                finally:
                    path.write_bytes(original)
        self.assertIsNotNone(splitting.binding(ledger, task, snapshot))


class Refusals(PolicyFixture):
    def test_clarification_final_text_is_not_replaced_by_original_option(self):
        for action, text, expected in [('replace', 'Preserve every author.', ['Preserve every author.']),
                                       ('remove', None, []),
                                       ('supplement', 'Assess every commit.', ['Original policy.', 'Assess every commit.'])]:
            with self.subTest(answer=action):
                path = 'invocation.prompts[0]' + ('.text' if action == 'replace' else '')
                uncertain = [{'id': 'u1', 'paths': [path], 'question': 'Which boundaries should hold?'}]
                self.engine = Engine()
                waiting = self.admitted('dk-commit-split', 'Original policy.',
                                        sessions=[verdict('needs_clarification', uncertainties=uncertain)])
                self.assertEqual(waiting['preflight'], 'waiting', waiting.get('error'))
                answer = {'action': action, **({'paths': [path]} if action == 'remove' else {}),
                          **({'path': path} if action == 'replace' else {}),
                          **({'text': text} if text else {})}
                self.engine.answer('gate-1', 'answer-1', answer)
                resolved = [{'id': 'u1', 'paths': [path], 'detail': 'The user selected the policy.'}]
                result = self.admitted('dk-commit-split', 'Original policy.',
                                       sessions=[] if action == 'remove' else [verdict('accepted', resolved=resolved)])
                self.assertEqual(result['preflight'], 'admitted', result.get('error'))
                self.assertEqual([p['text'] for p in result['inputs'].get('prompts', [])], expected)
                self.assertNotIn('policy', result['inputs']['settings'].get('splitting', {}).get('dk-commit-split', {}))
                plan = self.retained_plan('dk-commit-split', result)
                self.assertEqual([p['text'] for p in splitting.occurrence(plan).get('prompts', [])], expected)

    def test_null_and_unsupported_authority_inputs(self):
        null = self.admitted('dk-commit-split', options={'policy': None}, sessions=[])
        self.assertEqual(null['preflight'], 'admitted', null.get('error'))
        self.assertNotIn('prompts', null['inputs'])
        self.assertNotIn('splitting', null['inputs']['settings'])
        for extra, path in [({'options': {'policy': {'skill': 'fixture:policy'}}}, 'options.policy'),
                            ({'invocation': {'prompts': []}}, 'invocation'),
                            ({'options': {'surprise': True}}, 'options.surprise')]:
            with self.subTest(input=path):
                result = self.admitted('dk-commit-split', sessions=[], **extra)
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path))
                self.assertFalse(self.transport.calls)
        for value in (None, {'prompt': 'Unassessed raw policy.'}):
            with self.subTest(raw_settings=value), self.assertRaisesRegex(ValueError, 'policy'):
                plan = {'settings': {'splitting': {'dk-commit-split': {'policy': value}}}}
                splitting.settings(plan, 'dk-commit-split')

    def test_semantic_refusal_never_prepares_target(self):
        for status in ('rejected', 'blocked'):
            with self.subTest(verdict=status):
                observed = verdict(status, conflicts=[{'id': 'c1', 'paths': ['invocation.prompts[0]'],
                    'detail': 'Policy conflicts with the request.'}]) if status == 'rejected' else verdict(status)
                result = self.admitted('dk-commit-split', 'Rewrite all authors.', sessions=[observed])
                self.assertNotEqual(result['preflight'], 'admitted')
                self.assertNotIn('inputs', result)
                self.assertEqual((self.sessions, self.pushes()), ({}, 0))


if __name__ == '__main__':
    unittest.main()
