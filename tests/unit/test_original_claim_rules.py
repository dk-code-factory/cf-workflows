"""Original selected-claim rules with literal records and explicit read ports.

Canonical compilation, sealed provenance and reentry through actual retained
files remain integration checks. These tests never manufacture their fixtures
by accepting a workflow.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import acceptance, admission, semantic, skills, validator_binding
from cf_workflows import selected_claim_inputs as selected
from cf_workflows.installed_semantics import SemanticTransport
from cf_workflows.installed_selected_semantics import selected_binding
from cf_workflows.validator_binding import BindingError
from tests.test_claude_input_rules import CONFIG, DEFINITION_SHA, binding_values, prepared_value
from tests.test_installed_semantic_rules import plan_report, result_value
from tests.test_semantic_rules import admitted_value


class ReadBoundaryReached(BaseException):
    """The unchanged outcome passed comparison and reached retained restoration."""


def original_pair():
    structural = admitted_value()
    structural['admission']['capability_digest'] = 'c' * 64
    structural['admission_input']['permissions'] = {}
    structural['admission_input']['prohibitions'] = []
    structural['admission_input']['custom']['prompts'] = [{
        'id': 'local', 'source': 'invocation:invocation', 'path': 'invocation.prompts[0]',
        'slot': 'additional', 'target': None, 'text': 'Keep this review focused.', 'resources': []}]
    structural['snapshot'].update(adapters={}, plan={'tasks': [], 'stages': []},
                                  capabilities={'bindings': {'codex': {'provider': admission.CLAUDE_PROVIDER}}})
    structural['snapshot']['resources'].update(roles={})
    raw = b'Explicit admitted repository guidance.'
    structural['snapshot']['resources']['guidance']['files'] = {'AGENTS.md': hashlib.sha256(raw).hexdigest()}
    split = acceptance.plan(structural, None)
    task = semantic.assignment(structural, 'request-1', [], split)
    port = object.__new__(selected.SelectedClaimTransport)
    port.inspect_only = False
    port._selected_structural = structural
    port._selected_record = {'key': 'd' * 64, 'proposal': {'configuration': None, 'invocation': {}}}
    port._selected_original_ledger = None
    port._answered_gates = {}
    port.roots = {}
    port.retained_root = Path('/unit/retained')
    port.engine = Mock(spec=['session_result'])
    port.engine.session_result.return_value = result_value()
    port._selected_readable = Mock(return_value=raw)
    inputs = validator_binding.validate_inputs(task, {}, _reader=port._selected_readable)
    session = {'purpose': 'validation', 'correlation_key': 'original-slot', 'expected_identity': 'a' * 64,
               'intent': {'inputs': inputs}}
    slot = {'session': session, 'attempted': True, 'run_id': 'original-run', 'application_request': 'request-1'}
    receipt = {'proposal_key': 'd' * 64, 'pure_report': plan_report()}
    observed = SemanticTransport._validator_result(port, task, session, receipt['pure_report'], {'run_id': 'original-run'})
    reference, session_id, verdict = semantic.check_session(observed, task, set())
    validator = {'role': task['role'], 'definition_sha256': task['definition_sha256'], 'agent': task['agent'],
                 'session_id': session_id, 'result_ref': reference, 'claim': task['claim']}
    admitted = semantic.outcome(structural, port._selected_record['proposal'], 'request-1', verdict, [], validator, split=split)
    return port, admitted, slot, receipt


class OriginalClaimRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('original claim unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_changed_accepted_summary_refuses_actual_original_result(self):
        port, admitted, slot, receipt = original_pair()
        original = copy.deepcopy(admitted)
        # Keep all semantic checks and expected-outcome construction real.
        # Only immutable-record/index readers and the next restoration boundary
        # are supplied; this field comparison never stages a selected package.
        with patch.object(port, 'check_enclosing_scope'), \
                patch.object(port, '_selected_slots', return_value=[slot]), \
                patch.object(port, '_receipt', return_value=receipt), \
                patch.object(selected.state, 'semantic_record', return_value=receipt), \
                patch.object(port, '_restore_selected', side_effect=ReadBoundaryReached) as restore:
            with self.assertRaises(ReadBoundaryReached):
                selected._original_acceptance_data(port, admitted, {})
            restore.assert_called_once_with(port._selected_record['key'])
            restore.reset_mock()
            admitted['assessment']['summary'] = 'invented accepted summary'
            with self.assertRaisesRegex(BindingError, 'actual original semantic outcome'):
                selected._original_acceptance_data(port, admitted, {})
            restore.assert_not_called()
        self.assertNotEqual(admitted, original)

    def test_sibling_and_independent_verifier_are_exact_original_session_projection(self):
        record = prepared_value()
        record['runtime']['providers'] = {'task': admission.CODEX_PROVIDER}
        record['profiles']['task'] = {admission.CODEX_SKILL_PROFILE}
        expected = skills.prepared_session_plan(record)
        admitted = {'structural': 'accepted', 'snapshot': {'plan': {
            'tasks': record['tasks'], 'stages': record['stages']}, 'resources': {'skills': record['skills']}}}
        sessions = skills.session_plan(admitted)
        self.assertEqual(sessions, expected)
        self.assertEqual(len([row for row in sessions['occurrences'] if row['skills']]), 1)
        self.assertTrue(any(not row['skills'] for row in sessions['occurrences']))
        self.assertEqual(sessions['verification']['skills'], [])
        self.assertEqual(sessions['verification']['sources'], sessions['with_skills'])

    def test_claude_profile_is_held_by_original_codex_component(self):
        report, target, record = binding_values()
        report['selected_runtime'] = 'codex-app-server@0.172.0'
        self.assertEqual(selected_binding(report, target=target, config=CONFIG, selected_role='task',
            _definition_sha256=DEFINITION_SHA), report)
        with self.assertRaisesRegex(BindingError, 'runtime or definition'):
            selected_binding(report, target=target, config=CONFIG, selected_role='task',
                             _definition_sha256=DEFINITION_SHA, _prepared=record)

    def test_unsealed_constructor_never_accepts_a_handwritten_outcome(self):
        with self.assertRaisesRegex(BindingError, 'require original semantic proof'):
            selected.SelectedClaimInputs({'preflight': 'admitted', 'semantic': 'accepted'})

    def test_sealed_documents_are_detached_from_inputs_and_each_other(self):
        # This is a serialization contract only. A private seal value is used
        # solely to test the constructor; no workflow acceptance is inferred.
        value = {'scope': {'request_id': 'original'}, 'semantic': {'verdict': 'accepted'}}
        proof = selected.SelectedClaimInputs(value, _seal=selected._VALIDATED)
        saved = copy.deepcopy(value)
        value['scope']['request_id'] = 'changed-after-construction'
        first = proof.document()
        first['scope']['request_id'] = 'changed-after-reading'
        self.assertEqual(proof.document(), saved)
        self.assertEqual(proof.content, admission.canonical(saved))
