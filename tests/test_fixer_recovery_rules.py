"""Recovery witness value/association rules using explicit filesystem and SQL read ports."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
from types import SimpleNamespace
import unittest
from urllib.request import pathname2url  # Preload Path.as_uri's lazy codec.
from unittest.mock import Mock, patch

from cf_workflows import admission, dk_pr_fix, recovery

ROOT=Path('/unit/fixer-recovery/repositories/'+'a'*32)
UID=os.getuid()


class MemoryPath:
    """Lexical path operations with explicit directory metadata reads."""
    def __init__(self, value):
        self.path = Path(value)

    def __fspath__(self):
        return str(self.path)

    def __str__(self):
        return str(self.path)

    def __eq__(self, other):
        return self.path == Path(other)

    def __hash__(self):
        return hash(self.path)

    def __truediv__(self, value):
        return MemoryPath(self.path / value)

    def absolute(self):
        return MemoryPath(self.path.absolute())

    @property
    def parents(self):
        return [MemoryPath(parent) for parent in self.path.parents]

    @property
    def parent(self):
        return MemoryPath(self.path.parent)

    @property
    def name(self):
        return self.path.name

    @property
    def stem(self):
        return self.path.stem

    def as_uri(self):
        return self.path.as_uri()

    def lstat(self):
        if self.path not in (ROOT, ROOT / 'ordinary-empty-fix'):
            raise AssertionError('unexpected metadata read: ' + str(self))
        return SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=UID)

    def is_symlink(self):
        return False


def recovery_values():
    task={'id':'finding_fix','kind':'fix','definition':'fixer','writes':True,'required':True}
    snapshot={'local_head':'1'*40,'local_tree':'2'*40,'diff':'3'*64,'status_fingerprint':'4'*64}
    assignment={'format':dk_pr_fix.STATE_FORMAT,'claim':'claim_'+'5'*64,'task':task,
        'findings':[],'verified_existing_fixes':{},'payload':{},'invocation':0,'snapshot':snapshot}
    plan={'format':dk_pr_fix.STATE_FORMAT,'mode':'fix','logical_run':'run-original','tasks':[task]}
    witness={'version':1,'kind':'cf-ordinary-empty-fix-original-v1','logical_run':'run-original',
        'claim':assignment['claim'],'task':'finding_fix','plan':'artifacts/'+admission.digest(plan)+'.json',
        'capsule_key':'6'*64,'input_identity':'7'*64,'assignment_sha256':admission.digest(assignment),
        'original':{'head':snapshot['local_head'],'head_tree':'8'*40,'index_sha256':'9'*64,'index_size':123,
            'local_tree':snapshot['local_tree'],'diff':snapshot['diff'],'status_fingerprint':snapshot['status_fingerprint']}}
    receipt={'writer_original':copy.deepcopy(witness),'kind':'cf-ordinary-baseline-claimed-v1','execution_authority':'none',
        'ordinary_inputs':{'key':witness['capsule_key'],'input_identity':witness['input_identity']},
        'projection':{'original_call':{'plan':witness['plan'],'task_input':assignment}},
        'result':{'claim':assignment['claim'],'invoke':True,'task_input':assignment}}
    return witness,plan,assignment,receipt


class FixerRecoveryRules(unittest.TestCase):
    def setUp(self):
        self.witness,self.plan,self.assignment,self.receipt=recovery_values()
        self.path=ROOT/'ordinary-empty-fix'/(admission.digest(['run-original',self.witness['claim']])+'.json')
        self.raw=admission.canonical(self.witness)
        self.plan_ref=self.witness['plan'];self.assignment_ref='artifacts/'+self.witness['assignment_sha256']+'.json'
        self.receipt_ref='artifacts/'+admission.digest(self.receipt)+'.json'
        self.database=ROOT/'runs'/(hashlib.sha256(b'run-original').hexdigest()+'.sqlite')
        self.present={ROOT/self.plan_ref,ROOT/self.assignment_ref,self.database}
        self.artifacts={self.plan_ref:self.plan,self.assignment_ref:self.assignment,self.receipt_ref:self.receipt}
        self.claim_row=('finding_fix',self.assignment_ref);self.rows=[(self.receipt_ref,)]
        db=Mock(spec=['execute','close'])
        def execute(sql,parameters=()):
            if sql=='SELECT id FROM groups':return [('run-original',)]
            if sql=="SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'":
                return SimpleNamespace(fetchone=lambda:(1,))
            if sql=="SELECT id,kind,input,state,result FROM operations WHERE kind IN ('issue_prepare_binding','drafting_prepare_binding')":
                return SimpleNamespace(fetchall=lambda:[])
            if sql=='SELECT task,assignment FROM claims WHERE id=?':
                self.assertEqual(parameters,(self.witness['claim'],));return SimpleNamespace(fetchone=lambda:self.claim_row)
            if sql=="SELECT result FROM operations WHERE kind='ordinary-baseline-claim-v1' AND state='complete'":
                return SimpleNamespace(fetchall=lambda:self.rows)
            raise AssertionError('unexpected SQL: '+sql)
        db.execute.side_effect=execute;self.db=db
        self.connect=Mock(return_value=db)
        def content(namespace,relative,mode,limit):
            self.assertEqual((namespace,relative,mode,limit),(ROOT,'ordinary-empty-fix/'+self.path.name,0o600,1<<20))
            return self.raw
        def artifact(namespace,reference):
            self.assertEqual(namespace,ROOT)
            if reference not in self.artifacts:raise AssertionError('unexpected artifact reference: '+reference)
            return copy.deepcopy(self.artifacts[reference])
        for target,name,value in ((recovery,'Path',MemoryPath),
                (recovery,'os',SimpleNamespace(getuid=lambda:UID,path=SimpleNamespace(lexists=lambda path:Path(path) in self.present))),
                (recovery,'sqlite3',SimpleNamespace(connect=self.connect,Error=sqlite3.Error))):
            port=patch.object(target,name,value);port.start();self.addCleanup(port.stop)
        for target,name,reader in ((recovery.installed_recovery.installed_selected_state,'_content',content),
                (recovery,'_issue_plan',artifact)):
            port=patch.object(target,name,side_effect=reader);port.start();self.addCleanup(port.stop)

    def validate(self):
        recovery.check_file(self.path,'ordinary_empty_fix')

    def test_exact_schema_filename_and_index_fields_refuse_even_when_rehashed(self):
        self.validate()
        for injury in ('version-bool','extra','claim','capsule','input','assignment','plan','index','size-bool','head','task','canonical'):
            changed=copy.deepcopy(self.witness)
            if injury=='version-bool':changed['version']=True
            elif injury=='extra':changed['foreign']=True
            elif injury=='claim':changed['claim']='claim_'+'0'*64
            elif injury=='capsule':changed['capsule_key']='0'*64
            elif injury=='input':changed['input_identity']='0'*64
            elif injury=='assignment':changed['assignment_sha256']='0'*64
            elif injury=='plan':changed['plan']='artifacts/'+'0'*64+'.json'
            elif injury=='index':changed['original']['index_sha256']='bad'
            elif injury=='size-bool':changed['original']['index_size']=True
            elif injury=='head':changed['original']['head']='bad'
            elif injury=='task':changed['task']='other'
            self.raw=json.dumps(changed).encode() if injury=='canonical' else admission.canonical(changed)
            with self.subTest(injury=injury),self.assertRaises(recovery.RecoveryError):self.validate()
        self.raw=admission.canonical(self.witness);self.validate()

    def test_missing_historical_plan_assignment_or_ledger_remains_missing_without_repair(self):
        for present in (set(),{ROOT/self.plan_ref},{ROOT/self.assignment_ref}):
            self.present=present;self.validate()
        self.connect.assert_not_called()

    def test_original_plan_task_assignment_snapshot_and_claim_receipt_must_agree(self):
        self.validate()
        for injury in ('mode','task','assignment','snapshot','receipt','ambiguous','claim-row'):
            plan=copy.deepcopy(self.plan);assignment=copy.deepcopy(self.assignment);receipt=copy.deepcopy(self.receipt)
            self.rows=[(self.receipt_ref,)];self.claim_row=('finding_fix',self.assignment_ref)
            if injury=='mode':plan['mode']='review'
            elif injury=='task':plan['tasks'][0]['agent']={}
            elif injury=='assignment':assignment['findings']=[{'id':'foreign'}]
            elif injury=='snapshot':assignment['snapshot']['local_head']='0'*40
            elif injury=='receipt':receipt['execution_authority']='dispatch'
            elif injury=='ambiguous':self.rows=[(self.receipt_ref,),(self.receipt_ref,)]
            else:self.claim_row=('foreign',self.assignment_ref)
            self.artifacts={self.plan_ref:plan,self.assignment_ref:assignment,self.receipt_ref:receipt}
            with self.subTest(injury=injury),self.assertRaises(recovery.RecoveryError):self.validate()
        self.db.close.assert_called()

    def test_other_json_namespace_is_still_refused(self):
        valid='repositories/'+'a'*32+'/ordinary-empty-fix/'+self.path.name
        self.assertEqual(recovery.classify(valid),('file','ordinary_empty_fix'))
        for relative in ('repositories/'+'a'*32+'/ordinary-empty-fix/other.json',
                         'repositories/'+'a'*32+'/ordinary-empty-fix/deeper/'+'b'*64+'.json',
                         'repositories/'+'a'*32+'/other-writer/'+'b'*64+'.json'):
            with self.assertRaises(recovery.RecoveryError):recovery.classify(relative)
