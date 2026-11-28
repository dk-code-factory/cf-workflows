"""Admitted graph specialization; fake semantic session, real engine structural check opt-in."""
import json
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cf_workflows import admission, dk_pr_fix, package, skill_installation
from test_admission import Fixture, skill_offering
from test_semantic import Engine, Transport, verdict


class Specialization(Fixture):
    def setUp(self):
        super().setUp()
        self.install = self.base / 'installed source'
        shutil.copytree(dk_pr_fix.INSTALL, self.install)
        self.home = self.base / 'state home'

    def prepared(self, model='claude-sonnet-4-6', children=None, tasks=None, extra_skills=(), custom=True):
        skill = self.skill(**({'model': model} if model is not None else {}))
        if children is not None:
            skill['children'] = children
        transport = Transport(Engine(), [verdict('accepted')], skill_offering(
            'claude-sdk', admission.CLAUDE_SKILL_PROFILE, admission.CLAUDE_CHILD_PROFILE))
        return dk_pr_fix.preflight(request=self.request, configuration=None,
            invocation={'skills': [skill, *extra_skills], 'options': {'tasks': tasks or [
                {'stage': 'reviews', 'reviewers': [[{'task': 'review', 'skill': 'lint-skill'}, 'review']]}],
                'finalizers': []}}, deployment=self.skill_deployment(), repository=self.repo,
            install=self.install, roots={'skills': self.skills_root}, home=self.home, transport=transport, custom=custom)

    def test_literal_skill_branch_and_empty_siblings_preserve_independent_verifier(self):
        result = self.prepared()
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertFalse(self.home.exists())
        self.assertFalse(result['installation']['certified'])
        self.assertEqual(result['inputs']['tasks'][0]['reviewers'][0], [{'task': 'review'}, 'review'])
        dk_pr_fix.stage_request(result)
        root = Path(result['installation']['root'])
        native = json.loads((root / 'workflows/native.yml').read_text())
        selected = [job for name, job in native['jobs'].items() if name.startswith('initial_')]
        self.assertEqual(len(selected), 1)
        step = selected[0]['steps'][0]['with']
        self.assertEqual(step['skill']['resources'], ['refs/rules.md'])
        self.assertEqual(step['skill']['evidence'], {'invocation': 'required', 'children': []})
        self.assertNotIn('skill', native['jobs']['initial']['steps'][0]['with'])
        for name in ('retry', 'checklist'):
            self.assertNotIn('skill', native['jobs'][name]['steps'][0]['with'])
            self.assertEqual(native['jobs'][name]['steps'][0]['with']['agent'], '${{ inputs.agent }}')
        binding = next(iter(result['inputs']['supplied_bindings'].values()))
        self.assertEqual(selected[0]['outputs']['skill_binding'], binding['binding'])
        self.assertEqual(len(result['inputs']['supplied_bindings']), 1)
        for document in ('main', 'cycle', 'stage', 'group', 'task', 'native'):
            graph = json.loads((root / ('workflows/' + document + '.yml')).read_text())
            self.assertTrue(any(spec['type'] == 'skill' for spec in graph['on']['workflow_call']['inputs'].values()))
        self.assertEqual(package.check(root)['descriptor']['version'], '0.1.1')
        self.assertEqual(dk_pr_fix.verify_installation(self.install), result['installation']['source_closure_digest'])

    def test_original_bytes_survive_source_removal_and_missing_retained_artifacts_block(self):
        result = self.prepared()
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        shutil.rmtree(self.skills_root)
        dk_pr_fix.stage_request(result)
        root = Path(result['installation']['root'])
        first = skill_installation.verify(result['specialization'])
        self.assertEqual(skill_installation.stage(result['specialization']), first)
        retained = next((root / 'skill-inputs').rglob('SKILL.md'))
        retained.unlink()
        with self.assertRaisesRegex(ValueError, 'artifacts'):
            skill_installation.verify(result['specialization'])
        shutil.rmtree(root)
        with self.assertRaisesRegex(ValueError, 'original.*unavailable'):
            skill_installation.stage(result['specialization'])

    def test_pinned_model_and_supported_child_controls(self):
        self.assertIn('pinned model', self.prepared(model=None)['error']['message'])
        child = {'name': 'review', 'prompt': 'Inspect rules.', 'description': 'Inspect rules',
                 'resources': ['refs/rules.md']}
        result = self.prepared(children=[child])
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        dk_pr_fix.stage_request(result)
        graph = json.loads((Path(result['installation']['root']) / 'workflows/native.yml').read_text())
        branch = next(value for name, value in graph['jobs'].items() if name.startswith('initial_'))
        self.assertEqual(branch['steps'][0]['with']['skill']['children'][0]['max-calls'], 1)
        self.assertIn('claude-sonnet-4-6', self.prepared(model='other', children=[child])['error']['message'])

    def test_multiple_skills_keep_literal_resource_shapes_and_repeated_roles_distinct(self):
        data = b'---\nname: other\ndescription: Another task.\n---\nInspect.\n'
        self.write(self.skills_root, 'other/SKILL.md', data.decode())
        files = {'SKILL.md': hashlib.sha256(data).hexdigest()}
        other = {'id': 'other', 'name': 'other', 'root': 'skills', 'path': 'other',
                 'sha256': admission.skill_digest(files), 'model': 'claude-sonnet-4-6',
                 'files': [{'path': path, 'sha256': value} for path, value in files.items()]}
        result = self.prepared(extra_skills=[other], tasks=[
            {'task': 'read-feedback', 'skill': 'lint-skill'},
            {'stage': 'reviews', 'reviewers': [[{'task': 'review', 'skill': 'lint-skill'},
                                              {'task': 'review', 'skill': 'other'}]]}])
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        # Read-only source installation can be specialized without modifying it.
        for path in self.install.rglob('*'):
            path.chmod(0o555 if path.is_dir() else 0o444)
        self.install.chmod(0o555)
        dk_pr_fix.stage_request(result)
        root = Path(result['installation']['root'])
        graph = json.loads((root / 'workflows/native.yml').read_text())
        branches = [value for name, value in graph['jobs'].items() if name.startswith('initial_')]
        self.assertEqual(len(branches), 3)
        resources = [branch['steps'][0]['with']['skill']['resources'] for branch in branches]
        self.assertEqual(sorted(resources), [[], ['refs/rules.md'], ['refs/rules.md']])
        definitions = [next(iter(branch['steps'][0]['with']['agent']['definitions'].values())) for branch in branches]
        self.assertEqual(len(set(definitions)), 3)
        self.assertEqual(len([value for value in result['inputs'].values()
                              if isinstance(value, dict) and 'directory' in value]), 2)
        self.assertEqual(len(result['inputs']['supplied_bindings']), 3)
        self.assertTrue(skill_installation.verify(result['specialization']))

    def test_preset_custom_boundary_accepts_only_skills_through_specialization(self):
        result = self.prepared(custom=False)
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertIn('specialization', result)

    def test_modified_source_or_stale_template_cannot_be_specialized(self):
        # A template source mismatch fails despite an intentionally updated closure.
        path = self.install / 'workflows/native.yml'
        path.write_text(path.read_text() + '\n# stale parsed form\n')
        dk_pr_fix.write_closure(self.install)
        result = self.prepared()
        self.assertEqual(result['preflight'], 'rejected')
        self.assertIn('stale supplied-skill', result['error']['message'])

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


class InstalledHelpers(unittest.TestCase):
    def setUp(self):
        from test_dk_pr_fix_continuation import Continuation
        Continuation.setUp(self)

    def test_selected_binding_changes_only_its_fingerprint_and_needs_engine_branch(self):
        from test_dk_pr_fix_continuation import Continuation, AGENTS
        from prfix import app
        from prfix.capture import fingerprint
        plain = Continuation.prepare(self, tasks=[['review', 'review']])
        selected, sibling = [item for item in plain['tasks'] if item['skill'] == 'review']
        binding = {'binding': 'a' * 64, 'sha256': 'b' * 64, 'name': 'lint', 'definition_digest': 'c' * 64}
        plan = Continuation.prepare(self, tasks=[['review', 'review']],
                                    supplied_bindings={selected['id']: binding})
        selected_now, sibling_now = [item for item in plan['tasks'] if item['skill'] == 'review']
        self.assertEqual(selected_now['id'], selected['id'])
        self.assertEqual(sibling_now, sibling)
        self.assertEqual(selected_now['supplied_skill'], binding)
        ledger = Continuation.ledger(self, plan)
        claimed = Continuation.claim(self, plan, ledger, selected_now['id'])
        payload = {'claim': claimed['claim'], 'agent': AGENTS[0], 'round': 0,
                   'report': Continuation.report(self)}
        with self.assertRaisesRegex(ValueError, 'engine-selected initial branch'):
            app.accept(self.root, self.transport, ledger, plan, payload)
        accepted = app.accept(self.root, self.transport, ledger, plan, {**payload, 'skill_binding': binding['binding']})
        self.assertTrue(accepted['complete'])
        # Completing the same source with different selected bytes refreshes only that occurrence.
        changed = Continuation.prepare(self, tasks=[['review', 'review']],
            supplied_bindings={selected['id']: {**binding, 'binding': 'd' * 64, 'sha256': 'e' * 64}})
        current = next(task for task in changed['tasks'] if task['id'] == selected['id'])
        snapshot = app._snapshot(self.root, self.transport, plan)
        self.assertNotEqual(fingerprint(snapshot, current), fingerprint(snapshot, selected_now))
        self.assertEqual(next(task for task in changed['tasks'] if task['id'] == sibling['id']), sibling)

    def test_native_branch_router_rejects_ambiguous_success_and_keeps_binding_outside_report(self):
        import action
        key = 'initial_' + 'a' * 20
        results = {name: {'status': 'skipped', 'output': {}} for name in ('initial', 'retry', 'checklist')}
        results[key] = {'status': 'succeeded', 'output': {'skill_binding': 'b' * 64, 'report': {}}}
        self.assertEqual(action.native_result({'results': results})['skill_binding'], 'b' * 64)
        results['initial']['status'] = 'succeeded'
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            action.native_result({'results': results})


class GraphTemplates(unittest.TestCase):
    def test_templates_match_verified_source_yaml(self):
        import yaml
        records = json.loads((dk_pr_fix.INSTALL / skill_installation.TEMPLATE).read_text())
        paths = {path.relative_to(dk_pr_fix.INSTALL).as_posix()
                 for path in (dk_pr_fix.INSTALL / 'workflows').glob('*.yml')}
        self.assertEqual(set(records), paths)
        for path, record in records.items():
            body = (dk_pr_fix.INSTALL / path).read_bytes()
            self.assertEqual(record['sha256'], hashlib.sha256(body).hexdigest(), path)
            self.assertEqual(record['document'], yaml.safe_load(body), path)
