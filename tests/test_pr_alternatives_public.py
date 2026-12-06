"""Original PR presets: real Git/compiler/Walk/records; SCRIPTED engine ports.

No controller, native provider, container or GitHub conformance is qualified.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
from unittest.mock import patch

from test_dk_pr_fix_alternatives import Installed, ISSUE, current
from test_installed_workflows import Engine as OriginalEngine
from test_installed_plans import report
from cf_workflows import admission, derived_package, dk_pr_fix, installed_dispatch, installed_plans
from cf_workflows import installed_pr_alternatives as public, installed_recovery, installed_workflow_state, package, recovery, runtime_package
from prfix import alternatives, app
from prfix.core import Ledger, read_artifact, state_directory
from prfix.prepare import prepare


class Engine(OriginalEngine):
    def package_identity(self,*,root):
        files,_=derived_package._files(Path(root));raw=(Path(root)/'plugin.yaml').read_bytes()
        descriptor=json.loads(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
        [selected]=[row for row in descriptor['skills'] if row['name']==self.case.entry]
        return {'digest':admission.digest({name:[mode,hashlib.sha256(data).hexdigest()] for name,(mode,data) in files.items()}),
            'host_digest':'2'*64,'name':descriptor['name'],'version':descriptor['version'],
            'engine_version':descriptor['engine-version'],'skill':self.case.entry,'workflow':selected['workflow']}

    def inspect_workflow_pure_v1(self,*,workflow):
        self.calls['pure']+=1;scope=workflow['intent']['scope']
        value=report(original_package_digest=scope['original_digest'],derived_package_digest=workflow['intent']['derived_digest'],
            host_digest=scope['host_digest'],request_digest=scope['request_digest'],
            workspace_digest=hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            config_sha256=hashlib.sha256((self.case.root/'agents.yml').read_bytes()).hexdigest(),
            inputs_digest=installed_plans.inputs_digest(workflow['intent']['inputs']),
            boundaries=[{'coordinate':self.case.workflow+'/alternatives/prepare','kind':'container',
                'identity':'3'*64,'status':'pending_execution_admission'}],occurrences=[])
        value['identity']=admission.digest(value);return value

    def projection(self,workflow):
        value=super().projection(workflow)
        value['provenance']['skill']=self.case.entry
        return value

    def start_workflow(self,*,workflow):
        lost,self.raise_start=self.raise_start,False
        self.case.retained=self.case.state/'cf-workflows/installed-sessions'/installed_recovery.request_key(self.case.context['scope'])
        projection=super().start_workflow(workflow=workflow)
        namespace=dk_pr_fix.state_namespace(self.case.state,self.case.root,repository='github.com/owner/repo')
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}):
            inputs=workflow['intent']['inputs'];request=json.loads((namespace/inputs['request']).read_bytes())
            self.case.assertEqual(request['pr'],self.case.request['pr'])
            controls={key:copy.deepcopy(inputs[key]) for key in ('tasks','finalizers','reviewers','adapters','limits',
                'permissions','ci','merge_method','accounts','settings','resources','turns')}
            controls.update(mode='review',entry=self.case.entry)
            compiled=prepare(self.case.root,request,controls,'original-pr-execution',self.case.github,self.case.definitions)
            plan=read_artifact(self.case.root,compiled['plan']);self.case.plan_value=plan
            self.case.assertEqual(plan['pr']['url'],self.case.request['pr'])
            with Ledger(self.case.root,plan['logical_run'],plan['pr']['url']) as ledger:
                self.case.last=self.case.drive(plan,ledger,{'alignment':current('mismatch')})
                self.case.terminal=self.case.status(plan,ledger)
            self.outputs={'complete':True,'ready':False,'provisional':False}
            self.status='succeeded';self.ready=True
        if lost:raise RuntimeError('lost original start acknowledgement')
        return projection


class PRFixture(Installed):
    entry='dk-pr-alternatives'

    def setUp(self):
        super().setUp();self.base=self.root.parent;self.repo=self.root
        self.install=runtime_package.stage(self.base/'installed');self.state=self.base/'state'
        env=patch.dict(os.environ,{'XDG_STATE_HOME':str(self.state)});env.start();self.addCleanup(env.stop)
        (self.root/'agents.yml').write_text('agent-runtime: selected\n')
        (self.root/'.git/info').mkdir(exist_ok=True)
        (self.root/'.git/info/exclude').write_text('agents.yml\n')
        self.deployment={'controller':{'run-timeout':'2h'},
            'execution':{'mode':'container','image':'ghcr.io/fixture/helper@sha256:'+'a'*64},
            'agents':{'selected':{'provider':admission.CODEX_PROVIDER,'sandbox':'read-only'}}}
        self.request={'pr':'https://github.com/owner/repo/pull/7','instructions':'Compare the whole original PR branch.',
            'logical_run':'original_public_pr','authorizations':{}}
        self.engine=Engine(self);self.engine.outputs={'complete':True,'ready':False,'provisional':False}
        self.engine.status='running';self.engine.ready=False
        self.workflow=installed_workflow_state.PR_ALTERNATIVES[self.entry]
        identity=self.engine.package_identity(root=self.install)
        self.context={'version':1,'skill':self.entry,'scope':{'version':1,'skill':self.entry,
            'request_id':'original-pr','workspace':str(self.root),'original_root':str(self.install),
            'original_digest':identity['digest'],'host_digest':identity['host_digest'],'request_digest':'6'*64},
            'request':{'inputs':{'schema_version':1,'kind':'cf-workflows-admission','phase':'run',
                'request':self.request,'configuration':None,'deployment':self.deployment,'entry_inputs':{}}}}
        if self.entry=='dk-issue-alternatives':self.context['request']['inputs']['entry_inputs']['requirements']=ISSUE
        if self.entry=='dk-alternatives-review':self.context['request']['inputs']['entry_inputs']['route']='branch'
        self.retained=self.state/'cf-workflows/installed-sessions'/installed_recovery.request_key(self.context['scope'])

    def dispatch(self):return installed_dispatch.dispatch(self.context,self.engine)

    def observe_original(self):
        result=self.dispatch();self.assertEqual(result['status'],'complete',result)
        self.assertFalse(result['ready']);self.assertFalse(result['provisional'])
        self.assertTrue(self.terminal['complete'])
        self.assertEqual(self.engine.calls['start'],1)
        self.assertEqual(self.engine.started[0]['intent']['inputs']['tasks'],[self.plan_value['tasks'][0]['skill']])
        self.assertEqual(self.plan_value['tasks'][0]['alternatives']['entry'],self.entry)
        self.assertEqual(sum(self.sessions.values()),7 if self.entry=='dk-pr-review-alternatives' else 5)
        if self.entry=='dk-pr-review-alternatives':
            self.assertEqual(self.sessions['verification'],1)
            direct=self.plan_value['tasks'][0]['alternatives']['direct']
            self.assertEqual(direct['instruction'],self.request['instructions'])
            self.assertEqual(direct['origin'],'user')
        self.assertEqual(self.dispatch(),result)
        self.assertEqual(self.engine.calls['start'],1)
        installed_recovery.audit(self.retained)
        [journal] = (self.retained / 'workflows').glob('*.json')
        original_bytes = journal.read_bytes()
        original = json.loads(original_bytes)
        scope = self.context['scope']
        installed_workflow_state.validate(original, self.retained, scope)
        # Shared entry names must not let the PR path bypass its fixed preset
        # when repository-only ISSUE records use their own original contract.
        for injury in ('settings', 'writes', 'tasks'):
            damaged = copy.deepcopy(original)
            inputs = damaged['workflow']['intent']['inputs']
            if injury == 'settings':
                inputs['settings'] = {}
                message = 'original PR alternatives settings missing'
            elif injury == 'writes':
                inputs['permissions']['push'] = True
                message = 'fixed PR alternatives projection differs'
            else:
                inputs['tasks'] = []
                message = 'fixed PR alternatives projection differs'
            with self.subTest(retained_contract=injury), self.assertRaisesRegex(ValueError, message):
                installed_workflow_state.validate(damaged, self.retained, scope)
        self.assertEqual(journal.read_bytes(), original_bytes)
        return result


class BranchPR(PRFixture):
    def test_branch_public_original_walk_reentry_and_retained_recovery(self):
        first=self.observe_original();before=dict(self.sessions)
        backup=self.base/'backup';recovery.backup(self.state,backup,install=self.install);recovery.verify(backup)
        shutil.rmtree(self.state);restored=recovery.restore(backup,self.state,install=self.install)
        self.assertEqual(restored['blocked'],[]);self.assertEqual(self.dispatch(),first)
        self.assertEqual(dict(self.sessions),before);self.assertEqual(self.engine.calls['start'],1)

    def test_lost_ack_preserves_one_original_before_lookup(self):
        self.engine.raise_start=True
        first=self.dispatch();self.assertTrue(first['uncertain'])
        self.assertEqual(self.engine.calls['start'],1)
        self.assertEqual(self.dispatch()['status'],'complete')
        self.assertEqual(self.engine.calls['start'],1);self.assertEqual(sum(self.sessions.values()),5)

    def test_write_permissions_native_controls_and_custom_prompts_refuse_before_engine(self):
        for where,value in (('controls',{'model':'caller-model'}),('options',{'assessment_prompt':'Replacement prompt'})):
            self.context['request']['inputs']['entry_inputs']={where:value}
            self.assertEqual(self.dispatch()['status'],'rejected')
        self.context['request']['inputs']['entry_inputs']={}
        self.request['authorizations']={'post_findings':{'request_id':'write','source':'chat','instruction':'Publish'}}
        self.assertEqual(self.dispatch()['status'],'rejected')
        self.assertEqual(self.engine.calls['pure'],0);self.assertEqual(self.engine.calls['start'],0)


class ManualPR(PRFixture):
    entry='dk-pr-review-alternatives'
    def test_manual_public_original_direct_request_alignment_and_independent_verification(self):self.observe_original()


class CompatibilityPR(PRFixture):
    entry='dk-alternatives-review'
    def test_compatibility_branch_keeps_original_entry_and_delegate(self):
        self.observe_original()
        self.assertEqual(self.plan_value['tasks'][0]['alternatives']['delegate'],'dk-pr-alternatives')

    def test_compatibility_whole_problem_pr_keeps_its_requirements_and_entry(self):
        self.context['request']['inputs']['entry_inputs']={'route':'whole-problem','requirements':ISSUE}
        self.observe_original()
        self.assertEqual(self.plan_value['tasks'][0]['alternatives']['delegate'],'dk-issue-alternatives')


class WholeProblemPR(PRFixture):
    entry='dk-issue-alternatives'
    def test_whole_problem_optional_pr_is_real_and_original_requirements_are_retained(self):
        self.observe_original()
        self.assertEqual(self.plan_value['tasks'][0]['alternatives']['scope'],'whole-problem')
        self.assertEqual(self.plan_value['tasks'][0]['alternatives']['requirements'],ISSUE)
