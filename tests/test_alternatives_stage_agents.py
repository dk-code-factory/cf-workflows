"""Exact stage definitions agree with the authored graph and helper assignment."""
import hashlib
from pathlib import Path
import unittest

import yaml
import dk_pr_fix
from prfix import alternatives
from prfix.prepare import agent_definition
from test_issue_public_execution import PublicFixture

ROOT=Path(__file__).resolve().parents[1]/'cf_workflows/workflows/dk-pr-fix/workflows'


class AlternativesStageAgents(unittest.TestCase):
    def test_finite_graph_bindings_preserve_roles_effort_and_readonly_contract(self):
        document=yaml.safe_load((ROOT/'alternatives-stage.yml').read_bytes())
        native=document['jobs']['native']['steps'][0]
        self.assertEqual(native['with']['agent'],{'select':'${{ needs.next.outputs.result.definition }}',
            'definitions':{'leaf':'agents/alternatives-leaf.yaml','verifier':'agents/alternatives-verifier.yaml'}})
        hashes=alternatives.stage_definitions()
        for role in ('leaf','verifier'):
            raw=(ROOT/('agents/alternatives-'+role+'.yaml')).read_bytes();value=agent_definition(raw)
            generic=agent_definition((ROOT/('agents/'+role+'.yaml')).read_bytes())
            self.assertEqual(hashes[role],hashlib.sha256(raw).hexdigest())
            self.assertEqual(value.get('model'),generic.get('model'))
            self.assertEqual(value.get('reasoning-effort'),generic.get('reasoning-effort'))
            self.assertIn('Return exactly one JSON object with stage and result.',value['instructions'])
            self.assertIn('Read only',value['instructions']);self.assertIn('do not',value['instructions'].lower())
            self.assertNotIn('requires boolean complete',value['instructions'])
            self.assertNotIn('Return JSON with boolean complete',value['instructions'])
            self.assertNotIn('tools',value)
        self.assertEqual(native['with']['output']['schema'],'alternatives-stage')
        self.assertEqual(document['schemas']['alternatives-stage']['required'],['stage','result'])
        self.assertIn('Independently verify',agent_definition((ROOT/'agents/alternatives-verifier.yaml').read_bytes())['instructions'])


class BoundStageAssignment(PublicFixture):
    def test_original_helper_assigns_exact_stage_sources_and_refuses_drift(self):
        self.engine.pause_after=1
        self.dispatch()
        expected=alternatives.stage_definitions()
        self.assertEqual(self.plan['tasks'][0]['stage_definitions'],expected)
        step=self.invoke('alternatives_next')['result']['output']
        self.assertEqual(step['definition'],'leaf')
        self.assertEqual(step['task_input']['definition_sha256'],expected['leaf'])
        self.assertEqual(step['task_input']['tools'],'read-only');self.assertEqual(step['task_input']['skills'],[])
        self.assertFalse(step['task_input']['writes']);self.assertFalse(step['task_input']['publication'])
        # The shared assignment constructor keeps verifier selection distinct
        # from the ordinary leaf stage under the same immutable source binding.
        from types import SimpleNamespace
        task=step['task_input']
        identity={key:task[key] for key in ('entry','skill','adapter','role','assignment','checklist',
                                          'role_prompt','prompts','agent','provider')}
        identity.update(definition_sha256=expected['leaf'],verifier_sha256=expected['verifier'])
        bound=SimpleNamespace(identity=identity,scope=task['scope'],instructions=task['instructions'],
            values=task['options'],pins={**task['context']['pins'],'readable':task['readable']},
            requirements=task['context']['requirements'])
        verification=alternatives.Walk.assignment(bound,'verification',None,'fixed-verification',{})
        self.assertEqual(verification['role'],'verifier')
        self.assertEqual(verification['definition_sha256'],expected['verifier'])
        self.assertEqual(verification['tools'],'read-only');self.assertEqual(verification['skills'],[])
        self.plan['tasks'][0]['stage_definitions']['leaf']='f'*64
        with self.assertRaisesRegex(ValueError,'stage definitions differ'):
            with __import__('prfix.core',fromlist=['Ledger']).Ledger(self.repo,self.plan['logical_run'],None) as ledger:
                alternatives._walk(self.repo,None,ledger,self.plan,self.plan['tasks'][0])
