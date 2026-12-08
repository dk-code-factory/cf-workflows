"""The fixed fixture's deadline grammar is independent of journal files."""
import os
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

_spec = importlib.util.spec_from_file_location('ci_deadline_stub', Path(__file__).parents[1] / 'fixtures/ci_grant/fake_gh.py')
stub = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stub)


class JournalDeadline(unittest.TestCase):
    def test_only_finite_ascii_integer_deadlines_in_the_original_window_accept(self):
        now = 1_000_000_000
        with patch.object(stub.time, 'monotonic_ns', return_value=now):
            for raw in (False, True, 0, 1.0, '', 'x', '-1', '١٢٣', '1' * 21,
                        str(now - 1), str(now), str(now + 60_000_000_001)):
                with self.subTest(raw=raw), self.assertRaises(stub.Refused):
                    stub.journal_end(raw)
            for end in (now + 1, now + 60_000_000_000):
                self.assertEqual(stub.journal_end(str(end)), end)

    def test_explicit_end_overrides_environment_and_absent_end_keeps_serial_default(self):
        with patch.object(stub.time, 'monotonic_ns', return_value=100), \
                patch.dict(os.environ, {'CF_WORKFLOWS_COMMAND_DEADLINE_NS': '200'}):
            self.assertEqual(stub.journal_end(), 200)
            self.assertEqual(stub.journal_end('150'), 150)
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(stub.journal_end())

    def test_journal_time_expires_at_the_original_end(self):
        with patch.object(stub.time, 'monotonic_ns', return_value=100):
            stub.require_journal_time(None)
            stub.require_journal_time(101)
            for end in (99, 100):
                with self.subTest(end=end), self.assertRaises(stub.Refused):
                    stub.require_journal_time(end)
