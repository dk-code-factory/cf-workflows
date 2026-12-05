"""Pure actual ScopedPhase.finish contracts with SCRIPTED command/child ports."""
import json
import os
from pathlib import Path
import signal
import tempfile
import unittest
from unittest.mock import Mock, patch

from tests.installed_scoped_reuse_component import Owner, ScopedPhase, read


class CleanupCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='scoped-cleanup-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name); self.root.chmod(0o700)
        owner = Owner(self.root / 'owned', 'seed', 'a' * 64)
        self.component = c = ScopedPhase.__new__(ScopedPhase)
        c.owner = owner; c.base = owner.path; c.case = self
        c.workspace = c.base / 'workspace'; c.workspace.mkdir()
        c.evidence = self.root / 'receipt'; c.evidence.mkdir()
        c.phase = 'reuse'; c.completed = False; c.receipt = {}
        c.controller = object(); c.controller_log = Mock()
        c.command = Mock(return_value=None); c.leftovers = Mock(return_value=[])
        c.short_tmp = self.root / 'scratch'; c.short_tmp.mkdir(mode=0o700)
        c.short_tmp_fd = os.open(c.short_tmp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        s = os.fstat(c.short_tmp_fd)
        c.receipt['short_tmp'] = {'path': str(c.short_tmp), 'device': s.st_dev,
            'inode': s.st_ino, 'uid': s.st_uid, 'mode': 0o700}
        c.previous_handler = signal.getsignal(signal.SIGALRM)
        c.previous_alarm = signal.getitimer(signal.ITIMER_REAL)
        self.addCleanup(self.close_scratch_fd)
        self.stop = self.enterContext(patch('tests.installed_scoped_reuse_component.runner._stop'))

    def close_scratch_fd(self):
        if self.component.short_tmp_fd is not None:
            os.close(self.component.short_tmp_fd)
            self.component.short_tmp_fd = None

    def assert_failed_receipt(self):
        c = self.component
        self.assertEqual(read(c.base / 'status.json'), {'status': 'FAILED'})
        receipt = read(c.evidence / 'receipt.json')
        self.assertFalse(receipt['completed'])
        self.assertEqual(signal.getsignal(signal.SIGALRM), c.previous_handler)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), c.previous_alarm)
        return receipt


class StopRefusal(CleanupCase):
    def test_stop_refusal_still_proves_shutdown_and_removes_owned_scratch(self):
        c = self.component; primary = AssertionError('SCRIPTED stop rc1')
        c.command.side_effect = primary
        with self.assertRaises(AssertionError) as caught:
            c.finish()
        self.assertIs(caught.exception, primary)
        self.stop.assert_called_once_with(c.controller)
        c.controller_log.close.assert_called_once_with()
        c.leftovers.assert_called_once_with()
        receipt = self.assert_failed_receipt()
        self.assertEqual(receipt['cleanup'], {'address_removed': True, 'leftover_pids': []})
        self.assertEqual(receipt['cleanup_disposition']['status'], 'complete')
        self.assertTrue(receipt['short_tmp']['removed']); self.assertFalse(c.short_tmp.exists())
        self.assertIn('stop_command', receipt['cleanup_disposition']['errors'])

    def test_work_failure_remains_first_in_real_unittest_cleanup_results(self):
        c = self.component; c.command.side_effect = RuntimeError('SCRIPTED stop refusal')
        class Work(unittest.TestCase):
            def runTest(inner):
                inner.addCleanup(c.finish)
                raise TimeoutError('original work failure')
        result = unittest.TestResult(); Work().run(result)
        self.assertEqual(len(result.errors), 2)
        self.assertIn('original work failure', result.errors[0][1])
        self.assertIn('SCRIPTED stop refusal', result.errors[1][1])
        c.leftovers.assert_called_once_with()
        self.assertFalse(c.short_tmp.exists())
        self.assert_failed_receipt()


class ShutdownHold(CleanupCase):
    def test_shutdown_failure_preserves_first_stop_error_and_never_removes_scratch(self):
        c = self.component; primary = RuntimeError('first stop refusal')
        c.command.side_effect = primary; self.stop.side_effect = OSError('SCRIPTED reserved shutdown failure')
        with self.assertRaises(RuntimeError) as caught:
            c.finish()
        self.assertIs(caught.exception, primary)
        c.controller_log.close.assert_called_once_with(); c.leftovers.assert_called_once_with()
        receipt = self.assert_failed_receipt()
        self.assertEqual(receipt['cleanup_disposition']['status'], 'HOLD')
        self.assertIn('owned_stop', receipt['cleanup_disposition']['errors'])
        self.assertTrue(c.short_tmp.exists()); self.assertFalse(receipt['short_tmp'].get('removed', False))

    def test_poststop_evidence_failure_is_retained_without_masking_stop_refusal(self):
        c = self.component; primary = RuntimeError('first stop refusal')
        c.command.side_effect = primary; c.leftovers.side_effect = ValueError('SCRIPTED evidence failure')
        with self.assertRaises(RuntimeError) as caught:
            c.finish()
        self.assertIs(caught.exception, primary)
        self.stop.assert_called_once_with(c.controller)
        receipt = self.assert_failed_receipt()
        self.assertEqual(receipt['cleanup_disposition']['status'], 'HOLD')
        self.assertIn('poststop_evidence', receipt['cleanup_disposition']['errors'])
        self.assertTrue(c.short_tmp.exists())

    def test_log_close_failure_does_not_skip_poststop_evidence(self):
        c = self.component; primary = OSError('SCRIPTED log close failure')
        c.controller_log.close.side_effect = primary
        with self.assertRaises(OSError) as caught:
            c.finish()
        self.assertIs(caught.exception, primary); c.leftovers.assert_called_once_with()
        receipt = self.assert_failed_receipt()
        self.assertIn('log_close', receipt['cleanup_disposition']['errors'])
        self.assertFalse(c.short_tmp.exists())


    def test_exhausted_original_cleanup_budget_holds_without_more_evidence_or_scratch(self):
        c = self.component; primary = RuntimeError('first stop refusal')
        c.command.side_effect = primary
        with patch('tests.installed_scoped_reuse_component.time.monotonic', side_effect=[0, 15]):
            with self.assertRaises(RuntimeError) as caught:
                c.finish()
        self.assertIs(caught.exception, primary)
        self.stop.assert_called_once_with(c.controller); c.controller_log.close.assert_called_once_with()
        c.leftovers.assert_not_called()
        receipt = self.assert_failed_receipt()
        self.assertEqual(receipt['cleanup_disposition']['status'], 'HOLD')
        self.assertTrue(c.short_tmp.exists())


class ScratchGuards(CleanupCase):
    def test_live_address_or_owned_leftover_blocks_scratch_deletion(self):
        c = self.component
        for obstruction in ('address', 'leftover'):
            with self.subTest(obstruction=obstruction):
                address = c.workspace / '.agent-workflow/controller.address'
                if obstruction == 'address':
                    address.parent.mkdir(); address.write_text('/SCRIPTED/no-socket')
                else:
                    address.unlink(); c.leftovers.return_value = [123]
                with self.assertRaises(AssertionError):
                    c.finish()
                receipt = self.assert_failed_receipt()
                self.assertEqual(receipt['cleanup_disposition']['status'], 'HOLD')
                self.assertTrue(c.short_tmp.exists())

    def test_scratch_identity_drift_refuses_deletion_after_confirmed_shutdown(self):
        c = self.component; c.short_tmp.chmod(0o755)
        with self.assertRaises(AssertionError):
            c.finish()
        receipt = self.assert_failed_receipt()
        self.assertEqual(receipt['cleanup_disposition']['status'], 'HOLD')
        self.assertFalse(receipt['short_tmp']['removed'])
        self.assertEqual(receipt['short_tmp']['cleanup_error'], 'ValueError')
        self.assertTrue(c.short_tmp.exists())

    def test_successful_B_persists_comparison_before_original_owned_deletion(self):
        c = self.component; c.completed = True
        import shutil
        remove = shutil.rmtree
        def checked_remove(path, *args, **kwargs):
            if Path(path) == c.base:
                self.assertTrue(read(c.evidence / 'receipt.json')['completed'])
                self.assertEqual(read(c.evidence / 'receipt.json')['cleanup_disposition']['status'], 'complete')
                self.assertFalse(c.short_tmp.exists())
            return remove(path, *args, **kwargs)
        with patch('tests.installed_scoped_reuse_component.shutil.rmtree', side_effect=checked_remove):
            c.finish()
        self.assertFalse(c.base.exists()); self.assertFalse(c.short_tmp.exists())
        self.assertTrue(read(c.evidence / 'receipt.json')['completed'])


class CollectorDeadline(CleanupCase):
    def test_expiry_unwinds_real_collectors_before_any_later_io(self):
        for blocked in ('proc_read', 'container_inspection'):
            with self.subTest(blocked=blocked):
                if blocked == 'container_inspection':
                    self.close_scratch_fd()
                    self.setUp()
                c = self.component; del c.leftovers
                c.environment = {'XDG_STATE_HOME': str(c.base / 'state')}
                c.runtime_ready = True
                (c.base / 'controller.log').write_text('genuine local log')
                primary = RuntimeError('SCRIPTED original stop refusal')
                c.command.side_effect = primary
                entry = Path('/SCRIPTED-proc/424242')
                real_iterdir = Path.iterdir
                visits = []
                def finite_proc(path):
                    if path == Path('/proc'):
                        visits.append('proc-list')
                        return iter([entry]) if blocked == 'proc_read' else iter([])
                    return real_iterdir(path)
                real_read = Path.read_text
                def blocked_read(path, *args, **kwargs):
                    if path == entry / 'stat':
                        visits.append('proc-read-expiry')
                        signal.getsignal(signal.SIGALRM)(signal.SIGALRM, None)
                        self.fail('expired collector returned to blocked read')
                    return real_read(path, *args, **kwargs)
                def inspect(*, cleanup):
                    visits.append('container-inspection')
                    self.assertTrue(cleanup)
                    if blocked == 'container_inspection':
                        signal.getsignal(signal.SIGALRM)(signal.SIGALRM, None)
                        self.fail('expired collector returned to container port')
                    self.fail('container inspection continued after proc expiry')
                c.owned_containers = Mock(side_effect=inspect)
                with patch.object(Path, 'iterdir', finite_proc), patch.object(Path, 'read_text', blocked_read), \
                     patch('tests.installed_scoped_reuse_component.shutil.copyfile', side_effect=AssertionError('late log copy')) as copyfile, \
                     patch('tests.installed_scoped_reuse_component.shutil.copytree', side_effect=AssertionError('late state copy')) as copytree, \
                     patch.object(c, 'cleanup_short_tmp', wraps=c.cleanup_short_tmp) as scratch:
                    with self.assertRaises(RuntimeError) as caught:
                        c.finish()
                self.assertIs(caught.exception, primary)
                self.stop.assert_called_once_with(c.controller)
                c.controller_log.close.assert_called_once_with()
                copyfile.assert_not_called(); copytree.assert_not_called(); scratch.assert_not_called()
                if blocked == 'proc_read':
                    c.owned_containers.assert_not_called()
                    self.assertEqual(visits, ['proc-list', 'proc-read-expiry'])
                else:
                    c.owned_containers.assert_called_once_with(cleanup=True)
                    self.assertEqual(visits, ['proc-list', 'container-inspection'])
                receipt = self.assert_failed_receipt()
                self.assertEqual(receipt['cleanup_disposition']['status'], 'HOLD')
                self.assertIn('poststop_evidence', receipt['cleanup_disposition']['errors'])
                self.assertTrue(c.short_tmp.exists())
