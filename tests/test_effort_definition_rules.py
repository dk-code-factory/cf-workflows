"""Effort derivation rules use literal prepared occurrences and closed in-memory sources."""
import copy
import hashlib
import json
import unittest
from unittest.mock import patch

from cf_workflows import admission, derived_package, dk_pr_fix

RECIPE = {'schema_version': 2, 'kind': 'native_control_materialization', 'effort_operations': [{'action': 'set', 'document': 'workflows/native.yml', 'path': ['jobs', 'initial', 'steps', 0, 'with', 'agent', 'definitions'], 'value': {'$value': 'definitions'}}], 'model_operations': [{'action': 'set', 'document': 'workflows/native.yml', 'path': ['jobs', 'initial', 'if'], 'value': {'$join': {'separator': '', 'items': ["${{ inputs.mode == 'initial' and ", {'$join': {'separator': ' and ', 'items': {'$each': {'source': 'occurrences', 'as': 'occurrence', 'value': "inputs.task_input.task.id != '@@occurrence.id@@'"}}}}, ' }}']}}}, {'for_each': 'occurrences', 'as': 'occurrence', 'operations': [{'action': 'set', 'document': 'workflows/native.yml', 'path': ['jobs', '@@occurrence.job@@'], 'value': {'if': "${{ inputs.mode == 'initial' and inputs.task_input.task.id == '@@occurrence.id@@' }}", 'steps': [{'id': 'task', 'uses': 'agent/run', 'with': {'agent': {'select': '${{ inputs.definition }}', 'definitions': {'@@occurrence.selector@@': '@@occurrence.role@@'}}, 'turns': '${{ inputs.turns }}', 'prompt': '${{ inputs.prompt }}', 'input': '${{ inputs.task_input }}', 'output': {'format': 'json', 'repair-attempts': 0, 'schema': 'task-report'}, 'model': {'$value': 'occurrence.model'}}, 'continue-on-error': True}], 'outputs': {'agent': '${{ steps.task.outputs.agent }}', 'report': '${{ steps.task.outputs.structured }}', 'status': '${{ steps.task.status }}', 'error': '${{ steps.task.error }}', 'failure_class': '${{ steps.task.failure_class }}', 'unsafe_failure_class': '${{ steps.task.unsafe_failure_class }}'}}}, {'action': 'append', 'document': 'workflows/native.yml', 'path': ['jobs', 'accept', 'needs'], 'value': '@@occurrence.job@@'}, {'action': 'set', 'document': 'workflows/native.yml', 'path': ['jobs', 'accept', 'steps', 0, 'with', 'payload', 'results', '@@occurrence.job@@'], 'value': {'status': '${{ needs.@@occurrence.job@@.status }}', 'output': '${{ needs.@@occurrence.job@@.outputs }}'}}]}, {'action': 'set', 'document': 'workflows/native.yml', 'path': ['jobs', 'accept', 'if'], 'value': {'$join': {'separator': '', 'items': ["${{ needs.initial.status != 'failed' and needs.initial.status != 'needs_attention' and needs.retry.status != 'failed' and needs.retry.status != 'needs_attention' and needs.checklist.status != 'failed' and needs.checklist.status != 'needs_attention'", {'$join': {'separator': '', 'items': {'$each': {'source': 'occurrences', 'as': 'occurrence', 'value': " and needs.@@occurrence.job@@.status != 'failed' and needs.@@occurrence.job@@.status != 'needs_attention'"}}}}, ' }}']}}}], 'deadline_operations': [{'action': 'set', 'document': 'workflows/helper.yml', 'path': ['jobs', 'action', 'steps', 0, 'caller-deadline'], 'value': 'original-context-v1'}, {'action': 'set', 'document': 'workflows/native.yml', 'path': ['step-definitions', 'retained-helper', 'step', 'caller-deadline'], 'value': 'original-context-v1'}]}


def source_values():
    roles = ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')
    definitions = {role: 'agents/' + role + '.yaml' for role in roles}
    native = {'jobs': {'initial': {'steps': [{'uses': 'agent/run',
        'with': {'agent': {'definitions': definitions}}}]}}, 'unchanged': 'literal source field'}
    files = {'workflows/native.yml': (0o644, b'literal native workflow source'),
             'native-control-specialization.yaml': (0o644, json.dumps(RECIPE).encode())}
    for role in roles:
        content = ('name: "' + role + '"\ndescription: "One role"\ninstructions: "Perform the assignment."\n'
                   'reasoning-effort: "high"\n').encode()
        files['workflows/agents/' + role + '.yaml'] = (0o644, content)
    graph = {'workflows/native.yml': {'sha256': hashlib.sha256(files['workflows/native.yml'][1]).hexdigest(),
                                    'document': native},
             'native-control-specialization.yaml': {
                 'sha256': hashlib.sha256(files['native-control-specialization.yaml'][1]).hexdigest(),
                 'document': copy.deepcopy(RECIPE)}}
    files['skill-graph.json'] = (0o644, json.dumps(graph).encode())
    rehash(files)
    return files


def rehash(files):
    files['closure.json'] = (0o644, json.dumps({'files': {
        name: hashlib.sha256(data).hexdigest() for name, (_, data) in files.items() if name != 'closure.json'}}).encode())


def record_values(agents, files):
    catalog = {role: {'path': path, 'sha256': hashlib.sha256(files[path][1]).hexdigest()}
               for role, path in dk_pr_fix.ROLES.items()}
    tasks = [{'id': 'review-' + str(number), 'kind': 'review', 'writes': False, 'adapter': 'review',
              'definition': 'reviewer', 'definition_sha256': catalog['reviewer']['sha256'],
              **({'agent': copy.deepcopy(agent)} if agent is not None else {})}
             for number, agent in enumerate(agents)]
    return {'tasks': tasks, 'stages': [{'kind': 'reviews', 'groups': [[task['id'] for task in tasks]]}],
            'catalog': catalog, 'adapters': {'review': {'definition': 'reviewer'}}, 'profiles': {}}


class EffortDefinitionRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('effort definition rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def source(self):
        return source_values()

    def record(self, agents):
        return record_values(agents, self.source())

    def test_literal_efforts_preserve_each_binding_and_the_original_graph(self):
        files = self.source()
        before = copy.deepcopy(files)
        record = self.record([{'reasoning_effort':e} for e in ('none','minimal','low','medium','high','xhigh')])
        saved = copy.deepcopy(record)
        result = derived_package._native_control_assets(record, files)
        base = files['workflows/agents/reviewer.yaml'][1]
        self.assertEqual(len(result['bindings']), 6)
        self.assertEqual(set(result['definitions']) & set(dk_pr_fix.ROLES), set(dk_pr_fix.ROLES))
        for task, occurrence in zip(record['tasks'], result['bindings']):
            self.assertEqual(set(occurrence), {'task','native_control'})
            self.assertEqual(occurrence['task'], task['id'])
            binding = occurrence['native_control']
            self.assertEqual(set(binding), {'version','binding','base_role','base_sha256','requested',
                                            'selector','definition_path','definition_sha256'})
            effort = task['agent']['reasoning_effort']
            self.assertEqual(binding['requested'], task['agent'])
            expected_key = {'base_role':'reviewer', 'base_sha256':hashlib.sha256(base).hexdigest(),
                            'requested':task['agent']}
            self.assertEqual(binding['binding'], hashlib.sha256(admission.canonical(expected_key)).hexdigest())
            if effort == 'high':
                self.assertEqual(binding['selector'], 'reviewer')
                self.assertEqual(binding['definition_path'], 'workflows/agents/reviewer.yaml')
                self.assertNotIn(binding['definition_path'], result['assets'])
                data = base
            else:
                self.assertEqual(binding['selector'], 'controlled_'+binding['binding'][:20])
                mode, data = result['assets'][binding['definition_path']]
                self.assertEqual(mode, 0o644)
            expected = base.replace(b'reasoning-effort: "high"\n',
                                    ('reasoning-effort: '+json.dumps(effort)+'\n').encode())
            self.assertEqual(data, expected)
            self.assertEqual(binding['definition_sha256'], hashlib.sha256(data).hexdigest())
            admission.role_definition(data, 'actual derived role')
        original = json.loads(files['skill-graph.json'][1])['workflows/native.yml']['document']
        actual = json.loads(result['assets']['workflows/native.yml'][1])
        changed = copy.deepcopy(original)
        changed['jobs']['initial']['steps'][0]['with']['agent']['definitions'] = result['definitions']
        self.assertEqual(actual, changed)
        for role in dk_pr_fix.ROLES:
            self.assertEqual(files[dk_pr_fix.ROLES[role]], before[dk_pr_fix.ROLES[role]])
        self.assertFalse(result['manifest']['execution_authority'])
        self.assertEqual(result['manifest']['assets'], derived_package._records(result['assets']))
        self.assertEqual(result['manifest']['source_files'], derived_package._records(files))
        self.assertEqual(files, before)
        self.assertEqual(record, saved)


    def test_defaults_model_only_and_repeated_prepared_occurrences(self):
        files = self.source()
        for agent in (None, {}, {'model':'requested-model'}):
            with self.subTest(agent=agent):
                self.assertIsNone(derived_package._native_control_assets(self.record([agent]), files))
        record = self.record([{'reasoning_effort':'low'}, {'reasoning_effort':'low'},
                              {'model':'different-model', 'reasoning_effort':'low'}])
        result = derived_package._native_control_assets(record, files)
        self.assertEqual([b['task'] for b in result['bindings']], [t['id'] for t in record['tasks']])
        self.assertNotEqual(result['bindings'][0]['task'], result['bindings'][1]['task'])
        self.assertEqual(result['bindings'][0]['native_control']['binding'], result['bindings'][1]['native_control']['binding'])
        self.assertNotEqual(result['bindings'][0]['native_control']['binding'], result['bindings'][2]['native_control']['binding'])
        self.assertEqual(len(result['assets']), 3)  # two role files and the one original native document
        self.assertEqual(result['assets'][result['bindings'][2]['native_control']['definition_path']][1],
                         result['assets'][result['bindings'][0]['native_control']['definition_path']][1])
        many = self.record([{'reasoning_effort':'low'}]*40)
        self.assertEqual(len(derived_package._native_control_assets(many, files)['bindings']), 40)
        many['tasks'].append(copy.deepcopy(many['tasks'][0]))
        with self.assertRaisesRegex(ValueError, 'task bound'):
            derived_package._native_control_assets(many, files)


    def test_unsupported_roles_source_and_closed_tuple_refuse(self):
        files = self.source()
        record = self.record([{'reasoning_effort':'low'}])
        for effort in ('max','ultra'):
            with self.subTest(effort=effort), self.assertRaisesRegex(ValueError, 'unsupported effort'):
                derived_package._native_control_assets(self.record([{'reasoning_effort':effort}]), files)
        for change in ('role','digest','write','tuple','id'):
            bad = copy.deepcopy(record)
            if change == 'role': bad['tasks'][0]['definition'] = 'unowned-role'
            if change == 'digest': bad['tasks'][0]['definition_sha256'] = '0'*64
            if change == 'write': bad['tasks'][0]['writes'] = True
            if change == 'tuple': bad['tasks'][0]['agent']['unknown'] = True
            if change == 'id': bad['tasks'][0]['id'] = ''
            with self.subTest(change=change), self.assertRaises(ValueError):
                derived_package._native_control_assets(bad, files)
        for path in ('workflows/agents/reviewer.yaml', 'workflows/native.yml', 'skill-graph.json',
                     'native-control-specialization.yaml'):
            bad = copy.deepcopy(files)
            bad[path] = (0o644, bad[path][1]+b'\n')
            with self.subTest(source=path), self.assertRaises(ValueError):
                derived_package._native_control_assets(record, bad)
        bad = copy.deepcopy(files)
        bad.pop('native-control-specialization.yaml')
        with self.assertRaises(ValueError): derived_package._native_control_assets(record, bad)
        bad = copy.deepcopy(files)
        bad['../outside'] = (0o644, b'foreign')
        with self.assertRaises(ValueError): derived_package._native_control_assets(record, bad)


    def test_hash_collisions_bounds_and_fixed_recipe_are_closed(self):
        files = self.source()
        record = self.record([{'reasoning_effort':'low'}, {'reasoning_effort':'medium'}])
        original = admission.digest
        for complete in (False, True):
            def collide(value):
                actual = original(value)
                return ('a'*64 if complete else 'a'*20+actual[20:]) if isinstance(value, dict) and set(value)=={'base_role','base_sha256','requested'} else actual
            with self.subTest(complete=complete), patch.object(admission, 'digest', collide), self.assertRaisesRegex(ValueError, 'collision'):
                derived_package._native_control_assets(record, files)
        for kind in ('mode','definition-size','files','bytes','recipe','graph'):
            bad = copy.deepcopy(files)
            if kind == 'mode': bad['workflows/agents/reviewer.yaml'] = (0o120777, b'target')
            if kind == 'definition-size':
                bad['workflows/agents/reviewer.yaml'] = (0o644, b'x'*(1<<20)+b'x')
                closure = json.loads(bad['closure.json'][1])
                closure['files']['workflows/agents/reviewer.yaml'] = hashlib.sha256(bad['workflows/agents/reviewer.yaml'][1]).hexdigest()
                bad['closure.json'] = (0o644,json.dumps(closure).encode())
            if kind == 'files': bad.update({'extra/'+str(n):(0o644,b'') for n in range(derived_package.MAX_FILES)})
            if kind == 'bytes': bad['large'] = (0o644, b'x'*(derived_package.MAX_BYTES+1))
            if kind in ('recipe','graph'):
                graph = json.loads(bad['skill-graph.json'][1])
                if kind == 'recipe':
                    recipe = graph['native-control-specialization.yaml']['document']
                    recipe['effort_operations'][0]['path'] = ['jobs','initial','steps']
                    data = json.dumps(recipe).encode()
                    bad['native-control-specialization.yaml'] = (0o644,data)
                    graph['native-control-specialization.yaml']['sha256'] = hashlib.sha256(data).hexdigest()
                else:
                    graph['workflows/native.yml']['document']['jobs']['initial']['steps'][0]['with']['agent']['definitions']['foreign'] = 'agents/foreign.yaml'
                bad['skill-graph.json'] = (0o644,json.dumps(graph).encode())
                # Even an internally rehashed graph cannot gain a second recipe operation or role.
                closure = json.loads(bad['closure.json'][1])
                for path in ('skill-graph.json','native-control-specialization.yaml'):
                    closure['files'][path] = hashlib.sha256(bad[path][1]).hexdigest()
                bad['closure.json'] = (0o644,json.dumps(closure).encode())
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                derived_package._native_control_assets(record, bad)


    def test_original_occurrence_and_closed_nested_request_associations_refuse(self):
        files = self.source()
        record = self.record([{'reasoning_effort':'low'}, {'reasoning_effort':'medium'}])
        for injury in ('foreign-task','duplicate-task','duplicate-stage','nested-request'):
            bad = copy.deepcopy(record)
            if injury == 'foreign-task': bad['tasks'][0]['id'] = 'foreign-original-task'
            if injury == 'duplicate-task': bad['tasks'][1]['id'] = bad['tasks'][0]['id']
            if injury == 'duplicate-stage': bad['stages'][0]['groups'].append([bad['tasks'][0]['id']])
            if injury == 'nested-request': bad['tasks'][0]['agent'] = {'reasoning_effort':'low', 'native_control':{}}
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                derived_package._native_control_assets(bad, files)


    def test_model_line_missing_effort_append_and_existing_derived_alias(self):
        files = self.source()
        path = 'workflows/agents/reviewer.yaml'
        changed = files[path][1].replace(b'reasoning-effort: "high"\n', b'model: "original-role-model"\n')
        files[path] = (0o644, changed)
        rehash(files)
        record = record_values([{'model': 'separate-requested-model', 'reasoning_effort': 'none'}], files)
        result = derived_package._native_control_assets(record, files)
        [occurrence] = result['bindings']
        binding = occurrence['native_control']
        data = result['assets'][binding['definition_path']][1]
        self.assertEqual(data, changed + b'reasoning-effort: "none"\n')
        self.assertIn(b'model: "original-role-model"\n', data)
        self.assertNotIn(b'separate-requested-model', data)
        self.assertEqual(binding['requested'], record['tasks'][0]['agent'])
        files[binding['definition_path']] = (0o644, data)
        rehash(files)
        with self.assertRaisesRegex(ValueError, 'collides with source'):
            derived_package._native_control_assets(record, files)

    def test_appending_effort_cannot_exceed_the_definition_byte_bound(self):
        files = self.source()
        prefix = b'name: "Reviewer"\ndescription: "Original role"\ninstructions: "'
        suffix = b'"\n'
        content = prefix + b'x' * ((1 << 20) - len(prefix) - len(suffix)) + suffix
        self.assertEqual(len(content), 1 << 20)
        admission.role_definition(content, 'original role at exact size bound')
        files['workflows/agents/reviewer.yaml'] = (0o644, content)
        rehash(files)
        record = record_values([{'reasoning_effort': 'low'}], files)
        with self.assertRaisesRegex(ValueError, 'definition byte bound'):
            derived_package._native_control_assets(record, files)
