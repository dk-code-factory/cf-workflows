"""Original-main full-source producer; package identity responses are scripted."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import shutil
import unittest

from cf_workflows import admission, derived_package, dk_pr_fix, ordinary_workflow as module, package
import test_ordinary_input_capsule as fixture
from test_native_control_configured_component import CONFIG


class OrdinaryOriginalWorkflow(unittest.TestCase):
    def setUp(self):
        self.f=fixture.OrdinaryInputCapsule('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.scope=copy.deepcopy(self.f.scope);self.calls=[];self.injury=None
        (self.f.repo/'agents.yml').write_bytes(CONFIG)
        case=self
        class Engine:
            def package_identity(self,*,root):
                case.calls.append(root)
                files,_=derived_package._files(Path(root));d=package.parse_descriptor(files['plugin.yaml'][1])
                result={'name':d['name'],'version':d['version'],'engine_version':d['engine-version'],
                    'skill':'dk-pr-fix','workflow':'workflows/main.yml','host_digest':'2'*64,
                    'digest':admission.digest({p:[m,hashlib.sha256(b).hexdigest()] for p,(m,b) in files.items()})}
                if case.injury:case.injury(root,result)
                return result
        self.engine=Engine();identity=self.engine.package_identity(root=str(self.f.clean))
        self.scope.update(original_digest=identity['digest'],host_digest=identity['host_digest'])
        self.calls.clear()

    def capture(self,**kwargs):
        return module.capture(kwargs.pop('prepared',self.f.prepared),self.f.clean,self.f.home,
            original_scope=kwargs.pop('scope',self.scope),engine=self.engine,**kwargs)

    def test_actual_original_main_controls_and_full_retained_source_are_preserved(self):
        result=self.capture();request=result['request']
        projection=dk_pr_fix.prepared_projection(self.f.prepared['prepared'])
        self.assertEqual(request['workflow'],'workflows/main.yml');self.assertEqual(request['inputs'],projection['inputs'])
        self.assertEqual(request['workspace'],str(self.f.repo));self.assertEqual(request['native_role'],'coder')
        self.assertNotIn('claim',request['inputs']);self.assertNotIn('skills',request)
        self.assertEqual(result['execution_authority'],'none');self.assertTrue(result['public_package_capture'].startswith('HOLD:'))
        consumer=self.f.module;files=consumer.native_controls._files(Path(result['root']))
        rows={r['input']['Path']:r['input'] for r in request['sources']}
        self.assertEqual(set(rows),set(files)|{module.CONFIG})
        for path,(mode,raw) in files.items():
            self.assertEqual((rows[path]['Mode'],base64.b64decode(rows[path]['Data'],validate=True)),(mode,raw))
        for path in ('native-controls.json','.native-control-originals/workflows/native.yml',
            '.ordinary-input-originals/closure.json','workflows/helpers/prfix/ordinary_input_capsule.json'):
            self.assertIn(path,rows)
        for path in module._ROUTES:
            self.assertEqual(base64.b64decode(rows[path]['Data']),(self.f.clean/path).read_bytes())
        self.assertEqual(base64.b64decode(rows[module.CONFIG]['Data']),CONFIG)
        self.assertEqual(result['request_sha256'],admission.digest(request))
        self.assertEqual([Path(p) for p in self.calls],[self.f.clean,Path(result['root']),self.f.clean])

    def test_original_capture_reentry_keeps_retained_sources_config_and_identity_after_removal(self):
        first=self.capture();shutil.rmtree(self.f.clean);(self.f.repo/'agents.yml').unlink();self.calls.clear()
        replay=self.capture();self.assertEqual(first,replay)
        self.assertEqual(self.calls,[first['root']])
        self.assertEqual(base64.b64decode(replay['request']['sources'][-1]['input']['Data']),CONFIG)

    def test_foreign_original_or_changed_protected_derived_identity_refuses(self):
        for key in ('digest','host_digest','workflow','skill','version','engine_version'):
            def injury(root,value):
                if root==str(self.f.clean):
                    if key in ('digest','host_digest','workflow','skill'):value[key]='foreign'
                elif key in ('version','engine_version'):value[key]='foreign'
            self.injury=injury
            with self.subTest(key=key),self.assertRaises(ValueError):self.capture()
        self.injury=None;self.assertEqual(self.capture()['execution_authority'],'none')

    def test_source_and_config_changes_during_first_capture_leave_no_capture_receipt(self):
        original=(self.f.repo/'agents.yml').read_bytes()
        def injury(root,value):
            if root!=str(self.f.clean):(self.f.repo/'agents.yml').write_bytes(original+b'\n# changed during capture\n')
        self.injury=injury
        with self.assertRaises(ValueError):self.capture()
        self.assertEqual(list((self.f.home/'ordinary-main-sources').glob('*.json')),[])
        self.injury=None;(self.f.repo/'agents.yml').write_bytes(original)
        self.capture()

    def test_missing_retained_source_or_capsule_receipt_is_not_recreated(self):
        first=self.capture();root=Path(first['root']);capsule=root/'workflows/helpers/prfix/ordinary_input_capsule.json'
        raw=capsule.read_bytes();capsule.unlink()
        try:
            with self.assertRaises(ValueError):self.capture()
            self.assertFalse(capsule.exists())
        finally:
            capsule.write_bytes(raw);capsule.chmod(0o644)
        # The fixture may have an earlier distinct source-only capsule. Locate
        # this exact stable input reservation rather than selecting a latest row.
        receipt=root.with_suffix('.json');raw=receipt.read_bytes();receipt.unlink()
        try:
            with self.assertRaises(ValueError):self.capture()
            self.assertFalse(receipt.exists())
        finally:
            receipt.write_bytes(raw);receipt.chmod(0o600)
        self.assertEqual(self.capture(),first)

    def test_saved_capture_injuries_and_changed_exact_preparation_refuse(self):
        first=self.capture();receipt=next((self.f.home/'ordinary-main-sources').glob('*.json'))
        saved=json.loads(receipt.read_bytes())
        for injury in ('request','source','identity','configuration','authority','extra'):
            changed=copy.deepcopy(saved)
            if injury=='request':changed['request_sha256']='0'*64
            elif injury=='source':changed['source']['original_route_sha256']['workflows/task.yml']='0'*64
            elif injury=='identity':changed['identity']['digest']='0'*64
            elif injury=='configuration':changed['configuration']['data']=base64.b64encode(CONFIG+b'\n# different\n').decode()
            elif injury=='authority':changed['execution_authority']='execute'
            else:changed['workflow']='foreign.yml'
            receipt.write_bytes(admission.canonical(changed))
            try:
                with self.subTest(injury=injury),self.assertRaises(ValueError):self.capture()
            finally:receipt.write_bytes(admission.canonical(saved))
        changed=copy.deepcopy(self.f.prepared);changed['prepared']['tasks'][0]['agent']['reasoning_effort']='low'
        with self.assertRaises(ValueError):self.capture(prepared=changed)
        self.assertEqual(first,self.capture())

    def test_lost_own_receipt_refuses_before_mutable_config_update_or_removal(self):
        first=self.capture();receipt=next((self.f.home/'ordinary-main-sources').glob('*.json'))
        raw=receipt.read_bytes();receipt.unlink();self.calls.clear()
        for removed in (False,True):
            if removed:
                (self.f.repo/'agents.yml').unlink();shutil.rmtree(self.f.clean)
            else:(self.f.repo/'agents.yml').write_bytes(CONFIG+b'\n# valid different configuration source\n')
            with self.subTest(removed=removed),self.assertRaises(ValueError):self.capture()
            self.assertEqual(self.calls,[]);self.assertFalse(receipt.exists())
        receipt.write_bytes(raw);receipt.chmod(0o600)
        self.assertEqual(self.capture(),first)

    def test_lost_own_witness_refuses_without_implicit_reconstruction(self):
        self.capture();receipt=next((self.f.home/'ordinary-main-sources').glob('*.json'))
        witness=receipt.with_suffix('');raw=(witness/'source.json').read_bytes();(witness/'source.json').unlink()
        try:
            with self.assertRaises(ValueError):self.capture()
            self.assertFalse((witness/'source.json').exists())
        finally:
            (witness/'source.json').write_bytes(raw);(witness/'source.json').chmod(0o600)

    def test_lost_response_after_own_receipt_publication_reopens_exact_original_source(self):
        from unittest.mock import patch
        class ResponseLost(RuntimeError):pass
        write=derived_package.write;observed=[]
        def lost(path,value):
            write(path,value)
            if value.get('kind')==module.KIND:
                observed.append(copy.deepcopy(value))
                self.assertEqual(derived_package.read(path.with_suffix('')/'source.json'),value)
                raise ResponseLost('original source receipt response lost after publication')
        with patch.object(derived_package,'write',side_effect=lost),self.assertRaises(ResponseLost):self.capture()
        self.assertEqual(len(observed),1)
        shutil.rmtree(self.f.clean);(self.f.repo/'agents.yml').unlink();self.calls.clear()
        replay=self.capture();self.assertEqual(replay['request_sha256'],observed[0]['request_sha256'])
        self.assertEqual(self.calls,[replay['root']])
