"""Initial runtime decisions with literal records and narrow source/read ports."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import app, initial_candidate, initial_runtime, native_controls, runtime_controls as rc
from prfix.core import digest


def envelope(operation='coverage', phase='execute', capture='b'):
    return dict(protocol='action-v1', phase=phase, context=dict(run_id=capture * 32, job_id='action', step_id='action',
        iteration=0, attempt_id='original-attempt', attempt=1, generation=1, operation_key='original-operation',
        execution_fingerprint=capture * 64), runtime_owner={'run_id': capture * 32, 'generation': 3},
        task_state={'socket': '/engine-task-state/rpc.sock', 'token': 'c' * 64},
        input={'operation': operation, 'payload': {}})


def current_run(capture='b', phase='execute'):
    wire = envelope(phase=phase, capture=capture)
    original = {key: value for key, value in wire['context'].items() if key not in ('operation_key', 'execution_fingerprint')}
    return dict(version=1, phase=phase, original_action={'workflow': 'workflows/helper.yml', **original},
        runtime_owner=wire['runtime_owner'], root_run_id=capture * 32, native_plan_identity=capture * 64,
        package=dict(name='cf-workflows', version='1.0', engine_version='0.2.15', skill='dk-pr-fix',
                     workflow='workflows/main.yml', digest=capture * 64, host_digest='2' * 64),
        provenance=dict(version=1, purpose='workflow', request_id='capture-' + capture, request_digest=capture * 64,
                        workspace_digest='4' * 64, source_digest='5' * 64, host_digest='2' * 64, skill='dk-pr-fix'))


def runtime_values():
    definition = b'name: explicit-leaf\ninstructions: Review only.\n'
    sha = hashlib.sha256(definition).hexdigest()
    contract = {'native_sha256': 'a' * 64, 'output_contract': {'format': 'json', 'schema': {'type': 'object'}}}
    task = dict(id='inspect', kind='inspection', writes=False, cacheable=True, definition='leaf',
                definition_digest=rc.definition_digest(definition), assignment='Inspect this change.', checklist=[],
                runtime_fingerprint='b' * 64, assignment_contract=initial_candidate.CONTRACT)
    plan = dict(logical_run='original', pr={'url': 'https://github.com/owner/repo/pull/7'}, turns=8,
                assignment_contract=initial_candidate.CONTRACT, mode='fix', stages=[{'kind': 'tasks'}], tasks=[task],
                definitions={'leaf': sha}, settings={}, instructions='Review only.', authorizations={},
                execution_fingerprint='b' * 64)
    snapshot = {'definition_digests': {'leaf': sha}, 'source': 'original'}
    assignment = dict(format='cf-task-assignment-v1', claim='claim_original', task=copy.deepcopy(task),
        snapshot=copy.deepcopy(snapshot), instructions=plan['instructions'], settings={}, findings=[],
        verified_existing_fixes=[], payload={}, invocation=0, authorization=copy.deepcopy(plan['authorizations']), report_contract={})
    candidate = initial_candidate.render(assignment, turns=plan['turns'])
    reference = 'artifacts/' + digest(plan) + '.json'
    native = initial_runtime.call(reference, assignment['claim'], candidate)
    def evidence(native, capture='b', phase='execute'):
        return dict(version=1, kind='helper-component-controls-v1', execution_authority='none', task_payload='not_validated',
            current_run=current_run(capture, phase), coordinate=rc._COORDINATE, component_file_sha256=contract['native_sha256'],
            inputs_digest=rc._digest(rc._QUERY_DOMAIN, rc.go_json(native)), controls=dict(status='controls_admitted',
                definition_sha256=sha, definition_digest=rc.definition_digest(definition),
                output_digest=rc.output_digest(contract['output_contract']), selected_role='reader', selected_runtime='fixture-runtime@1',
                effective_controls=dict(model='fixture-model', effort='', native_tools=['read'],
                    broker_grants=[{'server': 'fixture', 'tool': 'inspect'}], turns=8, turn_ceiling=16, formatting_tool=True),
                scoped=dict(version=1, status='admitted', skill_status='none', identity='6' * 64,
                            runtime_identity='7' * 64, workspace_identity='8' * 64)))
    record = dict(version=1, kind='cf-initial-runtime-v1', candidate_digest=digest(candidate),
                  native_inputs_json=rc.go_json(native).decode(), runtime_evidence_json=rc.go_json(evidence(native)).decode())
    marker = {'version': 1, 'reference': 'artifacts/' + digest(record) + '.json'}
    assignment['runtime_component'] = marker
    return plan, task, snapshot, assignment, candidate, reference, native, record, evidence, (contract, definition)


class InitialRuntimeRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('runtime rule crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        (self.plan, self.task, self.snapshot, self.assignment, self.candidate, self.reference,
         self.native, self.record, self.evidence, self.contract) = runtime_values()
        self.root = Path('/unit/workspace')
        self.port = rc.RuntimeComponentPort.from_engine_envelope(envelope())
        guard = patch.object(rc, '_contract', return_value=self.contract)
        self.source = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(initial_runtime, 'read_artifact', return_value=self.record)
        self.reader = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(app, 'load_plan', return_value=self.plan)
        self.plan_reader = guard.start(); self.addCleanup(guard.stop)
        def inspected(port, native, bindings):
            return rc.VerifiedInitialRuntime(rc.go_json(native), rc.go_json(self.evidence(native)), _seal=rc._VALIDATED)
        guard = patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=inspected)
        self.inspector = guard.start(); self.addCleanup(guard.stop)

    def inspect(self, **kwargs):
        values = dict(port=self.port, plan_reference=self.reference, claim=self.assignment['claim'],
                      candidate=self.candidate, plan=self.plan, task=self.task, snapshot=self.snapshot,
                      inputs={'turns': self.plan['turns']})
        values.update(kwargs)
        return initial_runtime.inspect(**values)

    def validate(self, assignment=None):
        return initial_runtime.validate(self.root, self.assignment if assignment is None else assignment,
                                        self.candidate, self.plan)

    def test_valid_capture_checks_real_evidence_and_forwards_exact_query_bindings(self):
        verified = self.inspect()
        self.assertIs(type(verified), rc.VerifiedInitialRuntime)
        self.inspector.assert_called_once_with(self.port, self.native,
            rc.DefinitionBindings(self.task['definition_digest'], self.plan['definitions']['leaf'],
                                  self.snapshot['definition_digests']['leaf']))
        self.source.assert_called_once_with(initial_runtime._ACTIONS, 'leaf',
            rc.DefinitionBindings(self.task['definition_digest'], self.plan['definitions']['leaf'],
                                  self.snapshot['definition_digests']['leaf']))
        self.assertTrue(initial_runtime.matches_delivery(verified, self.reference, self.assignment['claim'], self.candidate))
        self.assertEqual(initial_runtime._record(verified, self.candidate), self.record)

    def test_unavailable_dictionary_query_source_unknown_control_and_owner_decline(self):
        for case in ('unavailable', 'dictionary', 'wrong-query', 'wrong-source', 'unknown-field', 'bad-owner'):
            def refused(port, native, bindings):
                if case == 'unavailable': raise rc.RuntimeUnavailable('fixture refusal')
                if case == 'dictionary': return {'inputs_json': rc.go_json(native), 'evidence_json': b'{}'}
                evidence = self.evidence(native)
                raw = rc.go_json(native)
                if case == 'wrong-query': raw = rc.go_json({**native, 'claim': 'other'})
                elif case == 'wrong-source': evidence['component_file_sha256'] = '0' * 64
                elif case == 'unknown-field': evidence['controls']['unknown'] = True
                else: evidence['current_run']['runtime_owner']['generation'] += 1
                return rc.VerifiedInitialRuntime(raw, rc.go_json(evidence), _seal=rc._VALIDATED)
            with self.subTest(case=case):
                self.inspector.side_effect = refused
                self.assertIsNone(self.inspect())

    def test_missing_turns_wrong_port_and_unsupported_definition_decline_before_rpc(self):
        for kwargs in ({'inputs': {}}, {'port': object()},
                       {'candidate': {**self.candidate, 'definition': 'fixer'}}):
            with self.subTest(kwargs=kwargs): self.assertIsNone(self.inspect(**kwargs))
        self.inspector.assert_not_called()
        self.source.assert_not_called()

    def test_port_mutation_cannot_change_original_candidate_and_declines_evidence(self):
        original = copy.deepcopy(self.candidate)
        def changed(port, native, bindings):
            verified = rc.VerifiedInitialRuntime(rc.go_json(native), rc.go_json(self.evidence(native)), _seal=rc._VALIDATED)
            native['task_input']['task']['assignment'] = 'Mutated private query graph'
            return verified
        self.inspector.side_effect = changed
        self.assertIsNone(self.inspect())
        self.assertEqual(self.candidate, original)

    def test_valid_original_record_checks_source_and_exact_artifact_plan_reads(self):
        self.assertEqual(self.validate(), self.evidence(self.native))
        self.reader.assert_called_once_with(self.root, self.assignment['runtime_component']['reference'])
        self.plan_reader.assert_called_once_with(self.root, self.reference)
        self.source.assert_called_once_with(initial_runtime._ACTIONS, 'leaf',
            rc.DefinitionBindings(self.task['definition_digest'], self.plan['definitions']['leaf'],
                                  self.snapshot['definition_digests']['leaf']))
        self.inspector.assert_not_called()

    def test_legacy_assignment_without_metadata_needs_no_record_or_source(self):
        assignment = copy.deepcopy(self.assignment)
        del assignment['runtime_component']
        self.assertIsNone(self.validate(assignment))
        self.reader.assert_not_called(); self.source.assert_not_called(); self.plan_reader.assert_not_called()

    def test_original_record_schema_candidate_and_json_permutations_reject(self):
        variants = [{**self.record, key: value} for key, value in (
            ('version', True), ('kind', 'foreign'), ('candidate_digest', '0' * 64),
            ('native_inputs_json', '{}'), ('runtime_evidence_json', '{}'))]
        variants.append({**self.record, 'unknown': True})
        for number, record in enumerate(variants):
            with self.subTest(mutation=number):
                self.reader.return_value = record
                with self.assertRaises((ValueError, KeyError)): self.validate()

    def test_original_evidence_source_control_routing_and_provenance_permutations_reject(self):
        for path, value in [('component_file_sha256', '0' * 64), ('inputs_digest', '0' * 64),
                            ('controls.output_digest', '0' * 64), ('controls.definition_sha256', '0' * 64),
                            ('controls.scoped.version', True), ('controls.scoped.skill_status', 'selected'),
                            ('controls.effective_controls.turns', True), ('current_run.version', True),
                            ('current_run.original_action.attempt', True), ('current_run.provenance.host_digest', '0' * 64)]:
            altered = self.evidence(self.native)
            target = altered
            parts = path.split('.')
            for key in parts[:-1]: target = target[key]
            target[parts[-1]] = value
            self.reader.return_value = {**self.record, 'runtime_evidence_json': rc.go_json(altered).decode()}
            with self.subTest(path=path), self.assertRaises(ValueError): self.validate()

    def test_original_native_claim_and_plan_task_identity_reject(self):
        for key, value in (('claim', 'other'), ('turns', 9), ('prompt', 'other prompt')):
            native = {**self.native, key: value}
            self.reader.return_value = {**self.record, 'native_inputs_json': rc.go_json(native).decode()}
            with self.subTest(native=key), self.assertRaisesRegex(ValueError, 'native call differs'): self.validate()
        self.reader.return_value = self.record
        for key, value in (('logical_run', 'other'), ('pr', {'url': 'other'}), ('tasks', [{**self.task, 'assignment': 'other'}])):
            self.plan_reader.return_value = {**self.plan, key: value}
            with self.subTest(plan=key), self.assertRaisesRegex(ValueError, 'plan/task differs'): self.validate()

    def test_renderer_preserves_payload_and_strips_only_valid_internal_metadata(self):
        assignment = copy.deepcopy(self.assignment)
        assignment['payload'] = {'runtime_component': {'user': 'semantic'}}
        original = copy.deepcopy(assignment)
        rendered = initial_candidate.render(assignment, turns=8)
        self.assertEqual(rendered['task_input']['payload'], assignment['payload'])
        self.assertNotIn('runtime_component', rendered['task_input'])
        self.assertNotIn('claim', rendered['task_input'])
        self.assertNotIn('invocation', rendered['task_input'])
        self.assertNotIn('runtime_fingerprint', rendered['task_input']['task'])
        self.assertEqual(assignment, original)

    def test_renderer_rejects_malformed_metadata_and_unknown_top_level_fields(self):
        for value in (None, True, {}, {'version': True, 'reference': self.assignment['runtime_component']['reference']},
                      {**self.assignment['runtime_component'], 'unknown': True}, {'version': 1, 'reference': 'outside.json'}):
            with self.subTest(metadata=value):
                self.assertIsNone(initial_candidate.render({**self.assignment, 'runtime_component': value}, turns=8))
        self.assertIsNone(initial_candidate.render({**self.assignment, 'future_metadata': {'unknown': True}}, turns=8))

    def test_claim_turns_and_unknown_routing_reject_before_snapshot_or_sql(self):
        with patch.object(native_controls, 'inspection_only', return_value=False) as mounted, \
             patch.object(app, '_snapshot', side_effect=AssertionError('guard reached snapshot')) as capture:
            for value in (True, 8.0, 7, 9):
                with self.subTest(turns=value), self.assertRaisesRegex(ValueError, 'turns differ'):
                    app.prepare_claim(self.root, object(), object(), self.plan, {'task': self.task['id'], 'turns': value})
            with self.assertRaisesRegex(ValueError, 'unsupported strict initial'):
                app.prepare_claim(self.root, object(), object(), self.plan,
                                  {'task': self.task['id'], 'runtime_component': {'receipt': 'copied'}})
            self.assertEqual(mounted.call_args_list, [unittest.mock.call()] * 5)
            capture.assert_not_called()

    def test_strict_writer_plan_rejects_before_inspection_or_snapshot(self):
        for writes, definition in ((True, 'leaf'), (True, 'fixer')):
            plan = copy.deepcopy(self.plan)
            plan['tasks'][0].update(writes=writes, definition=definition)
            with self.subTest(definition=definition), self.assertRaisesRegex(ValueError, 'ordinary cacheable read-only'):
                app.prepare_claim(self.root, object(), object(), plan, {'task': self.task['id']})
        self.inspector.assert_not_called()
