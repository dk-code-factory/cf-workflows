"""Controlled source contracts on literal, complete in-memory source packages.

The real v2 graph reconstruction and contract parser both run. Actual staged
source, kernel file modes/links and the independent checker stay integrations.
"""
import copy
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from cf_workflows import admission, derived_package

sys.path.insert(0, str(Path(__file__).resolve().parents[2] /
                       'cf_workflows/workflows/dk-pr-fix/workflows/helpers'))
from prfix import native_controls as controls, native_control_contract as contract, initial_candidate


def source_values():
    """Explicit captured workflow/roles/recipe; no compiler, files or journal."""
    original = {'on': {'workflow_call': {'inputs': {'turns': {'type': 'integer', 'default': 8}}}},
        'schemas': {'task-report': {'type': 'object', 'additionalProperties': False}},
        'jobs': {'initial': {'if': "${{ inputs.mode == 'initial' }}", 'steps': [{'with': {
            'model': 'default-model', 'agent': {'definitions': {r: 'agents/' + r + '.yaml' for r in controls.ROLES}}}}]},
            'accept': {'needs': ['initial', 'retry', 'checklist'], 'steps': [{'with': {'payload': {'results': {}}}}]}}}
    recipe = {'schema_version': 2, 'kind': 'native_control_materialization',
        'effort_operations': copy.deepcopy(derived_package.NATIVE_CONTROL_OPERATIONS),
        'model_operations': copy.deepcopy(derived_package.NATIVE_MODEL_OPERATIONS)}
    # The fixed recipe's model-job value describes this small acquired workflow.
    model_job = copy.deepcopy(original['jobs']['initial'])
    model_job['if'] = "${{ inputs.mode == 'initial' and inputs.task_input.task.id == '@@occurrence.id@@' }}"
    model_job['steps'][0]['with']['model'] = {'$value': 'occurrence.model'}
    model_job['steps'][0]['with']['agent']['definitions'] = {'@@occurrence.selector@@': '@@occurrence.role@@'}
    recipe['model_operations'][1]['operations'][0]['value'] = model_job
    source = {'workflows/native.yml': (0o644, admission.canonical(original)),
              'native-control-specialization.yaml': (0o644, admission.canonical(recipe))}
    graph = {name: {'sha256': hashlib.sha256(raw).hexdigest(), 'document': value}
             for (name, (_, raw)), value in zip(source.items(), (original, recipe))}
    source['skill-graph.json'] = (0o644, admission.canonical(graph))
    for role in controls.ROLES:
        source['workflows/agents/' + role + '.yaml'] = (0o644,
            ('name: "' + role + '"\ndescription: "Independent source role"\ninstructions: "Read only."\n').encode())
    source['closure.json'] = (0o644, admission.canonical({'files':
        {name: hashlib.sha256(raw).hexdigest() for name, (_, raw) in source.items()}}))
    base_hash = hashlib.sha256(source['workflows/agents/reviewer.yaml'][1]).hexdigest()
    native_control = {'version': 1, 'base_role': 'reviewer', 'base_sha256': base_hash, 'requested': {},
        'selector': 'reviewer', 'definition_path': 'workflows/agents/reviewer.yaml', 'definition_sha256': base_hash}
    native_control['binding'] = admission.digest({key: native_control[key]
                                                for key in ('base_role', 'base_sha256', 'requested')})
    occurrence = 'task_' + 'a' * 24
    manifest = {'schema_version': 2, 'kind': 'native_control_specialization', 'execution_authority': False,
        'prepared_digest': 'b' * 64, 'source_closure_sha256': hashlib.sha256(source['closure.json'][1]).hexdigest(),
        'source_files': controls.records(source), 'assets': {}, 'draft': None,
        'bindings': [{'task': 'review-original', 'occurrence': occurrence, 'adapter': 'review',
            'assignment_sha256': hashlib.sha256(b'Original adapter assignment.').hexdigest(), 'native_control': native_control}],
        'components': [{'occurrence': occurrence, 'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1, 'model': None}]}
    raw = contract.build(manifest, original, source['workflows/native.yml'][1])
    manifest['controlled_contract'] = {'version': 1, 'path': contract.PATH, 'sha256': hashlib.sha256(raw).hexdigest()}
    manifest['assets'] = {contract.PATH: {'mode': 0o644, 'sha256': hashlib.sha256(raw).hexdigest()}}
    manifest['key'] = admission.digest(manifest)
    files = {**source, contract.PATH: (0o644, raw), controls.MANIFEST: (0o644, admission.canonical(manifest)),
        controls.ORIGINALS + 'closure.json': source['closure.json'],
        controls.ORIGINALS + 'workflows/native.yml': source['workflows/native.yml']}
    close_files(files)
    task = {'id': occurrence, 'kind': 'review', 'writes': False, 'skill': 'review', 'definition': 'reviewer',
        'definition_digest': base_hash, 'assignment': 'Review the exact scope.', 'options': {}, 'agent': {}}
    task['native_control'] = controls._project_task(task, {}, manifest)
    original_call = {'plan': 'artifacts/' + 'c' * 64 + '.json', 'claim': 'claim-original', 'mode': 'initial',
        'definition': 'reviewer', 'agent': '', 'prompt': initial_candidate.original_prompt(task),
        'task_input': {'claim': 'claim-original', 'task': copy.deepcopy(task)}, 'round': 0, 'publication': '', 'turns': 8}
    projection = {'version': 1, 'kind': 'cf-native-call-projection-v1', 'execution_authority': 'none',
        'manifest': manifest['key'], 'binding': native_control['binding'], 'task': occurrence, 'base_role': 'reviewer',
        'base_sha256': base_hash, 'definition_path': native_control['definition_path'], 'definition_sha256': base_hash,
        'original_call': original_call, 'delivery_call': copy.deepcopy(original_call), 'requested_model': None,
        'prospective_component': {'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1},
        'original_assignment_sha256': admission.digest(original_call['task_input']), 'assignment_contract': 'legacy'}
    return files, task, projection


def close_files(files):
    files['closure.json'] = (0o644, admission.canonical({'files':
        {name: hashlib.sha256(raw).hexdigest() for name, (_, raw) in files.items() if name != 'closure.json'}}))


def rehash_contract(files, value):
    value['anchor'] = admission.digest({k: v for k, v in value.items() if k != 'anchor'})
    files[contract.PATH] = (0o644, admission.canonical(value))
    manifest = controls._json(files[controls.MANIFEST][1]); actual = hashlib.sha256(files[contract.PATH][1]).hexdigest()
    manifest['controlled_contract']['sha256'] = actual
    manifest['assets'][contract.PATH]['sha256'] = actual
    manifest['key'] = admission.digest({k: v for k, v in manifest.items() if k != 'key'})
    files[controls.MANIFEST] = (0o644, admission.canonical(manifest))
    close_files(files)


class NativeContractRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('native contract rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.files, self.task, self.projection = source_values()

    def test_rehashed_contract_injuries_and_wrong_task_projection_refuse(self):
        parsed = contract._parse_files(self.files, self.task, self.projection)
        self.assertEqual(parsed['kind'], 'cf-native-controlled-source-v1')
        self.assertEqual(parsed['execution_authority'], 'none')
        manifest = controls._json(self.files[controls.MANIFEST][1])
        self.assertNotIn(manifest['key'].encode(), self.files[contract.PATH][1])
        for injury in ('version', 'kind', 'authority', 'original-native', 'native', 'base', 'definition',
                       'model', 'coordinate', 'inputs', 'output', 'missing', 'extra', 'occurrence', 'prepared', 'cycle'):
            files = copy.deepcopy(self.files); value = controls._json(files[contract.PATH][1])
            if injury == 'version': value['version'] = True
            elif injury == 'kind': value['kind'] = 'foreign'
            elif injury == 'authority': value['execution_authority'] = 'execute'
            elif injury == 'original-native': value['original_native_sha256'] = '0' * 64
            elif injury == 'native': value['native_sha256'] = '0' * 64
            elif injury == 'base': value['bindings'][0]['base_sha256'] = '0' * 64
            elif injury == 'definition': value['bindings'][0]['definition_sha256'] = '0' * 64
            elif injury == 'model': value['bindings'][0]['model'] = 'foreign'
            elif injury == 'coordinate': value['bindings'][0]['component']['step'] = True
            elif injury == 'inputs': value['inputs']['turns']['default'] = 999
            elif injury == 'output': value['output_contract']['additionalProperties'] = True
            elif injury == 'missing': value['bindings'] = []
            elif injury == 'extra': value['bindings'].append(copy.deepcopy(value['bindings'][0]))
            elif injury == 'occurrence': value['bindings'][0]['occurrence'] = 'task_' + '0' * 24
            elif injury == 'prepared': value['prepared_digest'] = '0' * 64
            else: value['manifest'] = manifest['key']
            rehash_contract(files, value)
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                contract._parse_files(files, self.task, self.projection)

    def test_wrong_task_projection_and_original_call_values_refuse(self):
        self.assertEqual(contract._parse_files(self.files, self.task, self.projection)['task'], self.task['id'])
        for injury in ('task', 'binding', 'model', 'component', 'assignment', 'authority', 'prompt', 'call-task'):
            task, projection = copy.deepcopy(self.task), copy.deepcopy(self.projection)
            if injury == 'task': task['id'] = 'task_' + '0' * 24
            elif injury == 'binding': projection['binding'] = '0' * 64
            elif injury == 'model': projection['requested_model'] = 'foreign'
            elif injury == 'component': projection['prospective_component']['step'] = True
            elif injury == 'assignment': task['assignment'] += '\nforeign'
            elif injury == 'prompt':
                projection['original_call']['prompt'] = projection['delivery_call']['prompt'] = 'foreign'
            elif injury == 'call-task':
                projection['original_call']['task_input']['task']['options']['foreign'] = True
                projection['delivery_call']['task_input']['task']['options']['foreign'] = True
                projection['original_assignment_sha256'] = admission.digest(projection['original_call']['task_input'])
            else: projection['execution_authority'] = 'execute'
            with self.subTest(injury=injury), self.assertRaises(ValueError): contract._parse_files(self.files, task, projection)

    def test_missing_null_v1_and_descriptor_modes_never_fall_back(self):
        self.assertEqual(contract._parse_files(self.files, self.task, self.projection)['version'], 1)
        for injury in ('null', 'v1', 'descriptor-version', 'descriptor-path'):
            files = copy.deepcopy(self.files); manifest = controls._json(files[controls.MANIFEST][1])
            if injury in ('null', 'v1'):
                files.pop(contract.PATH); manifest['assets'].pop(contract.PATH); manifest['controlled_contract'] = None
                if injury == 'v1': manifest['schema_version'] = 1
            elif injury == 'descriptor-version': manifest['controlled_contract']['version'] = True
            else: manifest['controlled_contract']['path'] = '../foreign'
            manifest['key'] = admission.digest({k: v for k, v in manifest.items() if k != 'key'})
            files[controls.MANIFEST] = (0o644, admission.canonical(manifest)); close_files(files)
            with self.subTest(injury=injury), self.assertRaises(ValueError): contract._parse_files(files, self.task, self.projection)

    def test_parse_reader_consumes_the_exact_acquired_inventory(self):
        root = Path('/unit/native-source')
        with patch.object(controls, '_files', return_value=self.files) as reader:
            parsed = contract.parse(root, self.task, self.projection)
        reader.assert_called_once_with(root)
        self.assertEqual(parsed, contract._parse_files(self.files, self.task, self.projection))
