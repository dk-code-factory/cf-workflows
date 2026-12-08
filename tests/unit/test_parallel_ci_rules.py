"""CI receipt projection and source-coordinate policies using literal read ports.

Actual workflow YAML, artifact files and filesystem symlink ownership remain
integration checks. No raw diagnostics are published by these rules.
"""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import test_piece_summary as summary

SOURCE = ('import unittest\nclass Case(unittest.TestCase):\n'
          ' def test_failed(self):\n  self.fail("private assertion text")\n')
ROOT = Path('/unit/source')


def report_values():
    secret = 'fixture-secret-do-not-publish'
    return {'run_id': 'fixture', 'context_unchanged': True, 'source_unchanged': True,
        'duration_seconds': .2, 'outcome': 'failed',
        'source': {'commit': 'a' * 40, 'fingerprint': 'b' * 64, 'extra': secret},
        'python': {'executable': '/usr/bin/python3', 'version': 'fixture', 'extra': secret},
        'configuration': {'environment_sha256': 'c' * 64, 'extra': secret},
        'extra': secret, 'pieces': [{'id': 'one', 'tier': 'unit', 'selectors': ['fixture.Case'],
            'outcome': 'failed', 'exit_code': 0, 'duration_seconds': .1,
            'stdout': secret, 'stderr': secret, 'reason': secret, 'errors': [{'error': secret}], 'tests': [
                {'id': 'fixture.Case.test_pass', 'outcome': 'passed', 'duration_seconds': .03},
                {'id': 'fixture.Case.test_fail', 'outcome': 'failed', 'duration_seconds': .04,
                 'error': secret, 'reason': secret, 'subtests': [{'id': secret, 'outcome': 'failed', 'error': secret}]}]}]}


class TextPort:
    """Module-local CLI path adapter; never patches global write/open APIs."""
    def __init__(self, name, value, reads, writes):
        self.name, self.value, self.reads, self.writes = name, value, reads, writes

    def read_text(self):
        if self.name != '/unit/raw.json': raise AssertionError('unexpected report read')
        self.reads.append(self.name)
        if isinstance(self.value, BaseException): raise self.value
        return self.value

    def write_text(self, text):
        if self.name != '/unit/public.json': raise AssertionError('unexpected report write')
        self.writes.append((self.name, text))
        return len(text)


class ParallelCIRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('parallel CI rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_summary_retains_each_test_outcome_and_discards_diagnostic_values(self):
        report = report_values(); before = json.dumps(report, sort_keys=True)
        public = summary.summarize(report)
        self.assertEqual(public['format'], summary.FORMAT); self.assertEqual(public['outcome'], 'failed')
        self.assertEqual(public['pieces'][0]['error_count'], 1)
        self.assertEqual(public['pieces'][0]['tests'], [
            {'id': 'fixture.Case.test_pass', 'outcome': 'passed', 'duration_seconds': .03},
            {'id': 'fixture.Case.test_fail', 'outcome': 'failed', 'duration_seconds': .04}])
        self.assertNotIn('fixture-secret-do-not-publish', json.dumps(public))
        self.assertEqual(len(public['configuration_sha256']), 64)
        self.assertEqual(json.dumps(report, sort_keys=True), before)

    def test_missing_or_invalid_report_is_retained_without_claiming_success(self):
        report = report_values(); report.update(outcome='passed', pieces=[])
        for raw, outcome in ((FileNotFoundError(), 'missing'), ('{broken', 'invalid'), ('{}', 'invalid'),
                             ('null', 'invalid'), ('[]', 'invalid'), (OSError('unavailable'), 'invalid'),
                             (json.dumps(report), 'passed')):
            reads, writes = [], []
            def path(name): return TextPort(name, raw, reads, writes)
            # This replaces only the module's path-construction dependency. The
            # global Path/open/write_text APIs used by the runner stay intact.
            with self.subTest(outcome=outcome), patch.object(summary, 'Path', new=path):
                result = summary.main(['--report', '/unit/raw.json', '--output', '/unit/public.json'])
            self.assertEqual(result, int(outcome != 'passed'))
            self.assertEqual(reads, ['/unit/raw.json']); self.assertEqual(len(writes), 1)
            public = json.loads(writes[0][1])
            self.assertEqual(public['outcome'], outcome); self.assertEqual(public['pieces'], [])
            if outcome != 'passed': self.assertEqual(public, {'format': summary.FORMAT, 'outcome': outcome, 'pieces': []})

    def checked_locations(self, test, source=SOURCE, linked=None):
        def read(path, *args, **kwargs):
            self.assertEqual(path, ROOT / 'tests/test_fixture.py')
            if isinstance(source, BaseException): raise source
            return source
        def symlink(path):
            self.assertIn(path, (ROOT / 'tests', ROOT / 'tests/test_fixture.py'))
            return path == linked
        with patch.object(summary, 'ROOT', ROOT), \
                patch.object(Path, 'read_text', new=read), \
                patch.object(Path, 'is_symlink', autospec=True, side_effect=symlink):
            return summary.failure_locations(test)

    def test_failure_locations_allow_only_owned_test_source_coordinates(self):
        frame = {'path': 'tests/test_fixture.py', 'line': 4}
        test = {'id': 'test_fixture.Case.test_failed', 'outcome': 'failed', 'failure_frames': [frame, frame]}
        self.assertEqual(self.checked_locations(test), [frame])
        for path in ('/tmp/test_fixture.py', '/home/runner/test_fixture.py', '../tests/test_fixture.py',
                     'tests/../tests/test_fixture.py', 'tests//test_fixture.py', 'tests\\test_fixture.py',
                     'tests/test_other.py', 'tests/test_fixture.py\x1b[31m', 'ｔests/test_fixture.py',
                     'tests/test_ﬁxture.py', None, ['secret']):
            with self.subTest(path=path):
                self.assertEqual(self.checked_locations({**test, 'failure_frames': [{'path': path, 'line': 4}]}), [])
        for line in (None, True, False, -1, 0, 5, 1.5, '4', 10 ** 100):
            with self.subTest(line=line):
                self.assertEqual(self.checked_locations({**test, 'failure_frames': [{**frame, 'line': line}]}), [])
        for frames in ('malicious traceback\x1b[31m', {}, None, [None], [{**frame, 'source': 'private source text'}]):
            with self.subTest(frames=frames):
                self.assertEqual(self.checked_locations({**test, 'failure_frames': frames}), [])
        for test_id in ('test_fixture.Other.test_failed', 'test_fixture.Case.test_absent', 'test_fixture.Case.helper',
                        'test_fixture.Ｃase.test_failed', 'test_fixture.Case.test_failed\x1b[31m', '../test_fixture.Case.test_failed'):
            with self.subTest(test_id=test_id): self.assertEqual(self.checked_locations({**test, 'id': test_id}), [])
        self.assertEqual(self.checked_locations({**test, 'outcome': 'passed'}), [])

    def test_source_reader_errors_syntax_and_parent_links_cannot_publish_locations(self):
        frame = {'path': 'tests/test_fixture.py', 'line': 4}
        test = {'id': 'test_fixture.Case.test_failed', 'outcome': 'error', 'failure_frames': [frame]}
        self.assertEqual(self.checked_locations(test), [frame])
        for source in (FileNotFoundError(), OSError('unavailable'), ValueError('invalid encoding'), 'class broken : :',
                       'class Other:\n def test_failed(self): pass\n'):
            with self.subTest(source=source): self.assertEqual(self.checked_locations(test, source=source), [])
        for path in (ROOT / 'tests', ROOT / 'tests/test_fixture.py'):
            with self.subTest(path=path): self.assertEqual(self.checked_locations(test, linked=path), [])
