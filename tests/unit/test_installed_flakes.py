"""Original scan/saved request capture, retained source and recovery wiring.

Option/selection/report field permutations are in test_installed_flake_rules.
"""
import copy
import json
import shutil
from pathlib import Path
from unittest.mock import patch

import test_installed_decisions as fixture
import test_installed_workflows as public_fixture
from cf_workflows import admission, ci_flakes, derived_package, installed_dispatch, installed_flakes, recovery


class Engine(fixture.Engine):
    def package_identity(self, *, root):
        return {**super().package_identity(root=root), 'skill': installed_flakes.ENTRY,
                'workflow': installed_flakes.WORKFLOW}

    def inspect_workflow_pure_v1(self, *, workflow):
        value=super().inspect_workflow_pure_v1(workflow=workflow)
        for item in value['boundaries']:
            item['coordinate']=installed_flakes.WORKFLOW+'/collect/prepare'
        value['identity']=admission.digest({key:item for key,item in value.items() if key!='identity'})
        return value

    def projection(self, workflow):
        value=super().projection(workflow)
        value['provenance']['skill']=installed_flakes.ENTRY
        return value


class FlakesFixture(fixture.DecisionsFixture):
    def setUp(self):
        super().setUp()
        self.select()

    def select(self,tag='source'):
        self.state,self.retained=self.base/('state-'+tag),self.base/('retained-'+tag)
        import os
        os.environ['XDG_STATE_HOME']=str(self.state)
        self.engine=Engine(self)
        self.engine.outputs={'complete':True,'result':{'status':'complete','authority':'none','waives':False,
            'covered':False,'gaps':['bounded scan fixture gap'],'tests':[]}}
        identity=self.engine.package_identity(root=self.install)
        self.context['skill']=self.context['scope']['skill']=installed_flakes.ENTRY
        self.context['scope']['original_digest']=identity['digest']
        self.context['request']['inputs']={'schema_version':1,'kind':'cf-workflows-admission',
            'request':self.request,'deployment':self.deployment,'configuration':None,'phase':'run'}

    def dispatch(self):
        original=installed_flakes.FlakesTransport.__init__
        def initialize(port,*args,**kwargs):
            kwargs['retained_root']=self.retained
            original(port,*args,**kwargs)
        with patch.object(installed_flakes.FlakesTransport,'__init__',initialize):
            return installed_dispatch.dispatch(self.context,self.engine)


class PublicFlakes(FlakesFixture):
    def test_original_scan_options_targets_and_distinct_outputs_are_retained(self):
        target={'workflow':'unit.yml','job':'go','test':'TestOriginal','signature':'actual signature'}
        self.context['request']['inputs']['entry_inputs']={'options':{'lookback_days':7,'max_runs':4,'max_issues':6},
                                                        'targets':[target]}
        result=self.dispatch()
        self.assertEqual(result['status'],'complete',result)
        self.assertNotIn('ready',result)
        self.assertNotIn('provisional',result)
        self.assertFalse(result['result']['covered'])
        inputs=self.engine.started[0]['intent']['inputs']
        self.assertEqual(set(inputs),{'request','options','targets','turns'})
        self.assertEqual(inputs['options'],{'lookback_days':7,'max_runs':4,'max_issues':6})
        self.assertEqual(inputs['targets'],[target])
        self.assertEqual(self.dispatch(),result)
        self.assertEqual(self.engine.calls['start'],1)
        self.engine.outputs['ready']=True
        self.assertEqual(self.dispatch()['status'],'rejected')
        self.assertEqual(self.engine.calls['start'],1)

    def test_repository_target_needs_no_fabricated_pr_identity(self):
        self.request.pop('pr')
        self.request['repository']='github.com/org/project'
        result=self.dispatch()
        self.assertEqual(result['status'],'complete',result)
        inputs=self.engine.started[0]['intent']['inputs']
        [path]=list(self.state.rglob(Path(inputs['request']).name))
        staged=json.loads(path.read_text())
        self.assertEqual(staged['repository'],'github.com/org/project')
        self.assertNotIn('pr',staged)
        self.assertNotIn('authorizations',staged)

    def test_saved_page_is_original_unverified_selection_without_scan_options(self):
        selection={'kind':'saved','context':{'workflow':'unit.yml','job':'go','test':'TestOriginal'},'offset':2,'limit':3}
        self.context['request']['inputs']['entry_inputs']={'selection':selection}
        self.engine.outputs={'complete':True,'result':{'status':'complete','saved':True,'verified':False,
            'authority':'none','waives':False,'observations':[]}}
        result=self.dispatch()
        self.assertEqual(result['status'],'complete',result)
        self.assertFalse(result['result']['verified'])
        inputs=self.engine.started[0]['intent']['inputs']
        self.assertEqual(inputs['options'],{})
        self.assertEqual(inputs['targets'],[])
        [path]=list(self.state.rglob(Path(inputs['request']).name))
        self.assertEqual(json.loads(path.read_text())['flakes'],selection)


    def test_lost_ack_backup_restore_reuses_original_before_mutable_scan_preflight(self):
        self.engine.raise_start=True
        self.assertTrue(self.default_dispatch()['uncertain'])
        original=copy.deepcopy(self.engine.started[0])
        backup=self.base/'backup'
        recovery.backup(self.state,backup,install=self.install)
        shutil.rmtree(self.state)
        recovery.restore(backup,self.state,install=self.install)
        self.engine.found=False
        with patch.object(ci_flakes,'installed_preflight',side_effect=AssertionError('new scan')):
            self.assertTrue(self.default_dispatch()['uncertain'])
        self.engine.found=True
        self.assertEqual(self.default_dispatch()['status'],'complete')
        self.assertEqual(self.engine.started,[original])
        self.assertEqual(self.engine.calls['configured'],1)


    def test_generated_codex_and_claude_envelopes_retain_original_scan(self):
        for host in ('codex','claude'):
            public_fixture.FeedbackRead.generated_host(self,host)
            self.select(host)
            result=self.dispatch()
            self.assertEqual(result['status'],'complete',result)
            self.assertEqual(self.dispatch(),result)
            self.assertEqual(self.engine.calls['start'],1)


    def test_changed_original_inputs_or_retained_scan_refuse_before_lookup(self):
        self.assertEqual(self.dispatch()['status'],'complete')
        [path]=list((self.retained/'workflows').glob('*.json'))
        original=derived_package.read(path)
        altered=copy.deepcopy(original)
        altered['workflow']['intent']['inputs']['options']['max_runs']=1001
        altered['binding']['workflow']=copy.deepcopy(altered['workflow'])
        derived_package.write(path,altered)
        before=self.engine.calls['lookup']
        self.assertIn(self.dispatch()['status'],('rejected','blocked'))
        self.assertEqual(self.engine.calls['lookup'],before)
        derived_package.write(path,original)
        self.context['request']['inputs']['entry_inputs']={'options':{'max_runs':2}}
        self.assertIn(self.dispatch()['status'],('rejected','blocked'))
        self.assertEqual(self.engine.calls['lookup'],before)
        self.assertEqual(self.engine.calls['start'],1)
