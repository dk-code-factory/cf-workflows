"""Genuine current producer/claim/application SQL; native/kernel ports SCRIPTED.

No provider or native invocation is executed. Module-local paired clocks retain
original5s carrier/min2s read; canonical pieces retain their real15s wall cap.
"""
from contextlib import contextmanager
import copy
import hashlib
import importlib
import json
import os
import shutil
import sqlite3
import unittest
from unittest.mock import patch

from test_retained_source import typed_hash
from test_retained_source_mount import MountedReader
import test_selected_current_claim as claim_fixture
import test_runtime_component_controls as wire_fixture


def digest(field, value):
    raw = value.encode() if isinstance(value, str) else json.dumps(value, ensure_ascii=False,
        separators=(',', ':')).encode()
    return hashlib.sha256(('helper-selected-native-dependency-' + field + '-v1').encode() + b'\0' + raw).hexdigest()


class CurrentApplied(unittest.TestCase):
    def setUp(self):
        self.c = claim_fixture.CurrentClaim('runTest'); self.c.setUp(); self.addCleanup(self.c.doCleanups)

    def setup(self, provider=None, child=False):
        c = self.c; c.setup_current(provider, child); self.claimed = c.claim()
        self.record = c.rc.strict_json(self.claimed.record_json)
        self.module = importlib.import_module(c.module.__package__ + '.selected_applied')
        self.rc, self.core, self.ledger, self.plan = c.rc, c.core, c.ledger, c.plan
        self.f, self.clock = c.f, c.clock
        self.report = {'complete': True, 'checklist': [{'id': row['id'], 'status': 'completed', 'evidence': ['source']}
            for row in self.record['result']['task_input']['task']['checklist']], 'findings': [],
            'evidence': [{'id': 'source', 'path': 'AGENTS.md',
                'sha256': hashlib.sha256((c.f.repo / 'AGENTS.md').read_bytes()).hexdigest()}], 'blockers': []}
        self.job = c.selected[0]['job']; self.agent = 'agent_' + '9' * 32
        self.wire = {'plan': c.inputs['plan'], 'claim': self.record['result']['claim'], 'mode': 'initial',
            'round': 0, 'publication': '', 'results': {job: {'status': 'skipped', 'output': {}}
                for job in ('initial', 'retry', 'checklist', self.job)}}
        self.wire['results'][self.job] = {'status': 'succeeded', 'output': {'agent': self.agent,
            'report': self.report, 'status': 'succeeded', 'error': '', 'failure_class': '', 'unsafe_failure_class': ''}}
        self.proof = copy.deepcopy(c.f.proof_v2)
        self.proof['current_run']['original_action'].update(workflow='workflows/native.yml', job_id='accept',
            step_id='accepted', attempt_id='native-accept-attempt')
        self.proof['helper_capture']['workflow'] = 'workflows/native.yml'
        value = wire_fixture.envelope(); value['input'] = copy.deepcopy(self.wire)
        value['context'].update(job_id='accept', step_id='accepted', attempt_id='native-accept-attempt')
        value['runtime_owner'] = copy.deepcopy(self.proof['current_run']['runtime_owner'])
        value['caller_deadline'] = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
            'end_ns': self.clock.monotonic_ns() + 5_000_000_000, 'scope': {'phase': 'execute',
                'context': {k: v for k, v in value['context'].items() if k not in ('execution_fingerprint', 'credential_refs')},
                'runtime_owner': copy.deepcopy(value['runtime_owner'])}}
        self.envelope = value; self.calls = []; self.child = child

    def evidence(self):
        # Independent engine535-shaped oracle, derived from the actual claimed
        # projection and complete held source, not the consumer expected map.
        p = self.record['projection']; selection = p['selection']; c = self.c
        files = c.base; name = selection['input']; [loaded] = next(r for r in c.contract['sessions']['occurrences']
            if r['occurrence'] == p['task'])['skills']; skill = c.contract['resolved_skills'][loaded['id']]
        prefix = 'skill-inputs/' + name + '/'; entries = []
        for entry in self.proof['source_manifest']['entries']:
            if entry['path'].startswith(prefix):
                row = copy.deepcopy(entry); row['path'] = 'skills/' + skill['name'] + '/' + row['path'][len(prefix):]
                entries.append(row)
        entry = next(r['sha256'] for r in entries if r['path'].endswith('/SKILL.md'))
        original = c.capsule['original']; [role] = original['prepared']['profiles']
        [profile] = original['prepared']['profiles'][role]
        children = []
        for child in selection['children']:
            children.append({'name': child['name'], 'type': 'aw-child-' + child['name'], 'prompt': child['prompt'],
                'description': child['description'], 'tools': child['tools'], 'resources': child['resources'],
                'model': p['model'], 'effort': 'high', 'max_turns': child['max-turns'],
                'max_calls': child['max-calls'], 'background': child['background']})
        skill_data = {'identity': 'a' * 64, 'invocation_id': 'b' * 64, 'binding_identity': 'c' * 64,
            'source_digest': typed_hash({'version': 1, 'entries': entries}), 'profile': profile,
            'entry_content_sha256': entry, 'manifest_sha256': digest('manifest', entries),
            'occurrence_sha256': digest('occurrence', 'original-engine-owned-occurrence'),
            'arguments_sha256': digest('arguments', selection['arguments']),
            'resources_sha256': digest('resources', selection['resources']),
            'effective_tools_sha256': digest('effective-tools', ['Read'] if self.child else None),
            'children_contract_sha256': digest('children-contract', children or None),
            'resolved_effort': 'high' if self.child else ''}
        schema = self.rc.strict_json(files['workflows/native.yml'][1])['schemas']['task-report']
        call = p['original_call']
        dependency = {'version': 2, 'kind': 'helper-native-dependency-v2', 'execution_authority': 'none',
            'current_run': copy.deepcopy(self.proof['current_run']),
            'coordinate': p['component']['workflow'] + '/jobs/' + self.job + '/steps/task',
            'attempt_id': 'selected-task', 'selected_attempt_id': 'selected-task', 'task_attempt_id': 'original-task-owner',
            'message_owner_attempt_id': 'original-task-owner', 'agent': self.agent, 'invocation_id': 'original-native-message',
            'operation_digest': '1' * 64, 'dispatch_input_digest': '2' * 64,
            'definition_sha256': hashlib.sha256(files[p['definition_path']][1]).hexdigest(),
            'definition_identity': '3' * 64, 'skill_identity': skill_data['identity'], 'session_fingerprint': '4' * 64,
            'delivery': {'model': p['model'], 'effort': '', 'turns': call['turns']},
            'structured_sha256': hashlib.sha256(self.rc.go_json(self.wire['results'][self.job]['output']['report'])).hexdigest(),
            **self.module.ordinary_applied.delivery_digests(call, schema),
            'message': {'sequence': 1, 'generation': 1, 'status': 'succeeded'},
            'worker': {'task_turns': call['turns'], 'remaining_turns': 0, 'status': 'closed'}}
        observations = [{'kind': 'consumption', 'key_sha256': '5' * 64, 'session_fingerprint': '4' * 64,
            'turn_id_sha256': '6' * 64, 'body_sha256': entry, 'raw_sha256': '7' * 64}]
        child_data = []
        if self.child:
            for index, kind in enumerate(('permit', 'start', 'task', 'message', 'task', 'stop', 'result', 'parent_terminal')):
                observations.append({'kind': 'child/' + kind, 'key_sha256': hashlib.sha256(str(index).encode()).hexdigest(),
                    'session_fingerprint': '4' * 64, 'call_id_sha256': '8' * 64, 'raw_sha256': '9' * 64})
            child_data = [{'contract_sha256': skill_data['children_contract_sha256'], 'invocation_id': dependency['invocation_id'],
                'parent_call_fingerprint': 'a' * 64, 'child_id_fingerprint': 'b' * 64, 'permit_fingerprint': 'c' * 64,
                'status': 'completed', 'result_sha256': 'd' * 64, 'evidence_sha256': 'e' * 64, 'complete': True}]
        counts = {}
        for row in observations: counts[row['kind']] = counts.get(row['kind'], 0) + 1
        return {'version': 1, 'kind': 'helper-selected-native-dependency-v1', 'execution_authority': 'none',
            'capture_identity': self.proof['capture_identity'], 'dependency': dependency, 'skill': skill_data,
            'evidence': {'basis': 'original-initial-message', 'message_id': dependency['invocation_id'],
                'session_fingerprint': '4' * 64, 'ledger_sha256': 'f' * 64, 'observation_count': len(observations),
                'observation_kind_counts': counts, 'invocation_complete': True, 'complete': True, 'observations': observations},
            'children': child_data, 'native_policy': {'native_effort_profile': '', 'native_policy_identity': '', 'task_policy': None},
            'usage': {'input_tokens': None, 'cached_input_tokens': None, 'output_tokens': None, 'cost_usd': None,
                'known_cost_usd': 0, 'cost_complete': False, 'complete': self.child, 'invocations': 1,
                'incomplete_invocations': 0 if self.child else 1},
            'uncertainty': {'active': False, 'selected_turn_uncertain': False, 'uncertain_attempts': 0,
                'unsafe_failure': False, 'failure_class': ''}}

    def rpc(self, descriptor, query, end):
        self.calls.append((copy.deepcopy(query), end))
        if query['operation'] == 'get_current_run': return copy.deepcopy(self.proof['current_run'])
        if query['operation'] == 'get_current_source_mount_v2': return copy.deepcopy(self.proof)
        self.assertEqual(query, {'operation': 'get_current_selected_native_dependency_v1'})
        return self.evidence()

    @contextmanager
    def observed(self, rpc=None):
        with patch.object(self.rc, '_rpc', side_effect=rpc or self.rpc), \
                patch.object(self.c.f.reader, '_capture', side_effect=lambda inv, owner, end:
                    MountedReader.held(self.c.f, self.c.f.root, inv, owner, end)):
            yield

    def accept(self, rpc=None, ledger=None):
        self.envelope['input'] = copy.deepcopy(self.wire)
        with self.observed(rpc):
            return self.module.accept(self.envelope, self.f.repo, ledger or self.ledger, self.plan,
                provider=self.c.provider, _actions_root=self.f.actions)

    def checkpoint(self, rpc=None):
        envelope = copy.deepcopy(self.envelope); envelope['input'] = copy.deepcopy(self.wire); envelope['phase'] = 'reconcile'
        envelope['caller_deadline']['scope']['phase'] = 'reconcile'
        self.proof['current_run']['phase'] = 'reconcile'
        with self.observed(rpc):
            return self.module.checkpoint(envelope, self.f.repo, self.plan, _actions_root=self.f.actions)

    def rows(self, name): return self.c.rows(name)

    def positive(self):
        before = self.rows('reservations'); result = self.accept()
        self.assertTrue(self.rc.strict_json(result.result_json)['complete']); self.assertFalse(result.reentry)
        self.assertEqual([len(self.rows(t)) for t in ('claims', 'operations', 'submissions', 'accepted_reports')], [1, 2, 1, 1])
        self.assertEqual(before, self.rows('reservations')); self.assertEqual(len(self.f.engine.started), 1)
        self.assertEqual(len({end for _, end in self.calls}), 1); self.assertEqual(self.calls[0][1], self.clock.now + 2)
        self.assertEqual(self.rc.strict_json(result.evidence_json)['usage']['cost_usd'], None)
        return result

    def test_genuine_current_codex_claim_and_original_accept_sql(self):
        self.setup(); self.positive()

    def test_genuine_current_claude_local_literals_and_original_accept_sql(self):
        self.setup(claim_fixture.producer_fixture.admission.CLAUDE_PROVIDER); self.positive()

    def test_required_read_child_actual_shaped_ledger_and_sql_without_execution_credit(self):
        self.setup(claim_fixture.producer_fixture.admission.CLAUDE_PROVIDER, child=True); self.positive()

    def test_invalid_original_report_rejection_commits_with_selected_receipt(self):
        self.setup(); self.report['checklist'] = []; result = self.accept()
        self.assertFalse(self.rc.strict_json(result.result_json)['complete'])
        self.assertEqual([len(self.rows(t)) for t in ('submissions', 'report_rejections', 'accepted_reports')], [0, 1, 0])
        self.assertEqual(self.rows('claims')[0]['state'], 'incomplete')
        self.assertEqual(len(self.rows('operations')), 2)

    def test_original_flat_wire_and_raw_number_injuries_refuse_before_source(self):
        self.setup(); old = copy.deepcopy(self.wire)
        for key, value in (('round', True), ('publication', 'publish'), ('mode', 'retry')):
            self.wire = {**old, key: value}
            with self.observed(), self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        self.wire = copy.deepcopy(old)
        self.wire['results']['initial']['status'] = 'succeeded'
        with self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        self.wire = copy.deepcopy(old)
        self.wire['results'][self.job]['output']['report']['not_original_number'] = self.rc.strict_json(b'9007199254740993.0')
        with self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        self.assertEqual(len(self.rows('operations')), 1); self.assertEqual(self.rows('submissions'), [])

    def test_exact_types_data_only_dictionary_and_unpermitted_app_stay_closed(self):
        self.setup(); s = self.module.source; n = self.module.native
        for constructor, args in ((s.CurrentSelectedNativeAcceptContext, [None] * 9),
                                  (n._ObservedSelectedNative, [{}, object()]),
                                  (self.module.SelectedAppliedResult, [{}, False])):
            with self.assertRaises(self.rc.RuntimeUnavailable): constructor(*args)
        normalized, _, _ = self.module._wire(self.wire)
        with self.assertRaises(ValueError): self.module.app.accept(self.f.repo, self.c.provider,
            self.ledger, self.plan, normalized, _ordinary_applied={})
        with self.assertRaises(ValueError): self.module.app.accept(self.f.repo, self.c.provider,
            self.ledger, self.plan, normalized)
        class Foreign(s.CurrentSelectedNativeAcceptContext): pass
        with self.assertRaises(self.rc.RuntimeUnavailable): n.observe(object.__new__(Foreign), {}, {}, {}, b'{}')

    def test_native_definition_prompt_report_and_entry_evidence_injuries_refuse(self):
        self.setup(); original = self.evidence
        for section, field, value in (('dependency', 'definition_sha256', '0' * 64),
                ('dependency', 'prompt_sha256', '0' * 64), ('dependency', 'structured_sha256', '0' * 64),
                ('skill', 'entry_content_sha256', '0' * 64)):
            def changed(section=section, field=field, value=value):
                result = original(); result[section][field] = value; return result
            self.evidence = changed
            with self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        self.assertEqual(self.rows('submissions'), [])

    def test_old_or_other_current_profile_and_native_policy_cannot_replace_captured_profile(self):
        self.setup(); original = self.evidence
        for profile in ('codex-app-server@0.172.0/local-skill-no-delegation-v1',
                        'claude-sdk@0.3.334/local-skill-v1'):
            def changed(profile=profile):
                result = original(); result['skill']['profile'] = profile; return result
            self.evidence = changed
            with self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        def policy():
            result = original(); result['native_policy']['task_policy'] = {'grant': 'Read'}; return result
        self.evidence = policy
        with self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        self.assertEqual(len(self.rows('operations')), 1)

    def test_missing_required_child_or_uncertain_native_result_cannot_be_report_evidence(self):
        self.setup(claim_fixture.producer_fixture.admission.CLAUDE_PROVIDER, child=True); original = self.evidence
        def missing():
            value = original(); value['children'] = []; return value
        self.evidence = missing
        with self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        def uncertain():
            value = original(); value['uncertainty']['selected_turn_uncertain'] = True; return value
        self.evidence = uncertain
        with self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        self.assertEqual(self.rows('accepted_reports'), [])

    def test_real_claim_suffix_and_reservation_are_independent_anchors(self):
        self.setup(); row = self.rows('operations')[0]
        self.ledger.db.execute('UPDATE operations SET id=? WHERE id=?',
            ('selected_current_claim_' + 'A' * 64, row['id']))
        with self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        self.ledger.db.execute('UPDATE operations SET id=?', (row['id'],))
        self.ledger.db.execute('DELETE FROM reservations')
        with self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        self.assertEqual(self.rows('submissions'), [])

    def test_foreign_same_logical_run_connection_refuses_before_source_effects(self):
        self.setup(); from pathlib import Path
        foreign = self.f.base / 'foreign-workspace'; foreign.mkdir()
        foreign_state = self.f.base / 'foreign-state'; foreign_state.mkdir(mode=0o700)
        with patch.dict(os.environ, CF_WORKFLOWS_STATE=str(foreign_state)):
            other = self.core.Ledger(foreign, self.plan['logical_run'], self.plan['pr']['url'])
        try:
            with patch.object(self.rc, '_rpc', side_effect=AssertionError('foreign source')):
                with self.assertRaises(self.rc.RuntimeUnavailable): self.accept(ledger=other)
                other.root = self.f.repo
                with self.assertRaises(self.rc.RuntimeUnavailable): self.accept(ledger=other)
            self.assertEqual(other.db.execute('SELECT count(*) FROM operations').fetchone()[0], 0)
        finally: other.close()
        self.assertEqual(self.rows('submissions'), [])

    def test_real_inside_transaction_retarget_after_final_native_observation_rolls_back(self):
        self.setup(); old_root = self.ledger.root; injured = []
        def retarget(d, q, end):
            value = self.rpc(d, q, end)
            if self.ledger.db.in_transaction and q['operation'] == 'get_current_run' and not injured:
                self.ledger.root = self.f.base; injured.append(True)
            return value
        try:
            with self.assertRaises(self.rc.RuntimeUnavailable): self.accept(retarget)
        finally: self.ledger.root = old_root
        self.assertTrue(injured); self.assertEqual(self.rows('submissions'), [])
        self.assertEqual(len(self.rows('operations')), 1); self.assertEqual(self.rows('claims')[0]['state'], 'claimed')

    def test_last_receipt_insert_owner_revocation_rolls_back_original_report_and_receipt(self):
        self.setup(); changed = []
        def revoke(d, q, end):
            value = self.rpc(d, q, end)
            count = self.ledger.db.execute("SELECT count(*) FROM operations WHERE kind='selected-current-applied-v1'").fetchone()[0]
            if self.ledger.db.in_transaction and count and q['operation'] == 'get_current_run':
                value['runtime_owner']['generation'] += 1; changed.append(True)
            return value
        with self.assertRaises(self.rc.RuntimeUnavailable): self.accept(revoke)
        self.assertTrue(changed); self.assertEqual(self.rows('submissions'), []); self.assertEqual(len(self.rows('operations')), 1)

    def test_original_same_end_expiry_before_source_and_during_transaction_never_renews(self):
        self.setup(); saved = self.clock.now; self.clock.now += 5
        with patch.object(self.rc, '_rpc', side_effect=AssertionError('expired RPC')):
            with self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        self.clock.now = saved; ends = []
        def expire(d, q, end):
            ends.append(end); value = self.rpc(d, q, end)
            if self.ledger.db.in_transaction: self.clock.now = end
            return value
        with self.assertRaises((self.rc.RuntimeUnavailable, TimeoutError)): self.accept(expire)
        self.assertEqual(len(set(ends)), 1); self.assertEqual(self.rows('submissions'), [])
        self.assertEqual(len(self.rows('operations')), 1)

    def test_real_receipt_sql_failure_rolls_back_original_acceptance(self):
        self.setup()
        self.ledger.db.execute("CREATE TRIGGER reject_selected_receipt BEFORE INSERT ON operations "
            "WHEN NEW.kind='selected-current-applied-v1' BEGIN SELECT RAISE(ABORT,'actual receipt failure'); END")
        with self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        self.assertEqual(self.rows('submissions'), []); self.assertEqual(self.rows('accepted_reports'), [])
        self.assertEqual(self.rows('claims')[0]['state'], 'claimed'); self.assertEqual(len(self.rows('operations')), 1)

    def test_lost_committed_ack_and_owner_restore_read_only_checkpoint_same_receipt(self):
        self.setup(); original = self.module.app.accept; committed = []
        def lost(*a, **k):
            result = original(*a, **k); committed.append(result); raise OSError('lost actual COMMIT acknowledgement')
        with patch.object(self.module.app, 'accept', side_effect=lost), self.assertRaises(self.rc.RuntimeUnavailable): self.accept()
        before = {t: self.rows(t) for t in ('claims', 'operations', 'submissions', 'accepted_reports', 'reservations')}
        self.envelope['runtime_owner']['generation'] += 1
        self.envelope['caller_deadline']['scope']['runtime_owner'] = copy.deepcopy(self.envelope['runtime_owner'])
        self.proof['current_run']['runtime_owner'] = copy.deepcopy(self.envelope['runtime_owner'])
        with patch.object(self.module.app, 'accept', side_effect=AssertionError('checkpoint accept')), \
                patch.object(self.core.Ledger, 'reserve', side_effect=AssertionError('checkpoint reserve')), \
                patch.object(self.core, 'artifact', side_effect=AssertionError('checkpoint write')):
            result = self.checkpoint()
        self.assertTrue(result.reentry); self.assertEqual(self.rc.strict_json(result.result_json), committed[0])
        self.assertEqual(before, {t: self.rows(t) for t in before})

    def test_owned_backup_loss_restore_preserves_all_tables_and_uncertainty(self):
        self.setup(); value = self.positive()
        schema = [tuple(r) for r in self.ledger.db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name')]
        before = {row[0]: self.rows(row[0]) for row in self.ledger.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()}
        backup = self.f.base / 'applied-backup.db'
        with sqlite3.connect(backup) as destination: self.ledger.db.backup(destination)
        path = self.core.ledger_path(self.core.state_directory(self.f.repo), self.plan['logical_run'])
        self.ledger.close(); path.unlink(); shutil.copyfile(backup, path); path.chmod(0o600)
        result = self.checkpoint(); self.assertEqual(result.record_json, value.record_json)
        self.ledger = self.core.Ledger(self.f.repo, self.plan['logical_run'], read_only=True)
        self.addCleanup(self.ledger.close); self.c.ledger = self.ledger
        self.assertEqual(before, {table: self.rows(table) for table in before})
        self.assertEqual(schema, [tuple(r) for r in self.ledger.db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name')])

    def test_partial_report_sql_cannot_be_repaired_or_reexecuted(self):
        self.setup(); self.positive(); self.ledger.db.execute('DELETE FROM submissions')
        with patch.object(self.module.app, 'accept', side_effect=AssertionError('no repair')):
            with self.assertRaises(self.rc.RuntimeUnavailable): self.checkpoint()
        self.assertEqual(self.rows('submissions'), [])
        self.assertEqual(len(self.rows('operations')), 2)

    def test_original_session_sibling_isolation_remains_inside_original_app(self):
        # The closed current selected producer admits only its original fix
        # route. Original app's session-separation guard belongs to REVIEW
        # plans; prove its preservation using the genuine existing compiler,
        # claims and verifier scenario, without inventing a selected review
        # capsule or handwritten prior claim rows.
        import test_dk_pr_review as review
        from pathlib import Path
        helper = Path(__file__).resolve().parents[1] / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/app.py'
        self.assertEqual(Path(review.app.__file__).resolve(), helper.resolve())
        name = 'test_clean_review_needs_every_required_session_and_independent_verification'
        case = review.Helpers(name); case.setUp(); self.addCleanup(case.doCleanups)
        getattr(case, name)()

    def test_original_app_whole_function_inverse_and_unrelated_guards_are_exact(self):
        import ast
        from pathlib import Path
        helper = Path(__file__).resolve().parents[1] / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix'
        spec = json.loads((Path(__file__).parent / 'fixtures/selected_current_applied_inverse.json').read_bytes())
        source = (helper / 'app.py').read_text()
        old, new = spec['old_dispatch'], spec['new_dispatch']
        self.assertEqual(source.count(new), 1)
        restored = source.replace(new, old)
        self.assertEqual(hashlib.sha256(restored.encode()).hexdigest(), spec['original_module_sha256'])
        actual = ast.parse(restored); expected = ast.parse(spec['original_accept'])
        method = next(n for n in actual.body if isinstance(n, ast.FunctionDef) and n.name == 'accept')
        self.assertEqual(ast.dump(method, include_attributes=False), ast.dump(expected.body[0], include_attributes=False))
        for injury in (source.replace("raise ValueError('ordinary applied proof requires its original controlled task')",
                                      "raise ValueError('weakened ordinary guard')"), source + '\npass\n'):
            self.assertNotEqual(hashlib.sha256(injury.replace(new, old).encode()).hexdigest(), spec['original_module_sha256'])


    def test_final_replay_observation_sql_loss_refuses_without_repair(self):
        self.setup(); value = self.accept(); calls = []; injured = []
        def remove_final(d, q, end):
            result = self.rpc(d, q, end)
            if q['operation'] == 'get_current_run':
                calls.append(True)
                # Exact source observer order: initial read(2), native
                # observation's finish(2), then last replay finish(2).
                if len(calls) == 6:
                    self.ledger.db.execute('DELETE FROM submissions')
                    injured.append(True)
            return result
        with patch.object(self.module.app, 'accept', side_effect=AssertionError('no repair')), \
                patch.object(self.core, 'artifact', side_effect=AssertionError('no artifact repair')):
            with self.assertRaises(self.rc.RuntimeUnavailable): self.checkpoint(remove_final)
        self.assertTrue(injured); self.assertEqual(self.rows('submissions'), [])
        self.assertEqual(len(self.rows('operations')), 2)
        self.assertEqual(self.rows('claims')[0]['report'], self.rc.strict_json(value.result_json)['report'])


    def test_rejected_report_cannot_gain_false_accepted_sql_coverage_on_replay(self):
        self.setup(); self.report['checklist'] = []; value = self.accept()
        report = self.rc.strict_json(value.result_json)['report']; claim = self.rows('claims')[0]
        self.ledger.db.execute('INSERT INTO accepted_reports VALUES(?,?,?,?,?,?)',
            (report, claim['task'], 'review', claim['coverage'], self.agent, self.core.canonical(self.report).decode()))
        with patch.object(self.module.app, 'accept', side_effect=AssertionError('no rejection repair')):
            with self.assertRaises(self.rc.RuntimeUnavailable): self.checkpoint()
        self.assertEqual(len(self.rows('report_rejections')), 1)
        self.assertEqual(len(self.rows('accepted_reports')), 1)  # uncertainty retained, never deleted
