"""Fast validation of synthetic full-main reports through actual helper acceptance."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dk_pr_fix  # noqa: F401 (installed helper imports, as in the ported helper tests)
from prfix import app
from prfix.core import read_artifact
from prfix.prepare import prepare
import test_dk_pr_fix_continuation as continuation

from cf_workflows import admission
from tests.fixtures.main_workflow.reports import report
from tests import test_installed_main_engine as main_harness


class NativeReports(unittest.TestCase):
    setUp = continuation.Continuation.setUp
    ledger = continuation.Continuation.ledger

    def test_every_full_default_native_report_passes_real_first_round_acceptance(self):
        request = {'pr': continuation.PR_URL, 'instructions': 'Inspect the full default fixture plan.',
                   'logical_run': 'full-default-report-contract', 'authorizations': {}}
        controls = {**{key: value for key, value in admission.DEFAULTS.items()
                      if key not in ('requirements', 'prohibitions')}, 'adapters': admission.BUNDLED_ADAPTERS,
                    'mode': 'fix', 'resources': []}
        prepared = prepare(self.root, request, controls, 'fixture-execution', self.transport, self.definitions)
        plan = read_artifact(self.root, prepared['plan'])
        ledger = self.ledger(plan)
        tasks = [task for task in plan['tasks'] if task['id'] != 'ci_repair']
        self.assertEqual(len(tasks), 11)
        for number, task in enumerate(tasks, 1):
            with self.subTest(skill=task['skill'], kind=task['kind']):
                claim = app.prepare_claim(self.root, self.transport, ledger, plan, {'task': task['id']})
                self.assertTrue(claim['invoke'])
                value = report(claim['task_input'], self.root)
                accepted = app.accept(self.root, self.transport, ledger, plan, {'claim': claim['claim'],
                    'agent': 'agent_' + format(number, '032x'), 'report': value, 'round': 0})
                self.assertTrue(accepted['complete'], accepted)
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM report_rejections').fetchone()[0], 0)


class RootObservation(unittest.TestCase):
    observe_root = main_harness.InstalledMainEngine.observe_root

    def test_first_dispatch_may_already_be_complete_without_another_poll(self):
        value = {'status': 'engine_complete', 'run_id': 'c' * 32,
                 'engine_terminal': True, 'engine_status': 'succeeded'}
        self.dispatch = Mock(return_value=value)
        with patch('tests.test_installed_main_engine.time.monotonic', return_value=10), \
             patch('tests.test_installed_main_engine.time.sleep') as sleep:
            self.assertEqual(self.observe_root(Path('/install'), Path('/workspace'), 'original', 20), value)
        self.dispatch.assert_called_once_with(Path('/install'), Path('/workspace'), 'original', deadline=20)
        sleep.assert_not_called()

    def test_first_terminal_observation_after_deadline_still_fails(self):
        self.dispatch = Mock(return_value={'status': 'engine_complete', 'run_id': 'c' * 32,
            'engine_terminal': True, 'engine_status': 'succeeded'})
        with patch('tests.test_installed_main_engine.time.monotonic', return_value=21):
            with self.assertRaisesRegex(AssertionError, '3600 seconds'):
                self.observe_root(Path('/install'), Path('/workspace'), 'original', 20)
