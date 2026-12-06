"""Pure B2a contract: real prep/assignment readers, no engine or admission claim."""
import copy
import importlib
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import dk_pr_fix
from test_dk_pr_fix import PreflightFixture, git
import test_native_control_projection as projection_fixture
import test_initial_candidate as strict_fixture
import test_dk_pr_fix_drafting as drafting_fixture


class DeliveryFixture(PreflightFixture):
    record = projection_fixture.ProjectionSource.record
    stage = projection_fixture.ProjectionSource.stage
    helpers = projection_fixture.ProjectionSource.helpers

    def compiled(self, agents):
        prepared, staged = self.stage(agents)
        compiler, app, controls, capture = self.helpers(staged['root'])
        core = importlib.import_module(controls.__package__ + '.core')
        initial = importlib.import_module(controls.__package__ + '.initial_candidate')
        projection = dk_pr_fix.prepared_projection(prepared['prepared'])
        inputs = dict(projection['inputs']); inputs.pop('request')
        namespace = self.base / 'original-ledger'
        namespace.mkdir()
        environment = patch.dict(os.environ, CF_WORKFLOWS_STATE=str(namespace))
        environment.start(); self.addCleanup(environment.stop)
        # Only remote capture is SCRIPTED: actual Git head/tree/paths, no fake
        # admitted candidate, native success or accepted SQL. Compiler/ledger
        # and immutable plan creation are the original production paths.
        snapshot = {'head': git(self.repo, 'rev-parse', 'HEAD'),
                    'local_tree': git(self.repo, 'rev-parse', 'HEAD^{tree}'),
                    'paths': ['AGENTS.md']}
        with patch.object(capture, 'capture', return_value=copy.deepcopy(snapshot)):
            result = compiler.prepare(self.repo, projection['request_document'], inputs, 'f' * 64, object())
        plan = core.read_artifact(self.repo, result['plan'])
        ledger = core.Ledger(self.repo, plan['logical_run'], plan['pr']['url'])
        self.addCleanup(ledger.close)
        return staged, app, controls, initial, core, plan, result, ledger

    def delivery(self, app, core, plan, result, ledger, task):
        invocation, _, claim = app._claim_route(ledger, plan, task, core.digest(plan['snapshot']))
        payload = {'original': ['input', {'preserve': True}]}
        assignment = app._initial_assignment(self.repo, object(), ledger, plan, task,
                                              plan['snapshot'], payload, claim, invocation)
        inputs = {'plan': result['plan'], 'task': task['id'], 'turns': plan['turns'], 'payload': payload}
        call = {'plan': result['plan'], 'claim': claim, 'mode': 'initial',
                'definition': task['definition'], 'agent': '',
                'prompt': task['assignment'] + '\nReturn the exact structured report contract and checklist.',
                'task_input': copy.deepcopy(assignment), 'round': 0, 'publication': '', 'turns': plan['turns']}
        return assignment, inputs, call


class Carrier(DeliveryFixture):
    def test_genuine_legacy_projection_preserves_complete_call(self):
        agents = [{}, {'model': 'requested-model'}, {'reasoning_effort': 'low'},
                  {'model': 'requested-model', 'reasoning_effort': 'medium'}]
        staged, app, controls, initial, core, plan, result, ledger = self.compiled(agents)
        for task in [t for t in plan['tasks'] if t['kind'] == 'review']:
            with self.subTest(agent=task['agent']):
                assignment, inputs, call = self.delivery(app, core, plan, result, ledger, task)
                before = copy.deepcopy((plan, task, assignment, call, inputs))
                projected = controls.project_call(plan, task, assignment, call, original_inputs=inputs)
                self.assertEqual(projected['original_call'], call)
                expected = copy.deepcopy(call); expected['definition'] = task['native_control']['selector']
                self.assertEqual(projected['delivery_call'], expected)
                self.assertEqual(projected['requested_model'], task['agent'].get('model'))
                self.assertEqual(projected['manifest'], staged['manifest']['key'])
                self.assertEqual(projected['original_assignment_sha256'], core.digest(assignment))
                self.assertEqual(projected['assignment_contract'], 'legacy')
                job = ('initial_' + core.digest(task['id'])[:20]) if 'model' in task['agent'] else 'initial'
                self.assertEqual(projected['prospective_component'],
                                 {'workflow': 'workflows/native.yml', 'job': job, 'step': 1})
                self.assertEqual(projected['execution_authority'], 'none')
                self.assertEqual((plan, task, assignment, call, inputs), before)
                self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 0)
                self.assertEqual(ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0], 0)
                projected['delivery_call']['task_input']['task']['assignment'] = 'mutated output'
                self.assertEqual((plan, task, assignment, call, inputs), before)


class Refusals(DeliveryFixture):
    def test_same_id_input_injuries_refuse_before_binding(self):
        _, app, controls, _, core, plan, result, ledger = self.compiled([{'reasoning_effort': 'low'}])
        task = next(t for t in plan['tasks'] if t['kind'] == 'review')
        assignment, inputs, original = self.delivery(app, core, plan, result, ledger, task)
        controls.project_call(plan, task, assignment, original, original_inputs=inputs)
        for injury in ('prompt', 'assignment', 'options', 'checklist', 'required', 'extra-task',
                       'settings', 'snapshot', 'report-contract', 'payload', 'claim', 'plan',
                       'turns', 'bool-turns', 'round', 'agent', 'publication', 'extra-call',
                       'legacy-metadata', 'oversize'):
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
                controls.project_call(plan, task, assignment, call, original_inputs=inputs)
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 0)

    def test_source_and_original_task_associations_refuse(self):
        staged, app, controls, _, core, plan, result, ledger = self.compiled([{'model': 'requested'}])
        task = next(t for t in plan['tasks'] if t['kind'] == 'review')
        assignment, inputs, call = self.delivery(app, core, plan, result, ledger, task)
        for injury in ('assignment-task', 'duplicate-plan-task', 'foreign-plan-task', 'plan-settings',
                       'inputs-task', 'inputs-turns', 'inputs-plan', 'joint-plan-reference', 'marker', 'source'):
            p, t, a, i, c = copy.deepcopy((plan, task, assignment, inputs, call))
            source = Path(staged['root']) / task['native_control']['definition_path']
            raw = source.read_bytes()
            try:
                if injury == 'assignment-task': a['task']['options']['foreign'] = True
                elif injury == 'duplicate-plan-task': p['tasks'].append(copy.deepcopy(t))
                elif injury == 'foreign-plan-task': p['tasks'][p['tasks'].index(t)]['checklist'] = []
                elif injury == 'plan-settings': p['settings']['foreign'] = True
                elif injury == 'inputs-task': i['task'] = 'foreign'
                elif injury == 'inputs-turns': i['turns'] = True
                elif injury == 'inputs-plan': i['plan'] = 'artifacts/' + '0' * 64 + '.json'
                elif injury == 'joint-plan-reference':
                    i['plan'] = c['plan'] = 'artifacts/' + '0' * 64 + '.json'
                elif injury == 'marker': t['native_control']['manifest'] = '0' * 64
                else: source.write_bytes(raw + b'\n')
                with self.subTest(injury=injury), self.assertRaises(ValueError):
                    controls.project_call(p, t, a, c, original_inputs=i)
            finally:
                source.write_bytes(raw)


class Boundary(DeliveryFixture):
    def test_strict_association_uses_genuine_original_renderer(self):
        # Actual original strict compiler/SQLite fixture, not a relabeled
        # controlled plan. This validates association only, NOT source admission.
        case = strict_fixture.InitialCandidate(methodName='runTest')
        case.setUp(); self.addCleanup(case.doCleanups)
        from prfix import initial_runtime, native_controls
        invocation, _, claim = strict_fixture.app._claim_route(case.ledger, case.plan, case.review,
                                                              strict_fixture.digest(case.plan['snapshot']))
        assignment = strict_fixture.app._initial_assignment(case.root, case.provider, case.ledger,
            case.plan, case.review, case.plan['snapshot'], {}, claim, invocation)
        candidate = strict_fixture.initial_candidate.render(assignment, turns=case.plan['turns'])
        call = initial_runtime.call(case.fixture.prepared['plan'], claim, candidate)
        inputs = {'plan': case.fixture.prepared['plan'], 'task': case.review['id'], 'turns': case.plan['turns']}
        self.assertEqual(native_controls._associate_call(case.plan, case.review, assignment, call, inputs),
                         strict_fixture.initial_candidate.CONTRACT)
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
                native_controls._associate_call(case.plan, case.review, assignment, bad, inputs)
        self.assertEqual(case.ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0], 0)

    def test_genuine_drafting_legacy_procedure_input_is_whole(self):
        case = drafting_fixture.Fixture(methodName='runTest')
        case.setUp(); self.addCleanup(case.doCleanups)
        from prfix import native_controls
        from prfix.core import Ledger, read_artifact
        plan = case.drafting_plan(['draft-issue'])
        ledger = Ledger(case.root, plan['logical_run'], plan['pr']['url'])
        self.addCleanup(ledger.close)
        claimed = case.claim(plan, ledger, 'draft-issue')
        assignment = read_artifact(case.root, drafting_fixture.app._claim(ledger, claimed['claim'])['assignment'])
        task = case.task(plan, 'draft-issue')
        inputs = {'plan': 'artifacts/' + drafting_fixture.app.digest(plan) + '.json',
                  'task': task['id'], 'turns': plan['turns']}
        call = {'plan': inputs['plan'], 'claim': claimed['claim'], 'mode': 'initial', 'agent': '',
                'definition': claimed['definition'], 'prompt': claimed['prompt'],
                'task_input': copy.deepcopy(claimed['task_input']), 'round': 0, 'publication': '',
                'turns': plan['turns']}
        self.assertIn('drafting', assignment)
        self.assertEqual(native_controls._associate_call(plan, task, assignment, call, inputs), 'legacy')
        for injury in ('missing', 'changed'):
            bad = copy.deepcopy(call)
            if injury == 'missing': bad['task_input'].pop('drafting')
            else: bad['task_input']['drafting']['foreign'] = True
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                native_controls._associate_call(plan, task, assignment, bad, inputs)
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0], 0)
        self.assertEqual(case.github.calls['write'], 0)

    def test_shared_prompt_defaults_and_absolute_preclaim_hold(self):
        _, app, controls, initial, core, plan, result, ledger = self.compiled([{'reasoning_effort': 'low'}])
        task = next(t for t in plan['tasks'] if t['kind'] == 'review')
        assignment, _, _ = self.delivery(app, core, plan, result, ledger, task)
        for text in ('', 'Original prompt', 'Exact café\n\nTrailing\n'):
            altered = copy.deepcopy(assignment); altered['task']['assignment'] = text
            expected = text + '\nReturn the exact structured report contract and checklist.'
            self.assertEqual(initial.original_prompt(altered['task']), expected)
            self.assertEqual(initial.render(altered, turns=plan['turns'])['prompt'], expected)
        class Forbidden:
            def __getattr__(self, name):
                raise AssertionError('effect before HOLD: ' + name)
        with patch.object(app, '_snapshot', side_effect=AssertionError('snapshot before HOLD')):
            for member in plan['tasks']:
                with self.subTest(task=member['id']), self.assertRaisesRegex(ValueError, 'controlled execution remains HOLD'):
                    app.prepare_claim(self.repo, Forbidden(), Forbidden(), plan, {'task': member['id']})
            removed = copy.deepcopy(task); removed.pop('agent'); removed.pop('native_control')
            changed = copy.deepcopy(plan); changed['tasks'] = [removed]
            with self.assertRaisesRegex(ValueError, 'controlled execution remains HOLD'):
                app.prepare_claim(self.repo, Forbidden(), Forbidden(), changed, {'task': removed['id']})
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 0)
