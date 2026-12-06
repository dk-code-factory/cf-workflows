"""Force real capture overlap through unchanged original finite helper consumers."""
from contextlib import contextmanager
import threading
import unittest
from unittest.mock import patch
import dk_pr_fix
from prfix import capture
from tests.test_public_entry_ci_runtime import CIHelperComposition
from tests.test_public_entry_reply_runtime import ReplyRuntimeHelperBarrier


@contextmanager
def forced_reverse_capture(case):
    original_capture=capture.GitHub.capture
    original_request=capture.GitHub.request
    state={'epoch':None,'complete':[]}

    def captured(port,pr):
        case.assertIsNone(state['epoch'])
        epoch={'barrier':threading.Barrier(4,timeout=1),
               'events':[threading.Event() for _ in range(4)],'observed':[]}
        epoch['events'][0].set();state['epoch']=epoch
        try:
            value=original_capture(port,pr)
            case.assertEqual(epoch['observed'],['threads','inline','reviews','comments'])
            state['complete'].append(tuple(epoch['observed']))
            return value
        finally:state['epoch']=None

    def requested(port,method,path,payload=None):
        epoch=state['epoch'];branch=None
        if epoch is not None:
            if method=='POST' and path=='graphql':branch='threads'
            elif path.endswith('/comments?per_page=100&page=1'):
                branch='comments' if '/issues/' in path else 'inline'
            elif path.endswith('/reviews?per_page=100&page=1'):branch='reviews'
        if branch is None:return original_request(port,method,path,payload)
        epoch['barrier'].wait()
        index=['threads','inline','reviews','comments'].index(branch)
        if not epoch['events'][index].wait(1):raise AssertionError('preceding branch did not finish')
        try:
            value=original_request(port,method,path,payload)
            epoch['observed'].append(branch)
            return value
        finally:
            if index<3:epoch['events'][index+1].set()

    with patch.object(capture.GitHub,'capture',captured),patch.object(capture.GitHub,'request',requested):
        yield state
    case.assertIsNone(state['epoch'])


class ParallelConsumers(unittest.TestCase):
    def test_actual_four_branch_barriers_and_reversed_original_full_CI_reply_consumers(self):
        cases=[(CIHelperComposition,'test_success_all_eight_helpers_and_sixty_four_commands',8,64),
               (CIHelperComposition,'test_default_failure_all_five_cycles_and_original_incomplete_completion',24,216),
               (CIHelperComposition,'test_configured_exception_preserves_failed_inventory_and_exact_verified_attempt',8,70),
               # CURRENT c153 shares the audience claim's one observation.
               # The inner consumer still verifies the exact91-call witness;
               # historical14-capture/98-call datasets remain unchanged.
               (ReplyRuntimeHelperBarrier,'test_exact_nine_original_operations_literal_transcript_and_genuine_held_state',13,91)]
        for cls,method,epochs,rows in cases:
            with self.subTest(original=method):
                case=cls(method)
                try:
                    case.setUp()
                    with forced_reverse_capture(self) as proof:getattr(case,method)()
                    self.assertEqual(len(proof['complete']),epochs)
                    self.assertEqual(len(case.calls),rows)
                    self.assertEqual(len(case.rows()),rows)
                    self.assertTrue(all(row['accepted'] for row in case.rows()))
                    self.assertTrue(all(order==('threads','inline','reviews','comments') for order in proof['complete']))
                finally:case.doCleanups()


if __name__=='__main__':unittest.main()
