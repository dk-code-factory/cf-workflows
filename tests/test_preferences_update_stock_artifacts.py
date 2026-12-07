"""Portable SCRIPTED binding controls; a separate component reads genuine ELF bytes."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from tests import preferences_update_stock_artifacts as artifacts


class StockBinding(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(prefix='scripted stock binding ')
        self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name).resolve()
        self.inputs={}
        self.engine={'version':'0.2.20','commit':'a'*40,'dirty':'false','source_fingerprint':'b'*64,
                     'go':'go1.27.3','os':'linux','arch':'amd64'}
        # Deliberately SCRIPTED ELF-shaped bytes, never executed/native evidence.
        elf=bytearray(120);elf[:6]=b'\x7fELF\x02\x01'
        struct.pack_into('<H',elf,18,62);struct.pack_into('<Q',elf,32,64)
        struct.pack_into('<HH',elf,54,56,1);struct.pack_into('<I',elf,64,1)
        self.write('cli',bytes(elf),mode=0o555)
        data=b'SCRIPTED source member, not a compiler product\n'
        archive=io.BytesIO()
        with tarfile.open(fileobj=archive,mode='w:') as output:
            member=tarfile.TarInfo('scripted.go');member.size=len(data);member.mode=0o600
            output.addfile(member,io.BytesIO(data))
        self.write('source_archive',archive.getvalue())
        self.write('source_inventory',{'scripted.go':dict(size=len(data),mode=0o600,
            uid=os.getuid(),gid=os.getgid(),nlink=1,sha256=hashlib.sha256(data).hexdigest())})
        metadata='github.com/dk-code-factory/agent-workflow/internal/buildinfo.'
        self.write('receipt',{'commit':self.engine['commit'],'source_fingerprint':self.engine['source_fingerprint'],
            'compiler':{'settings':{'GOVERSION':'go1.27.3'},'tools':dict.fromkeys(('go','compile','link'),'c'*64)},
            'flags':f'-X {metadata}Commit={self.engine["commit"]} -X {metadata}Dirty=false -X {metadata}SourceFingerprint={self.engine["source_fingerprint"]}',
            'environment_sha256':'d'*64,'binary_sha256':self.inputs['cli']['sha256'],
            'producer_commit':'e'*40,'producer_sha256':'f'*64,'archive_verified_before_after':True})
        self.write('tuple',{'format':'cf-f4-common-six-artifact-tuple-v1','cli':self.inputs['cli']['path'],
            'commit':self.engine['commit'],'source_fingerprint':self.engine['source_fingerprint'],
            'same_frozen_archive_all_six':True,'runtime_authorized':False,'release_qualified':False,
            'sha256':{self.inputs[k]['path']:self.inputs[k]['sha256'] for k in ('cli','receipt')}})
        result={'returncode':0,'timed_out':False,'cleanup':[],'timeout_seconds':2460}
        self.write('common_returncode',result)
        self.write('output_verification',{'stages':[{'name':'common','receipt':copy.deepcopy(self.inputs['common_returncode']),
                                                   'value':result}]})
        self.source={'commit':self.engine['commit'],'tree':'1'*40,'fingerprint':self.engine['source_fingerprint'],
            'files':1,'archive_sha256':self.inputs['source_archive']['sha256'],
            'inventory_sha256':self.inputs['source_inventory']['sha256']}
        self.write('output_packet',{'format':'cf-current-common-six-built-output-packet-v1',
            'compile_completed':True,'runtime_authorized':False,'release_qualified':False,'consumer_qualification':False,
            'source':{**self.source,'archive':copy.deepcopy(self.inputs['source_archive']),
                      'inventory':copy.deepcopy(self.inputs['source_inventory'])},
            'tuple':copy.deepcopy(self.inputs['tuple']),
            'actual_artifact_sha256':{self.inputs['cli']['path']:self.inputs['cli']['sha256']},
            'files':{'verification.json':copy.deepcopy(self.inputs['output_verification'])}})
        self.write('completed',{'compilation_only':True,'runtime_authorized':False,'source':self.engine['commit'],
                                'six_tuple_sha256':self.inputs['tuple']['sha256']})
        self.write('independent_review',{'format':'support-current-common-six-actual-output-review-v1',
            'finding_count':0,'findings':[],'release_or_runtime_authority':False,
            'packet_sha256':self.inputs['output_packet']['sha256'],'tuple_sha256':self.inputs['tuple']['sha256'],
            'source_commit':self.engine['commit'],'source_fingerprint':self.engine['source_fingerprint'],
            'artifact_sha256':{self.inputs['cli']['path']:self.inputs['cli']['sha256']}})
        self.profile={'format':'cf-preferences-update-stock-binding-v1','engine':self.engine,'inputs':self.inputs,
            'source':self.source,'runtime_approved':False,'runtime_qualified':False,'release_qualified':False}
        self.path=self.root/'profile.json'
        patcher=patch.object(artifacts,'PROFILE_RECORD',{})
        patcher.start();self.addCleanup(patcher.stop)
        self.save()
        patcher=patch.object(artifacts,'PROFILE',self.path);patcher.start();self.addCleanup(patcher.stop)
        self.environment={'CF_PREFERENCES_UPDATE_STOCK_COMPONENT':'1','CF_PLAN_ENGINE':self.inputs['cli']['path']}

    def write(self,role,value,mode=0o600):
        path=self.root/role
        raw=value if isinstance(value,bytes) else (json.dumps(value,sort_keys=True)+'\n').encode()
        path.write_bytes(raw);path.chmod(mode);info=path.lstat()
        self.inputs[role]={'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'size':len(raw),
            'mode':stat.S_IMODE(info.st_mode),'uid':info.st_uid,'gid':info.st_gid,'nlink':info.st_nlink}

    def save(self):
        self.path.write_text(json.dumps(self.profile,sort_keys=True)+'\n')
        info=self.path.lstat()
        artifacts.PROFILE_RECORD={'sha256':hashlib.sha256(self.path.read_bytes()).hexdigest(),
            'size':info.st_size,'mode':stat.S_IMODE(info.st_mode),'uid':info.st_uid,'gid':info.st_gid,'nlink':1}

    def test_scripted_closed_binding_returns_actual_complete_version_shape_without_process(self):
        with patch('subprocess.Popen',side_effect=AssertionError('artifact read must not execute')):
            actual=artifacts.qualified_inputs(self.environment)
        self.assertEqual(actual['engine'],self.engine)
        self.assertEqual(set(actual['engine']),artifacts.VERSION_FIELDS)
        self.assertIs(actual['runtime_approved'],False)

    def test_missing_foreign_optin_and_cli_refuse_without_discovery(self):
        original=artifacts._read
        def only_profile(record):
            self.assertEqual(record['path'],str(self.path),'unselected external artifact read')
            return original(record)
        for environment in ({},{**self.environment,'CF_PLAN_ENGINE':'/foreign'},
                            {**self.environment,'CF_PREFERENCES_UPDATE_STOCK_COMPONENT':'true'}):
            with self.subTest(environment=environment), patch.object(artifacts,'_read',side_effect=only_profile) as read:
                with self.assertRaises(AssertionError):artifacts.qualified_inputs(environment)
                self.assertEqual([call.args[0]['path'] for call in read.call_args_list],[str(self.path)])

    def test_actual_file_bytes_mode_links_symlink_and_foreign_expected_owner_refuse(self):
        path=Path(self.inputs['cli']['path']);original=path.read_bytes()
        for injury in ('bytes','mode','links','symlink','owner'):
            with self.subTest(injury=injury):
                saved=copy.deepcopy(self.inputs['cli'])
                if injury=='bytes':path.chmod(0o600);path.write_bytes(original+b'foreign');path.chmod(0o555)
                elif injury=='mode':path.chmod(0o755)
                elif injury=='links':(self.root/'alias').hardlink_to(path)
                elif injury=='symlink':path.rename(self.root/'target');path.symlink_to(self.root/'target')
                else:self.inputs['cli']['uid']+=1;self.save()
                with self.assertRaises((AssertionError,OSError)):artifacts.qualified_inputs(self.environment)
                if injury=='symlink':path.unlink();(self.root/'target').rename(path)
                if injury=='links':(self.root/'alias').unlink()
                path.chmod(0o600);path.write_bytes(original);path.chmod(0o555)
                self.inputs['cli']=saved;self.save()

    def test_receipt_and_full_version_shape_are_strict_after_rebinding_scripted_hashes(self):
        original=json.loads(Path(self.inputs['receipt']['path']).read_bytes())
        for injury in ('missing','extra','commit','fingerprint','binary','flags','compiler','archive'):
            with self.subTest(injury=injury):
                changed=copy.deepcopy(original)
                if injury=='missing':changed.pop('producer_sha256')
                elif injury=='extra':changed['dirty']='false'
                elif injury=='commit':changed['commit']='0'*40
                elif injury=='fingerprint':changed['source_fingerprint']='0'*64
                elif injury=='binary':changed['binary_sha256']='0'*64
                elif injury=='flags':changed['flags']+=' -X foreign=true'
                elif injury=='compiler':changed['compiler']['settings']['GOVERSION']='foreign'
                else:changed['archive_verified_before_after']=1
                self.write('receipt',changed);self.save()
                with self.assertRaises(AssertionError):artifacts.qualified_inputs(self.environment)
        self.write('receipt',original);self.save()
        for field in ('arch','os','go'):
            saved=self.engine.pop(field);self.save()
            with self.assertRaises(AssertionError):artifacts.qualified_inputs(self.environment)
            self.engine[field]=saved
        self.save()

    def test_source_tuple_build_result_and_review_crossjoins_refuse_foreign_data(self):
        for role,key,bad in (('tuple','commit','foreign'),('source','tree','foreign'),
                ('output_packet','compile_completed',False),('common_returncode','returncode',1),
                ('independent_review','finding_count',1),('completed','runtime_authorized',True)):
            with self.subTest(role=role):
                if role=='source':
                    old=self.source[key];self.source[key]=bad;self.save()
                    with self.assertRaises(AssertionError):artifacts.qualified_inputs(self.environment)
                    self.source[key]=old;self.save();continue
                original=json.loads(Path(self.inputs[role]['path']).read_bytes())
                changed=copy.deepcopy(original);changed[key]=bad
                self.write(role,changed);self.save()
                with self.assertRaises(AssertionError):artifacts.qualified_inputs(self.environment)
                self.write(role,original);self.save()

    def test_malformed_duplicate_and_missing_artifact_never_become_runtime_authority(self):
        original=self.path.read_bytes()
        for raw in (b'{',original.replace(b'"runtime_approved": false',b'"runtime_approved": false,"runtime_approved": false')):
            self.path.write_bytes(raw)
            with self.assertRaises((AssertionError,ValueError)):artifacts.qualified_inputs(self.environment)
        self.path.write_bytes(original)
        Path(self.inputs['source_archive']['path']).unlink()
        with self.assertRaises(FileNotFoundError):artifacts.qualified_inputs(self.environment)

    def test_actual_replacement_after_held_read_refuses_before_binding_returns(self):
        decoder=artifacts._json
        for role in ('profile','receipt'):
            path=self.path if role=='profile' else Path(self.inputs[role]['path'])
            original=path.read_bytes();injured=False
            def replace(raw):
                nonlocal injured
                value=decoder(raw)
                if raw==original and not injured:
                    path.rename(self.root/(role+'-original'))
                    path.write_bytes(b'actual foreign replacement');path.chmod(0o600)
                    injured=True
                return value
            with self.subTest(role=role),patch.object(artifacts,'_json',side_effect=replace):
                with self.assertRaises(AssertionError):artifacts.qualified_inputs(self.environment)
            self.assertTrue(injured)
            self.assertEqual(path.read_bytes(),b'actual foreign replacement')
            path.unlink();(self.root/(role+'-original')).rename(path)


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'),'requires explicitly selected genuine stock CLI bytes')
class GenuineStockArtifact(unittest.TestCase):
    def test_actual_stock_tuple_receipt_source_and_full_version_join_without_execution(self):
        with patch('subprocess.Popen',side_effect=AssertionError('no CLI execution')):
            actual=artifacts.qualified_inputs({**os.environ,'CF_PREFERENCES_UPDATE_STOCK_COMPONENT':'1'})
        self.assertEqual(actual['engine']['commit'],'4e162b2b2f6954e79e616fda516a5dc030827089')
        self.assertIs(actual['runtime_approved'],False)
