"""Native graph materialization with literal source/role/selection values.

The original pure materializers and independent consumer reconstruct the graph;
actual package publication, compiler joins and retained-v1 layout stay integration.
"""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from cf_workflows import admission, derived_package, dk_pr_fix, skills
from tests.test_claude_input_rules import prepared_value

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /
                       'cf_workflows/workflows/dk-pr-fix/workflows/helpers'))
from prfix import native_controls as consumer, native_control_contract as contract


def close_files(files):
    files['closure.json'] = (0o644, admission.canonical({'files':
        {name: hashlib.sha256(raw).hexdigest() for name, (_, raw) in files.items() if name != 'closure.json'}}))


def materialization_values(agents):
    """Acquired workflow/recipe data and prepared tasks; no stage or journal."""
    initial = copy.deepcopy(derived_package.NATIVE_MODEL_OPERATIONS[1]['operations'][0]['value'])
    initial['if'] = "${{ inputs.mode == 'initial' }}"
    initial['steps'][0]['with']['model'] = 'original-default-model'
    initial['steps'][0]['with']['agent']['definitions'] = {r: 'agents/' + r + '.yaml' for r in consumer.ROLES}
    original = {'on': {'workflow_call': {'inputs': {'turns': {'type': 'integer', 'default': 8}}}},
        'schemas': {'task-report': {'type': 'object', 'additionalProperties': False}},
        'jobs': {'initial': initial, 'accept': {'needs': ['initial', 'retry', 'checklist'],
            'steps': [{'with': {'payload': {'results': {}}}}]},
            **{name: {'steps': [{'with': {'turns': 8}}]} for name in ('prepare', 'retry', 'checklist')}},
        'step-definitions': {'retained-helper': {'step': {'protocol': 'action-v1'}}}}
    helper = {'jobs': {'action': {'steps': [{'protocol': 'action-v1'}],
                                  'container': {'files': ['helpers/', 'agents/', 'native.yml']}}}}
    recipe = {'schema_version': 2, 'kind': 'native_control_materialization',
        'effort_operations': copy.deepcopy(derived_package.NATIVE_CONTROL_OPERATIONS),
        'model_operations': copy.deepcopy(derived_package.NATIVE_MODEL_OPERATIONS),
        'deadline_operations': copy.deepcopy(derived_package.NATIVE_DEADLINE_OPERATIONS)}
    documents = {'workflows/native.yml': original, 'workflows/helper.yml': helper,
                 derived_package.NATIVE_CONTROL_RECIPE: recipe}
    files = {name: (0o644, admission.canonical(document)) for name, document in documents.items()}
    graph = {name: {'sha256': hashlib.sha256(files[name][1]).hexdigest(), 'document': document}
             for name, document in documents.items()}
    # Preserve the acquired graph's declared key order, as generated source
    # does: reconstruction also compares the exact serialized native bytes.
    files['skill-graph.json'] = (0o644, json.dumps(graph, ensure_ascii=False, separators=(',', ':')).encode())
    for role, path in dk_pr_fix.ROLES.items():
        files[path] = (0o644, ('name: "' + role + '"\ndescription: "Independent role"\n'
            'instructions: "Check exact scope."\nreasoning-effort: "high"\n').encode())
    close_files(files)
    catalog = {role: {'root': dk_pr_fix.INSTALL_ROOT, 'path': path,
        'sha256': hashlib.sha256(files[path][1]).hexdigest()} for role, path in dk_pr_fix.ROLES.items()}
    assignment = 'Independently review the exact scope.'
    tasks = [{'id': 'review-' + str(index), 'adapter': 'review', 'definition': 'reviewer', 'kind': 'review',
        'phase': 'tasks', 'writes': False, 'instructions': None, 'skill': None,
        'path': 'invocation.options.reviewers[' + str(index) + ']',
        'definition_sha256': catalog['reviewer']['sha256'],
        'assignment_sha256': hashlib.sha256(assignment.encode()).hexdigest(), 'agent': copy.deepcopy(agent)}
        for index, agent in enumerate(agents)]
    record = {'tasks': tasks, 'stages': [{'kind': 'reviews', 'groups': [[t['id'] for t in tasks]]}],
        'skills': {}, 'profiles': {}, 'catalog': catalog, 'adapters': {'review': {'definition': 'reviewer'}}}
    draft = derived_package._native_control_assets(record, files)
    effort_assets = {} if draft is None else draft['assets']
    effort = {} if draft is None else {row['task']: row['native_control'] for row in draft['bindings']}
    occurrences = skills.prepared_session_plan(record)['occurrences']
    bindings = []
    for task, occurrence in zip(tasks, occurrences):
        base = catalog['reviewer']['sha256']
        control = effort.get(task['id'], {'version': 1, 'base_role': 'reviewer', 'base_sha256': base,
            'binding': admission.digest({'base_role': 'reviewer', 'base_sha256': base, 'requested': task['agent']}),
            'requested': copy.deepcopy(task['agent']), 'selector': 'reviewer',
            'definition_path': dk_pr_fix.ROLES['reviewer'], 'definition_sha256': base})
        bindings.append({'task': task['id'], 'occurrence': occurrence['occurrence'], 'adapter': 'review',
                         'assignment_sha256': task['assignment_sha256'], 'native_control': control})
    assets, components = derived_package._native_model_assets(record, files, effort_assets, bindings)
    manifest = {'schema_version': 2, 'kind': 'native_control_specialization', 'execution_authority': False,
        'prepared_digest': admission.preparation_digest(record),
        'source_closure_sha256': hashlib.sha256(files['closure.json'][1]).hexdigest(),
        'source_files': consumer.records(files), 'assets': consumer.records(assets),
        'draft': None if draft is None else draft['manifest'], 'bindings': bindings,
        'components': components, 'controlled_contract': None}
    raw = contract.build(manifest, original, assets['workflows/native.yml'][1])
    assets[contract.PATH] = (0o644, raw)
    manifest['controlled_contract'] = {'version': 1, 'path': contract.PATH, 'sha256': hashlib.sha256(raw).hexdigest()}
    manifest['assets'] = consumer.records(assets); manifest['key'] = admission.digest(manifest)
    staged = {**files, **assets, consumer.MANIFEST: (0o644, admission.canonical(manifest)),
              **{consumer.ORIGINALS + name: files[name] for name in ('closure.json', 'workflows/native.yml', 'workflows/helper.yml')}}
    close_files(staged)
    return record, files, assets, bindings, components, manifest, staged


class NativeMaterializationRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('native materialization attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_literal_models_have_distinct_occurrence_jobs_and_complete_edges(self):
        agents = [{'model': 'requested-a', 'reasoning_effort': 'low'},
                  {'model': 'requested-a', 'reasoning_effort': 'low'}, {'model': 'requested-b'}, {},
                  {'reasoning_effort': 'medium'}]
        record, files, assets, bindings, components, manifest, staged = materialization_values(agents)
        self.assertEqual(consumer._validate_v2(staged), manifest)
        original = admission.load_json(files['workflows/native.yml'][1]); actual = admission.load_json(assets['workflows/native.yml'][1])
        jobs = []
        for requested, binding, component in zip(agents, bindings, components):
            occurrence = binding['occurrence']
            job = 'initial_' + admission.digest(occurrence)[:20] if 'model' in requested else 'initial'
            self.assertEqual(component, {'occurrence': occurrence, 'workflow': 'workflows/native.yml',
                                        'job': job, 'step': 1, 'model': requested.get('model')})
            if 'model' not in requested: continue
            jobs.append(job)
            expected = copy.deepcopy(original['jobs']['initial'])
            expected['if'] = "${{ inputs.mode == 'initial' and inputs.task_input.task.id == '" + occurrence + "' }}"
            expected['steps'][0]['with']['model'] = requested['model']
            control = binding['native_control']
            expected['steps'][0]['with']['agent']['definitions'] = {control['selector']: control['definition_path'].removeprefix('workflows/')}
            self.assertEqual(actual['jobs'][job], expected)
            self.assertEqual(actual['jobs']['accept']['steps'][0]['with']['payload']['results'][job],
                             {'status': '${{ needs.' + job + '.status }}', 'output': '${{ needs.' + job + '.outputs }}'})
        self.assertEqual(len(jobs), len(set(jobs)))
        self.assertEqual(actual['jobs']['accept']['needs'], original['jobs']['accept']['needs'] + jobs)
        for key in ('on', 'schemas'): self.assertEqual(actual[key], original[key])
        for job in ('prepare', 'retry', 'checklist'): self.assertEqual(actual['jobs'][job], original['jobs'][job])
        self.assertEqual(actual['step-definitions']['retained-helper']['step']['caller-deadline'], 'original-context-v1')
        helper = admission.load_json(assets['workflows/helper.yml'][1])
        self.assertEqual(helper['jobs']['action']['steps'][0]['caller-deadline'], 'original-context-v1')
        self.assertFalse(manifest['execution_authority'])
        self.assertEqual(len(record['tasks']), 5)

    def test_rehashed_graph_injuries_cannot_change_the_original_program(self):
        _, _, assets, _, components, manifest, staged = materialization_values([{'model': 'requested-a', 'reasoning_effort': 'low'}])
        self.assertEqual(consumer._validate_v2(staged), manifest)
        job = components[0]['job']
        for injury in ('model', 'expression-model', 'guard', 'fallback', 'turns', 'prompt', 'input', 'output',
                       'continue', 'needs', 'results', 'accept-if', 'retry', 'checklist', 'unknown'):
            document = admission.load_json(assets['workflows/native.yml'][1]); step = document['jobs'][job]['steps'][0]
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
            changed = copy.deepcopy(staged); changed['workflows/native.yml'] = (0o644, (json.dumps(document, ensure_ascii=False, indent=2) + '\n').encode())
            changed_manifest = copy.deepcopy(manifest)
            changed_manifest['assets']['workflows/native.yml']['sha256'] = hashlib.sha256(changed['workflows/native.yml'][1]).hexdigest()
            changed_manifest['key'] = admission.digest({k: v for k, v in changed_manifest.items() if k != 'key'})
            changed[consumer.MANIFEST] = (0o644, admission.canonical(changed_manifest)); close_files(changed)
            with self.subTest(injury=injury), self.assertRaises(ValueError): consumer._validate_v2(changed)

    def test_absent_empty_effort_and_original_copies_keep_their_scope(self):
        record, files, _, _, components, manifest, staged = materialization_values([{}, {'reasoning_effort': 'low'}])
        self.assertEqual(consumer._validate_v2(staged), manifest)
        self.assertEqual([c['job'] for c in components], ['initial', 'initial'])
        self.assertEqual([c['model'] for c in components], [None, None])
        for name in ('closure.json', 'workflows/native.yml', 'workflows/helper.yml'):
            self.assertEqual(staged[consumer.ORIGINALS + name], files[name])
        for task in record['tasks']: task.pop('agent')
        prepared = {'preflight': 'prepared', 'structural': 'pending', 'semantic': None,
            'prepared': record, 'prepared_digest': admission.preparation_digest(record)}
        self.assertIsNone(derived_package.stage_native_controls(prepared, '/unit/source', '/unit/retained'))

    def test_model_job_collisions_refuse_before_any_retained_state(self):
        record, files, _, bindings, _, manifest, staged = materialization_values([{'model': 'one'}, {'model': 'two'}])
        self.assertEqual(consumer._validate_v2(staged), manifest)
        original = admission.digest
        def collide(value):
            actual = original(value)
            return 'a' * 20 + actual[20:] if isinstance(value, str) and value.startswith('task_') else actual
        with patch.object(admission, 'digest', side_effect=collide):
            with self.assertRaisesRegex(ValueError, 'model job collision'):
                derived_package._native_model_assets(record, files, {}, bindings)
        collision = 'initial_' + original(bindings[0]['occurrence'])[:20]
        graph = admission.load_json(files['skill-graph.json'][1])
        graph['workflows/native.yml']['document']['jobs'][collision] = {'steps': []}
        raw = admission.canonical(graph['workflows/native.yml']['document'])
        files['workflows/native.yml'] = (0o644, raw)
        graph['workflows/native.yml']['sha256'] = hashlib.sha256(raw).hexdigest()
        files['skill-graph.json'] = (0o644, admission.canonical(graph)); close_files(files)
        with self.assertRaisesRegex(ValueError, 'model job collision'):
            derived_package._native_model_assets(record, files, {}, bindings)

    def test_original_forty_task_bound_and_boolean_coordinate_refusal(self):
        record, files, _, _, components, manifest, staged = materialization_values([{'model': 'requested'}] * 40)
        self.assertEqual(len(components), 40); self.assertEqual(len({r['job'] for r in components}), 40)
        self.assertEqual(consumer._validate_v2(staged), manifest)
        manifest['components'][0]['step'] = True
        manifest['key'] = admission.digest({k: v for k, v in manifest.items() if k != 'key'})
        staged[consumer.MANIFEST] = (0o644, admission.canonical(manifest)); close_files(staged)
        with self.assertRaisesRegex(ValueError, 'component coordinates differ'): consumer._validate_v2(staged)
        record['tasks'].append(copy.deepcopy(record['tasks'][0]))
        with self.assertRaisesRegex(ValueError, 'task bound exceeded'):
            derived_package._native_control_assets(record, files)

    def test_selected_occurrences_refuse_without_dropping_the_skill(self):
        record = prepared_value(model='gpt-5.4')
        record['tasks'][0]['agent'] = {'model': 'requested'}
        original = copy.deepcopy(record)
        with self.assertRaisesRegex(ValueError, 'selected native control materialization remains HOLD'):
            derived_package._native_model_assets(record, {}, {}, [])
        self.assertEqual(record, original)
        self.assertTrue(skills.prepared_session_plan(record)['with_skills'])
