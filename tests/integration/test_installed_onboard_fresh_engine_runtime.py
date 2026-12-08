"""Tests that require the real agent-workflow engine."""
from test_installed_onboard_fresh_engine import *
import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from cf_workflows import acceptance,admission,recovery,runtime_package
from scripts import check_package_build
from tests import onboard_fresh_component as source
from tests import test_installed_onboard_engine_runtime as original
from tests import test_installed_session_engine_runtime as sessions
from tests.test_installed_dispatch_engine_runtime import snapshot
import test_installed_onboard_fresh_engine as _offline

@unittest.skipUnless(os.environ.get('CF_ONBOARD_FRESH_COMPONENT')=='1'and os.environ.get('CF_PLAN_ENGINE'),
    'requires separately reviewed exacta039 fresh Codex onboarding component')
class InstalledFreshCodexOnboardEngine(original.InstalledOnboardEngine):
    test_codex_original_report_and_saved_subject_survive_restore=None
    test_claude_original_report_and_saved_subject_survive_restore=None
    test_incomplete_original_report_remains_incomplete_after_restore=None

    def setUp(self):
        self.fixed_inputs=source.qualify(os.environ)
        retained=Path(os.environ['CF_ONBOARD_FRESH_ARTIFACTS'])
        self.assertTrue(retained.is_absolute()and retained==retained.resolve()and retained.is_dir())
        self.assertEqual(threading.active_count(),1,'closed component setup is serial')
        with patch.object(check_package_build,'TOOLCHAIN_COMMIT',self.fixed_inputs['engine']['commit']):
            super().setUp()
        # Registered before controller ownership cleanup, therefore the stopped
        # attempt is copied before TemporaryDirectory retires its owned tree.
        self.addCleanup(self.retain,retained)

    def retain(self,retained):
        destination=retained/self.base.name
        self.assertFalse(destination.exists(),'new owned retained attempt required')
        shutil.copytree(self.base,destination,symlinks=True)
        print('fresh_onboard_artifacts '+str(destination),flush=True)

    def installed(self,host):
        self.assertEqual(host,'codex')
        self.assertEqual(threading.active_count(),1)
        stage=runtime_package.stage
        def fixed_stage(path):return source.pin_staged(stage(path))
        # Replace only this consumer module's stage lookup, never the global
        # package module or another writer's stage implementation.
        with patch.object(sessions,'runtime_package',SimpleNamespace(stage=fixed_stage)):
            return sessions.InstalledSessionEngine.installed(self,host)

    def exercise_fresh(self):
        self.incomplete=True
        installed,workspace=self.installed('codex'),self.workspace('codex')
        package=snapshot(installed)
        sources={str(p.relative_to(workspace)):p.read_bytes()for p in (workspace/'AGENTS.md',workspace/'sub/AGENTS.md')}
        saved=acceptance.locations(self.environment)['configuration']
        self.assertFalse(saved.exists())
        self.assertFalse(acceptance.locations(self.environment)['ledger'].exists())
        controller=self.start_controller(workspace)
        request_id='original-fresh-incomplete-onboard-codex'
        result=self.settle(installed,workspace,request_id,{'incomplete'})
        self.assertEqual(result['report']['outcome']['authority'],'none')
        self.assertEqual(result['report']['outcome']['saved'],[])
        default_paths=source.check_effective_defaults(self.observed(workspace),result['report'])
        self.assertTrue(any(g['subject']=='sub/AGENTS.md'for g in result['report']['gaps']))
        sub=next(s for s in result['report']['sources']if s['path']=='sub/AGENTS.md')
        self.assertEqual((sub['status'],sub['reported']),('inspected','uninspected'))
        self.assertFalse(any(rule['source']=='sub/AGENTS.md'for rule in result['report']['rules']))
        self.assertEqual(self.dispatch(installed,workspace,request_id),result)
        root=self.evidence(workspace);observed=self.observed(workspace)
        self.assertEqual(len(observed),1)
        self.assertFalse(saved.exists())
        self.assertFalse(acceptance.locations(self.environment)['ledger'].exists())
        self.stop_controller(workspace,controller)
        state_home=Path(self.environment['XDG_STATE_HOME']);backup=self.base/'fresh onboard suite backup'
        manifest=recovery.backup(state_home,backup)
        self.assertIsNone(manifest['engine'],'suite-only restore must not claim engine loss')
        shutil.rmtree(state_home/recovery.SUITE_DIR)
        recovery.restore(backup,state_home)
        self.assertFalse(saved.exists())
        controller=self.start_controller(workspace)
        self.assertEqual(self.dispatch(installed,workspace,request_id),result)
        self.assertEqual(self.evidence(workspace),root)
        self.assertEqual(self.observed(workspace),observed)
        self.assertEqual({p:(workspace/p).read_bytes()for p in sources},sources)
        self.assertEqual(snapshot(installed),package)
        self.assertFalse(saved.exists())
        self.assertFalse(acceptance.locations(self.environment)['ledger'].exists())
        self.assertFalse(self.forbidden.exists())
        self.stop_controller(workspace,controller)
        evidence={'host':'codex','entry':'dk-repo-onboard','status':'incomplete','native_run':root,
            'session_id':result['session_id'],'native_refs':result['evidence_refs'],
            'provider_turns':len(observed),'report_sha256':admission.digest(result['report']),
            'source_sha256':{k:hashlib.sha256(v).hexdigest()for k,v in sources.items()},
            'engine_sha256':source.digest(self.cli),'package_sha256':admission.digest(package),
            'configuration_absent':True,'acceptance_ledger_absent':True,'suite_only_restore':True,
            'effective_default_paths':default_paths,'effective_defaults_sha256':self.fixed_inputs['effective_defaults_sha256'],
            'original_report_and_run_reused':True,'scripted_sdk_protocol':True,'live_or_release_qualification':False}
        (self.base/'fresh onboarding evidence.json').write_text(json.dumps(evidence,sort_keys=True,indent=2)+'\n')
        print('fresh_onboard_component_evidence '+json.dumps(evidence,sort_keys=True),flush=True)

    def test_codex_fresh_incomplete_report_no_settings_and_original_suite_restore(self):
        self.exercise_fresh()
