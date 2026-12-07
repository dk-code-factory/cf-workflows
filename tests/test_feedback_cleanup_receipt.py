"""Private full cleanup proofs survive bounded or interrupted stdout reporting."""
import contextlib
import io
import json
import os
from pathlib import Path
import signal
import stat
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_session_component import Leaf, digest


class CleanupReceipt(unittest.TestCase):
    def feedback(self, directory, receipt):
        value = FeedbackBoundary.__new__(FeedbackBoundary)
        value.evidence = Path(directory) / 'evidence'
        value.evidence.mkdir(mode=0o700)
        value.receipt = receipt
        return value

    def test_large_complete_receipt_is_private_before_bounded_stdout(self):
        with tempfile.TemporaryDirectory() as directory:
            body = 'original-native-record-' * 70000
            original = {'runtime_snapshots': [{'root_records': [{'native': body}]}],
                        'cleanup': {'address_removed': True, 'leftover_pids': [], 'large': body}}
            component = self.feedback(directory, original)
            expected = component.public_fixture().canonical(original) + b'\n'
            self.assertGreater(len(expected), 1024 * 1024)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                component._emit_cleanup_receipt()
            path = component.evidence / 'leaf-cleanup-receipt.json'
            self.assertEqual(path.read_bytes(), expected)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(component.receipt, original)
            line = output.getvalue()
            self.assertLess(len(line.encode()), 4096)
            self.assertNotIn(body[:100], line)
            summary = json.loads(line.split('INSTALLED_FEEDBACK_LEAF_RECEIPT ', 1)[1])
            self.assertEqual(summary, {'receipt': str(path), 'sha256': digest(expected),
                'bytes': len(expected), 'stage': 'pre-final-leaf-cleanup',
                'address_removed': True, 'leftover_pid_count': 0})
            self.assertFalse((component.evidence / 'receipt.json').exists())

    def test_broken_print_keeps_private_proof_and_original_failure_with_finally_cleanup(self):
        class BrokenOutput:
            def write(self, _text):
                raise BrokenPipeError('deliberately interrupted receipt stdout')
            def flush(self):
                pass
        with tempfile.TemporaryDirectory(prefix='f3-rcpt-', dir=Path(__file__).resolve().parents[2]) as directory, \
                patch.dict(os.environ, {'TMPDIR': directory}):
            component = self.feedback(directory, {'runtime_snapshots': [{'original': 'native-body'}]})
            component.case = self
            component.temp = tempfile.TemporaryDirectory(dir=directory, prefix='actual-disposable-')
            component.base = Path(component.temp.name)
            component.workspace = component.base / 'workspace'; component.workspace.mkdir()
            component.controller = None
            component.completed = True
            component.environment = {}
            component.started = time.monotonic()
            component.previous_handler = signal.getsignal(signal.SIGALRM)
            component.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
            component.leftovers = lambda: []  # No engine/process exists in this pure cleanup fixture.
            component.configure_short_tmp()
            short = component.short_tmp
            self.addCleanup(lambda: short.rmdir() if short.exists() else None)
            self.addCleanup(component.temp.cleanup)
            def original_failure():
                raise ValueError('original work failure must remain primary')
            case = unittest.FunctionTestCase(original_failure)
            case.addCleanup(component.finish)
            result = unittest.TestResult()
            with contextlib.redirect_stdout(BrokenOutput()):
                case.run(result)
            self.assertEqual(len(result.errors), 2)
            self.assertIn('original work failure must remain primary', result.errors[0][1])
            self.assertIn('BrokenPipeError', result.errors[1][1])
            self.assertFalse(component.base.exists(), 'actual Leaf disposal did not finish')
            self.assertFalse(short.exists(), 'actual owned short TMP finally did not finish')
            self.assertIsNone(component.short_tmp_fd)
            pre = json.loads((component.evidence / 'leaf-cleanup-receipt.json').read_bytes())
            final = json.loads((component.evidence / 'receipt.json').read_bytes())
            self.assertEqual(pre['runtime_snapshots'], final['runtime_snapshots'])
            self.assertNotIn('removed', pre['short_tmp'])
            self.assertIs(final['short_tmp']['removed'], True)
            self.assertEqual(final['cleanup']['leftover_pids'], [])

    def test_default_leaf_marker_and_full_json_remain_exact(self):
        leaf = Leaf.__new__(Leaf)
        leaf.receipt = {'full': ['original', {'body': 'retained'}]}
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            leaf._emit_cleanup_receipt()
        self.assertEqual(output.getvalue(),
            'INSTALLED_LEAF_RECEIPT ' + json.dumps(leaf.receipt, sort_keys=True) + '\n')
        self.assertEqual(json.loads(output.getvalue().split('INSTALLED_LEAF_RECEIPT ', 1)[1]), leaf.receipt)

    def test_existing_file_symlink_and_hardlink_targets_are_never_replaced(self):
        for kind in ('existing', 'symlink', 'hardlink'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                component = self.feedback(directory, {'proof': 'new'})
                foreign = Path(directory) / 'foreign'; foreign.write_bytes(b'original-foreign')
                target = component.evidence / 'leaf-cleanup-receipt.json'
                if kind == 'existing':
                    target.write_bytes(b'original-target')
                elif kind == 'symlink':
                    target.symlink_to(foreign)
                else:
                    os.link(foreign, target)
                with self.assertRaises(FileExistsError), contextlib.redirect_stdout(io.StringIO()) as output:
                    component._emit_cleanup_receipt()
                self.assertEqual(output.getvalue(), '')
                self.assertEqual(foreign.read_bytes(), b'original-foreign')
                self.assertEqual(target.read_bytes(), b'original-target' if kind == 'existing' else b'original-foreign')

    def test_nonprivate_foreign_and_aliased_evidence_directories_refuse(self):
        for kind in ('mode', 'foreign', 'symlink'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                component = self.feedback(directory, {'proof': 'original'})
                if kind == 'mode':
                    component.evidence.chmod(0o755)
                    expected = 'private feedback evidence directory'
                elif kind == 'symlink':
                    alias = Path(directory) / 'alias'; alias.symlink_to(component.evidence, target_is_directory=True)
                    component.evidence = alias
                    expected = 'must be canonical'
                else:
                    expected = 'private feedback evidence directory'
                owner = os.getuid() + 1 if kind == 'foreign' else os.getuid()
                with patch('tests.installed_feedback_component.os.getuid', return_value=owner):
                    with self.assertRaisesRegex(ValueError, expected), contextlib.redirect_stdout(io.StringIO()) as output:
                        component._emit_cleanup_receipt()
                self.assertEqual(output.getvalue(), '')
                self.assertFalse((component.evidence / 'leaf-cleanup-receipt.json').exists())

    def test_full_private_file_fsync_precedes_any_stdout(self):
        with tempfile.TemporaryDirectory() as directory:
            component = self.feedback(directory, {'proof': ['original', 'native']})
            synced = []
            actual_fsync = os.fsync
            def fsync(descriptor):
                synced.append(stat.S_IFMT(os.fstat(descriptor).st_mode))
                actual_fsync(descriptor)
            class InspectOutput(io.StringIO):
                def write(inner, text):
                    self.assertEqual(synced, [stat.S_IFREG, stat.S_IFDIR])
                    self.assertEqual(json.loads((component.evidence / 'leaf-cleanup-receipt.json').read_bytes()), component.receipt)
                    return super().write(text)
            with patch('tests.installed_feedback_component.os.fsync', side_effect=fsync), contextlib.redirect_stdout(InspectOutput()):
                component._emit_cleanup_receipt()


if __name__ == '__main__':
    unittest.main()
