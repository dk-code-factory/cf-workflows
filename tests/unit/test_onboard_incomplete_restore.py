"""Original incomplete onboarding stays incomplete after real suite recovery.

The public dispatcher, saved file subject, package/session records and suite
backup/delete/restore are real. Engine policy/native delivery and report results
are SCRIPTED; no host/provider/native or released runtime is qualified.
"""
import shutil
import unittest
from unittest.mock import patch

from test_installed_onboard import OnboardFixture, checked_report
from cf_workflows import acceptance, derived_package, installed_configuration, recovery


class IncompleteOnboardRestore(OnboardFixture, unittest.TestCase):
    def test_original_uninspected_report_survives_loss_restore_without_upgrade_or_restart(self):
        uninspected = []
        def incomplete(task):
            value = checked_report(task)
            source = value['sources'][1]['path']
            uninspected.append(source)
            value['sources'][1]['status'] = 'uninspected'
            value['rules'] = [rule for rule in value['rules'] if rule['source'] != source]
            return value
        self.engine.outputs = [incomplete]
        context = self.context()
        with patch.object(installed_configuration.ConfigurationStore, 'write',
                          side_effect=AssertionError('onboarding cannot write configuration')):
            first = self.dispatch(context)
        self.assertEqual(first['status'], 'incomplete', first)
        self.assertTrue(first['report']['gaps'])
        self.assertEqual(first['report']['outcome']['authority'], 'none')
        self.assertEqual(first['report']['outcome']['saved'], [])
        self.assertEqual(len(uninspected), 1)
        sources = {item['path']: item for item in first['report']['sources']}
        self.assertEqual(sources[uninspected[0]]['reported'], 'uninspected')
        self.assertFalse(any(rule['source'] == uninspected[0] for rule in first['report']['rules']))
        record_path = next((self.retained() / 'sessions').glob('*.json'))
        record_bytes = record_path.read_bytes()
        record = derived_package.read(record_path)
        runs = set(self.engine.runs)
        original_subject = self.store.path.read_bytes()
        original_sources = {str(p.relative_to(self.workspace)): p.read_bytes()
                            for p in self.workspace.rglob('*') if p.is_file()}

        for number in range(2):
            backup = self.base / ('incomplete-backup-' + str(number))
            manifest = recovery.backup(self.base / 'state', backup, install=self.install)
            self.assertTrue(any(path.startswith('installed-sessions/') for path in manifest['files']))
            self.assertIsNone(manifest['engine'])
            shutil.rmtree(self.base / 'state')
            recovery.restore(backup, self.base / 'state', install=self.install)
            self.assertEqual(record_path.read_bytes(), record_bytes)
            self.assertEqual(derived_package.read(record_path), record)
            with patch.object(installed_configuration.ConfigurationStore, 'write',
                              side_effect=AssertionError('restore reentry cannot save configuration')):
                again = self.dispatch(context)
            self.assertEqual(again, first)
            self.assertEqual(self.store.path.read_bytes(), original_subject)
            self.assertEqual(set(self.engine.runs), runs)
            self.assertEqual((self.engine.calls['start_configuration'],
                              self.engine.calls['configured_configuration']), (1, 1))
            self.assertFalse(acceptance.locations()['ledger'].exists())
            self.assertFalse((self.retained() / 'semantic').exists())

        # Changed source never upgrades the retained uncertainty by re-running
        # discovery or opening a replacement native session for this request.
        source = self.workspace / 'AGENTS.md'
        original = source.read_bytes()
        source.write_text('New guidance after retained incomplete onboarding.\n')
        self.assertEqual(self.dispatch(context)['status'], 'blocked')
        self.assertEqual(record_path.read_bytes(), record_bytes)
        self.assertEqual((self.engine.calls['start_configuration'],
                          self.engine.calls['configured_configuration']), (1, 1))
        source.write_bytes(original)
        self.assertEqual(self.dispatch(context), first)
        self.assertEqual(self.store.path.read_bytes(), self.original)
        self.assertEqual({str(p.relative_to(self.workspace)): p.read_bytes()
                          for p in self.workspace.rglob('*') if p.is_file()}, original_sources)
