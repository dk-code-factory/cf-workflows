"""Real compiler/Ledger/rollback controls; engine audit responses are SCRIPTED."""
import copy
import math
import unittest
from unittest.mock import patch

import test_issue_uncertain_absent_fixture_runtime as rollback
import test_selected_revised_accepted as selected


class FixtureBoundaries(unittest.TestCase):
    def test_rounded_scripted_audit_end_keeps_original_guard_and_real_rollback(self):
        case=rollback.UncertainAbsentFixture('test_actual_isolated_action_entry_uses_runtime_control_for_real_rollback')
        self.addCleanup(case.doCleanups)
        actual=case.helper;coordinates=[]
        def helper():
            value,control=actual();original=value.disposition_envelope
            def envelope():
                request=original();end=request['caller_deadline']['end_ns']
                # An arithmetic-only SCRIPTED audit coordinate, never used as
                # the real rollback's caller end or a runtime grant.
                probe=copy.deepcopy(request);chosen=1_000_000_001
                probe['caller_deadline']['end_ns']=chosen
                self.assertGreater(chosen/1e9*1e9,chosen)
                with self.assertRaises(AssertionError):
                    value.rpc(probe)(probe['task_state'],{'operation':'get_current_run'},chosen/1e9)
                conservative=math.nextafter(chosen/1e9,-math.inf)
                self.assertLessEqual(conservative*1e9,chosen)
                value.rpc(probe)(probe['task_state'],{'operation':'get_current_run'},conservative)
                # The effect uses the actual unmodified original sampled end,
                # through the same existing runtime conversion as production.
                deadline=rollback.runtime._read_deadline(end,2,required=True)
                self.assertLessEqual(deadline*1e9,end)
                value.rpc(request)(request['task_state'],{'operation':'get_current_run'},deadline)
                self.assertEqual(request['caller_deadline']['end_ns'],end)
                coordinates.append(end);return request
            value.disposition_envelope=envelope
            return value,control
        with patch.object(case,'helper',side_effect=helper),\
             patch.object(rollback.runtime,'_read_deadline',wraps=rollback.runtime._read_deadline) as convert:
            case.test_actual_isolated_action_entry_uses_runtime_control_for_real_rollback()
        self.assertEqual(len(coordinates),1)
        # Setup/finalization has its own real caller ends. For this exact
        # disposal end: one control and all three actual audit preparations.
        self.assertEqual(sum(call.args[0]==coordinates[0] for call in convert.call_args_list),4)

    def test_concurrent_race_consumes_exact_actual_preflight_proof_without_reobserving(self):
        case=selected.RevisedAccepted('test_legitimate_concurrent_prior_acceptance_preserves_actual_revised_original_split')
        self.addCleanup(case.doCleanups);case.setUp()
        original=case.f.preflight;captured=[]
        def preflight(*args,**kwargs):
            value=original(*args,**kwargs)
            if not args and value.get('preflight')=='admitted':
                proof=case.f.transport._selected_revised_inputs
                self.assertIs(type(proof),selected.revised.SelectedRevisedInputs)
                captured.append((proof,copy.deepcopy(proof.document())))
            return value
        with patch.object(case.f,'preflight',side_effect=preflight),\
             patch.object(case,'fresh',side_effect=AssertionError('redundant reopened observation')),\
             patch.object(selected.selected.SelectedClaimTransport,'original_revised_inputs',
                          side_effect=AssertionError('redundant full getter')):
            produced=case.prior_race()
        self.assertEqual(len(captured),1)
        self.assertIs(produced,captured[0][0])
        self.assertEqual(produced.document(),captured[0][1])
