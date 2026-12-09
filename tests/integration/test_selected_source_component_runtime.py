"""Tests that require the real agent-workflow engine."""
from test_selected_source_component import *
import copy
import importlib
import os
from pathlib import Path
import shutil
from unittest.mock import patch
from cf_workflows import selected_control_component
from test_admission import Fixture
from test_selected_configured_component_runtime import SelectedConfigured
from test_dk_pr_fix_runtime import git
import test_selected_source_component as _offline

class SelectedSourceConfigured(Fixture):
    prepared = SelectedConfigured.prepared
    helpers = SelectedConfigured.helpers
    delivery = SelectedConfigured.delivery
    inspect = SelectedConfigured.inspect
    fixture = SelectedConfigured.fixture

    def setUp(self):
        selected = os.environ.get('CF_PLAN_ENGINE')
        if not selected: self.skipTest('requires the explicit configured-control component probe')
        super().setUp()
        from cf_workflows import dk_pr_fix
        self.probe = Path(selected)
        self.install = self.base / 'installed source'
        shutil.copytree(dk_pr_fix.INSTALL, self.install)
        self.home = self.base / 'state home'
        for args in (('config', 'user.email', 'fixture@example.invalid'), ('config', 'user.name', 'Fixture'),
                     ('config', 'commit.gpgsign', 'false'), ('add', '.'), ('commit', '-q', '-m', 'Guidance')):
            git(self.repo, *args)

    def test_exact_original_selected_projection_and_strict_codex_evidence(self):
        self.check_selected('codex-app-server', None)

    def test_exact_original_child_projection_and_strict_claude_evidence(self):
        self.check_selected('claude-sdk', [{'name': 'review', 'prompt': 'Inspect rules.',
            'description': 'Inspect rules', 'resources': ['refs/rules.md']}])

    def check_selected(self, provider, children):
        prepared, root, app, source_controls, core, plan, result, ledger, selected_inputs, request = self.fixture(
            provider=provider, children=children)
        output = self.base / 'controlled-selected'
        selected_control_component.stage(prepared, output)
        reader = importlib.import_module(source_controls.__package__ + '.selected_source')
        runtime = importlib.import_module(source_controls.__package__ + '.selected_runtime')
        contract, selected = reader.validate(source_controls._files(output))
        task = next(task for task in plan['tasks'] if 'supplied_skill' in task)
        assignment, inputs, call = self.delivery(app, core, plan, result, ledger, task)
        original = copy.deepcopy((plan, task, assignment, call, inputs))
        projection = runtime.project(contract, selected, plan, task, assignment, call, inputs)
        self.assertEqual((plan, task, assignment, call, inputs), original)
        self.assertEqual(projection['original_call'], call)
        self.assertEqual({key: value for key,value in projection['delivery_call'].items() if key in call}, call)
        # The original request owns skill sources. Only its component query is
        # projected; no query path or caller JSON supplies captured source.
        query = {**projection['component'], 'Classification': 'nonsecret', 'Inputs': projection['delivery_call']}
        actual = self.inspect(request, query, selected=True)['controls']
        native = reader.rc.strict_json((root / 'workflows/native.yml').read_bytes())
        definition = (root / projection['definition_path']).read_bytes()
        runtime.controls(actual, definition, native['schemas']['task-report'], projection['delivery_call'], projection, {})
        for injury in ('profile', 'binding-ref', 'resources', 'children', 'arguments', 'continuation', 'scoped', 'extra'):
            changed = copy.deepcopy(actual)
            skill = changed['selected_skill']
            if injury == 'profile': skill['profile'] = 'foreign'
            elif injury == 'binding-ref': skill['binding_ref'] = ''
            elif injury == 'resources': skill['resources'] = []
            elif injury == 'children': skill['children_digest'] = '0' * 64
            elif injury == 'arguments': skill['arguments_digest'] = '0' * 64
            elif injury == 'continuation': skill['continuation_requires_evidence'] = not skill['continuation_requires_evidence']
            elif injury == 'scoped': changed['scoped']['skill_status'] = 'none'
            else: skill['source_path'] = '/foreign'
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                runtime.controls(changed, definition, native['schemas']['task-report'], projection['delivery_call'], projection, {})
        self.check_scripted_owner_fence(output, runtime, actual, plan, task, assignment, call, inputs)
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 0)
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0], 0)

    def check_scripted_owner_fence(self, output, runtime, actual, plan, task, assignment, call, inputs):
        # This checks the consumer fence against scripted wire records. The
        # actual configured controls above are genuine; this does not claim an
        # authenticated helper service, native invocation or recovery proof.
        from test_retained_source import RetainedReader
        from test_controlled_runtime import ControlledReader
        self.module, self.rc, self.source = runtime, runtime.rc, output
        self.actions = self.base / 'actions'; self.actions.mkdir()
        for relative in ('helpers', 'agents', 'native.yml'):
            source = output / 'workflows' / relative
            if source.is_dir(): shutil.copytree(source, self.actions / relative)
            else: shutil.copyfile(source, self.actions / relative)
        for path in self.actions.rglob('*'):
            if path.is_file(): path.chmod(0o555 if path.stat().st_mode & 0o111 else 0o444)
        retained, proof, mounted = RetainedReader.proof(self)
        with self.assertRaises(ValueError):
            retained._decode(proof, proof['current_run'], ControlledReader.port(self), mounted)
        for injury in ('none', 'no-deadline', 'expired', 'owner', 'mount'):
            port = ControlledReader.port(self, carried=injury != 'no-deadline')
            if injury == 'expired': port._caller_end_ns = 1
            calls = []
            def rpc(descriptor, query, end):
                calls.append((copy.deepcopy(query), end))
                if query['operation'] == 'get_current_source_closure_v1': return copy.deepcopy(proof)
                if query['operation'] == 'inspect_selected_component_controls_v1':
                    component = query['component']
                    return {'version': 1, 'kind': runtime._DOMAIN, 'execution_authority': 'none',
                        'task_payload': 'not_validated', 'current_run': copy.deepcopy(proof['current_run']),
                        'coordinate': component['workflow'] + '/jobs/' + component['job'] + '/steps/1',
                        'component_file_sha256': runtime.hashlib.sha256((output / 'workflows/native.yml').read_bytes()).hexdigest(),
                        'inputs_digest': self.rc._digest(runtime._DOMAIN.encode() + b'\0', self.rc.go_json(component['inputs'])),
                        'controls': copy.deepcopy(actual)}
                current = copy.deepcopy(proof['current_run'])
                if len(calls) == 4:
                    if injury == 'owner': current['runtime_owner']['generation'] += 1
                    elif injury == 'mount': (self.actions / 'native.yml').chmod(0o644)
                return current
            try:
                with self.subTest(fence=injury), patch.object(self.rc, '_rpc', side_effect=rpc):
                    if injury == 'none':
                        value = runtime.inspect_retained(port, plan, task, assignment, call, original_inputs=inputs,
                                                         _actions_root=self.actions)
                        self.assertIs(type(value), runtime.SelectedInitialEvidence)
                        self.assertEqual(len({end for query,end in calls}), 1)
                        self.assertEqual([q['operation'] for q,end in calls], ['get_current_run',
                            'get_current_source_closure_v1', 'inspect_selected_component_controls_v1', 'get_current_run'])
                    else:
                        with self.assertRaises(ValueError):
                            runtime.inspect_retained(port, plan, task, assignment, call, original_inputs=inputs,
                                                     _actions_root=self.actions)
                        if injury in ('no-deadline', 'expired'): self.assertEqual(calls, [])
            finally: (self.actions / 'native.yml').chmod(0o444)
