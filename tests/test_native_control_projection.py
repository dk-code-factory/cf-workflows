"""Internal staged controls only; no semantic acceptance or native eligibility."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers')]
from prfix import prepare


class NativeControlProjection(unittest.TestCase):
    def test_original_selection_preserves_closed_agent_and_identity_inputs(self):
        # This targets the actual original parser, not an absent new stage API.
        call = {'task': 'review', 'instructions': 'Check the original scope',
                'required': False, 'options': {},
                'agent': {'model': 'requested-model', 'reasoning_effort': 'low'}}
        self.assertEqual(prepare._selection(call), call)
        for agent in ({}, {'model': 'requested-model'}, {'reasoning_effort': 'high'}):
            selected = {'task': 'review', 'agent': agent}
            self.assertEqual(prepare._selection(selected), selected)
        self.assertEqual(prepare._selection('review'), {'task': 'review'})


# These are new-contract tests, separately attributed from the OLD parser proof.
import copy
import os
import hashlib
import importlib.util
import json
from unittest.mock import patch
from cf_workflows import admission, derived_package, dk_pr_fix, skills
from test_dk_pr_fix import PreflightFixture


class ProjectionSource(PreflightFixture):
    def record(self, agents):
        result = admission.prepare(request=self.request, configuration=None,
            invocation={'options': {'tasks': [{'stage': 'reviews'}], 'finalizers': [],
                'reviewers': ['review' if a is None else {'task': 'review', 'agent': a} for a in agents]}},
            deployment=self.deployment, roles=dk_pr_fix.role_catalog(self.clean),
            roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.clean})
        self.assertEqual(result['preflight'], 'prepared', result)
        return result

    def stage(self, agents):
        prepared = self.record(agents)
        result = derived_package.stage_native_controls(prepared, self.clean, self.home)
        return prepared, result

    def helpers(self, root):
        name = 'projection_' + hashlib.sha256(str(root).encode()).hexdigest()[:16]
        directory = Path(root) / 'workflows/helpers/prfix'
        spec = importlib.util.spec_from_file_location(name, directory / '__init__.py',
                                                     submodule_search_locations=[str(directory)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        self.addCleanup(lambda: [sys.modules.pop(n, None) for n in list(sys.modules)
                                if n == name or n.startswith(name + '.')])
        return (importlib.import_module(name + '.prepare'), importlib.import_module(name + '.app'),
                importlib.import_module(name + '.native_controls'), importlib.import_module(name + '.capture'))

    def project(self, prepared, staged):
        class _ProjectionReached(Exception):
            pass
        compiler, application, consumer, capture = self.helpers(staged['root'])
        projection = dk_pr_fix.prepared_projection(prepared['prepared'])
        request, controls = projection['request_document'], dict(projection['inputs'])
        controls.pop('request')
        # Stop the genuine original compiler at its first remote snapshot call.
        # The partial plan is actual compiler output, not accepted SQL/evidence.
        reached = []
        def stop(root, provider, plan, **kwargs):
            reached.append(copy.deepcopy(plan))
            raise _ProjectionReached()
        state = self.base / 'compiled-state'
        state.mkdir(exist_ok=True)
        with patch.dict(os.environ, CF_WORKFLOWS_STATE=str(state)), patch.object(capture, 'capture', side_effect=stop):
            with self.assertRaises(_ProjectionReached):
                compiler.prepare(self.repo, request, controls, 'f' * 64, object())
        self.assertEqual(len(reached), 1)
        return reached[0], application, consumer

    def test_genuine_staging_compiler_occurrences_and_preclaim_hold(self):
        agents = [{'model': 'requested-a', 'reasoning_effort': 'low'},
                  {'model': 'requested-b', 'reasoning_effort': 'medium'},
                  {'model': 'requested-a', 'reasoning_effort': 'low'}]
        prepared, staged = self.stage(agents)
        self.assertFalse(staged['manifest']['execution_authority'])
        plan, app, consumer = self.project(prepared, staged)
        tasks = [t for t in plan['tasks'] if t['kind'] == 'review']
        automatic = [t for t in plan['tasks'] if t['kind'] != 'review']
        self.assertEqual([t['id'] for t in automatic], ['finding_verification', 'finding_fix'])
        self.assertTrue(all('agent' not in t and 'native_control' not in t for t in automatic))
        expected = skills.prepared_session_plan(prepared['prepared'])['occurrences']
        self.assertEqual([t['id'] for t in tasks], [o['occurrence'] for o in expected])
        self.assertEqual([t['agent'] for t in tasks], agents)
        controls = [t['native_control'] for t in tasks]
        self.assertEqual(controls[0]['binding'], controls[2]['binding'])
        self.assertNotEqual(controls[0]['binding'], controls[1]['binding'])
        self.assertNotEqual(tasks[0]['id'], tasks[2]['id'])
        self.assertEqual(set(plan['definitions']), set(dk_pr_fix.ROLES))
        self.assertEqual([t['definition'] for t in tasks], ['reviewer'] * 3)
        base = (self.clean / dk_pr_fix.ROLES['reviewer']).read_bytes()
        for task, requested in zip(tasks, agents):
            self.assertEqual(task['definition_digest'], hashlib.sha256(base).hexdigest())
            binding = task['native_control']
            actual = (Path(staged['root']) / binding['definition_path']).read_bytes()
            self.assertEqual(actual, base.replace(b'reasoning-effort: "high"\n',
                ('reasoning-effort: ' + json.dumps(requested['reasoning_effort']) + '\n').encode()))
        class Forbidden:
            def __getattr__(self, name):
                raise AssertionError('claim/provider/ledger access before HOLD: ' + name)
        with patch.object(app, '_snapshot', side_effect=AssertionError('snapshot before HOLD')):
            for task in tasks:
                with self.assertRaisesRegex(ValueError, 'controlled execution remains HOLD'):
                    app.prepare_claim(self.repo, Forbidden(), Forbidden(), plan, {'task': task['id']})

    def test_defaults_empty_model_only_and_current_source_refusals(self):
        absent = self.record([None])
        self.assertIsNone(derived_package.stage_native_controls(absent, self.clean, self.home))
        self.assertFalse(self.home.exists())
        prepared, staged = self.stage([{}, {'model': 'requested'}, {'reasoning_effort': 'high'}])
        plan, app, consumer = self.project(prepared, staged)
        tasks = [t for t in plan['tasks'] if t['kind'] == 'review']
        automatic = [t for t in plan['tasks'] if t['kind'] != 'review']
        self.assertEqual([t['id'] for t in automatic], ['finding_verification', 'finding_fix'])
        self.assertTrue(all('agent' not in t and 'native_control' not in t for t in automatic))
        self.assertEqual([t['agent'] for t in tasks], [{}, {'model': 'requested'}, {'reasoning_effort': 'high'}])
        self.assertTrue(all(t['native_control']['selector'] == 'reviewer' for t in tasks))
        saved = copy.deepcopy(tasks[0])
        for injury in ('request', 'base', 'occurrence', 'marker', 'source', 'mode', 'missing', 'symlink'):
            task = copy.deepcopy(saved)
            path = Path(staged['root']) / task['native_control']['definition_path']
            raw, mode = path.read_bytes(), path.stat().st_mode & 0o777
            try:
                if injury == 'request': task['agent'] = {'model': 'different'}
                elif injury == 'base': task['definition_digest'] = '0' * 64
                elif injury == 'occurrence': task['id'] = 'task_' + '0' * 24
                elif injury == 'marker': task['native_control']['binding'] = '0' * 64
                elif injury == 'source': path.write_bytes(raw + b'\n')
                elif injury == 'mode': path.chmod(mode ^ 0o111)
                elif injury == 'missing': path.unlink()
                else:
                    path.unlink(); path.symlink_to(self.clean / dk_pr_fix.ROLES['reviewer'])
                with self.subTest(injury=injury), self.assertRaises(ValueError):
                    consumer.validate_task(task)
            finally:
                if path.is_symlink(): path.unlink()
                path.write_bytes(raw); path.chmod(mode)
        for wrong in ({'model': 'm\x7f'}, {'unknown': 'x'}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                compiler = self.helpers(staged['root'])[0]
                compiler._selection({'task': 'review', 'agent': wrong})

    def test_stage_currentness_receipt_and_closed_associations(self):
        prepared, staged = self.stage([{'reasoning_effort': 'low'}])
        same = derived_package.stage_native_controls(prepared, self.clean, self.home)
        self.assertEqual(same, staged)
        manifest_path = Path(staged['root']) / 'native-controls.json'
        raw = manifest_path.read_bytes()
        for injury in ('unknown', 'duplicate', 'binding', 'asset'):
            bad = json.loads(raw)
            if injury == 'unknown': bad['unknown'] = True
            elif injury == 'duplicate': bad['bindings'].append(copy.deepcopy(bad['bindings'][0]))
            elif injury == 'binding': bad['bindings'][0]['occurrence'] = 'task_' + '0' * 24
            else: bad['assets']['workflows/native.yml']['sha256'] = '0' * 64
            manifest_path.write_bytes(admission.canonical(bad))
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                derived_package.stage_native_controls(prepared, self.clean, self.home)
            manifest_path.write_bytes(raw)
        manifest_path.unlink()
        with self.assertRaises(ValueError):
            derived_package.stage_native_controls(prepared, self.clean, self.home)

    def test_source_failure_precedes_original_state_and_markers_never_dispatch(self):
        prepared, staged = self.stage([{'reasoning_effort': 'low'}])
        compiler, app, consumer, capture = self.helpers(staged['root'])
        projection = dk_pr_fix.prepared_projection(prepared['prepared'])
        controls = dict(projection['inputs']); controls.pop('request')
        role = Path(staged['root']) / dk_pr_fix.ROLES['reviewer']
        raw = role.read_bytes(); role.write_bytes(raw + b'\n')
        try:
            with patch.object(compiler, 'Ledger', side_effect=AssertionError('Ledger before source refusal')), \
                 patch.object(compiler, 'state_directory', side_effect=AssertionError('state before source refusal')), \
                 patch.object(capture, 'capture', side_effect=AssertionError('snapshot before source refusal')):
                with self.assertRaises(ValueError):
                    compiler.prepare(self.repo, projection['request_document'], controls, 'f' * 64, object())
        finally:
            role.write_bytes(raw)
        plan, app, consumer = self.project(prepared, staged)
        task = next(t for t in plan['tasks'] if t['kind'] == 'review')
        original = copy.deepcopy(task)
        for injury in ('missing-agent', 'missing-marker', 'empty-marker', 'assignment', 'requested'):
            bad = copy.deepcopy(original)
            if injury == 'missing-agent': bad.pop('agent')
            elif injury == 'missing-marker': bad.pop('native_control')
            elif injury == 'empty-marker': bad['native_control'] = {}
            elif injury == 'assignment': bad['assignment'] += '\nforeign input'
            else: bad['agent']['reasoning_effort'] = 'high'
            changed = copy.deepcopy(plan)
            changed['tasks'] = [bad if t['id'] == bad['id'] else t for t in changed['tasks']]
            with self.subTest(injury=injury), patch.object(app, '_snapshot', side_effect=AssertionError('dispatch fallback')):
                with self.assertRaises(ValueError):
                    app.prepare_claim(self.repo, object(), object(), changed, {'task': bad['id']})
        with self.assertRaisesRegex(ValueError, 'unsupported effort'):
            derived_package.stage_native_controls(self.record([{'reasoning_effort': 'max'}]), self.clean,
                                                 self.base / 'unsupported-state')
        self.assertFalse((self.base / 'unsupported-state').exists())

    def test_stage_rejects_noncanonical_overlap_without_creating_state(self):
        prepared = self.record([{'reasoning_effort': 'low'}])
        for destination in (self.clean, self.clean / 'inside', self.base,
                            self.base / 'foreign' / '..' / 'clean install'):
            with self.subTest(destination=str(destination)), self.assertRaises(ValueError):
                derived_package.stage_native_controls(prepared, self.clean, destination)
        self.assertFalse((self.clean / 'packages').exists())
        self.assertFalse((self.base / 'foreign').exists())

    def test_nested_adapter_options_do_not_change_original_state_order(self):
        # `options` is original opaque adapter input, not a selection agent.
        controls = {'tasks': [{'task': 'review', 'options': {'agent': {'unrelated': True}}}],
                    'finalizers': []}
        request = {'pr': self.request['pr'], 'instructions': self.request['instructions']}
        class OriginalStateReached(Exception):
            pass
        with patch.object(prepare, 'state_directory', side_effect=OriginalStateReached), \
             patch.object(prepare, 'Ledger', side_effect=AssertionError('state must precede Ledger')):
            with self.assertRaises(OriginalStateReached):
                prepare.prepare(self.repo, request, controls, 'f' * 64, object())

    def test_all_five_admitted_roles_checked_for_empty_and_model_only(self):
        # Actual admission reads a valid foreign independent verifier/other role.
        # There is no forged accepted assessment or edited preparation record.
        foreign = self.base / 'foreign-role-catalog'
        foreign.mkdir()
        for role in ('verifier', 'leaf', 'fixer', 'audience'):
            relative = dk_pr_fix.ROLES[role]
            original = (self.clean / relative).read_bytes()
            different = original.replace(b'name: "', b'name: "foreign-', 1)
            self.assertNotEqual(different, original)
            path = foreign / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(different)
            for index, agent in enumerate(({}, {'model': 'requested'})):
                roles = dk_pr_fix.role_catalog(self.clean)
                roles[role] = {'root': 'foreign', 'path': relative,
                               'sha256': hashlib.sha256(different).hexdigest()}
                prepared = admission.prepare(request=self.request, configuration=None,
                    invocation={'options': {'tasks': [{'stage': 'reviews'}], 'finalizers': [],
                        'reviewers': [{'task': 'review', 'agent': agent}]}},
                    deployment=self.deployment, roles=roles,
                    roots={'repository': self.repo, dk_pr_fix.INSTALL_ROOT: self.clean, 'foreign': foreign})
                self.assertEqual(prepared['preflight'], 'prepared', prepared)
                self.assertEqual(prepared['prepared']['catalog'][role], roles[role])
                self.assertEqual(prepared['prepared']['catalog']['reviewer'], dk_pr_fix.role_catalog(self.clean)['reviewer'])
                destination = self.base / ('denied-' + role + '-' + str(index))
                with self.subTest(agent=agent, role=role):
                    with self.assertRaisesRegex(ValueError, 'native control.*role'):
                        derived_package.stage_native_controls(prepared, self.clean, destination)
                    self.assertFalse(destination.exists())

    def test_mounted_control_package_holds_when_both_task_markers_removed(self):
        prepared, staged = self.stage([{'model': 'requested'}])
        plan, app, consumer = self.project(prepared, staged)
        controlled = next(t for t in plan['tasks'] if t['kind'] == 'review')
        # Actual compiler occurrence remains the same; only both mutable markers
        # are removed. The immutable mounted manifest is still authoritative.
        bad = copy.deepcopy(controlled)
        bad.pop('agent'); bad.pop('native_control')
        changed = copy.deepcopy(plan)
        changed['tasks'] = [bad if t['id'] == bad['id'] else t for t in changed['tasks']]
        class SnapshotReached(Exception):
            pass
        class Forbidden:
            def __getattr__(self, name):
                raise AssertionError('claim/provider/ledger reached: ' + name)
        for task in (bad, next(t for t in plan['tasks'] if t['kind'] != 'review')):
            outcome = None
            with self.subTest(task=task['id']), patch.object(app, '_snapshot', side_effect=SnapshotReached) as snapshot:
                try:
                    app.prepare_claim(self.repo, Forbidden(), Forbidden(), changed, {'task': task['id']})
                except ValueError as error:
                    outcome = str(error)
                except SnapshotReached:
                    outcome = 'snapshot-reached'
                self.assertEqual(snapshot.call_count, 0, 'inspection-only mounted package reached snapshot')
                self.assertIn('controlled execution remains HOLD', outcome)
        # Deleting the manifest must not turn its retained-original coordinates
        # into an ordinary package; current source validation still refuses.
        manifest = Path(staged['root']) / consumer.MANIFEST
        raw = manifest.read_bytes(); manifest.unlink()
        try:
            with patch.object(app, '_snapshot', side_effect=AssertionError('missing manifest dispatched')):
                with self.assertRaises(ValueError):
                    app.prepare_claim(self.repo, Forbidden(), Forbidden(), changed, {'task': bad['id']})
        finally:
            manifest.write_bytes(raw)
