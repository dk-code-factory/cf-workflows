"""ScopedPhase.finish policy over acquired shutdown/evidence/action ports."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests import installed_scoped_reuse_component as component_module
from tests.installed_scoped_reuse_component import ScopedPhase


class SignalPort:
    SIGALRM=14
    ITIMER_REAL=0
    def __init__(self):self.handler='retained-handler';self.alarm=(0,0);self.operations=[]
    def signal(self,kind,handler):self.operations.append(('handler',kind,handler));self.handler=handler
    def setitimer(self,kind,seconds,interval=0):self.operations.append(('timer',kind,seconds,interval));self.alarm=(seconds,interval)


class ScopedCleanupRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run','subprocess.Popen','sqlite3.connect',
                       'pathlib.Path.read_bytes','pathlib.Path.read_text','pathlib.Path.mkdir'):
            guard=patch(target,side_effect=AssertionError('scoped cleanup rule attempted I/O: '+target))
            guard.start();self.addCleanup(guard.stop)
        self.signal=SignalPort();self.saved={}
        self.enterContext(patch.object(component_module,'signal',self.signal))
        self.enterContext(patch.object(component_module,'save',side_effect=lambda path,value:self.saved.update({str(path):copy.deepcopy(value)})))
        self.enterContext(patch.object(Path,'exists',return_value=False))
        self.enterContext(patch.object(component_module.time,'monotonic',return_value=0))
        self.stop=self.enterContext(patch.object(component_module.runner,'_stop'))
        c=self.component=ScopedPhase.__new__(ScopedPhase)
        c.case=self;c.base=Path('/unit/owned');c.workspace=c.base/'workspace';c.evidence=Path('/unit/receipt')
        c.phase='reuse';c.completed=False;c.receipt={'short_tmp':{}}
        c.controller=object();c.controller_log=Mock();c.command=Mock();c.leftovers=Mock(return_value=[])
        c.owner=SimpleNamespace(failed=Mock());c.previous_handler='retained-handler';c.previous_alarm=(0,0)
        c.cleanup_short_tmp=Mock(side_effect=lambda:c.receipt['short_tmp'].update(removed=True))

    def assert_failed(self,status,stages):
        c=self.component
        self.assertFalse(c.receipt['completed'])
        self.assertEqual(c.receipt['cleanup_disposition'],{'status':status,'errors':stages})
        c.owner.failed.assert_called_once_with()
        self.assertEqual(self.saved['/unit/receipt/receipt.json'],c.receipt)
        self.assertEqual(self.signal.handler,c.previous_handler);self.assertEqual(self.signal.alarm,c.previous_alarm)

    def test_shutdown_failure_preserves_first_stop_error_and_never_removes_scratch(self):
        c=self.component;primary=RuntimeError('first stop refusal')
        c.command.side_effect=primary;self.stop.side_effect=OSError('reserved shutdown failure')
        with self.assertRaises(RuntimeError) as caught:c.finish()
        self.assertIs(caught.exception,primary);self.stop.assert_called_once_with(c.controller)
        c.controller_log.close.assert_called_once_with();c.leftovers.assert_called_once_with()
        c.cleanup_short_tmp.assert_not_called()
        self.assert_failed('HOLD',{'stop_command':'RuntimeError','owned_stop':'OSError'})

    def test_poststop_evidence_failure_is_retained_without_masking_stop_refusal(self):
        c=self.component;primary=RuntimeError('first stop refusal')
        c.command.side_effect=primary;c.leftovers.side_effect=ValueError('evidence failure')
        with self.assertRaises(RuntimeError) as caught:c.finish()
        self.assertIs(caught.exception,primary);self.stop.assert_called_once_with(c.controller)
        c.cleanup_short_tmp.assert_not_called()
        self.assert_failed('HOLD',{'stop_command':'RuntimeError','poststop_evidence':'ValueError'})

    def test_log_close_failure_does_not_skip_poststop_evidence(self):
        c=self.component;primary=OSError('log close failure');c.controller_log.close.side_effect=primary
        with self.assertRaises(OSError) as caught:c.finish()
        self.assertIs(caught.exception,primary);c.leftovers.assert_called_once_with()
        c.cleanup_short_tmp.assert_called_once_with()
        self.assert_failed('complete',{'log_close':'OSError'})

    def test_exhausted_original_cleanup_budget_holds_without_more_evidence_or_scratch(self):
        c=self.component;primary=RuntimeError('first stop refusal');c.command.side_effect=primary
        with patch.object(component_module.time,'monotonic',side_effect=[0,15]):
            with self.assertRaises(RuntimeError) as caught:c.finish()
        self.assertIs(caught.exception,primary);self.stop.assert_called_once_with(c.controller)
        c.controller_log.close.assert_called_once_with();c.leftovers.assert_not_called()
        c.cleanup_short_tmp.assert_not_called()
        self.assert_failed('HOLD',{'stop_command':'RuntimeError','poststop_evidence':'CleanupExpired'})

    def test_owned_leftover_value_blocks_scratch_deletion(self):
        c=self.component;c.leftovers.return_value=[123]
        with self.assertRaises(AssertionError):c.finish()
        c.cleanup_short_tmp.assert_not_called()
        self.assertEqual(c.receipt['cleanup'],{'address_removed':True,'leftover_pids':[123]})
        self.assert_failed('HOLD',{'poststop_evidence':'AssertionError'})

    def test_valid_shutdown_and_evidence_release_scratch_action(self):
        c=self.component
        c.finish()
        c.command.assert_called_once_with('stop','--workspace','/unit/owned/workspace',limit=3,cleanup=True)
        self.stop.assert_called_once_with(c.controller);c.controller_log.close.assert_called_once_with()
        c.leftovers.assert_called_once_with();c.cleanup_short_tmp.assert_called_once_with()
        self.assertEqual(c.receipt['cleanup'],{'address_removed':True,'leftover_pids':[]})
        self.assert_failed('complete',{})

    def test_insufficient_remaining_time_holds_before_scratch_action(self):
        c=self.component
        with patch.object(component_module.time,'monotonic',side_effect=[0,0,13,13]):
            with self.assertRaises(BaseException) as caught:c.finish()
        self.assertEqual(type(caught.exception).__name__,'CleanupExpired')
        c.cleanup_short_tmp.assert_not_called()
        self.assert_failed('HOLD',{'scratch':'CleanupExpired'})

    def test_scratch_action_failure_retains_hold_receipt(self):
        c=self.component;primary=ValueError('acquired scratch action refused')
        c.cleanup_short_tmp.side_effect=primary
        with self.assertRaises(ValueError) as caught:c.finish()
        self.assertIs(caught.exception,primary)
        c.leftovers.assert_called_once_with();c.cleanup_short_tmp.assert_called_once_with()
        self.assert_failed('HOLD',{'scratch':'ValueError'})
