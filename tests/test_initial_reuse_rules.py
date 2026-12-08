"""Initial reuse rules with literal retained history and narrow capture/storage ports."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix
from prfix import app, initial_candidate, initial_runtime, initial_reuse, publishing, runtime_controls as rc
from prfix.core import canonical, digest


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


class HistoryPort:
    def __init__(self, claim, accepted, submission):
        self.claim, self.accepted, self.submission = claim, accepted, submission
        self.calls = []
        self.pending = False

    def execute(self, query, parameters=()):
        self.calls.append((query, parameters))
        if 'coverage=?' in query:
            rows = []
        elif 'state IN' in query:
            rows = [(1,)] if self.pending else []
        elif query.startswith('SELECT count(*) FROM claims'):
            rows = [(1,)]
        elif query.startswith('SELECT * FROM claims'):
            rows = [copy.deepcopy(self.claim)]
        elif query.startswith('SELECT * FROM accepted_reports'):
            rows = [copy.deepcopy(self.accepted)]
        elif query.startswith('SELECT agent,report FROM submissions'):
            rows = [copy.deepcopy(self.submission)]
        else:
            raise AssertionError('unexpected history query: ' + query)
        return SimpleNamespace(fetchall=lambda: rows, fetchone=lambda: rows[0] if rows else None)


def reuse_values():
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
    assignment['task']['runtime_fingerprint'] = 'a' * 64
    candidate = initial_candidate.render(assignment, turns=plan['turns'])
    old_plan = copy.deepcopy(plan)
    old_plan['execution_fingerprint'] = 'a' * 64
    old_plan['tasks'] = [copy.deepcopy(assignment['task'])]
    old_ref = 'artifacts/' + digest(old_plan) + '.json'
    new_ref = 'artifacts/' + digest(plan) + '.json'
    native = initial_runtime.call(old_ref, assignment['claim'], candidate)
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
    old_evidence = evidence(native, 'a')
    record = dict(version=1, kind='cf-initial-runtime-v1', candidate_digest=digest(candidate),
                  native_inputs_json=rc.go_json(native).decode(), runtime_evidence_json=rc.go_json(old_evidence).decode())
    record_ref = 'artifacts/' + digest(record) + '.json'
    assignment['runtime_component'] = {'version': 1, 'reference': record_ref}
    assignment['initial_candidate'] = {'version': initial_candidate.CONTRACT, 'digest': digest(candidate), 'turns': 8}
    assignment_ref = 'artifacts/' + digest(assignment) + '.json'
    report = dict(complete=True, checklist=[], findings=[], evidence=[{'id': 'source', 'path': 'src/main.py', 'sha256': 'f' * 64}], blockers=[])
    wrapper = dict(claim='claim_original', agent='reviewer', round=0, report=report)
    report_ref = 'artifacts/' + digest(wrapper) + '.json'
    claim = dict(id='claim_original', task=task['id'], state='complete', coverage='old-fingerprint',
                 assignment=assignment_ref, report=report_ref, agent='reviewer')
    accepted = dict(reference=report_ref, task=task['id'], kind=task['kind'], agent='reviewer',
                    fingerprint=claim['coverage'], report=canonical(report).decode())
    submission = {'agent': 'reviewer', 'report': accepted['report']}
    database = HistoryPort(claim, accepted, submission)
    ledger = SimpleNamespace(db=database, root=Path('/unit/workspace'), logical_run=plan['logical_run'])
    artifacts = {old_ref: old_plan, new_ref: plan, record_ref: record, assignment_ref: assignment, report_ref: wrapper}
    return plan, task, snapshot, ledger, candidate, artifacts, evidence, (contract, definition), new_ref


class InitialReuseRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('initial reuse unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        (self.plan, self.task, self.snapshot, self.ledger, self.candidate, self.artifacts,
         self.evidence, self.contract, self.reference) = reuse_values()
        self.port = rc.RuntimeComponentPort.from_engine_envelope(envelope())
        self.provider = object()
        self.root = Path('/unit/workspace')
        def read(root, reference):
            self.assertEqual(root, self.root)
            return copy.deepcopy(self.artifacts[reference])
        for target in (app, initial_runtime, initial_reuse):
            guard = patch.object(target, 'read_artifact', side_effect=read)
            guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(app, 'load_plan', side_effect=read)
        self.plan_reader = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(app, 'source_file', return_value='f' * 64)
        guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(rc, '_contract', return_value=self.contract)
        self.contract_reader = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(app, '_fingerprint', return_value='current-fingerprint')
        self.fingerprint = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(app, '_snapshot', return_value=copy.deepcopy(self.snapshot))
        self.capture = guard.start(); self.addCleanup(guard.stop)
        def assignment(root, provider, ledger, plan, task, snapshot, payload, claim, invocation):
            return dict(format='cf-task-assignment-v1', claim=claim, task=copy.deepcopy(task),
                snapshot=copy.deepcopy(snapshot), instructions=plan['instructions'], settings=copy.deepcopy(plan['settings']),
                findings=[], verified_existing_fixes=[], payload=copy.deepcopy(payload), invocation=invocation,
                authorization=copy.deepcopy(plan['authorizations']), report_contract={})
        guard = patch.object(app, '_initial_assignment', side_effect=assignment)
        self.assignment = guard.start(); self.addCleanup(guard.stop)
        def inspected(port, native, bindings):
            return rc.VerifiedInitialRuntime(rc.go_json(native), rc.go_json(self.evidence(native)), _seal=rc._VALIDATED)
        guard = patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=inspected)
        self.inspector = guard.start(); self.addCleanup(guard.stop)

    def resolve(self, inputs=None, port=None, **kwargs):
        return initial_reuse.resolve(self.root, self.provider, self.ledger, self.plan, self.task, self.snapshot,
                                     {} if inputs is None else inputs,
                                     runtime_port=self.port if port is None else port, **kwargs)

    def test_literal_completed_history_reuses_only_after_real_candidate_evidence_and_report_checks(self):
        self.assertEqual(self.resolve(), self.ledger.db.claim)
        self.inspector.assert_called_once()
        native, bindings = self.inspector.call_args.args[1:]
        self.assertEqual(native['task_input'], self.candidate['task_input'])
        self.assertEqual(bindings.task, self.task['definition_digest'])
        self.assertEqual(bindings.plan, self.plan['definitions']['leaf'])
        self.capture.assert_called_once_with(self.root, self.provider, self.plan)
        self.assertEqual(self.assignment.call_count, 2)
        self.assertTrue(all(query.startswith('SELECT') for query, _ in self.ledger.db.calls))

    def test_changed_complete_candidate_settings_maps_prompt_and_source_miss(self):
        variants = (
            lambda: self.task.update(assignment='different task prompt'),
            lambda: self.plan['settings'].update(extra={'whole': ['map', True]}),
            lambda: self.plan.update(instructions='different instructions'),
            lambda: self.plan['authorizations'].update(extra={'source': 'different'}),
            lambda: self.task.update(future_model_setting={'nested': [1, True]}),
            lambda: self.task.setdefault('prompts', []).append({'id': 'preference', 'slot': 'preference', 'text': 'New preference'}),
        )
        for mutate in variants:
            with self.subTest(mutation=variants.index(mutate)):
                plan = copy.deepcopy(self.plan)
                mutate()
                reference = 'artifacts/' + digest(self.plan) + '.json'
                self.artifacts[reference] = copy.deepcopy(self.plan)
                self.assertIsNone(self.resolve())
                self.plan.clear(); self.plan.update(plan); self.task = self.plan['tasks'][0]

    def test_semantic_runtime_controls_and_unknown_fields_miss_even_same_scoped_identity(self):
        paths = [('controls.selected_runtime', 'other-runtime'), ('controls.selected_role', 'other_role'),
                 ('controls.effective_controls.model', 'other-model'), ('controls.effective_controls.effort', 'high'),
                 ('controls.effective_controls.native_tools', ['read', 'write']),
                 ('controls.effective_controls.broker_grants', []), ('controls.effective_controls.turn_ceiling', 32),
                 ('controls.scoped.workspace_identity', '9' * 64), ('controls.scoped.runtime_identity', '9' * 64),
                 ('controls.scoped.identity', '9' * 64), ('controls.scoped.future', True), ('controls.future', True),
                 ('component_file_sha256', '0' * 64), ('controls.definition_sha256', '0' * 64),
                 ('controls.definition_digest', '0' * 64), ('controls.output_digest', '0' * 64),
                 ('controls.scoped.skill_status', 'selected')]
        for path, value in paths:
            def altered(port, native, bindings):
                evidence = self.evidence(native)
                target = evidence
                parts = path.split('.')
                for key in parts[:-1]: target = target[key]
                target[parts[-1]] = value
                return rc.VerifiedInitialRuntime(rc.go_json(native), rc.go_json(evidence), _seal=rc._VALIDATED)
            with self.subTest(path=path):
                self.inspector.side_effect = altered
                self.assertIsNone(self.resolve())

    def test_untrusted_unavailable_or_forged_fresh_current_evidence_misses(self):
        self.assertIsNone(self.resolve(port=object()))
        for case in ('dictionary', 'query', 'phase', 'owner', 'root', 'authority', 'source', 'deadline'):
            def forged(port, native, bindings):
                if case == 'deadline': raise rc.RuntimeUnavailable('synthetic deadline exceeded')
                evidence = self.evidence(native)
                raw = rc.go_json(native)
                if case == 'dictionary': return {'inputs_json': raw, 'evidence_json': rc.go_json(evidence)}
                if case == 'query': raw = rc.go_json({**native, 'claim': 'copied'})
                if case == 'phase': evidence['current_run']['phase'] = 'validate_checkpoint'
                if case == 'owner': evidence['current_run']['runtime_owner']['generation'] += 1
                if case == 'root': evidence['current_run']['root_run_id'] = 'bad-root'
                if case == 'authority': evidence['execution_authority'] = 'execute'
                if case == 'source': evidence['current_run']['provenance']['host_digest'] = '0' * 64
                return rc.VerifiedInitialRuntime(raw, rc.go_json(evidence), _seal=rc._VALIDATED)
            with self.subTest(case=case):
                self.inspector.side_effect = forged
                self.assertIsNone(self.resolve())

    def test_nonempty_payload_and_unsupported_publication_cannot_reuse_scoped(self):
        for inputs in ({'payload': {'semantic': True}}, {'payload': []}, {'payload': None},
                       {'publication': 'audience'}, {'supplied_skill': 'unknown'}):
            with self.subTest(inputs=inputs): self.assertIsNone(self.resolve(inputs))
        self.assignment.assert_not_called()
        self.inspector.assert_not_called()
        self.assertTrue(all('coverage=?' in query for query, _ in self.ledger.db.calls))

    def test_missing_malformed_unknown_old_metadata_never_authorizes_scoped_reuse(self):
        assignment = self.artifacts[self.ledger.db.claim['assignment']]
        variants = []
        absent = copy.deepcopy(assignment); del absent['runtime_component']; variants.append(absent)
        for marker in (None, {}, {'version': True, 'reference': assignment['runtime_component']['reference']},
                       {**assignment['runtime_component'], 'unknown': True}):
            variants.append({**assignment, 'runtime_component': marker})
        variants.append({**assignment, 'initial_candidate': {'version': 'future'}})
        for number, value in enumerate(variants):
            with self.subTest(case=number):
                self.artifacts[self.ledger.db.claim['assignment']] = value
                self.assertIsNone(self.resolve())

    def test_retained_receipt_stays_execute_bound_and_current_checkpoint_phase_is_trusted(self):
        assignment = self.artifacts[self.ledger.db.claim['assignment']]
        record = self.artifacts[assignment['runtime_component']['reference']]
        evidence = rc.strict_json(record['runtime_evidence_json'].encode())
        evidence['current_run']['phase'] = 'validate_checkpoint'
        record['runtime_evidence_json'] = rc.go_json(evidence).decode()
        with self.assertRaises(rc.RuntimeUnavailable):
            initial_runtime.validate(self.root, assignment, self.candidate, self.plan)

    def test_pending_history_declines_before_candidate_or_evidence_work(self):
        self.ledger.db.pending = True
        self.assertIsNone(self.resolve())
        self.assignment.assert_not_called()
        self.inspector.assert_not_called()

    def test_absent_private_port_or_disabled_scope_declines_before_history_scan(self):
        for port in (object(), None):
            before = len(self.ledger.db.calls)
            with self.subTest(port=port):
                self.assertIsNone(initial_reuse.resolve(self.root, self.provider, self.ledger, self.plan,
                    self.task, self.snapshot, {}, runtime_port=port))
                self.assertEqual(len(self.ledger.db.calls), before + 1)
        self.assertIsNone(self.resolve(allow_scoped=False))
        self.assignment.assert_not_called()
        self.inspector.assert_not_called()

    def test_final_capture_drift_cannot_turn_prospective_candidate_into_a_hit(self):
        self.capture.return_value = {**self.snapshot, 'source': 'changed-after-inspection'}
        self.assertIsNone(self.resolve())
        self.inspector.assert_called_once()

    def test_same_global_candidate_reuse_does_not_require_scoped_evidence(self):
        current = copy.deepcopy(self.ledger.db.claim)
        with patch.object(app, '_current', return_value=current):
            self.assertEqual(self.resolve(port=object()), current)
        self.inspector.assert_not_called()


class InitialReuseEntryRules(unittest.TestCase):
    def test_port_operation_and_phase_allowlist_is_narrow(self):
        for operation in ('claim', 'task_status', 'coverage', 'completion'):
            self.assertIs(type(rc.RuntimeComponentPort.from_engine_envelope(envelope(operation))), rc.RuntimeComponentPort)
        self.assertIs(type(rc.RuntimeComponentPort.from_engine_envelope(envelope('completion', 'validate_checkpoint'))),
                      rc.RuntimeComponentPort)
        for operation, phase in [('accept', 'execute'), ('claim', 'validate_checkpoint'),
                                 ('coverage', 'validate_checkpoint'), ('task_status', 'validate_checkpoint'),
                                 ('completion', 'reconcile'), ('completion', 'bindings'), ('publication', 'execute')]:
            with self.subTest(operation=operation, phase=phase), self.assertRaises(rc.RuntimeUnavailable):
                rc.RuntimeComponentPort.from_engine_envelope(envelope(operation, phase))

    def test_readiness_keeps_conservative_positional_call_and_forwards_explicit_private_port(self):
        root, provider, ledger = Path('/unit/workspace'), object(), object()
        plan = {'tasks': []}
        snapshot = dict(head='a' * 40, target='b' * 40, identities=dict(current=False, reason='pending', pin='original',
                         metadata_head='a' * 40, git_head='a' * 40))
        covered = dict(complete=False, snapshot=snapshot, unresolved=[])
        port = rc.RuntimeComponentPort.from_engine_envelope(envelope('completion'))
        with patch.object(app, 'coverage', return_value=covered) as coverage:
            self.assertFalse(publishing.readiness(root, provider, ledger, plan)['complete'])
            coverage.assert_called_once_with(root, provider, ledger, plan, {})
        covered['complete'] = True
        with patch.object(app, 'coverage', return_value=covered) as coverage:
            self.assertTrue(publishing.readiness(root, provider, ledger, plan, runtime_port=port)['complete'])
            coverage.assert_called_once_with(root, provider, ledger, plan, {}, runtime_port=port)
