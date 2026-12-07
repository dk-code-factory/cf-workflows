"""Genuine current producer/compiler/SQLite; engine RPC/kernel mount SCRIPTED.

Paired module-local monotonic coordinates isolate source guards from fixture
setup latency, retaining original5s carrier/2s reader and explicit expiry. They
are not a physical timing, mount, semantic-provider or native-execution proof.
"""
import base64
from contextlib import contextmanager
import copy
import hashlib
import importlib
import os
from pathlib import Path
import shutil
import sqlite3
import time
import traceback
import unittest
from unittest.mock import patch

import test_selected_current_inputs as producer_fixture
import test_selected_original_claim as old_claim_fixture
from test_selected_input_capsule import SelectedCapsule
from test_selected_mounted_inputs import SelectedMountedInputs
from test_retained_source_mount import MountedReader
from test_controlled_runtime import ControlledReader
from test_native_control_projection import ProjectionSource
from test_dk_pr_fix import git


class _Clock:
    def __init__(self): self.now = time.monotonic()
    def monotonic(self): return self.now
    def monotonic_ns(self): return int(self.now * 1_000_000_000)
    def __getattr__(self, name): return getattr(time, name)


class CurrentClaim(unittest.TestCase):
    def setUp(self):
        self.f = producer_fixture.CurrentInputs('runTest'); self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def setup_current(self, provider=None, child=False):
        f = self.f
        if provider is not None: f.configure(provider, child=child,
            arguments='Read literal <rules>.' if not child else '')
        _, publication, _ = f.canonical_capsule(child=child)
        f.source = Path(publication['root']); f.module = producer_fixture.capsule._consumer(); f.rc = f.module.rc
        f.capsule = lambda: publication
        _, old, _ = SelectedCapsule.captured(f)
        inventory = {r['path']: r for r in old['source_manifest']['entries']}
        mounted = f.module.native_controls._files(f.actions)
        f.full = {r['source_path']: (inventory[r['source_path']]['mode'], mounted[r['mount_path']][1])
                  for r in old['helper_capture']['aliases']}
        f.full.update({r['path']: (inventory[r['path']]['mode'], base64.b64decode(r['data'])) for r in old['sources']})
        f.proof_v2 = {k: copy.deepcopy(v) for k, v in old.items() if k != 'sources'}
        f.proof_v2.update(version=2, kind='helper-source-mount-v2', source_mount={'version': 2,
            'mount_root': '/engine-captured-source', 'origin_run_id': old['current_run']['root_run_id'],
            'bundle_id': old['source_manifest']['id'], 'mapping': 'identity-relative-v1',
            'owner_mapping': {'version': 1, 'kind': 'local-podman-keepid-engine-owner-v1', 'uid': os.getuid(), 'gid': os.getgid()}})
        f.root = MountedReader.tree(f); f.calls = []
        for args in (('config', 'user.email', 'fixture@example.invalid'), ('config', 'user.name', 'Fixture'),
                     ('add', '.'), ('commit', '-q', '-m', 'Current selected source')): git(f.repo, *args)
        _, _, controls, _ = ProjectionSource.helpers(self, f.source)
        self.module = importlib.import_module(controls.__package__ + '.selected_current_claim')
        self.original = self.module.original; self.rc = self.module.rc; self.core = self.original.core
        f.rc = self.rc
        f.reader = self.module.source.mount
        self.clock = _Clock()
        issue_deadline = importlib.import_module(controls.__package__ + '.issue_deadline')
        for module in (self.rc, self.original.capture, self.core, issue_deadline):
            clock = patch.object(module, 'time', self.clock); clock.start(); self.addCleanup(clock.stop)
        # Original5s carrier, sampled only after setup and under the same paired
        # clock used by the reader; no source or physical timeout is enlarged.
        import test_controlled_runtime
        with patch.object(test_controlled_runtime, 'time', self.clock): self.port = ControlledReader.port(f)
        self.base, self.capsule = self.module.source.source._parse_family(
            self.module.source.source._CURRENT, self.original.native_controls._files(f.source))
        self.contract, self.selected = self.original.selected_runtime.selected_source.validate(self.base)
        self.request = copy.deepcopy(self.capsule['original']['workflow_projection']['request_document'])
        self.controls = {k: copy.deepcopy(v) for k, v in self.contract['inputs'].items()
            if k != 'request' and (not k.startswith('supplied_') or k == 'supplied_bindings')}
        state = f.base / 'application-state'; state.mkdir(mode=0o700)
        env = patch.dict(os.environ, CF_WORKFLOWS_STATE=str(state)); env.start(); self.addCleanup(env.stop)
        self.provider = self.original.capture.GitHub(f.repo)
        pr = self.original.capture.identity(self.request['pr']); head = git(f.repo, 'rev-parse', 'HEAD')
        metadata = {'html_url': pr['url'], 'number': pr['number'], 'state': 'open', 'merged': False, 'draft': False,
            'title': 'Current original fixture', 'body': 'SCRIPTED remote.', 'user': {'id': 1, 'login': 'fixture-owner'},
            'head': {'sha': head, 'ref': 'fixture-head', 'repo': {'full_name': pr['owner'] + '/' + pr['name']}},
            'base': {'sha': head, 'ref': 'fixture-base', 'repo': {'full_name': pr['owner'] + '/' + pr['name']}}}
        route = 'repos/' + pr['owner'] + '/' + pr['name'] + '/pulls/' + str(pr['number'])
        def remote(method, path, payload=None):
            if path == route: return copy.deepcopy(metadata)
            if path == 'user': return {'id': 1, 'login': 'fixture-owner'}
            if path == 'graphql': return {'data': {'repository': {'pullRequest': {'reviewThreads': {
                'nodes': [], 'totalCount': 0, 'pageInfo': {'hasNextPage': False, 'endCursor': None}}}}}}
            return []
        seam = patch.object(self.provider, 'request', side_effect=remote); seam.start(); self.addCleanup(seam.stop)
        definitions = {r: self.base['workflows/agents/' + r + '.yaml'][1] for r in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
        result = self.original.prepare.prepare(f.repo, self.request, self.controls,
            self.port._context['execution_fingerprint'], self.provider, definitions=definitions)
        self.plan = self.core.read_artifact(f.repo, result['plan'])
        self.inputs = {'plan': result['plan'], 'task': self.selected[0]['id'], 'turns': self.plan['turns'], 'payload': {},
            '_operation': self.core.digest([self.plan['logical_run'], 'claim', self.port._context['operation_key']])}
        self.ledger = self.core.Ledger(f.repo, self.plan['logical_run'], self.plan['pr']['url']); self.addCleanup(self.ledger.close)

    def evidence(self, query):
        # Reuse the original exact structural wire builder, then set only the
        # current capsule-derived profile/role/declared child controls.
        held = self.module; self.module = self.original
        try: value = old_claim_fixture.SelectedOriginalClaim.evidence(self, query)
        finally: self.module = held
        controls = value['controls']; original = self.capsule['original']
        prepared = original['prepared']; role, provider = next(iter(prepared['runtime']['providers'].items()))
        controls['selected_role'] = role
        controls['selected_runtime'] = original['source_proposal']['structural']['component_report']['selected_runtime']
        skill = controls['selected_skill']; skill['profile'] = prepared['profiles'][role][0]
        task = self.original.app._task(self.plan, self.inputs['task'])
        delivery = query['component']['inputs']
        projection = self.original.selected_runtime.project(self.contract, self.selected, self.plan, task,
            delivery['task_input'], {k: delivery[k] for k in ('plan', 'claim', 'mode', 'definition', 'agent',
                'prompt', 'task_input', 'round', 'publication', 'turns')}, self.inputs)
        child = bool(projection['selection']['children'])
        skill.update(arguments_digest=self.rc._digest(self.original.selected_runtime._PLAN_DOMAIN,
            self.rc.go_json(projection['selection']['arguments'])), effective_parent_tools=['Read'] if child else [],
            resolved_effort='high' if child else '', continuation_requires_evidence=child or provider == 'codex-app-server')
        controls['effective_controls']['native_tools'] = ['Read'] if child else []
        return value

    def rpc(self, descriptor, query, end):
        self.f.calls.append((query['operation'], end))
        if query['operation'] == 'inspect_selected_component_controls_v1': return self.evidence(query)
        return copy.deepcopy(self.f.proof_v2 if query['operation'] == 'get_current_source_mount_v2' else self.f.proof_v2['current_run'])

    @contextmanager
    def observed(self, rpc=None):
        require = self.rc._require
        def checked(condition):
            if not condition: print('CURRENT_CLAIM_REFUSAL', ''.join(traceback.format_stack(limit=8)), file=__import__('sys').stderr)
            return require(condition)
        with patch.object(self.f.reader, '_capture', side_effect=lambda inv, owner, end:
                MountedReader.held(self.f, self.f.root, inv, owner, end)), patch.object(self.rc, '_rpc', side_effect=rpc or self.rpc), \
                patch.object(self.rc, '_require', side_effect=checked):
            yield

    def claim(self, rpc=None):
        with self.observed(rpc):
            return self.module.claim(self.port, self.f.repo, self.f.transport.context['request'],
                self.ledger, self.plan, self.inputs, provider=self.provider, _actions_root=self.f.actions)

    def checkpoint(self, rpc=None):
        with self.observed(rpc):
            return self.module.checkpoint(self.port, self.f.repo, self.f.transport.context['request'],
                self.inputs, _actions_root=self.f.actions)

    def rows(self, name): return [dict(r) for r in self.ledger.db.execute('SELECT * FROM ' + name + ' ORDER BY rowid')]

    def positive(self):
        value = self.claim(); record = self.rc.strict_json(value.record_json)
        self.assertIs(type(value), self.module.CurrentSelectedClaim)
        self.assertEqual(record['kind'], 'cf-selected-current-claimed-delivery-v1')
        self.assertEqual(self.rows('operations')[0]['kind'], 'selected-current-claim-source-v1')
        self.assertEqual([len(self.rows(t)) for t in ('claims', 'review_rounds', 'reservations', 'operations', 'accepted_reports')], [1, 1, 1, 1, 0])
        self.assertEqual(record['applied_evidence'], 'required-before-acceptance')
        self.assertEqual(record['result']['task_input'], self.core.read_artifact(self.f.repo, self.rows('claims')[0]['assignment']))
        self.assertEqual(len({end for _, end in self.f.calls}), 1)
        self.assertEqual(self.f.calls[0][1], self.clock.now + 2)
        self.assertEqual(len(self.f.engine.started), 1)  # canonical skill-free semantic validator only
        return value

    def test_current_codex_canonical_producer_compiler_and_original_sql(self):
        self.setup_current(); self.positive()

    def test_current_claude_local_canonical_literal_arguments_and_original_sql(self):
        self.setup_current(producer_fixture.admission.CLAUDE_PROVIDER); self.positive()
        self.assertEqual(self.contract['resolved_skills']['lint-skill']['arguments'], 'Read literal <rules>.')

    def test_current_declared_read_child_has_source_contract_without_execution_credit(self):
        self.setup_current(producer_fixture.admission.CLAUDE_PROVIDER, child=True); self.positive()
        self.assertEqual(self.contract['sessions']['verification']['skills'], [])
        self.assertTrue(self.selected[0]['selection']['children'])

    def test_old_entry_and_parser_refuse_current_capsule_and_new_type_constructor_is_closed(self):
        self.setup_current()
        with self.observed(), self.assertRaises(self.rc.RuntimeUnavailable):
            self.original.claim(self.port, self.f.repo, self.f.transport.context['request'], self.ledger,
                self.plan, self.inputs, provider=self.provider, _actions_root=self.f.actions)
        with self.assertRaises(self.rc.RuntimeUnavailable): self.module.CurrentSelectedClaim({}, False)
        with self.assertRaises(ValueError): self.original.app.prepare_claim(self.f.repo, self.provider,
            self.ledger, self.plan, self.inputs, _ordinary_claim={})
        self.assertEqual(self.rows('claims'), [])

    def test_current_role_provider_tuple_cannot_switch_to_other_self_consistent_current_profile(self):
        self.setup_current(); original = self.evidence
        def switched(q):
            value = original(q); c = value['controls']; c['selected_runtime'] = 'claude-sdk@0.3.334'
            c['selected_skill'].update(profile='claude-sdk@0.3.334/local-skill-v1', continuation_requires_evidence=False)
            return value
        self.evidence = switched
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        self.assertEqual(self.rows('reservations'), [])

    def test_changed_raw_request_or_current_source_owner_refuses_before_claim(self):
        self.setup_current(); raw = copy.deepcopy(self.f.transport.context['request'])
        self.f.transport.context['request']['inputs']['request']['instructions'] += ' foreign'
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        self.f.transport.context['request'] = raw
        def stale(d, q, e):
            value = self.rpc(d, q, e)
            if q['operation'] == 'get_current_run' and len(self.f.calls) > 2: value['runtime_owner']['generation'] += 1
            return value
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim(stale)
        self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('reservations'), [])

    def test_genuine_compiler_mismatch_refuses_before_reservation(self):
        self.setup_current(); self.plan['settings']['foreign'] = 'not admitted'
        self.inputs['plan'] = self.core.artifact(self.f.repo, self.plan)
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('reservations'), [])

    def test_sibling_or_verifier_cannot_consume_selected_current_capsule(self):
        self.setup_current(); selected = self.inputs['task']
        for task in self.plan['tasks']:
            if task['id'] == selected: continue
            self.inputs['task'] = task['id']
            with self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        self.assertEqual(self.rows('reservations'), [])

    def test_real_receipt_insert_failure_rolls_back_claim_and_round_preserving_original_reservation(self):
        self.setup_current()
        self.ledger.db.execute("CREATE TEMP TRIGGER fail_current BEFORE INSERT ON operations WHEN NEW.kind='selected-current-claim-source-v1' BEGIN SELECT RAISE(ABORT,'actual current receipt injury'); END")
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        for table in ('claims', 'review_rounds', 'operations'): self.assertEqual(self.rows(table), [])
        self.assertEqual(len(self.rows('reservations')), 1)

    def test_foreign_actual_database_and_relabelled_root_refuse_before_source(self):
        self.setup_current(); foreign = self.f.base / 'foreign'; foreign.mkdir()
        foreign_state = self.f.base / 'foreign-state'; foreign_state.mkdir()
        with patch.dict(os.environ, CF_WORKFLOWS_STATE=str(foreign_state)):
            other = self.core.Ledger(foreign, self.plan['logical_run'], self.plan['pr']['url'])
        self.addCleanup(other.close)
        for root in (foreign, self.f.repo):
            other.root = root
            with patch.object(self.rc, '_rpc', side_effect=AssertionError('foreign source RPC')):
                with self.assertRaises(self.rc.RuntimeUnavailable): self.module.claim(self.port, self.f.repo,
                    self.f.transport.context['request'], other, self.plan, self.inputs, provider=self.provider, _actions_root=self.f.actions)
            self.assertEqual(other.db.execute('SELECT count(*) FROM reservations').fetchone()[0], 0)

    def test_original_transaction_rechecks_target_after_preinsert_observation(self):
        self.setup_current(); foreign = self.f.base / 'retarget'; foreign.mkdir(); changed = []
        def retarget(d, q, e):
            value = self.rpc(d, q, e)
            if q['operation'] == 'get_current_run' and self.ledger.db.in_transaction and not self.rows('operations'):
                self.ledger.root = foreign; changed.append(True)
            return value
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim(retarget)
        self.assertTrue(changed)
        for table in ('claims', 'review_rounds', 'operations'): self.assertEqual(self.rows(table), [])
        self.assertEqual(len(self.rows('reservations')), 1)

    def test_current_source_observation_cannot_retarget_ledger_before_compiler_or_artifact_effect(self):
        self.setup_current(); foreign = self.f.base / 'source-retarget'; foreign.mkdir()
        other = self.core.Ledger(self.f.repo, self.plan['logical_run'], self.plan['pr']['url']); self.addCleanup(other.close)
        original_root, original_db = self.ledger.root, self.ledger.db
        for injury in ('root', 'connection'):
            changed = []
            def retarget(d, q, e):
                value = self.rpc(d, q, e)
                if q['operation'] == 'get_current_run' and not changed:
                    if injury == 'root': self.ledger.root = foreign
                    else: self.ledger.db = other.db
                    changed.append(True)
                return value
            try:
                with patch.object(self.original.prepare, 'prepare', side_effect=AssertionError('retargeted compiler')), \
                        patch.object(self.core, 'artifact', side_effect=AssertionError('retargeted artifact')):
                    with self.assertRaises(self.rc.RuntimeUnavailable): self.claim(retarget)
                self.assertTrue(changed)
            finally: self.ledger.root, self.ledger.db = original_root, original_db
            for table in ('claims', 'reservations', 'review_rounds', 'operations'): self.assertEqual(self.rows(table), [])

    def test_context_constructor_and_inspector_reject_foreign_types_and_subclasses_before_rpc(self):
        root = Path(__file__).parents[1] / 'cf_workflows/workflows/dk-pr-fix'
        _, _, controls, _ = ProjectionSource.helpers(self, root)
        current = importlib.import_module(controls.__package__ + '.selected_current_mounted_inputs')
        old = current.source
        runtime = importlib.import_module(controls.__package__ + '.selected_runtime')
        class Subclass(current.CurrentSelectedMountedInputContext): pass
        class OldSubclass(old.SelectedMountedInputContext): pass
        with patch.object(current.rc, '_rpc', side_effect=AssertionError('foreign context RPC')):
            for value in ({}, object(), object.__new__(Subclass), object.__new__(OldSubclass)):
                with self.assertRaises(current.rc.RuntimeUnavailable): old._family(value)
                with self.assertRaises(current.rc.RuntimeUnavailable): runtime.inspect_current_mounted(None, value, None, None, None, None, None)
            with self.assertRaises(current.rc.RuntimeUnavailable): current.CurrentSelectedMountedInputContext(None, None, None, None, None, None)
            with self.assertRaises(current.rc.RuntimeUnavailable): runtime.inspect_mounted(None,
                object.__new__(current.CurrentSelectedMountedInputContext), None, None, None, None, None)

    def test_original_end_expiry_before_rpc_and_inside_transaction_cannot_renew(self):
        self.setup_current(); saved = self.clock.now; self.clock.now += 5
        with patch.object(self.rc, '_rpc', side_effect=AssertionError('expired source')):
            with self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        self.clock.now = saved
        def expire(d, q, e):
            value = self.rpc(d, q, e)
            if self.ledger.db.in_transaction: self.clock.now = e
            return value
        with self.assertRaises((self.rc.RuntimeUnavailable, TimeoutError)): self.claim(expire)
        self.assertEqual(self.rows('claims'), []); self.assertEqual(self.rows('operations'), [])

    def test_lost_committed_ack_replays_exact_current_receipt_without_second_app_or_reserve(self):
        self.setup_current(); original = self.original.app.prepare_claim; committed = []
        def lost(*a, **k):
            result = original(*a, **k); committed.append(result); raise OSError('lost actual COMMIT response')
        with patch.object(self.original.app, 'prepare_claim', side_effect=lost), self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        before = {t: self.rows(t) for t in ('claims', 'review_rounds', 'reservations', 'operations')}
        with patch.object(self.original.app, 'prepare_claim', side_effect=AssertionError('replayed app')), \
                patch.object(self.core.Ledger, 'reserve', side_effect=AssertionError('replayed reserve')):
            result = self.checkpoint()
        self.assertTrue(result.reentry); self.assertEqual(self.rc.strict_json(result.record_json)['result'], committed[0])
        self.assertEqual(before, {t: self.rows(t) for t in before})

    def checkpoint_plan_observation(self, injury, *, old_extra=False):
        self.setup_current(); value = self.claim()
        path = self.core.state_directory(self.f.repo) / self.inputs['plan']
        raw = path.read_bytes(); kernel = self.original._checkpoint_context
        before = {t: self.rows(t) for t in ('claims', 'review_rounds', 'reservations', 'operations')}
        def observe(injury):
            changed = []
            def rpc(d, q, end):
                result = self.rpc(d, q, end)
                if q['operation'] == 'get_current_run' and not changed:
                    if injury == 'remove': path.unlink()
                    else: path.write_bytes(b'{"changed-after-initial-validation":true}')
                    changed.append(True)
                return result
            return rpc, changed
        def old_extra_read(context, port, root, plan, inputs):
            # Exact rejected additional observation from c279, not a hash bypass.
            plan = self.core.read_artifact(root, inputs['plan'])
            return kernel(context, port, root, plan, inputs)
        try:
            rpc, changed = observe(injury)
            if old_extra:
                with patch.object(self.original, '_checkpoint_context', side_effect=old_extra_read):
                    with self.assertRaises(self.rc.RuntimeUnavailable): self.checkpoint(rpc)
            else:
                with patch.object(self.original.app, 'prepare_claim', side_effect=AssertionError('checkpoint app')), \
                        patch.object(self.core.Ledger, 'reserve', side_effect=AssertionError('checkpoint reserve')):
                    result = self.checkpoint(rpc)
                self.assertTrue(result.reentry)
                self.assertEqual(result.record_json, value.record_json)
            self.assertTrue(changed)
            self.assertEqual(before, {t: self.rows(t) for t in before})
        finally: path.write_bytes(raw)

    def test_checkpoint_keeps_validated_plan_when_source_observation_removes_plan_file(self):
        self.checkpoint_plan_observation('remove')

    def test_checkpoint_keeps_validated_plan_when_source_observation_replaces_plan_file(self):
        self.checkpoint_plan_observation('replace')

    def test_old_extra_plan_read_refuses_when_source_observation_removes_plan_file(self):
        self.checkpoint_plan_observation('remove', old_extra=True)

    def test_old_extra_plan_read_refuses_when_source_observation_replaces_plan_file(self):
        self.checkpoint_plan_observation('replace', old_extra=True)

    def test_legitimate_owner_restore_retains_original_current_receipt_bytes(self):
        self.setup_current(); value = self.claim()
        self.port._owner = {**self.port._owner, 'generation': self.port._owner['generation'] + 1}
        self.f.proof_v2['current_run']['runtime_owner'] = copy.deepcopy(self.port._owner)
        self.assertEqual(self.checkpoint().record_json, value.record_json)

    def test_owned_sqlite_loss_restore_keeps_all_original_rows_and_current_receipt(self):
        self.setup_current(); value = self.claim()
        schema = [tuple(r) for r in self.ledger.db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name')]
        saved = {r[0]: self.rows(r[0]) for r in self.ledger.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()}
        backup = self.f.base / 'actual-current-backup.db'
        with sqlite3.connect(backup) as destination: self.ledger.db.backup(destination)
        path = self.core.ledger_path(self.core.state_directory(self.f.repo), self.plan['logical_run'])
        self.ledger.close(); path.unlink(); self.assertFalse(path.exists())
        shutil.copyfile(backup, path); path.chmod(0o600)
        self.assertEqual(self.checkpoint().record_json, value.record_json)
        self.ledger = self.core.Ledger(self.f.repo, self.plan['logical_run'], read_only=True)
        self.addCleanup(self.ledger.close)
        self.assertEqual(saved, {name: self.rows(name) for name in saved})
        self.assertEqual(schema, [tuple(r) for r in self.ledger.db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name')])

    def test_partial_or_legacy_receipt_namespace_refuses_without_repair(self):
        self.setup_current(); self.claim(); before = self.rows('reservations')
        self.ledger.db.execute("UPDATE operations SET kind='selected-claim-source-v1'")
        original = self.rows('operations')
        with self.assertRaises(self.rc.RuntimeUnavailable): self.checkpoint()
        self.assertEqual(self.rows('operations'), original); self.assertEqual(self.rows('reservations'), before)

    def test_missing_current_receipt_checkpoint_refuses_without_repair(self):
        self.setup_current(); self.claim(); before = self.rows('reservations')
        self.ledger.db.execute('DELETE FROM operations')
        with self.assertRaises(self.rc.RuntimeUnavailable): self.checkpoint()
        self.assertEqual(self.rows('operations'), []); self.assertEqual(self.rows('reservations'), before)

    def test_missing_current_receipt_claim_refuses_without_repair(self):
        self.setup_current(); self.claim(); before = self.rows('reservations')
        self.ledger.db.execute('DELETE FROM operations')
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        self.assertEqual(self.rows('operations'), []); self.assertEqual(self.rows('reservations'), before)

    def test_actual_captured_file_replacement_refuses_without_repair(self):
        self.setup_current(); path = self.f.root / 'workflows/helpers/prfix/selected_current_input_capsule.json'
        old = path.read_bytes(); path.chmod(0o644); path.write_bytes(old + b' '); path.chmod(0o444)
        with self.assertRaises(self.rc.RuntimeUnavailable): self.claim()
        self.assertEqual(path.read_bytes(), old + b' '); self.assertEqual(self.rows('claims'), [])

    def test_whole_original_modules_have_exact_closed_factor_inverse(self):
        from selected_current_claim_inverse import check
        check(self)
