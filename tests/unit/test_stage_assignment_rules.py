"""Stage assignment values and source-binding comparisons without workflow setup."""
import dk_pr_fix as _policy_helpers
from prfix import alternatives as alternatives_policy
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
from prfix import alternatives, app


class StageAssignmentRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('stage assignment attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.definitions = {'leaf': 'a' * 64, 'verifier': 'b' * 64}
        self.identity = {'entry': 'cf-workflows:dk-pr-fix', 'skill': 'cf-workflows:dk-issue-alternatives',
            'adapter': 'issue-alternatives', 'role': 'leaf', 'assignment': 'Compare the complete issue.',
            'checklist': [{'id': 'source-evidence'}], 'role_prompt': 'Evaluate the whole problem.',
            'prompts': [{'text': 'Use the original requirements.'}], 'agent': 'leaf', 'provider': 'engine',
            'definition_sha256': self.definitions['leaf'], 'verifier_sha256': self.definitions['verifier']}
        self.bound = SimpleNamespace(identity=self.identity, scope='whole-problem', instructions='Preserve evidence.',
            values={'comparison': {'mode': 'manual'}},
            pins={'target': 'c' * 40, 'head': 'd' * 40, 'pr': {'url': 'https://github.com/o/r/pull/7'},
                  'changed': ['code.py'], 'readable': {'z.py': 'e' * 64, 'code.py': 'f' * 64}},
            requirements={'title': 'Original issue', 'sources': ['issue:7']})

    def test_all_stages_preserve_identity_and_use_only_the_verifier_definition_for_verification(self):
        for stage, prompt in alternatives_policy.STAGE_PROMPTS.items():
            with self.subTest(stage=stage):
                result = alternatives.Walk.assignment(self.bound, stage, 'decision-original', 'claim-original',
                    {'evidence': ['source-original']})
                verifier = stage == 'verification'
                self.assertEqual(result['role'], 'verifier' if verifier else 'leaf')
                self.assertEqual(result['definition_sha256'], self.definitions['verifier' if verifier else 'leaf'])
                self.assertEqual(result['mode'], stage)
                self.assertEqual(result['stage_prompt'], prompt)
                self.assertEqual(result['decision'], 'decision-original')
                self.assertEqual(result['claim'], 'claim-original')
                for key in ('entry', 'skill', 'adapter', 'assignment', 'checklist', 'role_prompt', 'prompts', 'agent', 'provider'):
                    self.assertEqual(result[key], self.identity[key])
                self.assertEqual(result['tools'], 'read-only')
                self.assertEqual(result['skills'], [])
                self.assertFalse(result['writes'])
                self.assertFalse(result['publication'])
                self.assertEqual(result['instructions'], self.bound.instructions)
                self.assertEqual(result['scope'], self.bound.scope)
                self.assertEqual(result['context'], {'pins': {key: self.bound.pins[key] for key in ('target', 'head', 'pr', 'changed')},
                    'requirements': self.bound.requirements, 'evidence': ['source-original']})

    def test_assignment_detaches_options_and_stage_context_and_sorts_readable_sources(self):
        context = {'comparison': {'options': ['retain-original']}}
        before_options, before_context = copy.deepcopy(self.bound.values), copy.deepcopy(context)
        result = alternatives.Walk.assignment(self.bound, 'comparison', None, 'claim-original', context)
        self.assertEqual(list(result['readable']), ['code.py', 'z.py'])
        self.assertEqual(result['options'], before_options)
        self.assertEqual(result['context']['comparison'], context['comparison'])
        result['options']['comparison']['mode'] = 'auto'
        result['context']['comparison']['options'].append('other')
        result['readable']['code.py'] = '0' * 64
        self.assertEqual(self.bound.values, before_options)
        self.assertEqual(context, before_context)
        self.assertEqual(self.bound.pins['readable']['code.py'], 'f' * 64)

    def test_original_helper_refuses_changed_missing_or_extra_stage_bindings_before_snapshot(self):
        root, provider, ledger, plan = Path('/unit/workspace'), object(), object(), {}
        task = {'alternatives': {'scope': 'whole-problem'}, 'stage_definitions': self.definitions}
        invalid = [None, {}, {'leaf': self.definitions['leaf']}, {'verifier': self.definitions['verifier']},
            {**self.definitions, 'leaf': 'f' * 64}, {**self.definitions, 'verifier': 'f' * 64},
            {**self.definitions, 'unbound': 'c' * 64}]
        stop = BaseException('validated stage bindings reached the snapshot read port')
        with patch.object(alternatives, 'stage_definitions', return_value=self.definitions) as definitions, \
             patch.object(app, '_snapshot', side_effect=stop) as snapshot:
            for value in invalid:
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'stage definitions differ'):
                    alternatives._walk(root, provider, ledger, plan, {**task, 'stage_definitions': value})
            snapshot.assert_not_called()
            with self.assertRaises(BaseException) as reached:
                alternatives._walk(root, provider, ledger, plan, task)
            self.assertIs(reached.exception, stop)
            snapshot.assert_called_once_with(root, provider, plan)
            self.assertEqual(definitions.call_count, len(invalid) + 1)
