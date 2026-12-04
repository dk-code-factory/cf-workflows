"""Delivered helper declaration; engine scheduling/admission is tested upstream."""
from pathlib import Path
import unittest

import yaml


WORKFLOWS = Path(__file__).resolve().parents[1] / 'cf_workflows/workflows/dk-pr-fix/workflows'


class HelperRevalidation(unittest.TestCase):
    def test_only_completed_preparation_validators_have_the_explicit_promise(self):
        helper = yaml.safe_load((WORKFLOWS / 'helper.yml').read_text())
        [step] = helper['jobs']['action']['steps']
        self.assertEqual(step['revalidation'], {'version': 1, 'input-field': 'operation',
                                               'values': ['snapshot_request', 'prepare']})
        self.assertEqual(step['input-schema'], {'type': 'object', 'properties': {
            'operation': {'type': 'string'}, 'payload': {'type': 'object'}},
            'required': ['operation', 'payload'], 'additionalProperties': False})
        self.assertEqual(step['input'], {'operation': '${{ inputs.operation }}',
                                         'payload': '${{ inputs.payload }}'})
        self.assertEqual(step['protocol'], 'action-v1')
        self.assertEqual(step['effect'], 'external_mutation')
        declarations = []
        for path in sorted(WORKFLOWS.glob('*.yml')):
            document = yaml.safe_load(path.read_text())
            for name, job in document.get('jobs', {}).items():
                for candidate in job.get('steps', []):
                    if 'revalidation' in candidate:
                        declarations.append((path.name, name, candidate['id']))
        self.assertEqual(declarations, [('helper.yml', 'action', 'action')])

    def test_existing_helper_callers_keep_their_operation_and_payload_shapes(self):
        operations = set()
        for path in sorted(WORKFLOWS.glob('*.yml')):
            document = yaml.safe_load(path.read_text())
            for name, job in document.get('jobs', {}).items():
                if job.get('uses') != 'workflows/helper.yml':
                    continue
                with self.subTest(workflow=path.name, job=name):
                    inputs = job['with']
                    self.assertEqual(set(inputs), {'operation', 'payload'})
                    self.assertIsInstance(inputs['operation'], str)
                    self.assertIsInstance(inputs['payload'], dict)
                    operations.add(inputs['operation'])
        # Nonselected application operations remain callers of the same helper.
        self.assertTrue({'snapshot_request', 'prepare', 'claim', 'task_status',
                         'coverage', 'completion'} <= operations)
        self.assertTrue(any(value.startswith('publication_') for value in operations))


if __name__ == '__main__':
    unittest.main()
