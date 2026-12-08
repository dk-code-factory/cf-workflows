"""Typed original historical rules on literal acquired facts and narrow read ports."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import acceptance, admission, semantic, validator_binding
from cf_workflows import retained_original_ledger_result as reader
from cf_workflows import selected_semantic_ledger as planning
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport
from cf_workflows.installed_sessions import EngineTransport
from cf_workflows.validator_binding import BindingError


def values():
    scope = dict(version=1, skill='dk-pr-fix', request_id='original', workspace='/unit/workspace',
                 original_root='/unit/install', original_digest='a' * 64, host_digest='b' * 64,
                 request_digest='c' * 64)
    port = object.__new__(SelectedSemanticTransport)
    port.context = dict(scope=scope, skill=scope['skill'], package_digest=scope['original_digest'],
                        host_digest=scope['host_digest'], request={'inputs': {}})
    port._caller_deadline = dict(version=1, clock='linux-clock-monotonic-v1', end_ns=2_000_000_000,
                                 scope=copy.deepcopy(scope))
    port.retained_root = Path('/unit/state/cf-workflows/installed-sessions') / ('1' * 64)
    port.roots = {}
    prompt = dict(id='local', source='invocation:invocation', slot='additional', target=None,
                  text='Review only.', path='invocation.prompts[0]', resources=[])
    data = dict(request={'original_instructions': 'Review only.', 'authorizations': {}},
                requirements=[], prohibitions=[], permissions={},
                custom=dict(prompts=[prompt], instructions=[], adapters={}, skills={}))
    snapshot = dict(admission_input_digest='d' * 64, resources=dict(configured={}, roles={}, guidance={'files': {}}),
                    plan={'tasks': []}, adapters={}, prompts=[{**prompt, 'resource': None}], preferences=[],
                    capabilities={'bindings': {'validator': {'provider': admission.CLAUDE_PROVIDER}}})
    admitted = dict(snapshot=snapshot, admission_input=data,
                    admission={'request_id': 'application-request', 'capability_digest': 'e' * 64})
    units = acceptance.units(admitted)
    split = dict(units=copy.deepcopy(units), subjects=copy.deepcopy(units), reused=[],
                 invalidated={unit['identity']: ['new'] for unit in units})
    task = semantic.assignment(admitted, 'application-request', [], split)
    plan = dict(prepared_digest='f' * 64, ledger=str(port.retained_root.parents[1] / 'configuration.sqlite3'),
                split=split, assignment=copy.deepcopy(task), application_request=task['request_id'],
                correlation='cfg-validation-' + admission.digest({'claim': task['claim'], 'answers': []})[:40])
    plan['key'] = admission.digest(plan)
    legacy = validator_binding.validate_inputs(task, {})
    session = dict(expected_identity='a' * 64, correlation_key=plan['correlation'], purpose='validation',
                   intent={'inputs': planning._typed_inputs(task, legacy, plan)})
    slot = dict(attempted=True, application_request=task['request_id'], run_id='original-run', session=session)
    report = {'occurrences': [{'definition_sha256': 'd' * 64, 'effective_controls': {'model': 'reader-model'}}]}
    binding = dict(selected_runtime='claude-sdk@0.3.332', occurrence={'runtime_policy': {
                   'profile': 'claude-sdk@0.3.332/native-task-read-only-v1'}})
    result = dict(version=1, ready=True, plan_identity='a' * 64, session={'run_id': 'original-run', 'status': 'succeeded'},
                  definition_sha256='d' * 64, model='reader-model', agent='worker-1',
                  task_attempt_id='attempt-1', invocation_id='invocation-1', structured={
                  'verdict': 'accepted', 'summary': 'Coherent.', 'conflicts': [], 'uncertainties': [], 'resolved': []},
                  policy={'grant': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
                          'profile': binding['occurrence']['runtime_policy']['profile'], 'native_tools': []},
                          'agent': 'worker-1', 'invocation_id': 'invocation-1', 'task_attempt_id': 'attempt-1',
                          'session_fingerprint': 'b' * 64, 'formatting_tool': True})
    source = ({'prepared_digest': plan['prepared_digest']}, slot, {'pure_report': report}, binding, units, task,
              port.retained_root / 'semantic/sessions.sqlite3', (1, 2), legacy, task['request_id'])
    port.engine = Mock(spec=['lookup_session', 'session_result'])
    port.engine.lookup_session.return_value = {'found': True, 'retained': {'run_id': 'original-run'}}
    port.engine.session_result.return_value = result
    return port, source, plan, result


class TypedHistoricalRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('typed historical unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        guard = patch('cf_workflows.installed_sessions.time.clock_gettime_ns', return_value=1_000_000_000)
        guard.start(); self.addCleanup(guard.stop)
        self.port, self.source, self.plan, self.result = values()
        # The common source reader independently validates original journals and
        # bytes. Typed history owns the plan/marker/native-input joins below.
        guard = patch.object(reader.original, '_source_facts', return_value=self.source)
        self.source_reader = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(planning, '_planning', return_value=self.plan)
        self.planning_reader = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(reader.original, '_private_file', return_value=(1, 2))
        self.private_file = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(acceptance, 'locations', return_value={'ledger': Path(self.plan['ledger'])})
        guard.start(); self.addCleanup(guard.stop)
        self.rows = {'acceptances': [{'seq': 1}], 'assessments': [{'seq': 1}]}
        guard = patch.object(reader.original, '_committed_rows', return_value=copy.deepcopy(self.rows))
        self.committed = guard.start(); self.addCleanup(guard.stop)

    def load(self):
        return reader._load(self.port, 2_000_000_000)

    def observe(self):
        return reader.observe(self.port).document()

    def test_valid_typed_history_rechecks_original_plan_and_exact_dependency_arguments(self):
        value = self.observe()
        self.assertEqual((value['status'], value['reason']), ('committed', 'original-accepted-application'))
        self.assertEqual(value['original']['planning'], self.plan)
        self.assertEqual(value['committed'], self.rows)
        self.assertNotIn('original_outcome', value)
        self.assertNotIn('projection', value)
        self.assertEqual([call.args for call in self.source_reader.call_args_list], [(self.port, 2_000_000_000)] * 2)
        self.assertEqual([call.args for call in self.planning_reader.call_args_list], [(self.port,)] * 2)
        self.assertEqual([call.args for call in self.private_file.call_args_list], [(self.source[6],)] * 2)
        reference = EngineTransport._result_reference(self.source[1]['session'], self.result)
        expected = (self.port, self.source[5], self.source[4], reference, 'worker-1', 2_000_000_000)
        self.assertEqual([call.args for call in self.committed.call_args_list], [expected, expected])
        self.port.engine.lookup_session.assert_called_once_with(session=self.source[1]['session'])
        self.port.engine.session_result.assert_called_once_with(session=self.source[1]['session'], run_id='original-run')

    def test_rehashed_float_marker_version_refuses_before_lookup(self):
        self.source[1]['session']['intent']['inputs']['input']['original_assessment']['version'] = 2.0
        with self.assertRaisesRegex(BindingError, 'marker differs'):
            self.observe()
        self.port.engine.lookup_session.assert_not_called()

    def test_rehashed_extra_marker_field_refuses_before_lookup(self):
        self.source[1]['session']['intent']['inputs']['input']['original_assessment']['extra'] = True
        with self.assertRaisesRegex(admission.AdmissionError, 'historical original marker'):
            self.observe()
        self.port.engine.lookup_session.assert_not_called()

    def test_marker_kind_digest_and_integer_version_are_closed(self):
        marker = self.source[1]['session']['intent']['inputs']['input']['original_assessment']
        for field, value in (('version', True), ('version', 1), ('kind', 'foreign'),
                             ('planning_key', 'not-a-digest'), ('planning_key', 'a' * 64)):
            with self.subTest(field=field, value=value):
                saved = copy.deepcopy(marker)
                marker[field] = value
                with self.assertRaisesRegex(BindingError, 'marker differs'):
                    self.load()
                marker.clear(); marker.update(saved)

    def test_wrong_original_planning_task_or_units_refuses(self):
        original = copy.deepcopy(self.plan)
        self.plan['assignment']['publication'] = True
        with self.assertRaisesRegex(BindingError, 'planning/native input association'):
            self.observe()
        self.plan.clear(); self.plan.update(original)
        self.plan['split']['units'][0]['key'] = 'e' * 64
        with self.assertRaisesRegex(BindingError, 'complete fresh assessment'):
            self.observe()
        self.port.engine.lookup_session.assert_not_called()

    def test_fresh_split_subjects_reuse_invalidated_shape_and_reasons_are_exact(self):
        split = self.plan['split']
        for field, value in (('subjects', []), ('reused', [{'foreign': True}]), ('invalidated', {}),
                             ('invalidated', {'foreign': ['new']}), ('extra', True)):
            with self.subTest(field=field):
                saved = copy.deepcopy(split)
                split[field] = value
                with self.assertRaises((BindingError, admission.AdmissionError)):
                    self.load()
                split.clear(); split.update(saved)
        identity = self.source[4][0]['identity']
        for reasons in ([], '', [True], [''], ['x' * 257]):
            with self.subTest(reasons=reasons):
                split['invalidated'][identity] = reasons
                with self.assertRaisesRegex(BindingError, 'complete fresh assessment'):
                    self.load()

    def test_prepared_digest_ledger_request_and_correlation_join_original_source(self):
        for field, value in (('prepared_digest', 'a' * 64), ('ledger', '/unit/foreign.sqlite3'),
                             ('application_request', 'foreign'), ('correlation', 'foreign')):
            with self.subTest(field=field):
                saved = self.plan[field]
                self.plan[field] = value
                with self.assertRaisesRegex(BindingError, 'planning/native input association'):
                    self.load()
                self.plan[field] = saved

    def test_full_legacy_prompt_files_and_assignment_are_preserved_inside_typed_input(self):
        inputs = self.source[1]['session']['intent']['inputs']
        for field in ('prompt', 'files', 'assignment'):
            with self.subTest(field=field):
                saved = copy.deepcopy(inputs)
                if field == 'prompt': inputs['prompt'] += ' foreign'
                elif field == 'files': inputs['input']['files'] = {'foreign': 'file'}
                else: inputs['input']['assignment']['publication'] = True
                with self.assertRaisesRegex(BindingError, 'planning/native input association'):
                    self.load()
                inputs.clear(); inputs.update(saved)

    def test_absent_original_typed_session_stays_unknown(self):
        self.port.engine.lookup_session.return_value = {'found': False}
        self.assertEqual(self.observe()['reason'], 'original-session-absent')
        self.port.engine.session_result.assert_not_called()
        self.committed.assert_not_called()

    def test_pending_original_typed_result_stays_unknown(self):
        self.result['ready'] = False
        self.result['session']['status'] = 'running'
        self.assertEqual(self.observe()['reason'], 'original-result-pending')
        self.committed.assert_not_called()

    def test_foreign_build_or_source_is_not_migrated(self):
        self.port.engine.lookup_session.side_effect = BindingError('foreign Build/source')
        self.assertEqual(self.observe()['reason'], 'lookup-BindingError')
        self.port.engine.session_result.assert_not_called()
        self.port.engine.lookup_session.side_effect = None
        self.port.engine.session_result.side_effect = BindingError('foreign source')
        self.assertEqual(self.observe()['reason'], 'result-BindingError')
        self.committed.assert_not_called()

    def test_changed_result_policy_or_attempt_refuses(self):
        original_profile = self.result['policy']['grant']['profile']
        self.result['policy']['grant']['profile'] = semantic.VALIDATOR_POLICY_PROFILE
        with self.assertRaisesRegex(BindingError, 'original saved pair'):
            self.observe()
        self.result['policy']['grant']['profile'] = original_profile
        self.result['task_attempt_id'] = 'foreign'
        with self.assertRaisesRegex(BindingError, 'attempt identities differ'):
            self.observe()
        self.committed.assert_not_called()

    def test_native_result_without_application_keeps_unknown_status(self):
        self.committed.return_value = None
        value = self.observe()
        self.assertEqual((value['status'], value['reason']), ('unknown', 'native-result-without-application'))
        self.assertIsNone(value['committed'])

    def test_committed_dependency_requires_typed_view_and_actual_acceptance(self):
        observed = ('original-result', 'worker-1', {'verdict': 'accepted'})
        with self.assertRaisesRegex(BindingError, 'original saved context'):
            reader._committed(self.port, {}, observed, 2_000_000_000)
        view = self.load()
        with self.assertRaisesRegex(BindingError, 'actual acceptance'):
            reader._committed(self.port, view, ('original-result', 'worker-1', {'verdict': 'blocked'}), 2_000_000_000)
        self.committed.assert_not_called()

    def test_old_u0_v3_and_new_typed_seals_are_not_interchangeable(self):
        value = self.observe()
        for seal in (None, object(), True):
            with self.subTest(seal=type(seal).__name__):
                with self.assertRaises(BindingError): reader.HistoricalOriginalLedgerResult(value, _seal=seal)
                with self.assertRaises(BindingError): planning.OriginalLedgerInputs(value, _seal=seal)
                with self.assertRaises(BindingError): reader._OriginalView(value, _seal=seal)

    def test_internal_sealed_view_and_result_are_detached_and_bounded(self):
        value = {'nested': {'original': True}}
        view = reader._OriginalView(value, _seal=reader._SEAL)
        proof = reader.HistoricalOriginalLedgerResult(value, _seal=reader._SEAL)
        value['nested']['original'] = False
        proof.document()['nested']['original'] = False
        self.assertTrue(view.facts['nested']['original'])
        self.assertTrue(proof.document()['nested']['original'])
        with self.assertRaisesRegex(BindingError, 'fixed bound'):
            reader.HistoricalOriginalLedgerResult({'oversized': 'x' * (1 << 20)}, _seal=reader._SEAL)
