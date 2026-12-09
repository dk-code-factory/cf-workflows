"""Pure fixture contracts; scripted RPC never qualifies authenticated runtime."""
import base64
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import admission
from scripts.build_ordinary_input_capsule_request import build
import test_ordinary_input_capsule as original

ROOT=Path(__file__).resolve().parents[2]
WRAPPER=ROOT/'tests/fixtures/ordinary_input_capsule_consumer.py'


class OrdinaryCapsuleProducer(unittest.TestCase):
    def test_original_outer_request_is_sealed_before_capturing_derived_source(self):
        with tempfile.TemporaryDirectory(prefix='ordinary-capsule-producer-') as temp:
            output=Path(temp)/'packet';record=build(output)
            raw=(output/'packet.json').read_bytes();packet=json.loads(raw)
            outer=(output/'original-request.json').read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(),record['packet_sha256'])
            self.assertEqual(packet['original_request'],json.loads(outer))
            self.assertEqual(packet['original_scope']['request_digest'],hashlib.sha256(outer).hexdigest())
            self.assertEqual(packet['original_request_sha256'],hashlib.sha256(outer).hexdigest())
            self.assertNotEqual(packet['original_request_sha256'],record['packet_sha256'])
            capsule=json.loads((output/'stage/workflows/helpers/prfix/ordinary_input_capsule.json').read_bytes())
            self.assertEqual(capsule['provenance']['request_digest'],packet['original_request_sha256'])
            self.assertEqual(capsule['key'],record['capsule_key'])
            component=packet['request']['inputs']['component']
            self.assertEqual(component['request'],capsule['request'])
            import yaml
            authored=yaml.safe_load((output/'stage/workflows/main.yml').read_bytes())
            rendered={name:copy.deepcopy(row['default']) for name,row in
                authored['on']['workflow_call']['inputs'].items() if 'default' in row}
            rendered.update(copy.deepcopy(capsule['controls']))
            self.assertEqual(component['controls'],rendered)
            self.assertEqual({key:component['controls'][key] for key in capsule['controls']},capsule['controls'])
            self.assertEqual(component['controls']['mode'],'fix')
            self.assertEqual(component['controls']['entry'],'')
            self.assertEqual(component['controls']['validation_commands'],[])
            self.assertNotEqual(component['controls'],capsule['controls'])
            self.assertEqual(component['snapshot_reference'],'artifacts/'+admission.digest(capsule['request'])+'.json')
            actual={p.relative_to(output/'stage').as_posix():p.read_bytes() for p in (output/'stage').rglob('*') if p.is_file()}
            captured={row['input']['Path']:base64.b64decode(row['input']['Data']) for row in packet['request']['sources']}
            self.assertEqual({k:v for k,v in captured.items() if k!='workspace-agents.yml'},actual)
            self.assertFalse(packet['request'].get('skills'))
            self.assertEqual(record['provider_calls'],0)


class OrdinaryCapsuleWrapper(original.OrdinaryInputCapsule):
    # Inherited production capsule checks intentionally run separately in its
    # original selector; prevent inheriting them into this fixture-only class.
    test_capsule_binds_values_and_occurrences_while_ordinary_v2_parser_remains_strict=None
    test_closed_capsule_metadata_and_input_hash_injuries_refuse_even_rehashed=None
    test_final_source_fence_and_recovered_owner_preserve_original_inputs=None
    test_foreign_request_or_control_values_refuse_under_original_source_identity=None
    test_missing_deadline_expiry_stale_owner_and_prepare_operation_refuse=None
    test_original_compiler_uses_exact_bound_values_and_final_fence_before_result=None
    test_original_prepare_handler_checks_currentness_before_publishing_result=None
    test_original_scope_and_input_hash_are_required_and_separate_retained_requests=None
    test_reentry_preserves_original_without_source_readthrough_and_partial_loss_refuses=None
    test_self_rehashed_changed_capsule_cannot_replace_authenticated_retained_bytes=None
    test_lost_receipt_refuses_before_source_read_even_after_valid_source_update_or_removal=None
    test_concurrent_first_writers_preserve_exact_matching_original=None
    test_competing_source_candidate_cannot_silently_adopt_published_first_writer=None
    test_stale_owner_and_original_source_identity_refuse=None

    def wrapper(self):
        spec=importlib.util.spec_from_file_location('ordinary_capsule_fixture',WRAPPER)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        import sys
        original_modules={name:value for name,value in list(sys.modules.items())
            if name=='prfix' or name.startswith('prfix.')}
        for name in original_modules:sys.modules.pop(name)
        def restore_modules():
            for name in list(sys.modules):
                if name=='prfix' or name.startswith('prfix.'):sys.modules.pop(name)
            sys.modules.update(original_modules)
        self.addCleanup(restore_modules)
        return module

    def main_controls(self):
        module=__import__(self.module.__package__+'.ordinary_main_controls',fromlist=['ordinary_main_controls'])
        return module.expand(self.base_files,self.capsule)

    def test_original_handler_checkpoint_reentry_and_explicit_refusals(self):
        module=self.wrapper()
        import sys
        sys.path.insert(0,str(self.actions/'helpers'))
        from prfix import runtime_controls as rc
        import test_runtime_component_controls as fixture
        value=fixture.envelope();value['input']['operation']='prepare'
        snapshot={'head':original.git(self.repo,'rev-parse','HEAD'),
            'local_tree':original.git(self.repo,'rev-parse','HEAD^{tree}'),'paths':['AGENTS.md']}
        value['input']['payload']={'component':{'request':self.request,'controls':self.main_controls(),'snapshot':snapshot,
            'snapshot_reference':'artifacts/'+admission.digest(self.request)+'.json',
            'capsule_receipt':{key:self.capsule[key] for key in ('key','input_identity','base_manifest',
                'prepared_digest','request_reference','provenance')}}}
        import time
        value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':time.monotonic_ns()+5_000_000_000,
            'scope':{'phase':value['phase'],'context':{k:v for k,v in value['context'].items()
                if k not in ('execution_fingerprint','credential_refs')},'runtime_owner':value['runtime_owner']}}
        state=self.base/'fixture-state';calls=[]
        def rpc(descriptor,query,end):
            calls.append(query['operation'])
            return copy.deepcopy(self.proof if query['operation']=='get_current_source_closure_v1' else self.proof['current_run'])
        with patch.dict(os.environ,CF_WORKFLOWS_STATE=str(state)),patch.object(rc,'_rpc',side_effect=rpc):
            result=module.execute(value,actions=self.actions,socket='/actual-owned-fixture.sock',state=state,workspace=self.repo,mode='prepare')
            self.assertEqual(result['operations'],['get_current_run','get_current_source_closure_v1','get_current_run','get_current_run'])
            self.assertEqual((result['claims'],result['accepted_reports']),(0,0))
            replay=module.execute(value,actions=self.actions,socket='/actual-owned-fixture.sock',state=state,workspace=self.repo,mode='reentry')
            self.assertEqual(replay['original_result_sha256'],result['original_result_sha256'])
            for mode in ('checkpoint','changed-checkpoint'):
                checkpoint=copy.deepcopy(value);checkpoint['phase']='validate_checkpoint'
                checkpoint['caller_deadline']['scope']['phase']='validate_checkpoint'
                checkpoint['checkpoint']={'bindings':{},'result':result['action_result']}
                observed=module.execute(checkpoint,actions=self.actions,socket='/actual-owned-fixture.sock',state=state,workspace=self.repo,mode=mode)
                self.assertEqual(observed['valid'],mode=='checkpoint')
            for mode in ('changed-input','foreign-request','stale-owner','expired'):
                refused=module.execute(value,actions=self.actions,socket='/actual-owned-fixture.sock',state=state,workspace=self.repo,mode=mode)
                self.assertTrue(refused['refused']);self.assertEqual(refused['preparation_receipts'],1)

    def test_final_revocation_and_changed_mount_preserve_original_result(self):
        module=self.wrapper()
        import sys,time
        sys.path.insert(0,str(self.actions/'helpers'))
        from prfix import runtime_controls as rc
        import test_runtime_component_controls as fixture
        value=fixture.envelope();value['input']['operation']='prepare'
        value['input']['payload']={'component':{'request':self.request,'controls':self.main_controls(),
            'snapshot':{'head':original.git(self.repo,'rev-parse','HEAD'),
                'local_tree':original.git(self.repo,'rev-parse','HEAD^{tree}'),'paths':['AGENTS.md']},
            'snapshot_reference':'artifacts/'+admission.digest(self.request)+'.json',
            'capsule_receipt':{key:self.capsule[key] for key in ('key','input_identity','base_manifest',
                'prepared_digest','request_reference','provenance')}}}
        value['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':time.monotonic_ns()+5_000_000_000,
            'scope':{'phase':value['phase'],'context':{k:v for k,v in value['context'].items()
                if k not in ('execution_fingerprint','credential_refs')},'runtime_owner':value['runtime_owner']}}
        state=self.base/'injury-state';calls=[]
        def rpc(descriptor,query,end):
            calls.append(query['operation'])
            if injury=='final-revoked' and len(calls)==4:raise rc.RuntimeUnavailable('explicit revoked fixture capability')
            return copy.deepcopy(self.proof if query['operation']=='get_current_source_closure_v1' else self.proof['current_run'])
        injury=None
        with patch.dict(os.environ,CF_WORKFLOWS_STATE=str(state)),patch.object(rc,'_rpc',side_effect=rpc):
            good=module.execute(value,actions=self.actions,socket='/owned-fixture.sock',state=state,workspace=self.repo,mode='prepare')
            historical=(state/'original-result.json').read_bytes()
            calls.clear();injury='final-revoked'
            failed=module.execute(value,actions=self.actions,socket='/owned-fixture.sock',state=state,workspace=self.repo,mode=injury)
            self.assertTrue(failed['refused']);self.assertEqual(len(calls),4)
            calls.clear();injury='changed-mount'
            target=self.actions/'helpers/prfix/ordinary_input_capsule.json';raw=target.read_bytes()
            target.chmod(0o644);target.write_bytes(raw+b'\n');target.chmod(0o444)
            try:
                failed=module.execute(value,actions=self.actions,socket='/owned-fixture.sock',state=state,workspace=self.repo,mode=injury)
                self.assertTrue(failed['refused']);self.assertEqual(len(calls),2)
            finally:target.chmod(0o644);target.write_bytes(raw);target.chmod(0o444)
            self.assertEqual((state/'original-result.json').read_bytes(),historical)
            self.assertEqual(good['preparation_receipts'],1)
