"""Actual finite transport and witness scheduling over literal memory values."""
import copy
import io
import itertools
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import dk_pr_fix  # noqa: F401 (installed helper imports)
from prfix import decisions
from tests.ci_grant_witness import closed_schedule
from tests.fixtures.public_entry_address_image import fake_gh as stub
from tests.public_entry_address_image_component import AddressImageCodexTerminal, commands


ARGS = ['api', '--hostname', 'github.com', '--method', 'POST', 'graphql', '--include', '--input', '-']
SELECTED = {'schema_version': 1, 'case': 'address-empty-v1', 'manifest_sha256': 'a' * 64}
DESCRIPTOR_SHA = 'b' * 64


def world():
    return {'decision_issues_graphql': {'input': {'query': decisions.ISSUE_QUERY,
                'variables': {'owner': 'fixture', 'name': 'one-leaf', 'number': 17}},
            'result': {'data': {'repository': {'pullRequest': {'closingIssuesReferences': {'nodes': []}}}}}},
        'graphql': {'input': {'query': 'literal other query'}, 'result': {'data': {'other': True}}},
        'get': {'user': {'login': 'fixture'}}, 'logs': {'run view 701 --log': 'literal log\n'}}


def prior_row():
    return {'accepted': True, 'case': 'address-empty-v1', 'descriptor_sha256': DESCRIPTOR_SHA,
        'argv_sha256': 'c' * 64, 'category': 'api', 'method': 'POST', 'route_sha256': 'd' * 64}


class MemoryStream:
    """A single descriptor-backed stream port; all data remains in memory."""
    def __init__(self, raw=b''):
        self.body = io.BytesIO(raw)
        self.closed = False

    def __enter__(self): return self
    def __exit__(self, *error): self.closed = True
    def fileno(self): return 10
    def seek(self, position): return self.body.seek(position)
    def read(self, bound): return self.body.read(bound)
    def write(self, raw): return self.body.write(raw)
    def flush(self): pass
    def value(self): return self.body.getvalue()


class PublicAddressImageRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('public image rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def observe(self, stream, argv=ARGS, accepted=True):
        info = SimpleNamespace(st_dev=1, st_ino=2, st_mode=0o100600, st_uid=os.getuid(),
            st_nlink=1, st_size=len(stream.value()), st_mtime_ns=3)
        def opened(path, **options):
            self.assertEqual(path, Path('/unit/gh.jsonl'))
            self.assertTrue(options['write']); self.assertTrue(options['owned'])
            options['ancestry'].extend([(1, 2), (1, 3)])
            return 11
        with patch.object(stub, 'opened', side_effect=opened) as opening, \
                patch.object(stub.os, 'fdopen', return_value=stream), \
                patch.object(stub.os, 'fstat', return_value=info), patch.object(stub.os, 'close'), \
                patch.object(stub.fcntl, 'flock') as locking, patch.object(stub.os, 'fsync') as syncing:
            stub.observe(argv, accepted, SELECTED, DESCRIPTOR_SHA, Path('/unit/gh.jsonl'))
            self.assertEqual(opening.call_count, 2)
            locking.assert_called_once(); syncing.assert_called_once_with(10)

    def test_exact_query_reply_uses_actual_issue_query_and_preserves_input(self):
        value = world(); before = copy.deepcopy(value)
        result = stub.reply(ARGS, stub.canonical(value['decision_issues_graphql']['input']), value)
        self.assertEqual(result, b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n'
            b'{"data":{"repository":{"pullRequest":{"closingIssuesReferences":{"nodes":[]}}}}}\n')
        self.assertEqual(stub.reply(ARGS, b'{"query":"literal other query"}', value),
            b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{"data":{"other":true}}\n')
        self.assertEqual(stub.reply(['api', '--hostname', 'github.com', '--method', 'GET', 'user'], b'', value),
                         b'{"login":"fixture"}\n')
        self.assertEqual(stub.reply(['run', 'view', '701', '--log'], b'', value), b'literal log\n')
        self.assertEqual(value, before)

    def test_exact_grammar_duplicate_nonfinite_bounds_and_ambiguous_query_refuse(self):
        value = world(); changed = copy.deepcopy(value['decision_issues_graphql']['input'])
        changed['variables']['number'] = 18
        injuries = [(ARGS, stub.canonical(changed)), (ARGS, b'{}'),
            (ARGS, b'{"query":1,"query":2}'), (ARGS, b'{"query":NaN}'),
            (ARGS, b'x' * 65537), (ARGS[:-1], b'{}'),
            (['api', '--hostname', 'github.com', '--method', 'PATCH', 'repos/fixture/one-leaf/pulls/17'], b'{}'),
            (['run', 'rerun', '701'], b''), (tuple(ARGS), b'{}'), ([*ARGS, 1], b'{}'),
            (['run view', '701', '--log'], b''),
            (['api', '--hostname', 'github.com', '--method', 'GET', 'user'], b'body')]
        for index, (argv, raw) in enumerate(injuries):
            with self.subTest(injury=index), self.assertRaises(stub.Refused): stub.reply(argv, raw, value)
        value['graphql'] = copy.deepcopy(value['decision_issues_graphql'])
        with self.assertRaises(stub.Refused):
            stub.reply(ARGS, stub.canonical(value['decision_issues_graphql']['input']), value)

    def test_original156_schedule_accepts_only_four_branch_capture_permutations(self):
        expected = list(commands())
        schedule = AddressImageCodexTerminal.witness_schedule(SimpleNamespace())
        captures = [segment['capture'] for segment in schedule if 'capture' in segment]
        self.assertEqual((len(expected), len(captures)), (156, 19))
        for capture in captures:
            start = capture['prefix'][0]
            for permutation in itertools.permutations(expected[start + 2:start + 6]):
                actual = list(expected); actual[start + 2:start + 6] = permutation
                closed_schedule(actual, expected, schedule)
            for a, b in ((start + 1, start + 2), (start + 5, start + 6)):
                actual = list(expected); actual[a], actual[b] = actual[b], actual[a]
                with self.assertRaises(ValueError): closed_schedule(actual, expected, schedule)
        actual = list(expected); actual[2] = ('foreign',)
        with self.assertRaises(ValueError): closed_schedule(actual, expected, schedule)

    def test_256_rows_pass_and_257_refuses_preserving_raw(self):
        row = stub.canonical(prior_row()) + b'\n'
        stream = MemoryStream(row * 255)
        self.observe(stream)
        raw = stream.value()
        self.assertEqual(len(raw.splitlines()), 256)
        with self.assertRaisesRegex(stub.Refused, 'observation log bound'): self.observe(stream)
        self.assertEqual(stream.value(), raw)

    def test_observation_incomplete_oversized_and_foreign_records_refuse_before_write(self):
        row = prior_row()
        injuries = [('partial', stub.canonical(row)), ('bytes', b'x' * 131073),
                    ('line', b'x' * 1024 + b'\n')]
        for key, value in (('case', 'foreign'), ('descriptor_sha256', '0' * 64), ('accepted', 1)):
            changed = {**row, key: value}; injuries.append((key, stub.canonical(changed) + b'\n'))
        changed = {**row, 'extra': True}; injuries.append(('extra', stub.canonical(changed) + b'\n'))
        changed = {key: value for key, value in row.items() if key != 'method'}
        injuries.append(('missing', stub.canonical(changed) + b'\n'))
        for name, raw in injuries:
            stream = MemoryStream(raw)
            with self.subTest(injury=name), self.assertRaises(stub.Refused): self.observe(stream)
            self.assertEqual(stream.value(), raw)

    def test_observation_projects_exact_request_identity_and_acceptance(self):
        for argv, accepted, category, method, route in ((ARGS, True, 'api', 'POST', 'graphql'),
                (['run', 'rerun', '701'], False, 'command', '', '')):
            stream = MemoryStream()
            self.observe(stream, argv, accepted)
            self.assertEqual(stub.decode(stream.value()), {'accepted': accepted, 'case': SELECTED['case'],
                'descriptor_sha256': DESCRIPTOR_SHA, 'argv_sha256': stub.sha(stub.canonical(argv)),
                'category': category, 'method': method, 'route_sha256': stub.sha(route.encode())})
            self.assertTrue(stream.closed)
