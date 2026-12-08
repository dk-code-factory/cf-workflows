"""Admitted graph specialization; fake semantic session, real engine structural check opt-in."""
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cf_workflows import admission, dk_pr_fix, package, skill_installation, skills
from test_admission import Fixture, skill_offering
from test_semantic import Engine, Transport, verdict


class Specialization(Fixture):
    def setUp(self):
        super().setUp()
        self.install = self.base / 'installed source'
        shutil.copytree(dk_pr_fix.INSTALL, self.install)
        self.home = self.base / 'state home'

    def prepared(self, model='claude-sonnet-4-6', children=None, tasks=None, extra_skills=(), custom=True, skill_root='skills', skill_path='lint', roots=None, repository=None, provider='claude-sdk'):
        skill = self.skill(**({'model': model} if model is not None else {}))
        skill.update(root=skill_root, path=skill_path)
        if children is not None:
            skill['children'] = children
        profiles = ((admission.CLAUDE_SKILL_PROFILE, admission.CLAUDE_CHILD_PROFILE)
                    if provider == 'claude-sdk' else (admission.CODEX_SKILL_PROFILE,))
        transport = Transport(Engine(), [verdict('accepted')], skill_offering(provider, *profiles))
        return dk_pr_fix.preflight(request=self.request, configuration=None,
            invocation={'skills': [skill, *extra_skills], 'options': {'tasks': tasks or [
                {'stage': 'reviews', 'reviewers': [[{'task': 'review', 'skill': 'lint-skill'}, 'review']]}],
                'finalizers': []}}, deployment=self.skill_deployment(provider), repository=repository or self.repo,
            install=self.install, roots=roots or {'skills': self.skills_root}, home=self.home, transport=transport, custom=custom)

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

    def test_direct_prepare_without_selected_skills_still_verifies_source(self):
        result = self.prepared(tasks=[{'stage': 'reviews', 'reviewers': [['review']]}])
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertNotIn('specialization', result)
        arguments = (result, self.install, Path(result['state']['namespace']),
                     {'skills': self.skills_root}, result['inputs'], result['installation']['entry'])
        self.assertIsNone(skill_installation.prepare(*arguments))
        leaf = self.install / 'workflows/agents/leaf.yaml'
        leaf.write_bytes(leaf.read_bytes() + b'\n# changed original\n')
        with self.assertRaises(dk_pr_fix.InstallationError):
            skill_installation.prepare(*arguments)
        self.assertFalse(self.home.exists())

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

    def test_preflight_uses_the_same_builtin_roots_for_admission_and_capture(self):
        for name, root in (('repository', self.repo), (dk_pr_fix.INSTALL_ROOT, self.install)):
            with self.subTest(root=name):
                shutil.copytree(self.skills_root / 'lint', root / 'supplied/lint')
                if root == self.install:
                    with (root / 'plugin.yaml').open('a') as descriptor:
                        descriptor.write('  - supplied/\n')
                    dk_pr_fix.write_closure(root)
                result = self.prepared(skill_root=name, skill_path='supplied/lint')
                self.assertEqual(result['preflight'], 'admitted', result.get('error'))
                dk_pr_fix.stage_request(result)
                self.assertTrue(skill_installation.verify(result['specialization']))

    def test_canonical_root_aliases_work_but_links_inside_the_root_reject(self):
        alias = self.base / 'alias'
        alias.symlink_to(self.base, target_is_directory=True)
        named = self.base / 'named-root'
        shutil.copytree(self.skills_root / 'lint', named / 'nested/supplied/lint')
        external = self.prepared(skill_root='external', skill_path='nested/supplied/lint',
                                 roots={'external': alias / 'named-root'})
        self.assertEqual(external['preflight'], 'admitted', external.get('error'))
        dk_pr_fix.stage_request(external)
        self.assertTrue(skill_installation.verify(external['specialization']))
        shutil.copytree(self.skills_root / 'lint', self.repo / 'supplied/lint')
        repository = self.prepared(skill_root='repository', skill_path='supplied/lint',
                                   repository=alias / self.repo.name)
        self.assertEqual(repository['preflight'], 'admitted', repository.get('error'))
        dk_pr_fix.stage_request(repository)
        self.assertTrue(skill_installation.verify(repository['specialization']))
        # A real link below the admitted root is rejected by structural admission.
        (named / 'linked').symlink_to(named / 'nested', target_is_directory=True)
        rejected = self.prepared(skill_root='external', skill_path='linked/supplied/lint',
                                 roots={'external': alias / 'named-root'})
        self.assertEqual(rejected['preflight'], 'rejected')
        self.assertIn('symlink', rejected['error']['message'])
        # Capture repeats the same boundary if a previously admitted component changes.
        admitted = self.prepared(skill_root='external', skill_path='nested/supplied/lint',
                                 roots={'external': alias / 'named-root'})
        (named / 'nested/supplied').rename(named / 'nested/original')
        (named / 'nested/supplied').symlink_to(named / 'nested/original', target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            skill_installation.prepare(admitted, self.install, Path(admitted['state']['namespace']),
                {'external': alias / 'named-root'}, admitted['inputs'], admitted['installation']['entry'])

    def test_interruption_after_install_rename_repairs_guard_before_return(self):
        result = self.prepared()
        root = Path(result['installation']['root'])
        receipt = root.parent / (root.name + '.retained')
        with patch.object(skill_installation, '_retain', side_effect=InterruptedError('after rename')):
            with self.assertRaises(InterruptedError):
                dk_pr_fix.stage_request(result)
        self.assertTrue(root.is_dir())
        self.assertFalse(receipt.exists())
        skill_installation.stage(result['specialization'])
        self.assertEqual(receipt.read_text(), root.name)
        shutil.rmtree(root)
        with self.assertRaisesRegex(ValueError, 'original.*unavailable'):
            skill_installation.stage(result['specialization'])

    def test_retained_manifest_requires_exact_v1_schema(self):
        result = self.prepared()
        dk_pr_fix.stage_request(result)
        self.assertEqual(result['specialization']['manifest']['schema_version'], 1)
        # Keep the historical integration ID for retained-file verification;
        # schema permutations run directly in test_skill_installation_rules.
        skill_installation.verify(result['specialization'])
        changed = copy.deepcopy(result['specialization'])
        changed['manifest']['schema_version'] = True
        with self.assertRaisesRegex(ValueError, 'schema'):
            skill_installation.verify(changed)
        root = Path(result['installation']['root'])
        manifest = json.loads((root / skill_installation.MANIFEST).read_bytes())
        manifest['key'] = '0' * 64
        (root / skill_installation.MANIFEST).write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'manifest differs'):
            skill_installation.verify(result['specialization'])

    def test_revised_saved_configuration_is_not_written_when_specialization_rejects(self):
        from cf_workflows import acceptance
        from test_acceptance import Store
        path = 'configuration.scopes[0].options.tasks[0].instructions'
        for name, task, model in (('model', 'review', None), ('writing', 'address-feedback', 'claude-sonnet-4-6')):
            with self.subTest(rejection=name):
                store = Store(self.base / name / 'configuration.json')
                ledger = acceptance.Ledger(self.base / name / 'ledger.sqlite3')
                self.addCleanup(ledger.close)
                saved = self.configuration([self.scope('repo', 'repository', 'github.com/owner/repo', options={
                    'tasks': [{'task': task, 'skill': 'lint-skill', 'instructions': 'Rewrite everything.'}],
                    'finalizers': []})])
                store.inner.write(None, {key: value for key, value in saved.items() if key != 'revision'})
                original = store.inner.path.read_bytes()
                skill = self.skill(**({'model': model} if model else {}))
                engine = Engine()
                def admit(response):
                    store.calls.clear()
                    return dk_pr_fix.preflight(request=self.request, configuration=None,
                        invocation={'skills': [skill]}, deployment=self.skill_deployment(),
                        repository=self.repo, install=self.install, roots={'skills': self.skills_root},
                        home=self.home, ledger=ledger, store=store,
                        transport=Transport(engine, [response], skill_offering('claude-sdk')))
                question = [{'id': 'u1', 'paths': [path, 'request.instructions'], 'question': 'Everything?'}]
                first = admit(verdict('needs_clarification', uncertainties=question))
                self.assertEqual(first['preflight'], 'waiting', first.get('error'))
                engine.answer('gate-1', 'answer-1', {'action': 'replace', 'path': path, 'text': 'Only the flaky test.'})
                rejected = admit(verdict('accepted'))
                self.assertEqual((rejected['preflight'], rejected['error']['path']), ('rejected', 'custom.skills'))
                self.assertNotIn('configuration_write', rejected)
                self.assertEqual(store.calls['write'], 0)
                self.assertEqual(store.inner.path.read_bytes(), original)
                self.assertEqual(ledger.writes(), [])

    def test_pinned_model_and_supported_child_controls(self):
        child = {'name': 'review', 'prompt': 'Inspect rules.', 'description': 'Inspect rules',
                 'resources': ['refs/rules.md']}
        result = self.prepared(children=[child])
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        dk_pr_fix.stage_request(result)
        graph = json.loads((Path(result['installation']['root']) / 'workflows/native.yml').read_text())
        branch = next(value for name, value in graph['jobs'].items() if name.startswith('initial_'))
        self.assertEqual(branch['steps'][0]['with']['skill']['children'][0]['max-calls'], 1)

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



    @staticmethod
    def _skill_fixture_operations(selected, sibling):
        """Responses drive two tasks through the shipped main/cycle/stage/group/native graph."""
        task_input = {'task': {'id': selected}}
        claim = {'invoke': True, 'claim': 'fixture-claim-selected', 'definition': 'reviewer',
                 'prompt': 'Inspect only the admitted original.', 'task_input': task_input}
        accepted = {'agent': 'fixture-agent', 'native_report': {}, 'complete': True,
                    'retry': False, 'checklist': False, 'settled': True, 'prompt': '', 'task_input': {}}
        helpers = [
            {'snapshot': 'artifacts/' + 'a' * 64 + '.json'},
            {'plan': 'plans/' + 'b' * 64 + '.json',
             'stages': [{'id': 'fixture-stage', 'kind': 'tasks', 'review': False, 'fix': False,
                         'decisions': '', 'groups': [{'id': 'fixture-group', 'concurrency': 1,
                                                     'tasks': [{'id': selected}, {'id': sibling}]}]}],
             'limits': {'review_cycles': 1, 'ci_repairs_per_cycle': 0},
             'findings_authorized': False, 'approval_authorized': False,
             'fork_ci_authorized': False, 'merge_authorized': False},
            {'current': True}, claim, accepted,
            {'complete': True, 'agent': 'fixture-agent', 'structured': {}},
            {**claim, 'claim': 'fixture-claim-sibling', 'task_input': {'task': {'id': sibling}}},
            accepted, {'complete': True, 'agent': 'fixture-sibling', 'structured': {}},
            {'complete': True, 'settled': True, 'waiting': False},
            {'complete': True, 'clean_review': False, 'ready': False, 'provisional': {'provisional': False}},
        ]
        operations = [{'uses': 'action-v1', 'phase': 'execute', 'call': number, 'result': value,
                       'evidence': {'fixture': number}, 'receipt': {'id': str(number)}}
                      for number, value in enumerate(helpers, 1)]
        # The nested reusable for-each graph rechecks completed ancestors during
        # scheduling and again on reopen/resume. Exact counts forbid replay.
        operations.extend({'uses': 'action-v1', 'phase': 'bindings', 'call': number, 'result': {'target': 'fixture'}}
                          for number in range(1, 126))
        operations.extend({'uses': 'action-v1', 'phase': 'validate_checkpoint', 'call': number}
                          for number in range(1, 104))
        business = {'complete': True, 'checklist': [], 'findings': [], 'evidence': [], 'blockers': [],
                    'dispositions': [], 'changes': [], 'commit_message': None, 'operations': [],
                    'audience': None, 'deliverables': None}
        operations.extend([
            {'uses': 'agent/run', 'call': 1, 'result': {'text': json.dumps(business)},
             'skill-events': [{'key': 'original-consumption', 'kind': 'consumption', 'session': 'current',
                               'turn-id': 'original-turn', 'name': 'lint', 'arguments': '',
                               'body-sha256': 'retained-entry', 'raw': {'fixture': 'consumption'}}]},
            {'uses': 'agent/run', 'call': 2, 'result': {'text': json.dumps(business)}},
        ])
        return operations


class InstalledHelpers(unittest.TestCase):
    def setUp(self):
        from test_dk_pr_fix_continuation import Continuation
        Continuation.setUp(self)

    def test_selected_binding_changes_only_its_fingerprint_and_needs_engine_branch(self):
        # Local helper projection with one fixed runtime fingerprint; changed engine
        # admission refreshes siblings too and is not selective native reuse.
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


class GraphTemplates(unittest.TestCase):
    def test_templates_match_verified_source_yaml(self):
        import yaml
        records = json.loads((dk_pr_fix.INSTALL / skill_installation.TEMPLATE).read_text())
        paths = {skill_installation.MATERIALIZATION, 'native-control-specialization.yaml'} | {
            path.relative_to(dk_pr_fix.INSTALL).as_posix()
                 for path in (dk_pr_fix.INSTALL / 'workflows').glob('*.yml')}
        self.assertEqual(set(records), paths)
        for path, record in records.items():
            body = (dk_pr_fix.INSTALL / path).read_bytes()
            self.assertEqual(record['sha256'], hashlib.sha256(body).hexdigest(), path)
            self.assertEqual(record['document'], yaml.safe_load(body), path)

    def test_checked_in_materialization_declares_all_current_call_edges(self):
        import yaml
        documents = {path.relative_to(dk_pr_fix.INSTALL).as_posix(): yaml.safe_load(path.read_text())
                     for path in (dk_pr_fix.INSTALL / 'workflows').glob('*.yml')}
        reaches = {'workflows/native.yml'}
        while True:
            more = {path for path, document in documents.items()
                    if any(job.get('uses') in reaches for job in document['jobs'].values())}
            if more <= reaches:
                break
            reaches |= more
        expected = [{'document': path, 'calls': [name for name, job in documents[path]['jobs'].items()
                                               if job.get('uses') in reaches]} for path in sorted(reaches)]
        recipe = yaml.safe_load((dk_pr_fix.INSTALL / skill_installation.MATERIALIZATION).read_text())
        self.assertEqual(recipe['forwarding'], expected)
        # The selected initial job is the same visible native job contract, with
        # only literal admission/selection fields materialized from the YAML recipe.
        context = {'occurrence': {'id': 'x', 'job': 'initial_x', 'definition': 'reviewer',
                                 'role': 'agents/supplied.yaml', 'binding': 'b', 'selection': {'input': 'selected'}}}
        operation = recipe['operations'][1]['operations'][0]
        branch = skill_installation._literal(operation['value'], context)
        original = copy.deepcopy(documents['workflows/native.yml']['jobs']['initial'])
        original['if'] = branch['if']
        original['steps'][0]['with']['agent']['definitions'] = {'reviewer': 'agents/supplied.yaml'}
        original['steps'][0]['with']['skill'] = {'input': 'selected'}
        original['outputs']['skill_binding'] = 'b'
        self.assertEqual(branch, original)


def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
