"""Canonical semantic journal/compiler and real application SQL.

RPC/mount/remote responses are SCRIPTED ports. No native turn, physical mount,
hard two-second process bound, applied acceptance or public route is credited.
"""
import copy
import hashlib
import importlib
import os
from pathlib import Path
import sqlite3
import time
import unittest
from unittest.mock import patch

from test_selected_mounted_inputs import SelectedMountedInputs
from test_dk_pr_fix import git
from test_native_control_projection import ProjectionSource
from test_controlled_runtime import ControlledReader
import test_controlled_runtime


class ScriptedClaimClock:
    """Only UNIT logical time; outer piece and command supervision stay real."""
    def __init__(self):
        self.now_ns = time.monotonic_ns()

    def monotonic(self):
        return self.now_ns / 1_000_000_000

    def monotonic_ns(self):
        return self.now_ns

    def __getattr__(self, name):
        return getattr(time, name)


class SelectedOriginalClaim(unittest.TestCase):
    def setUp(self):
        f = SelectedMountedInputs('runTest'); f.setUp(); self.addCleanup(f.doCleanups)
        self.f = f
        for args in (('config', 'user.email', 'fixture@example.invalid'), ('config', 'user.name', 'Fixture'),
                     ('add', '.'), ('commit', '-q', '-m', 'Original source')):
            git(f.repo, *args)
        self.publication, _, _ = f.fixture()
        # The real helper imports from its published mounted package, including
        # the capsule. Do not compile through the host's old base-only loader.
        _, _, controls, _ = ProjectionSource.helpers(self, f.source)
        f.module = importlib.import_module(controls.__package__ + '.selected_claim_inputs')
        f.rc = f.module.rc
        f.consumer = importlib.import_module(controls.__package__ + '.selected_mounted_inputs')
        f.reader = f.consumer.mount
        # These controls script RPC and mount acquisition. Give their data/SQL
        # observations one paired clock, preserving the existing 5s carrier
        # and 2s derived end. CI scheduling time is not native runtime evidence.
        self.clock = ScriptedClaimClock()
        for module in (f.rc, test_controlled_runtime,
                       importlib.import_module(controls.__package__ + '.capture'),
                       importlib.import_module(controls.__package__ + '.core'),
                       importlib.import_module(controls.__package__ + '.issue_deadline')):
            clock_patch = patch.object(module, 'time', self.clock)
            clock_patch.start(); self.addCleanup(clock_patch.stop)
        self.port = ControlledReader.port(f)
        self.module = importlib.import_module(controls.__package__ + '.selected_claim')
        self.rc = self.module.rc; self.core = self.module.core
        self.files = self.module.native_controls._files(f.source)
        self.base, self.capsule = f.module.validate(self.files)
        self.contract, self.selected = self.module.selected_runtime.selected_source.validate(self.base)
        self.request = copy.deepcopy(self.capsule['original']['workflow_projection']['request_document'])
        self.controls = {k: copy.deepcopy(v) for k, v in self.contract['inputs'].items()
            if k != 'request' and (not k.startswith('supplied_') or k == 'supplied_bindings')}
        state = f.base / 'application-state'; state.mkdir(mode=0o700)
        env = patch.dict(os.environ, CF_WORKFLOWS_STATE=str(state)); env.start(); self.addCleanup(env.stop)
        self.provider = self.module.capture.GitHub(f.repo)
        pr = self.module.capture.identity(self.request['pr']); head = git(f.repo, 'rev-parse', 'HEAD')
        metadata = {'html_url': pr['url'], 'number': pr['number'], 'state': 'open', 'merged': False,
            'draft': False, 'title': 'Original selected fixture', 'body': 'Deterministic remote response.',
            'user': {'id': 1, 'login': 'fixture-owner'},
            'head': {'sha': head, 'ref': 'fixture-head', 'repo': {'full_name': pr['owner'] + '/' + pr['name']}},
            'base': {'sha': head, 'ref': 'fixture-base', 'repo': {'full_name': pr['owner'] + '/' + pr['name']}}}
        route = 'repos/' + pr['owner'] + '/' + pr['name'] + '/pulls/' + str(pr['number'])
        def remote(method, path, payload=None):
            if path == route: return copy.deepcopy(metadata)
            if path == 'user': return {'id': 1, 'login': 'fixture-owner'}
            if path == 'graphql': return {'data': {'repository': {'pullRequest': {'reviewThreads': {
                'nodes': [], 'totalCount': 0, 'pageInfo': {'hasNextPage': False, 'endCursor': None}}}}}}
            return []
        remote_patch = patch.object(self.provider, 'request', side_effect=remote)
        remote_patch.start(); self.addCleanup(remote_patch.stop)
        definitions = {r: self.base['workflows/agents/' + r + '.yaml'][1]
            for r in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
        result = self.module.prepare.prepare(f.repo, self.request, self.controls,
            self.port._context['execution_fingerprint'], self.provider, definitions=definitions)
        self.plan = self.core.read_artifact(f.repo, result['plan'])
        self.inputs = {'plan': result['plan'], 'task': self.selected[0]['id'], 'turns': self.plan['turns'],
            'payload': {}, '_operation': self.core.digest([self.plan['logical_run'], 'claim', self.port._context['operation_key']])}
        self.ledger = self.core.Ledger(f.repo, self.plan['logical_run'], self.plan['pr']['url'])
        self.addCleanup(lambda: self.ledger.close())

    def evidence(self, query):
        runtime = self.module.selected_runtime; component = query['component']; delivery = component['inputs']
        task = self.module.app._task(self.plan, self.inputs['task'])
        projection = runtime.project(self.contract, self.selected, self.plan, task,
            delivery['task_input'], {k: delivery[k] for k in ('plan', 'claim', 'mode', 'definition',
                'agent', 'prompt', 'task_input', 'round', 'publication', 'turns')}, self.inputs)
        raw = self.base[projection['definition_path']][1]
        native = self.rc.strict_json(self.base['workflows/native.yml'][1])
        return {'version': 1, 'kind': runtime._DOMAIN, 'execution_authority': 'none',
            'task_payload': 'not_validated', 'current_run': copy.deepcopy(self.f.proof_v2['current_run']),
            'coordinate': component['workflow'] + '/jobs/' + component['job'] + '/steps/1',
            'component_file_sha256': hashlib.sha256(self.base['workflows/native.yml'][1]).hexdigest(),
            'inputs_digest': self.rc._digest(runtime._DOMAIN.encode() + b'\0', self.rc.go_json(delivery)),
            'controls': {'status': 'controls_admitted', 'definition_sha256': hashlib.sha256(raw).hexdigest(),
                'definition_digest': self.rc.definition_digest(raw),
                'output_digest': self.rc.output_digest({'format': 'json', 'schema': native['schemas']['task-report']}),
                'selected_role': 'reader', 'selected_runtime': 'codex-app-server@0.173.0',
                'effective_controls': {'model': projection['model'], 'effort': '', 'native_tools': [],
                    'broker_grants': [], 'turns': self.inputs['turns'], 'turn_ceiling': 16, 'formatting_tool': True},
                'scoped': {'version': 1, 'status': 'admitted', 'skill_status': 'admitted', 'identity': '6' * 64,
                    'runtime_identity': '7' * 64, 'workspace_identity': '8' * 64, 'skill_identity': '9' * 64},
                'selected_skill': {'identity': '9' * 64, 'binding_ref': projection['binding'],
                    'profile': 'codex-app-server@0.173.0/local-skill-no-delegation-v1',
                    'arguments_digest': self.rc._digest(runtime._PLAN_DOMAIN, self.rc.go_json('')),
                    'children_digest': runtime._children_digest(projection['selection'], projection['model']),
                    'resources': projection['selection']['resources'], 'effective_parent_tools': [],
                    'resolved_effort': '', 'continuation_requires_evidence': True}}}

    def rpc(self, descriptor, query, end):
        if query['operation'] == 'inspect_selected_component_controls_v1':
            self.f.calls.append((query['operation'], end)); return self.evidence(query)
        return self.f.rpc(descriptor, query, end)

    def claim(self, rpc=None):
        with self.f.mounted_source(), patch.object(self.rc, '_rpc', side_effect=rpc or self.rpc):
            return self.module.claim(self.port, self.f.repo, self.f.transport.context['request'],
                self.ledger, self.plan, self.inputs, provider=self.provider, _actions_root=self.f.actions)

    def checkpoint(self, rpc=None):
        with self.f.mounted_source(), patch.object(self.rc, '_rpc', side_effect=rpc or self.rpc):
            return self.module.checkpoint(self.port, self.f.repo, self.f.transport.context['request'],
                self.inputs, _actions_root=self.f.actions)

    def rows(self, table):
        return [dict(row) for row in self.ledger.db.execute('SELECT * FROM ' + table + ' ORDER BY rowid')]

    def test_actual_canonical_claim_transaction_and_readonly_lost_ack(self):
        siblings = copy.deepcopy([t for t in self.plan['tasks'] if t['id'] != self.inputs['task']])
        value = self.claim(); record = self.rc.strict_json(value.record_json)
        self.assertIs(type(value), self.module.SelectedClaim); self.assertFalse(value.reentry)
        self.assertEqual(record['result']['task_input'], self.core.read_artifact(self.f.repo, self.rows('claims')[0]['assignment']))
        self.assertEqual([len(self.rows(t)) for t in ('claims', 'review_rounds', 'reservations', 'operations', 'accepted_reports')], [1, 1, 1, 1, 0])
        self.assertEqual(record['applied_evidence'], 'required-before-acceptance')
        self.assertEqual(record['execution_authority'], 'none')
        original = {t: self.rows(t) for t in ('claims', 'review_rounds', 'reservations', 'operations')}
        artifacts = set((Path(os.environ['CF_WORKFLOWS_STATE']) / 'artifacts').glob('*'))
        with patch.object(self.core, 'artifact', side_effect=AssertionError('readonly artifact write')), \
                patch.object(self.core.Ledger, 'reserve', side_effect=AssertionError('readonly reservation')):
            replay = self.checkpoint()
        self.assertTrue(replay.reentry); self.assertEqual(replay.record_json, value.record_json)
        self.assertEqual(original, {t: self.rows(t) for t in original})
        self.assertEqual(artifacts, set((Path(os.environ['CF_WORKFLOWS_STATE']) / 'artifacts').glob('*')))
        self.assertEqual(siblings, [t for t in self.plan['tasks'] if t['id'] != self.inputs['task']])
        self.assertTrue(all(end <= self.port._caller_end_ns / 1_000_000_000 for _, end in self.f.calls))
        with self.assertRaises(ValueError): self.module.app.prepare_claim(self.f.repo, self.provider, self.ledger, self.plan, self.inputs)
        with self.assertRaises(ValueError): self.module.SelectedClaim({}, False)

    def test_actual_receipt_insert_failure_rolls_back_claim_but_keeps_original_reservation(self):
        self.ledger.db.execute("CREATE TEMP TRIGGER fail_selected BEFORE INSERT ON operations WHEN NEW.kind='selected-claim-source-v1' BEGIN SELECT RAISE(ABORT,'actual proof injury'); END")
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('review_rounds'), [])
        self.assertEqual(self.rows('operations'), []); saved = self.rows('reservations')
        self.assertEqual(len(saved), 1); self.assertEqual(saved[0]['amount'], 1)
        self.ledger.db.execute('DROP TRIGGER fail_selected')
        self.claim(); self.assertEqual(self.rows('reservations'), saved)

    def test_scripted_clock_expiry_inside_original_transaction_rolls_back_without_new_end(self):
        original_end = self.port._caller_end_ns
        ends = []
        def expire(d, q, e):
            value = self.rpc(d, q, e); ends.append(e)
            if q['operation'] == 'get_current_run' and self.ledger.db.in_transaction and self.rows('operations'):
                self.clock.now_ns = int(e * 1_000_000_000) + 1
            return value
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim(expire)
        self.assertEqual(self.port._caller_end_ns, original_end)
        self.assertEqual(len(set(ends)), 1)
        self.assertLessEqual(ends[0], original_end / 1_000_000_000)
        self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('review_rounds'), [])
        self.assertEqual(self.rows('operations'), []); self.assertEqual(len(self.rows('reservations')), 1)

    def test_stale_owner_inside_original_claim_transaction_rolls_back_both_rows(self):
        def stale(d, q, e):
            value = self.rpc(d, q, e)
            if q['operation'] == 'get_current_run' and self.ledger.db.in_transaction and self.rows('operations'):
                value['runtime_owner']['generation'] += 1
            return value
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim(stale)
        self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('operations'), [])
        self.assertEqual(len(self.rows('reservations')), 1)

    def test_current_profile_refuses_old_runtime_and_selected_binding_injury_before_reservation(self):
        original = self.evidence
        for injury in ('old-runtime', 'profile', 'model', 'effort'):
            def injured(q):
                value = original(q); controls = value['controls']
                if injury == 'old-runtime': controls['selected_runtime'] = 'codex-app-server@0.172.0'
                elif injury == 'profile': controls['selected_skill']['profile'] = 'foreign'
                elif injury == 'model': controls['effective_controls']['model'] = 'foreign'
                else: controls['effective_controls']['effort'] = 'high'
                return value
            with self.subTest(injury=injury), patch.object(self, 'evidence', side_effect=injured), self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
            self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('reservations'), [])

    def test_partial_receipt_loss_is_unknown_and_never_repaired(self):
        self.claim()
        with self.ledger.transaction(): self.ledger.db.execute("DELETE FROM operations WHERE kind='selected-claim-source-v1'")
        before = {t: self.rows(t) for t in ('claims', 'reservations', 'review_rounds', 'operations')}
        with self.assertRaises(self.rc.RuntimeUnavailable): self.checkpoint()
        self.assertEqual(before, {t: self.rows(t) for t in before})

    def test_actual_competing_initial_claim_never_duplicates_reservation_or_receipt(self):
        entered = []
        def competing(d, q, e):
            result = self.rpc(d, q, e)
            if q['operation'] == 'inspect_selected_component_controls_v1' and not entered:
                entered.append(True); self.claim()
            return result
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim(competing)
        self.assertEqual([len(self.rows(t)) for t in ('claims', 'review_rounds', 'reservations', 'operations')], [1, 1, 1, 1])
        self.assertEqual(self.rows('reservations')[0]['amount'], 1)

    def test_actual_postcommit_response_loss_recovers_without_second_application_call(self):
        original = self.module.app.prepare_claim; committed = []
        def lose(*args, **kwargs):
            result = original(*args, **kwargs); committed.append(result)
            raise OSError('actual response lost after original COMMIT')
        with patch.object(self.module.app, 'prepare_claim', side_effect=lose), self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        self.assertEqual(len(committed), 1)
        before = {t: self.rows(t) for t in ('claims', 'review_rounds', 'reservations', 'operations')}
        with patch.object(self.module.app, 'prepare_claim', side_effect=AssertionError('checkpoint application call')):
            value = self.checkpoint()
        self.assertEqual(self.rc.strict_json(value.record_json)['result'], committed[0])
        self.assertEqual(before, {t: self.rows(t) for t in before})

    def test_rehashed_full_plan_changes_fail_original_compiler_before_reservation(self):
        original = self.plan; inputs = self.inputs
        changed = copy.deepcopy(original); changed['settings']['foreign'] = 'unadmitted'
        self.plan = changed; self.inputs = {**inputs, 'plan': self.core.artifact(self.f.repo, changed)}
        try:
            with self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        finally: self.plan, self.inputs = original, inputs
        self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('reservations'), [])

    def test_owned_sqlite_loss_restore_keeps_original_checkpoint_and_all_rows(self):
        value = self.claim()
        schema = [tuple(row) for row in self.ledger.db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name')]
        saved = {row[0]: self.rows(row[0]) for row in self.ledger.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()}
        backup = self.f.base / 'actual-sqlite-backup.db'
        with sqlite3.connect(backup) as destination: self.ledger.db.backup(destination)
        path = self.core.ledger_path(self.core.state_directory(self.f.repo), self.plan['logical_run'])
        self.ledger.close()
        path.unlink(); self.assertFalse(path.exists())
        import shutil
        shutil.copyfile(backup, path); path.chmod(0o600)
        replay = self.checkpoint()
        self.assertEqual(replay.record_json, value.record_json)
        self.ledger = self.core.Ledger(self.f.repo, self.plan['logical_run'], read_only=True)
        self.assertEqual(saved, {name: self.rows(name) for name in saved})
        self.assertEqual(schema, [tuple(row) for row in self.ledger.db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name')])

    def test_sibling_or_verifier_cannot_consume_selected_initial_capsule(self):
        original = self.inputs
        for task in self.plan['tasks']:
            if task['id'] == original['task']: continue
            self.inputs = {**original, 'task': task['id']}
            with self.subTest(task=task['id']), self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
            self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('reservations'), [])
        self.inputs = original

    def test_rehashed_receipt_cannot_replace_actual_original_assignment(self):
        value = self.claim(); record = self.rc.strict_json(value.record_json)
        operation = self.rows('operations')[0]
        changed = copy.deepcopy(record); changed['result']['task_input']['settings']['foreign'] = 'value'
        reference = self.core.artifact(self.f.repo, changed)
        with self.ledger.transaction():
            self.ledger.db.execute('UPDATE operations SET result=? WHERE id=?', (reference, operation['id']))
        before = {t: self.rows(t) for t in ('claims', 'reservations', 'review_rounds', 'operations')}
        with self.assertRaises(self.rc.RuntimeUnavailable): self.checkpoint()
        self.assertEqual(before, {t: self.rows(t) for t in before})

    def test_expired_original_caller_end_refuses_before_source_rpc(self):
        self.port._caller_end_ns = 1
        with patch.object(self.rc, '_rpc', side_effect=AssertionError('expired original caller RPC')):
            with self.assertRaises(self.rc.RuntimeUnavailable):
                self.module.claim(self.port, self.f.repo, self.f.transport.context['request'], self.ledger,
                    self.plan, self.inputs, provider=self.provider, _actions_root=self.f.actions)
        self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('reservations'), [])

    def test_legitimate_owner_recovery_retains_original_receipt_and_budget(self):
        value = self.claim(); record = self.rc.strict_json(value.record_json)
        before = {t: self.rows(t) for t in ('claims', 'reservations', 'review_rounds', 'operations')}
        self.port._owner = {**self.port._owner, 'generation': self.port._owner['generation'] + 1}
        self.f.proof_v2['current_run']['runtime_owner'] = copy.deepcopy(self.port._owner)
        replay = self.checkpoint()
        self.assertEqual(replay.record_json, value.record_json)
        self.assertLess(record['source']['current_run']['runtime_owner']['generation'], self.port._owner['generation'])
        self.assertEqual(before, {t: self.rows(t) for t in before})

    def test_only_exact_intent_can_enter_existing_app_slot(self):
        task = self.module.app._task(self.plan, self.inputs['task'])
        for forged in ({'task': task}, object()):
            with self.assertRaises(ValueError): self.module.app.prepare_claim(self.f.repo,
                self.provider, self.ledger, self.plan, self.inputs, _ordinary_claim=forged)
        with self.assertRaises(ValueError): self.module._Intent(None, self.f.repo, self.ledger,
            self.plan, task, self.inputs, {}, 'operation', 'identity', 'reference')
        self.assertEqual(self.rows('claims'), [])


    def test_same_run_foreign_database_and_relabelled_ledger_root_refuse_before_observation(self):
        foreign = self.f.base / 'foreign-workspace'; foreign.mkdir()
        foreign_state = self.f.base / 'foreign-application-state'; foreign_state.mkdir(mode=0o700)
        with patch.dict(os.environ, CF_WORKFLOWS_STATE=str(foreign_state)):
            other = self.core.Ledger(foreign, self.plan['logical_run'], self.plan['pr']['url'])
        self.addCleanup(other.close)
        for owner in (foreign, self.f.repo):
            other.root = owner
            with self.subTest(root=str(owner)), patch.object(self.rc, '_rpc',
                    side_effect=AssertionError('foreign ledger source RPC')):
                with self.assertRaises(self.rc.RuntimeUnavailable):
                    self.module.claim(self.port, self.f.repo, self.f.transport.context['request'], other,
                        self.plan, self.inputs, provider=self.provider, _actions_root=self.f.actions)
            for table in ('claims', 'reservations', 'review_rounds', 'operations'):
                self.assertEqual(other.db.execute('SELECT count(*) FROM '+table).fetchone()[0], 0)
        self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('reservations'), [])



    def test_original_transaction_rechecks_database_owner_after_preinsert_observation(self):
        foreign = self.f.base / 'foreign-preinsert-root'; foreign.mkdir()
        changed = []
        def retarget(d, q, e):
            result = self.rpc(d, q, e)
            if q['operation'] == 'get_current_run' and self.ledger.db.in_transaction and not self.rows('operations'):
                self.ledger.root = foreign; changed.append(True)
            return result
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim(retarget)
        self.assertTrue(changed)
        self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('review_rounds'), [])
        self.assertEqual(self.rows('operations'), []); self.assertEqual(len(self.rows('reservations')), 1)



class SourceInverse(unittest.TestCase):
    def test_exact_old_app_and_selected_inspector_inverse_and_ordinary_bytes(self):
        import json
        root = Path(__file__).parents[1]
        expected = json.loads((root / 'tests/fixtures/selected_original_claim/inverses.json').read_bytes())
        prefix = root / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix'
        from selected_current_claim_inverse import check as current_inverse
        returned = []
        def mounted_original():
            # Compose the reviewed whole-body factor before applying the older
            # immutable-byte witness; never replace the historical checksum.
            current_inverse(self)
            saved = json.loads((root / 'tests/fixtures/selected_current_claim/inverses.json').read_bytes())
            raw = saved['originals']['selected_mounted_inputs.py'].encode()
            returned.append(raw)
            return raw
        mounted = mounted_original()
        read_text = Path.read_text
        def injured(path, *args, **kwargs):
            text = read_text(path, *args, **kwargs)
            if path == prefix / 'selected_mounted_inputs.py':
                guard = '_claim_port(self.port); mount._live(self.deadline)'
                self.assertEqual(text.count(guard), 1)
                return text.replace(guard, '_claim_port(self.port); mount._live(self.deadline + 1)')
            return text
        with patch.object(Path, 'read_text', injured):
            with self.assertRaises(AssertionError): mounted_original()
        self.assertEqual(len(returned), 1)  # Injury refused before fallback bytes.
        old = """        from . import ordinary_claim
        ordinary = ordinary_claim._validate(_ordinary_claim, root, ledger, plan, task, inputs)"""
        new = """        from . import ordinary_claim, selected_claim
        if type(_ordinary_claim) is selected_claim._Intent:
            ordinary = selected_claim._validate(_ordinary_claim, root, ledger, plan, task, inputs)
        else:
            ordinary = ordinary_claim._validate(_ordinary_claim, root, ledger, plan, task, inputs)"""
        for name, row in expected['files'].items():
            raw = (prefix / name).read_bytes()
            if name == 'app.py':
                native_bytes = (root / 'tests/fixtures/selected_current_applied_inverse.json').read_bytes()
                self.assertEqual(hashlib.sha256(native_bytes).hexdigest(), '69cfaff074e64a3823f5b3bcf24dd7fbe7c17db0771c856d66f7607ca6c01e28')
                native = json.loads(native_bytes)
                self.assertEqual(raw.count(native['new_dispatch'].encode()), 1)
                raw = raw.replace(native['new_dispatch'].encode(), native['old_dispatch'].encode())
                self.assertEqual(hashlib.sha256(raw).hexdigest(), native['original_module_sha256'])
                self.assertEqual(raw.count(new.encode()), 1); raw = raw.replace(new.encode(), old.encode())
            elif name == 'selected_runtime.py': raw = raw[:row['bytes']]
            elif name == 'selected_mounted_inputs.py': raw = mounted
            self.assertEqual(len(raw), row['bytes'], name)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), row['sha256'], name)
