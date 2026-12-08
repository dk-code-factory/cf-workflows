"""Feedback source, process, SQL and retained-evidence boundaries."""
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import yaml

from cf_workflows import admission, package, runtime_package
from scripts import run_test_pieces as runner
from tests import installed_feedback_fixture as fixture
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_feedback_evidence import Closure
from tests import installed_feedback_evidence as evidence
from tests.installed_session_component import Leaf


class FeedbackBoundaryContract(unittest.TestCase):
    def component(self, directory):
        value = FeedbackBoundary.__new__(FeedbackBoundary)
        value.base = Path(directory) / 'private'; value.base.mkdir()
        value.workspace = value.base / 'workspace'; value.workspace.mkdir()
        value.evidence = Path(directory) / 'evidence'; value.evidence.mkdir(mode=0o700)
        value.namespace = value.base / 'namespace'
        value.request_key = 'a' * 64
        value.retained = value.base / 'state/cf-workflows/installed-sessions' / value.request_key
        value.retained.mkdir(parents=True)
        value.request_id = 'f03f-feedback-read'
        value.request_path = value.base / 'request.json'; value.request_path.write_bytes(fixture.canonical(fixture.public_request()))
        value.installed = value.base / 'installed'
        value.case = self; value.receipt = {}; value.capture_number = 0
        value.deadline = time.monotonic() + 2
        value.completed = False; value.runtime_ready = False
        value.original = {}; value.forbidden = value.base / 'forbidden'
        return value


    def test_public_command_fake_clock_clamps_cancels_and_preserves_timeout_evidence(self):
        for broken_capture in (False, True):
            with self.subTest(broken_capture=broken_capture), tempfile.TemporaryDirectory(prefix='feedback-command-clock-') as directory:
                component = self.component(directory)
                component.cli = '/not-executed'; component.environment = {'INSTALLED_FIXTURE_TOKEN': 'private-token'}
                clock = SimpleNamespace(now=100.0)
                component.deadline = 100.035
                process = SimpleNamespace(pid=123, returncode=None)
                def launch(*args, **kwargs):
                    kwargs['stdout'].write(b'{"partial":'); kwargs['stdout'].flush()
                    kwargs['stderr'].write(b'private diagnostic'); kwargs['stderr'].flush()
                    return process
                def stop(owned):
                    self.assertIs(owned, process)
                    self.assertIsNone(owned.returncode)
                    owned.returncode = -15
                def sleep(seconds):
                    self.assertGreater(seconds, 0); self.assertLessEqual(seconds, .01)
                    clock.now += seconds
                with patch('tests.installed_feedback_component.time.monotonic', side_effect=lambda: clock.now), \
                        patch('tests.installed_feedback_component.time.sleep', side_effect=sleep), \
                        patch('tests.installed_feedback_component.subprocess.Popen', side_effect=launch) as launch_mock, \
                        patch.object(runner, '_leader_exited', return_value=False), \
                        patch.object(runner, '_stop', side_effect=stop) as stop_mock:
                    digest_context = patch('tests.installed_feedback_component.digest', side_effect=OSError('capture failed')) if broken_capture else patch('tests.installed_feedback_component.digest', wraps=fixture.digest)
                    with digest_context, self.assertRaisesRegex(TimeoutError, 'bounded CLI exceeded deadline: plugin'):
                        component.command('plugin', 'dispatch', limit=30)
                    record = component.receipt['commands'][0]
                    self.assertAlmostEqual(record['timeout_seconds'], .035)
                    self.assertAlmostEqual(component.deadline, 100.035)
                    self.assertEqual(record['returncode'], -15)
                    self.assertEqual(record['error_type'], 'TimeoutError')
                    self.assertEqual(record['outcome'], 'error')
                    self.assertEqual((component.evidence / 'command-1.stdout').read_bytes(), b'{"partial":')
                    self.assertEqual((component.evidence / 'command-1.stderr').read_bytes(), b'private diagnostic')
                    self.assertEqual((component.evidence / 'command-1.stdout').stat().st_mode & 0o777, 0o600)
                    if broken_capture: self.assertEqual(record['capture_errors'], {'stdout': 'OSError', 'stderr': 'OSError'})
                    stop_mock.assert_called_once_with(process)
                    with self.assertRaisesRegex(TimeoutError, '45-second work deadline'):
                        component.command('plugin', 'dispatch', limit=30)
                    launch_mock.assert_called_once()  # Expiry cannot launch another dispatch.

    def test_public_command_retains_real_child_partial_output_after_owned_reap(self):
        with tempfile.TemporaryDirectory(prefix='feedback-command-child-') as directory:
            component = self.component(directory)
            child = component.base / 'partial-command'
            child.write_text('#!' + sys.executable + '\nimport os, time\nos.write(1, b\'{"partial":\')\nos.write(2, b\'private diagnostic\')\ntime.sleep(10)\n')
            child.chmod(0o700)
            component.cli = str(child); component.environment = {'INSTALLED_FIXTURE_TOKEN': 'private-token'}
            component.deadline = time.monotonic() + .4
            with self.assertRaisesRegex(TimeoutError, 'bounded CLI exceeded deadline: plugin'):
                component.command('plugin', 'dispatch', limit=30)
            record = component.receipt['commands'][0]
            self.assertEqual(Path(record['stdout']['path']).read_bytes(), b'{"partial":')
            self.assertEqual(Path(record['stderr']['path']).read_bytes(), b'private diagnostic')
            self.assertIsNotNone(record['returncode'])
            self.assertFalse(Path('/proc', str(record['pid'])).exists())
            self.assertNotIn('cleanup_error', record)

    def test_public_command_refuses_oversized_retained_output(self):
        with tempfile.TemporaryDirectory(prefix='feedback-command-overflow-') as directory:
            component = self.component(directory)
            component.cli = '/not-executed'; component.environment = {'INSTALLED_FIXTURE_TOKEN': 'private-token'}
            process = SimpleNamespace(pid=123, returncode=None)
            def launch(*args, **kwargs):
                kwargs['stdout'].write(b'x' * (1048576 + 1)); kwargs['stdout'].flush()
                return process
            def stop(owned): owned.returncode = 0
            with patch('tests.installed_feedback_component.subprocess.Popen', side_effect=launch), \
                    patch.object(runner, '_leader_exited', return_value=True), \
                    patch.object(runner, '_stop', side_effect=stop), \
                    self.assertRaisesRegex(ValueError, 'output exceeds evidence limit'):
                component.command('plugin', 'dispatch', limit=30)
            record = component.receipt['commands'][0]
            self.assertEqual(record['stdout']['bytes'], 1048576)
            self.assertEqual(record['stdout']['total_bytes'], 1048577)
            self.assertTrue(record['stdout']['truncated'])

    def test_stage_preserves_complete_public_workflow_and_definition_maps(self):
        fixture.check_contract()
        with tempfile.TemporaryDirectory(prefix='feedback-source-contract-') as directory:
            source = fixture.stage(Path(directory) / 'project')
            for relative, expected in fixture.source_files().items():
                if relative.startswith('project/workflows/'):
                    path = source / relative.removeprefix('project/')
                    self.assertEqual(fixture.digest(path.read_bytes()), expected, relative)
            descriptor = package.parse_descriptor((source / 'plugin.yaml').read_bytes())
            entry = next(x for x in descriptor['skills'] if x['name'] == fixture.ENTRY)
            self.assertEqual(entry['workflow'], fixture.WORKFLOW)
            self.assertEqual(entry['host-dispatcher']['entrypoint'], runtime_package.ENTRYPOINT)
            self.assertEqual((source / runtime_package.ENTRYPOINT).read_bytes(), runtime_package.ENTRY_SOURCE)
            workflow = yaml.safe_load((source / fixture.WORKFLOW).read_text())
            self.assertEqual(workflow['jobs']['feedback']['uses'], 'workflows/main.yml')
            self.assertEqual(workflow['jobs']['feedback']['with']['tasks'], ['read-feedback'])
            originals = {name: (source / 'workflows' / name).read_bytes()
                         for name in ('main.yml', 'cycle.yml', 'stage.yml', 'task.yml', 'native.yml', 'helper.yml')}
            for name, data in originals.items():
                self.assertEqual(data, (package.ROOT / 'workflows' / name).read_bytes())
            prepare = (source / 'workflows/helpers/prfix/prepare.py').read_text()
            self.assertIn('{"leaf", "reviewer", "verifier", "fixer", "audience"}', prepare)
            for role in ('reviewer', 'verifier', 'fixer'):
                self.assertIn('high', (source / 'workflows/agents' / (role + '.yaml')).read_text())

    def test_request_and_seed_match_existing_immutable_transport(self):
        request = fixture.public_request()['inputs']
        self.assertEqual(request['phase'], 'run')
        self.assertNotIn('component_controls', request)
        self.assertIsNone(request['configuration'])
        self.assertEqual(request['deployment']['execution']['image'], fixture.IMAGE)
        admission.resolve_deployment(request['deployment'])
        with tempfile.TemporaryDirectory(prefix='feedback-seed-contract-') as directory:
            commits = fixture.seed(Path(directory) / 'workspace')
            context = json.loads((fixture.FIXTURE / 'image-context.json').read_bytes())
            self.assertEqual(commits, context['commits'])
            frozen = json.loads((fixture.FIXTURE / 'image/service.json').read_bytes())
            self.assertEqual(frozen['commits'], commits)

    def endpoint(self, workspace):
        spec = importlib.util.spec_from_file_location('feedback_hold', fixture.FIXTURE / 'hold_codex.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        endpoint = module.Endpoint(workspace)
        return module, endpoint

    def test_scripted_endpoint_holds_authentic_assignment_without_a_report(self):
        with tempfile.TemporaryDirectory(prefix='feedback-hold-contract-') as directory:
            root = Path(directory); (root / '.fixture-observations').mkdir()
            module, endpoint = self.endpoint(root)
            endpoint.state = 'turn'
            fields = ['complete', 'checklist', 'findings', 'evidence', 'blockers', 'dispositions',
                      'changes', 'commit_message', 'operations', 'audience', 'deliverables']
            task = {'id': 'unit-task', 'skill': 'read-feedback', 'definition': 'leaf',
                    'kind': 'inspection', 'writes': False}
            assignment = {'claim': 'unit-claim', 'task': task}
            frame = {'id': 1, 'method': 'turn/start', 'params': {'threadId': endpoint.thread,
                'input': [{'type': 'text', 'text': 'Original task\n\nTask input (JSON):\n' + json.dumps(assignment)}],
                'outputSchema': {'required': fields, 'additionalProperties': False}}}
            output = endpoint.handle(frame)
            self.assertEqual(output, [{'id': 1, 'result': {'turn': {'id': endpoint.turn}}}])
            self.assertEqual(endpoint.state, 'held'); self.assertFalse(endpoint.complete)
            held = json.loads((root / '.fixture-observations/codex-held.jsonl').read_bytes())
            self.assertEqual(held['assignment'], assignment)
            self.assertFalse(held['report_emitted']); self.assertNotIn('report', held)
            with self.assertRaises(ValueError):
                endpoint.handle(frame)  # No repeated turn or completion fallback.
            _, wrong = self.endpoint(root); wrong.state = 'turn'
            frame['params']['threadId'] = wrong.thread
            frame['params']['input'][0]['text'] = 'Task\n\nTask input (JSON):\n' + json.dumps(
                {'claim': 'unit-claim', 'task': {**task, 'skill': 'assess-scope'}})
            with self.assertRaises(ValueError):
                wrong.handle(frame)
            source = (fixture.FIXTURE / 'hold_codex.py').read_text()
            self.assertIn('signal.alarm(10)', source)
            self.assertNotIn('import subprocess', source)
            self.assertNotIn("'method': 'turn/completed'", source)
            definition = yaml.safe_load((package.ROOT / 'workflows/agents/leaf.yaml').read_text())
            self.assertEqual(fixture.digest(definition['instructions'].encode()), module.INSTRUCTIONS)

    def test_dispatch_failure_retains_body_before_assertion_and_cleanup(self):
        with tempfile.TemporaryDirectory(prefix='feedback-failure-body-') as directory:
            component = self.component(directory)
            path = component.retained / 'workflows' / (component.request_key + '.json')
            path.parent.mkdir(); path.write_bytes(b'{"raw-original-unbound":true}\n')
            component.command = Mock(side_effect=AssertionError('original dispatch failure'))
            with self.assertRaisesRegex(AssertionError, 'original dispatch failure'):
                component.dispatch_public('failed-public-start')
            first = Path(component.receipt['material_captures'][0]['directory']) / 'reservation.json'
            self.assertEqual(first.read_bytes(), path.read_bytes())
            def cleanup(_self):
                self.assertTrue(first.exists())
                self.assertEqual(component.receipt['failure_evidence']['materials'], 'captured')
                shutil.rmtree(component.base)
            class FailingCase(unittest.TestCase):
                def runTest(inner):
                    inner.addCleanup(component.finish)
                    inner.fail('original runtime classification')
            result = unittest.TestResult()
            with patch.object(Leaf, 'finish', cleanup):
                FailingCase().run(result)
            self.assertEqual(len(result.failures), 1)
            self.assertEqual(result.errors, [])
            self.assertIn('original runtime classification', result.failures[0][1])
            self.assertEqual(first.read_bytes(), b'{"raw-original-unbound":true}\n')
            self.assertTrue((component.evidence / 'receipt.json').exists())

    def test_material_capture_refuses_outside_symlink_and_missing_required_body(self):
        with tempfile.TemporaryDirectory(prefix='feedback-owned-material-') as directory:
            component = self.component(directory)
            outside = Path(directory) / 'unowned.json'; outside.write_bytes(b'{"unchanged":true}')
            outer = component.retained / 'outer-request.json'; outer.symlink_to(outside)
            component.capture_materials('unreadable')
            capture = component.receipt['material_captures'][-1]
            self.assertEqual(capture['records']['outer-request.json']['status'], 'error')
            self.assertEqual(capture['records']['reservation.json']['status'], 'missing')
            with self.assertRaises(AssertionError):
                component.require_materials()
            self.assertEqual(outside.read_bytes(), b'{"unchanged":true}')
            self.assertFalse((Path(capture['directory']) / 'outer-request.json').exists())


    def response(self, status='waiting', run_id='a' * 32):
        terminal = status == 'blocked'
        return {'status': status, 'run_id': run_id, 'target_execution': 'requested',
            'engine_status': {'plan_identity': 'b' * 64},
            'workflow_result': {'terminal': terminal, 'ready': False, 'succeeded': False, 'plan_identity': 'b' * 64},
            'error': {'path': 'workflow_result'}}


    def attention_case(self, directory):
        component = self.component(directory); component.boundary = 'stopped-attention-reentry'
        order = []
        component.start_controller = lambda: order.append('start-controller')
        component.stop_controller = lambda: order.append('stock-stop-reap')
        second = self.response()
        for name in ('engine_status', 'workflow_result'):
            second[name].update(workflow={'run_id': 'a' * 32, 'status': 'needs_attention'}, terminal=False, succeeded=False)
        component.dispatch_public = Mock(side_effect=[self.response(), second])
        component.require_materials = Mock(return_value={'workflow': {'expected_identity': 'b' * 64}, 'attempted': True})
        component.capture_materials = Mock()
        component.capture_stable = lambda label: order.append('stable-' + label)
        component.observe_root = lambda value: component.receipt.update(root_observation={'status': 'running'})
        baseline = {'roots': [{'id': 'a' * 32, 'workflow_ref': fixture.WORKFLOW, 'status': 'needs_attention'}],
            'admission_root_ids': ['a' * 32], 'counts': {'runs': 3, 'attempts': 1, 'workers': 0, 'messages': 0},
            'action_operations': [{'operation': 'snapshot_request'}], 'provider_observations': []}
        after = json.loads(json.dumps(baseline))
        def capture(label):
            order.append(label)
            return baseline if label == 'stopped-baseline' else after
        component.runtime_snapshot = capture
        component.attention_binding = Mock(return_value={'generation': 1, 'original': 'unchanged'})
        return component, order, baseline, after, second


    def test_attention_binding_reads_real_sqlite_generation_and_owned_configuration(self):
        with tempfile.TemporaryDirectory(prefix='feedback-attention-binding-') as directory:
            component = self.component(directory)
            files = [('agents_sha256', component.workspace / 'agents.yml'),
                ('request_sha256', component.request_path),
                ('storage_config_sha256', component.base / 'storage.conf'),
                ('provider_fixture_sha256', component.workspace / 'bridge/hold_codex.py')]
            for key, path in files:
                path.parent.mkdir(exist_ok=True)
                if not path.exists(): path.write_bytes(key.encode())
                component.receipt[key] = fixture.digest(path.read_bytes())
            component.receipt['storage_config_path'] = str(component.base / 'storage.conf')
            database = component.evidence / 'engine.sqlite'
            record = {'id': 'a' * 32, 'origin_run_id': 'a' * 32, 'execution_generation': 1,
                'native_plan_sha': 'b' * 64, 'status': 'needs_attention', 'workflow_ref': fixture.WORKFLOW}
            with sqlite3.connect(database) as connection:
                connection.execute('CREATE TABLE runs(id TEXT, generation INTEGER, origin_id TEXT, owner TEXT, record TEXT)')
                connection.execute('INSERT INTO runs VALUES(?,?,?,?,?)',
                    ('a' * 32, 1, 'a' * 32, 'original-owner', fixture.canonical(record).decode()))
            captured = {'engine_database': str(database)}
            value = component.attention_binding(captured, 'a' * 32, 'b' * 64)
            self.assertEqual(value['generation'], 1)
            self.assertEqual(value['owner'], 'original-owner')
            with sqlite3.connect(database) as connection:
                connection.execute('UPDATE runs SET record=?', (fixture.canonical(dict(record, status='canceled')).decode(),))
            terminal = component.attention_binding(captured, 'a' * 32, 'b' * 64, status='canceled')
            self.assertNotEqual(terminal['root_record_sha256'], value['root_record_sha256'])
            with self.assertRaises(AssertionError):
                component.attention_binding(captured, 'a' * 32, 'b' * 64)
            with sqlite3.connect(database) as connection:
                connection.execute('UPDATE runs SET record=?', (fixture.canonical(record).decode(),))
            for mutation in ('configuration',):
                with self.subTest(mutation=mutation):
                    if mutation == 'generation':
                        with sqlite3.connect(database) as connection: connection.execute('UPDATE runs SET generation=2')
                    elif mutation == 'plan':
                        with sqlite3.connect(database) as connection:
                            connection.execute('UPDATE runs SET generation=1,record=?',
                                (fixture.canonical(dict(record, native_plan_sha='c' * 64)).decode(),))
                    elif mutation == 'configuration':
                        with sqlite3.connect(database) as connection:
                            connection.execute('UPDATE runs SET record=?', (fixture.canonical(record).decode(),))
                        (component.workspace / 'agents.yml').write_bytes(b'changed')
                    else:
                        component.deadline = time.monotonic() - 1
                    with self.assertRaises((AssertionError, TimeoutError)):
                        component.attention_binding(captured, 'a' * 32, 'b' * 64)


    def test_public_cancel_partial_streams_retained_after_real_child_timeout_and_reap(self):
        with tempfile.TemporaryDirectory(prefix='feedback-cancel-child-') as directory:
            component = self.component(directory)
            component.receipt['root_observation'] = {'id': 'a' * 32}
            child = component.base / 'partial-cancel'
            child.write_text('#!' + sys.executable + '\nimport os,time\nos.write(1,b\'cancel partial\')\nos.write(2,b\'private diagnostic\')\ntime.sleep(10)\n')
            child.chmod(0o700)
            component.cli = str(child); component.environment = {'INSTALLED_FIXTURE_TOKEN': 'private-token'}
            with self.assertRaisesRegex(TimeoutError, 'bounded CLI exceeded deadline: cancel'):
                component.command('cancel', '--workspace', str(component.workspace), '--timeout', '2s', 'a' * 32, limit=.2)
            record = component.receipt['commands'][0]
            self.assertEqual(Path(record['stdout']['path']).read_bytes(), b'cancel partial')
            self.assertEqual(Path(record['stderr']['path']).read_bytes(), b'private diagnostic')
            self.assertFalse(Path('/proc', str(record['pid'])).exists())
            self.assertNotIn('cleanup_error', record)
            with self.assertRaises(ValueError): component.command('cancel', 'c' * 32)

    def test_owned_get_obeys_cancel_setup_absolute_deadline_and_joins_watchdog(self):
        with tempfile.TemporaryDirectory(prefix='f3c-', dir=Path(__file__).resolve().parents[2]) as directory:
            component = self.component(directory)
            state = component.workspace / '.agent-workflow'; state.mkdir()
            address = Path(directory) / 's'
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(address)); address.chmod(0o600); listener.listen()
            locator = state / 'controller.address'; locator.write_text(str(address)); locator.chmod(0o600)
            component.controller = SimpleNamespace(pid=os.getpid())
            def serve(channel):
                channel.recv(4096)
                time.sleep(.08)  # Exceeds the smaller shared setup remainder, under the default1s request.
            try:
                started = time.monotonic()
                with self.unix_peer(listener, serve) as peer, patch.object(runner, '_leader_exited', return_value=False):
                    with self.assertRaisesRegex(TimeoutError, 'observer .*deadline'):
                        component.owned_get('/health', {}, until=started + .03)
                self.assertLess(time.monotonic() - started, .4)
                self.assertTrue(peer.joined)
                self.assertTrue(all(x['joined'] for x in component.receipt['observer_watchdogs']))
            finally:
                listener.close()


    @contextmanager
    def unix_peer(self, listener, handler):
        """Owned test peer: cancellable accept/read, joined before caller teardown."""
        listener.settimeout(.02)
        cancel = threading.Event()
        peer = SimpleNamespace(errors=[], joined=False)
        until = time.monotonic() + .5
        def serve():
            try:
                while not cancel.is_set() and time.monotonic() < until:
                    try:
                        channel, _ = listener.accept()
                    except socket.timeout:
                        continue
                    with channel:
                        channel.settimeout(.1)
                        handler(channel)
                    return
            except Exception as error:
                peer.errors.append(error)
        peer.thread = threading.Thread(target=serve, name='feedback-pure-unix-peer', daemon=False)
        peer.thread.start()
        try:
            yield peer
        finally:
            original = sys.exception()
            cancel.set(); peer.thread.join(.7)
            peer.joined = not peer.thread.is_alive()
            problem = None
            if not peer.joined:
                problem = AssertionError('owned Unix test peer did not join')
            elif peer.errors:
                problem = AssertionError('owned Unix test peer failed: ' + repr(peer.errors[0]))
            if problem is not None:
                if original is None:
                    raise problem
                original.add_note(str(problem))  # Preserve the original client failure.

    def test_owned_socket_health_and_root_fail_closed_without_other_endpoints(self):
        # A local Unix test peer exercises real framing/peercred; no engine runs.
        with tempfile.TemporaryDirectory(prefix='f3g-', dir=Path(__file__).resolve().parents[2]) as directory:
            component = self.component(directory)
            state = component.workspace / '.agent-workflow'; state.mkdir()
            address = Path(directory) / 's'
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            listener.bind(str(address)); address.chmod(0o600); listener.listen()
            locator = state / 'controller.address'; locator.write_text(str(address)); locator.chmod(0o600)
            component.controller = SimpleNamespace(pid=os.getpid())
            frames = [({'version': 1, 'engine_version': '0.2.15'}, '/health',
                       {'version': 1, 'engine_version': '0.2.15'}, None),
                      ({'id': 'b' * 32, 'jobs': {}, 'status': 'running'}, '/runs/' + 'a' * 32,
                       {'id': 'a' * 32}, 'binding changed')]
            try:
                for body, path, expected, error in frames:
                    def serve(channel):
                        request = channel.recv(4096)
                        self.assertIn(('GET ' + path + ' HTTP/1.1').encode(), request)
                        raw = json.dumps(body).encode()
                        channel.sendall(b'HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: ' +
                                        str(len(raw)).encode() + b'\r\n\r\n' + raw)
                    with self.unix_peer(listener, serve) as peer:
                        with patch.object(runner, '_leader_exited', return_value=False):
                            if error:
                                with self.assertRaisesRegex(ValueError, error):
                                    component.owned_get(path, expected)
                            else:
                                self.assertEqual(component.owned_get(path, expected), body)
                    self.assertTrue(peer.joined)
                with self.assertRaisesRegex(ValueError, 'fixed fixture GET'):
                    component.owned_get('/runs/../../stop', {})
                self.assertTrue(all(x['joined'] for x in component.receipt['observer_watchdogs']))
            finally:
                listener.close()

    def test_expired_preconnect_without_client_joins_peer_preserving_original_timeout(self):
        with tempfile.TemporaryDirectory(prefix='f3x-', dir=Path(__file__).resolve().parents[2]) as directory:
            component = self.component(directory); component.deadline = time.monotonic() - 1
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            address = Path(directory) / 's'; listener.bind(str(address)); listener.listen()
            called = Mock()
            component.observer_identity = Mock(return_value={'address': str(address)})
            started = time.monotonic()
            try:
                with self.assertRaisesRegex(TimeoutError, '45-second work deadline'):
                    with self.unix_peer(listener, called) as peer:
                        component.owned_get('/health', {})
                self.assertTrue(peer.joined); self.assertFalse(peer.thread.is_alive())
                self.assertFalse(peer.thread.daemon); self.assertEqual(peer.errors, [])
                called.assert_not_called(); self.assertLess(time.monotonic() - started, .8)
            finally:
                listener.close()

    def test_peer_exception_is_retained_without_replacing_client_failure(self):
        with tempfile.TemporaryDirectory(prefix='f3p-', dir=Path(__file__).resolve().parents[2]) as directory:
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            address = Path(directory) / 's'; listener.bind(str(address)); listener.listen()
            def invalid(_channel):
                raise ValueError('original peer protocol failure')
            try:
                with self.assertRaisesRegex(TimeoutError, 'original client timeout') as raised:
                    with self.unix_peer(listener, invalid) as peer:
                        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                            client.settimeout(.2); client.connect(str(address))
                        peer.thread.join(.3)
                        raise TimeoutError('original client timeout')
                self.assertTrue(peer.joined); self.assertFalse(peer.thread.is_alive())
                self.assertEqual(len(peer.errors), 1)
                self.assertIn('original peer protocol failure', repr(peer.errors[0]))
                self.assertIn('original peer protocol failure', str(raised.exception.__notes__))
            finally:
                listener.close()

    def test_private_scratch_socket_bound_and_shutdown_before_removal(self):
        with tempfile.TemporaryDirectory(prefix='f3-test-', dir=Path(__file__).resolve().parents[2]) as directory, \
                patch.dict(os.environ, {'TMPDIR': directory}):
            component = self.component(directory); component.environment = {}
            component.configure_short_tmp()
            first = component.short_tmp
            other = Path(tempfile.mkdtemp(prefix='f3-', dir=directory))
            try:
                self.assertNotEqual(first, other)
                path = first / 'aw-task-state-4294967295/rpc.sock'; path.parent.mkdir()
                channel = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    channel.bind(str(path))
                    self.assertLessEqual(len(os.fsencode(path)), 107)
                finally:
                    channel.close()
                component.cleanup_short_tmp()  # Refuses deletion before stock stop proof.
                self.assertTrue(first.exists()); self.assertFalse(component.receipt['short_tmp']['removed'])
                component.short_tmp_fd = os.open(first, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                component.receipt['cleanup'] = {'address_removed': True, 'leftover_pids': []}
                component.cleanup_short_tmp()
                self.assertFalse(first.exists()); self.assertTrue(component.receipt['short_tmp']['removed'])
            finally:
                if component.short_tmp_fd is not None:
                    os.close(component.short_tmp_fd)
                shutil.rmtree(first, ignore_errors=True); other.rmdir()

    def test_readonly_database_snapshot_preserves_actual_records_before_removal(self):
        with tempfile.TemporaryDirectory(prefix='feedback-database-capture-') as directory:
            component = self.component(directory)
            state = component.workspace / '.agent-workflow'; state.mkdir()
            source = state / 'state.db'
            with sqlite3.connect(source) as database:
                database.execute('CREATE TABLE runs(id TEXT, origin_id TEXT, record TEXT)')
                root = {'id': 'a' * 32, 'status': 'canceled', 'workflow_ref': fixture.WORKFLOW}
                database.execute('INSERT INTO runs VALUES(?,?,?)', ('a' * 32, 'a' * 32, json.dumps(root)))
                database.execute('CREATE TABLE admission_requests(run_id TEXT)')
                database.execute('INSERT INTO admission_requests VALUES(?)', ('a' * 32,))
                for name in ('attempts', 'action_attempts', 'workers', 'messages', 'invocations'):
                    database.execute('CREATE TABLE ' + name + '(record TEXT)')
                database.execute('INSERT INTO action_attempts VALUES(?)', (json.dumps({'input': {}}),))
            value = component.runtime_snapshot('stopped-test')
            self.assertEqual(value['counts']['runs'], 1)
            self.assertEqual(value['counts']['action_attempts'], 1)
            self.assertIsNone(value['action_operations'][0]['operation'])
            component.require_one_root(value, 'a' * 32)
            shutil.rmtree(component.base)
            with sqlite3.connect(value['engine_database']) as retained:
                self.assertEqual(json.loads(retained.execute('SELECT record FROM runs').fetchone()[0]), root)

    def closure_fixture(self, component):
        state = component.workspace / '.agent-workflow'; state.mkdir()
        component.namespace.mkdir(parents=True)
        artifacts = component.namespace / 'artifacts'; artifacts.mkdir()
        def body(value):
            raw = admission.canonical(value); reference = 'artifacts/' + fixture.digest(raw) + '.json'
            (component.namespace / reference).write_bytes(raw)
            return reference
        request = body({'snapshot': 'actual fixture request'})
        runtime = body({'runtime_controls': 'retained native controls'})
        assignment = body({'runtime': runtime})
        plan = body({'logical_run': 'unit-run', 'assignment': assignment})
        preparation = body({'result': {'output': {'logical_run': 'unit-run', 'plan': plan}}})
        directory = component.namespace / 'preparations'; directory.mkdir()
        (directory / ('e' * 64 + '.json')).write_bytes(admission.canonical({'artifact': preparation}))
        source = state / 'state.db'
        with sqlite3.connect(source) as database:
            database.execute('CREATE TABLE runs(id TEXT, origin_id TEXT, record TEXT)')
            root = {'id': 'a' * 32, 'status': 'canceled', 'workflow_ref': fixture.WORKFLOW}
            child = {'id': 'b' * 32, 'status': 'succeeded', 'workflow_ref': 'workflows/main.yml',
                     'jobs': {'snapshot': {'output': {'snapshot': request}}}}
            for row in (root, child):
                database.execute('INSERT INTO runs VALUES(?,?,?)', (row['id'], root['id'], json.dumps(row)))
            database.execute('CREATE TABLE admission_requests(run_id TEXT)')
            database.execute('INSERT INTO admission_requests VALUES(?)', (root['id'],))
            database.execute('CREATE TABLE attempts(id TEXT,run_id TEXT,record TEXT)')
            database.execute('INSERT INTO attempts VALUES(?,?,?)', ('prepare-attempt', child['id'], '{}'))
            database.execute('CREATE TABLE action_attempts(attempt_id TEXT,record TEXT)')
            action = {'state': 'completed', 'input': {'operation': 'prepare'},
                      'result': {'output': {'logical_run': 'unit-run', 'plan': plan},
                                 'evidence': {'preparation': 'e' * 64}}}
            database.execute('INSERT INTO action_attempts VALUES(?,?)', ('prepare-attempt', json.dumps(action)))
            database.execute('CREATE TABLE workers(id TEXT,run_id TEXT,record TEXT)')
            database.execute('CREATE TABLE messages(worker_id TEXT,record TEXT)')
            database.execute('CREATE TABLE invocations(run_id TEXT,record TEXT)')
        directory = component.namespace / 'runs'; directory.mkdir()
        ledger = directory / (fixture.digest(b'unit-run') + '.sqlite')
        with sqlite3.connect(ledger) as database:
            database.execute('CREATE TABLE claims(assignment TEXT,report TEXT)')
            database.execute('CREATE TABLE operations(input TEXT,result TEXT)')
            database.execute('INSERT INTO claims VALUES(?,?)', (json.dumps({'assignment': assignment}), ''))
        component.receipt['original_root'] = root['id']
        return {'engine': source, 'root': root, 'child': child, 'references':
                {request, runtime, assignment, plan, preparation}, 'body': body, 'assignment': assignment}

    def production_snapshot_fixture(self, component, *, snapshot_entry=None, **changes):
        # Import the unchanged installed action code via the existing helper
        # fixture bootstrap. No subprocess/provider/controller is used here.
        from tests import dk_pr_fix as _helpers  # noqa: F401
        import action
        from prfix.core import STATE_ENV, state_directory
        component.namespace.mkdir(parents=True)
        request = {**fixture.REQUEST, 'pr': 'https://github.com/owner/repo/pull/7',
                   'logical_run': 'snapshot-only', **changes}
        raw = admission.canonical(request)
        reference = 'requests/' + fixture.digest(raw) + '.json'
        inputs = {'operation': 'snapshot_request', 'payload': {'request': reference}}
        if snapshot_entry is not None:
            inputs['payload']['entry'] = snapshot_entry
        with patch.dict(os.environ, {STATE_ENV: str(component.namespace)}):
            state_directory(component.workspace, create=True)
            (component.namespace / 'requests').mkdir()
            (component.namespace / reference).write_bytes(raw)
            response = action.handle('invoke', {'protocol': 'action-v1', 'phase': 'execute',
                'input': inputs, 'context': {'operation_key': 'snapshot-operation',
                'execution_fingerprint': 'f' * 64}}, component.workspace, object())
        self.assertFalse((component.namespace / 'runs').exists())
        state = component.workspace / '.agent-workflow'; state.mkdir()
        source = state / 'state.db'
        root = {'id': 'a' * 32, 'status': 'canceled', 'workflow_ref': fixture.WORKFLOW}
        child = {'id': 'b' * 32, 'status': 'canceled', 'workflow_ref': 'workflows/helper.yml'}
        with sqlite3.connect(source) as database:
            database.execute('CREATE TABLE runs(id TEXT,origin_id TEXT,record TEXT)')
            for row in (root, child):
                database.execute('INSERT INTO runs VALUES(?,?,?)', (row['id'], root['id'], json.dumps(row)))
            database.execute('CREATE TABLE admission_requests(run_id TEXT)')
            database.execute('INSERT INTO admission_requests VALUES(?)', (root['id'],))
            database.execute('CREATE TABLE attempts(id TEXT,run_id TEXT,record TEXT)')
            database.execute('CREATE TABLE action_attempts(attempt_id TEXT,record TEXT)')
            database.execute('CREATE TABLE workers(id TEXT,run_id TEXT,record TEXT)')
            database.execute('CREATE TABLE messages(worker_id TEXT,record TEXT)')
            database.execute('CREATE TABLE invocations(run_id TEXT,record TEXT)')
        component.receipt['original_root'] = root['id']
        value = {'engine': source, 'root': root, 'child': child, 'request': request,
                 'reference': reference, 'snapshot': response['result']['output']['snapshot']}
        self.record_production_action(value, 'snapshot-attempt', inputs, response['result'])
        return value

    def record_production_action(self, fixture_value, ident, inputs, result=None, state='completed'):
        with sqlite3.connect(fixture_value['engine']) as database:
            database.execute('INSERT INTO attempts VALUES(?,?,?)', (ident, fixture_value['child']['id'], '{}'))
            database.execute('INSERT INTO action_attempts VALUES(?,?)', (ident,
                json.dumps({'state': state, 'input': inputs, 'result': result or {}})))

    def production_prepare_fixture(self, component):
        value = self.production_snapshot_fixture(component)
        from prfix.core import STATE_ENV
        import action
        from tests.test_dk_pr_fix_continuation import Transport
        commits = fixture.seed(component.workspace)
        provider = Transport(commits['head'], commits['base'])
        controls = {'tasks': ['read-feedback'], 'finalizers': [], 'reviewers': [],
            'adapters': {'read-feedback': admission.BASELINE_ADAPTERS['read-feedback']},
            'limits': {'review_cycles': 1}, 'turns': 8}
        def operation(name, payload):
            inputs = {'operation': name, 'payload': payload}
            with patch.dict(os.environ, {STATE_ENV: str(component.namespace)}):
                result = action.handle('invoke', {'protocol': 'action-v1', 'phase': 'execute',
                    'input': inputs, 'context': {'operation_key': name + '-operation',
                    'execution_fingerprint': 'f' * 64}}, component.workspace, provider)['result']
            self.record_production_action(value, name + '-attempt', inputs, result)
            return result['output']
        prepared = operation('prepare', {'snapshot': value['snapshot'], 'controls': controls})
        self.assertEqual(prepared['logical_run'], value['request']['logical_run'])
        value.update(prepared=prepared, operation=operation,
            ledger=component.namespace / 'runs' / (fixture.digest(prepared['logical_run'].encode()) + '.sqlite'))
        self.assertTrue(value['ledger'].is_file())
        return value

    def test_real_snapshot_request_without_ledger_and_unfinished_prepare_capture(self):
        for prepare_state in (None,):
            with self.subTest(prepare_state=prepare_state), tempfile.TemporaryDirectory(prefix='feedback-snapshot-phase-') as directory:
                component = self.component(directory); original = self.production_snapshot_fixture(component)
                if prepare_state:
                    self.record_production_action(original, 'prepare-attempt', {'operation': 'prepare',
                        'payload': {'snapshot': original['snapshot'], 'controls': {}}}, state=prepare_state)
                captured = Closure(component.base, component.namespace, component.evidence / 'closure',
                    time.monotonic() + 1.5).capture(original['engine'], original['root']['id'])
                self.assertEqual(captured['ledgers'], [])
                self.assertEqual(len(captured['preparation_receipts']), 2)
                self.assertEqual(len(captured['references']), 3)
                self.assertEqual(captured['ledger_not_created_yet'], [{'logical_run': 'snapshot-only',
                    'ledger': fixture.digest(b'snapshot-only') + '.sqlite',
                    'proof': 'owned snapshot_request input; no completed prepare/plan/downstream creation promise'}])

    def test_real_completed_prepare_requires_present_valid_ledger(self):
        for problem in ('valid', 'missing', 'corrupt'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory(prefix='feedback-prepare-ledger-') as directory:
                component = self.component(directory); original = self.production_prepare_fixture(component)
                if problem == 'valid':
                    captured = Closure(component.base, component.namespace, component.evidence / 'closure',
                        time.monotonic() + 1.5).capture(original['engine'], original['root']['id'])
                    self.assertEqual(captured['ledgers'], [original['ledger'].name])
                    self.assertEqual(captured['ledger_not_created_yet'], [])
                    continue
                if problem == 'missing': original['ledger'].unlink()
                else: original['ledger'].write_bytes(b'not a SQLite database')
                context = (self.assertRaisesRegex(ValueError, 'application ledger missing') if problem == 'missing'
                           else self.assertRaises(sqlite3.DatabaseError))
                with context:
                    Closure(component.base, component.namespace, component.evidence / 'closure',
                        time.monotonic() + 1.5).capture(original['engine'], original['root']['id'])

    def test_real_native_accept_report_body_remains_required(self):
        with tempfile.TemporaryDirectory(prefix='feedback-accepted-body-') as directory:
            component = self.component(directory); original = self.production_prepare_fixture(component)
            from prfix.core import read_artifact
            from prfix.prepare import CHECKLIST
            with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(component.namespace)}):
                plan = read_artifact(component.workspace, original['prepared']['plan'])
            claimed = original['operation']('claim', {'plan': original['prepared']['plan'],
                                                    'task': plan['tasks'][0]['id']})
            report = {'complete': True, 'findings': [], 'blockers': [],
                'evidence': [{'id': 'source', 'path': 'source.txt',
                              'sha256': fixture.digest((component.workspace / 'source.txt').read_bytes())}],
                'checklist': [{'id': item['id'], 'status': 'completed', 'evidence': ['source']} for item in CHECKLIST]}
            accepted = original['operation']('native_accept', {'plan': original['prepared']['plan'],
                'claim': claimed['claim'], 'round': 0, 'mode': 'initial', 'results': {
                    'initial': {'status': 'succeeded', 'output': {'status': 'succeeded',
                        'agent': 'agent_' + '1' * 32, 'report': report}},
                    'retry': {'status': 'skipped'}, 'checklist': {'status': 'skipped'}}})
            self.assertIs(accepted['complete'], True)
            with sqlite3.connect(original['ledger']) as database:
                reference, = database.execute('SELECT reference FROM accepted_reports').fetchone()
            (component.namespace / reference).unlink()
            with self.assertRaises(FileNotFoundError) as missing:
                Closure(component.base, component.namespace, component.evidence / 'closure',
                    time.monotonic() + 1.5).capture(original['engine'], original['root']['id'])
            self.assertEqual(missing.exception.filename, Path(reference).name)


    def test_descendant_preparation_and_ledger_transitive_bodies_survive_without_root_jobs(self):
        with tempfile.TemporaryDirectory(prefix='feedback-descendant-closure-') as directory:
            component = self.component(directory); original = self.closure_fixture(component)
            self.assertNotIn('jobs', original['root'])
            orphan = original['body']({'orphan': 'published before preparation receipt/checkpoint'})
            captured = Closure(component.base, component.namespace, component.evidence / 'closure',
                               time.monotonic() + 1.5).capture(original['engine'], 'a' * 32)
            self.assertEqual(set(captured['references']), original['references'] | {orphan})
            self.assertIn(orphan, captured['enumerated_artifacts'])
            self.assertEqual(len(captured['root_records']), 2)
            self.assertEqual(len(captured['preparation_receipts']), 1)
            self.assertEqual(len(captured['ledgers']), 1)
            shutil.rmtree(component.base)
            for reference in original['references'] | {orphan}:
                raw = (Path(captured['directory']) / reference.replace('/', '-')).read_bytes()
                self.assertEqual(fixture.digest(raw), Path(reference).stem)

    def test_reference_closure_rejects_missing_corrupt_symlink_and_resource_overflow(self):
        for problem in ('missing', 'corrupt', 'symlink', 'preparation', 'ledger', 'directory', 'oversized-record'):
            with self.subTest(problem=problem), tempfile.TemporaryDirectory(prefix='feedback-closure-refusal-') as directory:
                component = self.component(directory); original = self.closure_fixture(component)
                path = component.namespace / original['assignment']
                if problem == 'missing': path.unlink()
                if problem == 'corrupt': path.write_bytes(b'{"different":true}')
                if problem == 'symlink':
                    raw = path.read_bytes(); path.unlink()
                    outside = Path(directory) / 'outside.json'; outside.write_bytes(raw); path.symlink_to(outside)
                if problem == 'preparation':
                    next((component.namespace / 'preparations').iterdir()).unlink()
                if problem == 'ledger':
                    next((component.namespace / 'runs').iterdir()).unlink()
                if problem == 'directory':
                    for number in range(33):
                        (component.namespace / 'preparations' / (format(number, '064x') + '.json')).write_bytes(b'{}')
                if problem == 'oversized-record':
                    with sqlite3.connect(original['engine']) as database:
                        database.execute('UPDATE action_attempts SET record=?', ('x' * (1048576 + 1),))
                with self.assertRaises((ValueError, FileNotFoundError, TimeoutError)):
                    Closure(component.base, component.namespace, component.evidence / 'closure',
                            time.monotonic() + 1.5).capture(original['engine'], 'a' * 32)

    def test_poststop_progress_captured_before_teardown_for_success_and_original_failure(self):
        for completed in (True, False):
            with self.subTest(completed=completed), tempfile.TemporaryDirectory(prefix='feedback-poststop-race-') as directory:
                component = self.component(directory); original = self.closure_fixture(component)
                component.completed = completed; component.runtime_ready = True
                component.controller_log = (component.base / 'controller.log').open('ab')
                process = subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(10)'],
                    cwd=component.workspace, stdin=subprocess.DEVNULL, stdout=component.controller_log,
                    stderr=component.controller_log, start_new_session=True)
                component.controller = process
                component.started = time.monotonic(); component.previous_handler = signal.getsignal(signal.SIGALRM)
                component.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
                component.owned_containers = Mock(return_value=[])
                late = {}
                def stock_stop(*args, **kwargs):
                    self.assertEqual(args, ('stop', '--workspace', str(component.workspace)))
                    self.assertEqual(kwargs, {'limit': 3, 'cleanup': True})
                    self.assertIsNone(process.returncode)
                    late['reference'] = original['body']({'late': 'created after earlier boundary snapshot'})
                    with sqlite3.connect(original['engine']) as database:
                        child = {**original['child'], 'late': late['reference']}
                        database.execute('UPDATE runs SET record=? WHERE id=?', (json.dumps(child), child['id']))
                    # This pure stand-in stops only our still-reserved direct
                    # child. Inherited Leaf then uses real runner._stop/reap.
                    os.kill(process.pid, signal.SIGTERM)
                component.command = Mock(side_effect=stock_stop)
                def remove():
                    self.assertIsNotNone(process.returncode)
                    self.assertEqual(component.receipt['final_stable_capture']['status'], 'captured')
                    captured = component.receipt['stable_captures'][-1]
                    self.assertIn(late['reference'], captured['references'])
                    self.assertTrue((Path(captured['directory']) / late['reference'].replace('/', '-')).exists())
                    self.assertEqual(component.receipt['cleanup']['leftover_pids'], [])
                    self.assertTrue(component.receipt['cleanup']['address_removed'])
                    address = component.workspace / '.agent-workflow/controller.address'
                    address.write_text('remaining owner locator')
                    try:
                        with self.assertRaisesRegex(ValueError, 'stopped and reaped owner'):
                            component.capture_stable('reaped-but-address-present')
                    finally:
                        address.unlink()
                    shutil.rmtree(component.base)
                component.temp = SimpleNamespace(cleanup=remove)
                class OwnedCase(unittest.TestCase):
                    def runTest(inner):
                        inner.addCleanup(component.finish)
                        if not completed: raise TimeoutError('original public boundary timeout')
                result = unittest.TestResult()
                try:
                    self.assertIsNone(process.returncode)
                    self.assertFalse(runner._leader_exited(process))
                    with self.assertRaisesRegex(ValueError, 'stopped and reaped owner'):
                        component.capture_stable('premature-running')
                    self.assertFalse((component.evidence / 'stable-premature-running').exists())
                    OwnedCase().run(result)  # Real inherited Leaf.finish, _stop and waitid.
                    component.command.assert_called_once()
                    component.owned_containers.assert_called()
                    self.assertEqual(len(result.errors), 0 if completed else 1, result.errors)
                    # These actual cleanup results survive private-base disposal.
                    # Separate scalar assertions retain useful sanitized CI locations
                    # when the nested TestResult traceback is private.
                    self.assertEqual(component.receipt.get('final_stable_capture', {}).get('status'), 'captured')
                    self.assertEqual(component.receipt.get('cleanup', {}).get('leftover_pids'), [])
                    self.assertIs(component.receipt.get('cleanup', {}).get('address_removed'), True)
                    stable = component.receipt.get('stable_captures', [])
                    self.assertTrue(stable)
                    self.assertIn(late['reference'], stable[-1]['references'])
                    self.assertTrue((Path(stable[-1]['directory']) / late['reference'].replace('/', '-')).exists())
                    self.assertEqual(result.failures, [])
                    if not completed: self.assertIn('original public boundary timeout', result.errors[0][1])
                    self.assertIsNotNone(process.returncode)
                    with self.assertRaisesRegex(RuntimeError, 'already reaped'):
                        runner._leader_exited(process)  # Proves a late probe would fail.
                    retained = Path(component.receipt['stable_captures'][-1]['directory'])
                    self.assertTrue((retained / late['reference'].replace('/', '-')).exists())
                finally:
                    # The real owned runner is also the assertion-failure cleanup.
                    runner._stop(process)
                    component.controller_log.close()


    def test_final_capture_failure_records_cleanup_failure_without_masking_original(self):
        with tempfile.TemporaryDirectory(prefix='feedback-final-capture-failure-') as directory:
            component = self.component(directory); self.closure_fixture(component)
            component.controller = SimpleNamespace(pid=123)
            component.controller_log = (component.base / 'controller.log').open('ab')
            component.started = time.monotonic(); component.previous_handler = signal.getsignal(signal.SIGALRM)
            component.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
            component.command = Mock(return_value={})
            component.capture_stable = Mock(side_effect=TimeoutError('bounded stable capture stalled'))
            component.temp = SimpleNamespace(cleanup=lambda: shutil.rmtree(component.base))
            class OwnedFailure(unittest.TestCase):
                def runTest(inner):
                    inner.addCleanup(component.finish)
                    raise TimeoutError('original public route failure')
            result = unittest.TestResult()
            with patch.object(runner, '_leader_exited', return_value=True), patch.object(runner, '_stop'), \
                    patch.object(Leaf, 'leftovers', return_value=[]):
                OwnedFailure().run(result)
            self.assertEqual(len(result.errors), 1)
            self.assertIn('original public route failure', result.errors[0][1])
            self.assertEqual(len(result.failures), 1)
            self.assertIn('final-stable-evidence-capture-failed', result.failures[0][1])
            self.assertEqual(component.receipt['final_stable_capture']['error_type'], 'TimeoutError')
            self.assertTrue((component.evidence / 'receipt.json').exists())


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'explicit reviewed public-boundary execution authorization required')
class InstalledFeedbackReadBoundary(unittest.TestCase):
    def test_pending_same_request_reentry(self):
        component = FeedbackBoundary(self, 'pending-reentry')
        component.prepare(); component.execute()

    def test_public_canceled_original_root_restart_reentry(self):
        component = FeedbackBoundary(self, 'public-canceled-restart')
        component.prepare(); component.execute()
