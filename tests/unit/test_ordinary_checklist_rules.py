"""Original checklist parser/session rules with literal acquired records."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import dk_pr_fix
from prfix import checklist, ordinary_checklist_source as source
from prfix import alternatives, decisions, initial_candidate, splitting
from tests import test_runtime_component_controls as wire


class OriginalChecklistRules(unittest.TestCase):
    def setUp(self):
        self.envelope = wire.envelope()
        self.envelope['context'].update(job_id='prepare', step_id='check')
        self.envelope['input'] = {'plan': 'artifacts/' + '0' * 64 + '.json',
            'claim': 'claim_' + '1' * 64, 'agent': 'agent_' + '9' * 32,
            'round': 1, 'publication': ''}
        self.envelope['caller_deadline'] = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
            'end_ns': 200_000_000_000, 'scope': {'phase': 'execute',
                'context': {k: v for k, v in self.envelope['context'].items()
                    if k not in ('execution_fingerprint', 'credential_refs')},
                'runtime_owner': copy.deepcopy(self.envelope['runtime_owner'])}}

    def test_actual_flat_declaration_parser_rejects_wrappers_foreign_coordinates_and_allowances(self):
        with patch.object(source.rc.time, 'monotonic_ns', return_value=100_000_000_000):
            good = source.CheckPreparePort.from_original_envelope(self.envelope)
            self.assertEqual(good._inputs_json, source.rc.go_json(self.envelope['input']))
            for injury in ('wrapped','extra','plan','agent','round-bool','round-zero','round-over',
                    'publication','job','step','phase','deadline','token'):
                value = copy.deepcopy(self.envelope)
                if injury=='wrapped':value['input']={'operation':'check_prepare','payload':value['input']}
                elif injury=='extra':value['input']['task']='foreign'
                elif injury=='plan':value['input']['plan']='mutable/plan.json'
                elif injury=='agent':value['input']['agent']='foreign'
                elif injury=='round-bool':value['input']['round']=True
                elif injury=='round-zero':value['input']['round']=0
                elif injury=='round-over':value['input']['round']=4
                elif injury=='publication':value['input']['publication']='public'
                elif injury=='job':value['context']['job_id']='accept'
                elif injury=='step':value['context']['step_id']='accepted'
                elif injury=='phase':value['phase']='reconcile'
                elif injury=='deadline':value['caller_deadline']['end_ns']=1
                else:value['task_state']['token']='foreign'
                with self.subTest(injury=injury), self.assertRaises(source.rc.RuntimeUnavailable):
                    source.CheckPreparePort.from_original_envelope(value)

    def prepare(self, *, agent='agent-original', state='incomplete', round_number=1, previous=0):
        claim = {'id': 'claim-original', 'agent': agent, 'state': state,
            'assignment': 'artifacts/assignment.json', 'report': 'artifacts/report.json'}
        inputs = {'claim': claim['id'], 'agent': 'agent-original', 'round': round_number}
        snapshot = {k: 'literal-' + k for k in ('pr','author_id','actor_id','head_repository',
            'head_branch','target_branch','target_tree','base_tree','local_tree','diff',
            'discussion','instructions','settings')}
        task = {'id': 'task-original', 'kind': 'review', 'writes': False, 'resources': []}
        assignment = {'task': task, 'snapshot': snapshot}
        def execute(sql, args):
            if sql == 'SELECT * FROM claims WHERE id=?':
                self.assertEqual(args, (claim['id'],));row = claim
            else:
                self.assertEqual(args, (claim['id'], claim['id']))
                self.assertIn('UNION ALL', sql);row = None if previous is None else (previous,)
            return SimpleNamespace(fetchone=lambda: row)
        ledger = SimpleNamespace(db=SimpleNamespace(execute=execute))
        artifacts = {claim['assignment']: assignment, claim['report']: {'contract_error': 'literal gap'}}
        with patch.object(checklist, 'read_artifact', side_effect=lambda root, name: artifacts[name]), \
                patch.object(checklist.app, '_snapshot', return_value=copy.deepcopy(snapshot)):
            return checklist.prepare('/literal/workspace', object(), ledger, {}, inputs)

    def test_original_session_and_round_guards_precede_current_snapshot(self):
        good = self.prepare()
        self.assertEqual(good['task_input'], {'claim': 'claim-original',
            'assignment_reference': 'artifacts/assignment.json',
            'prior_report_reference': 'artifacts/report.json', 'round': 1, 'contract_error': 'literal gap'})
        for injury in ({'agent': 'foreign'}, {'state': 'complete'}, {'round_number': True},
                {'round_number': 0}, {'round_number': 4}, {'round_number': 3}, {'previous': None}):
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                self.prepare(**injury)
