"""Source-only model graph materialization; original execution HOLD is retained."""
import copy
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import yaml

from cf_workflows import admission, derived_package, dk_pr_fix, skills
from test_native_control_projection import ProjectionSource
from test_dk_pr_fix import PreflightFixture


class MaterializationFixture(PreflightFixture):
    record = ProjectionSource.record
    stage = ProjectionSource.stage
    helpers = ProjectionSource.helpers
    project = ProjectionSource.project


class Materialization(MaterializationFixture):
    def test_literal_models_have_distinct_occurrence_jobs_and_complete_edges(self):
        agents = [{'model': 'requested-a', 'reasoning_effort': 'low'},
                  {'model': 'requested-a', 'reasoning_effort': 'low'},
                  {'model': 'requested-b'}, {}, {'reasoning_effort': 'medium'}]
        prepared, staged = self.stage(agents)
        manifest = staged['manifest']
        self.assertEqual(manifest['schema_version'], 2)
        self.assertFalse(manifest['execution_authority'])
        self.assertEqual(manifest['controlled_contract']['version'], 1)
        original = yaml.safe_load((self.clean / 'workflows/native.yml').read_bytes())
        actual = yaml.safe_load((Path(staged['root']) / 'workflows/native.yml').read_bytes())
        occurrences = skills.prepared_session_plan(prepared['prepared'])['occurrences']
        model_jobs = []
        for requested, occurrence, binding, component in zip(agents, occurrences, manifest['bindings'], manifest['components']):
            job = 'initial_' + admission.digest(occurrence['occurrence'])[:20] if 'model' in requested else 'initial'
            self.assertEqual(component, {'occurrence': occurrence['occurrence'], 'workflow': 'workflows/native.yml',
                                        'job': job, 'step': 1, 'model': requested.get('model')})
            if 'model' not in requested:
                continue
            model_jobs.append(job)
            expected = copy.deepcopy(original['jobs']['initial'])
            expected['if'] = "${{ inputs.mode == 'initial' and inputs.task_input.task.id == '" + occurrence['occurrence'] + "' }}"
            expected['steps'][0]['with']['model'] = requested['model']
            control = binding['native_control']
            expected['steps'][0]['with']['agent']['definitions'] = {control['selector']: control['definition_path'].removeprefix('workflows/')}
            self.assertEqual(actual['jobs'][job], expected)
            self.assertEqual(actual['jobs']['accept']['steps'][0]['with']['payload']['results'][job],
                             {'status': '${{ needs.' + job + '.status }}', 'output': '${{ needs.' + job + '.outputs }}'})
        self.assertEqual(len(model_jobs), len(set(model_jobs)))
        self.assertEqual(actual['jobs']['accept']['needs'], original['jobs']['accept']['needs'] + model_jobs)
        for job in ('prepare', 'retry', 'checklist'):
            self.assertEqual(actual['jobs'][job], original['jobs'][job])
        self.assertEqual(actual['on'], original['on'])
        self.assertEqual(actual['schemas'], original['schemas'])
        expected_definitions = copy.deepcopy(original['step-definitions'])
        expected_definitions['retained-helper']['step']['caller-deadline'] = 'original-context-v1'
        self.assertEqual(actual['step-definitions'], expected_definitions)
        helper = yaml.safe_load((self.clean / 'workflows/helper.yml').read_bytes())
        helper['jobs']['action']['steps'][0]['caller-deadline'] = 'original-context-v1'
        self.assertEqual(yaml.safe_load((Path(staged['root']) / 'workflows/helper.yml').read_bytes()), helper)
        self.assertEqual((Path(staged['root']) / '.native-control-originals/workflows/helper.yml').read_bytes(),
                         (self.clean / 'workflows/helper.yml').read_bytes())
        for role in dk_pr_fix.ROLES.values():
            self.assertEqual((Path(staged['root']) / role).read_bytes(), (self.clean / role).read_bytes())
        plan, app, consumer = self.project(prepared, staged)
        for task in [t for t in plan['tasks'] if t['kind'] == 'review']:
            with patch.object(app, '_snapshot', side_effect=AssertionError('snapshot before HOLD')):
                with self.assertRaisesRegex(ValueError, 'controlled execution remains HOLD'):
                    app.prepare_claim(self.repo, object(), object(), plan, {'task': task['id']})
        self.assertEqual(consumer.validate_package(Path(staged['root'])), manifest)


class Reconstruction(MaterializationFixture):
    def test_rehashed_graph_injuries_cannot_change_the_original_program(self):
        _, staged = self.stage([{'model': 'requested-a', 'reasoning_effort': 'low'}])
        root = Path(staged['root'])
        consumer = self.helpers(root)[2]
        native_path, manifest_path, closure_path = [root / p for p in ('workflows/native.yml', 'native-controls.json', 'closure.json')]
        native, manifest, closure = [p.read_bytes() for p in (native_path, manifest_path, closure_path)]
        job = staged['manifest']['components'][0]['job']
        for injury in ('model', 'expression-model', 'guard', 'fallback', 'turns', 'prompt', 'input', 'output',
                       'continue', 'needs', 'results', 'accept-if', 'retry', 'checklist', 'unknown'):
            document = json.loads(native)
            step = document['jobs'][job]['steps'][0]
            if injury == 'model': step['with']['model'] = 'foreign'
            elif injury == 'expression-model': step['with']['model'] = '${{ inputs.definition }}'
            elif injury == 'guard': document['jobs'][job]['if'] = "${{ inputs.mode == 'initial' }}"
            elif injury == 'fallback': document['jobs']['initial']['if'] = "${{ inputs.mode == 'initial' }}"
            elif injury in ('turns', 'prompt', 'input'): step['with'][injury] = 'foreign'
            elif injury == 'output': step['with']['output']['repair-attempts'] = 1
            elif injury == 'continue': step['continue-on-error'] = False
            elif injury == 'needs': document['jobs']['accept']['needs'].remove(job)
            elif injury == 'results': del document['jobs']['accept']['steps'][0]['with']['payload']['results'][job]
            elif injury == 'accept-if': document['jobs']['accept']['if'] = '${{ true }}'
            elif injury in ('retry', 'checklist'): document['jobs'][injury]['steps'][0]['with']['turns'] = 999
            else: document['unknown'] = True
            native_path.write_bytes((json.dumps(document, ensure_ascii=False, indent=2) + '\n').encode())
            changed = json.loads(manifest)
            changed['assets']['workflows/native.yml']['sha256'] = hashlib.sha256(native_path.read_bytes()).hexdigest()
            changed['key'] = admission.digest({k: v for k, v in changed.items() if k != 'key'})
            manifest_path.write_bytes(admission.canonical(changed))
            dk_pr_fix.write_closure(root)
            try:
                with self.subTest(injury=injury), self.assertRaises(ValueError):
                    consumer.validate_package(root)
            finally:
                native_path.write_bytes(native); manifest_path.write_bytes(manifest); closure_path.write_bytes(closure)


class Compatibility(MaterializationFixture):
    def test_absent_empty_effort_and_original_copies_keep_their_scope(self):
        absent = self.record([None])
        self.assertIsNone(derived_package.stage_native_controls(absent, self.clean, self.home))
        self.assertFalse(self.home.exists())
        prepared, staged = self.stage([{}, {'reasoning_effort': 'low'}])
        manifest, root = staged['manifest'], Path(staged['root'])
        self.assertEqual(manifest['schema_version'], 2)
        self.assertEqual([c['job'] for c in manifest['components']], ['initial', 'initial'])
        self.assertEqual([c['model'] for c in manifest['components']], [None, None])
        for name in ('closure.json', 'workflows/native.yml'):
            self.assertEqual((root / '.native-control-originals' / name).read_bytes(), (self.clean / name).read_bytes())
        self.assertEqual(derived_package.stage_native_controls(prepared, self.clean, self.home), staged)
        original = root / '.native-control-originals/workflows/native.yml'
        original.unlink()
        with self.assertRaises(ValueError):
            derived_package.stage_native_controls(prepared, self.clean, self.home)


    def test_v1_retained_layout_remains_readable_without_upgrade(self):
        # Encode the frozen v1 retained layout from the original effort draft;
        # the v1 validator's predicates remain the original implementation.
        _, staged = self.stage([{'reasoning_effort': 'low'}])
        root = Path(staged['root'])
        consumer = self.helpers(root)[2]
        manifest = copy.deepcopy(staged['manifest'])
        manifest['schema_version'] = 1
        contract = manifest.pop('controlled_contract')
        manifest['assets'].pop(contract['path']); (root / contract['path']).unlink()
        manifest['assets'].pop('workflows/helper.yml')
        archived_helper = root / '.native-control-originals/workflows/helper.yml'
        (root / 'workflows/helper.yml').write_bytes(archived_helper.read_bytes())
        (root / 'workflows/helper.yml').chmod(archived_helper.stat().st_mode & 0o777)
        archived_helper.unlink()
        native_path = root / 'workflows/native.yml'
        native = json.loads(native_path.read_bytes())
        native['step-definitions']['retained-helper']['step'].pop('caller-deadline')
        native_path.write_bytes((json.dumps(native, ensure_ascii=False, indent=2) + '\n').encode())
        manifest['assets']['workflows/native.yml'] = manifest['draft']['assets']['workflows/native.yml']
        manifest.pop('components')
        manifest['key'] = admission.digest({k: v for k, v in manifest.items() if k != 'key'})
        original = root / '.native-control-originals/workflows/native.yml'
        original.rename(root / '.native-control-originals/native.yml')
        original.parent.rmdir()
        (root / 'native-controls.json').write_bytes(admission.canonical(manifest))
        dk_pr_fix.write_closure(root)
        self.assertEqual(consumer.validate_package(root), manifest)
        self.assertTrue(consumer.inspection_only(root))
        self.assertEqual(consumer.validate_package(root)['schema_version'], 1)

    def test_model_job_collisions_refuse_before_any_retained_state(self):
        prepared = self.record([{'model': 'one'}, {'model': 'two'}])
        original = admission.digest
        def collide(value):
            actual = original(value)
            return 'a' * 20 + actual[20:] if isinstance(value, str) and value.startswith('task_') else actual
        with patch.object(admission, 'digest', side_effect=collide):
            with self.assertRaisesRegex(ValueError, 'model job collision'):
                derived_package.stage_native_controls(prepared, self.clean, self.home)
        self.assertFalse(self.home.exists())
        files = derived_package._files(self.clean)[0]
        occurrences = skills.prepared_session_plan(prepared['prepared'])['occurrences']
        collision = 'initial_' + original(occurrences[0]['occurrence'])[:20]
        graph = json.loads(files['skill-graph.json'][1])
        graph['workflows/native.yml']['document']['jobs'][collision] = {'steps': []}
        native = (json.dumps(graph['workflows/native.yml']['document'], ensure_ascii=False, indent=2) + '\n').encode()
        files['workflows/native.yml'] = (0o644, native)
        graph['workflows/native.yml']['sha256'] = hashlib.sha256(native).hexdigest()
        files['skill-graph.json'] = (0o644, json.dumps(graph).encode())
        bindings = [{'occurrence': occurrence['occurrence'], 'native_control': {
            'requested': task['agent'], 'selector': 'reviewer',
            'definition_path': dk_pr_fix.ROLES['reviewer']}}
            for task, occurrence in zip(prepared['prepared']['tasks'], occurrences)]
        with self.assertRaisesRegex(ValueError, 'model job collision'):
            derived_package._native_model_assets(prepared['prepared'], files, {}, bindings)


    def test_original_forty_task_bound_and_boolean_coordinate_refusal(self):
        prepared, staged = self.stage([{'model': 'requested'}] * 40)
        root = Path(staged['root'])
        consumer = self.helpers(root)[2]
        self.assertEqual(len(staged['manifest']['components']), 40)
        self.assertEqual(len({row['job'] for row in staged['manifest']['components']}), 40)
        self.assertEqual(consumer.validate_package(root), staged['manifest'])
        manifest = copy.deepcopy(staged['manifest'])
        manifest['components'][0]['step'] = True
        manifest['key'] = admission.digest({k: v for k, v in manifest.items() if k != 'key'})
        (root / 'native-controls.json').write_bytes(admission.canonical(manifest))
        dk_pr_fix.write_closure(root)
        with self.assertRaisesRegex(ValueError, 'component coordinates differ'):
            consumer.validate_package(root)


from test_admission import Fixture as AdmissionFixture


class Selection(AdmissionFixture):
    def test_selected_occurrences_refuse_without_dropping_the_skill(self):
        invocation = {'skills': [self.skill(model='gpt-5.4')], 'options': {
            'tasks': [{'stage': 'reviews', 'reviewers': [[
                {'task': 'review', 'skill': 'lint-skill', 'agent': {'model': 'requested'}}]]}], 'finalizers': []}}
        prepared = admission.prepare(request=self.request, configuration=None, invocation=invocation,
            deployment=self.skill_deployment(admission.CODEX_PROVIDER), roles=self.roles, roots=self.roots)
        self.assertEqual(prepared['preflight'], 'prepared', prepared)
        source = self.base / 'installed'
        from test_dk_pr_fix import clean_install
        clean_install(source)
        # Reprepare against the actual captured source role catalog.
        prepared = admission.prepare(request=self.request, configuration=None, invocation=invocation,
            deployment=self.skill_deployment(admission.CODEX_PROVIDER), roles=dk_pr_fix.role_catalog(source),
            roots={**self.roots, dk_pr_fix.INSTALL_ROOT: source})
        self.assertEqual(prepared['preflight'], 'prepared', prepared)
        original = copy.deepcopy(prepared)
        retained = self.base / 'retained'
        with self.assertRaisesRegex(ValueError, 'selected native control materialization remains HOLD'):
            derived_package.stage_native_controls(prepared, source, retained)
        self.assertEqual(prepared, original)
        self.assertFalse(retained.exists())
