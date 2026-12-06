"""Finite local service and real helper publication/recovery, no engine or network."""
import copy
import importlib.util
import json
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.test_public_entry_reply_runtime import ReplyHelper
from tests.test_ci_grant_fixture import stub, FIXTURE, AGENT
from tests import public_entry_reply_fixture as historical
import action
from prfix.publication import PublicationError

ROOT = Path(__file__).parent / 'fixtures/public_entry_reply_full'
CONTRACT = json.loads((ROOT / 'contract.json').read_bytes())
with patch.dict(sys.modules, {'read_transport': stub}):
    spec = importlib.util.spec_from_file_location('full_reply_service', ROOT / 'fake_gh.py')
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
AUDIENCE = 'agent_' + '2' * 32


class FullReplyHelper(ReplyHelper):
    def setUp(self):
        super().setUp()
        self.mode = 'success'
        self.operation_attempt = 0
        self.service_state = self.base / 'publication-state.json'
        self.service_state.write_bytes(stub.canonical({'version':1,'posts':0,'reply':None}))
        self.service_state.chmod(0o600)

    def command(self, root, argv, data=None, **kwargs):
        if argv[0] != 'gh':
            return self.original_run(root, argv, data, **kwargs)
        self.assertEqual(Path(root), self.root)
        self.assertEqual(set(kwargs), {'env','export_deadline'} if argv[:2] == ['gh','api'] else {'env'})
        if argv[:2] == ['gh','api']: self.assertIs(kwargs['export_deadline'], True)
        self.calls.append((copy.deepcopy(argv),data))
        return service.execute(argv[1:], data or b'', descriptor=self.descriptor, manifests=FIXTURE,
            log=self.log, state=self.service_state, mode=self.mode, contract=CONTRACT,
            command_deadline_ns=str(time.monotonic_ns()+30_000_000_000))

    def op(self, operation, payload):
        if hasattr(self,'plan_ref'):payload={'plan':self.plan_ref,**payload}
        key='full-reply-'+str(self.operation_attempt);self.operation_attempt+=1
        request={'protocol':'action-v1','phase':'bindings','input':payload,
                 'context':{'operation_key':key,'execution_fingerprint':'pure-fixture-execution'}}
        self.phases.append((operation,'bindings'));action.handle(operation,request,self.root,self.provider)
        request['phase']='execute';self.phases.append((operation,'execute'))
        result=action.handle(operation,request,self.root,self.provider)['result']['output']
        self.executed.append(operation);return result

    def audience_result(self):
        with patch.dict(sys.modules,{'reply_held':self.endpoint}):
            spec=importlib.util.spec_from_file_location('full_reply_model',ROOT/'terminal_codex.py')
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        self.full_model=module
        return module.audience_report(self.root,self.audience)

    def finish_audience(self, held):
        report=self.audience_result()
        result=self.op('native_accept',{'publication':self.prepared['id'],'claim':held['claim'],'round':0,
            'results':{'initial':{'status':'succeeded','output':{'agent':AUDIENCE,'report':report,'status':'succeeded'}},
                       'retry':{'status':'skipped'},'checklist':{'status':'skipped'}}})
        self.assertTrue(result['complete'],result)
        final=self.op('task_status',{'publication':self.prepared['id'],'claim':held['claim']})
        self.assertTrue(final['complete']);self.assertEqual(final['agent'],AUDIENCE)
        return {'id':self.prepared['id'],'agent':AUDIENCE,'report':report}

    def assert_original_prefix(self):
        from tests.ci_grant_witness import closed_schedule
        actual=[(argv[1:],data) for argv,data in self.calls]
        frozen=json.loads((historical.ROOT/'expected-gh.json').read_bytes())
        expected=[(row['argv'],None if row['body'] is None else historical.canonical(row['body']))
                  for phase in frozen['phases'] for _ in range(phase['captures']) for row in frozen['capture']]
        self.assertEqual(len(expected),98)  # Historical dataset, never relabeled CURRENT.
        from tests.audience_current_witness import prefix
        expected,schedule=prefix()
        closed_schedule(actual,expected,schedule)
        self.assertEqual(len(actual),91)
        self.assertEqual(self.executed,historical.OPERATIONS)
        self.assertEqual(CONTRACT['historical_captures'],14)

    def assert_settled(self):
        state=json.loads(self.service_state.read_bytes())
        self.assertEqual(state,{'version':1,'posts':1,'reply':CONTRACT['reply']})
        writes=[row for row in self.calls if row[0][1:]==service.POST]
        self.assertEqual(writes,[(['gh',*service.POST],stub.canonical(CONTRACT['payload']))])
        self.assertEqual(tuple(self.ledger.db.execute('SELECT state FROM publication_intents').fetchone()),('applied',))
        self.assertEqual(self.ledger.db.execute('SELECT count(*) FROM publication_lock').fetchone()[0],0)
        settled=self.op('responses_settle',{})
        listed=self.op('publication_list',{'kind':'responses'});self.assertEqual(listed['items'],[])
        status=self.op('responses_status',{})
        self.assertFalse(self.plan_value['options']['permissions']['resolve_threads'])
        self.assertNotIn('resolve_thread',self.plan_value['authorizations'])
        self.assertTrue(status['settled'],status)
        self.assertTrue(self.op('coverage',{})['complete'])
        self.assertTrue(self.op('completion',{})['complete'])
        self.assertLessEqual(len(self.calls),256)
        frozen=json.loads((ROOT/'expected-gh-full.json').read_bytes())
        self.assertEqual(frozen['cases'][self.mode]['call_count'],233)  # Historical dataset.
        from tests.audience_current_witness import full
        expected=full(self.mode)
        from tests.ci_grant_witness import closed_schedule
        commands=[(row['argv'],None if row['body'] is None else stub.canonical(row['body']))
                  for row in expected['commands']]
        closed_schedule([(argv[1:],data) for argv,data in self.calls],commands,expected['schedule'])
        self.assertEqual(self.executed,expected['successful_operations'])
        self.assertEqual(len(self.calls),expected['call_count'])
        return {'settled':settled,'status':status}

    def test_original_reply_completes_with_independent_audience_and_one_exact_post(self):
        held=self.held();self.assert_original_prefix();inputs=self.finish_audience(held)
        result=self.op('publication_execute',inputs)
        self.op('publication_record',{'id':result['id'],'receipt':result['receipt']})
        self.op('publication_recover',{'id':result['id']})
        status=self.assert_settled()
        self.assertTrue(status['status']['settled'],status)
        self.assertEqual(status['status']['status'],'complete')

    def test_lost_ack_retains_original_and_recovers_read_only_after_permission_removed(self):
        held=self.held();self.assert_original_prefix();inputs=self.finish_audience(held)
        self.mode='lost-ack'
        with self.assertRaises(service.LostAcknowledgement):self.op('publication_execute',inputs)
        self.assertEqual(tuple(self.ledger.db.execute('SELECT state FROM publication_intents').fetchone()),('pending',))
        self.assertEqual(self.ledger.db.execute('SELECT count(*) FROM publication_lock').fetchone()[0],1)
        denied=copy.deepcopy(self.plan_value);denied['options']['permissions']['reply_to_feedback']=False
        denied['authorizations'].pop('reply')
        before=len(self.calls)
        result=action.dispatch('publication_recover',self.root,self.provider,self.ledger,denied,{'id':self.prepared['id']})
        self.assertEqual(result['id'],self.prepared['id'])
        self.assertFalse(any(row[0][1:]==service.POST for row in self.calls[before:]))
        self.op('publication_recover',{'id':self.prepared['id']})
        self.assert_settled()

    def denied(self, injury, reason):
        held=self.held();self.assert_original_prefix();inputs=self.finish_audience(held)
        denied=copy.deepcopy(self.plan_value);request=copy.deepcopy(inputs)
        if injury=='permission':denied['options']['permissions']['reply_to_feedback']=False
        elif injury=='grant':denied['authorizations'].pop('reply')
        elif injury=='producer':request['agent']=AGENT
        else:request['report']['audience']['fingerprint']='0'*64
        with self.assertRaisesRegex((PublicationError,ValueError),reason):
            action.dispatch('publication_execute',self.root,self.provider,self.ledger,denied,request)
        self.assertEqual(json.loads(self.service_state.read_bytes())['posts'],0)
        self.assertFalse(any(row[0][1:]==service.POST for row in self.calls))

    def test_disabled_permission_never_posts(self):
        self.denied('permission','configured permission no longer allows')

    def test_withdrawn_grant_never_posts(self):
        self.denied('grant','retained user authority was withdrawn')

    def test_producer_cannot_be_the_independent_audience(self):
        self.denied('producer','independent native agent')

    def test_changed_audience_fingerprint_never_posts(self):
        self.denied('fingerprint','verdict does not accept this exact')

    def test_independent_audience_protocol_emits_exact_source_backed_complete_report(self):
        self.held();report=self.audience_result();endpoint=self.full_model.Endpoint(self.root)
        endpoint.state='thread'
        endpoint.handle({'id':8,'method':'thread/start','params':{'cwd':str(self.root),'approvalPolicy':'never',
            'sandbox':'read-only','model':'configured-model',
            'baseInstructions':'\n\n'+historical.CONTRACT['role_instructions']['audience']}})
        frames=endpoint.handle({'id':9,'method':'turn/start','params':{'threadId':endpoint.thread,
            'input':[{'type':'text','text':self.endpoint.full_prompt(self.audience)}],
            'outputSchema':historical.CONTRACT['schema']}})
        self.assertEqual(len(frames),3);self.assertTrue(endpoint.complete)
        self.assertEqual(json.loads(frames[1]['params']['item']['text']),report)
        observed=json.loads((self.descriptor.parent/'reply-audience.jsonl').read_bytes())
        self.assertTrue(observed['report_emitted']);self.assertEqual(observed['report'],report)
        (self.root/'source.txt').write_text('changed source')
        with self.assertRaises(ValueError):self.full_model.audience_report(self.root,self.audience)

    def test_unlisted_mutation_retains_refused_command_and_no_effect(self):
        self.world('reply-held-v1')
        argv=['api','--hostname','github.com','--method','DELETE',service.POST[5]]
        with self.assertRaises(ValueError):
            service.execute(argv,b'',descriptor=self.descriptor,manifests=FIXTURE,log=self.log,
                state=self.service_state,contract=CONTRACT)
        [row]=self.rows();self.assertIs(row['accepted'],False)
        self.assertEqual(row['argv_sha256'],stub.sha(stub.canonical(argv)))
        self.assertEqual(json.loads(self.service_state.read_bytes()),{'version':1,'posts':0,'reply':None})

    def test_expired_original_deadline_linked_or_unowned_state_refuses_before_effect(self):
        self.world('reply-held-v1');before=self.service_state.read_bytes()
        def invoke(**kw):
            return service.execute(service.POST,stub.canonical(CONTRACT['payload']),descriptor=self.descriptor,
                manifests=FIXTURE,log=self.log,state=self.service_state,contract=CONTRACT,**kw)
        with self.assertRaisesRegex(ValueError,'expired or foreign'):
            invoke(command_deadline_ns=str(time.monotonic_ns()-1))
        self.assertEqual(self.service_state.read_bytes(),before)
        self.service_state.chmod(0o644)
        with self.assertRaises(ValueError):invoke()
        self.assertEqual(self.service_state.read_bytes(),before)
        self.service_state.chmod(0o600);original=self.base/'original-state.json';self.service_state.rename(original)
        self.service_state.symlink_to(original)
        with self.assertRaises(OSError):invoke()
        self.assertEqual(original.read_bytes(),before)
        self.assertEqual(self.rows(),[])


class FullReplyServiceContract(unittest.TestCase):
    def setUp(self):
        self.manifest=json.loads((FIXTURE/'reply-held-v1.json').read_bytes())
        self.empty={'version':1,'posts':0,'reply':None}

    def test_exact_original_one_obligation_and_98_call_dataset(self):
        self.assertEqual(CONTRACT['payload'],historical.CONTRACT['intent_fields']['payload'])
        self.assertEqual(CONTRACT['authorization'],historical.REQUEST['authorizations'])
        self.assertEqual(CONTRACT['obligation'],'comment:400')
        self.assertFalse(CONTRACT['resolve_threads'])
        self.assertEqual((CONTRACT['historical_read_calls'],CONTRACT['historical_captures']),(98,14))
        self.assertEqual(len(historical.expected_commands()),98)
        self.assertEqual(self.manifest['get'][service.COMMENTS[5]][0]['id'],400)

    def test_finite_post_unknown_mutations_changed_body_and_duplicate_dispatch_refuse(self):
        for argv,raw in ((service.POST,b'{}'),(service.POST+['other'],stub.canonical(CONTRACT['payload'])),
                (['api','--hostname','github.com','--method','DELETE',service.POST[5]],b''),
                (['api','--hostname','github.com','--method','POST','graphql','--include','--input','-'],
                 stub.canonical({'query':'mutation{resolveReviewThread}'}))):
            with self.subTest(argv=argv),self.assertRaises(ValueError):
                service.transition(argv,raw,self.manifest,self.empty,'success',CONTRACT)
        output,state,lost=service.transition(service.POST,stub.canonical(CONTRACT['payload']),self.manifest,
            self.empty,'success',CONTRACT)
        self.assertFalse(lost);self.assertIn(b'201 Created',output)
        with self.assertRaises(ValueError):service.transition(service.POST,stub.canonical(CONTRACT['payload']),
            self.manifest,state,'success',CONTRACT)
        observed,after,lost=service.transition(service.COMMENTS,b'',self.manifest,state,'lost-ack',CONTRACT)
        self.assertEqual([v['id'] for v in json.loads(observed)],[400,401])
        self.assertEqual(after,state);self.assertFalse(lost)

    def test_preparation_manifest_is_source_bound_and_runtime_unqualified(self):
        from hashlib import sha256
        prepared=json.loads((ROOT/'preparation.json').read_bytes())
        self.assertEqual(prepared['version'],1)
        self.assertIs(prepared['runtime_qualified'],False)
        self.assertEqual(prepared['hosts'],{'codex':'not_run','claude':'not_run'})
        self.assertEqual(prepared['image_status'],'not_built')
        self.assertEqual(prepared['original_limits'],{'work_seconds':45,'dispatch_seconds':30,'cleanup_seconds':15})
        self.assertEqual(prepared['selector'],'tests.test_public_entry_reply_full')
        root=Path(__file__).resolve().parents[1]
        for name,digest in prepared['source_files'].items():
            self.assertEqual(sha256((root/name).read_bytes()).hexdigest(),digest,name)
        catalog=json.loads((root/'tests/pieces.json').read_bytes())
        ids={row['id'] for row in prepared['catalog_pieces']}
        self.assertEqual([row for row in catalog['pieces'] if row['id'] in ids],prepared['catalog_pieces'])

    def test_image_recipe_is_fixed_offline_child_and_six_exact_content_paths(self):
        from scripts import public_reply_image as image
        from scripts import current_ci_image as current
        self.assertEqual(image.PARENT_ID,'sha256:9ef009008923fec826baa74bad5f04bc4e8e05219911fa915db4f81adb009564')
        self.assertEqual(image.PARENT_REF,'localhost/cf-ci-grant-current@sha256:afb25e33d4cf435c2d4e6479b935146af085bcc8858888e8c9baca2e7d6c70d7')
        self.assertEqual(image.source_files()['tests/fixtures/ci_grant/fake_gh.py'],current.source_files()['tests/fixtures/ci_grant/fake_gh.py'])
        paths=image.content_files(image.source_files())
        self.assertEqual(set(paths),{*image.TRANSPORTS,'/fixture/reply-full/read_transport.py','/fixture/reply-full/contract.json'})
        self.assertEqual(image.recipe().count('COPY --chmod=0555 fake_gh.py'),4)
        self.assertEqual(image.recipe().count('COPY --chmod=0444'),2)
        self.assertNotIn('RUN ',image.recipe())
