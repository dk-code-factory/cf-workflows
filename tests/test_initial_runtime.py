"""Real action.handle/SQLite evidence wiring with a deliberately fake typed port.

No endpoint/engine/provider authentication is qualified here. The g2a port's
inspection method alone is patched; engine envelopes, controls and native reports
are synthetic. G2a's separate fake-socket/parser/golden suite is not repeated.
"""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401
from dk_pr_fix import test_app as fixtures
import action
from prfix import app, initial_candidate, initial_runtime, runtime_controls as rc
from prfix.core import artifact, canonical, digest, read_artifact, state_directory
from prfix.prepare import prepare
import test_runtime_component_controls as port_fixture
import check_runtime_component_contract as contract_check


class InitialRuntime(unittest.TestCase):
    def setUp(self):
        fixtures.AppTests.setUp(self)
        self.prepared()
        self.queries = []

    def prepared(self, contract=initial_candidate.CONTRACT, kind='inspection'):
        controls = {'tasks': ['local:review'], 'finalizers': [], 'assignment_contract': contract,
                    'adapters': {'local:review': {**self.fixture.request['adapters']['local:review'], 'kind': kind}}}
        request = self.fixture.request
        result = prepare(self.root, {key: request[key] for key in ('pr', 'instructions', 'authorizations')},
                         controls, 'f' * 64, self.provider)
        self.reference, self.plan = result['plan'], read_artifact(self.root, result['plan'])
        self.task = self.plan['tasks'][0]

    def envelope(self, key, *, turns=True, operation='claim', **extra):
        value = port_fixture.envelope()
        value['context'].update(operation_key=key, execution_fingerprint=self.plan['execution_fingerprint'])
        inputs = {'plan': self.reference, 'task': self.task['id'], **extra}
        if turns:
            inputs['turns'] = self.plan['turns']
        value['input'] = {'operation': operation, 'payload': inputs}
        return value

    def handle(self, envelope):
        return action.handle('invoke', envelope, self.root, self.provider)['result']['output']

    def inspected(self, port, native, bindings):
        self.queries.append((copy.deepcopy(native), bindings))
        self.assertEqual(type(port), rc.RuntimeComponentPort)
        self.assertEqual(bindings.task, self.task['definition_digest'])
        self.assertEqual(bindings.plan, self.plan['definitions'][native['definition']])
        self.assertEqual(bindings.snapshot, bindings.plan)
        # Deliberately fake typed evidence for this application-wiring test.
        return rc.VerifiedInitialRuntime(rc.go_json(native), rc.go_json(port_fixture.evidence(native)), _seal=rc._VALIDATED)

    def retained(self, claimed):
        return read_artifact(self.root, app._claim(self.ledger, claimed['claim'])['assignment'])

    def count(self, table):
        return self.ledger.db.execute('SELECT count(*) FROM ' + table).fetchone()[0]

    def accept(self, claimed):
        value = self.envelope('accept:' + claimed['claim'], turns=False, operation='accept')
        value['input']['payload'] = {'plan': self.reference, 'claim': claimed['claim'], 'agent': fixtures.REVIEWER,
                                     'round': 0, 'report': self.fixture.report()}
        return self.handle(value)

    def test_actual_envelope_miss_exact_call_before_reservation_and_private_association(self):
        def inspected(port, native, bindings):
            self.assertEqual((self.count('claims'), self.count('reservations')), (0, 0))
            return self.inspected(port, native, bindings)
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=inspected):
            claimed = self.handle(self.envelope('miss', payload={'all': ['<>&', 'é\u2028😀', 9007199254740993, -0.0]}))
        self.assertTrue(claimed['invoke'])
        self.assertEqual(len(self.queries), 1)
        native, _ = self.queries[0]
        self.assertEqual(native, {'plan': self.reference, 'claim': claimed['claim'], 'mode': 'initial',
            'definition': claimed['definition'], 'agent': '', 'prompt': claimed['prompt'],
            'task_input': claimed['task_input'], 'round': 0, 'publication': '', 'turns': self.plan['turns']})
        assignment = self.retained(claimed)
        self.assertEqual(assignment['invocation'], 0)
        marker = assignment['runtime_component']
        self.assertEqual(set(marker), {'version', 'reference'})
        record = read_artifact(self.root, marker['reference'])
        self.assertEqual(record['native_inputs_json'].encode(), rc.go_json(native))
        self.assertEqual(record['candidate_digest'], assignment['initial_candidate']['digest'])
        self.assertEqual(rc.strict_json(record['runtime_evidence_json'].encode())['inputs_digest'],
                         rc._digest(rc._QUERY_DOMAIN, rc.go_json(native)))
        self.assertFalse({'runtime_component', 'initial_candidate', 'turns', 'claim', 'invocation'} & claimed['task_input'].keys())
        for reference in (marker['reference'], app._claim(self.ledger, claimed['claim'])['assignment']):
            encoded = canonical(read_artifact(self.root, reference))
            self.assertNotIn(b'/engine-task-state', encoded)
            self.assertNotIn(('c' * 64).encode(), encoded)
            self.assertNotIn(b'"token"', encoded)
        self.assertEqual((self.count('claims'), self.count('reservations')), (1, 0))
        initial_runtime.validate(self.root, assignment,
            initial_candidate.render({key: val for key, val in assignment.items() if key != 'initial_candidate'},
                                     turns=self.plan['turns']), self.plan)

    def test_accepted_hit_discards_new_query_routing_without_backfill_or_extra_reservation(self):
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=self.inspected):
            claimed = self.handle(self.envelope('miss'))
        original_assignment = app._claim(self.ledger, claimed['claim'])['assignment']
        original_runtime = self.retained(claimed)['runtime_component']
        self.accept(claimed)
        before = {table: self.count(table) for table in ('claims', 'reservations', 'submissions', 'accepted_reports')}
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=self.inspected):
            hit = self.handle(self.envelope('fresh-hit'))
        self.assertFalse(hit['invoke'])
        self.assertEqual(hit['claim'], claimed['claim'])
        self.assertEqual(app._claim(self.ledger, hit['claim'])['assignment'], original_assignment)
        self.assertEqual(self.retained(hit)['runtime_component'], original_runtime)
        self.assertEqual({table: self.count(table) for table in before}, before)
        self.assertEqual(len(self.queries), 2)
        self.assertNotEqual(self.queries[0][0]['claim'], self.queries[1][0]['claim'])
        self.assertEqual(self.queries[0][0]['task_input'], self.queries[1][0]['task_input'])
        # No old/current native routing digest equality is implied by this hit.
        self.assertNotEqual(rc.go_json(self.queries[0][0]), rc.go_json(self.queries[1][0]))

    def test_unavailable_hit_and_old_no_evidence_record_preserve_same_global_behavior(self):
        plain = self.envelope('old-miss')
        plain.pop('task_state')
        claimed = self.handle(plain)
        self.assertNotIn('runtime_component', self.retained(claimed))
        self.accept(claimed)
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=self.inspected):
            hit = self.handle(self.envelope('new-evidence-hit'))
        self.assertFalse(hit['invoke'])
        self.assertNotIn('runtime_component', self.retained(hit))
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', side_effect=rc.RuntimeUnavailable('fixture refusal')):
            other = self.handle(self.envelope('refused-hit'))
        self.assertEqual(hit['claim'], other['claim'])
        self.assertEqual((self.count('claims'), self.count('reservations')), (1, 0))

    def local_encoding_refusals(self):
        nested = 'ordinary semantic value'
        for _ in range(70):
            nested = [nested]
        return {'escaped-size': {'text': '<' * 200000}, 'rpc-depth': {'nested': nested}}

    def test_local_query_encoding_unavailable_preserves_valid_miss_delivery(self):
        for case, payload in self.local_encoding_refusals().items():
            with self.subTest(case=case):
                envelope = self.envelope('local-miss-' + case, payload=payload)
                self.assertLess(len(canonical(envelope)), 900 * 1024)
                before = {table: self.count(table) for table in ('claims', 'reservations')}
                with patch.object(rc.RuntimeComponentPort, 'inspect_initial') as inspect:
                    claimed = self.handle(envelope)
                    inspect.assert_not_called()
                self.assertTrue(claimed['invoke'])
                self.assertEqual(claimed['task_input']['payload'], payload)
                self.assertLess(len(canonical(claimed)), 900 * 1024)
                self.assertNotIn('runtime_component', self.retained(claimed))
                self.assertEqual(self.count('claims'), before['claims'] + 1)
                self.assertEqual(self.count('reservations'), before['reservations'])
                # The full, unchanged delivered call really exceeds the optional
                # RPC encoder's domain; the application accepts it independently.
                with self.assertRaises(rc.RuntimeUnavailable):
                    rc.go_json(initial_runtime.call(self.reference, claimed['claim'],
                                                    {**claimed, 'turns': self.plan['turns']}))
                self.accept(claimed)

    def test_local_query_encoding_unavailable_preserves_existing_hit_and_report(self):
        for case, payload in self.local_encoding_refusals().items():
            with self.subTest(case=case):
                original = self.envelope('local-original-' + case, payload=payload)
                original.pop('task_state')
                claimed = self.handle(original)
                self.accept(claimed)
                original_assignment = app._claim(self.ledger, claimed['claim'])['assignment']
                original_record = copy.deepcopy(self.retained(claimed))
                current = app._current(self.ledger, app._snapshot(self.root, self.provider, self.plan), self.task)
                self.assertIsNotNone(current)
                before = {table: self.count(table) for table in
                          ('claims', 'reservations', 'submissions', 'accepted_reports')}
                envelope = self.envelope('local-hit-' + case, payload=payload)
                self.assertLess(len(canonical(envelope)), 900 * 1024)
                with patch.object(rc.RuntimeComponentPort, 'inspect_initial') as inspect:
                    hit = self.handle(envelope)
                    inspect.assert_not_called()
                self.assertFalse(hit['invoke'])
                self.assertEqual(hit['claim'], claimed['claim'])
                self.assertEqual(hit['report'], current['report'])
                self.assertEqual(app._claim(self.ledger, hit['claim'])['assignment'], original_assignment)
                self.assertEqual(self.retained(hit), original_record)
                self.assertEqual({table: self.count(table) for table in before}, before)

    def test_unavailable_malformed_or_wrong_query_never_retains_admitted_metadata(self):
        cases = ['unavailable', 'dictionary', 'wrong-query', 'wrong-source', 'unknown-field', 'bad-owner']
        for number, case in enumerate(cases):
            with self.subTest(case=case):
                def refused(port, native, bindings):
                    if case == 'unavailable':
                        raise rc.RuntimeUnavailable('fixture refusal')
                    if case == 'dictionary':
                        return {'inputs_json': rc.go_json(native), 'evidence_json': b'{}'}
                    evidence = port_fixture.evidence(native)
                    raw = rc.go_json(native)
                    if case == 'wrong-query':
                        raw = rc.go_json({**native, 'claim': 'other'})
                    elif case == 'wrong-source':
                        evidence['component_file_sha256'] = '0' * 64
                    elif case == 'unknown-field':
                        evidence['controls']['unknown'] = True
                    else:
                        evidence['current_run']['runtime_owner']['generation'] += 1
                    return rc.VerifiedInitialRuntime(raw, rc.go_json(evidence), _seal=rc._VALIDATED)
                # Change semantic payload to require a genuine miss under the old global predicate.
                with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=refused):
                    claimed = self.handle(self.envelope('refusal-' + str(number), payload={'case': number}))
                self.assertNotIn('runtime_component', self.retained(claimed))
                self.accept(claimed)
        self.assertEqual(self.count('claims'), len(cases))
        self.assertEqual(self.count('reservations'), 0)

    def test_global_closure_and_operation_conflicts_precede_private_port(self):
        with patch.object(rc.RuntimeComponentPort, 'from_engine_envelope', wraps=rc.RuntimeComponentPort.from_engine_envelope) as factory:
            foreign = self.envelope('foreign')
            foreign['context']['execution_fingerprint'] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'different admitted execution'):
                self.handle(foreign)
            factory.assert_not_called()
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=self.inspected):
            self.handle(self.envelope('one-operation'))
        with patch.object(rc.RuntimeComponentPort, 'from_engine_envelope') as factory:
            with self.assertRaisesRegex(ValueError, 'operation identity conflict'):
                self.handle(self.envelope('one-operation', payload={'different': True}))
            factory.assert_not_called()
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial') as inspect:
            replay = self.handle(self.envelope('one-operation'))
            inspect.assert_not_called()
        self.assertEqual(self.count('claims'), 1)
        self.assertTrue(replay['invoke'])

    def test_turns_mismatch_and_unknown_routing_decline_before_claim_or_rpc(self):
        for value in (True, 8.0, 7, 9):
            envelope = self.envelope('bad-turns-' + str(value))
            envelope['input']['payload']['turns'] = value
            with self.subTest(value=value), patch.object(rc.RuntimeComponentPort, 'inspect_initial') as inspect:
                with self.assertRaisesRegex(ValueError, 'turns differ'):
                    self.handle(envelope)
                inspect.assert_not_called()
                self.assertEqual((self.count('claims'), self.count('reservations')), (0, 0))
        with self.assertRaisesRegex(ValueError, 'unsupported strict initial'):
            self.handle(self.envelope('unknown-route', runtime_component={'receipt': 'copied'}))
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial') as inspect:
            claimed = self.handle(self.envelope('no-observed-turns', turns=False))
            inspect.assert_not_called()
        self.assertNotIn('runtime_component', self.retained(claimed))

    def test_missing_private_context_and_ordinary_payload_cannot_supply_port(self):
        envelope = self.envelope('ordinary-copy')
        private = envelope.pop('task_state')
        envelope['input']['payload']['payload'] = {'task_state': private, 'runtime_owner': envelope['runtime_owner']}
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial') as inspect:
            claimed = self.handle(envelope)
            inspect.assert_not_called()
        self.assertNotIn('runtime_component', self.retained(claimed))
        self.assertEqual(claimed['task_input']['payload']['task_state'], private,
                         'ordinary semantic payload is not silently filtered or promoted to transport')

    def test_legacy_and_unsupported_strict_writer_do_not_inspect(self):
        self.prepared('legacy')
        with patch.object(rc.RuntimeComponentPort, 'from_engine_envelope') as factory:
            claimed = self.handle(self.envelope('legacy'))
            factory.assert_not_called()
        self.assertEqual(claimed['task_input'], self.retained(claimed))
        self.assertNotIn('runtime_component', claimed['task_input'])
        # G1 remains responsible for rejecting strict generated fixer/writer contexts.
        self.plan['assignment_contract'] = initial_candidate.CONTRACT
        for task in self.plan['tasks']:
            task.update(assignment_contract=initial_candidate.CONTRACT, writes=True, definition='fixer')
        self.plan['fingerprint'] = digest({key: value for key, value in self.plan.items() if key != 'fingerprint'})
        self.reference = artifact(self.root, self.plan)
        with self.assertRaisesRegex(ValueError, 'ordinary cacheable read-only'):
            self.handle(self.envelope('strict-writer'))

    def test_count_change_during_read_has_no_receipt_claim_or_reservation(self):
        def changed(port, native, bindings):
            evidence = self.inspected(port, native, bindings)
            # A distinct concurrent retained claim changes the prospective invocation count.
            self.ledger.db.execute("INSERT INTO claims(id,task,fingerprint,state,assignment) VALUES(?,?,?,?,?)",
                                   ('concurrent', self.task['id'], 'other', 'complete', 'fixture-reference'))
            return evidence
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=changed):
            with self.assertRaisesRegex(ValueError, 'routing changed during inspection'):
                self.handle(self.envelope('raced'))
        self.assertEqual([row['id'] for row in self.ledger.db.execute('SELECT id FROM claims')], ['concurrent'])
        self.assertEqual(self.count('reservations'), 0)

    def test_unfinished_claim_fence_precedes_inspection(self):
        plain = self.envelope('unfinished')
        plain.pop('task_state')
        self.handle(plain)
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial') as inspect:
            with self.assertRaisesRegex(ValueError, 'unfinished logical claim'):
                self.handle(self.envelope('replacement'))
            inspect.assert_not_called()
        self.assertEqual(self.count('claims'), 1)


    def test_strict_review_generated_fixer_plan_remains_unsupported_before_any_claim(self):
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial') as inspect:
            with self.assertRaisesRegex(ValueError, 'ordinary cacheable read-only'):
                self.prepared(kind='review')
            inspect.assert_not_called()
        self.assertEqual((self.count('claims'), self.count('reservations')), (0, 0))

    def test_original_artifact_schema_source_controls_and_routing_are_revalidated(self):
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=self.inspected):
            claimed = self.handle(self.envelope('miss'))
        assignment = self.retained(claimed)
        candidate = initial_candidate.render({key: value for key, value in assignment.items()
                                             if key != 'initial_candidate'}, turns=self.plan['turns'])
        record = read_artifact(self.root, assignment['runtime_component']['reference'])
        variants = []
        for key, value in [('version', True), ('kind', 'foreign'), ('candidate_digest', '0' * 64),
                           ('native_inputs_json', '{}'), ('runtime_evidence_json', '{}')]:
            variants.append({**record, key: value})
        variants.append({**record, 'unknown': True})
        for path, value in [('component_file_sha256', '0' * 64), ('inputs_digest', '0' * 64),
                            ('controls.output_digest', '0' * 64), ('controls.definition_sha256', '0' * 64),
                            ('controls.scoped.version', True), ('controls.scoped.skill_status', 'selected'),
                            ('controls.effective_controls.turns', True), ('current_run.version', True),
                            ('current_run.original_action.attempt', True), ('current_run.provenance.host_digest', '0' * 64)]:
            altered = rc.strict_json(record['runtime_evidence_json'].encode())
            selected = altered
            parts = path.split('.')
            for key in parts[:-1]:
                selected = selected[key]
            selected[parts[-1]] = value
            variants.append({**record, 'runtime_evidence_json': rc.go_json(altered).decode()})
        for number, altered in enumerate(variants):
            marker = {**assignment, 'runtime_component': {'version': 1, 'reference': artifact(self.root, altered)}}
            with self.subTest(mutation=number), self.assertRaises((ValueError, KeyError)):
                initial_runtime.validate(self.root, marker, candidate, self.plan)
        # Pointing the real retained claim at a source-mismatched record cannot accept a report.
        altered = {**record, 'native_inputs_json': rc.go_json({**self.queries[0][0], 'claim': 'other'}).decode()}
        wrong = {**assignment, 'runtime_component': {'version': 1, 'reference': artifact(self.root, altered)}}
        self.ledger.db.execute('UPDATE claims SET assignment=? WHERE id=?', (artifact(self.root, wrong), claimed['claim']))
        with self.assertRaisesRegex(ValueError, 'native call differs'):
            self.accept(claimed)
        self.assertEqual((self.count('accepted_reports'), self.count('submissions')), (0, 0))

    def test_renderer_removes_only_exact_internal_metadata_and_preserves_payload(self):
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=self.inspected):
            claimed = self.handle(self.envelope('metadata', payload={'runtime_component': {'user': 'semantic'}}))
        assignment = self.retained(claimed)
        base = {key: value for key, value in assignment.items() if key != 'initial_candidate'}
        rendered = initial_candidate.render(base, turns=self.plan['turns'])
        self.assertEqual(rendered['task_input']['payload']['runtime_component'], {'user': 'semantic'})
        self.assertNotIn('runtime_component', rendered['task_input'])
        for value in (None, True, {}, {'version': True, 'reference': assignment['runtime_component']['reference']},
                      {**assignment['runtime_component'], 'unknown': True}, {'version': 1, 'reference': 'outside.json'}):
            with self.subTest(metadata=value):
                self.assertIsNone(initial_candidate.render({**base, 'runtime_component': value}, turns=self.plan['turns']))
        self.assertIsNone(initial_candidate.render({**base, 'future_metadata': {'unknown': True}}, turns=self.plan['turns']))

    def test_captured_task_route_turns_defaults_and_unknown_native_route_are_checked(self):
        self.assertEqual(contract_check.main([]), 0)
        for before, after in [('turns: ${{ inputs.turns }}', 'turns: 9'),
                              ('default: 8', 'default: 9'),
                              ('      claim: ${{ needs.prepare.outputs.result.claim }}',
                               '      claim: forged\n      unknown: true')]:
            with self.subTest(before=before), tempfile.TemporaryDirectory() as directory:
                destination = Path(directory) / 'actions'
                shutil.copytree(port_fixture.WORKFLOWS, destination, ignore=shutil.ignore_patterns('__pycache__'))
                path = destination / 'task.yml'
                self.assertIn(before, path.read_text())
                path.write_text(path.read_text().replace(before, after, 1))
                with self.assertRaises(ValueError):
                    contract_check.derive(destination)


    def test_port_cannot_mutate_the_candidate_graph_delivered_to_native(self):
        def changed(port, native, bindings):
            verified = self.inspected(port, native, bindings)
            native['task_input']['task']['assignment'] = 'Mutated private query graph'
            return verified
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=changed):
            claimed = self.handle(self.envelope('mutated-query-graph'))
        self.assertTrue(claimed['invoke'])
        self.assertEqual(claimed['task_input']['task']['assignment'], self.task['assignment'])
        self.assertNotIn('runtime_component', self.retained(claimed))
        self.assertEqual((self.count('claims'), self.count('reservations')), (1, 0))

    def test_changed_global_without_original_runtime_keeps_original_coverage_predicate(self):
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=self.inspected):
            claimed = self.handle(self.envelope('original-global'))
        self.accept(claimed)
        original_runtime = self.retained(claimed)['runtime_component']
        original = self.retained(claimed)
        del original['runtime_component']
        self.ledger.db.execute('UPDATE claims SET assignment=? WHERE id=?',
                              (artifact(self.root, original), claimed['claim']))
        self.plan['execution_fingerprint'] = 'e' * 64
        for task in self.plan['tasks']:
            task['runtime_fingerprint'] = 'e' * 64
        self.plan['snapshot']['execution_fingerprint'] = 'e' * 64
        self.plan['fingerprint'] = digest({key: value for key, value in self.plan.items() if key != 'fingerprint'})
        self.reference = artifact(self.root, self.plan)
        self.assertIsNone(app._current(self.ledger, app._snapshot(self.root, self.provider, self.plan), self.task))
        def inspected(port, native, bindings):
            self.queries.append((copy.deepcopy(native), bindings))
            evidence = port_fixture.evidence(native)
            return rc.VerifiedInitialRuntime(rc.go_json(native), rc.go_json(evidence), _seal=rc._VALIDATED)
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=inspected):
            refreshed = self.handle(self.envelope('changed-global'))
        self.assertTrue(refreshed['invoke'])
        self.assertNotEqual(refreshed['claim'], claimed['claim'])
        self.assertNotIn('runtime_component', self.retained(claimed))
        self.assertTrue(initial_runtime.metadata(original_runtime))
        self.assertEqual(self.count('claims'), 2)


    def test_same_global_changed_plan_preserves_existing_hit_without_plan_routing_equality(self):
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=self.inspected):
            claimed = self.handle(self.envelope('original-plan'))
        self.accept(claimed)
        original_assignment = app._claim(self.ledger, claimed['claim'])['assignment']
        original_receipt = self.retained(claimed)['runtime_component']
        original_plan_reference = self.reference
        original_plan = copy.deepcopy(self.plan)
        # A same-global application plan change which the existing predicate
        # already ignores: selected budgets/options change, full model input does not.
        self.plan['limits']['review_cycles'] += 1
        self.plan['options']['limits'] = {'review_cycles': self.plan['limits']['review_cycles']}
        self.plan['fingerprint'] = digest({key: value for key, value in self.plan.items() if key != 'fingerprint'})
        self.reference = artifact(self.root, self.plan)
        self.assertNotEqual(self.reference, original_plan_reference)
        self.assertIsNotNone(app._current(self.ledger, app._snapshot(self.root, self.provider, self.plan), self.task))
        before = {table: self.count(table) for table in ('claims', 'reservations', 'accepted_reports', 'submissions')}
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=self.inspected):
            hit = self.handle(self.envelope('changed-same-global-plan'))
        self.assertFalse(hit['invoke'])
        self.assertEqual(hit['claim'], claimed['claim'])
        self.assertEqual(self.queries[0][0]['plan'], original_plan_reference)
        self.assertEqual(self.queries[1][0]['plan'], self.reference)
        self.assertEqual(app._claim(self.ledger, claimed['claim'])['assignment'], original_assignment)
        self.assertEqual(self.retained(hit)['runtime_component'], original_receipt)
        self.assertEqual({table: self.count(table) for table in before}, before)
        # The original plan is still independently readable and was never rewritten.
        self.assertEqual(read_artifact(self.root, original_plan_reference), original_plan)
