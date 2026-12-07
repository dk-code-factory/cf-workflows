"""Real original semantic journal/filesystem; authenticated frames SCRIPTED only."""
import copy
import importlib
import json
from pathlib import Path
import shutil
from unittest.mock import patch

from test_admission import Fixture
from test_selected_claim_original_inputs import OriginalInputs
from test_retained_source import RetainedReader
from test_controlled_runtime import ControlledReader
from cf_workflows import dk_pr_fix, runtime_package, selected_claim_inputs as selected, selected_input_capsule as host
from cf_workflows.installed_sessions import EngineTransport
from cf_workflows.validator_binding import BindingError
from test_installed_selected_semantics import SelectedChecks, ScriptedPort
from test_selected_skill_target import local_preparation


class SelectedCapsule(Fixture):
    def setUp(self):
        super().setUp()
        self.install = runtime_package.stage(self.base / 'installation')
        self.roles = dk_pr_fix.role_catalog(self.install)
        self.roots[dk_pr_fix.INSTALL_ROOT] = self.install
        self.engine = ScriptedPort(self.install, self.repo)
        identity = self.engine.package_identity(root=str(self.install))
        scope = {'version': 1, 'skill': 'dk-pr-fix', 'workspace': str(self.repo),
            'original_root': str(self.install), 'original_digest': identity['digest'],
            'host_digest': identity['host_digest'], 'request_id': 'original', 'request_digest': '3' * 64}
        self.transport = EngineTransport({'skill': 'dk-pr-fix', 'scope': scope}, self.engine,
            roots=self.roots, install=self.install, retained_root=self.base / 'retained')
        self.prepared = local_preparation(self)
        SelectedChecks.setup_transport(self)
        original = self.transport
        self.transport = selected.SelectedClaimTransport(original.context, self.engine,
            roots=self.roots, install=self.install, retained_root=original.retained_root)

    assess = OriginalInputs.assess
    project = OriginalInputs.project
    accepted = OriginalInputs.accepted
    no_target = OriginalInputs.no_target

    def capsule(self):
        self.accepted()
        result=host.stage(self.transport)
        self.source=Path(result['root']); self.module=host._consumer(); self.rc=self.module.rc
        return result

    def captured(self):
        result=self.capsule(); self.actions=self.base/'actions'; self.actions.mkdir()
        for relative in ('helpers','agents','native.yml'):
            path=self.source/'workflows'/relative
            if path.is_dir():shutil.copytree(path,self.actions/relative)
            else:shutil.copyfile(path,self.actions/relative)
        for path in self.actions.rglob('*'):
            if path.is_file():path.chmod(0o555 if path.stat().st_mode&0o111 else 0o444)
        _,proof,_=RetainedReader.proof(self)
        scope=result['capsule']['original']['scope']
        proof['current_run']['provenance']={'version':scope['version'],'purpose':'workflow','skill':scope['skill'],
            'request_id':scope['request_id'],'request_digest':scope['request_digest'],
            'source_digest':scope['original_digest'],'host_digest':scope['host_digest'],
            'workspace_digest':self.rc.hashlib.sha256(scope['workspace'].encode()).hexdigest()}
        return result,proof,ControlledReader.port(self)

    def test_original_semantic_producer_publishes_complete_capsule_and_old_parser_inventory(self):
        result=self.capsule();base,capsule=self.module.validate_package(self.source)
        contract,selected=self.module.selected_source.validate(base)
        self.assertEqual(capsule,result['capsule']);self.assertEqual(len(selected),1)
        self.assertEqual(contract['sessions'],capsule['original']['sessions'])
        self.assertIn('workflows/helpers/prfix/selected_claim_inputs.py',contract['source_files'])
        self.assertIn('host/cf_workflows/selected_input_capsule.py',contract['source_files'])
        self.assertTrue(any(not row['skills'] for row in contract['sessions']['occurrences']))
        self.assertEqual(contract['sessions']['verification']['skills'],[])
        with self.assertRaises(ValueError):
            self.module.selected_source.validate(self.module.native_controls._files(self.source))
        self.no_target()

    def test_removed_external_skill_source_reentry_uses_exact_original_retained_bytes(self):
        result=self.capsule(); before=self.module.native_controls._files(self.source)
        shutil.rmtree(self.skills_root)
        self.assertFalse(self.skills_root.exists())
        self.assertEqual(host.stage(self.transport),result)
        self.assertEqual(self.module.native_controls._files(self.source),before)
        self.no_target()

    def test_lost_publication_receipt_refuses_before_changed_mutable_source_or_validator(self):
        result=self.capsule();receipt=self.source.with_suffix('.json');receipt.unlink()
        path=self.install/'agents.yml';path.write_bytes(path.read_bytes()+b' ')
        with patch.object(self.transport,'original_claim_inputs',side_effect=AssertionError('mutable observer')):
            with self.assertRaisesRegex(ValueError,'partial original'):host.stage(self.transport)
        self.assertFalse(receipt.exists());self.assertTrue(self.source.is_dir());self.no_target()

    def test_lost_receipt_and_removed_source_refuse_before_mutable_observation(self):
        self.capsule();self.source.with_suffix('.json').unlink();shutil.rmtree(self.install)
        with patch.object(self.transport,'original_claim_inputs',side_effect=AssertionError('mutable observer')):
            with self.assertRaisesRegex(ValueError,'partial original'):host.stage(self.transport)

    def test_interrupted_first_publication_witness_refuses_reconstruction(self):
        self.accepted()
        with patch.object(host,'_original_files',side_effect=OSError('lost publication')):
            with self.assertRaisesRegex(OSError,'lost publication'):host.stage(self.transport)
        [witness]=(self.transport.retained_root/'selected-inputs').glob('*.reserved')
        self.assertTrue(witness.is_file());self.assertFalse(witness.with_suffix('.json').exists())
        with patch.object(self.transport,'original_claim_inputs',side_effect=AssertionError('repair')):
            with self.assertRaisesRegex(ValueError,'partial original'):host.stage(self.transport)
        self.no_target()

    def test_response_loss_after_publication_reenters_without_restaging(self):
        self.accepted();real=host.derived_package.write
        def write(path,value):
            real(path,value)
            if path.suffix=='.json':raise OSError('lost final publication response')
        with patch.object(host.derived_package,'write',side_effect=write):
            with self.assertRaisesRegex(OSError,'lost final'):host.stage(self.transport)
        with patch.object(host,'_original_files',side_effect=AssertionError('restaging')):
            result=host.stage(self.transport)
        self.assertTrue(Path(result['root']).is_dir());self.no_target()

    def test_retained_skill_byte_injury_is_actual_and_never_repaired(self):
        result=self.capsule();path=next(self.source.glob('skill-inputs/*/SKILL.md'))
        path.chmod(0o600);path.write_bytes(b'actual changed retained instruction')
        self.assertEqual(path.read_bytes(),b'actual changed retained instruction')
        with self.assertRaises(ValueError):host.stage(self.transport)
        self.assertEqual(path.read_bytes(),b'actual changed retained instruction');self.no_target()

    def test_missing_original_semantic_journal_refuses_existing_publication(self):
        self.capsule();database=self.transport.retained_root/'semantic/sessions.sqlite3';database.unlink()
        with self.assertRaises(BindingError):host.stage(self.transport)
        self.assertFalse(database.exists());self.no_target()

    def test_missing_witness_or_symlink_publication_refuses_without_repair(self):
        self.capsule();witness=self.source.with_suffix('.reserved');raw=witness.read_bytes();witness.unlink()
        with self.assertRaisesRegex(ValueError,'partial original'):host.stage(self.transport)
        witness.symlink_to(self.base/'foreign')
        with self.assertRaises(ValueError):host.stage(self.transport)
        self.assertTrue(witness.is_symlink());self.assertFalse((self.base/'foreign').exists())
        self.no_target()

    def test_authenticated_owned_capture_binds_raw_values_source_and_same_original_end(self):
        result,proof,port=self.captured();calls=[]
        def rpc(descriptor,query,end):
            calls.append((query['operation'],end))
            return copy.deepcopy(proof if query['operation']=='get_current_source_closure_v1' else proof['current_run'])
        with patch.object(self.rc,'_rpc',side_effect=rpc):
            context=self.module.read(port,self.transport.context['request'],_actions_root=self.actions)
            self.assertEqual(context.original_inputs(),result['capsule']['original']);context.finish()
        self.assertEqual([op for op,end in calls],['get_current_run','get_current_source_closure_v1','get_current_run','get_current_run'])
        self.assertEqual(len({end for op,end in calls}),1)
        self.assertLessEqual(calls[0][1],port._caller_end_ns/1_000_000_000)
        self.assertEqual(self.rc.strict_json(context.association_json)['capture_identity'],proof['capture_identity'])
        self.assertFalse(hasattr(context,'before_reserve'));self.no_target()

    def test_changed_original_request_values_refuse_authenticated_capsule(self):
        _,proof,port=self.captured();changed=copy.deepcopy(self.transport.context['request'])
        changed['inputs']['request']['instructions']+=' changed'
        with patch.object(self.rc,'_rpc',side_effect=lambda d,q,e:copy.deepcopy(proof if q['operation']=='get_current_source_closure_v1' else proof['current_run'])):
            with self.assertRaises(self.rc.RuntimeUnavailable):self.module.read(port,changed,_actions_root=self.actions)

    def test_foreign_original_request_provenance_refuses_before_context_publication(self):
        _,proof,port=self.captured();proof['current_run']['provenance']['request_digest']='a'*64
        with patch.object(self.rc,'_rpc',side_effect=lambda d,q,e:copy.deepcopy(proof if q['operation']=='get_current_source_closure_v1' else proof['current_run'])):
            with self.assertRaises(self.rc.RuntimeUnavailable):self.module.read(port,self.transport.context['request'],_actions_root=self.actions)

    def test_changed_current_owner_final_fence_refuses(self):
        _,proof,port=self.captured();calls=[]
        def rpc(d,q,e):
            calls.append(q['operation'])
            result=copy.deepcopy(proof if q['operation']=='get_current_source_closure_v1' else proof['current_run'])
            if len(calls)==3:result['runtime_owner']['generation']+=1
            return result
        with patch.object(self.rc,'_rpc',side_effect=rpc):
            with self.assertRaises(self.rc.RuntimeUnavailable):self.module.read(port,self.transport.context['request'],_actions_root=self.actions)

    def test_actual_mounted_byte_change_after_capture_refuses(self):
        _,proof,port=self.captured();path=self.actions/'helpers/prfix/selected_input_capsule.json';original=path.read_bytes()
        def rpc(d,q,e):
            if q['operation']=='get_current_source_closure_v1':
                path.chmod(0o644);path.write_bytes(original+b' ')
                self.assertEqual(path.read_bytes(),original+b' ')
            return copy.deepcopy(proof if q['operation']=='get_current_source_closure_v1' else proof['current_run'])
        with patch.object(self.rc,'_rpc',side_effect=rpc):
            with self.assertRaises(self.rc.RuntimeUnavailable):self.module.read(port,self.transport.context['request'],_actions_root=self.actions)

    def test_expired_or_missing_original_caller_end_refuses_before_rpc(self):
        _,_,port=self.captured()
        with patch.object(self.rc,'_rpc',side_effect=AssertionError('expired RPC')):
            port._caller_end_ns=0
            with self.assertRaises(self.rc.RuntimeUnavailable):self.module.read(port,self.transport.context['request'],_actions_root=self.actions)
            with self.assertRaises(self.rc.RuntimeUnavailable):self.module.read(ControlledReader.port(self,carried=False),self.transport.context['request'],_actions_root=self.actions)

    def test_rehashed_capsule_and_closure_do_not_override_owned_capture(self):
        _,proof,port=self.captured();path=self.actions/'helpers/prfix/selected_input_capsule.json'
        capsule=json.loads(path.read_bytes());capsule['original']['raw_request']['inputs']['request']['instructions']='forged'
        from cf_workflows import admission
        capsule['original']['raw_request_value_sha256']=admission.digest(capsule['original']['raw_request'])
        capsule['original']['key']=admission.digest({k:v for k,v in capsule['original'].items() if k!='key'})
        capsule['input_key']=admission.digest({k:capsule['original'][k] for k in ('scope','raw_request')})
        capsule['key']=admission.digest({k:v for k,v in capsule.items() if k!='key'})
        path.chmod(0o444|0o200);path.write_bytes(self.rc.go_json(capsule));path.chmod(0o444)
        self.assertEqual(json.loads(path.read_bytes())['original']['raw_request']['inputs']['request']['instructions'],'forged')
        with patch.object(self.rc,'_rpc',side_effect=lambda d,q,e:copy.deepcopy(proof if q['operation']=='get_current_source_closure_v1' else proof['current_run'])):
            with self.assertRaises(self.rc.RuntimeUnavailable):self.module.read(port,self.transport.context['request'],_actions_root=self.actions)

    def test_old_selected_source_parser_bytes_remain_unchanged(self):
        import hashlib
        path=dk_pr_fix.INSTALL/'workflows/helpers/prfix/selected_source.py'
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
            'a82daa64c546003bf90d1d6f19358429f97108ec67dcbe53eb60b3a0cd452e78')

    def test_two_first_publishers_serialize_one_original_tree_without_replacing_bytes(self):
        from concurrent.futures import ThreadPoolExecutor
        self.accepted()
        with patch.object(host,'_original_files',wraps=host._original_files) as original:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures=[pool.submit(host.stage,self.transport) for _ in range(2)]
                results=[future.result(timeout=10) for future in futures]
        self.assertEqual(results[0],results[1]);self.assertEqual(original.call_count,1)
        self.assertEqual(len(list((self.transport.retained_root/'selected-inputs').glob('*.json'))),1)
        self.no_target()

    def test_missing_retained_tree_refuses_and_exact_restore_reenters_without_republication(self):
        result=self.capsule();aside=self.base/'restorable-original';self.source.rename(aside)
        with patch.object(self.transport,'original_claim_inputs',side_effect=AssertionError('partial lookup')):
            with self.assertRaisesRegex(ValueError,'partial original'):host.stage(self.transport)
        self.assertFalse(self.source.exists());aside.rename(self.source)
        with patch.object(host,'_original_files',side_effect=AssertionError('restaging after restore')):
            self.assertEqual(host.stage(self.transport),result)
        self.no_target()

    def test_missing_or_changed_source_complement_refuses_authentication(self):
        _,proof,port=self.captured()
        row=next(row for row in proof['sources'] if row['path']=='host/cf_workflows/selected_input_capsule.py')
        row['data']='Zm9yZWlnbg=='
        with patch.object(self.rc,'_rpc',side_effect=lambda d,q,e:copy.deepcopy(proof if q['operation']=='get_current_source_closure_v1' else proof['current_run'])):
            with self.assertRaises(self.rc.RuntimeUnavailable):self.module.read(port,self.transport.context['request'],_actions_root=self.actions)

    def test_context_rechecks_mount_after_original_work_and_does_not_extend_end(self):
        _,proof,port=self.captured();ends=[]
        def rpc(d,q,e):
            ends.append(e)
            return copy.deepcopy(proof if q['operation']=='get_current_source_closure_v1' else proof['current_run'])
        with patch.object(self.rc,'_rpc',side_effect=rpc):
            context=self.module.read(port,self.transport.context['request'],_actions_root=self.actions)
            path=self.actions/'helpers/prfix/selected_input_capsule.json';path.chmod(0o644);raw=path.read_bytes()+b' ';path.write_bytes(raw)
            self.assertEqual(path.read_bytes(),raw)
            with self.assertRaises(self.rc.RuntimeUnavailable):context.finish()
        self.assertEqual(len(set(ends)),1)

    def test_actual_full_source_response_exceeds_unchanged_transport_and_is_refused(self):
        from test_runtime_component_controls import Peer
        import tempfile,time
        _,proof,_=self.captured()
        raw=json.dumps(proof,ensure_ascii=False,separators=(',',':')).encode()
        self.assertGreater(len(raw),self.rc.MAX_BYTES)
        with self.assertRaises(self.rc.RuntimeUnavailable):self.rc.go_json(proof)
        # A short owned socket and the real bounded HTTP decoder establish the
        # refusal; an in-memory scripted dictionary is not transport-fit proof.
        with tempfile.TemporaryDirectory(prefix='cf-sel-',dir='/tmp') as directory:
            peer=Peer(Path(directory),raw=raw)
            try:
                with self.assertRaises((self.rc.RuntimeUnavailable,self.rc.http.client.HTTPException,OSError)):
                    self.rc._rpc({'socket':peer.path,'token':'c'*64},
                        {'operation':'get_current_run'},time.monotonic()+2)
                self.assertEqual(len(peer.calls),1)
            finally:peer.close()
        print(json.dumps({'kind':'SOURCE-actual-selected-full-source-wire-refusal',
            'response_bytes':len(raw),'transport_limit':self.rc.MAX_BYTES,
            'scripted_reader_dictionary_positives_are_not_wire_fit':True,'runtime_qualified':False}))
