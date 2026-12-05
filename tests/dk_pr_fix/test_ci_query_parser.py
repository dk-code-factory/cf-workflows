"""Real CI query/parser seam; only the external command port is scripted."""
import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers'))
from prfix import capture, ci

PR = capture.identity('https://github.com/fixture/one-leaf/pull/17')
HEAD = 'a22d2a7aa9bf18290c4acb61f601eee6c950c355'
INPUT = 'search/issues?q=repo%3Afixture%2Fone-leaf%20is%3Aissue%20is%3Aopen%20%22TestFixture%22'
WIRE = 'search/issues?q=repo%3Afixture%2Fone-leaf+is%3Aissue+is%3Aopen+%22TestFixture%22&per_page=100&page=1'
CHECK = {'id': '902', 'name': 'fixture-tests', 'status': 'completed', 'conclusion': 'failure',
         'run_id': '702', 'job_id': '802', 'attempt': 1}
LOGS = b'fixture-tests\ttest\t--- FAIL: TestFixture (0.00s)\nfixture-tests\ttest\tfixture assertion failed\n'


def argv(route, host='github.com', method='GET'):
    return ['gh', 'api', '--hostname', host, '--method', method, route]


def encoded(test):
    # Negative input builder only; positive wire expectations above are literal.
    from urllib.parse import quote
    return 'search/issues?q=' + quote('repo:fixture/one-leaf is:issue is:open "' + test + '"', safe='')


class QueryParser(unittest.TestCase):
    def setUp(self):
        self.root = Path.cwd()
        self.provider = capture.GitHub(self.root)

    def port(self, records):
        expected = {
            tuple(argv('repos/fixture/one-leaf/actions/runs/702')):
                {'id': 702, 'path': '.github/workflows/fixture-ci.yml', 'head_sha': HEAD,
                 'run_attempt': 1, 'created_at': '2000-01-01T00:03:00Z'},
            tuple(argv('repos/fixture/one-leaf/actions/jobs/802')):
                {'id': 802, 'run_id': 702, 'head_sha': HEAD, 'run_attempt': 1,
                 'name': 'fixture-tests', 'status': 'completed', 'conclusion': 'failure',
                 'completed_at': '2000-01-01T00:04:00Z'},
            tuple(argv(WIRE)): {'total_count': 0, 'items': []},
        }
        log_command = ['gh', 'run', 'view', '702', '--job', '802', '--attempt', '1',
                       '--log-failed', '--repo', 'github.com/fixture/one-leaf']
        def run(root, command, data=None, *, env=None, export_deadline=False):
            self.assertEqual(root, self.root)
            self.assertEqual(export_deadline, command != log_command)
            self.assertIsNone(data); self.assertIsNone(env)
            records.append(copy.deepcopy(command))
            if command == log_command:
                return LOGS
            self.assertIn(tuple(command), expected, command)
            return json.dumps(expected[tuple(command)]).encode()
        return run

    def test_real_pages_reaches_exact_encoded_search(self):
        with patch.object(capture, 'run', return_value=b'{"total_count":0,"items":[]}') as port:
            self.assertEqual(self.provider.pages(INPUT, key='items'), [])
        port.assert_called_once_with(self.root, argv(WIRE), None, env=None, export_deadline=True)

    def test_real_learning_reads_empty_search_without_verifying_waiver(self):
        calls = []
        with patch.object(capture, 'run', side_effect=self.port(calls)):
            self.assertEqual(ci.learn(self.provider, PR, CHECK, {'author': 1, 'accounts': set()}), [])
        self.assertEqual(calls, [argv('repos/fixture/one-leaf/actions/runs/702'),
            argv('repos/fixture/one-leaf/actions/jobs/802'),
            ['gh', 'run', 'view', '702', '--job', '802', '--attempt', '1', '--log-failed',
             '--repo', 'github.com/fixture/one-leaf'], argv(WIRE)])
        calls.clear()
        with patch.object(capture, 'run', side_effect=self.port(calls)):
            result = ci.classify_current(self.provider, {'pr': PR, 'options': {},
                'snapshot': {'author_id': 1}}, {'head': HEAD, 'checks': [CHECK]})
        self.assertEqual((result['status'], result['classifications'], result['rejected']), ('failed', [], []))
        self.assertEqual(len(calls), 4)

    def test_direct_and_pages_preserve_literal_unicode_punctuation_and_host(self):
        raw = 'search/issues?q=repo%3Afixture%2Fone-leaf%20is%3Aissue%20is%3Aopen%20%22TestCaf%C3%A9%2FA%2BB%26x%3Dy%5B1%5D%3Az%22'
        wire = 'search/issues?q=repo%3Afixture%2Fone-leaf+is%3Aissue+is%3Aopen+%22TestCaf%C3%A9%2FA%2BB%26x%3Dy%5B1%5D%3Az%22&per_page=100&page=1'
        self.provider._bind(capture.identity('https://git.example.invalid/fixture/one-leaf/pull/17'))
        with patch.dict('os.environ', {}, clear=True), patch.object(capture, 'run', return_value=b'{"items":[],"total_count":0}') as port:
            self.provider.request('GET', raw)
            self.provider.pages(raw, key='items')
        self.assertEqual([c.args[1] for c in port.call_args_list],
                         [argv(raw, 'git.example.invalid'), argv(wire, 'git.example.invalid')])
        self.assertTrue(all(c.args[2] is None for c in port.call_args_list))

    def test_malformed_routes_queries_and_encodings_refuse_before_command(self):
        invalid = ['https://evil.invalid/search/issues?q=x', '//evil/a', '-H', '/search/issues?q=x',
            'repos/a/../b', 'repos/%2e%2e', 'search%2Fissues?q=x', 'search/../issues?q=x',
            'repos/a?x=%20', 'search/issues?q=x#fragment', 'search/issues?q=x\n', 'search/issues?q=x\t',
            'search/issues?q=x\x7f', 'search/issues?q=x\\y', 'search/issues?q=x',
            INPUT + '&q=x', INPUT + '&unknown=1', INPUT + '&', INPUT + '?x=1',
            INPUT.replace('q=', '%71='), INPUT.replace('q=', 'q'), INPUT.replace('q=', 'q=&x='),
            INPUT.replace('%3A', '%3a'), INPUT.replace('%3A', '%3'), INPUT.replace('%3A', '%GG'),
            INPUT.replace('%22TestFixture%22', '%22%FF%22'),
            INPUT.replace('%22TestFixture%22', '%22%C3%22'),
            INPUT.replace('%20is', '+is', 1),
            INPUT + '&per_page=99', INPUT + '&page=1', INPUT + '&per_page=100&page=0',
            INPUT + '&per_page=100&page=01', INPUT + '&per_page=100&page=101',
            INPUT.replace('q=', 'per_page=100&q='), encoded('a' * 4096),
            *[encoded(value) for value in ('', 'a b', 'a"b', 'a\\b', 'a#b', 'a%b', 'a\0b',
                                          'a\nb', 'a\rb')],
            *[INPUT.replace('TestFixture', escape) for escape in
              ('%00', '%0A', '%0D', '%5C', '%23', '%25', '%252F', '%54estFixture')]]
        for path in invalid:
            for boundary in ('direct', 'pages'):
                with self.subTest(path=path, boundary=boundary), patch.object(capture, 'run') as port:
                    with self.assertRaises(ValueError) as failed:
                        if boundary == 'direct': self.provider.request('GET', path)
                        else: self.provider.pages(path, key='items')
                    self.assertNotIn('TestFixture', str(failed.exception))
                    port.assert_not_called()
        for method in ('POST', 'PATCH', 'PUT', 'DELETE'):
            with self.subTest(method=method), patch.object(capture, 'run') as port:
                with self.assertRaises(ValueError): self.provider.request(method, INPUT)
                port.assert_not_called()
        with patch.object(capture, 'run') as port:
            with self.assertRaises(ValueError): self.provider.pages(WIRE, key='items')
            port.assert_not_called()

    def test_real_search_pagination_retains_exhaustion_overlap_and_total_guards(self):
        rows = [{'id': n} for n in range(101)]
        for failure in (None, 'overlap', 'changed-total', 'incomplete'):
            calls = []
            def run(root, command, data=None, *, env=None, export_deadline=False):
                self.assertIs(export_deadline, True)
                calls.append(command)
                page = len(calls)
                self.assertEqual(command, argv(WIRE[:-1] + str(page)))
                if page == 1: body = {'total_count': 101, 'items': rows[:100]}
                else: body = {'total_count': 102 if failure == 'changed-total' else 101,
                              'items': rows[:1] if failure == 'overlap' else [] if failure == 'incomplete' else rows[100:]}
                return json.dumps(body).encode()
            with self.subTest(failure=failure), patch.object(capture, 'run', side_effect=run):
                if failure:
                    with self.assertRaises(ValueError): self.provider.pages(INPUT, key='items')
                else: self.assertEqual(self.provider.pages(INPUT, key='items'), rows)
            self.assertEqual(len(calls), 2)

    def test_ordinary_get_graphql_and_credentials_remain_separate(self):
        with patch.object(capture, 'run', return_value=b'{}') as port:
            self.provider.request('GET', 'repos/fixture/one-leaf/pulls/17')
        port.assert_called_once_with(self.root, argv('repos/fixture/one-leaf/pulls/17'), None, env=None, export_deadline=True)
        payload = {'query': 'fixed', 'variables': {}}
        with patch.object(capture, 'run', return_value=b'HTTP/1.1 200 OK\r\n\r\n{"data":{}}') as port:
            self.assertEqual(self.provider.request('POST', 'graphql', payload), {'data': {}})
        self.assertEqual(port.call_args.args[1], argv('graphql', method='POST') + ['--include', '--input', '-'])
        self.assertEqual(port.call_args.args[2], capture.canonical(payload))
        self.provider._bind(capture.identity('https://git.example.invalid/fixture/one-leaf/pull/17'))
        with patch.dict('os.environ', {'GH_TOKEN': 'synthetic-private-secret'}, clear=True), patch.object(capture, 'run', return_value=b'{}') as port:
            self.provider.request('GET', INPUT)
        self.assertNotIn('synthetic-private-secret', str(port.call_args.args))
        self.assertEqual(port.call_args.kwargs['env']['GH_ENTERPRISE_TOKEN'], 'synthetic-private-secret')

    def test_unsupported_learning_query_remains_failed_without_search_command(self):
        calls = []
        original = self.port(calls)
        def port(root, command, data=None, *, env=None, export_deadline=False):
            if command[:3] == ['gh', 'run', 'view']:
                self.assertIs(export_deadline, False)
                calls.append(command)
                return b'fixture-tests\ttest\t--- FAIL: Test#Secret (0.00s)\n'
            return original(root, command, data, env=env, export_deadline=export_deadline)
        with patch.object(capture, 'run', side_effect=port):
            result = ci.classify_current(self.provider, {'pr': PR, 'options': {},
                'snapshot': {'author_id': 1}}, {'head': HEAD, 'checks': [CHECK]})
        self.assertEqual((result['status'], result['classifications']), ('failed', []))
        self.assertEqual(len(result['rejected']), 1)
        self.assertNotIn('Test#Secret', result['rejected'][0]['reason'])
        self.assertEqual(len(calls), 3)
