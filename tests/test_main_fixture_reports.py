"""Fast validation of synthetic full-main reports through actual helper acceptance."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dk_pr_fix  # noqa: F401 (installed helper imports, as in the ported helper tests)
from prfix import app
from prfix.core import read_artifact
from prfix.prepare import prepare
import test_dk_pr_fix_continuation as continuation

from cf_workflows import admission
from tests.fixtures.main_workflow.reports import report
from tests.fixtures.main_workflow.github import GitHub, MERGE_REQUIREMENTS_QUERY
from tests import test_installed_main_engine as main_harness


class NativeReports(unittest.TestCase):
    setUp = continuation.Continuation.setUp
    ledger = continuation.Continuation.ledger
    handle = continuation.Continuation.handle
    plan_ref = continuation.Continuation.plan_ref

    def test_full_default_reports_finish_and_invalidate_only_on_real_findings(self):
        evidence = self.transport.evidence
        evidence['metadata'].update(mergeable=True, mergeable_state='clean')
        self.transport = GitHub({'pr': continuation.PR_URL, 'head': evidence['metadata']['head']['sha'],
                                 'evidence': evidence})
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
        address = next(task for task in tasks if task['skill'] == 'address-feedback')
        original_address = None
        for number, task in enumerate(tasks, 1):
            with self.subTest(skill=task['skill'], kind=task['kind']):
                claim = app.prepare_claim(self.root, self.transport, ledger, plan, {'task': task['id']})
                self.assertTrue(claim['invoke'])
                value = report(claim['task_input'], self.root)
                accepted = app.accept(self.root, self.transport, ledger, plan, {'claim': claim['claim'],
                    'agent': 'agent_' + format(number, '032x'), 'report': value, 'round': 0})
                self.assertTrue(accepted['complete'], accepted)
                if task == address:
                    original_address = app._current(ledger, app._snapshot(self.root, self.transport, plan), address)
                if task['id'] == 'finding_verification':
                    current = app._current(ledger, app._snapshot(self.root, self.transport, plan), address)
                    self.assertEqual(current['id'], original_address['id'])
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM report_rejections').fetchone()[0], 0)
        settled = self.handle('responses_settle', plan, {}, 'fixture-responses')
        self.assertTrue(settled['settled'], settled)
        self.handle('ci', plan, {}, 'fixture-ci')
        covered = self.handle('coverage', plan, {}, 'fixture-coverage')
        self.assertTrue(covered['complete'], covered)
        complete = self.handle('completion', plan, {}, 'fixture-completion')
        self.assertTrue(complete['complete'], complete)
        self.assertTrue(complete['ready'], complete)
        # A later actual finding must still invalidate the earlier fix and
        # verifier; only the empty verification above is semantically inert.
        later = {**next(task for task in tasks if task['kind'] == 'review'), 'id': 'later-review'}
        plan['tasks'].append(later)
        claim = app.prepare_claim(self.root, self.transport, ledger, plan, {'task': later['id']})
        value = report(claim['task_input'], self.root)
        value['findings'] = [{'id': 'later-defect', 'text': 'A later source defect.', 'sources': ['source']}]
        app.accept(self.root, self.transport, ledger, plan, {'claim': claim['claim'],
            'agent': 'agent_' + 'f' * 32, 'report': value, 'round': 0})
        snapshot = app._snapshot(self.root, self.transport, plan)
        for task in [address] + [task for task in tasks if task['id'] in ('finding_verification', 'finding_fix')]:
            self.assertIsNone(app._current(ledger, snapshot, task), task['id'])


class ControllerConfiguration(unittest.TestCase):
    workspace = main_harness.InstalledMainEngine.workspace

    def test_generated_workspace_retains_declared_controller_timeout(self):
        with tempfile.TemporaryDirectory(prefix='cf main controller config ') as directory:
            self.base = Path(directory)
            self.environment = {**os.environ, 'XDG_STATE_HOME': str(self.base / 'state')}
            workspace, _ = self.workspace('codex', self.base / 'installed')
            configured = yaml.safe_load((workspace / 'agents.yml').read_text())
            self.assertEqual(configured['controller']['run-timeout'], '2h')


class GitHubBoundary(unittest.TestCase):
    def test_unconfigured_queries_variables_and_effects_reject(self):
        port = GitHub({'head': 'a' * 40, 'pr': continuation.PR_URL, 'evidence': {'metadata': {
            'base': {'repo': {'full_name': 'owner/repo'}}, 'number': 7}}})
        for method, path, body in [('POST', 'graphql', {'query': 'mutation{mergePullRequest}', 'variables': {}}),
                                   ('POST', 'graphql', {'query': 'query{viewer{login}}', 'variables': {}}),
                                   ('POST', 'graphql', {'query': MERGE_REQUIREMENTS_QUERY, 'variables': {
                                       'owner': 'owner', 'name': 'repo', 'number': 8, 'cursor': None}}),
                                   ('PUT', 'repos/owner/repo/pulls/7/merge', {})]:
            with self.subTest(method=method, path=path, body=body), self.assertRaises(AssertionError):
                port.request(method, path, body)
        with self.assertRaisesRegex(AssertionError, 'unconfigured GitHub effect'):
            port.publish()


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


class MainCleanup(unittest.TestCase):
    """Real isolated processes exercise failures without running a workflow."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='main-cleanup-')
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)

    def spawn(self, name, *, hang=False, child=False):
        import subprocess
        import time
        workspace = self.base / name
        state = workspace / '.agent-workflow'
        state.mkdir(parents=True)
        script = r'''
import os, pathlib, signal, socket, subprocess, sys, time
state = pathlib.Path(sys.argv[1])
child = sys.argv[3] == 'True'
if sys.argv[2] == 'True':
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if child:
    subprocess.Popen([sys.executable, '-c', 'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(120)'], process_group=0)
sock = socket.socket(socket.AF_UNIX)
sock.bind(str(state / 'socket'))
sock.listen()
(state / 'controller.address').write_text(str(state / 'socket'))
while True:
    connection, _ = sock.accept()
    if connection.recv(4096):
        break
    connection.close()
(state / 'requests').write_text('shutdown')
connection.sendall(b'HTTP/1.0 200 OK\r\nContent-Length: 18\r\n\r\n{"stopping":true}\n')
connection.close()
if sys.argv[2] == 'True':
    time.sleep(120)
else:
    (state / 'controller.address').unlink()
    (state / 'socket').unlink()
sock.close()
'''
        process = subprocess.Popen([sys.executable, '-c', script, str(state), str(hang), str(child)],
            start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        owner = main_harness.process_identity(process.pid)
        process.cf_owner = owner
        process.cf_address = None
        process.cf_socket = state / 'socket'
        def release():
            # Test backstop uses the unmodified birth receipt, even when the
            # test deliberately corrupts its cleanup argument.
            for identity in main_harness.session_processes(owner):
                main_harness.signal_owned(identity, main_harness.signal.SIGKILL)
            process.wait(timeout=2)
            process.stderr.close()
        self.addCleanup(release)
        deadline = time.monotonic() + 2
        while not (state / 'controller.address').exists():
            self.assertIsNone(process.poll(), process.stderr.read() if process.poll() is not None else '')
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.005)
        process.cf_address = main_harness.address_identity(state / 'controller.address')
        return workspace, process

    def stop(self, workspace, process):
        main_harness.InstalledMainEngine.stop_controller(self, workspace, process,
            shutdown_timeout=.05, fallback_timeout=.05)

    def test_normal_stop_reaps_owner_without_cleanup_error(self):
        workspace, process = self.spawn('normal')
        self.stop(workspace, process)
        self.assertIsNotNone(process.poll())
        self.assertEqual(main_harness.session_processes(process.cf_owner), [])

    def test_graceful_timeout_kills_owned_descendant_and_retains_stale_address(self):
        workspace, process = self.spawn('blocked', hang=True, child=True)
        protected_workspace, protected = self.spawn('protected')
        descendants = [identity for identity in main_harness.session_processes(process.cf_owner)
                       if identity[0] != process.pid]
        self.assertTrue(descendants)
        self.assertTrue(all(os.getpgid(identity[0]) != process.pid for identity in descendants))
        with self.assertRaisesRegex(AssertionError, 'graceful shutdown exceeded bound.*address remains'):
            self.stop(workspace, process)
        self.assertEqual(main_harness.session_processes(process.cf_owner), [])
        self.assertTrue((workspace / '.agent-workflow/controller.address').exists())
        self.assertIsNone(protected.poll())
        self.assertFalse((protected_workspace / '.agent-workflow/requests').exists())

    def test_failed_fallback_is_explicit_and_bounded(self):
        import time
        workspace, process = self.spawn('survivor', hang=True)
        started = time.monotonic()
        with patch.object(main_harness, 'signal_owned'):
            with self.assertRaisesRegex(AssertionError, 'survived bounded cleanup'):
                self.stop(workspace, process)
        self.assertLess(time.monotonic() - started, 1)
        self.assertIsNone(process.poll())

    def test_changed_receipt_does_not_send_shutdown_to_replacement(self):
        workspace, process = self.spawn('old')
        replacement_workspace, replacement = self.spawn('replacement')
        address = workspace / '.agent-workflow/controller.address'
        address.write_text((replacement_workspace / '.agent-workflow/controller.address').read_text())
        with self.assertRaisesRegex(AssertionError, 'address identity changed'):
            self.stop(workspace, process)
        self.assertIsNone(replacement.poll())
        self.assertFalse((replacement_workspace / '.agent-workflow/requests').exists())
        self.assertTrue(address.exists())

    def test_same_receipt_with_foreign_socket_peer_is_protected(self):
        workspace, process = self.spawn('socket-owner')
        replacement_workspace, replacement = self.spawn('foreign-peer')
        address = workspace / '.agent-workflow/controller.address'
        address.write_text((replacement_workspace / '.agent-workflow/controller.address').read_text())
        process.cf_address = main_harness.address_identity(address)
        with self.assertRaisesRegex(AssertionError, 'socket peer identity changed'):
            self.stop(workspace, process)
        self.assertIsNone(replacement.poll())
        # accept may have returned, but no shutdown request crossed the peer check.
        request = replacement_workspace / '.agent-workflow/requests'
        self.assertFalse(request.exists() and request.read_text() == 'shutdown')

    def test_birth_mismatch_refuses_all_signals_and_preserves_primary_failure(self):
        workspace, process = self.spawn('birth')
        process.cf_owner = (process.cf_owner[0], process.cf_owner[1] - 1, *process.cf_owner[2:])
        failed = unittest.FunctionTestCase(lambda: self.fail('original 3600 observation failure'))
        failed.addCleanup(self.stop, workspace, process)
        outcome = unittest.TestResult()
        failed.run(outcome)
        self.assertEqual(len(outcome.failures), 2)
        self.assertIn('original 3600 observation failure', outcome.failures[0][1])
        self.assertIn('PID identity changed', outcome.failures[1][1])
        self.assertIsNone(process.poll())
        self.assertFalse((workspace / '.agent-workflow/requests').exists())
