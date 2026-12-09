"""Original current selected SQL joined to SCRIPTED fresh engine/session ports."""
import copy
import hashlib
import importlib
import unittest
from unittest.mock import patch

import test_selected_current_checklist_history as fixture


class CurrentSelectedContinuation(unittest.TestCase):
    def setUp(self):
        self.f=fixture.CurrentChecklistHistory('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)

    def setup(self):
        self.setup_inputs()
        self.prior=self.f.read()

    def setup_inputs(self):
        a=self.f.a;accept=a.accept
        def initial_accept(*args,**kwargs):
            original=a.evidence
            def evidence():
                value=original();value['dependency']['worker'].update(status='idle',remaining_turns=7)
                return value
            with patch.object(a,'evidence',new=evidence):return accept(*args,**kwargs)
        with patch.object(a,'accept',new=initial_accept):self.f.setup()
        self.module=importlib.import_module(a.module.__package__+'.selected_continuation')
        self.calls=[]

    def evidence(self):
        return self._evidence(self.f.a.rc.strict_json(self.prior.facts_json))

    def _evidence(self,facts):
        old=facts['history'][0]['record']['native'];dep=old['dependency'];c=self.f.proof['current_run']
        first={k:copy.deepcopy(dep[k])for k in self.module.ordinary._MESSAGE if k in dep}
        first.update(sequence=1,generation=dep['message']['generation'],status='succeeded')
        workflow,job=dep['coordinate'].split('/jobs/',1);job,step=job.split('/steps/',1)
        base={'version':1,'kind':'helper-native-continuation-v1','execution_authority':'none',
            'current_run':copy.deepcopy(c),'capture_identity':self.f.proof['capture_identity'],
            'parent':{'workflow':'workflows/task.yml','run_id':'parent-original','job_id':'checklist','iteration':1},
            'producer':{'workflow':workflow,'run_id':dep['current_run']['original_action']['run_id'],
                'job_id':job,'step_id':step,'iteration':1},
            'continuation':{'workflow':c['original_action']['workflow'],'run_id':c['original_action']['run_id'],
                'job_id':'checklist','step_id':'task','iteration':1},
            'original':copy.deepcopy(first),'latest':copy.deepcopy(first),'messages':[copy.deepcopy(first)],
            'agent':dep['agent'],'role':facts['claim_record']['inspection']['controls']['selected_role'],
            'session_fingerprint':dep['session_fingerprint'],'definition_sha256':dep['definition_sha256'],
            'definition_identity':dep['definition_identity'],'delivery':copy.deepcopy(dep['delivery']),
            'output_contract_sha256':dep['output_sha256'],'native_effort_profile':'','native_policy_identity':'',
            'worker':copy.deepcopy(dep['worker']),'usage':copy.deepcopy(old['usage']),
            'uncertainty':{'active':False,'uncertain':False,'failure_class':''}}
        value={'version':1,'kind':'helper-selected-native-continuation-v1','execution_authority':'none',
            'capture_identity':base['capture_identity'],'continuation':base,
            **{k:copy.deepcopy(old[k])for k in ('skill','evidence','children','native_policy','uncertainty')}}
        value['evidence']['basis']='original-selected-session'
        return value

    def rpc(self,d,q,e):
        self.calls.append((copy.deepcopy(q),e))
        if q=={'operation':'get_current_selected_native_continuation_v1'}:return self.evidence()
        return self.f.rpc(d,q,e)

    def observe(self,rpc=None):
        with self.f.a.observed(rpc or self.rpc):return self.module.observe(self.prior,self.f.a.plan)

    def test_genuine_selected_history_and_fresh_same_session_observation_preserve_remaining(self):
        self.setup();before={t:self.f.a.rows(t)for t in ('claims','operations','report_rejections','reservations')}
        actual=self.observe();value=self.f.a.rc.strict_json(actual.evidence_json)
        self.assertIs(type(actual),self.module.CurrentSelectedContinuation)
        self.assertEqual(value['continuation']['worker']['remaining_turns'],7)
        self.assertIsNone(value['continuation']['usage']['input_tokens'])
        self.assertEqual(before,{t:self.f.a.rows(t)for t in before})
        self.assertEqual(self.calls[0][0],{'operation':'get_current_selected_native_continuation_v1'})
        self.assertEqual({end for _,end in self.calls},{self.prior.context.deadline})

    def test_current_cumulative_ledger_may_add_valid_same_session_consumption_without_deleting_original(self):
        self.setup();original=self.evidence
        def evidence():
            value=original();row=copy.deepcopy(value['evidence']['observations'][0])
            row['key_sha256']=hashlib.sha256(b'new same-session consumption').hexdigest()
            value['evidence']['observations'].append(row);value['evidence']['observation_count']+=1
            value['evidence']['observation_kind_counts']['consumption']+=1
            value['evidence']['ledger_sha256']=hashlib.sha256(b'current cumulative ledger').hexdigest()
            return value
        with patch.object(self,'evidence',new=evidence):self.observe()

    def test_selected_occurrence_or_original_consumption_loss_cannot_reuse_current_worker(self):
        self.setup();original=self.evidence
        for injury in ('occurrence','consumption'):
            def evidence():
                value=original()
                if injury=='occurrence':value['skill']['occurrence_sha256']='0'*64
                else:value['evidence']['observations'][0]['key_sha256']='0'*64
                return value
            with self.subTest(injury=injury),patch.object(self,'evidence',new=evidence),self.assertRaises(self.f.a.rc.RuntimeUnavailable):self.observe()

    def test_consumed_uncertainty_or_zero_remaining_never_releases_another_turn(self):
        self.setup();original=self.evidence
        for injury in ('uncertain','exhausted'):
            def evidence():
                value=original()
                if injury=='uncertain':value['uncertainty']['selected_turn_uncertain']=True
                else:value['continuation']['worker']['remaining_turns']=0
                return value
            with self.subTest(injury=injury),patch.object(self,'evidence',new=evidence),self.assertRaises(self.f.a.rc.RuntimeUnavailable):self.observe()

    def test_later_frame_budget_never_exceeds_last_committed_round(self):
        """Frame validation only; SQL receipt joins are exercised separately."""
        self.setup();rc=self.f.a.rc;original=rc.strict_json(self.prior.facts_json)
        for number in (2,3):
            facts=copy.deepcopy(original);facts['inputs']['round']=number
            value=self._evidence(facts);base=value['continuation']
            base['parent']['iteration']=number
            for sequence in range(2,number+1):
                message=copy.deepcopy(base['original']);message.update(sequence=sequence,
                    invocation_id='committed-round-'+str(sequence-1))
                base['messages'].append(message)
                facts['history'].append({'record':{'inputs':{'round':sequence-1},'native':{
                    'continuation':{'latest':copy.deepcopy(message),'worker':{'remaining_turns':8-sequence}}}}})
            base['latest']=copy.deepcopy(base['messages'][-1])
            base['usage'].update(invocations=number,incomplete_invocations=number)
            remaining=facts['history'][-1]['record']['native']['continuation']['worker']['remaining_turns']
            for current in (remaining,remaining-1):
                base['worker']['remaining_turns']=current
                self.module._validate_frame(value,self.prior.context,facts,False)
            for index in range(1,number):
                for field in ('message_owner_attempt_id','invocation_id','generation')+self.module.ordinary._MESSAGE[6:]:
                    changed=copy.deepcopy(value);row=changed['continuation']['messages'][index]
                    if field=='generation':row[field]+=1
                    elif field in ('message_owner_attempt_id','invocation_id'):row[field]='different-'+field
                    else:row[field]=('0'if row[field]!='0'*64 else'1')*64
                    changed['continuation']['latest']=copy.deepcopy(changed['continuation']['messages'][-1])
                    with self.subTest(round=number,message=index,field=field),self.assertRaises(rc.RuntimeUnavailable):
                        self.module._validate_frame(changed,self.prior.context,facts,False)
                for field in self.module.ordinary._MESSAGE:
                    changed=copy.deepcopy(value);changed['continuation']['messages'][index][field]=None
                    changed['continuation']['latest']=copy.deepcopy(changed['continuation']['messages'][-1])
                    with self.subTest(round=number,message=index,null_field=field),self.assertRaises(rc.RuntimeUnavailable):
                        self.module._validate_frame(changed,self.prior.context,facts,False)
            alias=copy.deepcopy(value)
            for row in alias['continuation']['messages'][1:]:row['selected_attempt_id']='new-physical-alias'
            alias['continuation']['latest']=copy.deepcopy(alias['continuation']['messages'][-1])
            self.module._validate_frame(alias,self.prior.context,facts,False)
            base['worker']['remaining_turns']=remaining+1
            with self.subTest(round=number),self.assertRaises(rc.RuntimeUnavailable):
                self.module._validate_frame(value,self.prior.context,facts,False)
            facts['history'][-1]['record']['native']['continuation']['worker']['remaining_turns']=0
            for current in (0,1):
                base['worker']['remaining_turns']=current
                with self.subTest(round=number,remaining=current),self.assertRaises(rc.RuntimeUnavailable):
                    self.module._validate_frame(value,self.prior.context,facts,False)

    def test_final_source_callback_cannot_lend_deleted_original_report_sql(self):
        self.setup();injured=[]
        def rpc(d,q,e):
            value=self.rpc(d,q,e)
            if q=={'operation':'get_current_run'}and not injured:
                self.f.a.ledger.db.execute('DELETE FROM report_rejections');injured.append(True)
            return value
        with self.assertRaises(self.f.a.rc.RuntimeUnavailable):self.observe(rpc)
        self.assertEqual(injured,[True]);self.assertEqual(self.f.a.rows('report_rejections'),[])
