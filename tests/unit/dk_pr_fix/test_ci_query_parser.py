"""Shared literal command fixtures for the direct CI query/parser rule tests."""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers'))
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


def command_port(test, records):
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
        test.assertEqual(root, test.root)
        test.assertEqual(export_deadline, command != log_command)
        test.assertIsNone(data); test.assertIsNone(env)
        records.append(copy.deepcopy(command))
        if command == log_command:
            return LOGS
        test.assertIn(tuple(command), expected, command)
        return json.dumps(expected[tuple(command)]).encode()
    return run


class QueryParser(unittest.TestCase):
    def setUp(self):
        self.root = Path.cwd()
        self.provider = capture.GitHub(self.root)

    def port(self, records):
        return command_port(self, records)
