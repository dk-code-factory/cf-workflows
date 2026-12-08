"""Component completion helper policy on literal observations and narrow ports.

These tests exercise the actual helper shared by the opt-in component tests;
HTTP, Unix sockets, controller startup and installed state remain integrations.
"""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import test_installed_decisions_engine_runtime as component


class DecisionsObservationRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'subprocess.run',
                       'sqlite3.connect', 'socket.socket', 'http.client.HTTPConnection'):
            guard = patch(target, side_effect=AssertionError('decisions completion rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        clock = patch('tests.test_installed_decisions_engine.time.monotonic', return_value=0)
        clock.start()
        self.addCleanup(clock.stop)

    def test_both_authenticated_observations_must_settle_before_reentry_comparison(self):
        outputs = {'complete': True, 'ready': False, 'provisional': False}
        first = {'status': 'complete', 'run_id': 'a' * 32, **outputs,
            'workflow_result': {'outputs': outputs},
            'engine_status': {'terminal': False, 'succeeded': False, 'workflow': {'status': 'running'}}}
        final = {**first, 'engine_status': {'terminal': True, 'succeeded': True,
                                         'workflow': {'status': 'succeeded'}}}
        self.dispatch = Mock(side_effect=[first, final])
        self.original_binding = Mock(return_value={'original': 'binding'})
        self.wait_status = Mock(return_value=final['engine_status'])
        result = component.InstalledDecisionsEngine.completed(self, Path('/install'), Path('/workspace'),
            'original', deadline=10)
        self.assertEqual(result, final)
        self.assertEqual(self.dispatch.call_count, 2)
        self.assertEqual(self.original_binding.call_count, 3)
        self.wait_status.assert_called_once()

    def test_running_wait_changes_do_not_repeat_public_cli_reads_or_renew_end(self):
        outputs = {'complete': True, 'ready': False, 'provisional': False}
        first = {'status': 'waiting', 'run_id': 'a' * 32}
        terminal = {'terminal': True, 'succeeded': True, 'workflow': {'status': 'succeeded'}}
        final = {'status': 'complete', **first, **outputs, 'workflow_result': {'outputs': outputs},
                 'engine_status': terminal}
        final['status'] = 'complete'
        self.dispatch = Mock(side_effect=[first, final])
        binding = {'original': 'binding'}
        self.original_binding = Mock(return_value=binding)
        self.wait_status = Mock(side_effect=[None, {'terminal': False, 'succeeded': False,
            'workflow': {'status': 'running'}}, terminal])
        end = 10
        self.assertEqual(component.InstalledDecisionsEngine.completed(self, Path('/install'), Path('/workspace'),
            'original', deadline=end), final)
        self.assertEqual(self.dispatch.call_count, 2)
        self.assertEqual(self.wait_status.call_count, 3)
        for call in self.wait_status.call_args_list:
            self.assertEqual(call.args, (Path('/workspace'), binding, 'a' * 32))
            self.assertEqual(call.kwargs, {'end_ns': int(end * 1_000_000_000)})

    def test_wait_failure_never_becomes_public_completion(self):
        self.dispatch = Mock(return_value={'status': 'waiting', 'run_id': 'a' * 32})
        self.original_binding = Mock(return_value={'original': 'binding'})
        self.wait_status = Mock(side_effect=TimeoutError('original read end expired'))
        with self.assertRaises(TimeoutError):
            component.InstalledDecisionsEngine.completed(self, Path('/install'), Path('/workspace'),
                'original', deadline=10)
        self.assertEqual(self.dispatch.call_count, 1)

