"""Tests that require the real agent-workflow engine."""
from test_skill_installation import *
import json
import copy
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
from cf_workflows import admission, dk_pr_fix, package, skill_installation, skills
from test_admission import Fixture, skill_offering
from test_semantic import Engine, Transport, verdict
import test_skill_installation as _offline

class Specialization(_offline.Specialization):
    @staticmethod
    def _skill_fixture_operations(selected, sibling):
        operations = _offline.Specialization._skill_fixture_operations(selected, sibling)
        limits = {'bindings': (125, 114), 'validate_checkpoint': (103, 92)}
        for phase, (original, current) in limits.items():
            calls = [item['call'] for item in operations if item.get('phase') == phase]
            assert calls == list(range(1, original + 1)), 'original skill fixture calls differ'
        return [item for item in operations if item.get('phase') not in limits
                or item['call'] <= limits[item['phase']][1]]

    test_literal_skill_branch_and_empty_siblings_preserve_independent_verifier = None
    test_direct_prepare_without_selected_skills_still_verifies_source = None
    test_original_bytes_survive_source_removal_and_missing_retained_artifacts_block = None
    test_preflight_uses_the_same_builtin_roots_for_admission_and_capture = None
    test_canonical_root_aliases_work_but_links_inside_the_root_reject = None
    test_interruption_after_install_rename_repairs_guard_before_return = None
    test_retained_manifest_requires_exact_v1_schema = None
    test_revised_saved_configuration_is_not_written_when_specialization_rejects = None
    test_pinned_model_and_supported_child_controls = None
    test_multiple_skills_keep_literal_resource_shapes_and_repeated_roles_distinct = None
    test_preset_custom_boundary_accepts_only_skills_through_specialization = None
    test_modified_source_or_stale_template_cannot_be_specialized = None
    def test_engine_checks_the_specialized_graph_without_provider_execution(self):
        engine = os.environ.get('CF_SKILL_ENGINE')
        if not engine:
            self.skipTest('set CF_SKILL_ENGINE to pinned development CLI for structural check')
        result = self.prepared()
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        dk_pr_fix.stage_request(result)
        completed = subprocess.run([engine, 'plugin', 'check', '--json', result['installation']['root']],
                                   capture_output=True, text=True, timeout=60)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_engine_runs_selected_skill_and_plain_sibling_with_completed_recovery(self):
        """Scripted boundaries exercise the actual specialized entry, never helpers/providers."""
        engine = os.environ.get('CF_SKILL_ENGINE')
        if not engine:
            self.skipTest('set CF_SKILL_ENGINE to pinned development CLI for skill fixtures')
        for provider in ('codex-app-server',):
            with self.subTest(provider=provider):
                result = self.prepared(provider=provider)
                self.assertEqual(result['preflight'], 'admitted', result.get('error'))
                dk_pr_fix.stage_request(result)
                retained = Path(result['installation']['root'])
                source_bytes = {str(path.relative_to(retained)): path.read_bytes()
                                for path in retained.rglob('*') if path.is_file()}
                root = self.base / (provider + ' fixture installation')
                shutil.copytree(retained, root)
                binding = next(iter(result['inputs']['supplied_bindings']))
                profile = ('fixture-local-claude-skill-v1' if provider == 'claude-sdk'
                           else 'fixture-local-codex-skill-v1')
                sibling = next(item['occurrence'] for item in skills.session_plan(result)['occurrences']
                               if not item['skills'])
                operations = self._skill_fixture_operations(binding, sibling)
                inputs = copy.deepcopy(result['inputs'])
                inputs['turns'] = 2
                case = {'name': 'selected-and-plain', 'skill': 'dk-pr-fix', 'runtime': provider,
                        'skill-profile': profile, 'inputs': inputs,
                        'secrets': {'github_token': 'synthetic-skill-fixture-never-a-credential'},
                        'operations': operations,
                        'controls': [{'action': 'reopen', 'expect-state': 'succeeded', 'invocation-count': 13},
                                     {'action': 'resume', 'expect-state': 'succeeded', 'invocation-count': 13}],
                        'expect': {'state': 'succeeded', 'invocation-count': 13, 'sessions': 2,
                                   'worker-remaining': [1, 1]}}
                # Only fixture stimuli differ in the disposable copy. The original
                # content-addressed specialization and its supplied inputs stay intact.
                fixture_dir = root / 'fixtures'
                # Specialization adds typed inputs only to declared forwarding
                # paths. Supply them to those existing cases, retaining all other
                # fixture stimuli and expected behavior.
                import yaml
                descriptor = yaml.safe_load((root / 'plugin.yaml').read_text())
                workflows = {item['name']: item['workflow'] for item in descriptor['skills']}
                for path in fixture_dir.glob('*.yaml'):
                    suite = yaml.safe_load(path.read_text())
                    for original in suite['cases']:
                        declared = yaml.safe_load((root / workflows[original['skill']]).read_text())['on']['workflow_call']['inputs']
                        original.setdefault('inputs', {}).update({key: value for key, value in inputs.items()
                                                                 if key.startswith('supplied_') and key in declared})
                    path.write_text(json.dumps(suite))
                cases = [case]
                for variant in ('missing', 'foreign-session', 'wrong-digest'):
                    negative = copy.deepcopy(case)
                    negative['name'] = variant
                    negative['controls'] = []
                    negative['expect'] = {'state': 'needs_attention', 'error': 'skill', 'invocation-count': 5, 'sessions': 1}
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
                            'execute': 4, 'bindings': 27, 'validate_checkpoint': 19}[item['phase']])]
                    cases.append(negative)
                claude = copy.deepcopy(case)
                claude.update(name='claude-catalog-effort-rejected', runtime='claude-sdk',
                              operations=[], controls=[],
                              expect={'error': 'Claude reasoning-effort requires the pinned local Sonnet 4.6 high profile',
                                      'invocation-count': 0, 'sessions': 0})
                claude['skill-profile'] = 'fixture-local-claude-skill-v1'
                cases.append(claude)
                (fixture_dir / 'selected.yaml').write_text(json.dumps({'schema-version': 1, 'cases': cases}))
                completed = subprocess.run([engine, 'plugin', 'test', '--json', str(root)],
                                           capture_output=True, text=True, timeout=120,
                                           env={'PATH': os.environ.get('PATH', ''), 'HOME': str(self.base / 'empty home')})
                self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                report = json.loads(completed.stdout)
                self.assertEqual((report['passed'], report['evidence'], report['diagnostics']),
                                 (True, 'fixture-control-flow', []))
                actual = next(item for item in report['cases'] if item['name'] == case['name'])
                native = [call for call in actual['invocations'] if call['uses'] == 'agent/run']
                self.assertEqual(len(native), 2)
                self.assertEqual(len(actual['skills']), 1)
                skill = actual['skills'][0]
                self.assertEqual((skill['worker'], skill['session']), (native[0]['worker'], native[0]['session']))
                self.assertNotEqual(native[0]['worker'], native[1]['worker'])
                self.assertNotEqual(native[0]['session'], native[1]['session'])
                self.assertEqual((skill['profile'], skill['observations'], skill['complete']), (profile, 1, True))
                for field in ('plan', 'source-digest'):
                    self.assertRegex(skill[field], r'^[0-9a-f]{64}$')
                self.assertEqual(source_bytes, {str(path.relative_to(retained)): path.read_bytes()
                                               for path in retained.rglob('*') if path.is_file()})
                self.assertTrue(skill_installation.verify(result['specialization']))
                by_name = {item['name']: item for item in report['cases']}
                for name in ('missing', 'foreign-session', 'wrong-digest'):
                    rejected = by_name[name]
                    self.assertEqual((rejected['passed'], rejected['state'], rejected['invocation-count']),
                                     (True, 'needs_attention', 5))
                    self.assertEqual(len(rejected['skills']), 1)
                    self.assertFalse(rejected['skills'][0]['complete'])
                    calls = [call for call in rejected['invocations'] if call['uses'] == 'agent/run']
                    self.assertEqual(len(calls), 1)
                    self.assertEqual((rejected['skills'][0]['worker'], rejected['skills'][0]['session']),
                                     (calls[0]['worker'], calls[0]['session']))
                claude_result = next(item for item in report['cases'] if item['name'] == claude['name'])
                self.assertEqual((claude_result['passed'], claude_result['invocation-count']), (True, 0))
                self.assertFalse(claude_result.get('skills'))
