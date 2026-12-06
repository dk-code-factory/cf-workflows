"""Fixed public publication entries with scripted ports and real retained state.

No native review, remote effect, manual approval or release qualification is
claimed. Original helper journal and authorization tests remain separate.
"""
import copy
import os
from pathlib import Path
import shutil
from unittest.mock import patch

import test_installed_decisions as decisions_fixture
import test_installed_workflows as public_fixture
from cf_workflows import admission, derived_package, dk_pr_publish, installed_dispatch, installed_publication, recovery


def grant(action):
    return {'request_id':'original-'+action,'instruction':'Explicitly '+action+' this original request.',
            'source':'fixture-user:'+action}


class Engine(decisions_fixture.Engine):
    def package_identity(self, *, root):
        value=super().package_identity(root=root)
        return {**value,'skill':self.case.entry,'workflow':installed_publication.ENTRIES[self.case.entry]}

    def inspect_workflow_pure_v1(self, *, workflow):
        value=super().inspect_workflow_pure_v1(workflow=workflow)
        for item in value['boundaries']:
            item['coordinate']=installed_publication.ENTRIES[self.case.entry]+'/original/prepare'
        value['identity']=admission.digest({key:item for key,item in value.items() if key!='identity'})
        return value

    def projection(self, workflow):
        value=super().projection(workflow)
        value['provenance']['skill']=self.case.entry
        return value


class PublicationFixture(decisions_fixture.DecisionsFixture):
    def setUp(self):
        super().setUp()
        self.original_request=copy.deepcopy(self.request)
        self.select('dk-pr-publish',{'edit_pr'})

    def select(self,entry,actions):
        self.entry=entry
        tag=getattr(self,'host_tag','source')+'-'+entry+'-'+','.join(sorted(actions))
        self.state,self.retained=self.base/('state-'+tag),self.base/('retained-'+tag)
        os.environ['XDG_STATE_HOME']=str(self.state)
        self.request={**copy.deepcopy(self.original_request),'authorizations':{action:grant(action) for action in actions}}
        self.engine=Engine(self)
        self.engine.outputs={'complete':True,'ready':True,'provisional':False,
                             'clean_review':None if entry=='dk-pr-publish' and 'merge' not in actions else True}
        identity=self.engine.package_identity(root=self.install)
        self.context['skill']=self.context['scope']['skill']=entry
        self.context['scope']['original_digest']=identity['digest']
        self.context['request']['inputs']={'schema_version':1,'kind':'cf-workflows-admission','request':self.request,
            'deployment':self.deployment,'configuration':None,'phase':'run',
            'invocation':{'permissions':{action:True for action in actions}}}

    def dispatch(self):
        original=installed_publication.PublicationTransport.__init__
        def initialize(port,*args,**kwargs):
            kwargs['retained_root']=self.retained
            original(port,*args,**kwargs)
        with patch.object(installed_publication.PublicationTransport,'__init__',initialize):
            return installed_dispatch.dispatch(self.context,self.engine)


class PublicPublication(PublicationFixture):
    def test_changes_preserve_original_exact_grants_and_nullable_clean_review(self):
        result=self.dispatch()
        self.assertEqual(result['status'],'complete',result)
        self.assertIsNone(result['clean_review'])
        [workflow]=self.engine.started
        inputs=workflow['intent']['inputs']
        self.assertEqual(installed_publication.check_inputs(self.entry,inputs),'changes')
        self.assertEqual(inputs['tasks'],dk_pr_publish.CHANGES['tasks'])
        self.assertNotIn('review_tasks',inputs)
        self.assertEqual([key for key,value in inputs['permissions'].items() if value],['edit_pr'])
        [request]=list(self.state.rglob(Path(inputs['request']).name))
        self.assertEqual(admission.load_json(request.read_bytes())['authorizations'],self.request['authorizations'])
        self.assertEqual(self.dispatch(),result)
        self.assertEqual(self.engine.calls['start'],1)

    def test_merge_uses_original_review_layout_and_only_separate_bridge_grant(self):
        self.select('dk-pr-publish',{'merge','approve_fork_ci'})
        self.context['request']['inputs']['entry_inputs']={'options':{'default_merge_method':'merge'}}
        result=self.dispatch()
        self.assertEqual(result['status'],'complete',result)
        inputs=self.engine.started[0]['intent']['inputs']
        self.assertEqual(installed_publication.check_inputs(self.entry,inputs),'merge')
        self.assertEqual(inputs['review_tasks'],dk_pr_publish.REVIEW['tasks'])
        self.assertEqual(inputs['review_reviewers'],dk_pr_publish.REVIEW['reviewers'])
        self.assertNotIn('tasks',inputs)
        self.assertEqual(inputs['merge_method'],'merge')
        self.assertEqual({key for key,value in inputs['permissions'].items() if value},{'merge','approve_fork_ci'})

    def test_ci_approval_keeps_complete_incoming_review_and_own_permission_only(self):
        self.select('dk-ci-approve',{'approve_fork_ci'})
        result=self.dispatch()
        self.assertEqual(result['status'],'complete',result)
        inputs=self.engine.started[0]['intent']['inputs']
        self.assertEqual(installed_publication.check_inputs(self.entry,inputs),'fork-ci')
        self.assertEqual(inputs['tasks'],dk_pr_publish.REVIEW['tasks'])
        self.assertEqual([key for key,value in inputs['permissions'].items() if value],['approve_fork_ci'])
        self.assertEqual(self.dispatch(),result)
        self.assertEqual(self.engine.calls['start'],1)

    def test_missing_mixed_foreign_authority_and_selection_overrides_refuse_before_start(self):
        for entry,actions in [('dk-pr-publish',set()),('dk-pr-publish',{'merge','edit_pr'}),
            ('dk-pr-publish',{'approve_fork_ci'}),('dk-ci-approve',{'merge'}),('dk-ci-approve',{'post_findings'})]:
            self.select(entry,actions)
            with self.subTest(entry=entry,actions=actions):
                self.assertEqual(self.dispatch()['status'],'rejected')
                self.assertEqual(self.engine.calls['start'],0)
        self.select('dk-pr-publish',{'edit_pr'})
        self.context['request']['inputs']['invocation']['options']={'tasks':['invented']}
        self.assertEqual(self.dispatch()['status'],'rejected')
        self.assertEqual(self.engine.calls['start'],0)
        self.context['request']['inputs']['invocation']={'permissions':{'edit_pr':False}}
        self.assertEqual(self.dispatch()['status'],'rejected')
        self.assertEqual(self.engine.calls['start'],0)

    def test_each_original_lost_ack_restore_is_lookup_only_before_mutable_preflight(self):
        for entry,actions in [('dk-pr-publish',{'edit_pr'}),('dk-pr-publish',{'merge'}),
                              ('dk-ci-approve',{'approve_fork_ci'})]:
            self.select(entry,actions)
            with self.subTest(entry=entry,actions=actions):
                self.engine.raise_start=True
                self.assertTrue(self.default_dispatch()['uncertain'])
                original=copy.deepcopy(self.engine.started[0])
                backup=self.base/('backup-'+entry+'-'+','.join(actions))
                recovery.backup(self.state,backup,install=self.install)
                shutil.rmtree(self.state)
                recovery.restore(backup,self.state,install=self.install)
                self.engine.found=False
                with patch.object(dk_pr_publish,'preflight',side_effect=AssertionError('fresh preflight before original')):
                    self.assertTrue(self.default_dispatch()['uncertain'])
                self.engine.found=True
                completed=self.default_dispatch()
                self.assertEqual(completed['status'],'complete',completed)
                self.assertEqual(self.engine.started,[original])
                self.assertEqual(self.engine.calls['configured'],1)

    def test_foreign_retained_preset_or_permission_refuses_before_original_lookup(self):
        self.assertEqual(self.dispatch()['status'],'complete')
        [path]=list((self.retained/'workflows').glob('*.json'))
        original=derived_package.read(path)
        for mutate in (lambda value:value['workflow']['intent']['inputs']['tasks'].append('review'),
                       lambda value:value['workflow']['intent']['inputs']['permissions'].update(merge=True)):
            changed=copy.deepcopy(original);mutate(changed)
            changed['binding']['workflow']=copy.deepcopy(changed['workflow'])
            derived_package.write(path,changed)
            before=self.engine.calls['lookup']
            self.assertIn(self.dispatch()['status'],('rejected','blocked'))
            self.assertEqual(self.engine.calls['lookup'],before)
        derived_package.write(path,original)

    def test_original_typed_outputs_and_generated_hosts_preserve_each_selected_entry(self):
        for host in ('codex','claude'):
            public_fixture.FeedbackRead.generated_host(self,host)
            self.host_tag=host
            for entry,actions in [('dk-pr-publish',{'edit_pr'}),('dk-pr-publish',{'merge'}),
                                  ('dk-ci-approve',{'approve_fork_ci'})]:
                self.select(entry,actions)
                with self.subTest(host=host,entry=entry,actions=actions):
                    self.engine=Engine(self)
                    self.engine.outputs={'complete':True,'ready':True,'provisional':False,
                        'clean_review':None if actions=={'edit_pr'} else True}
                    self.assertEqual(self.dispatch()['status'],'complete')
                    self.assertEqual(self.dispatch()['status'],'complete')
                    self.assertEqual(self.engine.calls['start'],1)

    def test_inconsistent_original_output_types_are_blocked(self):
        for number,(actions,output) in enumerate([
            ({'edit_pr'},{'complete':True,'ready':True,'provisional':False,'clean_review':False}),
            ({'merge'},{'complete':True,'ready':True,'provisional':False,'clean_review':None}),
            ({'edit_pr'},{'complete':True,'ready':True,'provisional':True,'clean_review':None}),
        ]):
            self.host_tag='invalid-'+str(number)
            self.select('dk-pr-publish',actions)
            self.engine.outputs=output
            with self.subTest(output=output):
                self.assertEqual(self.dispatch()['status'],'rejected')
                self.assertEqual(self.engine.calls['start'],1)
