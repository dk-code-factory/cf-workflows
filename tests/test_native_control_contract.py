"""Controlled contracts bind source facts only; no inspector or execution grant."""
import copy
import hashlib
import importlib
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix
from test_native_control_delivery import DeliveryFixture


class ContractFixture(DeliveryFixture):
    def contract(self, controls):
        return importlib.import_module(controls.__package__ + '.native_control_contract')


class SourceContract(ContractFixture):
    def test_genuine_staged_call_has_closed_source_contract_without_authority(self):
        staged, app, controls, _, core, plan, result, ledger = self.compiled([
            {}, {'model': 'requested'}, {'reasoning_effort': 'low'},
            {'model': 'another', 'reasoning_effort': 'medium'}])
        self.assertIsNotNone(staged['manifest']['controlled_contract'])
        module = self.contract(controls)
        for task in [t for t in plan['tasks'] if t['kind'] == 'review']:
            assignment, inputs, call = self.delivery(app, core, plan, result, ledger, task)
            projection = controls.project_call(plan, task, assignment, call, original_inputs=inputs)
            parsed = module.parse(Path(staged['root']), task, projection)
            self.assertEqual(parsed['kind'], 'cf-native-controlled-source-v1')
            self.assertEqual(parsed['execution_authority'], 'none')
            self.assertEqual(parsed['requested_model'], task['agent'].get('model'))
            self.assertEqual(parsed['task'], task['id'])
            self.assertEqual(parsed['manifest'], staged['manifest']['key'])
            self.assertEqual(parsed['component'], projection['prospective_component'])
        checker = Path(__file__).resolve().parents[1] / 'scripts/check_controlled_component_contract.py'
        checked = subprocess.run([sys.executable, '-B', str(checker), '--root', staged['root']],
                                 capture_output=True, text=True, timeout=10)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 0)
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0], 0)


class ContractRefusals(ContractFixture):
    def test_rehashed_contract_injuries_and_wrong_task_projection_refuse(self):
        staged, app, controls, _, core, plan, result, ledger = self.compiled([
            {'model': 'requested', 'reasoning_effort': 'low'}])
        task = next(t for t in plan['tasks'] if t['kind'] == 'review')
        assignment, inputs, call = self.delivery(app, core, plan, result, ledger, task)
        projection = controls.project_call(plan, task, assignment, call, original_inputs=inputs)
        root = Path(staged['root']); module = self.contract(controls)
        self.assertIsNotNone(staged['manifest']['controlled_contract'])
        path = root / staged['manifest']['controlled_contract']['path']
        raw = path.read_bytes(); manifest_raw = (root / 'native-controls.json').read_bytes()
        closure_raw = (root / 'closure.json').read_bytes()
        for injury in ('version', 'kind', 'authority', 'original-native', 'native', 'base', 'definition',
                       'model', 'coordinate', 'inputs', 'output', 'missing', 'extra', 'occurrence', 'prepared', 'cycle'):
            contract = json.loads(raw)
            if injury == 'version': contract['version'] = True
            elif injury == 'kind': contract['kind'] = 'foreign'
            elif injury == 'authority': contract['execution_authority'] = 'execute'
            elif injury == 'original-native': contract['original_native_sha256'] = '0' * 64
            elif injury == 'native': contract['native_sha256'] = '0' * 64
            elif injury == 'base': contract['bindings'][0]['base_sha256'] = '0' * 64
            elif injury == 'definition': contract['bindings'][0]['definition_sha256'] = '0' * 64
            elif injury == 'model': contract['bindings'][0]['model'] = 'foreign'
            elif injury == 'coordinate': contract['bindings'][0]['component']['step'] = True
            elif injury == 'inputs': contract['inputs']['turns']['default'] = 999
            elif injury == 'output': contract['output_contract']['additionalProperties'] = True
            elif injury == 'missing': contract['bindings'] = []
            elif injury == 'extra': contract['bindings'].append(copy.deepcopy(contract['bindings'][0]))
            elif injury == 'occurrence': contract['bindings'][0]['occurrence'] = 'task_' + '0' * 24
            elif injury == 'prepared': contract['prepared_digest'] = '0' * 64
            else: contract['manifest'] = staged['manifest']['key']
            contract['anchor'] = admission.digest({k: v for k, v in contract.items() if k != 'anchor'})
            path.write_bytes(admission.canonical(contract))
            manifest = json.loads(manifest_raw)
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            manifest['controlled_contract']['sha256'] = actual
            manifest['assets'][path.relative_to(root).as_posix()]['sha256'] = actual
            manifest['key'] = admission.digest({k: v for k, v in manifest.items() if k != 'key'})
            (root / 'native-controls.json').write_bytes(admission.canonical(manifest))
            dk_pr_fix.write_closure(root)
            try:
                with self.subTest(injury=injury), self.assertRaises(ValueError):
                    module.parse(root, task, projection)
            finally:
                path.write_bytes(raw); (root / 'native-controls.json').write_bytes(manifest_raw)
                (root / 'closure.json').write_bytes(closure_raw)
        for injury in ('task', 'binding', 'model', 'component', 'assignment', 'authority', 'prompt', 'call-task'):
            changed_task, changed_projection = copy.deepcopy(task), copy.deepcopy(projection)
            if injury == 'task': changed_task['id'] = 'task_' + '0' * 24
            elif injury == 'binding': changed_projection['binding'] = '0' * 64
            elif injury == 'model': changed_projection['requested_model'] = 'foreign'
            elif injury == 'component': changed_projection['prospective_component']['step'] = True
            elif injury == 'assignment': changed_task['assignment'] += '\nforeign'
            elif injury == 'prompt':
                changed_projection['original_call']['prompt'] = changed_projection['delivery_call']['prompt'] = 'foreign'
            elif injury == 'call-task':
                changed_projection['original_call']['task_input']['task']['options']['foreign'] = True
                changed_projection['delivery_call']['task_input']['task']['options']['foreign'] = True
                changed_projection['original_assignment_sha256'] = admission.digest(changed_projection['original_call']['task_input'])
            else: changed_projection['execution_authority'] = 'execute'
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                module.parse(root, changed_task, changed_projection)
        self.assertNotIn(staged['manifest']['key'].encode(), raw)


    def test_missing_null_v1_and_descriptor_modes_never_fall_back(self):
        staged, app, controls, _, core, plan, result, ledger = self.compiled([{'model': 'requested'}])
        task = next(t for t in plan['tasks'] if t['kind'] == 'review')
        assignment, inputs, call = self.delivery(app, core, plan, result, ledger, task)
        projection = controls.project_call(plan, task, assignment, call, original_inputs=inputs)
        root = Path(staged['root']); module = self.contract(controls)
        descriptor = staged['manifest']['controlled_contract']
        path = root / descriptor['path']
        raw = path.read_bytes(); manifest_raw = (root / 'native-controls.json').read_bytes()
        closure_raw = (root / 'closure.json').read_bytes()
        for injury in ('missing', 'null', 'v1', 'descriptor-version', 'descriptor-path', 'mode', 'symlink'):
            manifest = json.loads(manifest_raw)
            if injury == 'missing': path.unlink()
            elif injury in ('null', 'v1'):
                path.unlink(); manifest['assets'].pop(descriptor['path']); manifest['controlled_contract'] = None
                if injury == 'v1': manifest['schema_version'] = 1
            elif injury == 'descriptor-version': manifest['controlled_contract']['version'] = True
            elif injury == 'descriptor-path': manifest['controlled_contract']['path'] = '../foreign'
            elif injury == 'mode': path.chmod(0o600)
            else:
                path.unlink(); path.symlink_to(self.clean / 'workflows/native.yml')
            if injury not in ('missing', 'mode', 'symlink'):
                manifest['key'] = admission.digest({k: v for k, v in manifest.items() if k != 'key'})
                (root / 'native-controls.json').write_bytes(admission.canonical(manifest))
                dk_pr_fix.write_closure(root)
            try:
                with self.subTest(injury=injury), self.assertRaises(ValueError):
                    module.parse(root, task, projection)
            finally:
                if path.is_symlink(): path.unlink()
                path.write_bytes(raw); path.chmod(0o644)
                (root / 'native-controls.json').write_bytes(manifest_raw); (root / 'closure.json').write_bytes(closure_raw)

    def test_independent_checker_rejects_a_rehashed_model_graph(self):
        staged, app, controls, _, core, plan, result, ledger = self.compiled([{'model': 'requested'}])
        root = Path(staged['root']); manifest = copy.deepcopy(staged['manifest'])
        native_path = root / 'workflows/native.yml'
        native = json.loads(native_path.read_bytes())
        job = manifest['components'][0]['job']
        native['jobs'][job]['steps'][0]['with']['model'] = 'foreign'
        native_path.write_bytes((json.dumps(native, ensure_ascii=False, indent=2) + '\n').encode())
        descriptor = manifest['controlled_contract']; path = root / descriptor['path']
        contract = json.loads(path.read_bytes())
        native_sha = hashlib.sha256(native_path.read_bytes()).hexdigest()
        contract['native_sha256'] = native_sha
        contract['anchor'] = admission.digest({k: v for k, v in contract.items() if k != 'anchor'})
        path.write_bytes(admission.canonical(contract))
        manifest['assets']['workflows/native.yml']['sha256'] = native_sha
        contract_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest['assets'][descriptor['path']]['sha256'] = contract_sha
        descriptor['sha256'] = contract_sha
        manifest['key'] = admission.digest({k: v for k, v in manifest.items() if k != 'key'})
        (root / 'native-controls.json').write_bytes(admission.canonical(manifest))
        dk_pr_fix.write_closure(root)
        checker = Path(__file__).resolve().parents[1] / 'scripts/check_controlled_component_contract.py'
        checked = subprocess.run([sys.executable, '-B', str(checker), '--root', str(root)],
                                 capture_output=True, text=True, timeout=10)
        self.assertEqual(checked.returncode, 1)
        self.assertIn('complete native graph differs', checked.stderr)
        with self.assertRaises(ValueError):
            controls.validate_package(root)
