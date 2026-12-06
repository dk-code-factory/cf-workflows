"""Pure fixture contracts; actual component remains explicitly prerequisite gated."""
import copy
from contextlib import contextmanager
import fcntl
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import select
import signal
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

import yaml

from scripts import run_test_pieces as runner

from tests import installed_minigraph_fixture as fixture


class PreparedObserverConnection:
    """One real accepted socket for the four-phase HTTP reader fixture only."""
    def __init__(self, channel, address):
        self.channel, self.address = channel, str(address)
        self.claimed = self.connected = False

    def claim(self, *args, **kwargs):
        if args != (socket.AF_UNIX, socket.SOCK_STREAM) or kwargs:
            raise ValueError('prepared observer socket family/type differs')
        if self.claimed:
            raise ValueError('prepared observer socket already claimed')
        self.claimed = True
        return self

    def connect(self, address):
        if (not self.claimed or self.connected or address != self.address
                or self.channel.getpeername() != self.address):
            raise ValueError('prepared observer socket address or claim differs')
        self.connected = True

    def __getattr__(self, name):
        return getattr(self.channel, name)


def transport():
    spec = importlib.util.spec_from_file_location('f03c_fake_gh', fixture.FIXTURE / 'image/fake_gh.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MinigraphFixtureContract(unittest.TestCase):
    def test_four_helper_terminal_boundary_preserves_original_native_call(self):
        fixture.check_contract()
        graph = yaml.safe_load((fixture.FIXTURE / 'minigraph.yml').read_text())
        task = yaml.safe_load((fixture.FIXTURE / 'task.yml').read_text())
        original = yaml.safe_load((fixture.package.ROOT / 'workflows/task.yml').read_text())
        # The fixture stops after the original native acceptance call. Its
        # input fields retain exactly the authentic original claim contract.
        self.assertEqual(task['jobs']['claim']['with']['payload'],
                         {**original['jobs']['prepare']['with']['payload'], 'publication': ''})
        self.assertEqual(task['jobs']['claim']['with']['payload']['turns'], '${{ inputs.turns }}')
        original_native = original['jobs']['native']
        native = task['jobs']['native']
        self.assertEqual(native['uses'], original_native['uses'])
        self.assertEqual(native['if'], original_native['if'].replace('needs.prepare.', 'needs.claim.'))
        for name in ('claim', 'definition', 'prompt', 'task_input'):
            self.assertEqual(native['with'][name], original_native['with'][name].replace('needs.prepare.', 'needs.claim.'))
        self.assertEqual(list(task['jobs']), ['claim', 'native'])
        self.assertEqual(fixture.identity()['execute_operations'],
                         ['snapshot_request', 'prepare', 'claim', 'native_accept'])
        self.assertNotIn('coverage', graph['jobs'])
        self.assertNotIn('task_status', json.dumps(task))
        self.assertEqual(graph['jobs']['stage']['for-each']['concurrency'], 1)
        # Every authored original file is staged unchanged even though this
        # explicit boundary calls the smaller fixture-only wrappers.
        with tempfile.TemporaryDirectory(prefix='f03c2-original-contract-') as directory:
            project = fixture.stage(Path(directory) / 'project', Path(directory) / 'state')
            for name in fixture.ORIGINALS:
                self.assertEqual((project / 'workflows' / name).read_bytes(),
                                 (fixture.package.ROOT / 'workflows' / name).read_bytes())

    def test_native_report_association_uses_message_text_and_typed_attempt(self):
        from tests.installed_minigraph_component import verify_report_association
        report = {'complete': True, 'evidence': [{'path': 'source.txt', 'sha256': 'a' * 64}]}
        worker = {'id': 'agent_original', 'session_id': 'provider_original'}
        message = {'status': 'succeeded', 'worker_id': worker['id'], 'task_attempt_id': 'attempt_original',
            'result': {'session_id': worker['session_id'], 'outputs': {'response': json.dumps(report)}}}
        attempt = {'id': 'attempt_original', 'status': 'succeeded',
            'result': {'outputs': {'agent': worker['id'], 'structured': report}}}
        turn = {'session': worker['session_id'], 'report': report}
        self.assertNotIn('structured', message['result']['outputs'])
        verify_report_association(self, worker, message, attempt, turn)
        # Typed output cannot excuse malformed or forged message text.
        for response in ('{', json.dumps({**report, 'complete': False})):
            changed = copy.deepcopy(message); changed['result']['outputs']['response'] = response
            with self.subTest(response=response), self.assertRaises((ValueError, AssertionError)):
                verify_report_association(self, worker, changed, attempt, turn)
        changed = copy.deepcopy(attempt)
        changed['result']['outputs']['structured'] = {**report, 'complete': False}
        with self.assertRaises(AssertionError):
            verify_report_association(self, worker, message, changed, turn)
        changed = copy.deepcopy(turn); changed['report'] = {**report, 'complete': False}
        with self.assertRaises(AssertionError):
            verify_report_association(self, worker, message, attempt, changed)
        for path in ('worker_id', 'task_attempt_id', 'session_id'):
            changed = copy.deepcopy(message)
            target = changed['result'] if path == 'session_id' else changed
            target[path] = 'forged_identity'
            with self.subTest(identity=path), self.assertRaises(AssertionError):
                verify_report_association(self, worker, changed, attempt, turn)

    def test_short_private_tmp_supports_real_socket_and_cleanup_after_failure(self):
        from tests.installed_session_component import Leaf
        with tempfile.TemporaryDirectory(prefix='f03c-short-tmp-contract-') as directory:
            root = Path(directory)
            first = self.failure_component(root)
            first.configure_short_tmp()
            second_root = root / 'second'; second_root.mkdir()
            second = self.failure_component(second_root); second.configure_short_tmp()
            try:
                self.assertNotEqual(first.short_tmp, second.short_tmp)
                self.assertEqual(first.environment['TMPDIR'], str(first.short_tmp))
                self.assertEqual(first.short_tmp.stat().st_mode & 0o777, 0o700)
                # Bind a real Unix socket at the maximum uint32 suffix a9's
                # Go MkdirTemp can allocate, rather than just checking text.
                service = first.short_tmp / 'aw-task-state-4294967295'; service.mkdir()
                address = service / 'rpc.sock'
                self.assertLessEqual(len(os.fsencode(address)), 107)
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                    listener.bind(str(address))
                first.completed = True
                def stop(_component):
                    self.assertTrue(first.short_tmp.exists(), 'scratch must survive until engine stop')
                    first.receipt['cleanup'] = {'address_removed': True, 'leftover_pids': []}
                class FailingCase(unittest.TestCase):
                    def runTest(inner):
                        inner.addCleanup(first.finish)
                        inner.fail('original fixture failure')
                result = unittest.TestResult()
                with patch.object(Leaf, 'finish', stop):
                    FailingCase().run(result)
                self.assertEqual(result.errors, [])
                self.assertIn('original fixture failure', result.failures[0][1])
                self.assertFalse(first.short_tmp.exists())
                self.assertTrue(first.receipt['short_tmp']['removed'])
            finally:
                second.receipt['cleanup'] = {'address_removed': True, 'leftover_pids': []}
                second.cleanup_short_tmp()
                if first.short_tmp_fd is not None:
                    first.receipt['cleanup'] = {'address_removed': True, 'leftover_pids': []}
                    first.cleanup_short_tmp()

    def test_short_tmp_refuses_replaced_unowned_directory(self):
        with tempfile.TemporaryDirectory(prefix='f03c-replaced-tmp-contract-') as directory:
            component = self.failure_component(Path(directory)); component.configure_short_tmp()
            original = component.short_tmp
            moved = original.with_name(original.name + '-reserved')
            original.rename(moved); original.mkdir(mode=0o700)
            marker = original / 'unowned'; marker.write_text('must survive')
            try:
                component.receipt['cleanup'] = {'address_removed': True, 'leftover_pids': []}
                component.cleanup_short_tmp()
                self.assertEqual(marker.read_text(), 'must survive')
                self.assertFalse(component.receipt['short_tmp']['removed'])
                self.assertEqual(component.receipt['short_tmp']['cleanup_error'], 'ValueError')
            finally:
                marker.unlink(); original.rmdir(); moved.rmdir()

    def failure_component(self, root):
        from tests.installed_minigraph_component import Minigraph
        component = Minigraph.__new__(Minigraph)
        component.base = root / 'private'; component.base.mkdir()
        component.workspace = component.base / 'workspace'; component.workspace.mkdir()
        component.evidence = root / 'evidence'; component.evidence.mkdir()
        component.environment = {'XDG_STATE_HOME': str(component.base / 'state')}
        component.receipt = {}; component.case = self
        return component

    def test_failure_capture_precedes_cleanup_and_keeps_original_failure(self):
        from tests.installed_session_component import Leaf
        with tempfile.TemporaryDirectory(prefix='f03c-failure-capture-') as directory:
            component = self.failure_component(Path(directory))
            engine = component.workspace / '.agent-workflow/state.db'
            engine.parent.mkdir()
            with sqlite3.connect(engine) as database:
                database.execute('CREATE TABLE evidence(value TEXT)')
                database.execute("INSERT INTO evidence VALUES ('original failure')")
            observations = component.workspace / '.fixture-observations'
            observations.mkdir(); (observations / 'codex-turns.jsonl').write_text('private fixture turn\n')
            (component.base / 'controller.log').write_text('private controller error\n')
            component.receipt['last_dispatch'] = {'run_id': 'a' * 32}
            requests = []
            def get(path, deadline):
                self.assertTrue(component.base.exists())
                self.assertLessEqual(deadline - time.monotonic(), 1)
                requests.append(path)
                if path.endswith('/workers'):
                    return [{'id': 'agent_' + 'b' * 32}]
                return {'retained': 'original failure'}
            component.evidence_http = get
            def cleanup(_component):
                self.assertTrue((component.evidence / 'failure/engine.sqlite').exists())
                with sqlite3.connect(component.evidence / 'failure/engine.sqlite') as database:
                    self.assertEqual(database.execute('SELECT value FROM evidence').fetchone(), ('original failure',))
                self.assertTrue((component.evidence / 'failure/messages.json').exists())
                shutil.rmtree(component.base)
            class FailingCase(unittest.TestCase):
                def runTest(inner):
                    inner.addCleanup(component.finish)
                    inner.fail('original needs_attention failure')
            result = unittest.TestResult()
            with patch.object(Leaf, 'finish', cleanup):
                FailingCase().run(result)
            self.assertEqual(len(result.failures), 1)
            self.assertIn('original needs_attention failure', result.failures[0][1])
            self.assertEqual(result.errors, [])
            self.assertEqual(len(requests), 6)
            self.assertEqual(requests[-1], '/runs/' + 'a' * 32 + '/workers/agent_' + 'b' * 32 + '/messages')
            self.assertEqual((component.evidence / 'failure/controller.log').read_text(), 'private controller error\n')
            self.assertEqual(component.receipt['failure_capture']['records']['ledger.sqlite']['status'], 'missing')

    def test_failure_capture_rejects_invalid_worker_paths(self):
        invalid = ('b' * 32, 'agent_' + 'B' * 32, 'agent_' + 'b' * 31,
                   'agent_' + 'b' * 33, '../workers/agent_' + 'b' * 32,
                   'agent_' + 'b' * 32 + '/../../events',
                   'agent_' + 'b' * 32 + '?all=true',
                   'agent_' + 'b' * 32 + '\n', None)
        run = '/runs/' + 'a' * 32
        allowed = [run + suffix for suffix in
                   ('', '/events', '/attempts', '/invocations?all=true', '/workers')]
        for worker_id in invalid:
            with self.subTest(worker_id=worker_id), tempfile.TemporaryDirectory(prefix='f03c-invalid-worker-') as directory:
                component = self.failure_component(Path(directory))
                component.receipt['last_dispatch'] = {'run_id': 'a' * 32}
                requests = []
                def get(path, deadline):
                    self.assertIn(path, allowed)
                    self.assertLessEqual(deadline - time.monotonic(), .2)
                    requests.append(path)
                    return [{'id': worker_id}] if path == run + '/workers' else {}
                component.evidence_http = get
                started = time.monotonic()
                component.capture_failure_evidence(limit=.2)
                self.assertLess(time.monotonic() - started, .5)
                self.assertEqual(requests, allowed)
                self.assertFalse((component.evidence / 'failure/messages.json').exists())
                self.assertEqual(component.receipt['failure_capture']['records']['messages.json'],
                                 {'status': 'missing', 'reason': 'invalid_worker_identity'})

    def test_stalled_sqlite_and_missing_evidence_are_bounded(self):
        with tempfile.TemporaryDirectory(prefix='f03c-stalled-capture-') as directory:
            component = self.failure_component(Path(directory))
            engine = component.workspace / '.agent-workflow/state.db'
            engine.parent.mkdir()
            database = sqlite3.connect(engine)
            try:
                database.execute('CREATE TABLE evidence(value TEXT)'); database.commit()
                database.execute('BEGIN EXCLUSIVE')
                started = time.monotonic()
                component.capture_failure_evidence(limit=.12)
                self.assertLess(time.monotonic() - started, .4)
            finally:
                database.rollback(); database.close()
            records = component.receipt['failure_capture']['records']
            self.assertEqual(records['engine.sqlite'], {'status': 'error', 'error_type': 'TimeoutError'})
            self.assertEqual(records['controller.log']['status'], 'missing')
            self.assertTrue((component.evidence / 'failure/index.json').exists())

    def test_unowned_symlink_and_capture_error_cannot_replace_failure(self):
        from tests.installed_session_component import Leaf
        with tempfile.TemporaryDirectory(prefix='f03c-refused-capture-') as directory:
            root = Path(directory); component = self.failure_component(root)
            outside = root / 'unowned.sqlite'; outside.write_bytes(b'unmodified')
            engine = component.workspace / '.agent-workflow/state.db'; engine.parent.mkdir()
            engine.symlink_to(outside)
            component.receipt['last_dispatch'] = {'run_id': 'a' * 32}
            component.evidence_http = Mock(side_effect=OSError('private diagnostic failure'))
            component.capture_failure_evidence()
            self.assertEqual(component.receipt['failure_capture']['records']['engine.sqlite'],
                             {'status': 'error', 'error_type': 'ValueError'})
            self.assertEqual(outside.read_bytes(), b'unmodified')
            self.assertEqual(component.receipt['failure_capture']['records']['run.json']['error_type'], 'OSError')
            component.capture_failure_evidence = Mock(side_effect=RuntimeError('private capture failure'))
            class FailingCase(unittest.TestCase):
                def runTest(inner):
                    inner.addCleanup(component.finish)
                    inner.fail('original failure remains')
            result = unittest.TestResult()
            with patch.object(Leaf, 'finish') as cleanup:
                FailingCase().run(result)
            cleanup.assert_called_once()
            self.assertEqual(result.errors, [])
            self.assertIn('original failure remains', result.failures[0][1])
            self.assertEqual(component.receipt['failure_capture_error'], 'RuntimeError')

    def test_needs_attention_fails_on_first_dispatch_without_wait(self):
        from tests.installed_minigraph_component import Minigraph
        with tempfile.TemporaryDirectory(prefix='f03c-attention-contract-') as directory:
            component = self.failure_component(Path(directory))
            component.cli = '/unused'; component.capture_only = False
            component.deadline = time.monotonic() + 45
            component.installed = component.base / 'package'; component.request_path = component.base / 'request.json'
            component.budget = lambda limit: limit
            component.http = Mock(return_value={})
            result = {'status': 'waiting', 'run_id': 'a' * 32,
                      'engine_status': {'terminal': False, 'workflow': {'status': 'needs_attention'}}}
            component.command = Mock(return_value=result)
            with patch('tests.installed_minigraph_component.subprocess.Popen'), \
                    patch.object(runner, '_leader_exited', return_value=False):
                try:
                    with self.assertRaisesRegex(AssertionError, 'needs_attention'):
                        component.execute()
                finally:
                    component.controller_log.close()
            self.assertEqual(component.command.call_count, 1)
            self.assertEqual(component.receipt['last_dispatch'], result)
            self.assertEqual(component.receipt['dispatch_observations'], 1)

    def dispatcher_bound_result(self, terminal=False):
        return {'status': 'terminal' if terminal else 'waiting', 'run_id': 'a' * 32,
            'engine_status': {'version': 1, 'plan_identity': 'b' * 64,
                'terminal': terminal, 'succeeded': terminal, 'workflow': {
                    'run_id': 'a' * 32, 'status': 'succeeded' if terminal else 'running',
                    'package': {'workflow': 'workflows/f03c-minigraph.yml'},
                    'provenance': {'workspace_digest': 'c' * 64}}}}

    def observer_run(self, status='succeeded'):
        return {'version': 1, 'id': 'a' * 32, 'origin_run_id': 'a' * 32,
            'execution_generation': 1, 'native_plan_sha': 'b' * 64,
            'workflow_ref': 'workflows/f03c-minigraph.yml', 'jobs': {}, 'status': status}

    @contextmanager
    def observer_server(self, replies, *, prepared_connection=False):
        # A private local HTTP protocol fixture only; no engine/provider process.
        with tempfile.TemporaryDirectory(prefix='f3-observer-', dir='/tmp') as directory:
            root = Path(directory); component = self.failure_component(root)
            component.controller = SimpleNamespace(pid=os.getpid())
            component.deadline = time.monotonic() + 2
            component.capture_only = False
            component.installed = component.base / 'package'
            component.request_path = component.base / 'request.json'
            address = root / 'controller.sock'
            self.assertLess(len(os.fsencode(address)), 100)
            locator = component.workspace / '.agent-workflow/controller.address'
            locator.parent.mkdir(); locator.write_text(str(address) + '\n'); locator.chmod(0o600)
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(address)); address.chmod(0o600); listener.listen(); listener.settimeout(.02)
            stop = threading.Event(); ready = threading.Event(); accepted = threading.Event(); paths = []; errors = []
            def serve():
                try:
                    ready.set()
                    for reply in replies:
                        while not stop.is_set():
                            try:
                                client, _ = listener.accept(); break
                            except TimeoutError:
                                continue
                        else:
                            return
                        with client:
                            accepted.set()
                            client.settimeout(.5); request = bytearray()
                            while b'\r\n\r\n' not in request:
                                block = client.recv(4096)
                                if not block:
                                    break
                                request.extend(block)
                            if not request:
                                continue  # Refused peer sends no request.
                            paths.append(bytes(request).split(b'\r\n', 1)[0].decode())
                            if reply is None:
                                stop.wait(.5); continue
                            if callable(reply):
                                reply(client, stop); continue
                            body = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
                            client.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: ' + str(len(body)).encode()
                                           + b'\r\nConnection: close\r\n\r\n' + body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                except Exception as error:
                    errors.append(error)
            thread = threading.Thread(target=serve)
            setup_end = time.monotonic() + .4; prepared = None
            thread.start()
            try:
                # Thread.start only schedules the fixture. Establish its
                # readiness before the caller creates the original work end.
                self.assertTrue(ready.wait(max(0, setup_end - time.monotonic())),
                                'local observer fixture failed to start')
                if prepared_connection:
                    # Transport setup owns no HTTP bytes and precedes creation
                    # of the original .12 HTTP-read-phase end in the caller.
                    channel = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    prepared = PreparedObserverConnection(channel, address)
                    remaining = setup_end - time.monotonic()
                    self.assertGreater(remaining, 0, 'local observer fixture setup deadline')
                    channel.settimeout(remaining); channel.connect(str(address))
                    self.assertTrue(accepted.wait(max(0, setup_end - time.monotonic())),
                                    'local observer fixture failed to accept')
                    self.assertLess(time.monotonic(), setup_end, 'local observer fixture setup deadline')
                    self.assertEqual(paths, [], 'HTTP request sent during transport setup')
                    component.receipt['prepared_http_reader_setup'] = {
                        'end': setup_end, 'accepted': time.monotonic(), 'request_bytes': 0,
                        'response_bytes': 0}
                    from tests import installed_minigraph_component as implementation
                    namespace = SimpleNamespace(**vars(socket)); namespace.socket = prepared.claim
                    with patch.object(implementation, 'socket', namespace), \
                            patch.object(runner, '_leader_exited', return_value=False):
                        yield component, paths
                else:
                    with patch.object(runner, '_leader_exited', return_value=False):
                        yield component, paths
            finally:
                stop.set()
                if prepared is not None: prepared.close()
                thread.join(1); listener.close()
                self.assertFalse(thread.is_alive(), 'local observer fixture failed to stop')
                self.assertEqual(errors, [])

    def test_observer_protocol_two_dispatches_and_unchanged_full_verifier(self):
        replies = [self.observer_run('queued'), self.observer_run('running'), self.observer_run()]
        with self.observer_server(replies) as (component, paths):
            component.command = Mock(side_effect=[self.dispatcher_bound_result(), self.dispatcher_bound_result(True)])
            component.verify = Mock(); component.original = {}; component.forbidden = component.base / 'forbidden'
            component.http = Mock(return_value={}); component.cli = '/unused'
            with patch('tests.installed_minigraph_component.subprocess.Popen', return_value=component.controller), \
                    patch('tests.installed_minigraph_component.snapshot', return_value={}):
                try:
                    component.execute()
                finally:
                    component.controller_log.close()
            self.assertEqual(paths, ['GET /runs/' + 'a' * 32 + ' HTTP/1.1'] * 3)
            self.assertEqual(component.command.call_count, 2)
            for call in component.command.call_args_list:
                self.assertEqual(call.args[:2], ('plugin', 'dispatch'))
                self.assertEqual(call.kwargs, {'limit': 3})
            component.verify.assert_called_once_with('a' * 32)
            self.assertTrue(component.completed)
            self.assertEqual(component.receipt['dispatch_observations'], 2)
            self.assertEqual([x['status'] for x in component.receipt['run_observations']], ['queued', 'running', 'succeeded'])

    def test_observer_rejects_wrong_run_schema_and_malformed_json(self):
        malformed = [[], {'id': 'd' * 32}, *[{**self.observer_run(), key: value} for key, value in
            [('id', 'd' * 32), ('origin_run_id', 'd' * 32), ('native_plan_sha', 'd' * 64),
             ('workflow_ref', 'workflows/native.yml'), ('version', True), ('execution_generation', 2),
             ('jobs', []), ('status', False)]], b'{', b'{"id":"a","id":"b"}',
             b'{"value":NaN}', b' ' * 1048577]
        for reply in malformed:
            with self.subTest(reply_type=type(reply).__name__), self.observer_server([reply]) as (component, paths):
                component.command = Mock(return_value=self.dispatcher_bound_result())
                with self.assertRaises((ValueError, TypeError, RecursionError)):
                    component.wait_for_terminal()
                self.assertEqual(component.command.call_count, 1)
                self.assertEqual(paths, ['GET /runs/' + 'a' * 32 + ' HTTP/1.1'])

    def test_observer_rejects_peer_locator_change_and_uncertain_start(self):
        with self.observer_server([self.observer_run()]) as (component, paths):
            component.controller.pid += 1
            component.command = Mock(return_value=self.dispatcher_bound_result())
            with self.assertRaisesRegex(ValueError, 'peer'):
                component.wait_for_terminal()
            self.assertEqual(paths, []); self.assertEqual(component.command.call_count, 1)
        with self.observer_server([self.observer_run()]) as (component, paths):
            component.observer_owner = component.observer_identity()
            locator = component.workspace / '.agent-workflow/controller.address'
            replacement = locator.with_name('replacement'); replacement.write_bytes(locator.read_bytes())
            replacement.chmod(0o600); replacement.replace(locator)
            component.command = Mock(return_value=self.dispatcher_bound_result())
            with self.assertRaisesRegex(ValueError, 'owner changed'):
                component.wait_for_terminal()
            self.assertEqual(paths, []); self.assertEqual(component.command.call_count, 1)
        for result in ({'status': 'waiting', 'uncertain': True}, {'status': 'waiting', 'run_id': '../other'}):
            with self.observer_server([]) as (component, paths):
                component.command = Mock(return_value=result)
                with self.assertRaisesRegex(ValueError, 'known dispatcher-bound root'):
                    component.wait_for_terminal()
                self.assertEqual(paths, []); self.assertEqual(component.command.call_count, 1)

    def test_observer_timeout_attention_and_final_dispatch_are_fail_closed(self):
        with self.observer_server([None]) as (component, paths):
            component.deadline = time.monotonic() + .08
            component.command = Mock(return_value=self.dispatcher_bound_result())
            started = time.monotonic()
            with self.assertRaises(TimeoutError):
                component.wait_for_terminal()
            self.assertLess(time.monotonic() - started, .3)
            self.assertEqual(component.command.call_count, 1)
        with self.observer_server([self.observer_run('needs_attention')]) as (component, paths):
            component.command = Mock(return_value=self.dispatcher_bound_result())
            with self.assertRaisesRegex(AssertionError, 'needs_attention'), \
                    patch('tests.installed_minigraph_component.time.sleep') as sleep:
                component.wait_for_terminal()
            sleep.assert_not_called(); self.assertEqual(component.command.call_count, 1)
        with self.observer_server([self.observer_run()]) as (component, paths):
            component.command = Mock(side_effect=[self.dispatcher_bound_result(), self.dispatcher_bound_result()])
            with self.assertRaises(AssertionError):
                component.wait_for_terminal()
            self.assertEqual(component.command.call_count, 2)
            self.assertNotIn('result', component.receipt)

    def test_observer_unknown_and_unsuccessful_terminal_states_never_finish(self):
        for status in ('unexpected', 'failed', 'canceled', 'skipped'):
            with self.subTest(status=status), self.observer_server([self.observer_run(status)]) as (component, paths):
                component.command = Mock(return_value=self.dispatcher_bound_result())
                component.verify = Mock()
                with self.assertRaisesRegex(AssertionError, status):
                    component.wait_for_terminal()
                self.assertEqual(component.command.call_count, 1)
                component.verify.assert_not_called()
                self.assertEqual(paths, ['GET /runs/' + 'a' * 32 + ' HTTP/1.1'])
                self.assertNotIn('result', component.receipt)

    def _observer_trickle_phase(self, client, stop, prefix, chunk, sent):
        client.sendall(prefix)
        # Establish real phase traffic before requiring scheduled wakeups;
        # the continuous loop still challenges the original absolute end.
        for _ in range(3):
            client.sendall(chunk); sent.append(time.monotonic())
        while not stop.wait(.01):
            client.sendall(chunk); sent.append(time.monotonic())

    def _assert_observer_trickle_traffic(self, sent):
        # The first three sends are a prompt burst, never continuing evidence.
        self.assertGreaterEqual(len(sent), 5, 'continuing phase traffic needs two post-wait writes')
        self.assertGreaterEqual(sent[-1] - sent[3], .01,
                                'continuing phase traffic must span the original producer interval')
        self.assertTrue(all(0 <= later - earlier < .12 for earlier, later in zip(sent, sent[1:])),
                        'continuing phase traffic must stay below the original inactivity allowance')

    def test_observer_absolute_deadline_interrupts_trickled_http(self):
        starts = {
            'informational': (b'', b'HTTP/1.1 100 Continue\r\n\r\n'),
            'status': (b'H', b'T'),
            'header': (b'HTTP/1.1 200 OK\r\nX-Slow: ', b'x'),
            'body': (b'HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n', b' ')}
        for phase, (prefix, chunk) in starts.items():
            sent = []
            def trickle(client, stop):
                self._observer_trickle_phase(client, stop, prefix, chunk, sent)
            with self.subTest(phase=phase), self.observer_server([trickle], prepared_connection=True) as (component, paths):
                component.deadline = time.monotonic() + .12
                component.command = Mock(return_value=self.dispatcher_bound_result())
                started = time.monotonic()
                with self.assertRaisesRegex(TimeoutError, 'deadline'):
                    component.wait_for_terminal()
                self.assertLess(time.monotonic() - started, .4)
                self.assertGreaterEqual(len(sent), 3)  # Data keeps arriving below the inactivity timeout.
                self._assert_observer_trickle_traffic(sent)
                self.assertEqual(component.command.call_count, 1)
                self.assertEqual(paths, ['GET /runs/' + 'a' * 32 + ' HTTP/1.1'])
                self.assertEqual(component.receipt['prepared_http_reader_setup']['request_bytes'], 0)
                self.assertLess(component.receipt['prepared_http_reader_setup']['accepted'], started)
                self.assertTrue(component.receipt['observer_watchdogs'][-1]['joined'])
                self.assertFalse(getattr(component, 'observer_watchdog_leaks', []))
                self.assertFalse(any(t.name == 'f03c-observer-deadline' for t in threading.enumerate()))

    def test_observer_trickle_rejects_burst_only_phase_traffic(self):
        # A separate real unittest result retains all original phase subtests;
        # assertRaises cannot observe assertions consumed by subTest itself.
        def burst_only(client, stop, prefix, chunk, sent):
            client.sendall(prefix)
            for _ in range(3):
                client.sendall(chunk); sent.append(time.monotonic())
            while not stop.wait(.01):
                pass
        original = type(self)('test_observer_absolute_deadline_interrupts_trickled_http')
        result = unittest.TestResult()
        with patch.object(original, '_observer_trickle_phase', side_effect=burst_only):
            original.run(result)
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.failures), 4, 'burst-only phase traffic was incorrectly accepted')
        self.assertTrue(all('continuing phase traffic' in error for _, error in result.failures))
        self.assertFalse(any(t.name == 'f03c-observer-deadline' for t in threading.enumerate()))

    def test_observer_trickle_fixture_waits_for_scheduled_server_before_work_deadline(self):
        # Delay only startup of the actual socket server. The original test
        # still creates and verifies its .12/.4 deadlines in all four phases.
        actual_thread = threading.Thread
        startups = []
        def delayed_thread(*args, **kwargs):
            target = kwargs.get('target')
            if getattr(target, '__name__', '') == 'serve':
                def delayed():
                    started = time.monotonic()
                    time.sleep(.105)
                    startups.append(time.monotonic() - started)
                    target()
                kwargs['target'] = delayed
            return actual_thread(*args, **kwargs)
        original = type(self)('test_observer_absolute_deadline_interrupts_trickled_http')
        result = unittest.TestResult()
        with patch('threading.Thread', side_effect=delayed_thread):
            original.run(result)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.failures, [], '\n'.join(error for _, error in result.failures))
        self.assertEqual(len(startups), 4)
        self.assertTrue(all(seconds >= .105 for seconds in startups))
        self.assertFalse(any(t.name == 'f03c-observer-deadline' for t in threading.enumerate()))

    def test_prepared_observer_connection_is_single_claim_exact_address_family_and_type(self):
        with tempfile.TemporaryDirectory(prefix='f3-prepared-', dir='/tmp') as directory:
            address = str(Path(directory) / 'socket')
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(address); listener.listen(); listener.settimeout(.4)
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
                    channel.settimeout(.4); channel.connect(address)
                    peer, _ = listener.accept()
                    with peer:
                        prepared = PreparedObserverConnection(channel, address)
                        for args, kwargs in (((socket.AF_INET, socket.SOCK_STREAM), {}),
                                             ((socket.AF_UNIX, socket.SOCK_DGRAM), {}),
                                             ((socket.AF_UNIX, socket.SOCK_STREAM), {'fileno':channel.fileno()})):
                            with self.assertRaisesRegex(ValueError, 'family/type'):
                                prepared.claim(*args, **kwargs)
                        self.assertIs(prepared.claim(socket.AF_UNIX, socket.SOCK_STREAM), prepared)
                        with self.assertRaisesRegex(ValueError, 'already claimed'):
                            prepared.claim(socket.AF_UNIX, socket.SOCK_STREAM)
                        with self.assertRaisesRegex(ValueError, 'address or claim'):
                            prepared.connect(address + '-foreign')
                        prepared.connect(address)
                        with self.assertRaisesRegex(ValueError, 'address or claim'):
                            prepared.connect(address)
                        prepared.sendall(b'exact real socket')
                        self.assertEqual(peer.recv(64), b'exact real socket')
                        self.assertEqual(prepared.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12),
                                         channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))

    def test_observer_trickle_prepares_actual_accept_before_original_read_deadline(self):
        original_accept = socket.socket.accept; accepts = []
        def delayed_accept(channel, *args, **kwargs):
            if str(channel.getsockname()).endswith('/controller.sock'):
                started = time.monotonic(); time.sleep(.105)
                accepts.append(time.monotonic() - started)
            return original_accept(channel, *args, **kwargs)
        original = type(self)('test_observer_trickle_fixture_waits_for_scheduled_server_before_work_deadline')
        result = unittest.TestResult()
        with patch.object(socket.socket, 'accept', delayed_accept):
            original.run(result)
        self.assertEqual(result.errors, [], '\n'.join(error for _, error in result.errors))
        self.assertEqual(result.failures, [], '\n'.join(error for _, error in result.failures))
        self.assertEqual(len(accepts), 4)
        self.assertTrue(all(seconds >= .105 for seconds in accepts))
        self.assertFalse(any(t.name == 'f03c-observer-deadline' for t in threading.enumerate()))

    def test_observer_prepared_connection_setup_failure_closes_its_descriptor(self):
        original_accept = socket.socket.accept; original_prepared = PreparedObserverConnection; owned = []
        def reserve(channel, address):
            result = original_prepared(channel, address); owned.append(result); return result
        def delayed_accept(channel, *args, **kwargs):
            if str(channel.getsockname()).endswith('/controller.sock'):
                time.sleep(.45)  # Beyond the existing finite .4 setup cap.
            return original_accept(channel, *args, **kwargs)
        with patch.object(socket.socket, 'accept', delayed_accept), \
                patch(__name__ + '.PreparedObserverConnection', side_effect=reserve):
            with self.assertRaisesRegex(AssertionError, 'failed to accept'):
                with self.observer_server([{}], prepared_connection=True):
                    self.fail('failed setup yielded a reader')
        self.assertEqual(len(owned), 1)
        self.assertEqual(owned[0].channel.fileno(), -1)
        self.assertFalse(owned[0].claimed)

    def test_observer_trickle_fixture_survives_first_producer_wakeup_delay(self):
        # Actual HTTP observer and original assertion body in all four phases.
        # The .05 fixture injury leaves .06s after the next required .01 write.
        # The former .105 positive injury assumed an unproved 5ms scheduling
        # margin; that late/incomplete producer is a separate refusal control.
        # No clock is mocked and the original .12/.4 reader ends stay owned.
        original = self._observer_trickle_phase
        for delayed in (False, True):
            traces = []
            def traced(client, stop, prefix, chunk, sent):
                trace = {'delayed': delayed, 'prefix_hex': prefix.hex(),
                         'chunk_hex': chunk.hex(), 'waits': [], 'sent': sent}
                traces.append(trace)
                def wait(timeout):
                    before = time.monotonic()
                    selected = .05 if delayed and not trace['waits'] else timeout
                    trace['waits'].append({'requested': timeout, 'selected': selected,
                                           'before': before, 'sent_before': len(sent)})
                    result = stop.wait(selected)
                    trace['waits'][-1].update(after=time.monotonic(), stopped=result)
                    return result
                return original(client, SimpleNamespace(wait=wait), prefix, chunk, sent)
            try:
                with self.subTest(delayed=delayed), patch.object(self, '_observer_trickle_phase', side_effect=traced):
                    self.test_observer_absolute_deadline_interrupts_trickled_http()
                    self.assertEqual(len(traces), 4)
                    self.assertTrue(all(t['waits'] and t['waits'][0]['requested'] == .01 for t in traces))
                    for trace in traces:
                        self._assert_observer_trickle_traffic(trace['sent'])
                        first_wait = trace['waits'][0]
                        post_wait = [stamp for stamp in trace['sent'] if stamp >= first_wait['after']]
                        self.assertGreaterEqual(len(post_wait), 2, 'continuing phase traffic after first actual wait')
                        self.assertGreaterEqual(post_wait[-1] - post_wait[0], first_wait['requested'])
                        self.assertGreaterEqual(trace['sent'][-1] - trace['sent'][0],
                                                first_wait['selected'] + first_wait['requested'])
            finally:
                # This finite local raw record survives even an original guard
                # failure; it is not a product result or a public CI operand.
                print('P244_TRICKLE_TIMESTAMPS ' + json.dumps(traces, sort_keys=True))

    def test_late_fixture_producer_keeps_original_deadline_without_continuing_traffic_credit(self):
        starts = {
            'informational': (b'', b'HTTP/1.1 100 Continue\r\n\r\n'),
            'status': (b'H', b'T'),
            'header': (b'HTTP/1.1 200 OK\r\nX-Slow: ', b'x'),
            'body': (b'HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n', b' ')}
        traces = []
        for phase, (prefix, chunk) in starts.items():
            sent = []; waits = []
            def late(client, stop):
                def wait(timeout):
                    selected = .105 if not waits else .4
                    record = {'requested':timeout, 'selected':selected,
                              'before':time.monotonic(), 'sent_before':len(sent)}
                    waits.append(record)
                    result = stop.wait(selected)
                    record.update(after=time.monotonic(), stopped=result)
                    return result
                return self._observer_trickle_phase(client, SimpleNamespace(wait=wait), prefix, chunk, sent)
            trace = {'phase':phase, 'sent':sent, 'waits':waits}; traces.append(trace)
            try:
                with self.subTest(phase=phase), self.observer_server([late], prepared_connection=True) as (component, paths):
                    component.deadline = time.monotonic() + .12
                    component.command = Mock(return_value=self.dispatcher_bound_result())
                    started = time.monotonic()
                    with self.assertRaisesRegex(TimeoutError, 'deadline'):
                        component.wait_for_terminal()
                    self.assertLess(time.monotonic() - started, .4)
                    self.assertIn(len(sent), (3, 4), 'late producer supplied more than one post-wait write')
                    with self.assertRaisesRegex(AssertionError, 'continuing phase traffic'):
                        self._assert_observer_trickle_traffic(sent)
                    self.assertTrue(waits); self.assertEqual(waits[0]['selected'], .105)
                    self.assertEqual(waits[0]['requested'], .01)
                    self.assertEqual(paths, ['GET /runs/' + 'a' * 32 + ' HTTP/1.1'])
                    self.assertEqual(component.command.call_count, 1)
                    self.assertTrue(component.receipt['observer_watchdogs'][-1]['joined'])
                    self.assertFalse(getattr(component, 'observer_watchdog_leaks', []))
                    self.assertFalse(any(t.name == 'f03c-observer-deadline' for t in threading.enumerate()))
            finally:
                trace['finished'] = time.monotonic()
        print('P244_LATE_PRODUCER_REFUSAL ' + json.dumps(traces, sort_keys=True))

    def test_observer_early_close_stops_and_joins_deadline_watchdog(self):
        def close_early(client, stop):
            client.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{')
        with self.observer_server([close_early]) as (component, paths):
            component.command = Mock(return_value=self.dispatcher_bound_result())
            with self.assertRaises((ValueError, http.client.HTTPException)):
                component.wait_for_terminal()
            self.assertEqual(component.command.call_count, 1)
            self.assertEqual(component.receipt['observer_watchdogs'][-1]['expired'], False)
            self.assertTrue(component.receipt['observer_watchdogs'][-1]['joined'])
            self.assertFalse(any(t.name == 'f03c-observer-deadline' for t in threading.enumerate()))

    def test_observer_outer_alarm_keeps_original_failure_and_joins_watchdog(self):
        def trickle(client, stop):
            client.sendall(b'HTTP/1.1 200 OK\r\nX-Slow: ')
            while not stop.wait(.01):
                client.sendall(b'x')
        with self.observer_server([trickle]) as (component, paths):
            component.command = Mock(return_value=self.dispatcher_bound_result())
            previous = signal.getsignal(signal.SIGALRM)
            alarm = signal.getitimer(signal.ITIMER_REAL)
            def expired(_signum, _frame):
                raise TimeoutError('original outer work alarm')
            try:
                signal.signal(signal.SIGALRM, expired); signal.setitimer(signal.ITIMER_REAL, .06)
                with self.assertRaisesRegex(TimeoutError, 'original outer work alarm'):
                    component.wait_for_terminal()
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0); signal.signal(signal.SIGALRM, previous)
                if alarm[0]:
                    signal.setitimer(signal.ITIMER_REAL, *alarm)
            self.assertTrue(component.receipt['observer_watchdogs'][-1]['joined'])
            self.assertFalse(component.receipt['observer_watchdogs'][-1]['expired'])
            self.assertFalse(any(t.name == 'f03c-observer-deadline' for t in threading.enumerate()))

    def test_observer_query_cap_and_original_owner_exit_do_not_restart(self):
        with self.observer_server([]) as (component, paths):
            component.command = Mock(return_value=self.dispatcher_bound_result())
            component.observe_run = Mock(return_value=self.observer_run('running'))
            with patch('tests.installed_minigraph_component.time.sleep'), \
                    self.assertRaisesRegex(TimeoutError, '225-query'):
                component.wait_for_terminal()
            self.assertEqual(component.observe_run.call_count, 225)
            self.assertEqual(component.command.call_count, 1)
            self.assertEqual(paths, [])
        with self.observer_server([]) as (component, paths):
            component.command = Mock(return_value=self.dispatcher_bound_result())
            with patch.object(runner, '_leader_exited', return_value=True), \
                    self.assertRaisesRegex(ValueError, 'reserved controller exited'):
                component.wait_for_terminal()
            self.assertEqual(component.command.call_count, 1)
            self.assertEqual(paths, [])

    def test_completion_observations_share_original_work_deadline(self):
        with tempfile.TemporaryDirectory(prefix='f03c-work-deadline-') as directory:
            component = self.failure_component(Path(directory)); component.capture_only = False
            component.deadline = 145; clock = [100]
            component.dispatch_once = Mock(side_effect=[self.dispatcher_bound_result(), self.dispatcher_bound_result(True)])
            def observe(expected):
                self.assertEqual(component.deadline, 145)
                clock[0] = 144
                return self.observer_run()
            component.observe_run = observe
            with patch('tests.installed_minigraph_component.time.monotonic', side_effect=lambda: clock[0]):
                component.wait_for_terminal()
            self.assertEqual(component.dispatch_once.call_count, 2)
            component.dispatch_once.reset_mock()
            with patch('tests.installed_minigraph_component.time.monotonic', return_value=145):
                with self.assertRaisesRegex(TimeoutError, '45-second work deadline'):
                    component.wait_for_terminal()
            component.dispatch_once.assert_not_called()

    def test_retained_podman_selection_uses_private_xdg_storage(self):
        from tests.installed_minigraph_component import configure_storage, runtime_environment
        import tomllib
        with tempfile.TemporaryDirectory(prefix='f03c-storage-contract-') as directory:
            root = Path(directory)
            environment = {'PATH': '/fixture/tools', 'HOME': str(root / 'home'),
                'XDG_CONFIG_HOME': str(root / 'configuration'), 'TMPDIR': str(root),
                'XDG_DATA_HOME': str(root / 'data'), 'XDG_RUNTIME_DIR': '/discarded',
                'CONTAINERS_STORAGE_CONF': '/unretained/override',
                'INSTALLED_FIXTURE_TOKEN': 'must-not-reach-runtime', 'CONTAINER_HOST': 'forbidden'}
            store = {'graphRoot': '/reviewed/graph', 'runRoot': '/reviewed/runtime/containers'}
            path = configure_storage(environment, store, '/reviewed/runtime')
            self.assertEqual(path, root / 'configuration/containers/storage.conf')
            self.assertEqual(tomllib.loads(path.read_text()), {'storage': {'driver': 'overlay',
                'graphroot': store['graphRoot'], 'runroot': store['runRoot']}})
            selected = runtime_environment(environment)
            self.assertEqual(selected, {key: environment[key] for key in (
                'PATH', 'HOME', 'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'TMPDIR')})
            self.assertNotIn('CONTAINERS_STORAGE_CONF', environment)
            self.assertNotIn('INSTALLED_FIXTURE_TOKEN', selected)
            self.assertNotIn('CONTAINER_HOST', selected)
            self.assertEqual(selected['XDG_RUNTIME_DIR'], '/reviewed/runtime')
            # Fail closed on reuse instead of overwriting an existing selector.
            with self.assertRaises(FileExistsError):
                configure_storage(environment, store, '/reviewed/runtime')

    def test_scripted_codex_executable_exact_protocol_and_refusals(self):
        executable = fixture.FIXTURE / 'codex_app_server.py'
        version = subprocess.run([str(executable), '--version'], capture_output=True, timeout=2, check=True)
        self.assertEqual(version.stdout, b'codex-cli 0.172.0\n')
        spec = importlib.util.spec_from_file_location('f03c_codex_protocol', executable)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory(prefix='f03c-codex-protocol-') as directory:
            workspace = Path(directory)
            (workspace / 'source.txt').write_text('one fixture change\n')
            (workspace / '.fixture-observations').mkdir()
            process = subprocess.Popen([str(executable), *module.ARGS], cwd=workspace,
                env={'PATH': os.defpath}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, start_new_session=True, bufsize=0)
            self.addCleanup(runner._stop, process)
            deadline = time.monotonic() + 3
            pending = bytearray()
            def read():
                while b'\n' not in pending:
                    remaining = deadline - time.monotonic()
                    self.assertGreater(remaining, 0, 'local fixture protocol deadline')
                    self.assertTrue(select.select([process.stdout], [], [], remaining)[0], 'protocol response deadline')
                    data = os.read(process.stdout.fileno(), 65536)
                    self.assertTrue(data, 'fixture exited before complete response')
                    pending.extend(data)
                line, _, rest = pending.partition(b'\n')
                pending[:] = rest
                return json.loads(line)
            sequence = 0
            def call(method, params, notify=False):
                nonlocal sequence
                sequence += 1
                frame = {'method': method, 'params': params}
                if not notify:
                    frame['id'] = sequence
                process.stdin.write(fixture.canonical(frame) + b'\n')
                return None if notify else read()['result']
            try:
                self.assertIn('0.172.0', call('initialize', {'clientInfo': {'name': 'agent-workflow',
                    'version': '0.2.15'}, 'capabilities': {'experimentalApi': False}})['userAgent'])
                call('initialized', {}, notify=True)
                call('account/login/start', {'type': 'apiKey', 'apiKey': 'synthetic-private-value-no-live-credential'})
                skills = call('skills/list', {'cwds': [str(workspace)], 'forceReload': True})
                for skill in skills['data'][0]['skills']:
                    self.assertEqual(call('skills/config/write', {'path': skill['path'], 'enabled': False}),
                                     {'effectiveEnabled': False})
                confirmed = call('skills/list', {'cwds': [str(workspace)], 'forceReload': True})
                self.assertTrue(all(not row['enabled'] for row in confirmed['data'][0]['skills']))
                definition = yaml.safe_load((fixture.package.ROOT / 'workflows/agents/leaf.yaml').read_text())
                thread = call('thread/start', {'cwd': str(workspace), 'approvalPolicy': 'never',
                    'sandbox': 'read-only', 'baseInstructions': '\n\n' + definition['instructions'],
                    'model': 'configured-model'})['thread']['id']
                assignment = {'claim': 'claim_' + 'a' * 64, 'task': {'id': 'task_original',
                    'skill': 'assess-scope', 'kind': 'scope', 'definition': 'leaf', 'writes': False,
                    'checklist': fixture.admission.CHECKLIST}}
                schema = yaml.safe_load((fixture.package.ROOT / 'workflows/native.yml').read_text())['schemas']['task-report']
                turn = call('turn/start', {'threadId': thread, 'input': [{'type': 'text',
                    'text': 'Original assignment\n\nTask input (JSON):\n' + json.dumps(assignment)}],
                    'outputSchema': schema})['turn']['id']
                usage, report, terminal = read(), read(), read()
                self.assertEqual(terminal['params'], {'threadId': thread,
                    'turn': {'id': turn, 'status': 'completed'}})
                typed = json.loads(report['params']['item']['text'])
                self.assertEqual(typed['evidence'][0]['sha256'], fixture.digest((workspace / 'source.txt').read_bytes()))
                self.assertEqual([row['id'] for row in typed['checklist']], ['assignment', 'evidence', 'scope'])
                self.assertEqual(usage['params']['tokenUsage']['total']['totalTokens'], 0)
                process.wait(timeout=1)
                self.assertEqual(process.returncode, 0)
                [observation] = [json.loads(line) for line in (workspace / '.fixture-observations/codex-turns.jsonl').read_text().splitlines()]
                self.assertEqual((observation['session'], observation['turn']), (thread, turn))
                self.assertEqual(observation['report'], typed)
            finally:
                runner._stop(process)
                process.stdin.close(); process.stdout.close(); process.stderr.close()
            for raw in (b'{"id":1,"method":"unknown","params":{}}\n',
                        b'x' * (module.LIMIT + 1) + b'\n', b'{"id":1,"id":2}\n'):
                refused = subprocess.run([str(executable), *module.ARGS], cwd=workspace,
                    input=raw, capture_output=True, timeout=2, env={'PATH': os.defpath})
                self.assertEqual(refused.returncode, 71)
                self.assertEqual(refused.stdout, b'')

    def test_unbound_admission_capture_retains_full_response_without_start(self):
        spec = importlib.util.spec_from_file_location('f03c_capture_host', fixture.FIXTURE / 'host.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        response = {'bound': False, 'admitted': False, 'diagnostics': ['exact-fixture-rejection'],
                    'occurrences': [{'coordinate': 'original', 'status': 'unadmitted', 'reason': 'fixture'}]}
        class Engine:
            def read_asset(self, name):
                return b'{"request_reference":"requests/fixed.json"}'
            def package_identity(self, **kwargs):
                return {'digest': 'a' * 64}
            def inspect_workflow_pure_v1(self, **kwargs):
                return response
            def inspect_workflow(self, **kwargs):
                raise AssertionError('unadmitted pure response must not reach configured query')
            def start_workflow(self, **kwargs):
                raise AssertionError('admission capture must never start work')
        with tempfile.TemporaryDirectory(prefix='f03c-unbound-capture-') as directory:
            root = Path(directory)
            workspace = root / 'workspace'; workspace.mkdir()
            scope = {'workspace': str(workspace), 'original_root': str(root / 'package')}
            with patch.dict(os.environ, {'XDG_STATE_HOME': str(root / 'state')}):
                result = module.dispatch({'skill': fixture.SKILL, 'scope': scope,
                    'request': {'fixture_version': 1, 'capture_only': True}}, Engine())
                self.assertEqual(result, {'status': 'captured', 'phase': 'pure', 'bound': False})
                [path] = list((root / 'state').rglob('pure.json'))
                self.assertEqual(json.loads(path.read_bytes()), response)
                self.assertEqual(list((root / 'state').rglob('reservation.json')), [])
                # Normal route retains exactly the same fail-closed guard.
                with self.assertRaisesRegex(ValueError, 'pure plan is not bound'):
                    module.dispatch({'skill': fixture.SKILL, 'scope': scope,
                        'request': {'fixture_version': 1}}, Engine())

    def test_frozen_source_and_local_git_identity(self):
        manifest = fixture.check_contract()
        image = json.loads((fixture.FIXTURE / 'image-context.json').read_bytes())
        self.assertEqual(image['parent_id'], fixture.PARENT)
        self.assertEqual(image['parent_digest'], fixture.PARENT_DIGEST)
        for name, expected in image['files'].items():
            self.assertEqual(fixture.digest((fixture.FIXTURE / 'image' / name).read_bytes()), expected)
        with tempfile.TemporaryDirectory(prefix='f03c-pure-contract-') as directory:
            root = Path(directory)
            commits = fixture.seed(root / 'workspace')
            self.assertEqual(commits, image['commits'])
            self.assertEqual(fixture.service(commits), json.loads((fixture.FIXTURE / 'image/service.json').read_bytes()))
            project = fixture.stage(root / 'project', root / 'state')
            for name in fixture.ORIGINALS:
                self.assertEqual((project / 'workflows' / name).read_bytes(),
                                 (fixture.package.ROOT / 'workflows' / name).read_bytes())
            self.assertFalse((project / 'agents.yml').exists())
            self.assertNotIn('workflows/main.yml', (project / 'plugin.yaml').read_text())
        self.assertEqual(manifest['native_turns'], 1)
        containerfile = (fixture.FIXTURE / 'image/Containerfile').read_text()
        instructions = [line.split()[0] for line in containerfile.splitlines() if line and not line.startswith('#')]
        self.assertEqual(instructions, ['FROM', 'COPY', 'COPY', 'COPY', 'COPY', 'COPY', 'ENV', 'LABEL', 'ENTRYPOINT', 'CMD'])
        self.assertIn('ENTRYPOINT []', containerfile)
        for directory in ('/fixture/bin', '/usr/local/bin', '/usr/bin', '/bin'):
            self.assertIn('fake_gh.py ' + directory + '/gh', containerfile)

    def test_transport_exact_reads_and_fail_closed(self):
        gh = transport()
        manifest = json.loads((fixture.FIXTURE / 'image/service.json').read_bytes())
        args = ['api', '--hostname', 'github.com', '--method']
        for route, expected in manifest['get'].items():
            self.assertEqual(json.loads(gh.reply(args + ['GET', route], b'', manifest)), expected)
        graphql = fixture.canonical(manifest['graphql']['input'])
        response = gh.reply(args + ['POST', 'graphql', '--include', '--input', '-'], graphql, manifest)
        self.assertEqual(json.loads(response.split(b'\r\n\r\n', 1)[1]), manifest['graphql']['result'])
        refused = [([], b''), (['run', 'view', '1'], b''),
            (args + ['GET', 'repos/fixture/one-leaf/pulls/18'], b''),
            (args + ['GET', 'user', '--include'], b''),
            (args + ['GET', 'user'], b'{}'),
            (args + ['GET', 'https://github.com/user'], b''),
            (args + ['GET', 'user'], b'x' * (gh.LIMIT + 1)),
            (['api', '--hostname', 'evil.invalid', '--method', 'GET', 'user'], b'')]
        for method in ('PUT', 'PATCH', 'DELETE', 'POST', 'get'):
            refused.append((args + [method, 'user'], b'{}'))
        post = args + ['POST', 'graphql', '--include', '--input', '-']
        for body in (b'{}', b'{', b'{"query":NaN}', b'{"query":"a","query":"b"}',
                     b'{"query":"mutation{mergePullRequest}"}', b'null', b'[]',
                     b'\xff', graphql + b'{}'):
            refused.append((post, body))
        changed = copy.deepcopy(manifest['graphql']['input'])
        changed['variables']['number'] = 18
        refused.append((post, fixture.canonical(changed)))
        for argv, body in refused:
            with self.subTest(argv=argv, body=body[:24]), self.assertRaises(gh.Refused):
                gh.reply(argv, body, manifest)

    def test_original_github_transport_consumes_frozen_routes(self):
        # Only transport parsing runs here. No helper/action/controller process.
        helpers = str(fixture.package.ROOT / 'workflows/helpers')
        with patch.object(sys, 'path', [helpers, *sys.path]):
            from prfix import capture
        gh = transport()
        manifest = json.loads((fixture.FIXTURE / 'image/service.json').read_bytes())
        requests = []
        def run(root, argv, data=None, **kwargs):
            self.assertEqual(argv[0], 'gh')
            requests.append(argv[1:])
            return gh.reply(argv[1:], data or b'', manifest)
        with patch.object(capture, 'run', run):
            provider = capture.GitHub(Path('/unused-pure-fixture'))
            observed = provider.capture(capture.identity(fixture.PR))
            ref = provider.pull_ref(capture.identity(fixture.PR))
        self.assertEqual(observed['metadata']['head']['sha'], manifest['commits']['head'])
        self.assertEqual(ref['object']['sha'], manifest['commits']['head'])
        self.assertEqual(len(requests), 8)
        self.assertEqual(sum(argv[4] == 'POST' for argv in requests), 1)

    def test_fixed_dispatch_reservation_never_restarts_after_lost_start(self):
        spec = importlib.util.spec_from_file_location('f03c_host', fixture.FIXTURE / 'host.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        class Engine:
            starts = 0
            def read_asset(self, name):
                self.assert_name = name
                return b'{"request_reference":"requests/fixed.json"}'
            def package_identity(self, **kwargs):
                return {'digest': 'a' * 64}
            def inspect_workflow_pure_v1(self, **kwargs):
                return {'bound': True, 'identity': 'b' * 64}
            def inspect_workflow(self, **kwargs):
                return {'bound': True, 'identity': 'c' * 64,
                    'selection_binding': 'actual-configured-runner', 'selected_role': 'native',
                    'selected_runtime': 'codex-app-server@0.172.0'}
            def start_workflow(self, **kwargs):
                self.starts += 1
                raise RuntimeError('controlled lost start response')
            def lookup_workflow(self, **kwargs):
                return {'found': False}
        engine = Engine()
        with tempfile.TemporaryDirectory(prefix='f03c-dispatch-contract-') as directory:
            root = Path(directory)
            workspace = root / 'workspace'
            workspace.mkdir()
            context = {'skill': fixture.SKILL, 'request': {'fixture_version': 1},
                'scope': {'workspace': str(workspace), 'original_root': str(root / 'package')}}
            with patch.dict(os.environ, {'XDG_STATE_HOME': str(root / 'state')}):
                with self.assertRaisesRegex(RuntimeError, 'lost start'):
                    module.dispatch(context, engine)
                self.assertEqual(module.dispatch(context, engine), {'status': 'waiting', 'uncertain': True})
                self.assertEqual(engine.starts, 1)
                with self.assertRaises(ValueError):
                    module.dispatch({**context, 'request': {'workflow': '/arbitrary'}}, engine)

    def test_held_reservation_lock_fails_bounded_and_releases_own_descriptor(self):
        spec = importlib.util.spec_from_file_location('f03c_locked_host', fixture.FIXTURE / 'host.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        class Engine:
            def read_asset(self, name):
                return b'{"request_reference":"requests/fixed.json"}'
            def package_identity(self, **kwargs):
                return {'digest': 'a' * 64}
        with tempfile.TemporaryDirectory(prefix='f03c-held-lock-contract-') as directory:
            root = Path(directory)
            workspace = root / 'workspace'
            workspace.mkdir()
            scope = {'workspace': str(workspace), 'original_root': str(root / 'package')}
            key = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
            retained = root / 'state/f03c-dispatch' / key
            retained.mkdir(parents=True)
            lock_path = retained / 'reservation.lock'
            with lock_path.open('a') as owner:
                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
                started = time.monotonic()
                with patch.dict(os.environ, {'XDG_STATE_HOME': str(root / 'state')}):
                    with self.assertRaisesRegex(TimeoutError, 'reservation lock deadline'):
                        module.dispatch({'skill': fixture.SKILL,
                            'request': {'fixture_version': 1}, 'scope': scope}, Engine())
                self.assertLess(time.monotonic() - started, 1)
                self.assertFalse((retained / 'reservation.json').exists())
            # The contender did not retain a lock or descriptor after failure.
            with lock_path.open('a') as independent:
                fcntl.flock(independent, fcntl.LOCK_EX | fcntl.LOCK_NB)


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and
    os.environ.get('CF_F03C_RUN_MINIGRAPH') == '1',
    'explicit reviewed bundle/image prerequisites and minigraph execution authorization required')
class InstalledMinigraphCodex(unittest.TestCase):
    def test_four_helper_native_accept_boundary(self):
        from tests.installed_minigraph_component import Minigraph
        component = Minigraph(self)
        component.prepare()
        component.execute()
