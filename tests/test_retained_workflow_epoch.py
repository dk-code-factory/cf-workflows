"""Owned API recovery of actual original reservations; SCRIPTED engine, no native run."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from cf_workflows import (admission, dk_pr_fix, installed_plans, installed_workflows,
                          installed_workflow_state, installed_recovery, recovery)
from test_installed_plans import report, validate
from test_installed_workflows import FeedbackRead, Engine
import dk_pr_fix as helper_imports  # original helper package import path
from prfix.core import Ledger, state_directory

LEGACY = Path(__file__).parent / 'fixtures/retained_workflow_epoch/installed_plans_172.py'
LEGACY_SHA = '3678e15f45cc2e05db1c8ea28b01930947ee7e6eb56dc281e33043f9f1fa65f8'


def original_parser():
    assert hashlib.sha256(LEGACY.read_bytes()).hexdigest() == LEGACY_SHA
    spec = importlib.util.spec_from_file_location('cf_workflows._original172_test_only', LEGACY)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


class HistoricalEngine(Engine):
    """Original172 wire at the existing SCRIPTED engine port, not invented saved rows."""
    def inspect_workflow_pure_v1(self, *, workflow):
        value = super().inspect_workflow_pure_v1(workflow=workflow)
        value['selected_runtime'] = 'codex-app-server@0.172.0'
        value.pop('identity')
        value['identity'] = admission.digest(value)
        return value

    def inspect_workflow(self, *, workflow):
        return {**super().inspect_workflow(workflow=workflow),
                'selected_runtime': 'codex-app-server@0.172.0'}


class RetainedEpoch(unittest.TestCase):
    def setUp(self):
        # Reuse the existing real fixture lifecycle without inheriting its tests.
        self.subject = FeedbackRead('test_default_recovery_audit_backup_restore_and_upgrade_keep_original_lookup')
        self.subject.setUp(); self.addCleanup(self.subject.doCleanups)
        self.subject.engine = HistoricalEngine(self.subject)

    def original_dispatch(self):
        f = self.subject
        # Execute the unchanged original producer in its own test-only module.
        # Only that isolated module binds its original172 parser; no imported
        # production module, constant, parser or transport global is patched.
        path = Path(installed_workflows.__file__)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
            '45772e5d7a9c60e4ebe6357f4c38c4afdffedd880365d99de4026ff613729641')
        spec = importlib.util.spec_from_file_location('cf_workflows._original_workflows172_test_only', path)
        original = importlib.util.module_from_spec(spec); spec.loader.exec_module(original)
        original.installed_plans = original_parser()
        self.assertIs(installed_workflows.installed_plans, installed_plans)
        f.retained = f.state / 'cf-workflows/installed-sessions' / installed_recovery.request_key(f.context['scope'])
        try:
            return original.dispatch(f.context, f.engine)
        finally:
            self.assertIs(installed_workflows.installed_plans, installed_plans)

    def produce(self, *, lost=False):
        f = self.subject; f.engine.raise_start = lost
        result = self.original_dispatch()
        [self.path] = list((f.retained / 'workflows').glob('*.json'))
        self.original = self.path.read_bytes()
        self.document = json.loads(self.original)
        self.assertEqual(self.document['binding']['pure']['selected_runtime'], 'codex-app-server@0.172.0')
        self.assertEqual(self.document['configured']['selected_runtime'], 'codex-app-server@0.172.0')
        return result

    def restore(self):
        f = self.subject; backup = f.base / 'original-backup'
        before = f.engine.calls.copy()
        recovery.audit(f.state / 'cf-workflows')
        recovery.backup(f.state, backup, install=f.install)
        recovery.verify(backup)
        shutil.rmtree(f.state)
        recovery.restore(backup, f.state, install=f.install)
        self.assertEqual(f.engine.calls, before, 'restore must not call an engine')
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_original172_pending_lost_ack_restores_uncertain_then_lookup_without_new_start(self):
        f = self.subject
        self.assertTrue(self.produce(lost=True)['uncertain'])
        namespace = dk_pr_fix.state_namespace(f.state, f.repo)
        namespace.mkdir(parents=True, exist_ok=True)
        with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(namespace)}):
            state_directory(f.repo, create=True)
            with Ledger(f.repo, 'original-epoch-budget', f.request['pr']) as ledger:
                self.assertEqual(ledger.reserve('review_cycles', 'original-review', 1), 1)
                self.assertEqual(ledger.deadline('ci:original', 120, start=100), 220)
        self.restore()
        # Real upgrade retains a backup and validates the same original172 record.
        journal = recovery.upgrade(f.state, install=f.install)
        self.assertEqual(journal['status'], 'applied')
        self.assertEqual(self.path.read_bytes(), self.original)
        upgraded = f.base / 'upgraded-backup'
        shutil.copytree(f.state / 'cf-workflows' / journal['backup'], upgraded)
        before = f.engine.calls.copy(); shutil.rmtree(f.state)
        recovery.restore(upgraded, f.state, install=f.install)
        self.assertEqual(f.engine.calls, before)
        f.engine.found = False
        self.assertTrue(f.default_dispatch()['uncertain'])
        f.engine.found = True
        self.assertEqual(f.default_dispatch()['status'], 'complete')
        self.assertEqual(f.engine.calls['start'], 1)
        self.assertEqual(f.engine.calls['configured'], 1)
        self.assertEqual(self.path.read_bytes(), self.original)
        with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(namespace)}):
            with Ledger(f.repo, 'original-epoch-budget', f.request['pr']) as ledger:
                self.assertEqual(ledger.reserve('review_cycles', 'original-review', 100), 1)
                self.assertEqual(ledger.deadline('ci:original', 86400, start=900), 220)
                with self.assertRaisesRegex(ValueError, 'retained allowance exhausted'):
                    ledger.reserve('review_cycles', 'new-review', 100)

    def test_original172_completed_record_restores_and_reads_same_completed_result(self):
        f = self.subject
        self.assertEqual(self.produce()['status'], 'complete')
        started = copy.deepcopy(f.engine.started)
        self.restore()
        self.assertEqual(f.default_dispatch()['status'], 'complete')
        self.assertEqual(f.engine.started, started)
        self.assertEqual(f.engine.calls['start'], 1)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_original172_retained_reader_does_not_override_current_engine_foreign_proof_refusal(self):
        f = self.subject
        self.assertTrue(self.produce(lost=True)['uncertain']); self.restore()
        before = f.engine.calls['start']
        with patch.object(f.engine, 'lookup_workflow', side_effect=RuntimeError('invalid_retained_native_plan')):
            result = f.default_dispatch()
        self.assertEqual(result['status'], 'blocked')
        self.assertIn('invalid_retained_native_plan', result['error']['message'])
        self.assertEqual(f.engine.calls['start'], before)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_unsupported_retained_epochs_and_changed_scope_or_configured_epoch_refuse(self):
        f = self.subject; self.produce(lost=True)
        for kind in ('171', '174', 'scope', 'configured'):
            value = copy.deepcopy(self.document)
            if kind in ('171', '174'):
                value['binding']['pure']['selected_runtime'] = 'codex-app-server@0.' + kind + '.0'
                value['configured']['selected_runtime'] = value['binding']['pure']['selected_runtime']
            elif kind == 'scope':
                value['binding']['pure']['original_package_digest'] = 'f' * 64
            else:
                value['configured']['selected_runtime'] = 'codex-app-server@0.173.0'
            before = copy.deepcopy(value)
            with self.assertRaises(admission.AdmissionError):
                installed_workflow_state.validate(value, f.retained, f.context['scope'])
            self.assertEqual(value, before)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_original172_unattempted_reservation_never_becomes_a_new173_execution(self):
        f = self.subject
        with patch.object(f.engine, 'inspect_workflow', side_effect=RuntimeError('before configured start')):
            result = self.original_dispatch()
        self.assertEqual(result['status'], 'blocked')
        self.assertIn('before configured start', result['error']['message'])
        [path] = list((f.retained / 'workflows').glob('*.json'))
        original = path.read_bytes()
        self.assertFalse(json.loads(original)['attempted'])
        result = f.default_dispatch()
        self.assertNotEqual(result.get('status'), 'complete')
        self.assertEqual(f.engine.calls['start'], 0)
        self.assertEqual(path.read_bytes(), original)

    def test_current_admission_still_refuses172_before_configured_inspection_or_start(self):
        f = self.subject
        result = f.default_dispatch()
        self.assertNotEqual(result.get('status'), 'complete')
        self.assertEqual(f.engine.calls['configured'], 0)
        self.assertEqual(f.engine.calls['start'], 0)
        self.assertFalse(list(f.retained.glob('workflows/*.json')))


class RetainedEvidence(unittest.TestCase):
    def test_retained_decoder_keeps_original172_or173_values_and_detached_copy(self):
        for runtime in ('codex-app-server@0.172.0', 'codex-app-server@0.173.0'):
            value = report(selected_runtime=runtime); before = admission.canonical(value)
            result = installed_plans._retained_evidence(value,
                scope={key: '1' * 64 for key in installed_plans.scoped_admission.SCOPE_FIELDS},
                config_sha256='1' * 64, inputs_sha256='1' * 64,
                providers={'selected': admission.CODEX_PROVIDER}, workflow='workflows/main.yml')
            self.assertEqual(admission.canonical(result), before)
            self.assertIsNot(result, value)
            result['boundaries'][0]['identity'] = 'f' * 64
            self.assertEqual(admission.canonical(value), before)
            if runtime.endswith('172.0'):
                with self.assertRaises(admission.AdmissionError): validate(value)
            else:
                self.assertEqual(validate(value), value)

    def test_both_wrappers_keep_typed_missing_runtime_and_provider_refusals(self):
        kwargs = dict(scope={key: '1' * 64 for key in installed_plans.scoped_admission.SCOPE_FIELDS},
            config_sha256='1' * 64, inputs_sha256='1' * 64,
            providers={'selected': admission.CODEX_PROVIDER}, workflow='workflows/main.yml')
        for decoder in (installed_plans.evidence, installed_plans._retained_evidence):
            value = report(); del value['selected_runtime']
            before = copy.deepcopy(value)
            with self.assertRaises(admission.AdmissionError): decoder(value, **kwargs)
            self.assertEqual(value, before)
            value = report()
            with self.assertRaises(admission.AdmissionError):
                decoder(value, **{**kwargs, 'providers': {'selected': admission.CLAUDE_PROVIDER}})
