"""Canonical reader journal decisions using literal headers and held-file read ports."""
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import dk_pr_fix  # noqa: F401 (exposes installed production helpers)
import repository_drafting_read as reader
from prfix.core import canonical, digest


class RepositoryJournalRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('journal decision attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root, self.namespace = Path('/unit/workspace'), Path('/unit/state')
        self.request = {'repository': 'github.com/owner/repo', 'instructions': 'Describe original local changes.'}
        self.request_bytes = canonical(self.request)
        self.request_ref = 'requests/' + hashlib.sha256(self.request_bytes).hexdigest() + '.json'
        self.plan = {'logical_run': 'original-run', 'fingerprint': 'a' * 64,
            'execution_fingerprint': 'original-execution',
            'target': {'request': self.request, 'repository': self.request['repository']}}
        self.proof = {'version': 1, 'kind': 'repository-drafting-public-proof-v1',
            'plan': 'artifacts/' + 'b' * 64 + '.json', 'completion_operation': 'c' * 64,
            'plan_fingerprint': self.plan['fingerprint'], 'logical_run': 'original-run',
            'target_digest': digest(self.plan['target']), 'input_digest': 'd' * 64,
            'reports': ['artifacts/' + 'e' * 64 + '.json']}
        self.database = reader.core.ledger_path(self.namespace, 'original-run')
        self.database_relative = self.database.relative_to(self.namespace).as_posix()
        self.present = set()
        self.header = b'SQLite format 3\0' + b'\0\0\x01\x01' + b'\0' * 80
        def pin(relative, limit=None):
            if relative == self.request_ref:
                self.assertEqual(limit, reader.core.MAX_JSON)
                return 11
            if relative == self.proof['plan']:
                self.assertEqual(limit, 16 << 20)
                return 12
            self.assertIn(relative, [self.database_relative + suffix for suffix in ('', '-wal', '-shm')])
            self.assertIsNone(limit)
            return 13
        self.held = SimpleNamespace(pin=Mock(side_effect=pin), close=Mock())
        def pread(descriptor, size, offset):
            self.assertEqual(offset, 0)
            if descriptor == 11:
                self.assertEqual(size, reader.core.MAX_JSON + 1)
                return self.request_bytes
            self.assertEqual((descriptor, size), (13, 100))
            return self.header
        self.pread = Mock(side_effect=pread)
        self.lexists = Mock(side_effect=lambda path: str(path) in self.present)
        self.stop = BaseException('admitted journal reached readonly SQLite connection port')
        guard = patch.object(reader, 'os', SimpleNamespace(pread=self.pread,
            path=SimpleNamespace(lexists=self.lexists)))
        guard.start()
        self.addCleanup(guard.stop)
        for target, name, value in ((reader.core, 'state_directory', self.namespace),
                (reader, '_OriginalFiles', self.held), (reader.core, 'read_artifact', self.plan),
                (reader.local, 'validate_plan', self.plan)):
            guard = patch.object(target, name, return_value=value)
            port = guard.start()
            self.addCleanup(guard.stop)
            if name == 'validate_plan':
                self.validate_plan = port
        guard = patch.object(reader.core, 'Ledger', side_effect=self.stop)
        self.ledger = guard.start()
        self.addCleanup(guard.stop)

    def read(self):
        return reader.read(self.root, self.request_ref, self.proof)

    def admitted(self):
        with self.assertRaises(BaseException) as reached:
            self.read()
        self.assertIs(reached.exception, self.stop)
        self.ledger.assert_called_with(self.root, 'original-run', None, read_only=True)
        self.validate_plan.assert_called_with(self.root, self.plan, 'original-execution')

    def test_mixed_unknown_short_and_foreign_headers_refuse_before_sqlite(self):
        original = self.header
        for header in (original[:18] + b'\x01\x02' + original[20:],
                       original[:18] + b'\x02\x01' + original[20:],
                       original[:18] + b'\x03\x03' + original[20:], original[:99],
                       b'foreign format!!' + original[16:]):
            self.header = header
            with self.subTest(header=header[:20]), self.assertRaisesRegex(ValueError, 'database (header|journal state) differs'):
                self.read()
        self.ledger.assert_not_called()
        self.header = original
        self.admitted()
        self.assertEqual(self.held.close.call_count, 6)

    def test_canonical_rollback_refuses_every_auxiliary_and_admits_only_its_absence(self):
        for suffix in ('-wal', '-shm', '-journal'):
            self.present = {str(self.database) + suffix}
            with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, 'journal state differs'):
                self.read()
        self.ledger.assert_not_called()
        self.present = set()
        self.admitted()
        self.assertEqual(self.held.pin.call_args_list[-3:], [call(self.request_ref, reader.core.MAX_JSON),
            call(self.proof['plan'], 16 << 20), call(self.database_relative)])

    def test_wal_needs_both_existing_original_auxiliaries_and_no_hot_journal(self):
        self.header = self.header[:18] + b'\x02\x02' + self.header[20:]
        for suffixes in ((), ('-wal',), ('-shm',), ('-wal', '-shm', '-journal')):
            self.present = {str(self.database) + suffix for suffix in suffixes}
            with self.subTest(suffixes=suffixes), self.assertRaisesRegex(ValueError, 'auxiliaries are unavailable'):
                self.read()
        self.ledger.assert_not_called()
        self.present = {str(self.database) + suffix for suffix in ('-wal', '-shm')}
        self.admitted()
        self.assertEqual(self.held.pin.call_args_list[-5:], [call(self.request_ref, reader.core.MAX_JSON),
            call(self.proof['plan'], 16 << 20), call(self.database_relative),
            call(self.database_relative + '-wal'), call(self.database_relative + '-shm')])
