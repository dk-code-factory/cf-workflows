"""Historical result decisions with literal evidence and validated source/storage ports."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import acceptance, admission, retained_selected_result as reader
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport
from cf_workflows.installed_sessions import EngineTransport
from cf_workflows.validator_binding import BindingError
from tests.test_installed_semantic_rules import plan_report, result_value
from tests.test_original_ledger_rules import original_values
from tests.test_selected_semantic_rules import transport_values


def observed_values():
    baseline = transport_values()
    port = object.__new__(SelectedSemanticTransport)
    port.context = baseline.context
    port._caller_deadline = baseline._caller_deadline
    port.retained_root = Path('/unit/state/cf-workflows/installed-sessions') / ('1' * 64)
    port.install = Path('/unit/install')
    port.roots = {'repository': Path('/unit/workspace')}
    port.engine = Mock(spec=['lookup_session', 'session_result'])
    port.engine.lookup_session.return_value = {'found': True, 'retained': {'run_id': 'original-run'}}
    result = result_value('succeeded')
    result['policy']['grant']['profile'] = 'claude-sdk@0.3.332/native-task-read-only-v1'
    port.engine.session_result.return_value = result
    _, _, plan, _, _, _ = original_values()
    session = {'expected_identity': 'a' * 64, 'intent': {'inputs': {'explicit': 'original'}}}
    facts = dict(slot={'session': session, 'run_id': 'original-run'}, task=plan['assignment'],
                 binding={'selected_runtime': 'claude-sdk@0.3.332', 'occurrence': {'runtime_policy': {
                          'profile': 'claude-sdk@0.3.332/native-task-read-only-v1'}}},
                 receipt={'pure_report': plan_report()}, units=plan['split']['units'])
    return port, reader._HistoricalView(facts, _seal=reader._SEAL), result


class UnitRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'pathlib.Path.read_bytes',
                       'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('retained result unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        guard = patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=1_000_000_000)
        self.now = guard.start(); self.addCleanup(guard.stop)


class HistoricalObservationRules(UnitRules):
    def setUp(self):
        super().setUp()
        self.port, self.view, self.result = observed_values()
        guard = patch.object(reader, '_load', return_value=self.view)
        self.source = guard.start(); self.addCleanup(guard.stop)
        self.original_reference = EngineTransport._result_reference(self.view.facts['slot']['session'], self.result)
        self.rows = {'acceptances': [{'seq': 1}], 'assessments': [{'seq': 1}]}
        # Committed-row validation is tested separately below. This storage
        # dependency supplies its validated result for the observed reference.
        guard = patch.object(reader, '_committed_rows', side_effect=lambda transport, task, units, reference, session, end:
                             copy.deepcopy(self.rows) if reference == self.original_reference else None)
        self.committed = guard.start(); self.addCleanup(guard.stop)
        guard = patch('sqlite3.connect', side_effect=AssertionError('observation decision opened storage'))
        guard.start(); self.addCleanup(guard.stop)

    def observe(self):
        return reader.observe(self.port).document()

    def test_valid_original_pair_returns_readonly_committed_history_with_exact_dependency_calls(self):
        result = self.observe()
        self.assertEqual((result['status'], result['reason']), ('committed', 'original-accepted-application'))
        self.assertEqual(result['committed'], self.rows)
        self.assertEqual([call.args for call in self.source.call_args_list], [(self.port, 2_000_000_000)] * 2)
        self.assertEqual(self.committed.call_count, 2)
        expected = (self.port, self.view.facts['task'], self.view.facts['units'], self.original_reference,
                    'worker-1', 2_000_000_000)
        self.assertEqual([call.args for call in self.committed.call_args_list], [expected, expected])
        self.port.engine.lookup_session.assert_called_once_with(session=self.view.facts['slot']['session'])
        self.port.engine.session_result.assert_called_once_with(session=self.view.facts['slot']['session'], run_id='original-run')
        for field, value in (('execution_authority', 'none'), ('claim_authority', 'not_granted'),
                             ('current_reuse_authority', 'not_granted'), ('response_acknowledgement', 'not_attested')):
            self.assertEqual(result[field], value)

    def test_missing_original_session_stays_unknown_without_new_start(self):
        self.port.engine.lookup_session.return_value = {'found': False}
        self.assertEqual(self.observe()['reason'], 'original-session-absent')
        self.port.engine.session_result.assert_not_called()
        self.committed.assert_not_called()

    def test_pending_original_result_stays_unknown_without_new_start(self):
        self.result.update(ready=False)
        self.result['session']['status'] = 'running'
        value = self.observe()
        self.assertEqual(value['reason'], 'original-result-pending')
        self.assertEqual(value['result'], self.result)
        self.committed.assert_not_called()

    def test_foreign_build_lookup_refusal_is_unknown_and_never_bypassed(self):
        self.port.engine.lookup_session.side_effect = BindingError('foreign Build/source capture')
        self.assertEqual(self.observe()['reason'], 'lookup-BindingError')
        self.port.engine.session_result.assert_not_called()
        self.committed.assert_not_called()

    def test_result_source_refusal_is_unknown_and_never_bypassed(self):
        self.port.engine.session_result.side_effect = BindingError('foreign source')
        self.assertEqual(self.observe()['reason'], 'result-BindingError')
        self.committed.assert_not_called()

    def test_mixed_original332_returned334_policy_refuses(self):
        self.result['policy']['grant']['profile'] = 'claude-sdk@0.3.334/native-task-read-only-v1'
        with self.assertRaisesRegex(BindingError, 'original saved pair'):
            self.observe()
        self.committed.assert_not_called()

    def test_actual_returned_attempt_injury_refuses(self):
        self.result['task_attempt_id'] = 'foreign'
        with self.assertRaisesRegex(BindingError, 'attempt identities differ'):
            self.observe()
        self.committed.assert_not_called()

    def test_unknown_extra_result_facts_change_reference_without_invented_acceptance(self):
        self.result['usage'] = None
        self.assertNotEqual(EngineTransport._result_reference(self.view.facts['slot']['session'], self.result),
                            self.original_reference)
        value = self.observe()
        self.assertEqual((value['status'], value['reason']), ('unknown', 'native-result-without-application'))
        self.assertIsNone(value['result']['usage'])
        self.assertIsNone(value['committed'])

    def test_expired_original_end_refuses_before_lookup(self):
        self.port._caller_deadline['end_ns'] = 1
        with self.assertRaisesRegex(admission.AdmissionError, 'elapsed'):
            self.observe()
        self.source.assert_not_called()
        self.port.engine.lookup_session.assert_not_called()

    def test_expiry_during_result_cannot_seal_a_historical_success(self):
        def expired(**kwargs):
            self.port._caller_deadline['end_ns'] = 1
            return self.result
        self.port.engine.session_result.side_effect = expired
        with self.assertRaisesRegex(admission.AdmissionError, 'elapsed'):
            self.observe()
        self.committed.assert_not_called()

    def test_malformed_lookup_and_foreign_run_are_refused(self):
        for found in ({}, {'found': 1}, {'found': True, 'retained': {'run_id': ''}},
                      {'found': True, 'retained': {'run_id': 'foreign'}}):
            with self.subTest(found=found):
                self.port.engine.lookup_session.return_value = found
                with self.assertRaises(BindingError):
                    self.observe()
        self.port.engine.session_result.assert_not_called()

    def test_final_source_revalidation_refuses_changed_facts(self):
        changed = copy.deepcopy(self.view.facts)
        changed['slot']['run_id'] = 'foreign'
        self.source.side_effect = [self.view, reader._HistoricalView(changed, _seal=reader._SEAL)]
        with self.assertRaisesRegex(BindingError, 'facts changed during lookup'):
            self.observe()

    def test_rechecked_committed_rows_cannot_change_before_final_seal(self):
        self.committed.side_effect = [copy.deepcopy(self.rows), {'acceptances': [], 'assessments': []}]
        with self.assertRaisesRegex(BindingError, 'rows changed during lookup'):
            self.observe()


class MemoryDatabase:
    def __init__(self, rows):
        self.rows = rows
        self.in_transaction = False
        self.calls = []
        self.closed = False

    def execute(self, query, parameters=()):
        self.calls.append((query, parameters))
        if query == 'PRAGMA user_version':
            return SimpleNamespace(fetchone=lambda: (acceptance.SCHEMA_VERSION,))
        if query == 'SELECT key,value FROM meta':
            return SimpleNamespace(fetchall=lambda: [('suite', admission.SUITE), ('kind', acceptance.KIND)])
        if query.startswith('SELECT * FROM acceptances'):
            return copy.deepcopy(self.rows['acceptances'])
        if query.startswith('SELECT * FROM assessments'):
            return copy.deepcopy(self.rows['assessments'])
        if query == 'BEGIN': self.in_transaction = True
        elif query == 'ROLLBACK': self.in_transaction = False
        else: raise AssertionError('unexpected storage call: ' + query)

    def set_progress_handler(self, callback, frequency):
        self.progress = (callback, frequency)

    def close(self):
        self.closed = True


class HistoricalCommittedRules(UnitRules):
    def setUp(self):
        super().setUp()
        self.port, self.view, _ = observed_values()
        self.task = self.view.facts['task']
        units = self.view.facts['units']
        self.rows = dict(acceptances=[dict(seq=1, unit=unit['key'], identity=unit['identity'],
            components=acceptance.dumps(unit['components']), requires='[]', answers='[]', session_id='worker-1',
            evidence_id=self.task['evidence_id'], request_id=self.task['request_id'], result_ref='original-result')
            for unit in units], assessments=[dict(seq=1, evidence_id=self.task['evidence_id'],
            result_ref='original-result', units=acceptance.dumps(sorted(unit['key'] for unit in units)), requires='[]')])
        self.database = MemoryDatabase(self.rows)
        self.path = self.port.retained_root.parents[1] / 'configuration.sqlite3'
        guard = patch.object(acceptance, 'locations', return_value={'ledger': self.path})
        guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, **kwargs: path)
        guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(reader, '_private_file', return_value=(1, 2))
        self.private_file = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(reader.sqlite3, 'connect', return_value=self.database)
        self.connect = guard.start(); self.addCleanup(guard.stop)

    def committed(self):
        return reader._committed_rows(self.port, self.task, self.view.facts['units'],
                                      'original-result', 'worker-1', 2_000_000_000)

    def test_exact_rows_and_original_readonly_transaction_queries_accept_without_mutation(self):
        saved = copy.deepcopy(self.rows)
        self.assertEqual(self.committed(), self.rows)
        self.assertEqual(self.rows, saved)
        self.connect.assert_called_once_with(self.path.as_uri() + '?mode=ro', uri=True, isolation_level=None, timeout=0)
        self.assertEqual([call.args for call in self.private_file.call_args_list], [(self.path,), (self.path,)])
        queries = self.database.calls
        self.assertEqual(queries[2][0], 'BEGIN')
        self.assertEqual(queries[-1][0], 'ROLLBACK')
        self.assertEqual(queries[3][1], (self.task['evidence_id'], self.task['request_id'], 'original-result'))
        self.assertEqual(queries[4][1], (self.task['evidence_id'], 'original-result'))
        self.assertFalse(self.database.in_transaction)
        self.assertTrue(self.database.closed)

    def test_actual_committed_components_injury_refuses(self):
        self.rows['acceptances'][0]['components'] = '{}'
        with self.assertRaisesRegex(BindingError, 'original canonical unit'):
            self.committed()

    def test_actual_committed_assessment_membership_injury_refuses(self):
        self.rows['assessments'][0]['units'] = '[]'
        with self.assertRaisesRegex(BindingError, 'original units'):
            self.committed()

    def test_empty_committed_rows_are_unknown_and_partial_rows_refuse(self):
        self.rows['acceptances'].clear()
        self.rows['assessments'].clear()
        self.assertIsNone(self.committed())
        self.rows['assessments'].append(dict(seq=1))
        with self.assertRaisesRegex(BindingError, 'partial, missing or duplicated'):
            self.committed()

    def test_acceptance_seq_unit_identity_tokens_session_and_schema_remain_exact(self):
        for field, value in (('seq', True), ('seq', 0), ('unit', 'foreign'), ('identity', 'foreign'),
                             ('requires', '[ ]'), ('answers', '[ ]'), ('session_id', 'foreign'), ('extra', True)):
            with self.subTest(field=field, value=value):
                saved = copy.deepcopy(self.rows)
                self.rows['acceptances'][0][field] = value
                with self.assertRaises((BindingError, admission.AdmissionError)):
                    self.committed()
                self.rows.clear(); self.rows.update(saved)

    def test_assessment_seq_requires_and_schema_remain_exact(self):
        for field, value in (('seq', True), ('seq', 0), ('requires', '[ ]'), ('extra', True)):
            with self.subTest(field=field, value=value):
                saved = copy.deepcopy(self.rows)
                self.rows['assessments'][0][field] = value
                with self.assertRaises((BindingError, admission.AdmissionError)):
                    self.committed()
                self.rows.clear(); self.rows.update(saved)


class HistoricalSealRules(UnitRules):
    def test_seals_cannot_be_constructed_by_a_caller(self):
        for seal in (None, object(), True):
            with self.subTest(seal=type(seal).__name__):
                with self.assertRaises(BindingError): reader.HistoricalSelectedResult({}, _seal=seal)
                with self.assertRaises(BindingError): reader._HistoricalView({}, _seal=seal)

    def test_internal_view_and_result_copy_values_and_enforce_fixed_bound(self):
        value = {'nested': {'original': True}}
        view = reader._HistoricalView(value, _seal=reader._SEAL)
        proof = reader.HistoricalSelectedResult(value, _seal=reader._SEAL)
        value['nested']['original'] = False
        proof.document()['nested']['original'] = False
        self.assertTrue(view.facts['nested']['original'])
        self.assertTrue(proof.document()['nested']['original'])
        with self.assertRaisesRegex(BindingError, 'fixed bound'):
            reader.HistoricalSelectedResult({'oversized': 'x' * (1 << 20)}, _seal=reader._SEAL)
