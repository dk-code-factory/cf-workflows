"""Actual current Claude child contract/SQL; continuation RPC is SCRIPTED."""
import copy
import unittest
from unittest.mock import patch

import test_selected_current_continuation as fixture
from test_selected_current_inputs import admission


class CurrentSelectedChildContinuation(unittest.TestCase):
    def setUp(self):
        self.f=fixture.CurrentSelectedContinuation('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)

    def setup(self):
        setup=self.f.f.a.setup
        def child_setup():return setup(admission.CLAUDE_PROVIDER,True)
        with patch.object(self.f.f.a,'setup',new=child_setup):self.f.setup()

    def test_original_required_read_child_proof_survives_current_selected_session_observation(self):
        self.setup();actual=self.f.observe();value=self.f.f.a.rc.strict_json(actual.evidence_json)
        self.assertEqual(len(value['children']),1);self.assertTrue(value['children'][0]['complete'])
        self.assertEqual(value['evidence']['basis'],'original-selected-session')
        self.assertEqual(value['continuation']['worker']['remaining_turns'],7)
        self.assertIsNone(value['continuation']['usage']['cost_usd'])
        self.assertTrue(any(row['kind']=='child/parent_terminal'for row in value['evidence']['observations']))
        self.assertEqual(len(self.f.f.a.rows('claims')),1);self.assertEqual(len(self.f.f.a.rows('reservations')),1)

    def test_missing_original_required_child_terminal_cannot_release_selected_continuation(self):
        self.setup();original=self.f.evidence
        def missing():
            value=original();rows=value['evidence']['observations']
            value['evidence']['observations']=[row for row in rows if row['kind']!='child/parent_terminal']
            value['evidence']['observation_count']-=1
            del value['evidence']['observation_kind_counts']['child/parent_terminal']
            return value
        with patch.object(self.f,'evidence',new=missing),self.assertRaises(self.f.f.a.rc.RuntimeUnavailable):self.f.observe()
        self.assertEqual(self.f.f.a.rows('submissions'),[])
