"""Minigraph verifier and observer rules with literal records and memory ports."""
import copy
import importlib.util
import json
import struct
import socket
import unittest
from unittest.mock import Mock, patch

from tests import installed_minigraph_component as implementation
from tests import installed_minigraph_fixture as fixture
from tests.test_installed_minigraph_component_runtime import PreparedObserverConnection

_spec = importlib.util.spec_from_file_location('minigraph_rule_gh', fixture.FIXTURE / 'image/fake_gh.py')
GH = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(GH)

_host_spec = importlib.util.spec_from_file_location('minigraph_rule_host', fixture.FIXTURE / 'host.py')
HOST = importlib.util.module_from_spec(_host_spec)
_host_spec.loader.exec_module(HOST)


def observer(case):
    value = object.__new__(implementation.Minigraph)
    value.case, value.receipt, value.deadline, value.capture_only = case, {}, 145, False
    value.work_alarm_handler = object()
    return value


class MinigraphRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen',
                       'subprocess.run', 'sqlite3.connect', 'socket.socket', 'http.client.HTTPConnection',
                       'threading.Thread'):
            guard = patch(target, side_effect=AssertionError('minigraph rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        clock = patch.object(implementation.time, 'monotonic', return_value=100)
        clock.start()
        self.addCleanup(clock.stop)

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


    def test_observer_schema_and_json_refusals_use_original_response_reader(self):
        expected = {key: value for key, value in self.observer_run().items() if key not in ('jobs', 'status')}
        def observe(raw):
            component = observer(self)
            owner = {'pid': 17, 'uid': 23, 'address': '/unit/controller.sock'}
            component.observer_identity = Mock(return_value=owner)
            response = Mock(spec=['status', 'isclosed', 'read1', 'close'])
            response.status = 200
            response.isclosed.side_effect = [False, True]
            response.read1.return_value = raw
            connection = Mock(spec=['sock', 'request', 'getresponse', 'close'])
            connection.getresponse.return_value = response
            channel = Mock(spec=['dup', 'settimeout', 'connect', 'getsockopt', 'close'])
            channel.getsockopt.return_value = struct.pack('3i', 17, 23, 0)
            watchdog = Mock(spec=['ident', 'start', 'is_alive', 'join'])
            watchdog.ident, watchdog.is_alive.return_value = None, False
            with patch.object(implementation.http.client, 'HTTPConnection', return_value=connection), \
                    patch.object(implementation.socket, 'socket', return_value=channel), \
                    patch.object(implementation.threading, 'Thread', return_value=watchdog):
                try:
                    return component.observe_run(expected)
                finally:
                    connection.close.assert_called_once()
                    channel.close.assert_called_once()
        self.assertEqual(observe(json.dumps(self.observer_run()).encode()), self.observer_run())
        malformed = [[], {'id': 'd' * 32}, *[{**self.observer_run(), key: value} for key, value in
            [('id', 'd' * 32), ('origin_run_id', 'd' * 32), ('native_plan_sha', 'd' * 64),
             ('workflow_ref', 'workflows/native.yml'), ('version', True), ('execution_generation', 2),
             ('jobs', []), ('status', False)]], b'{', b'{"id":"a","id":"b"}',
             b'{"value":NaN}', b' ' * 1048577]
        for value in malformed:
            raw = value if isinstance(value, bytes) else json.dumps(value).encode()
            with self.subTest(value=raw[:80]), self.assertRaises((ValueError, TypeError, RecursionError)):
                observe(raw)

    def test_observer_unsuccessful_states_refuse_before_final_dispatch(self):
        component = observer(self)
        component.dispatch_once = Mock(side_effect=[self.dispatcher_bound_result(), self.dispatcher_bound_result(True)])
        component.observe_run = Mock(return_value=self.observer_run())
        self.assertEqual(component.wait_for_terminal(), self.dispatcher_bound_result(True))
        for status in ('unexpected', 'needs_attention', 'failed', 'canceled', 'skipped'):
            component = observer(self)
            component.dispatch_once = Mock(return_value=self.dispatcher_bound_result())
            component.observe_run = Mock(return_value=self.observer_run(status))
            with self.subTest(status=status), self.assertRaisesRegex(AssertionError, status):
                component.wait_for_terminal()
            self.assertEqual(component.dispatch_once.call_count, 1)
            self.assertNotIn('result', component.receipt)

    def test_query_limit_and_unknown_dispatch_root_never_repeat_dispatch(self):
        component = observer(self)
        component.dispatch_once = Mock(return_value=self.dispatcher_bound_result())
        component.observe_run = Mock(return_value=self.observer_run('running'))
        with patch.object(implementation.time, 'sleep'), self.assertRaisesRegex(TimeoutError, '225-query'):
            component.wait_for_terminal()
        self.assertEqual(component.observe_run.call_count, 225)
        component.dispatch_once.assert_called_once()
        for response in ({'status': 'waiting', 'uncertain': True}, {'status': 'waiting', 'run_id': '../other'}):
            component = observer(self)
            component.dispatch_once = Mock(return_value=response)
            component.observe_run = Mock(side_effect=AssertionError('foreign root observed'))
            with self.subTest(response=response), self.assertRaisesRegex(ValueError, 'known dispatcher-bound root'):
                component.wait_for_terminal()
            component.observe_run.assert_not_called()

    def test_completion_observations_share_original_work_deadline(self):
        component = observer(self)
        clock = [100]
        component.dispatch_once = Mock(side_effect=[self.dispatcher_bound_result(), self.dispatcher_bound_result(True)])
        def observe(expected):
            self.assertEqual(component.deadline, 145)
            clock[0] = 144
            return self.observer_run()
        component.observe_run = observe
        with patch.object(implementation.time, 'monotonic', side_effect=lambda: clock[0]):
            component.wait_for_terminal()
        self.assertEqual(component.dispatch_once.call_count, 2)
        component.dispatch_once.reset_mock()
        with patch.object(implementation.time, 'monotonic', return_value=145):
            with self.assertRaisesRegex(TimeoutError, '45-second work deadline'):
                component.wait_for_terminal()
        component.dispatch_once.assert_not_called()

    def test_transport_exact_routes_argument_domains_and_json_refuse(self):
        manifest = {'get': {'user': {'id': 1}, 'repos/fixture/one-leaf/pulls/17': {'number': 17}},
                    'graphql': {'input': {'query': 'query Q { viewer { login } }', 'variables': {'number': 17}},
                                'result': {'data': {'viewer': {'login': 'fixture'}}}}}
        args = ['api', '--hostname', 'github.com', '--method']
        for route, expected in manifest['get'].items():
            self.assertEqual(json.loads(GH.reply(args + ['GET', route], b'', manifest)), expected)
        graphql = GH.canonical(manifest['graphql']['input'])
        post = args + ['POST', 'graphql', '--include', '--input', '-']
        self.assertEqual(json.loads(GH.reply(post, graphql, manifest).split(b'\r\n\r\n', 1)[1]), manifest['graphql']['result'])
        refused = [([], b''), (['run', 'view', '1'], b''),
            (args + ['GET', 'repos/fixture/one-leaf/pulls/18'], b''),
            (args + ['GET', 'user', '--include'], b''), (args + ['GET', 'user'], b'{}'),
            (args + ['GET', 'https://github.com/user'], b''),
            (args + ['GET', 'user'], b'x' * (GH.LIMIT + 1)),
            (['api', '--hostname', 'evil.invalid', '--method', 'GET', 'user'], b'')]
        for method in ('PUT', 'PATCH', 'DELETE', 'POST', 'get'):
            refused.append((args + [method, 'user'], b'{}'))
        for body in (b'{}', b'{', b'{"query":NaN}', b'{"query":"a","query":"b"}',
                     b'{"query":"mutation{mergePullRequest}"}', b'null', b'[]', b'\xff', graphql + b'{}'):
            refused.append((post, body))
        changed = copy.deepcopy(manifest['graphql']['input'])
        changed['variables']['number'] = 18
        refused.append((post, GH.canonical(changed)))
        for argv, body in refused:
            with self.subTest(argv=argv, body=body[:24]), self.assertRaises(GH.Refused):
                GH.reply(argv, body, manifest)

    def test_final_dispatch_keeps_original_root_binding_and_application_authority(self):
        for injury in ('status', 'run', 'plan', 'package', 'provenance', 'workflow-run', 'workflow-status', 'terminal', 'succeeded'):
            first, final = self.dispatcher_bound_result(), self.dispatcher_bound_result(True)
            if injury == 'status': final['status'] = 'waiting'
            elif injury == 'run': final['run_id'] = 'd' * 32
            elif injury == 'plan': final['engine_status']['plan_identity'] = 'd' * 64
            elif injury == 'package': final['engine_status']['workflow']['package'] = {'workflow': 'foreign'}
            elif injury == 'provenance': final['engine_status']['workflow']['provenance'] = {}
            elif injury == 'workflow-run': final['engine_status']['workflow']['run_id'] = 'd' * 32
            elif injury == 'workflow-status': final['engine_status']['workflow']['status'] = 'failed'
            else: final['engine_status'][injury] = False
            component = observer(self)
            component.dispatch_once = Mock(side_effect=[first, final])
            component.observe_run = Mock(return_value=self.observer_run())
            with self.subTest(injury=injury), self.assertRaises(AssertionError):
                component.wait_for_terminal()
            self.assertEqual(component.dispatch_once.call_count, 2)
            self.assertNotIn('result', component.receipt)

    def test_prepared_observer_claim_and_connect_require_exact_single_owner(self):
        channel = Mock(spec=['getpeername'])
        channel.getpeername.return_value = '/unit/controller.sock'
        prepared = PreparedObserverConnection(channel, '/unit/controller.sock')
        for args, kwargs in (((socket.AF_INET, socket.SOCK_STREAM), {}),
                             ((socket.AF_UNIX, socket.SOCK_DGRAM), {}),
                             ((socket.AF_UNIX, socket.SOCK_STREAM), {'fileno': 7})):
            with self.subTest(args=args, kwargs=kwargs), self.assertRaisesRegex(ValueError, 'family/type'):
                prepared.claim(*args, **kwargs)
        self.assertIs(prepared.claim(socket.AF_UNIX, socket.SOCK_STREAM), prepared)
        with self.assertRaisesRegex(ValueError, 'already claimed'):
            prepared.claim(socket.AF_UNIX, socket.SOCK_STREAM)
        with self.assertRaisesRegex(ValueError, 'address or claim'):
            prepared.connect('/unit/foreign.sock')
        prepared.connect('/unit/controller.sock')
        self.assertTrue(prepared.connected)
        with self.assertRaisesRegex(ValueError, 'address or claim'):
            prepared.connect('/unit/controller.sock')

    def test_fixed_host_request_and_phase_requirements_precede_package_or_state(self):
        context = {'skill': fixture.SKILL, 'request': {'fixture_version': 1},
                   'scope': {'workspace': '/unit/workspace', 'original_root': '/unit/package'}}
        class ReachedPackage(BaseException):
            pass
        engine = Mock(spec=['read_asset', 'package_identity'])
        engine.read_asset.return_value = b'{"request_reference":"requests/fixed.json"}'
        engine.package_identity.side_effect = ReachedPackage
        for request in ({'fixture_version': 1}, {'fixture_version': 1, 'capture_only': True}):
            with self.subTest(request=request), self.assertRaises(ReachedPackage):
                HOST.dispatch({**context, 'request': request}, engine)
        self.assertEqual(engine.package_identity.call_count, 2)
        engine.reset_mock()
        for request in ({'workflow': '/arbitrary'}, {'fixture_version': True},
                        {'fixture_version': 1, 'capture_only': 'yes'}, {'fixture_version': 1, 'extra': True}):
            with self.subTest(request=request), self.assertRaisesRegex(ValueError, 'fixed internal fixture request'):
                HOST.dispatch({**context, 'request': request}, engine)
        engine.package_identity.assert_not_called()

    def test_podman_environment_has_only_the_retained_selection_keys(self):
        selected = {'PATH': '/unit/bin', 'HOME': '/unit/home', 'XDG_RUNTIME_DIR': '/unit/runtime',
                    'XDG_CONFIG_HOME': '/unit/config', 'XDG_DATA_HOME': '/unit/data', 'TMPDIR': '/unit/tmp'}
        original = {**selected, 'CONTAINERS_STORAGE_CONF': '/foreign/storage.conf',
                    'INSTALLED_FIXTURE_TOKEN': 'unit-private-token', 'CONTAINER_HOST': 'foreign'}
        self.assertEqual(implementation.runtime_environment(original), selected)
        self.assertEqual(implementation.runtime_environment({}), {})
        self.assertEqual(implementation.runtime_environment({'PATH': '/unit/bin'}), {'PATH': '/unit/bin'})
        self.assertIn('INSTALLED_FIXTURE_TOKEN', original)
