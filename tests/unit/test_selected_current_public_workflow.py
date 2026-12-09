"""Real canonical current producer/journal, SCRIPTED workflow port only.

The port never returns a completed application result. Actual public controller,
mounted helpers, native protocols and independent FIX verification are separate
mandatory composed cases, not established by these source controls.
"""
import copy
import hashlib
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from cf_workflows import (admission, derived_package, installed_admission,
    installed_current_selected_workflow as current, installed_plans, installed_workflows,
    selected_current_workflow_state as state)
from cf_workflows import recovery, installed_recovery
from test_installed_plans import report
from test_installed_selected_semantics import ScriptedPort
from test_selected_current_inputs import CurrentInputs


class WorkflowPort(ScriptedPort):
    def __init__(self, case):
        super().__init__(case.f.install, case.f.repo)
        self.case = case
        self.workflow_starts, self.workflow_reads = [], []
        self.lost_workflow_ack = False
        self.workflow_found = True
        self.alter_pure = lambda value: None
        self.alter_configured = lambda value: None
        self.alter_result = lambda value: None

    def inspect_workflow_pure_v1(self, *, workflow):
        scope = workflow['intent']['scope']
        role, provider = next(iter(self.case.f.deployment['agents'].items()))
        value = report(selected_role=role,
            selected_runtime='codex-app-server@0.173.0' if provider['provider'] == admission.CODEX_PROVIDER
                else 'claude-sdk@0.3.334',
            original_package_digest=scope['original_digest'], derived_package_digest=workflow['intent']['derived_digest'],
            host_digest=scope['host_digest'], request_digest=scope['request_digest'],
            workspace_digest=hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            config_sha256=hashlib.sha256((self.repository/'agents.yml').read_bytes()).hexdigest(),
            inputs_digest=installed_plans.inputs_digest(workflow['intent']['inputs']))
        value['identity'] = admission.digest(value)
        self.alter_pure(value)
        return value

    def inspect_workflow(self, *, workflow):
        saved = derived_package.read(self.case.journal())
        assert saved['state'] == 'prepared'
        pure = self.inspect_workflow_pure_v1(workflow=workflow)
        value = {'version': 1, 'bound': True, 'pending': True, 'admitted': False,
            'selection_binding': 'actual-configured-runner', 'selected_role': pure['selected_role'],
            'selected_runtime': pure['selected_runtime'], 'identity': '4'*64}
        self.alter_configured(value)
        return value

    def projection(self, workflow):
        scope = workflow['intent']['scope']
        return {'version': 1, 'run_id': '5'*32, 'status': 'running',
            'package': self.package_identity(root=workflow['intent']['derived_root']),
            'provenance': {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
                'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
                'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
                'skill': 'dk-pr-fix', 'purpose': 'workflow'}}

    def start_workflow(self, *, workflow):
        saved = derived_package.read(self.case.journal())
        assert saved['state'] == 'attempted' and saved['workflow'] == workflow
        state.validate(saved, self.case.retained(), self.case.context)
        reference = workflow['intent']['inputs']['request']
        assert any(self.case.home.rglob(Path(reference).name))
        self.workflow_starts.append(copy.deepcopy(workflow))
        if self.lost_workflow_ack:
            raise OSError('lost genuine start acknowledgement')
        return self.projection(workflow)

    def lookup_workflow(self, *, workflow):
        self.workflow_reads.append(copy.deepcopy(workflow))
        assert self.workflow_starts and workflow == self.workflow_starts[0]
        return {'found': True, 'retained': self.projection(workflow)} if self.workflow_found else {'found': False}

    def read_workflow_result(self, *, workflow, run_id):
        assert run_id == '5'*32
        value = {'version': 1, 'workflow': self.projection(workflow),
            'plan_identity': workflow['expected_identity'], 'terminal': False, 'succeeded': False, 'ready': False}
        self.alter_result(value)
        return value

    def read_workflow_gates(self, *, workflow, run_id):
        return {'version': 1, 'session': self.projection(workflow),
            'plan_identity': workflow['expected_identity'], 'gates': []}


class CurrentSelectedPublic(unittest.TestCase):
    def setUp(self):
        self.f = CurrentInputs('runTest'); self.f.setUp(); self.addCleanup(self.f.doCleanups)

    def setup(self, child=False, phase='run'):
        self.f.configure(admission.CLAUDE_PROVIDER if child else admission.CODEX_PROVIDER, child=child)
        # Public ingress resolves supplied resources through its authenticated
        # repository root; private Fixture roots are not public declarations.
        shutil.copytree(self.f.skills_root / "lint", self.f.repo / "supplied/lint")
        for selected in self.f.invocation["skills"]:
            selected.update(root="repository", path="supplied/lint")
        self.home = self.f.base/'public-state'
        env = patch.dict(os.environ, XDG_STATE_HOME=str(self.home)); env.start(); self.addCleanup(env.stop)
        self.engine = WorkflowPort(self)
        self.engine.mutate_component = self.f.component
        self.f.engine = self.engine
        scope = copy.deepcopy(self.f.transport.context['scope'])
        scope['version'] = 1
        raw = {'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': phase,
            **{k: copy.deepcopy(v) for k,v in self.f.arguments().items()
                if k in ('request', 'configuration', 'invocation', 'deployment')}}
        self.context = {'version': 1, 'skill': 'dk-pr-fix', 'scope': scope,
            'package_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
            'request': {'inputs': raw}, 'caller_deadline': {'version': 1,
                'clock': 'linux-clock-monotonic-v1', 'end_ns': time.monotonic_ns()+60_000_000_000,
                'scope': copy.deepcopy(scope)}}

    def retained(self):
        key = admission.digest({'workspace': str(self.f.repo), 'request_id': self.context['scope']['request_id'],
                                'skill': 'dk-pr-fix'})
        return self.home/'cf-workflows/installed-sessions'/key

    def journal(self):
        return self.retained()/state.DIRECTORY/(self.retained().name+'.json')

    def call(self):
        return installed_admission.dispatch(copy.deepcopy(self.context), self.engine)

    def started(self):
        result = self.call()
        self.assertEqual(result['status'], 'waiting', result)
        self.assertEqual(len(self.engine.workflow_starts), 1)
        self.assertEqual(len(self.engine.started), 1)  # original semantic validator only
        return result

    def test_public_codex_current_producer_stages_before_only_original_start(self):
        self.setup(); self.started()
        saved = derived_package.read(self.journal())
        self.assertEqual(saved['state'], 'attempted')
        _, capsule = state.validate(saved, self.retained(), self.context)
        self.assertEqual(capsule['original']['prepared']['profiles'],
            {'task': ['codex-app-server@0.173.0/local-skill-no-delegation-v1']})
        self.assertEqual(saved['workflow']['intent']['inputs'], capsule['original']['projection']['inputs'])

    def test_public_claude_required_child_uses_original_current_profile(self):
        self.setup(True); self.started()
        _, capsule = state.validate(derived_package.read(self.journal()), self.retained(), self.context)
        self.assertEqual(capsule['original']['prepared']['profiles'],
            {'task': ['claude-sdk@0.3.334/sonnet46-one-read-child-v1']})
        self.assertEqual(len(capsule['original']['sessions']['verification']['skills']), 0)

    def test_lost_start_ack_reenters_only_original_lookup_without_semantic_restart(self):
        self.setup(); self.engine.lost_workflow_ack = True
        self.assertTrue(self.call()['uncertain'])
        original = self.journal().read_bytes(); end = self.context['caller_deadline']['end_ns']
        self.assertEqual(self.call()['run_id'], '5'*32)
        self.assertEqual((len(self.engine.started), len(self.engine.workflow_starts), len(self.engine.workflow_reads)), (1,1,1))
        self.assertEqual(self.journal().read_bytes(), original)
        self.assertEqual(self.context['caller_deadline']['end_ns'], end)

    def test_lost_semantic_start_ack_reconciles_original_before_workflow_start(self):
        self.setup(); self.engine.lost = True
        first = self.call()
        self.assertEqual(first['status'], 'waiting', first)
        self.assertEqual(self.engine.workflow_starts, [])
        self.engine.lost = False
        self.started()
        self.assertTrue(self.engine.looked)
        self.assertTrue(all(session == self.engine.started[0] for session in self.engine.looked))

    def test_running_semantic_result_reconciles_original_before_workflow_start(self):
        self.setup()
        self.engine.mutate_result = lambda value: value.update(ready=False,
            session={**value['session'], 'status': 'running'})
        first = self.call()
        self.assertEqual(first['status'], 'waiting', first)
        self.assertEqual(self.engine.workflow_starts, [])
        self.engine.mutate_result = lambda value: None
        self.started()
        self.assertTrue(self.engine.looked)
        self.assertTrue(all(session == self.engine.started[0] for session in self.engine.looked))

    def test_pending_semantics_restore_reopens_only_the_original_session(self):
        self.setup(); self.engine.lost = True
        self.assertEqual(self.call()['status'], 'waiting')
        original = derived_package.read(self.journal())['semantic_slots']
        end = self.context['caller_deadline']['end_ns']
        backup = self.f.base / 'pending-backup'
        recovery.backup(self.home, backup); recovery.verify(backup)
        shutil.rmtree(self.home); recovery.restore(backup, self.home)
        self.assertEqual(derived_package.read(self.journal())['semantic_slots'], original)
        self.engine.lost = False
        self.started()
        self.assertTrue(self.engine.looked)
        self.assertTrue(all(session == self.engine.started[0] for session in self.engine.looked))
        self.assertEqual(self.context['caller_deadline']['end_ns'], end)

    def test_pending_semantics_missing_original_index_refuses_replacement(self):
        self.setup(); self.engine.lost = True
        self.assertEqual(self.call()['status'], 'waiting')
        (self.retained() / 'semantic/sessions.sqlite3').unlink()
        self.assertEqual(self.call()['status'], 'blocked')
        self.assertEqual(len(self.engine.started), 1)
        self.assertEqual(self.engine.looked, [])
        self.assertEqual(self.engine.workflow_starts, [])

    def test_pending_semantics_changed_session_refuses_before_lookup(self):
        self.setup(); self.engine.lost = True
        self.assertEqual(self.call()['status'], 'waiting')
        record = derived_package.read(self.journal())
        record['semantic_slots'][0]['session']['expected_identity'] = '0' * 64
        derived_package.write(self.journal(), record)
        self.assertEqual(self.call()['status'], 'blocked')
        self.assertEqual(len(self.engine.started), 1)
        self.assertEqual(self.engine.looked, [])
        self.assertEqual(self.engine.workflow_starts, [])

    def test_preparing_interruption_never_restarts_semantics(self):
        self.setup(); self.engine.lost = True
        self.assertEqual(self.call()['status'], 'waiting')
        derived_package.write(self.journal(), state.preparing(self.context))
        self.assertEqual(self.call()['status'], 'blocked')
        self.assertEqual(len(self.engine.started), 1)
        self.assertEqual(self.engine.looked, [])
        self.assertEqual(self.engine.workflow_starts, [])

    def test_missing_result_api_refuses_before_semantics_or_start(self):
        self.setup(); self.engine.read_workflow_result = None
        result = self.call()
        self.assertEqual(result['status'], 'blocked', result)
        self.assertEqual(self.engine.started, [])
        self.assertEqual(self.engine.workflow_starts, [])
        self.assertFalse(self.journal().exists())

    def test_missing_lookup_keeps_unknown_without_replacement(self):
        self.setup(); self.started(); self.engine.workflow_found = False
        self.assertTrue(self.call()['uncertain'])
        self.assertEqual(len(self.engine.workflow_starts), 1)

    def test_partial_original_capsule_loss_refuses_before_lookup(self):
        self.setup(); self.started(); saved = derived_package.read(self.journal())
        Path(saved['capsule_root']).with_suffix('.json').unlink()
        self.assertEqual(self.call()['status'], 'blocked')
        self.assertEqual(self.engine.workflow_reads, [])
        self.assertEqual(len(self.engine.workflow_starts), 1)

    def test_missing_workflow_journal_does_not_rebuild_existing_reservation(self):
        self.setup(); self.started(); self.journal().unlink()
        self.assertEqual(self.call()['status'], 'blocked')
        self.assertEqual(len(self.engine.started), 1)
        self.assertEqual(len(self.engine.workflow_starts), 1)

    def test_foreign_configured_runtime_refuses_before_start(self):
        self.setup(); self.engine.alter_configured = lambda v: v.update(selected_runtime='codex-app-server@0.172.0')
        self.assertEqual(self.call()['status'], 'blocked')
        self.assertEqual(self.engine.workflow_starts, [])

    def test_foreign_full_plan_scope_refuses_before_configured_start(self):
        self.setup(); self.engine.alter_pure = lambda v: v.update(host_digest='0'*64)
        self.assertEqual(self.call()['status'], 'blocked')
        self.assertEqual(self.engine.workflow_starts, [])

    def test_expired_original_caller_refuses_before_journal_or_semantics(self):
        self.setup(); self.context['caller_deadline']['end_ns'] = time.monotonic_ns()-1
        self.assertEqual(self.call()['status'], 'blocked')
        self.assertFalse(self.journal().exists()); self.assertEqual(self.engine.started, [])

    def test_wrong_original_result_root_cannot_be_public_observation(self):
        self.setup(); self.engine.alter_result = lambda v: v['workflow'].update(run_id='6'*32)
        self.assertEqual(self.call()['status'], 'blocked')
        self.assertEqual(len(self.engine.workflow_starts), 1)

    def test_admit_reentry_has_no_target_start_or_semantic_replacement(self):
        self.setup(phase='admit'); first = self.call()
        self.assertEqual(first['status'], 'admitted', first)
        self.assertEqual(self.call(), first)
        self.assertEqual(len(self.engine.started), 1); self.assertEqual(self.engine.workflow_starts, [])

    def test_ordinary_factory_and_other_entries_cannot_select_current_route(self):
        self.setup(); changed = copy.deepcopy(self.context)
        changed['request']['inputs']['invocation']['skills'] = []
        self.assertFalse(current.applicable(changed))
        changed = copy.deepcopy(self.context); changed['skill'] = 'dk-pr-review'
        self.assertFalse(current.applicable(changed))
        # The two new factory statements are removed exactly by the source
        # inverse; no ordinary transport or supplied parser is replaced here.
        self.assertIs(installed_workflows.MainTransport._outputs, current.MainTransport._outputs)

    def logical_stores(self):
        found = recovery._collect(self.home)
        saved = {}
        for relative in sorted(found['stores']):
            with closing(sqlite3.connect(found['paths'][relative].absolute().as_uri()+'?mode=ro', uri=True)) as db:
                schema = list(db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name'))
                rows = {name:list(db.execute('SELECT * FROM "'+name.replace('"','""')+'" ORDER BY rowid'))
                    for kind,name,_,_ in schema if kind == 'table'}
                saved[relative] = {'schema':schema, 'rows':rows}
        return saved

    def test_full_owned_loss_restore_preserves_original_sql_capsule_and_lookup_only(self):
        self.setup(); self.engine.lost_workflow_ack = True
        self.assertTrue(self.call()['uncertain'])
        calls = (len(self.engine.started), len(self.engine.workflow_starts))
        sql = self.logical_stores()
        end = self.context['caller_deadline']['end_ns']
        backup = self.f.base/'public-backup'
        manifest = recovery.backup(self.home, backup)
        recovery.verify(backup)
        shutil.rmtree(self.home)
        recovery.restore(backup, self.home)
        self.assertEqual(self.logical_stores(), sql)
        restored = recovery._collect(self.home)
        for relative, record in manifest['files'].items():
            actual = restored['paths'][relative]
            self.assertEqual(hashlib.sha256(actual.read_bytes()).hexdigest(), record['sha256'], relative)
            if record['file'] == 'installed_current_selected_package':
                self.assertEqual(actual.stat().st_mode & 0o777, record['mode'], relative)
        self.assertEqual(self.call()['run_id'], '5'*32)
        self.assertEqual((len(self.engine.started), len(self.engine.workflow_starts)), calls)
        self.assertEqual(self.context['caller_deadline']['end_ns'], end)

    def test_missing_original_capsule_tree_retains_uncertainty_without_replacement(self):
        self.setup(); self.started()
        record = derived_package.read(self.journal())
        shutil.rmtree(record['capsule_root'])
        backup = self.f.base/'public-partial-backup'
        recovery.backup(self.home, backup); recovery.verify(backup)
        shutil.rmtree(self.home); recovery.restore(backup, self.home)
        self.assertEqual(self.call()['status'], 'blocked')
        self.assertEqual(self.engine.workflow_reads, [])
        self.assertEqual((len(self.engine.started), len(self.engine.workflow_starts)), (1,1))

    def test_foreign_capsule_reservation_is_refused_by_offline_audit(self):
        self.setup(); self.started()
        record = derived_package.read(self.journal())
        reserved = Path(record['capsule_root']).with_suffix('.reserved')
        value = derived_package.read(reserved)
        value['scope']['host_digest'] = '0'*64
        reserved.write_bytes(admission.canonical(value))
        before = (len(self.engine.started), len(self.engine.workflow_starts), len(self.engine.workflow_reads))
        with self.assertRaises((ValueError, RuntimeError)):
            installed_recovery.audit(self.retained())
        self.assertEqual((len(self.engine.started), len(self.engine.workflow_starts), len(self.engine.workflow_reads)), before)

    def test_archive_verification_does_not_open_absent_original_workspace_or_home(self):
        self.setup(); self.started()
        backup = self.f.base/'public-offline-backup'
        recovery.backup(self.home, backup)
        self.f.repo.rename(self.f.base/'moved-original-workspace')
        self.home.rename(self.f.base/'moved-original-state-home')
        self.assertFalse(self.f.repo.exists()); self.assertFalse(self.home.exists())
        before = (len(self.engine.started), len(self.engine.workflow_starts), len(self.engine.workflow_reads))
        recovery.verify(backup)
        self.assertFalse(self.f.repo.exists()); self.assertFalse(self.home.exists())
        root = backup/'state/installed-sessions'/self.retained().name
        record = derived_package.read(root/state.DIRECTORY/(root.name+'.json'))
        record['admission']['state']['namespace'] += '-foreign'
        with self.assertRaises((ValueError, RuntimeError)):
            state.validate(record, root, self.context, archive=True)
        self.assertEqual((len(self.engine.started), len(self.engine.workflow_starts), len(self.engine.workflow_reads)), before)
