"""Pure finite transport and genuine helper acceptance; no image/engine execution."""
import ast
import copy
import hashlib
import importlib.util
import itertools
import json
import os
import subprocess
import threading
from pathlib import Path
import tempfile
import unittest

from cf_workflows import admission
from tests.test_public_entry_address_runtime import HelperFixture
from prfix import decisions

FIXTURE = Path(__file__).parent / 'fixtures/public_entry_address_image'
spec = importlib.util.spec_from_file_location('address_image_gh', FIXTURE / 'fake_gh.py')
stub = importlib.util.module_from_spec(spec); spec.loader.exec_module(stub)
WORLD = json.loads((FIXTURE / 'address-empty-v1.json').read_bytes())
ARGS = ['api', '--hostname', 'github.com', '--method', 'POST', 'graphql', '--include', '--input', '-']


class ClosedHelper(HelperFixture):
    """Use the existing address lifecycle, changing only its low-level gh port."""
    def __init__(self, *args, **kwargs):
        self.fixture_writer = threading.Lock()
        super().__init__(*args, **kwargs)

    def command(self, root, argv, data=None, *, env=None, **bounds):
        if argv[:1] == ['git']:
            return self.original_run(root, argv, data, env=env, **bounds)
        if root != self.workspace or argv[:1] != ['gh']:
            raise AssertionError('unexpected command port')
        if not hasattr(self, 'raw_calls'):
            self.raw_calls = []
            self.descriptor = self.workspace / '.fixture-observations/scenario.json'
            self.descriptor.write_bytes((FIXTURE / 'address-empty-v1.descriptor.json').read_bytes())
            self.descriptor.chmod(0o444)
            parent = self.namespace / 'fixture-observations'; parent.mkdir(mode=0o700)
            self.log = parent / 'gh.jsonl'; self.log.touch(mode=0o600)
        # The historical image stub has a nonwaiting single-writer journal.
        # Keep that frozen evidence; serialize only this in-process fixture writer.
        with self.fixture_writer:
            self.raw_calls.append({'argv': argv, 'data': (data or b'').decode()})
            return stub.execute(argv[1:], data or b'', descriptor=self.descriptor, manifests=FIXTURE, log=self.log)


class AddressImage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name); self.root.chmod(0o700)
        self.descriptor = self.root / 'scenario.json'
        self.descriptor.write_bytes((FIXTURE / 'address-empty-v1.descriptor.json').read_bytes())
        self.descriptor.chmod(0o444)
        self.log = self.root / 'gh.jsonl'; self.log.touch(mode=0o600)

    def execute(self, argv=ARGS, data=None):
        return stub.execute(argv, stub.canonical(WORLD['decision_issues_graphql']['input']) if data is None else data,
                            descriptor=self.descriptor, manifests=FIXTURE, log=self.log)

    def test_exact_query_response_and_unchanged_stub_functions(self):
        raw = stub.canonical(WORLD['decision_issues_graphql']['input'])
        self.assertEqual(WORLD['decision_issues_graphql']['input'], {'query': decisions.ISSUE_QUERY,
            'variables': {'owner': 'fixture', 'name': 'one-leaf', 'number': 17}})
        expected = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n' + stub.canonical(
            WORLD['decision_issues_graphql']['result']) + b'\n'
        # OLD reaches reply with the exact real query and manifest: refusal is the cause, not descriptor setup.
        self.assertEqual(stub.reply(ARGS, raw, WORLD), expected)
        self.assertEqual(self.execute(), expected)
        manifest = json.loads((FIXTURE / 'manifest.json').read_bytes())
        original_raw = subprocess.run(['git', 'show', manifest['source_base'] +
            ':tests/fixtures/ci_grant/fake_gh.py'], cwd=Path(__file__).parents[1],
            capture_output=True, check=True, timeout=2).stdout
        self.assertEqual(hashlib.sha256(original_raw).hexdigest(), manifest['original_stub_sha256'])
        original = ast.parse(original_raw)
        current = ast.parse((FIXTURE / 'fake_gh.py').read_bytes())
        functions = lambda tree: {n.name: ast.dump(n, include_attributes=False) for n in tree.body
                                  if isinstance(n, ast.FunctionDef) and n.name != 'reply'}
        self.assertEqual(functions(original), functions(current))
        manifest = json.loads((FIXTURE / 'manifest.json').read_bytes())
        for name, expected_hash in manifest['files'].items():
            self.assertEqual(hashlib.sha256((FIXTURE / name).read_bytes()).hexdigest(), expected_hash, name)

    def test_original156_schedule_accepts_only_four_branch_capture_permutations(self):
        from tests.ci_grant_witness import closed_schedule
        from tests.public_entry_address_image_component import AddressImageCodexTerminal, commands
        expected = list(commands())
        schedule = AddressImageCodexTerminal.__new__(AddressImageCodexTerminal).witness_schedule()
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

    def test_owned_descriptor_and_exact_grammar_refusals(self):
        self.execute()
        changed = copy.deepcopy(WORLD['decision_issues_graphql']['input'])
        changed['variables']['number'] = 18
        for argv, raw in [(ARGS, stub.canonical(changed)), (ARGS, b'{}'),
                          (ARGS, b'{"query":1,"query":2}'), (ARGS, b'{"query":NaN}'),
                          (ARGS, b'x' * 65537), (ARGS[:-1], b'{}'),
                          (['api','--hostname','github.com','--method','PATCH','repos/fixture/one-leaf/pulls/17'], b'{}'),
                          (['run','rerun','701'], b'')]:
            with self.subTest(argv=argv, bytes=len(raw)), self.assertRaises(stub.Refused):
                self.execute(argv, raw)
        rows = [json.loads(x) for x in self.log.read_bytes().splitlines()]
        self.assertEqual([r['accepted'] for r in rows], [True] + [False] * 8)
        self.descriptor.chmod(0o600)
        with self.assertRaisesRegex(stub.Refused, 'descriptor must be read-only'): self.execute()
        self.descriptor.chmod(0o444)
        self.descriptor.rename(self.root / 'saved'); self.descriptor.symlink_to(self.root / 'saved')
        with self.assertRaises(OSError): self.execute()
        self.assertEqual(len(self.log.read_bytes().splitlines()), 9)

    def test_genuine_three_role_chain_has_exact_156_requests_and_22_issue_reads(self):
        base = self.root / 'helper'; base.mkdir(mode=0o700)
        h = ClosedHelper(base); self.addCleanup(h.close)
        accepted = h.complete()
        print('ADDRESS_RAW_GH_CALLS', json.dumps(h.raw_calls, sort_keys=True))
        print('ADDRESS_RAW_GH_LOG', h.log.read_text())
        print('ADDRESS_GENUINE_ACCEPTED', json.dumps(accepted, sort_keys=True))
        self.assertEqual(len(accepted), 3)
        self.assertTrue(all(v['complete'] for v in accepted))
        self.assertEqual(len(h.raw_calls), 156)
        issue = [r for r in h.raw_calls if r['data'] and json.loads(r['data']) ==
                 WORLD['decision_issues_graphql']['input']]
        self.assertEqual(len(issue), 22)
        rows = [json.loads(x) for x in h.log.read_bytes().splitlines()]
        self.assertEqual(len(rows), 156)
        self.assertEqual([r['accepted'] for r in rows], [True] * 155 + [False])
        self.assertEqual(h.raw_calls[-1]['argv'], ['gh','api','--hostname','github.com','--method','GET',
            'repos/fixture/one-leaf/commits/' + WORLD['commits']['head'] +
            '/check-runs?filter=latest&per_page=100&page=1'])
        self.assertIs(h.completion['complete'], True); self.assertIs(h.completion['ready'], False)
        self.assertIn('unlisted fixture request', h.completion['blockers'])
        self.assertEqual([r['argv_sha256'] for r in rows],
                         [stub.sha(stub.canonical(r['argv'][1:])) for r in h.raw_calls])

    def test_256_rows_pass_and_257_refuses_preserving_raw(self):
        for _ in range(256): self.execute()
        raw = self.log.read_bytes()
        self.assertEqual(len(raw.splitlines()), 256)
        with self.assertRaisesRegex(stub.Refused, 'observation log bound'): self.execute()
        self.assertEqual(self.log.read_bytes(), raw)
        print('ADDRESS_BOUND_LOG_SHA256', hashlib.sha256(raw).hexdigest())
