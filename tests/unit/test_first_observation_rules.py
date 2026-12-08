"""Memory-only health, readiness, projection and original probe timing rules."""
import copy
from itertools import product
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission
from cf_workflows.installed_workflows import CIObservationTransport
from tests import test_first_observation_controller_runtime as controller


def health_values():
    selected = {'commit': 'a039ab9ab3115ba18822ecfed3f155339a53afff',
        'source_fingerprint': 'a8d93dba9c7ed43ab06de6f76a73608aae822c4cdbb02a669fdd7b23a52f7fd3'}
    value = {'version': 1, 'engine_version': '0.2.20', 'build': {'version': '0.2.20',
        **selected, 'dirty': 'false', 'go': 'go1.27.3', 'os': 'linux', 'arch': 'amd64'},
        'capabilities': ['structured-containers-v1'], 'roles_hash': 'a' * 64, 'parallel': 4}
    return selected, value


class FirstObservationRules(unittest.TestCase):
    def test_full_health_identity_refuses_foreign_build_and_schema_values(self):
        selected, value = health_values()
        self.assertIs(controller.validate_health(value, selected), value)
        for field, bad in (('commit', 'foreign'), ('source_fingerprint', 'f' * 64),
                ('dirty', 'true'), ('go', 'go1.27.4'), ('arch', 'arm64')):
            injured = copy.deepcopy(value); injured['build'][field] = bad
            with self.subTest(field=field), self.assertRaises(ValueError):
                controller.validate_health(injured, selected)
        for field, bad in (('version', True), ('engine_version', 'foreign'), ('parallel', True),
                ('roles_hash', 'foreign'), ('capabilities', []),
                ('capabilities', ['structured-containers-v1', 'structured-containers-v1'])):
            with self.subTest(field=field, bad=bad), self.assertRaises(ValueError):
                controller.validate_health({**value, field: bad}, selected)

    def test_ready_schema_distinguishes_malformed_and_temporarily_unready(self):
        ready = {'ready': True, 'checks': {key: 'ok' for key in ('storage', 'scheduler', 'cleanup',
            'state_permissions', 'state_capacity', 'temporary_capacity', 'temporary_write')},
            'filesystems': {'state': {}, 'temporary': {}}}
        self.assertIs(controller.validate_ready(ready), ready)
        for key in ready['checks']:
            injured = copy.deepcopy(ready); injured['checks'][key] = 'stale'
            with self.subTest(check=key), self.assertRaises(controller.ProbeNotReady):
                controller.validate_ready(injured)
        with self.assertRaises(controller.ProbeNotReady): controller.validate_ready({**ready, 'ready': False})
        for injured in ({'ready': True}, {**ready, 'ready': 1},
                {**ready, 'checks': {}}, {**ready, 'filesystems': {'state': {}}}):
            with self.subTest(injured=injured), self.assertRaises(ValueError): controller.validate_ready(injured)

    def test_independent_captures_may_shorten_differently_but_never_exceed_original(self):
        check = controller.validate_deadline_captures; raw = 276056153930930
        check(raw, 276056153929488, 276056153929648)
        check(raw, 276056153929648, 276056153929488); check(raw, raw, raw)
        for host, retained in ((raw + 1, raw), (raw, raw + 1), (0, raw), (raw, True)):
            with self.subTest(host=host, retained=retained), self.assertRaises(ValueError): check(raw, host, retained)

    def test_dispatch_reuses_the_exact_original_end_and_request_identity(self):
        command = Mock(side_effect=lambda *args: args)
        probe = SimpleNamespace(installed=Path('/installed'), workspace=Path('/workspace'),
            request=Path('/request'), raw_end_ns=20_000_000_000, command=command)
        # Invoke the controller method on only its declared in-memory ports;
        # never construct or run the optional controller TestCase fixture.
        first = controller.FirstObservationController.dispatch(probe)
        second = controller.FirstObservationController.dispatch(probe)
        expected = ('plugin', 'dispatch', '--plugin-root', '/installed', '--workspace', '/workspace',
            '--request-id', 'original-probe', '--request-file', '/request',
            '--caller-end-monotonic-ns', '20000000000', 'probe')
        self.assertEqual((first, second), (expected, expected))
        self.assertEqual(command.call_count, 2)

    def test_foreground_timer_caps_commands_then_shrinks_to_original_work_end(self):
        probe = SimpleNamespace(cli='/fixed-cli', environment={'PATH': '/unit/bin'}, workspace=Path('/workspace'),
            work_end=20., raw_end_ns=20_000_000_000, receipt={'commands': []},
            assertGreater=self.assertGreater, assertEqual=self.assertEqual)
        run = Mock(return_value=SimpleNamespace(returncode=0, stdout=b'{}', stderr=b''))
        clock = SimpleNamespace(monotonic=Mock(side_effect=[1., 1., 1.5, 15., 15., 15.5, 20.]))
        with patch.object(controller, 'time', clock), \
                patch.object(controller, 'subprocess', SimpleNamespace(run=run, DEVNULL=subprocess.DEVNULL)):
            self.assertEqual(controller.FirstObservationController.command(probe, 'version'), {})
            self.assertEqual(controller.FirstObservationController.command(probe, 'version'), {})
            with self.assertRaises(AssertionError): controller.FirstObservationController.command(probe, 'version')
        self.assertEqual([call.kwargs['timeout'] for call in run.call_args_list], [12, 5.])
        self.assertTrue(all(call.args == (['/fixed-cli', 'version'],) for call in run.call_args_list))
        self.assertEqual(probe.raw_end_ns, 20_000_000_000)
        self.assertEqual([row['seconds'] for row in probe.receipt['commands']], [.5, .5])

    def test_initial_and_terminal_outputs_require_boolean_values_and_consistent_readiness(self):
        port = object.__new__(CIObservationTransport)
        port.contract = SimpleNamespace(outputs=('complete', 'ready', 'provisional'))
        for complete, ready, provisional in product((False, True), repeat=3):
            value = {'complete': complete, 'ready': ready, 'provisional': provisional}
            if not ready or complete and not provisional:
                self.assertEqual(port._outputs({'outputs': value}), value)
            else:
                with self.subTest(value=value), self.assertRaises(admission.AdmissionError): port._outputs({'outputs': value})
        for value in ({'complete': 'forged', 'ready': False, 'provisional': False},
                {'complete': True, 'ready': False},
                {'complete': True, 'ready': False, 'provisional': False, 'extra': True}):
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError): port._outputs({'outputs': value})

    def test_task_state_socket_path_checks_encoded_linux_limit_before_launch(self):
        suffix = '/aw-task-state-4294967295/rpc.sock'
        # Include a non-ASCII component to check bytes rather than characters.
        for root in (Path('/tmp/unit'), Path('/' + 'x' * (107 - len(suffix) - 1)), Path('/' + 'é' * 20)):
            expected = root / suffix.lstrip('/')
            self.assertEqual(controller.validate_task_state_temp_path(root), expected)
        for root in (Path('/' + 'x' * (108 - len(suffix) - 1)), Path('/' + 'é' * 40)):
            with self.subTest(root=root), self.assertRaises(ValueError): controller.validate_task_state_temp_path(root)
