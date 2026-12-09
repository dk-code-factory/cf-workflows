"""Original native-call association with explicit producer and source values.

Actual compiler/ledger assignments, source-file mutation and special-procedure
joins stay integration checks. No acceptance, native result or provider is used.
"""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

from tests.test_controlled_runtime_rules import controlled_values
from tests.test_native_materialization_rules import materialization_values
from prfix import app, initial_candidate, initial_runtime, native_controls as controls


def delivery_values(agent=None):
    files, _, (plan, task, assignment, call), inputs, _, _, _ = controlled_values()
    if agent is not None:
        _, _, _, _, _, manifest, files = materialization_values([agent])
        task['agent'] = copy.deepcopy(agent)
    else:
        manifest = controls._json(files[controls.MANIFEST][1])
    task.update(options={}, checklist=[{'id': 'scope', 'text': 'Review original scope.'}],
                required=True, runtime_fingerprint='a' * 64)
    task['native_control'] = controls._project_task(task, task['agent'], manifest)
    assignment.update(task=copy.deepcopy(task), report_contract='Return the exact report.')
    call.update(plan='artifacts/' + controls.digest(plan) + '.json', task_input=copy.deepcopy(assignment))
    inputs['plan'] = call['plan']
    return files, manifest, plan, task, assignment, inputs, call


def projected(values):
    _, manifest, plan, task, assignment, inputs, call = values
    return controls._project_call_manifest(plan, task, assignment, call, inputs, manifest)


class Forbidden:
    def __getattr__(self, name):
        raise AssertionError('effect before HOLD: ' + name)


class NativeDeliveryRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('native delivery attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_requested_control_variations_preserve_complete_legacy_call_and_detach_output(self):
        for agent in ({}, {'model': 'requested-model'}, {'reasoning_effort': 'low'},
                      {'model': 'requested-model', 'reasoning_effort': 'medium'}):
            values = delivery_values(agent)
            files, manifest, plan, task, assignment, inputs, call = values
            self.assertEqual(controls._validate_v2(files), manifest)
            before = copy.deepcopy((plan, task, assignment, inputs, call))
            projection = projected(values)
            self.assertEqual(projection['original_call'], call)
            expected = copy.deepcopy(call); expected['definition'] = task['native_control']['selector']
            self.assertEqual(projection['delivery_call'], expected)
            self.assertEqual(projection['requested_model'], agent.get('model'))
            self.assertEqual(projection['manifest'], manifest['key'])
            self.assertEqual(projection['original_assignment_sha256'], controls.digest(assignment))
            self.assertEqual(projection['assignment_contract'], 'legacy')
            self.assertEqual(projection['execution_authority'], 'none')
            self.assertEqual(projection['prospective_component'], {'workflow': 'workflows/native.yml',
                'job': 'initial_' + controls.digest(task['id'])[:20] if 'model' in agent else 'initial', 'step': 1})
            projection['delivery_call']['task_input']['task']['assignment'] = 'mutated output'
            self.assertEqual((plan, task, assignment, inputs, call), before)

    def test_same_id_input_injuries_refuse_before_binding(self):
        files, manifest, plan, task, assignment, inputs, original = delivery_values({'reasoning_effort': 'low'})
        self.assertEqual(projected((files, manifest, plan, task, assignment, inputs, original))['original_call'], original)
        for injury in ('prompt', 'assignment', 'options', 'checklist', 'required', 'extra-task',
                       'settings', 'snapshot', 'report-contract', 'payload', 'claim', 'plan',
                       'turns', 'bool-turns', 'round', 'agent', 'publication', 'extra-call', 'legacy-metadata', 'oversize'):
            call = copy.deepcopy(original)
            if injury == 'prompt': call['prompt'] = 'foreign prompt'
            elif injury in ('assignment', 'options', 'checklist', 'required', 'extra-task'):
                nested = call['task_input']['task']
                if injury == 'assignment': nested['assignment'] += '\nforeign'
                elif injury == 'options': nested['options']['foreign'] = True
                elif injury == 'checklist': nested['checklist'] = []
                elif injury == 'required': nested['required'] = not nested['required']
                else: nested['foreign'] = True
                self.assertEqual(nested['id'], task['id'])
            elif injury == 'settings': call['task_input']['settings']['foreign'] = True
            elif injury == 'snapshot': call['task_input']['snapshot']['head'] = '0' * 40
            elif injury == 'report-contract': call['task_input']['report_contract'] += ' foreign'
            elif injury == 'payload': call['task_input']['payload']['foreign'] = True
            elif injury == 'claim': call['claim'] += 'foreign'
            elif injury == 'plan': call['plan'] = 'artifacts/' + '0' * 64 + '.json'
            elif injury == 'turns': call['turns'] += 1
            elif injury == 'bool-turns': call['turns'] = True
            elif injury == 'round': call['round'] = True
            elif injury == 'agent': call['agent'] = 'foreign-agent'
            elif injury == 'publication': call['publication'] = 'foreign'
            elif injury == 'extra-call': call['extra'] = None
            elif injury == 'legacy-metadata': call['task_input']['task'].pop('runtime_fingerprint')
            else: call['prompt'] = 'x' * (900 << 10)
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                controls._project_call_manifest(plan, task, assignment, call, inputs, manifest)

    def test_assignment_byte_bound_counts_complete_original_prompt_and_input(self):
        _, _, plan, task, assignment, inputs, call = delivery_values()
        assignment['payload'] = {'padding': ''}
        call['task_input'] = copy.deepcopy(assignment)
        size = len(call['prompt'].encode()) + len(controls.canonical(call['task_input']))
        assignment['payload']['padding'] = 'x' * ((900 << 10) - size)
        call['task_input'] = copy.deepcopy(assignment)
        self.assertEqual(len(call['prompt'].encode()) + len(controls.canonical(call['task_input'])), 900 << 10)
        self.assertEqual(controls._associate_call(plan, task, assignment, call, inputs), 'legacy')
        assignment['payload']['padding'] += 'x'
        call['task_input'] = copy.deepcopy(assignment)
        with self.assertRaisesRegex(ValueError, 'assignment exceeds native prompt allowance'):
            controls._associate_call(plan, task, assignment, call, inputs)

    def test_source_and_original_task_associations_refuse(self):
        values = delivery_values({'model': 'requested'})
        _, manifest, plan, task, assignment, inputs, call = values
        self.assertEqual(projected(values)['task'], task['id'])
        for injury in ('assignment-task', 'duplicate-plan-task', 'foreign-plan-task', 'plan-settings',
                       'inputs-task', 'inputs-turns', 'inputs-plan', 'joint-plan-reference', 'marker'):
            p, t, a, i, c = copy.deepcopy((plan, task, assignment, inputs, call))
            if injury == 'assignment-task': a['task']['options']['foreign'] = True
            elif injury == 'duplicate-plan-task': p['tasks'].append(copy.deepcopy(t))
            elif injury == 'foreign-plan-task': p['tasks'][p['tasks'].index(t)]['checklist'] = []
            elif injury == 'plan-settings': p['settings']['foreign'] = True
            elif injury == 'inputs-task': i['task'] = 'foreign'
            elif injury == 'inputs-turns': i['turns'] = True
            elif injury == 'inputs-plan': i['plan'] = 'artifacts/' + '0' * 64 + '.json'
            elif injury == 'joint-plan-reference': i['plan'] = c['plan'] = 'artifacts/' + '0' * 64 + '.json'
            else: t['native_control']['manifest'] = '0' * 64
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                controls._project_call_manifest(p, t, a, c, i, manifest)

    def test_strict_association_uses_original_renderer_and_refuses_metadata_changes(self):
        _, _, plan, task, assignment, inputs, _ = delivery_values()
        plan.update(mode='fix', assignment_contract=initial_candidate.CONTRACT, stages=[{'kind': 'tasks'}])
        task['assignment_contract'] = initial_candidate.CONTRACT
        assignment['task'] = copy.deepcopy(task)
        inputs['plan'] = 'artifacts/' + controls.digest(plan) + '.json'
        candidate = initial_candidate.render(assignment, turns=plan['turns'])
        call = initial_runtime.call(inputs['plan'], assignment['claim'], candidate)
        self.assertEqual(controls._associate_call(plan, task, assignment, call, inputs), initial_candidate.CONTRACT)
        self.assertNotIn('runtime_fingerprint', call['task_input']['task'])
        self.assertIn('runtime_fingerprint', assignment['task'])
        for injury in ('prompt', 'checklist', 'payload', 'metadata-add', 'metadata-delete'):
            bad = copy.deepcopy(call)
            if injury == 'prompt': bad['prompt'] += 'foreign'
            elif injury == 'checklist': bad['task_input']['task']['checklist'] = []
            elif injury == 'payload': bad['task_input']['payload']['foreign'] = True
            elif injury == 'metadata-add': bad['task_input']['task']['runtime_fingerprint'] = 'foreign'
            else: bad['task_input'].pop('payload_contract')
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                controls._associate_call(plan, task, assignment, bad, inputs)

    def test_legacy_procedure_context_cannot_be_omitted_or_changed(self):
        _, _, plan, task, assignment, inputs, call = delivery_values()
        assignment['drafting'] = {'operation': 'draft-issue', 'original': ['complete', 'context']}
        call['task_input'] = copy.deepcopy(assignment)
        self.assertEqual(controls._associate_call(plan, task, assignment, call, inputs), 'legacy')
        for injury in ('missing', 'changed'):
            bad = copy.deepcopy(call)
            if injury == 'missing': bad['task_input'].pop('drafting')
            else: bad['task_input']['drafting']['foreign'] = True
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                controls._associate_call(plan, task, assignment, bad, inputs)

    def test_shared_prompt_defaults_and_absolute_preclaim_hold(self):
        files, _, plan, task, assignment, _, _ = delivery_values({'reasoning_effort': 'low'})
        for text in ('', 'Original prompt', 'Exact café\n\nTrailing\n'):
            altered = copy.deepcopy(assignment); altered['task']['assignment'] = text
            expected = text + '\nReturn the exact structured report contract and checklist.'
            self.assertEqual(initial_candidate.original_prompt(altered['task']), expected)
            self.assertEqual(initial_candidate.render(altered, turns=plan['turns'])['prompt'], expected)
        def inventory(root):
            self.assertEqual(root, controls.PACKAGE)
            return copy.deepcopy(files)
        def present(path):
            self.assertEqual(Path(path), controls.PACKAGE / controls.MANIFEST)
            return True
        with patch.object(controls, '_files', side_effect=inventory), \
                patch.object(controls.os.path, 'lexists', side_effect=present), \
                patch.object(app, '_snapshot', side_effect=AssertionError('snapshot before HOLD')):
            with self.assertRaisesRegex(ValueError, 'controlled execution remains HOLD'):
                app.prepare_claim(Path('/unit/workspace'), Forbidden(), Forbidden(), plan, {'task': task['id']})
            removed = copy.deepcopy(task); removed.pop('agent'); removed.pop('native_control')
            changed = copy.deepcopy(plan); changed['tasks'] = [removed]
            with self.assertRaisesRegex(ValueError, 'controlled execution remains HOLD'):
                app.prepare_claim(Path('/unit/workspace'), Forbidden(), Forbidden(), changed, {'task': removed['id']})
