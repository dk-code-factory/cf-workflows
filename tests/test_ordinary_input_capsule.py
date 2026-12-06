"""Pure original input/source/owner fences; RPC observations are scripted here."""
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch

from cf_workflows import admission, derived_package, dk_pr_fix, ordinary_inputs
import test_native_control_projection as projection_fixture
import test_controlled_runtime as control_fixture
import test_retained_source as retained_fixture
from test_dk_pr_fix import PreflightFixture, git
from test_runtime_component_controls import current


class OrdinaryInputCapsule(PreflightFixture):
    record=projection_fixture.ProjectionSource.record
    helpers=projection_fixture.ProjectionSource.helpers

    def setUp(self):
        super().setUp()
        self.prepared=self.record([{'reasoning_effort':'high'},
            {'model':'gpt-5.4-mini','reasoning_effort':'low'},None])
        original=current()['provenance']
        self.scope={'version':1,'skill':'dk-pr-fix','request_id':original['request_id'],
            'request_digest':original['request_digest'],'original_digest':original['source_digest'],
            'host_digest':original['host_digest'],'workspace':str(self.repo),'original_root':str(self.clean)}
        self.staged=ordinary_inputs.stage(self.prepared,self.clean,self.home,original_scope=self.scope)
        self.source=Path(self.staged['root'])
        _,_,controls,_=self.helpers(self.source)
        self.module=importlib.import_module(controls.__package__+'.ordinary_inputs')
        self.rc=self.module.rc
        self.actions=self.base/'ordinary-actions';self.actions.mkdir()
        for name in ('helpers','agents','native.yml'):
            source=self.source/'workflows'/name
            if source.is_dir():shutil.copytree(source,self.actions/name)
            else:shutil.copyfile(source,self.actions/name)
        for path in self.actions.rglob('*'):
            if path.is_file():path.chmod(0o555 if path.stat().st_mode&0o111 else 0o444)
        self.base_files,self.capsule=self.module.validate_package(self.source)
        _,self.proof,_=retained_fixture.RetainedReader.proof(self)
        self.proof['current_run']['provenance'].update(self.capsule['provenance'])
        self.request=copy.deepcopy(self.capsule['request']);self.controls=copy.deepcopy(self.capsule['controls'])

    def port(self,**kwargs):
        return control_fixture.ControlledReader.port(self,operation=kwargs.pop('operation','prepare'),**kwargs)

    def checked(self,*,request=None,controls=None,port=None,proof=None,after=None):
        calls=[];before=self.proof['current_run'];port=port or self.port()
        def rpc(descriptor,query,end):
            calls.append((query['operation'],end))
            if query['operation']=='get_current_source_closure_v1':return copy.deepcopy(self.proof if proof is None else proof)
            self.assertEqual(query['operation'],'get_current_run')
            return copy.deepcopy(after if after is not None and len(calls)>=3 else before)
        with patch.object(self.rc,'_rpc',side_effect=rpc):
            context=self.module.preparation(port,self.request if request is None else request,
                self.controls if controls is None else controls,_actions_root=self.actions)
        return context,calls

    def test_capsule_binds_values_and_occurrences_while_ordinary_v2_parser_remains_strict(self):
        with self.assertRaises(ValueError):self.module.native_controls._validate_v2(self.module.native_controls._files(self.source))
        base=self.module.native_controls._validate_v2(self.base_files)
        self.assertEqual(base['key'],self.capsule['base_manifest'])
        context,calls=self.checked()
        self.assertEqual([name for name,end in calls],['get_current_run','get_current_source_closure_v1','get_current_run'])
        self.assertEqual(len({end for name,end in calls}),1)
        self.assertLessEqual(calls[0][1],context.port._caller_end_ns/1_000_000_000)
        self.assertEqual(context.bound_inputs(),(self.request,self.controls))
        for row in self.capsule['occurrences']:
            self.assertEqual(context.occurrence(row['occurrence']),row)
        with self.assertRaises(ValueError):context.occurrence('foreign')
        detached=context.bound_inputs();detached[1]['turns']+=1
        self.assertEqual(context.bound_inputs(),(self.request,self.controls))
        with self.assertRaises(ValueError):self.module.OrdinaryInputContext(None,{}, {},{},None,Path('/actions'),0)

    def test_foreign_request_or_control_values_refuse_under_original_source_identity(self):
        for injury in ('instructions','request-pr','request-logical-run','model','effort','turns','sibling','extra-control'):
            request,controls=copy.deepcopy((self.request,self.controls))
            if injury=='instructions':request['instructions']+=' changed'
            elif injury=='request-pr':request['pr']+='1'
            elif injury=='request-logical-run':request['logical_run']+='changed'
            elif injury=='model':controls['reviewers'][1]['agent']['model']='foreign'
            elif injury=='effort':controls['reviewers'][1]['agent']['reasoning_effort']='high'
            elif injury=='turns':controls['turns']+=1
            elif injury=='sibling':controls['reviewers'][2]={'task':'review','agent':{'reasoning_effort':'low'}}
            else:controls['foreign']={}
            with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):
                self.checked(request=request,controls=controls)

    def test_self_rehashed_changed_capsule_cannot_replace_authenticated_retained_bytes(self):
        path=self.source/self.module.PATH;original=path.read_bytes()
        changed=copy.deepcopy(self.capsule);changed['request']['instructions']+=' foreign'
        changed['request_reference']='requests/'+admission.digest(changed['request'])+'.json'
        changed['input_identity']=admission.digest({'request':changed['request'],'controls':changed['controls']})
        changed['key']=admission.digest({k:v for k,v in changed.items() if k!='key'})
        raw=admission.canonical(changed)
        # Even rehashing local capsule+closure is not authenticated source proof.
        path.write_bytes(raw)
        from cf_workflows import dk_pr_fix
        closure=(self.source/'closure.json').read_bytes();dk_pr_fix.write_closure(self.source)
        try:
            self.module.validate_package(self.source)
            mount=self.actions/'helpers/prfix/ordinary_input_capsule.json';mount.chmod(0o644);mount.write_bytes(raw);mount.chmod(0o444)
            with self.assertRaises(self.rc.RuntimeUnavailable):self.checked(request=changed['request'])
        finally:path.write_bytes(original);(self.source/'closure.json').write_bytes(closure)

    def test_missing_deadline_expiry_stale_owner_and_prepare_operation_refuse(self):
        for injury in ('missing','expired','wrong-operation','stale-owner','wrong-original-input-hash','wrong-request-id',
                       'wrong-source','wrong-host','wrong-workspace','wrong-physical-occurrence'):
            port=self.port(carried=injury!='missing',operation='claim' if injury=='wrong-operation' else 'prepare')
            if injury=='expired':port._caller_end_ns=time.monotonic_ns()-1
            after=copy.deepcopy(self.proof['current_run'])
            proof=copy.deepcopy(self.proof)
            if injury=='stale-owner':after['runtime_owner']['generation']+=1
            if injury=='wrong-original-input-hash':
                proof['current_run']['provenance']['request_digest']='0'*64
            elif injury=='wrong-request-id':proof['current_run']['provenance']['request_id']='foreign'
            elif injury=='wrong-source':proof['current_run']['provenance']['source_digest']='0'*64
            elif injury=='wrong-host':proof['current_run']['provenance']['host_digest']='0'*64
            elif injury=='wrong-workspace':proof['current_run']['provenance']['workspace_digest']='0'*64
            elif injury=='wrong-physical-occurrence':proof['current_run']['original_action']['step_id']='foreign'
            with self.subTest(injury=injury),self.assertRaises(self.rc.RuntimeUnavailable):
                if injury.startswith('wrong-') and injury!='wrong-operation':
                    with patch.object(self.rc,'_rpc',side_effect=lambda descriptor,query,end:
                        copy.deepcopy(proof if query['operation']=='get_current_source_closure_v1' else proof['current_run'])):
                        self.module.preparation(port,self.request,self.controls,_actions_root=self.actions)
                else:
                    self.checked(port=port,after=after,proof=proof)

    def test_original_compiler_uses_exact_bound_values_and_final_fence_before_result(self):
        context,calls=self.checked()
        compiler=importlib.import_module(self.module.__package__+'.prepare')
        capture=importlib.import_module(self.module.__package__+'.capture')
        app=importlib.import_module(self.module.__package__+'.app')
        core=importlib.import_module(self.module.__package__+'.core')
        snapshot={'head':git(self.repo,'rev-parse','HEAD'),'local_tree':git(self.repo,'rev-parse','HEAD^{tree}'),'paths':['AGENTS.md']}
        request,controls=context.bound_inputs()
        state=self.base/'capsule-original-state';state.mkdir(mode=0o700)
        with patch.dict(os.environ,CF_WORKFLOWS_STATE=str(state)),patch.object(capture,'capture',return_value=snapshot):
            result=compiler.prepare(self.repo,request,controls,'f'*64,object(),controlled_source=context.source)
            plan=app.load_plan(self.repo,result['plan'])
            tasks=[task for task in plan['tasks'] if 'native_control'in task]
            self.assertEqual(len(tasks),2)
            for task in tasks:self.assertEqual(task['native_control']['requested'],task['agent'])
            with core.Ledger(self.repo,plan['logical_run'],plan['pr']['url']) as ledger:
                for table in ('claims','accepted_reports'):
                    self.assertEqual(ledger.db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
        with patch.object(self.rc,'_rpc',return_value=copy.deepcopy(self.proof['current_run'])):
            context.finish()
        foreign=copy.deepcopy(self.proof['current_run']);foreign['runtime_owner']['generation']+=1
        with patch.object(self.rc,'_rpc',return_value=foreign),self.assertRaises(self.rc.RuntimeUnavailable):context.finish()
        context.port._caller_end_ns=time.monotonic_ns()-1
        # The already captured end is authoritative; expiry is never refreshed.
        with patch.object(self.rc.time,'monotonic',return_value=context.deadline+0.001), \
                patch.object(self.rc,'_rpc',side_effect=AssertionError('RPC after original expiry')), \
                self.assertRaises(self.rc.RuntimeUnavailable):context.finish()

    def test_reentry_preserves_original_without_source_readthrough_and_partial_loss_refuses(self):
        original=ordinary_inputs.stage(self.prepared,self.clean,self.home,original_scope=self.scope)
        shutil.rmtree(self.clean)
        self.assertEqual(ordinary_inputs.stage(self.prepared,self.clean,self.home,original_scope=self.scope),original)
        path=self.source/self.module.ORIGINAL_CLOSURE;raw=path.read_bytes();path.unlink()
        try:
            with self.assertRaises((ValueError,KeyError)):
                ordinary_inputs.stage(self.prepared,self.clean,self.home,original_scope=self.scope)
        finally:path.write_bytes(raw)
        self.assertEqual(ordinary_inputs.stage(self.prepared,self.clean,self.home,original_scope=self.scope),original)

    def test_original_scope_and_input_hash_are_required_and_separate_retained_requests(self):
        changed=copy.deepcopy(self.scope);changed['request_digest']='6'*64
        another=ordinary_inputs.stage(self.prepared,self.clean,self.home,original_scope=changed)
        self.assertNotEqual(another['root'],self.staged['root'])
        self.assertEqual(another['capsule']['controls'],self.capsule['controls'])
        self.assertEqual(another['capsule']['provenance']['request_digest'],'6'*64)
        for injury in ('version','skill','request-id','digest','root','workspace','extra'):
            scope=copy.deepcopy(self.scope)
            if injury=='version':scope['version']=True
            elif injury=='skill':scope['skill']='dk-config'
            elif injury=='request-id':scope['request_id']='bad\nrequest'
            elif injury=='digest':scope['request_digest']='arbitrary'
            elif injury=='root':scope['original_root']=str(self.home)
            elif injury=='workspace':scope['workspace']=str(self.repo)+'/../foreign'
            else:scope['extra']=True
            with self.subTest(injury=injury),self.assertRaises(ValueError):
                ordinary_inputs.stage(self.prepared,self.clean,self.home,original_scope=scope)

    def test_lost_receipt_refuses_before_source_read_even_after_valid_source_update_or_removal(self):
        parent=Path(self.staged['root']).parent
        receipt=Path(self.staged['root']+'.json')
        original=receipt.read_bytes();receipt.unlink()
        roles=dk_pr_fix.role_catalog(self.clean)
        helper=self.clean/'workflows/helpers/prfix/core.py'
        helper.write_bytes(helper.read_bytes()+b'\n# Valid source update under lost original receipt.\n')
        dk_pr_fix.write_closure(self.clean)
        dk_pr_fix.verify_installation(self.clean)
        self.assertEqual(dk_pr_fix.role_catalog(self.clean),roles)
        children=sorted(path.name for path in parent.iterdir())
        with patch.object(derived_package,'stage_native_controls',side_effect=AssertionError('mutable source consulted')):
            with self.assertRaisesRegex(ValueError,'original ordinary input receipt is missing'):
                ordinary_inputs.stage(self.prepared,self.clean,self.home,original_scope=self.scope)
            shutil.rmtree(self.clean)
            with self.assertRaisesRegex(ValueError,'original ordinary input receipt is missing'):
                ordinary_inputs.stage(self.prepared,self.clean,self.home,original_scope=self.scope)
        self.assertFalse(receipt.exists())
        self.assertEqual(sorted(path.name for path in parent.iterdir()),children)
        receipt.write_bytes(original)
        self.assertEqual(ordinary_inputs.stage(self.prepared,self.clean,self.home,original_scope=self.scope),self.staged)

    def test_concurrent_first_writers_preserve_exact_matching_original(self):
        destination=self.base/'concurrent-retained'
        original=derived_package.stage_native_controls;barrier=Barrier(2)
        def simultaneous(*args):
            barrier.wait(timeout=2)
            return original(*args)
        with patch.object(derived_package,'stage_native_controls',side_effect=simultaneous),ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(ordinary_inputs.stage,self.prepared,self.clean,destination,original_scope=self.scope) for _ in range(2)]
            results=[future.result(timeout=3) for future in futures]
        self.assertEqual(results[0],results[1])
        self.assertEqual(Path(results[0]['root']+'.json').read_bytes(),admission.canonical(results[0]['capsule']))

    def test_competing_source_candidate_cannot_silently_adopt_published_first_writer(self):
        destination=self.base/'competing-retained'
        original=derived_package.stage_native_controls;old_staged=Event();new_published=Event()
        def old_source(*args):
            result=original(*args);old_staged.set()
            if not new_published.wait(timeout=3):raise AssertionError('new first writer did not publish')
            return result
        with ThreadPoolExecutor(max_workers=1) as pool:
            with patch.object(derived_package,'stage_native_controls',side_effect=old_source):
                old=pool.submit(ordinary_inputs.stage,self.prepared,self.clean,destination,original_scope=self.scope)
                self.assertTrue(old_staged.wait(timeout=2))
            helper=self.clean/'workflows/helpers/prfix/core.py'
            helper.write_bytes(helper.read_bytes()+b'\n# Competing valid original source update.\n')
            dk_pr_fix.write_closure(self.clean)
            try:
                first=ordinary_inputs.stage(self.prepared,self.clean,destination,original_scope=self.scope)
            finally:new_published.set()
            with self.assertRaisesRegex(ValueError,'original retained ordinary inputs differ'):
                old.result(timeout=3)
        self.assertEqual(ordinary_inputs.stage(self.prepared,self.clean,destination,original_scope=self.scope),first)

    def test_final_source_fence_and_recovered_owner_preserve_original_inputs(self):
        context,_=self.checked()
        path=self.actions/'helpers/prfix/ordinary_input_capsule.json'
        raw=path.read_bytes();path.chmod(0o644);path.write_bytes(raw+b'\n');path.chmod(0o444)
        try:
            with patch.object(self.rc,'_rpc',return_value=copy.deepcopy(self.proof['current_run'])), \
                    self.assertRaises(self.rc.RuntimeUnavailable):context.finish()
        finally:path.chmod(0o644);path.write_bytes(raw);path.chmod(0o444)
        changed=copy.deepcopy(self.proof['current_run']);changed['native_plan_identity']='0'*64
        with patch.object(self.rc,'_rpc',return_value=changed),self.assertRaises(self.rc.RuntimeUnavailable):
            context.finish()
        value=control_fixture.envelope();value['input']['operation']='prepare'
        value['runtime_owner']['generation']+=1
        value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1',
            'end_ns':time.monotonic_ns()+5_000_000_000,'scope':{'phase':value['phase'],
                'context':{key:item for key,item in value['context'].items()
                    if key not in ('execution_fingerprint','credential_refs')},'runtime_owner':value['runtime_owner']}}
        port=self.rc.RuntimeComponentPort.from_engine_envelope(value)
        proof=copy.deepcopy(self.proof);proof['current_run']['runtime_owner']=value['runtime_owner']
        def rpc(descriptor,query,end):
            return copy.deepcopy(proof if query['operation']=='get_current_source_closure_v1' else proof['current_run'])
        with patch.object(self.rc,'_rpc',side_effect=rpc):
            recovered=self.module.preparation(port,self.request,self.controls,_actions_root=self.actions)
            recovered.finish()
        self.assertEqual(recovered.bound_inputs(),context.bound_inputs())
        self.assertEqual(recovered.receipt(),context.receipt())

    def test_original_prepare_handler_checks_currentness_before_publishing_result(self):
        context,_=self.checked()
        preparation=importlib.import_module(self.module.__package__+'.preparation')
        compiler=importlib.import_module(self.module.__package__+'.prepare')
        capture=importlib.import_module(self.module.__package__+'.capture')
        core=importlib.import_module(self.module.__package__+'.core')
        state=self.base/'handler-state';state.mkdir(mode=0o700)
        snapshot={'head':git(self.repo,'rev-parse','HEAD'),'local_tree':git(self.repo,'rev-parse','HEAD^{tree}'),'paths':['AGENTS.md']}
        foreign=copy.deepcopy(self.proof['current_run']);foreign['runtime_owner']['generation']+=1
        with patch.dict(os.environ,CF_WORKFLOWS_STATE=str(state)):
            core.state_directory(self.repo,create=True)
            reference=core.artifact(self.repo,self.request)
            request={'phase':'execute','context':{'operation_key':'ordinary-prepare','execution_fingerprint':'f'*64},
                'input':{'snapshot':reference,'controls':context.compiler_inputs()[1]}}
            with patch.object(self.module,'preparation_original_main',return_value=context), \
                    patch.object(self.rc.RuntimeComponentPort,'from_engine_envelope',return_value=context.port), \
                    patch.object(capture,'capture',return_value=snapshot), \
                    patch.object(self.rc,'_rpc',return_value=foreign),self.assertRaises(self.rc.RuntimeUnavailable):
                preparation.handle('prepare',request,self.repo,object(),engine_envelope={})
            self.assertFalse((state/'preparations').exists(),'no stale preparation result receipt')
            with patch.object(self.module,'preparation_original_main',return_value=context), \
                    patch.object(self.rc.RuntimeComponentPort,'from_engine_envelope',return_value=context.port), \
                    patch.object(capture,'capture',return_value=snapshot), \
                    patch.object(self.rc,'_rpc',return_value=copy.deepcopy(self.proof['current_run'])):
                result=preparation.handle('prepare',request,self.repo,object(),engine_envelope={})
            self.assertIn('plan',result['result']['output'])
            self.assertEqual(len(list((state/'preparations').glob('*.json'))),1)
            # A saved result remains historical; replay must recheck the current
            # owner and retained capsule before returning it as preparation.
            with patch.object(self.module,'preparation_original_main',return_value=context), \
                    patch.object(self.rc.RuntimeComponentPort,'from_engine_envelope',return_value=context.port), \
                    patch.object(self.rc,'_rpc',return_value=foreign),self.assertRaises(self.rc.RuntimeUnavailable):
                preparation.handle('prepare',request,self.repo,object(),engine_envelope={})
            source_capsule=self.source/self.module.PATH
            action_capsule=self.actions/'helpers/prfix/ordinary_input_capsule.json'
            source_raw=source_capsule.read_bytes();action_raw=action_capsule.read_bytes()
            source_capsule.unlink();action_capsule.unlink()
            try:
                def rpc(descriptor,query,end):
                    return copy.deepcopy(self.proof if query['operation']=='get_current_source_closure_v1'
                                         else self.proof['current_run'])
                with patch.object(self.rc.RuntimeComponentPort,'from_engine_envelope',return_value=self.port()), \
                        patch.object(self.rc,'_rpc',side_effect=rpc),self.assertRaises(self.rc.RuntimeUnavailable):
                    preparation.handle('prepare',request,self.repo,object(),engine_envelope={})
            finally:
                source_capsule.write_bytes(source_raw);action_capsule.write_bytes(action_raw);action_capsule.chmod(0o444)
            self.assertEqual(len(list((state/'preparations').glob('*.json'))),1)


    def test_closed_capsule_metadata_and_input_hash_injuries_refuse_even_rehashed(self):
        original=self.module.native_controls._files(self.source)
        for injury in ('version','authority','base','prepared','occurrence','input-hash','reference','closure-mode','closure-sha'):
            files=copy.deepcopy(original);capsule=copy.deepcopy(self.capsule)
            if injury=='version':capsule['version']=True
            elif injury=='authority':capsule['execution_authority']='execute'
            elif injury=='base':capsule['base_manifest']='0'*64
            elif injury=='prepared':capsule['prepared_digest']='0'*64
            elif injury=='occurrence':capsule['occurrences'][0]['occurrence']='foreign'
            elif injury=='input-hash':capsule['input_identity']='0'*64
            elif injury=='reference':capsule['request_reference']='requests/'+'0'*64+'.json'
            elif injury=='closure-mode':capsule['original_closure']['mode']=True
            else:capsule['original_closure']['sha256']='0'*64
            capsule['key']=admission.digest({k:v for k,v in capsule.items() if k!='key'})
            files[self.module.PATH]=(0o644,admission.canonical(capsule))
            wrapper=json.loads(files['closure.json'][1]);wrapper['files']={name:hashlib.sha256(raw).hexdigest()
                for name,(_,raw) in files.items() if name!='closure.json'}
            files['closure.json']=(files['closure.json'][0],admission.canonical(wrapper))
            with self.subTest(injury=injury),self.assertRaises(ValueError):self.module.validate(files)
