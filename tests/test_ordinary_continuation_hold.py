"""Initial-only source refuses original checklist before another native turn."""
import copy
import unittest
from unittest.mock import patch
import test_ordinary_baseline_applied as fixture


class InitialContinuationHold(unittest.TestCase):
    def setUp(self):
        f=fixture.OrdinaryBaselineApplied('runTest');f.setUp();self.addCleanup(f.doCleanups)
        self.f=f;self.module=f.module;self.h=f.h;self.core=f.core;self.ledger=f.ledger;self.rc=f.rc
        # Actual initial contract rejection produces the original incomplete
        # same-session claim and report, rather than fabricated state flags.
        f.report['checklist']=[]
        rejected=f.accept();self.assertFalse(self.rc.strict_json(rejected.result_json)['complete'])
        self.claim=self.rows('claims')[0]
        import action
        self.action=action
        for name,value in (('app',f.module.app),('Ledger',f.core.Ledger),('__file__',str(f.h.actions/'helpers/action.py'))):
            p=patch.object(action,name,value);p.start();self.addCleanup(p.stop)

    def rows(self,t):return [dict(row) for row in self.ledger.db.execute('SELECT * FROM '+t+' ORDER BY rowid')]

    def test_authored_original_check_prepare_refuses_before_journal_or_native_effect(self):
        native=self.rc.strict_json((self.h.source/'workflows/native.yml').read_bytes())
        step=native['jobs']['prepare']['steps'][0];declaration=native['step-definitions'][step['use-definition']]['step']
        self.assertEqual(declaration['input'],'${{ parameters.payload }}')
        self.assertEqual(declaration['argv'],['python3','-B','/actions/helpers/action.py','${{ parameters.operation }}'])
        self.assertEqual(step['with']['operation'],'check_prepare')
        values={'plan':self.f.inputs['plan'],'claim':self.claim['id'],'agent':self.claim['agent'],'round':1,'publication':''}
        payload={key:values[value.removeprefix('${{ inputs.').removesuffix(' }}')] for key,value in step['with']['payload'].items()}
        envelope=self.f.request();envelope['input']=payload
        envelope['context'].update(job_id='prepare',step_id='check',attempt_id='check-prepare-attempt')
        envelope['caller_deadline']['scope']['context']={k:v for k,v in envelope['context'].items() if k not in ('execution_fingerprint','credential_refs')}
        before={t:self.rows(t) for t in ('claims','operations','reservations','submissions','report_rejections')}
        with patch.object(self.action,'dispatch',side_effect=AssertionError('unqualified continuation dispatch')),\
                self.assertRaisesRegex(ValueError,'ordinary checklist continuation remains HOLD'):
            self.action.handle(step['with']['operation'],envelope,self.h.repo,self.f.f.f.f.provider)
        self.assertEqual(before,{t:self.rows(t) for t in before})

    def test_historical_no_capsule_branch_keeps_original_checklist_prompt_and_references(self):
        # Same original action route, with only the private capsule-presence
        # predicate absent: this proves the guard leaves historical behavior.
        inputs={'plan':self.f.inputs['plan'],'claim':self.claim['id'],'agent':self.claim['agent'],'round':1,'publication':''}
        value=self.f.request();value['input']=inputs
        value['context'].update(job_id='prepare',step_id='check',attempt_id='check-prepare-attempt')
        from pathlib import Path
        exists=Path.exists
        def absent(path):
            return False if path.name=='ordinary_input_capsule.json' else exists(path)
        with patch.object(Path,'exists',absent):
            result=self.action.handle('check_prepare',value,self.h.repo,self.f.f.f.f.provider)
        output=result['result']['output']
        self.assertTrue(output['prompt'].startswith('Correct only the rejected report contract'))
        self.assertEqual(output['task_input'],{'claim':self.claim['id'],'assignment_reference':self.claim['assignment'],
            'prior_report_reference':self.claim['report'],'round':1,
            'contract_error':self.core.read_artifact(self.h.repo,self.claim['report'])['contract_error']})
        self.assertEqual(self.rows('claims')[0],self.claim)
