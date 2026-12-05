"""Pure original helper barrier and closed MODEL protocol; runtime stays opt-in."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from cf_workflows import dk_pr_feedback
from tests import public_entry_reply_fixture as fixture
from tests import installed_feedback_fixture as original
from tests import public_entry_address_fixture as address
from tests.installed_feedback_component import FeedbackBoundary
from tests.public_entry_address_component import AddressCodexTerminal
from tests.public_entry_reply_component import ReplyCodexAudienceHeld
from tests.ci_grant_witness import identity
from tests.test_ci_grant_fixture import Fixture, AGENT, DEPLOYMENT, FakeTransport, entry_controls, stub
import action
from prfix import app
from prfix.core import Ledger, read_artifact
from prfix.publication import PublicationError


def endpoint_module(base):
    bridge=base / 'protocol';bridge.mkdir()
    for name,source in fixture.provider_files().items(): (bridge / name).write_bytes(source.read_bytes())
    def load(name,path):
        spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
    hold=load('hold_protocol',bridge / 'hold_protocol.py')
    with patch.dict(sys.modules,{'hold_protocol':hold}):
        read=load('read_terminal',bridge / 'read_terminal.py')
        with patch.dict(sys.modules,{'read_terminal':read}): return load('reply_endpoint',bridge / 'hold_codex.py')


class ReplyHelper(Fixture):
    """No engine tables: only real helper APIs write genuine application stores."""
    def setup_reply(self):
        self.world('reply-held-v1');self.endpoint=endpoint_module(self.base);self.executed=[];self.phases=[]
        admitted=dk_pr_feedback.preflight(fixture.ENTRY,request=copy.deepcopy(fixture.REQUEST),deployment=DEPLOYMENT,
            repository=self.root,transport=FakeTransport(),home=self.base / 'home',
            invocation={'permissions':{'reply':True}},options={'resolve_answered_threads':False})
        self.assertEqual(admitted['preflight'],'admitted',admitted.get('error'))
        document=admitted['state']['request_document'];raw=fixture.canonical(document)
        request='requests/'+fixture.digest(raw)+'.json';path=Path(self.state_dir) / request
        path.parent.mkdir(exist_ok=True);path.write_bytes(raw)
        controls=entry_controls(fixture.ENTRY,admitted['inputs'])
        snapshot=self.op('snapshot_request',{'request':request})
        prepared=self.op('prepare',{'snapshot':snapshot['snapshot'],'controls':controls})
        self.plan_ref=prepared['plan'];self.plan_value=read_artifact(self.root,self.plan_ref)
        self.ledger=Ledger(self.root,self.plan_value['logical_run'],self.plan_value['pr']['url']);self.addCleanup(self.ledger.close)
        self.op('alignment_gate',{})
        [task]=self.plan_value['tasks'];self.responder=self.op('claim',{'task':task['id']})
        self.assignment=read_artifact(self.root,app._claim(self.ledger,self.responder['claim'])['assignment'])
        return self.assignment

    def op(self,operation,payload):
        if hasattr(self,'plan_ref'): payload={'plan':self.plan_ref,**payload}
        key='reply-'+str(len(self.executed))
        request={'protocol':'action-v1','phase':'bindings','input':payload,
                 'context':{'operation_key':key,'execution_fingerprint':'pure-fixture-execution'}}
        self.phases.append((operation,'bindings'));action.handle(operation,request,self.root,self.provider)
        request['phase']='execute';self.phases.append((operation,'execute'))
        result=action.handle(operation,request,self.root,self.provider)['result']['output'];self.executed.append(operation)
        return result

    def accept_responder(self):
        report=self.endpoint.report(self.root)
        result=self.op('native_accept',{'claim':self.responder['claim'],'round':0,'results':{
            'initial':{'status':'succeeded','output':{'agent':AGENT,'report':report,'status':'succeeded'}},
            'retry':{'status':'skipped'},'checklist':{'status':'skipped'}}})
        self.assertTrue(result['complete']);self.assertTrue(self.op('task_status',{'claim':self.responder['claim']})['complete'])
        self.listed=self.op('publication_list',{'kind':'responses'});self.assertEqual(len(self.listed['items']),1)
        return self.listed['items'][0]

    def held(self):
        self.setup_reply();proposal=self.accept_responder()
        self.prepared=self.op('publication_prepare',{'proposal':proposal});self.assertTrue(self.prepared['invoke'])
        held=self.op('claim',{'publication':self.prepared['id'],'task':'publication_audience'})
        self.audience=read_artifact(self.root,app._claim(self.ledger,held['claim'])['assignment'])
        self.assertTrue(held['invoke']);return held


class ReplyRuntimeProtocol(ReplyHelper):
    def setUp(self):
        super().setUp();self.held()

    def frame(self,a):
        return {'id':9,'method':'turn/start','params':{'threadId':'fixture-thread',
            'input':[{'type':'text','text':self.endpoint.full_prompt(a)}],'outputSchema':fixture.CONTRACT['schema']}}

    def test_both_genuine_assignments_exact_prompt_and_audience_never_reports(self):
        for a,emitted in ((self.assignment,True),(self.audience,False)):
            self.assertEqual(self.endpoint.validate(self.endpoint.full_prompt(a),fixture.CONTRACT['schema']),a)
            endpoint=self.endpoint.Endpoint(self.root);endpoint.state='turn';endpoint.fixed_role=self.endpoint.role(a)
            frame=self.frame(a);frame['params']['threadId']=endpoint.thread
            frames=endpoint.handle(frame)
            self.assertEqual(len(frames),3 if emitted else 1)
            self.assertEqual(endpoint.complete,emitted)
            name='reply-responder.jsonl' if emitted else 'reply-audience.jsonl'
            observed=json.loads((self.descriptor.parent / name).read_bytes())
            self.assertEqual(observed['report_emitted'],emitted)
            if not emitted: self.assertIsNone(observed['report']);self.assertEqual(endpoint.state,'held')

    def test_original_thread_role_controls_refuse_wrong_scope_before_turn(self):
        for role in ('leaf','audience'):
            endpoint=self.endpoint.Endpoint(self.root);endpoint.state='thread'
            params={'cwd':str(self.root),'approvalPolicy':'never','sandbox':'read-only',
                    'model':'configured-model','baseInstructions':'\n\n'+fixture.CONTRACT['role_instructions'][role]}
            for key,value in (('sandbox','danger-full-access'),('approvalPolicy','always'),
                              ('cwd',str(self.base)),('baseInstructions','arbitrary role')):
                with self.subTest(role=role,injury=key),self.assertRaises(ValueError):
                    endpoint.handle({'id':8,'method':'thread/start','params':{**params,key:value}})
            frames=endpoint.handle({'id':8,'method':'thread/start','params':params})
            self.assertEqual(endpoint.fixed_role,role);self.assertEqual(endpoint.state,'turn')
            self.assertEqual(frames,[{'id':8,'result':{'thread':{'id':endpoint.thread}}}])

    def test_wrong_role_definition_claim_grant_source_checklist_and_intent_refuse(self):
        changes=[('claim',lambda a:a.update(claim='claim_bad')),('instructions',lambda a:a.update(instructions='other')),
            ('grant',lambda a:a.update(authorization={})),('invocation',lambda a:a.update(invocation=True)),
            ('definition',lambda a:a['task'].update(definition_digest='0'*64)),
            ('checklist',lambda a:a['task'].update(checklist=[])),('writes',lambda a:a['task'].update(writes=True)),
            ('head',lambda a:a['snapshot'].update(head='0'*40)),
            ('extra',lambda a:a.update(arbitrary='untrusted')),('missing',lambda a:a.pop('instructions')),
            ('implementation',lambda a:a['task'].update(implementation='0'*64))]
        for original_assignment in (self.assignment,self.audience):
            for name,change in changes:
                a=copy.deepcopy(original_assignment);change(a)
                with self.subTest(role=self.endpoint.role(original_assignment),injury=name),self.assertRaises((ValueError,KeyError,TypeError)):
                    self.endpoint.validate(self.endpoint.full_prompt(a),fixture.CONTRACT['schema'])
        for injury in ('source','draft','publication','fingerprint'):
            a=copy.deepcopy(self.audience)
            if injury=='source': a['payload']['intent']['source']['version']='0'*64
            elif injury=='draft': a['payload']['intent']['payload']['body']='unaccepted draft'
            elif injury=='publication': a['task']['publication']['id']='other'
            else: a['payload']['fingerprint']='0'*64
            with self.subTest(injury=injury),self.assertRaises(ValueError):
                self.endpoint.validate(self.endpoint.full_prompt(a),fixture.CONTRACT['schema'])
        a=copy.deepcopy(self.assignment);a['feedback']['sources'][0]['url']='https://elsewhere.invalid'
        with self.assertRaises(ValueError):self.endpoint.validate(self.endpoint.full_prompt(a),fixture.CONTRACT['schema'])

    def test_schema_prose_duplicate_nonfinite_and_source_bytes_refuse(self):
        prompt=self.endpoint.full_prompt(self.assignment)
        for value in (prompt.replace('Structured output contract:','Other contract:'),prompt+ ' trailing'):
            with self.assertRaises(ValueError):self.endpoint.validate(value,fixture.CONTRACT['schema'])
        with self.assertRaises(ValueError):self.endpoint.validate(prompt,{})
        for raw in (b'{"x":1,"x":2}',b'{"x":NaN}',b'{'):
            with self.assertRaises(ValueError):self.endpoint.decode(raw)
        from tests.public_entry_read_component import verify_native_input
        turn={'assignment':self.assignment,'prompt':prompt,'schema':fixture.CONTRACT['schema']}
        inputs={'turns':8,'input':self.assignment,'prompt':prompt.rsplit('\n\nTask input (JSON):\n',1)[0],
                'output':{'format':'json','schema':fixture.CONTRACT['schema'],'repair_attempts':0}}
        verify_native_input(self,inputs,turn)
        for key,value in (('turns',7),('output',{'format':'json','schema':fixture.CONTRACT['schema'],'repair_attempts':1}),('output',{'format':'json','schema':{}}),('prompt','other')):
            with self.subTest(native_control=key),self.assertRaises(AssertionError):verify_native_input(self,{**inputs,key:value},turn)
        (self.root / 'source.txt').write_text('changed')
        with self.assertRaises(ValueError):self.endpoint.report(self.root)


class ReplyRuntimeHelperBarrier(ReplyHelper):
    def test_exact_nine_original_operations_literal_transcript_and_genuine_held_state(self):
        held=self.held();self.assertEqual(self.executed,fixture.OPERATIONS)
        frozen=json.loads((fixture.ROOT / 'expected-gh.json').read_bytes())
        expected=[(row['argv'],None if row['body'] is None else fixture.canonical(row['body']))
                  for phase in frozen['phases'] for _ in range(phase['captures']) for row in frozen['capture']]
        self.assertEqual([(argv[1:],body) for argv,body in self.calls],expected)
        self.assertTrue(all(row['accepted'] for row in self.rows()))
        self.assertEqual(len(self.rows()),len(expected));self.assertLessEqual(len(expected),256)
        self.assertEqual(len(self.phases),18)
        claims=[dict(r) for r in self.ledger.db.execute('SELECT * FROM claims')]
        self.assertEqual(len(claims),2);by_id={r['id']:r for r in claims}
        self.assertEqual((by_id[held['claim']]['state'],by_id[held['claim']]['agent']),('claimed',''))
        self.assertEqual(by_id[self.responder['claim']]['agent'],AGENT)  # Pure scaffolding, never runtime evidence.
        self.assertNotEqual(held['claim'],self.responder['claim'])
        self.assertEqual(self.audience['payload'],{'intent':self.prepared['intent'],'fingerprint':self.prepared['fingerprint']})
        for table,count in [('accepted_reports',1),('submissions',1),('publication_intents',1),('publication_effects',0),('publication_lock',0)]:
            self.assertEqual(self.ledger.db.execute('SELECT count(*) FROM '+table).fetchone()[0],count,table)
        self.assertEqual(tuple(self.ledger.db.execute('SELECT state,receipt FROM publication_intents').fetchone()),('prepared',''))
        self.assertFalse(self.plan_value['options']['permissions']['resolve_threads'])
        self.assertNotIn('resolve_thread',self.plan_value['authorizations'])
        print('PURE_REPLY_BARRIER '+json.dumps({'scaffolding_agent':AGENT,'execute_operations':self.executed,
            'phases':self.phases,'command_count':len(self.calls),'transcript_sha256':fixture.digest((fixture.ROOT/'expected-gh.json').read_bytes()),
            'plan':self.plan_ref,'claims':claims,'intent':self.prepared,
            'responder_assignment':self.assignment,'audience_assignment':self.audience},sort_keys=True))

    def test_missing_grant_disabled_permission_and_unaccepted_draft_cannot_prepare(self):
        self.setup_reply();proposal=self.accept_responder()
        for injury in ('grant','permission','draft','source','workspace'):
            plan=copy.deepcopy(self.plan_value);changed=copy.deepcopy(proposal)
            if injury=='grant':del plan['authorizations']['reply']
            elif injury=='permission':plan['options']['permissions']['reply_to_feedback']=False
            elif injury=='draft':changed['payload']['body']='unaccepted draft'
            elif injury=='source':changed['source']['version']='0'*64
            else:(self.root/'source.txt').write_text('changed source')
            with self.subTest(injury=injury),self.assertRaises((PublicationError,ValueError)):
                action.dispatch('publication_prepare',self.root,self.provider,self.ledger,plan,{'proposal':changed})
            self.assertEqual(self.ledger.db.execute('SELECT count(*) FROM publication_intents').fetchone()[0],0)

    def test_foreign_publication_or_task_cannot_claim_the_prepared_audience(self):
        self.held()
        for inputs in ({'publication':'foreign','task':'publication_audience'},
                       {'publication':self.prepared['id'],'task':'other-audience'}):
            with self.subTest(inputs=inputs),self.assertRaises((PublicationError,ValueError)):
                action.dispatch('claim',self.root,self.provider,self.ledger,self.plan_value,inputs)
        self.assertEqual(self.ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0],2)
        self.assertEqual(self.ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0],1)

    def test_finite_image_hook_checks_authentic_content_and_refuses_changed_evidence(self):
        from tests import ci_grant_image_prerequisite as prerequisite
        directory=self.base/'reply-content-evidence';directory.mkdir(mode=0o700)
        for name in prerequisite.EVIDENCE:
            target=directory/name
            target.write_bytes((Path(__file__).parent/'fixtures/ci_grant_image_prerequisite'/name).read_bytes())
            target.chmod(0o600)
        c=ReplyCodexAudienceHeld.__new__(ReplyCodexAudienceHeld);c.case=self;c.receipt={}
        receipt=directory/'phase-B-receipt.json'
        with patch.dict(os.environ,{'CF_F03F_IMAGE_RECEIPT':str(receipt)}):
            facts,context=c.image_prerequisite()
            self.assertEqual((facts['image_id'],facts['reference']),(fixture.IMAGE_ID,fixture.IMAGE))
            self.assertEqual(c.image,fixture.IMAGE);self.assertIs(c.receipt['image_prerequisite'],facts)
            self.assertEqual(context,{'commits':prerequisite.COMMITS})
            self.assertEqual(facts['provenance']['files'],{name:{'sha256':digest,'bytes':(directory/name).stat().st_size}
                for name,digest in prerequisite.EVIDENCE.items()})
            self.assertEqual(facts['qualification'],'seven-files-content-only')
            self.assertIs(facts['application_runtime_qualified'],False)
            self.assertNotIn('passed',facts);self.assertNotIn('context',facts)
            self.assertEqual(fixture.IMAGE_RECEIPT_COMPATIBILITY['documents'],prerequisite.EVIDENCE)
            self.assertEqual(fixture.IMAGE_RECEIPT_COMPATIBILITY['source_equivalence'],prerequisite.SOURCE_FILES)
            raw=receipt.read_bytes()
            for injury in ('hash','mode','symlink'):
                with self.subTest(injury=injury):
                    if injury=='hash':receipt.write_bytes(raw+b' ')
                    elif injury=='mode':receipt.chmod(0o644)
                    else:
                        receipt.unlink()
                        receipt.symlink_to(Path(__file__).parent/'fixtures/ci_grant_image_prerequisite'/receipt.name)
                    with self.assertRaises((ValueError,OSError)):c.image_prerequisite()
                    receipt.unlink();receipt.write_bytes(raw);receipt.chmod(0o600)
        with patch.dict(os.environ,{'CF_F03F_IMAGE_RECEIPT':str(directory/'other.json')}):
            with self.assertRaisesRegex(ValueError,'original P1 phase-B'):c.image_prerequisite()
        self.assertIsNone(fixture.RUNTIME_BINDING)
        with patch.object(FeedbackBoundary,'prepare',side_effect=AssertionError('unqualified runtime must not prepare')):
            with self.assertRaisesRegex(ValueError,'current-pin'):c.prepare()

    def test_default_address_reply_literal_routing_and_unbound_runtime_refusal(self):
        self.assertIs(FeedbackBoundary.public_fixture(None),original)
        self.assertIs(AddressCodexTerminal.public_fixture(None),address)
        self.assertIs(ReplyCodexAudienceHeld.public_fixture(None),fixture)
        from cf_workflows import admission, installed_admission, installed_workflows
        from unittest.mock import Mock
        for cls,module in ((FeedbackBoundary,original),(AddressCodexTerminal,address),(ReplyCodexAudienceHeld,fixture)):
            c=cls.__new__(cls);c.case=self;c.base=self.base;c.workspace=self.root;c.installed=self.base/'installed'
            c.request_id='routing-only';c.request_path=self.base/'routing-request.json'
            c.request_path.write_bytes(module.canonical(module.public_request()))
            c.receipt={};c.command=Mock(return_value={'status':'waiting'})
            c.capture_materials=Mock();c.capture_provider_witness=Mock()
            # Real inherited public dispatcher selects the literal module's entry.
            FeedbackBoundary.dispatch_public(c,'pure-routing')
            self.assertEqual(c.command.call_args.args[-1],module.ENTRY)
            c.capture_materials.assert_called_once_with('pure-routing')
            # The real installed envelope validator rejects extra root fields,
            # then reaches its declared procedure port for each fixed entry.
            inputs=module.public_request()['inputs']
            context={'skill':module.ENTRY,'scope':{'skill':module.ENTRY,'workspace':str(self.root),
                'original_root':str(c.installed)},'request':{'inputs':inputs}}
            with patch.object(installed_workflows,'dispatch',return_value={'route':module.WORKFLOW}) as port:
                self.assertEqual(installed_admission.dispatch(context,None),{'route':module.WORKFLOW})
                port.assert_called_once()
            self.assertEqual(admission.digest(json.loads(c.request_path.read_bytes())['inputs']),admission.digest(inputs))
        self.assertEqual(fixture.public_request()['inputs']['request'],fixture.REQUEST)
        self.assertEqual(fixture.public_request()['inputs']['deployment']['execution']['image'],fixture.IMAGE)
        self.assertIsNone(fixture.RUNTIME_BINDING)
        self.assertIs(fixture.IMAGE_RECEIPT_COMPATIBILITY['application_runtime_qualified'],False)
        self.assertEqual(fixture.IMAGE_RECEIPT_COMPATIBILITY['compatibility_source'],
            'fc570255e88e365d9c41660be0a57bf0386f3524')
        with self.assertRaisesRegex(ValueError,'current-pin'):
            ReplyCodexAudienceHeld.prepare(ReplyCodexAudienceHeld.__new__(ReplyCodexAudienceHeld))
        fixture.check_contract()

    def poststop_component(self):
        self.held()
        c=ReplyCodexAudienceHeld.__new__(ReplyCodexAudienceHeld)
        c.base=self.base;c.workspace=self.root;c.evidence=self.base/'poststop-evidence';c.evidence.mkdir(mode=0o700)
        c.base_identity=identity(c.base.lstat());c.evidence_identity=identity(c.evidence.lstat())
        c.receipt={};c.preserve_reason=None;c.eligible=True;c.deadline=time.monotonic()+2;c.cleanup_end=None
        c.reply_barrier_provider={}
        for a in (self.assignment,self.audience):
            endpoint=self.endpoint.Endpoint(self.root);endpoint.state='turn';endpoint.fixed_role=self.endpoint.role(a)
            endpoint.handle({'id':9,'method':'turn/start','params':{'threadId':endpoint.thread,
                'input':[{'type':'text','text':self.endpoint.full_prompt(a)}],'outputSchema':fixture.CONTRACT['schema']}})
        for name in ('reply-responder.jsonl','reply-audience.jsonl'):
            c.reply_barrier_provider[name]=json.loads((self.descriptor.parent/name).read_bytes())
        return c

    def test_poststop_malformed_or_changed_witness_denies_disposal_and_retains_raw(self):
        from tests.ci_grant_witness import WitnessBoundary
        c=self.poststop_component()
        originals={n:(self.descriptor.parent/n).read_bytes() for n in c.reply_barrier_provider}
        for name in originals:
            for injury in ('partial','changed-turn','changed-claim','emitted-audience'):
                for n,raw in originals.items():(self.descriptor.parent/n).write_bytes(raw)
                c.preserve_reason=None;c.eligible=True
                changed=json.loads(originals[name])
                if injury=='partial':raw=b'{partial'
                else:
                    if injury=='changed-turn':changed['turn']='other-complete-turn'
                    elif injury=='changed-claim':changed['assignment']['claim']='claim_'+'0'*64
                    else:changed['report_emitted']=not changed['report_emitted']
                    raw=json.dumps(changed,sort_keys=True).encode()+b'\n'
                (self.descriptor.parent/name).write_bytes(raw)
                with self.subTest(name=name,injury=injury),patch.object(WitnessBoundary,'capture_stable',return_value={'pure':'stopped-parent'}):
                    self.assertEqual(c.capture_stable('controlled-poststop'),{'pure':'stopped-parent'})
                    self.assertIsNotNone(c.preserve_reason,'invalid post-stop MODEL witness must deny whole-base disposal')
                    self.assertFalse(c.eligible)
                    records=c.receipt['reply_provider_witnesses'][-2:]
                    saved=next(r for r in records if r['name']==name)
                    self.assertEqual(Path(saved['path']).read_bytes(),raw,'diagnostic bytes precede validation/refusal')

    def test_poststop_unchanged_witness_allows_parent_and_primary_failure_stays_primary(self):
        from tests.ci_grant_witness import WitnessBoundary
        c=self.poststop_component();deadline=c.deadline
        with patch.object(WitnessBoundary,'capture_stable',return_value={'pure':'stopped-parent'}):
            self.assertEqual(c.capture_stable('unchanged'),{'pure':'stopped-parent'})
        self.assertIsNone(c.preserve_reason);self.assertEqual(c.deadline,deadline)
        (self.descriptor.parent/'reply-audience.jsonl').write_bytes(b'{partial')
        with patch.object(WitnessBoundary,'capture_stable',side_effect=RuntimeError('original parent failure')):
            with self.assertRaisesRegex(RuntimeError,'original parent failure'):c.capture_stable('primary')
        self.assertIsNotNone(c.preserve_reason)
        self.assertEqual(Path(c.receipt['reply_provider_witnesses'][-1]['path']).read_bytes(),b'{partial')

    def test_poststop_missing_barrier_expired_budget_and_detached_copy_refuse(self):
        from tests.ci_grant_witness import WitnessBoundary
        c=self.poststop_component()
        accepted=c.reply_barrier_provider
        del c.reply_barrier_provider
        with patch.object(WitnessBoundary,'capture_stable',return_value={}):c.capture_stable('no-barrier')
        self.assertIsNotNone(c.preserve_reason);self.assertFalse(c.eligible)
        c.reply_barrier_provider=accepted;c.preserve_reason=None;c.eligible=True
        c.deadline=time.monotonic()-1
        with patch.object(WitnessBoundary,'capture_stable',return_value={}),patch.object(c,'read') as reader:
            c.capture_stable('expired');reader.assert_not_called()
        self.assertIsNotNone(c.preserve_reason);self.assertFalse(c.eligible)
        c.deadline=time.monotonic()+2;c.preserve_reason=None;c.eligible=True
        validate=c.provider_turns;moved=c.evidence.with_name('detached-evidence')
        def detached(records):
            c.evidence.rename(moved);c.evidence.mkdir(mode=0o700)
            return validate(records)
        try:
            with patch.object(WitnessBoundary,'capture_stable',return_value={}),patch.object(c,'provider_turns',side_effect=detached):
                c.capture_stable('detached')
            self.assertIsNotNone(c.preserve_reason);self.assertFalse(c.eligible)
            self.assertEqual(len(list(moved.glob('reply-provider-*.raw'))),4)
        finally:
            c.evidence.rmdir();moved.rename(c.evidence)

    def test_partial_raw_capture_is_retained_symlink_refuses_and_primary_failure_survives(self):
        component=ReplyCodexAudienceHeld.__new__(ReplyCodexAudienceHeld)
        component.base=self.base;component.workspace=self.root;component.evidence=self.base / 'evidence';component.evidence.mkdir(mode=0o700)
        component.cleanup_end=None;component.deadline=time.monotonic()+2;component.preserve_reason=None
        component.base_identity=identity(self.base.lstat());component.evidence_identity=identity(component.evidence.lstat());component.receipt={}
        path=self.descriptor.parent / 'reply-responder.jsonl';path.write_bytes(b'{partial');path.chmod(0o600)
        captured=component.capture_provider_witness('partial')[0]
        self.assertEqual(Path(captured['path']).read_bytes(),b'{partial')
        with self.assertRaises(ValueError):json.loads(Path(captured['path']).read_bytes())
        path.unlink();path.symlink_to(self.root / 'source.txt')
        self.assertEqual(component.capture_provider_witness('symlink')[0]['status'],'error')
        with patch.object(FeedbackBoundary,'dispatch_public',side_effect=RuntimeError('primary original failure')):
            with self.assertRaisesRegex(RuntimeError,'primary original failure'):component.dispatch_public('failure')


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES')=='1',
                     'separate exact runtime proposal and compatibility bindings required')
class InstalledPublicReplyRuntime(unittest.TestCase):
    def test_codex_granted_reply_independent_audience_held_and_lookup(self):
        component=ReplyCodexAudienceHeld(self)
        try:component.prepare();component.execute()
        except BaseException:component.work_failed=True;component.deny('reply-work-failed');raise
