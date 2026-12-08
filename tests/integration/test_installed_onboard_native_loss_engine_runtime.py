"""Tests that require the real agent-workflow engine."""
from test_installed_onboard_native_loss_engine import *
import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from cf_workflows import acceptance, admission, recovery, runtime_package
from scripts import check_package_build
from tests import onboard_fresh_component as defaults
from tests import onboard_fresh_claude_component as observer
from tests import onboard_native_loss_component as source
from tests import test_installed_onboard_engine_runtime as original
from tests import test_installed_session_engine_runtime as sessions
from tests.test_installed_dispatch_engine_runtime import snapshot
from tests.test_recovery_runtime import remove_tree
import test_installed_onboard_native_loss_engine as _offline

@unittest.skipUnless(os.environ.get('CF_ONBOARD_NATIVE_TOTAL_LOSS_COMPONENT') == '1' and os.environ.get('CF_PLAN_ENGINE'),
    'requires separately reviewed completed-native total-loss component')
class InstalledOnboardNativeLossEngine(original.InstalledOnboardEngine):
    test_codex_original_report_and_saved_subject_survive_restore = None
    test_claude_original_report_and_saved_subject_survive_restore = None
    test_incomplete_original_report_remains_incomplete_after_restore = None

    def setUp(self):
        self.fixed_inputs = source.qualify(os.environ)
        retained = Path(os.environ['CF_ONBOARD_NATIVE_LOSS_ARTIFACTS'])
        self.assertTrue(retained.is_absolute() and retained == retained.resolve() and retained.is_dir())
        self.assertEqual(threading.active_count(), 1)
        with patch.object(check_package_build, 'TOOLCHAIN_COMMIT', self.fixed_inputs['engine']['commit']):
            super().setUp()
        self.addCleanup(self.retain, retained)

    def retain(self, retained):
        destination = retained / self.base.name
        self.assertFalse(destination.exists())
        shutil.copytree(self.base, destination, symlinks=True)
        print('onboard_native_loss_artifacts ' + str(destination), flush=True)

    def installed(self, host):
        self.assertEqual(host, 'codex')
        stage = runtime_package.stage
        with patch.object(sessions, 'runtime_package', SimpleNamespace(stage=lambda path: defaults.pin_staged(stage(path)))):
            return sessions.InstalledSessionEngine.installed(self, host)

    def dispatch(self, installed, workspace, request_id):
        # Scope the observer to this single synchronous original dispatch call.
        # Never replace subprocess globally or affect another test writer.
        actual = sessions.subprocess.run
        def observed(*args, **kwargs):
            result = actual(*args, **kwargs)
            observer.retain_dispatch(self.base, result)
            return result
        with patch.object(sessions, 'subprocess', SimpleNamespace(run=observed)):
            return sessions.InstalledSessionEngine.dispatch(self, installed, workspace, request_id)

    def workspace(self, host):
        # Only this private component adopts the current SDK fixture identity.
        # The original shared fixture and all historical SDK332 evidence stay exact.
        workspace = super().workspace(host)
        bridge = workspace / 'bridge/bridge.mjs'
        raw = bridge.read_text()
        assert raw.count('0.3.332') == 2
        bridge.write_text(raw.replace('0.3.332', '0.3.334'))
        metadata = bridge.parent / 'node_modules/@anthropic-ai/claude-agent-sdk/package.json'
        assert metadata.read_text() == '{"version":"0.3.332"}\n'
        metadata.write_text('{"version":"0.3.334"}\n')
        return workspace

    def test_codex_completed_native_report_unknown_usage_after_total_engine_loss(self):
        self.incomplete = True
        installed, workspace = self.installed('codex'), self.workspace('codex')
        package = snapshot(installed)
        files = {str(p.relative_to(workspace)): p.read_bytes() for p in (workspace/'AGENTS.md', workspace/'sub/AGENTS.md')}
        settings = acceptance.locations(self.environment)['configuration']
        ledger = acceptance.locations(self.environment)['ledger']
        self.assertFalse(settings.exists()); self.assertFalse(ledger.exists())
        controller = self.start_controller(workspace)
        request_id = 'original-completed-onboard-total-engine-loss-codex'
        result = self.settle(installed, workspace, request_id, {'incomplete'})
        self.assertEqual(result['report']['outcome']['authority'], 'none')
        self.assertEqual(result['report']['outcome']['saved'], [])
        defaults.check_effective_defaults(self.observed(workspace), result['report'])
        self.assertTrue(any(g['subject'] == 'sub/AGENTS.md' for g in result['report']['gaps']))
        self.assertFalse(any(r['source'] == 'sub/AGENTS.md' for r in result['report']['rules']))
        self.assertEqual(self.dispatch(installed, workspace, request_id), result)
        root = self.evidence(workspace)
        observed = self.observed(workspace)
        self.assertEqual(len(observed), 1)
        self.stop_controller(workspace, controller)
        engine = source.StockRecoveryEngine(self, workspace)
        self.assertFalse(engine.owned())
        before = source.retained(engine.state/'state.db')
        self.assertEqual(before['root'], root)
        self.assertEqual(result['session_id'], before['worker'])
        self.assertEqual(len(result['evidence_refs']), 1)
        self.assertTrue(result['evidence_refs'][0].startswith('native:agent-run:'))
        capture = source.ordinary_capture(engine.state)
        self.assertEqual(capture['engine_build'], self.fixed_inputs['engine'])
        home = Path(self.environment['XDG_STATE_HOME'])
        association = source.retained_public_association(home, capture, request_id)
        self.assertEqual(association['root'], root)
        backup = self.base/'completed native engine and suite backup'
        staged = self.base/'staged codex'
        manifest = recovery.backup(home, backup, engine=engine, install=staged)
        self.assertIsNotNone(manifest['engine'])
        self.assertEqual(source.retained(backup/'engine/database'), before)
        self.assertEqual(source.retained(engine.state/'state.db'), before)
        self.assertEqual(source.ordinary_capture(engine.state), capture)
        self.assertEqual(source.retained_public_association(home, capture, request_id), association)
        remove_tree(engine.state); remove_tree(home)
        loss = source.total_loss(engine.state, home)
        (self.base/'actual total engine absence.json').write_text(json.dumps(loss, sort_keys=True, indent=2)+'\n')
        restored = recovery.restore(backup, home, engine=engine, install=staged)
        self.assertEqual(source.retained(engine.state/'state.db'), before)
        self.assertEqual(source.ordinary_capture(engine.state), capture)
        self.assertEqual(source.retained_public_association(home, capture, request_id), association)
        self.assertFalse(settings.exists()); self.assertFalse(ledger.exists())
        controller = self.start_controller(workspace)
        self.assertEqual(self.dispatch(installed, workspace, request_id), result)
        self.assertEqual(self.evidence(workspace), root)
        self.assertEqual(self.observed(workspace), observed)
        self.stop_controller(workspace, controller)
        self.assertEqual(source.retained(engine.state/'state.db'), before)
        self.assertEqual(source.ordinary_capture(engine.state), capture)
        self.assertEqual(source.retained_public_association(home, capture, request_id), association)
        self.assertEqual(snapshot(installed), package)
        self.assertEqual({p: (workspace/p).read_bytes() for p in files}, files)
        self.assertFalse(settings.exists()); self.assertFalse(ledger.exists()); self.assertFalse(self.forbidden.exists())
        self.assertEqual([r['argv'][1] for r in engine.commands], ['version', 'backup', 'bundle', 'restore'])
        evidence = {'host': 'codex', 'entry': 'dk-repo-onboard', 'root': root, 'report': result,
            'report_sha256': admission.digest(result['report']), 'engine': self.fixed_inputs['engine'],
            'total_loss': loss, 'backup_manifest': manifest, 'restore_report': restored,
            'native': {k: v for k, v in before.items() if k != 'tables'},
            'original_capture': capture,
            'original_public_association': association,
            'all_original_engine_rows_sha256': hashlib.sha256(repr(before['tables']).encode()).hexdigest(),
            'provider_turns': 1, 'maintenance': engine.commands, 'original_local_end': engine.end,
            'completed_work_only': True, 'pending_manual_gate_qualification': False,
            'scripted_local_sdk_protocol': True, 'live_or_release_qualification': False}
        (self.base/'onboard native total loss evidence.json').write_text(json.dumps(evidence, sort_keys=True, indent=2)+'\n')
        print('onboard_native_total_loss_evidence '+json.dumps(evidence, sort_keys=True), flush=True)
