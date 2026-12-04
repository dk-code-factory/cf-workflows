"""Pure two-capture helper/SQLite tests; no actual engine association is proved."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401
from dk_pr_fix import test_app as fixtures
import action
from prfix import app, initial_candidate, initial_runtime, initial_reuse, runtime_controls as rc
from prfix.core import artifact, canonical, digest, read_artifact, state_directory
from prfix.prepare import prepare
import test_runtime_component_controls as port_fixture


class ScopedReuse(unittest.TestCase):
    def setUp(self):
        fixtures.AppTests.setUp(self)
        controls = {'tasks': ['local:review'], 'finalizers': [], 'assignment_contract': initial_candidate.CONTRACT,
                    'adapters': {'local:review': {**self.fixture.request['adapters']['local:review'], 'kind': 'inspection'}}}
        request = self.fixture.request
        result = prepare(self.root, {k: request[k] for k in ('pr', 'instructions', 'authorizations')},
                         controls, 'f' * 64, self.provider)
        self.reference = result['plan']
        self.plan = read_artifact(self.root, self.reference)
        self.task = self.plan['tasks'][0]
        self.capture_id = 'a'
        self.queries = []
        capture = self.provider.capture
        def observed(pr):
            value = capture(pr)
            self.provider.last_capture = copy.deepcopy(value)
            return value
        self.provider.capture = observed
        self.patcher = patch.object(rc.RuntimeComponentPort, 'inspect_initial',
                                    new=lambda port, native, bindings: self.inspected(port, native, bindings))
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def envelope(self, key, operation='claim', phase='execute', **inputs):
        value = port_fixture.envelope()
        value['phase'] = phase
        value['context'].update(run_id=self.capture_id * 32, operation_key=key,
                                execution_fingerprint=self.plan['execution_fingerprint'])
        value['runtime_owner'] = {'run_id': self.capture_id * 32, 'generation': 3}
        value['input'] = {'operation': operation, 'payload': {'plan': self.reference, **inputs}}
        if operation == 'claim':
            value['input']['payload'].update(task=self.task['id'], turns=self.plan['turns'])
        return value

    def invoke(self, key, operation='claim', **inputs):
        return action.handle('invoke', self.envelope(key, operation, **inputs), self.root, self.provider)['result']

    def inspected(self, port, native, bindings):
        evidence = port_fixture.evidence(native)
        current = evidence['current_run']
        current.update(phase=port._phase, original_action={'workflow': 'workflows/helper.yml',
                       **{k: v for k, v in port._context.items() if k not in ('operation_key', 'execution_fingerprint')}},
                       runtime_owner=port._owner, root_run_id=self.capture_id * 32,
                       native_plan_identity=self.capture_id * 64)
        current['package']['digest'] = self.capture_id * 64
        current['provenance']['request_id'] = 'capture-' + self.capture_id
        current['provenance']['request_digest'] = self.capture_id * 64
        self.queries.append((copy.deepcopy(native), copy.deepcopy(evidence)))
        return rc.VerifiedInitialRuntime(rc.go_json(native), rc.go_json(evidence), _seal=rc._VALIDATED)

    def accepted(self):
        claimed = self.invoke('original')['output']
        envelope = self.envelope('accept', 'accept', claim=claimed['claim'], agent=fixtures.REVIEWER,
                                 round=0, report=self.fixture.report())
        self.assertTrue(action.handle('invoke', envelope, self.root, self.provider)['result']['output']['complete'])
        return claimed

    def next_capture(self):
        self.capture_id = 'b'
        self.plan['execution_fingerprint'] = 'e' * 64
        self.plan['snapshot']['execution_fingerprint'] = 'e' * 64
        for task in self.plan['tasks']:
            task['runtime_fingerprint'] = 'e' * 64
        self.save_plan()

    def save_plan(self):
        self.plan['fingerprint'] = digest({k: v for k, v in self.plan.items() if k != 'fingerprint'})
        self.reference = artifact(self.root, self.plan)
        self.task = self.plan['tasks'][0]

    def rows(self):
        return {table: [tuple(row) for row in self.ledger.db.execute('SELECT * FROM ' + table)]
                for table in ('claims', 'submissions', 'accepted_reports', 'reservations', 'review_rounds', 'extensions', 'deadlines')}

    def files(self):
        state = state_directory(self.root)
        return {p.relative_to(state).as_posix(): p.read_bytes() for p in state.rglob('*') if p.is_file()}

    def port(self, operation='coverage', phase='execute'):
        return rc.RuntimeComponentPort.from_engine_envelope(self.envelope('direct', operation, phase))

    def resolved(self, port=None):
        return initial_reuse.resolve(self.root, self.provider, self.ledger, self.plan, self.task,
            app._snapshot(self.root, self.provider, self.plan), {}, runtime_port=self.port() if port is None else port)

    def test_two_owned_captures_reuse_original_rows_and_all_connected_consumers(self):
        original = self.accepted()
        before = self.rows()
        old_files = self.files()
        old_plan = self.reference
        old_record = copy.deepcopy(self.queries[0])
        self.next_capture()
        self.assertIsNone(app._current(self.ledger, app._snapshot(self.root, self.provider, self.plan), self.task))
        hit = self.invoke('reuse')['output']
        self.assertEqual((hit['claim'], hit['report'], hit['invoke']),
                         (original['claim'], self.rows()['claims'][0][6], False))
        self.assertTrue(self.invoke('status', 'task_status', claim=original['claim'])['output']['complete'])
        self.assertTrue(self.invoke('coverage', 'coverage')['output']['complete'])
        completion = self.invoke('completion', 'completion')
        self.assertTrue(completion['output']['complete'])
        checkpoint = self.envelope('completion', 'completion', 'validate_checkpoint')
        checkpoint['checkpoint'] = {'result': completion}
        checkpoint_before, files_before = self.rows(), self.files()
        query_count = len(self.queries)
        self.assertTrue(action.handle('invoke', checkpoint, self.root, self.provider)['valid'])
        self.assertEqual(self.rows(), checkpoint_before)
        self.assertEqual(self.files(), files_before)
        self.assertEqual(len(self.queries), query_count + 1)
        self.assertEqual(self.queries[-1][1]['current_run']['phase'], 'validate_checkpoint')
        self.assertEqual(self.queries[-1][0]['task_input'], old_record[0]['task_input'])
        self.assertEqual(self.rows(), before)
        for name, content in old_files.items():
            if name.startswith('artifacts/'):
                self.assertEqual(self.files()[name], content)
        self.assertNotEqual(old_plan, self.reference)
        self.assertNotEqual(old_record[1]['inputs_digest'], self.queries[-1][1]['inputs_digest'])
        self.assertNotEqual(old_record[1]['current_run'], self.queries[-1][1]['current_run'])
        self.assertEqual(old_record[0]['task_input'], self.queries[-1][0]['task_input'])
        # The old global predicate still rejects the old plan's claim under B.
        self.assertIsNone(app._current(self.ledger, app._snapshot(self.root, self.provider, self.plan), self.task))

    def test_changed_complete_candidate_settings_maps_prompt_and_source_miss(self):
        self.accepted()
        self.next_capture()
        original = copy.deepcopy(self.plan)
        variants = [('task', lambda p: p['tasks'][0].update(assignment='different task prompt')),
                    ('settings', lambda p: p['settings'].update(extra={'whole': ['map', True]})),
                    ('instructions', lambda p: p.update(instructions='different user instructions')),
                    ('authorizations', lambda p: p['authorizations'].update(extra={'source': 'different'})),
                    ('full-task-map', lambda p: p['tasks'][0].update(future_model_setting={'nested': [1, True]})),
                    ('preference', lambda p: p['tasks'][0].setdefault('prompts', []).append({
                        'id': 'scoped-preference', 'slot': 'preference', 'text': 'New governing preference',
                        'scope': {'applies_to': ['review'], 'include': [], 'exclude': [], 'condition': None}}))]
        for name, change in variants:
            self.plan = copy.deepcopy(original)
            change(self.plan)
            self.save_plan()
            with self.subTest(field=name):
                self.assertIsNone(self.resolved())
        self.plan = original
        self.save_plan()
        (self.root / 'AGENTS.md').write_text('Changed governing source\n')
        self.assertIsNone(self.resolved())

    def test_semantic_runtime_controls_and_unknown_fields_miss_even_same_scoped_identity(self):
        self.accepted()
        self.next_capture()
        inspected = self.inspected
        variants = [('controls.selected_runtime', 'other-runtime'), ('controls.selected_role', 'other_role'),
                    ('controls.effective_controls.model', 'other-model'), ('controls.effective_controls.effort', 'high'),
                    ('controls.effective_controls.native_tools', ['read', 'write']),
                    ('controls.effective_controls.broker_grants', []),
                    ('controls.effective_controls.turn_ceiling', 32),
                    ('controls.scoped.workspace_identity', '9' * 64), ('controls.scoped.runtime_identity', '9' * 64),
                    ('controls.scoped.identity', '9' * 64), ('controls.scoped.future', True),
                    ('controls.future', True), ('component_file_sha256', '0' * 64),
                    ('controls.definition_sha256', '0' * 64), ('controls.definition_digest', '0' * 64),
                    ('controls.output_digest', '0' * 64), ('controls.scoped.skill_status', 'selected')]
        for path, value in variants:
            def altered(port, native, bindings):
                verified = inspected(port, native, bindings)
                evidence = rc.strict_json(verified.evidence_json)
                target = evidence
                parts = path.split('.')
                for key in parts[:-1]:
                    target = target[key]
                target[parts[-1]] = value
                return rc.VerifiedInitialRuntime(verified.inputs_json, rc.go_json(evidence), _seal=rc._VALIDATED)
            with self.subTest(field=path), patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=altered):
                self.assertIsNone(self.resolved())

    def test_untrusted_unavailable_or_forged_fresh_current_evidence_misses(self):
        self.accepted()
        self.next_capture()
        before = self.rows()
        self.assertIsNone(self.resolved(object()))
        inspected = self.inspected
        for case in ('dictionary', 'query', 'phase', 'owner', 'root', 'authority', 'source', 'deadline'):
            def forged(port, native, bindings):
                if case == 'deadline':
                    raise rc.RuntimeUnavailable('synthetic deadline exceeded')
                verified = inspected(port, native, bindings)
                if case == 'dictionary':
                    return {'inputs_json': verified.inputs_json, 'evidence_json': verified.evidence_json}
                evidence = rc.strict_json(verified.evidence_json)
                raw = verified.inputs_json
                if case == 'query': raw = rc.go_json({**native, 'claim': 'copied'})
                if case == 'phase': evidence['current_run']['phase'] = 'validate_checkpoint'
                if case == 'owner': evidence['current_run']['runtime_owner']['generation'] += 1
                if case == 'root': evidence['current_run']['root_run_id'] = 'bad-root'
                if case == 'authority': evidence['execution_authority'] = 'execute'
                if case == 'source': evidence['current_run']['provenance']['host_digest'] = '0' * 64
                return rc.VerifiedInitialRuntime(raw, rc.go_json(evidence), _seal=rc._VALIDATED)
            with self.subTest(case=case), patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=forged):
                self.assertIsNone(self.resolved())
        self.assertEqual(self.rows(), before)

    def test_checkpoint_capture_missing_corrupt_or_mismatched_never_writes_or_reuses(self):
        self.accepted()
        self.next_capture()
        result = self.invoke('completion', 'completion')
        checkpoint = self.envelope('completion', 'completion', 'validate_checkpoint')
        checkpoint['checkpoint'] = {'result': result}
        capture_path = state_directory(self.root) / ('artifacts/' + digest(self.provider.last_capture) + '.json')
        body = capture_path.read_bytes()
        for case in ('missing', 'corrupt', 'noncanonical', 'changed'):
            capture_path.write_bytes(body)
            if case == 'missing': capture_path.unlink()
            if case == 'corrupt': capture_path.write_bytes(b'{}')
            if case == 'noncanonical': capture_path.write_bytes(body + b'\n')
            if case == 'changed': self.provider.ev['metadata']['title'] = 'different observed capture'
            before, files = self.rows(), self.files()
            with self.subTest(case=case):
                self.assertFalse(action.handle('invoke', checkpoint, self.root, self.provider)['valid'])
                self.assertEqual(self.rows(), before)
                self.assertEqual(self.files(), files)
        capture_path.write_bytes(body)

    def test_retained_receipt_stays_execute_bound_and_current_checkpoint_phase_is_trusted(self):
        original = self.accepted()
        assignment = read_artifact(self.root, app._claim(self.ledger, original['claim'])['assignment'])
        marker = assignment['runtime_component']
        record = read_artifact(self.root, marker['reference'])
        evidence = rc.strict_json(record['runtime_evidence_json'].encode())
        evidence['current_run']['phase'] = 'validate_checkpoint'
        record['runtime_evidence_json'] = rc.go_json(evidence).decode()
        assignment['runtime_component'] = {'version': 1, 'reference': artifact(self.root, record)}
        self.ledger.db.execute('UPDATE claims SET assignment=? WHERE id=?', (artifact(self.root, assignment), original['claim']))
        self.next_capture()
        self.assertIsNone(self.resolved())

    def test_unfinished_claim_and_continuation_capacity_are_not_bypassed_or_consumed(self):
        self.accepted()
        self.next_capture()
        self.ledger.db.execute("INSERT INTO claims(id,task,fingerprint,state,assignment) VALUES(?,?,?,?,?)",
            ('pending', self.task['id'], 'different', 'incomplete', 'unchanged'))
        before = self.rows()
        queries = len(self.queries)
        self.assertIsNone(self.resolved())
        with self.assertRaisesRegex(ValueError, 'unfinished logical claim'):
            self.invoke('replacement')
        self.assertEqual(self.rows(), before)
        self.assertEqual(len(self.queries), queries)

    def test_final_source_recapture_drift_misses_without_mutating_original_rows(self):
        self.accepted()
        self.next_capture()
        before = self.rows()
        inspected = self.inspected
        def drift(port, native, bindings):
            verified = inspected(port, native, bindings)
            self.provider.ev['metadata']['title'] = 'drift after inspection'
            return verified
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=drift):
            self.assertIsNone(self.resolved())
        self.assertEqual(self.rows(), before)

    def test_nonempty_payload_and_unsupported_publication_cannot_reuse_scoped(self):
        self.accepted()
        self.next_capture()
        port = self.port()
        snapshot = app._snapshot(self.root, self.provider, self.plan)
        for inputs in ({'payload': {'semantic': True}}, {'payload': []}, {'payload': None},
                       {'publication': 'audience'}, {'supplied_skill': 'unknown'}):
            with self.subTest(inputs=inputs):
                self.assertIsNone(initial_reuse.resolve(self.root, self.provider, self.ledger,
                    self.plan, self.task, snapshot, inputs, runtime_port=port))

    def test_superseded_optional_failed_rejected_or_incomplete_results_cannot_reuse(self):
        original = self.accepted()
        self.next_capture()
        for state in ('superseded', 'optional_failed', 'claimed', 'incomplete', 'rejected'):
            self.ledger.db.execute('UPDATE claims SET state=? WHERE id=?', (state, original['claim']))
            before = self.rows()
            with self.subTest(state=state):
                self.assertIsNone(self.resolved())
                self.assertEqual(self.rows(), before)

    def test_explicit_unfinished_continuation_creates_fresh_claim_instead_of_old_scoped_hit(self):
        original = self.accepted()
        self.next_capture()
        self.ledger.db.execute("INSERT INTO claims(id,task,fingerprint,state,assignment) VALUES(?,?,?,?,?)",
            ('pending', self.task['id'], 'different', 'incomplete', 'unchanged'))
        authorization = {'request_id': 'continue-original', 'instruction': 'Continue the unfinished occurrence',
                         'source': 'synthetic user request'}
        self.ledger.extend('continue-original', 'occurrence:' + self.task['id'], 1, authorization)
        result = self.invoke('explicit-continuation')['output']
        self.assertTrue(result['invoke'])
        self.assertNotEqual(result['claim'], original['claim'])
        self.assertEqual(app._claim(self.ledger, 'pending')['state'], 'superseded')
        self.assertEqual(self.ledger.db.execute("SELECT sum(amount) FROM reservations WHERE name=?",
            ('occurrence:' + self.task['id'],)).fetchone()[0], 1)
        self.assertEqual(self.ledger.granted('occurrence:' + self.task['id']), 1)

    def test_missing_malformed_unknown_old_metadata_never_authorizes_scoped_reuse(self):
        original = self.accepted()
        claim = app._claim(self.ledger, original['claim'])
        assignment = read_artifact(self.root, claim['assignment'])
        self.next_capture()
        variants = []
        absent = copy.deepcopy(assignment)
        del absent['runtime_component']
        variants.append(absent)
        for marker in (None, {}, {'version': True, 'reference': assignment['runtime_component']['reference']},
                       {**assignment['runtime_component'], 'unknown': True}):
            variants.append({**assignment, 'runtime_component': marker})
        variants.append({**assignment, 'initial_candidate': {'version': 'future'}})
        for number, altered in enumerate(variants):
            self.ledger.db.execute('UPDATE claims SET assignment=? WHERE id=?',
                                   (artifact(self.root, altered), original['claim']))
            with self.subTest(case=number):
                self.assertIsNone(self.resolved())
        self.ledger.db.execute('UPDATE claims SET assignment=? WHERE id=?', (claim['assignment'], original['claim']))

    def test_modified_original_submission_wrapper_or_accepted_report_fails_closed(self):
        original = self.accepted()
        self.next_capture()
        claim = app._claim(self.ledger, original['claim'])
        submission = self.ledger.db.execute('SELECT report FROM submissions WHERE claim_id=?',
                                             (original['claim'],)).fetchone()[0]
        artifact(self.root, {'claim': original['claim'], 'agent': fixtures.REVIEWER, 'round': 0, 'report': {}})
        self.ledger.db.execute("UPDATE submissions SET report='{}' WHERE claim_id=?", (original['claim'],))
        with self.assertRaisesRegex(ValueError, 'lost its original native evidence'):
            self.resolved()
        self.ledger.db.execute('UPDATE submissions SET report=? WHERE claim_id=?', (submission, original['claim']))
        wrapper = read_artifact(self.root, claim['report'])
        altered = artifact(self.root, {**wrapper, 'claim': 'forged'})
        self.ledger.db.execute('UPDATE claims SET report=? WHERE id=?', (altered, original['claim']))
        with self.assertRaisesRegex(ValueError, 'lost its original native evidence'):
            self.resolved()
        self.ledger.db.execute('UPDATE claims SET report=? WHERE id=?', (claim['report'], original['claim']))
        self.ledger.db.execute("UPDATE accepted_reports SET report='{}' WHERE reference=?", (claim['report'],))
        with self.assertRaisesRegex(ValueError, 'lost its original native evidence'):
            self.resolved()

    def test_port_operation_and_phase_allowlist_is_narrow(self):
        for operation in ('claim', 'task_status', 'coverage', 'completion'):
            self.assertIs(type(self.port(operation)), rc.RuntimeComponentPort)
        self.assertIs(type(self.port('completion', 'validate_checkpoint')), rc.RuntimeComponentPort)
        for operation, phase in [('accept', 'execute'), ('claim', 'validate_checkpoint'),
                                 ('coverage', 'validate_checkpoint'), ('task_status', 'validate_checkpoint'),
                                 ('completion', 'reconcile'), ('completion', 'bindings'), ('publication', 'execute')]:
            with self.subTest(operation=operation, phase=phase), self.assertRaises(rc.RuntimeUnavailable):
                self.port(operation, phase)

    def test_forged_execute_evidence_cannot_validate_a_fresh_checkpoint(self):
        self.accepted()
        self.next_capture()
        result = self.invoke('completion', 'completion')
        checkpoint = self.envelope('completion', 'completion', 'validate_checkpoint')
        checkpoint['checkpoint'] = {'result': result}
        inspected = self.inspected
        def forged(port, native, bindings):
            verified = inspected(port, native, bindings)
            evidence = rc.strict_json(verified.evidence_json)
            evidence['current_run']['phase'] = 'execute'
            return rc.VerifiedInitialRuntime(verified.inputs_json, rc.go_json(evidence), _seal=rc._VALIDATED)
        before, files = self.rows(), self.files()
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=forged):
            self.assertFalse(action.handle('invoke', checkpoint, self.root, self.provider)['valid'])
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.files(), files)

    def test_same_global_nonempty_payload_keeps_conservative_coverage_and_status(self):
        original = self.invoke('payload-original', payload={'semantic': ['entire', 'payload']})['output']
        envelope = self.envelope('payload-accept', 'accept', claim=original['claim'], agent=fixtures.REVIEWER,
                                 round=0, report=self.fixture.report())
        self.assertTrue(action.handle('invoke', envelope, self.root, self.provider)['result']['output']['complete'])
        self.assertTrue(self.invoke('payload-status', 'task_status', claim=original['claim'])['output']['complete'])
        self.assertTrue(self.invoke('payload-coverage', 'coverage')['output']['complete'])

    def test_changed_original_finding_candidate_misses_even_when_association_is_consistent(self):
        original = self.accepted()
        self.next_capture()
        claim = app._claim(self.ledger, original['claim'])
        wrapper = read_artifact(self.root, claim['report'])
        report = self.fixture.report(findings=[{'id': 'new-finding', 'text': 'A changed prior finding', 'sources': ['source']}])
        reference = artifact(self.root, {**wrapper, 'report': report})
        self.ledger.db.execute('UPDATE submissions SET report=? WHERE claim_id=?', (canonical(report).decode(), original['claim']))
        self.ledger.db.execute('UPDATE accepted_reports SET report=?,reference=? WHERE reference=?',
                              (canonical(report).decode(), reference, claim['report']))
        self.ledger.db.execute('UPDATE claims SET report=? WHERE id=?', (reference, original['claim']))
        self.assertIsNone(self.resolved())

    def test_association_consistent_but_invalid_original_checklist_still_fails_closed(self):
        original = self.accepted()
        self.next_capture()
        claim = app._claim(self.ledger, original['claim'])
        wrapper = read_artifact(self.root, claim['report'])
        report = self.fixture.report(checklist=[])
        reference = artifact(self.root, {**wrapper, 'report': report})
        self.ledger.db.execute('UPDATE submissions SET report=? WHERE claim_id=?', (canonical(report).decode(), original['claim']))
        self.ledger.db.execute('UPDATE accepted_reports SET report=?,reference=? WHERE reference=?',
                              (canonical(report).decode(), reference, claim['report']))
        self.ledger.db.execute('UPDATE claims SET report=? WHERE id=?', (reference, original['claim']))
        with self.assertRaisesRegex(ValueError, 'exact assigned checklist'):
            self.resolved()
