"""Finite shipped-case selection uses literal descriptor and fixture values."""
import copy
import unittest
from unittest.mock import patch

from tests.test_shipped_components_runtime import select_case


class CaseSelection(unittest.TestCase):
    def test_selection_joins_the_exact_case_and_public_binding(self):
        descriptor = {'skills': [{'name': 'read', 'workflow': 'workflows/read.yml'},
                                 {'name': 'write', 'workflow': 'workflows/write.yml'}]}
        fixtures = {'cases': [{'name': 'first', 'skill': 'read'}, {'name': 'second', 'skill': 'write'}]}
        before = copy.deepcopy((descriptor, fixtures))
        with patch('pathlib.Path.read_text', side_effect=AssertionError('unexpected file read')):
            for index, name in enumerate(('first', 'second')):
                binding, case = select_case(descriptor, fixtures, name)
                self.assertIs(binding, descriptor['skills'][index])
                self.assertIs(case, fixtures['cases'][index])
        self.assertEqual((descriptor, fixtures), before)

    def test_absent_or_ambiguous_cases_and_bindings_refuse(self):
        binding = {'name': 'read', 'workflow': 'workflows/read.yml'}
        case = {'name': 'first', 'skill': 'read'}
        for cases, skills, message in (([], [binding], 'exactly one shipped case'),
                ([case, case], [binding], 'exactly one shipped case'),
                ([case], [], 'exactly one public binding'),
                ([case], [binding, binding], 'exactly one public binding'),
                ([case], [{'name': 'write'}], 'exactly one public binding')):
            with self.subTest(cases=cases, skills=skills), self.assertRaisesRegex(ValueError, message):
                select_case({'skills': skills}, {'cases': cases}, 'first')
