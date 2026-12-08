"""Reuse association rules over acquired records, without a workflow or ledger.

The original native observation, retained reads and source projection are input
ports here. Their persistence and engine wiring remain integration tests.
"""
import copy
from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import acceptance, admission, semantic
from cf_workflows import selected_semantic_reuse as reuse
from cf_workflows.installed_semantics import SemanticTransport
from tests.test_original_claim_rules import original_pair
from tests.test_selected_semantic_rules import memory_reader, transport_values


def reuse_values():
    port = transport_values()
    original, _, _, _ = original_pair()
    port._selected_structural = original._selected_structural
    port._selected_original_ledger = object()
    port._selected_reuse_capture = None
    port._selected_reuse_inputs = None
    # This minimal resolved preparation is already acquired. Projection and
    # session-plan construction below still use their real production rules.
    port._selected_prepared = {'prepared': {
        'original': {'pr': {'url': 'https://example.test/pull/1'},
                     'original_instructions': 'Review this change.', 'logical_run': 'original',
                     'authorizations': {}},
        'options': {key: {'value': value} for key, value in {
            'tasks': [], 'finalizers': [], 'reviewers': [], 'ci': {}, 'merge_method': 'squash',
            'accounts': {}, 'settings': {}, 'turns': 8, 'requirements': [], 'prohibitions': []}.items()},
        'tasks': [], 'stages': [], 'skills': {}, 'adapters': {}, 'prompts': [], 'preferences': [],
        'effective_permissions': {}, 'limits': {}}}
    stem, proposal, key = reuse._location(port)
    port._selected_record = {'key': key}
    units = acceptance.units(port._selected_structural)
    rows = [{'unit': unit['key'], 'seq': index + 1, 'requires': '[]', 'answers': '[]',
             'result_ref': 'original-result', 'session_id': 'original-session',
             'evidence_id': 'original-evidence', 'request_id': 'original-request'}
            for index, unit in enumerate(units)]
    split = {'units': copy.deepcopy(units), 'subjects': [], 'invalidated': {},
             'reused': [{**copy.deepcopy(unit), 'record': {name: row[name] for name in
                        ('result_ref', 'session_id', 'evidence_id', 'request_id')}}
                        for unit, row in zip(units, rows)]}
    seed = {'version': 3, 'kind': 'cf-selected-original-ledger-inputs-v3', 'key': '1' * 64,
            'raw_request': copy.deepcopy(port.context['request']),
            'source_proposal': {'revision': None, 'key': key, 'proposal': copy.deepcopy(proposal),
                                'prepared_digest': '2' * 64},
            'planning': {'key': '3' * 64, 'ledger': '/unit/ledger.sqlite', 'proposal': copy.deepcopy(proposal),
                         'split': {'units': copy.deepcopy(units), 'subjects': copy.deepcopy(units), 'reused': []}},
            'original_outcome': {'clarifications': []},
            'semantic': {'committed': {'acceptances': rows, 'assessments': []}},
            'projection': {'identity': '4' * 64, 'root': '/unit/selected'}}
    receipt = {'version': 1, 'kind': 'selected-original-reuse-plan-v1',
               'scope': copy.deepcopy(port.context['scope']), 'raw_request': copy.deepcopy(port.context['request']),
               'proposal_key': key, 'proposal': proposal, 'prepared_digest': '2' * 64,
               'ledger': '/unit/ledger.sqlite', 'prior_u0_key': '1' * 64, 'prior_planning_key': '3' * 64,
               'split': split, 'committed': copy.deepcopy(seed['semantic']['committed']),
               'original_return': 'not_attested'}
    receipt['key'] = admission.digest(receipt)
    return port, stem, seed, receipt


class OriginalReuseRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('reuse unit rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        clock = patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=1_000_000_000)
        clock.start(); self.addCleanup(clock.stop)
        self.port, self.stem, self.seed, self.receipt = reuse_values()

    def ports(self, *, receipt=None, seed_reader=None):
        stack = ExitStack()
        value = self.receipt if receipt is None else receipt
        records = {self.stem + '.json': value, self.stem + '.reserved': {'key': value['key']}}
        stack.enter_context(patch.object(reuse.os.path, 'lexists', return_value=True))
        stack.enter_context(patch.object(reuse.state, 'read', side_effect=memory_reader(self.port, records)))
        stack.enter_context(patch.object(reuse.original, 'observe', side_effect=seed_reader or
            (lambda transport: SimpleNamespace(document=lambda: copy.deepcopy(self.seed)))))
        # This is the original Ledger's acquired eligibility read. Its real
        # selected-row and current-file consistency checks remain integrations.
        stack.enter_context(patch.object(reuse, '_eligibility'))
        stack.enter_context(patch.object(reuse.SelectedSemanticTransport, '_selected_specialization',
                                         return_value=copy.deepcopy(self.seed['projection'])))
        return stack

    def changed_receipt_refuses(self, mutate):
        with self.ports():
            proof = reuse.observe(self.port).document()
        self.assertEqual(proof['planning'], self.receipt)
        changed = copy.deepcopy(self.receipt)
        mutate(changed)
        changed['key'] = admission.digest({key: value for key, value in changed.items() if key != 'key'})
        with self.ports(receipt=changed):
            # The real reader accepts the new hash and matching reservation;
            # the independent-original equality rule must still reject it.
            self.assertEqual(reuse._read(self.port, self.stem), changed)
            with self.assertRaisesRegex(reuse.BindingError, 'independent original'):
                reuse.observe(self.port)

    def test_rehashed_invalidated_cannot_replace_original_split(self):
        self.changed_receipt_refuses(lambda value: value['split']['invalidated'].update({'prompt:local': ['content']}))

    def test_rehashed_native_reference_cannot_replace_original_result(self):
        self.changed_receipt_refuses(lambda value: value['split']['reused'][0]['record'].update(result_ref='foreign'))

    def test_rehashed_subjects_cannot_invent_a_new_validator(self):
        self.changed_receipt_refuses(lambda value: value['split']['subjects'].append(value['split']['units'][0]))

    def test_rehashed_seed_keys_do_not_supply_original_evidence(self):
        self.changed_receipt_refuses(lambda value: value.update(prior_u0_key='f' * 64, prior_planning_key='e' * 64))

    def test_changed_original_request_clears_previous_reuse_seal(self):
        with self.ports():
            self.port.original_reused_inputs()
            self.assertIsNotNone(self.port._selected_reuse_inputs)
            # Read the saved record at the new location too: failure must come
            # from original-request binding rather than a missing-file shortcut.
            self.port.context['request']['instructions'] = 'Changed request.'
            stem, _, _ = reuse._location(self.port)
            records = {stem + '.json': self.receipt, stem + '.reserved': {'key': self.receipt['key']}}
            with patch.object(reuse.state, 'read', side_effect=memory_reader(self.port, records)):
                with self.assertRaisesRegex(reuse.BindingError, 'same complete unrevised'):
                    self.port.original_reused_inputs()
            self.assertIsNone(self.port._selected_reuse_inputs)

    def test_changed_current_validator_policy_refuses_original_result(self):
        port, _, slot, receipt = original_pair()
        task = semantic.assignment(port._selected_structural, 'request-1', [],
                                   acceptance.plan(port._selected_structural, None))
        self.assertEqual(SemanticTransport._validator_result(port, task, slot['session'],
            receipt['pure_report'], {'run_id': 'original-run'})['observation']['operations'], None)
        port.engine.session_result.return_value['policy']['grant']['native_tools'] = ['Read']
        with self.assertRaises(admission.AdmissionError):
            SemanticTransport._validator_result(port, task, slot['session'], receipt['pure_report'],
                                               {'run_id': 'original-run'})

    def test_original_unselected_admission_has_no_reuse_effects(self):
        structural = copy.deepcopy(self.port._selected_structural)
        structural['preflight'] = 'admitted'
        port = Mock(spec=['capabilities'])
        reader = Mock(return_value=structural)
        with patch.object(acceptance, 'plan', side_effect=AssertionError('unexpected reuse planning')), \
                patch.object(reuse, '_capture_reused_split', side_effect=AssertionError('unexpected reuse capture')):
            result = semantic.admit(request={}, configuration=None, invocation=None, deployment={},
                roles={}, roots={}, transport=port, ledger=object(), structural_admission=reader)
        self.assertIs(result, structural)
        reader.assert_called_once()
        self.assertEqual(port.mock_calls, [])

    def test_missing_carrier_has_no_capture_or_retained_reads(self):
        self.port._caller_deadline = None
        with patch.object(reuse, '_location', side_effect=AssertionError('unexpected retained location')):
            reuse._capture_reused_split(self.port, object(), {}, {}, 'request', {})
        self.assertIsNone(self.port._selected_reuse_capture)

    def invalid_carrier_refuses(self, mutate):
        with self.ports():
            self.assertEqual(reuse._expected(self.port, 2_000_000_000)[1], self.receipt)
        mutate(self.port._caller_deadline)
        with patch.object(reuse, '_location', side_effect=AssertionError('unexpected retained location')):
            with self.assertRaises(admission.AdmissionError):
                reuse._capture_reused_split(self.port, object(), {}, {}, 'request', {})
        self.assertIsNone(self.port._selected_reuse_capture)

    def test_expired_original_carrier_refuses_before_publication(self):
        self.invalid_carrier_refuses(lambda value: value.update(end_ns=1))

    def test_foreign_original_carrier_refuses_before_publication(self):
        self.invalid_carrier_refuses(lambda value: value['scope'].update(request_id='foreign'))

    def test_changed_carrier_during_native_read_refuses_without_renewal(self):
        with self.ports():
            self.assertEqual(reuse._expected(self.port, 2_000_000_000)[1], self.receipt)
        def changed(transport):
            transport._caller_deadline['end_ns'] += 1
            return SimpleNamespace(document=lambda: copy.deepcopy(self.seed))
        with self.ports(seed_reader=changed):
            with self.assertRaisesRegex(reuse.BindingError, 'caller end changed'):
                reuse._expected(self.port, 2_000_000_000)
        self.assertEqual(self.port._caller_deadline['end_ns'], 2_000_000_001)

    def test_complete_proof_limit_counts_full_original_evidence(self):
        with self.ports():
            proof = reuse.observe(self.port)
        self.assertLess(len(proof.content), 1 << 20)
        self.seed['padding'] = 'x' * ((1 << 20) - len(proof.content) + 1)
        # Padding changes no planning field, so only the complete-proof limit
        # can reject this acquired evidence. The old integration failed sooner
        # on equality and never actually demonstrated the size guard.
        with self.ports():
            with self.assertRaisesRegex(reuse.BindingError, 'complete original reused proof exceeds fixed bound'):
                reuse.observe(self.port)

    def test_no_public_constructor_or_handwritten_accepted_seed(self):
        with self.assertRaisesRegex(reuse.BindingError, 'canonical original fast path'):
            reuse.SelectedReuseInputs({'accepted': True})
        with patch.object(reuse.os.path, 'lexists', return_value=False), \
                patch.object(reuse.original, 'observe', side_effect=AssertionError('unexpected native read')):
            with self.assertRaisesRegex(reuse.BindingError, 'planning receipt is missing'):
                reuse.observe(self.port)

    def test_reuse_receipt_has_closed_schema_and_matching_reservation(self):
        with self.ports():
            self.assertEqual(reuse._read(self.port, self.stem), self.receipt)
        for field, value in (('version', True), ('kind', 'foreign'), ('original_return', 'acknowledged'),
                             ('key', 'f' * 64), ('extra', True)):
            with self.subTest(field=field):
                changed = {**self.receipt, field: value}
                with self.ports(receipt=changed):
                    with self.assertRaises((reuse.BindingError, admission.AdmissionError)):
                        reuse._read(self.port, self.stem)
        with self.ports(), patch.object(reuse.state, 'read', side_effect=[self.receipt, {'key': 'foreign'}]):
            with self.assertRaisesRegex(reuse.BindingError, 'planning identity differs'):
                reuse._read(self.port, self.stem)
