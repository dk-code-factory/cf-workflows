"""Original G1/L acceptance and read-only proof; native delivery alone is SCRIPTED.

No engine, controller, provider, new acceptance database or public run is used.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

import yaml

from test_repository_drafting_lifecycle import RepositoryCase
from prfix import repository_drafting
from prfix.core import Ledger, canonical, digest, ledger_path, read_artifact, state_directory
from cf_workflows import admission, dk_pr_fix, installed_workflows


class OriginalCase(RepositoryCase):
    def finish(self):
        claimed = self.invoke('claim', {'task': self.task_id})['result']['output']
        accepted = self.deliver_native(claimed)
        self.assertTrue(accepted['output']['complete'])
        # Keep the genuine writer open while the real completion operation commits
        # to WAL. The reader must observe that commit, not a copied/main-only DB.
        self.writer = Ledger(self.root, self.plan['logical_run'], None, journal_mode="DELETE")
        self.addCleanup(self.writer.close)
        result = self.invoke('completion')['result']
        self.assertIn('repository_drafting', result['output'])
        # Retain the legacy WAL branch as an explicit original-reader control.
        self.writer.db.execute('PRAGMA journal_mode=WAL')
        self.writer.db.execute('PRAGMA user_version=3')
        self.proof = result['output']['repository_drafting']
        self.assertIsInstance(self.proof, dict)
        selected = self.plan['target']['request']
        self.request_ref = 'requests/' + hashlib.sha256(canonical(selected)).hexdigest() + '.json'
        dk_pr_fix.stage_request({'state': {'namespace': self.state_dir,
            'request': self.request_ref, 'request_document': selected}})
        return claimed, accepted, result

    def read(self, proof=None, reference=None):
        import repository_drafting_read
        payload = {'version':1,'kind':'repository-drafting-reader-v1',
            'request':reference or self.request_ref, 'proof':self.proof if proof is None else proof}
        # Same original piece owner/group physically bounds this finite child;
        # there is no production caller or newly invented runtime allowance.
        child = subprocess.run([sys.executable,'-B',repository_drafting_read.__file__],
            input=canonical(payload),cwd=self.root,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1',
                'GIT_OPTIONAL_LOCKS':'0'},stdout=subprocess.PIPE,stderr=subprocess.PIPE,close_fds=True)
        if child.returncode:
            raise ValueError(child.stderr.decode('utf-8','replace'))
        answer = json.loads(child.stdout)
        self.assertGreaterEqual(answer['landlock_abi'],3)
        self.assertEqual((answer['version'],answer['kind']),(1,'repository-drafting-reader-v1'))
        return answer['result']

    def pins(self):
        base = state_directory(self.root)
        return {str(p.relative_to(base)): (hashlib.sha256(p.read_bytes()).hexdigest(),
            p.stat().st_mode, p.stat().st_ino, p.stat().st_mtime_ns, p.stat().st_ctime_ns)
            for p in base.rglob('*') if p.is_file()}


class OriginalDraftProof(OriginalCase):
    def test_original_completion_proof_reads_only_the_real_current_accepted_draft(self):
        claimed, accepted, result = self.finish()
        expected = {'version': 1, 'kind': 'repository-drafting-public-proof-v1',
            'plan': self.reference, 'completion_operation': result['evidence']['operation'],
            'plan_fingerprint': self.plan['fingerprint'], 'logical_run': self.plan['logical_run'],
            'target_digest': digest(self.plan['target']), 'input_digest': result['output']['input_digest'],
            'reports': [accepted['output']['report']]}
        self.assertEqual(self.proof, expected)
        from cf_workflows import installed_drafting
        self.assertEqual(installed_drafting.check_proof(copy.deepcopy(self.proof)), self.proof)
        before = self.pins()
        # The saved completion is still in committed WAL. No checkpoint is used.
        path = ledger_path(state_directory(self.root), self.plan['logical_run'])
        self.assertGreater(Path(str(path) + '-wal').stat().st_size, 0)
        with patch.object(Ledger, 'transaction', side_effect=AssertionError('reader cannot write')), \
                patch('action.handle', side_effect=AssertionError('reader cannot dispatch')):
            observed = self.read()
        self.assertEqual(observed['local_draft'], read_artifact(self.root, accepted['output']['report'])['report']['deliverables']['draft'])
        self.assertEqual(observed['proof'], expected)
        self.assertEqual([observed[k] for k in ('complete','ready','clean_review','provisional')], [True,False,False,False])
        self.assertEqual(self.pins(), before)
        self.assertTrue(self.invoke('completion', phase='validate_checkpoint', checkpoint=result)['valid'])
        # Optional direct API remains the original L shape, without a public proof.
        self.assertNotIn('repository_drafting', repository_drafting.completion(self.root, self.writer, self.plan))
        for table in ('claims','submissions','accepted_reports'):
            self.assertEqual(self.writer.db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 1)
        self.assertEqual(self.writer.db.execute('SELECT count(*) FROM groups').fetchone()[0], 0)

    def test_default_pr_null_compatibility_and_original_graph_output_expressions(self):
        transport = object.__new__(installed_workflows.MainTransport)
        from cf_workflows.installed_workflow_state import contract
        transport.contract = contract('dk-pr-fix')
        original = {'complete': True, 'ready': True, 'clean_review': True, 'provisional': False}
        self.assertEqual(transport._outputs({'outputs': original}), original)
        self.assertEqual(transport._outputs({'outputs': {**original, 'repository_drafting': None}}), original)
        for value in ({}, False, 1, 'foreign'):
            with self.subTest(non_null=value), self.assertRaises(admission.AdmissionError):
                transport._outputs({'outputs': {**original, 'repository_drafting': value}})
        with self.assertRaises(admission.AdmissionError):
            transport._outputs({'outputs': {**original, 'unknown': None}})
        source = dk_pr_fix.INSTALL / 'workflows'
        main = yaml.safe_load((source/'main.yml').read_text())
        wrapper = yaml.safe_load((source/'commit-message.yml').read_text())
        outputs = main['on']['workflow_call']['outputs']
        self.assertEqual(outputs['repository_drafting']['value'], '${{ jobs.completion.outputs.result.repository_drafting }}')
        self.assertEqual(wrapper['on']['workflow_call']['outputs']['repository_drafting']['value'], '${{ jobs.drafting.outputs.repository_drafting }}')
        self.assertEqual(outputs['complete']['value'], '${{ jobs.completion.outputs.result.complete }}')
        self.assertEqual(set(outputs), {*original, 'repository_drafting'})
        self.assertEqual(wrapper['jobs']['drafting']['with']['entry'], 'dk-commit-message')


class OriginalDraftAssociations(OriginalCase):
    def test_proof_operation_artifact_and_original_native_associations_are_not_replaceable(self):
        claimed, accepted, result = self.finish()
        for key, value in [('version', True), ('kind', 'foreign'), ('plan', accepted['output']['report']),
                ('completion_operation', '0'*64), ('plan_fingerprint', '0'*64),
                ('logical_run', 'foreign'), ('target_digest', '0'*64), ('input_digest', '0'*64),
                ('reports', [self.reference])]:
            with self.subTest(proof=key):
                bad = {**self.proof, key: value}
                with self.assertRaises((ValueError, admission.AdmissionError)):
                    self.read(bad)
        # Mutations affect genuine existing rows only; restore exactly each time.
        for table, column, value in [('operations','kind','coverage'), ('operations','input','0'*64),
                ('operations','state','uncertain'), ('claims','agent','agent_'+'f'*32),
                ('submissions','agent','agent_'+'f'*32), ('accepted_reports','agent','agent_'+'f'*32)]:
            where = 'id=?' if table == 'operations' else '1=1'
            args = (self.proof['completion_operation'],) if table == 'operations' else ()
            old = self.writer.db.execute('SELECT '+column+' FROM '+table+' WHERE '+where, args).fetchall()
            with self.subTest(table=table,column=column):
                try:
                    self.writer.db.execute('UPDATE '+table+' SET '+column+'=? WHERE '+where, (value,*args))
                    with self.assertRaises(ValueError): self.read()
                finally:
                    self.assertEqual(len(old),1)
                    self.writer.db.execute('UPDATE '+table+' SET '+column+'=? WHERE '+where, (old[0][0],*args))
        self.assertTrue(self.read()['complete'])
        completion = state_directory(self.root)/result['evidence']['artifact']
        saved = completion.read_bytes()
        try:
            completion.write_bytes(saved.replace(b'"complete":true', b'"complete":false', 1))
            with self.assertRaises(ValueError): self.read()
        finally: completion.write_bytes(saved)
        self.assertTrue(self.read()['complete'])


    def test_rehashed_original_completion_receipt_cannot_replace_a_boolean_with_an_integer(self):
        self.finish()
        from prfix.core import artifact
        row = self.writer.db.execute('SELECT result FROM operations WHERE id=?',
                                     (self.proof['completion_operation'],)).fetchone()
        original = row['result']
        value = read_artifact(self.root,original)
        self.assertIs(value['result']['output']['complete'],True)
        value['result']['output']['complete'] = 1
        forged = artifact(self.root,value)
        self.writer.db.execute('UPDATE operations SET result=? WHERE id=?',
                               (forged,self.proof['completion_operation']))
        try:
            with self.assertRaisesRegex(ValueError,'original current completion artifact or proof differs'):
                self.read()
        finally:
            self.writer.db.execute('UPDATE operations SET result=? WHERE id=?',
                                   (original,self.proof['completion_operation']))

    def test_current_inputs_missing_original_bytes_and_checkpoint_proof_drift_hold(self):
        claimed, accepted, result = self.finish()
        path = self.root/'new.txt'; saved = path.read_bytes()
        try:
            path.write_bytes(b'foreign raw input')
            with self.assertRaises(ValueError): self.read()
            self.assertFalse(self.invoke('completion',phase='validate_checkpoint',checkpoint=result)['valid'])
        finally: path.write_bytes(saved)
        altered = copy.deepcopy(result);altered['output']['repository_drafting']['input_digest'] = '0'*64
        self.assertFalse(self.invoke('completion',phase='validate_checkpoint',checkpoint=altered)['valid'])
        wrapper = state_directory(self.root)/accepted['output']['report']; held = wrapper.with_suffix('.held')
        wrapper.rename(held)
        try:
            with self.assertRaises((ValueError,FileNotFoundError)): self.read()
        finally: held.rename(wrapper)
        self.assertTrue(self.read()['complete'])


class OriginalDraftReadOnly(OriginalCase):
    def test_unknown_schema_missing_auxiliaries_and_owned_path_injuries_refuse_without_creating_files(self):
        self.finish()
        path = ledger_path(state_directory(self.root), self.plan['logical_run'])
        self.writer.db.execute('CREATE TABLE foreign_schema(value TEXT)')
        with self.assertRaises(ValueError): self.read()
        self.writer.db.execute('DROP TABLE foreign_schema')
        self.writer.db.execute('PRAGMA user_version=99')
        with self.assertRaises(ValueError): self.read()
        self.writer.db.execute('PRAGMA user_version=3')
        self.assertTrue(self.read()['complete'])
        request = state_directory(self.root)/self.request_ref
        data = request.read_bytes(); mode = request.stat().st_mode&0o777
        for injury in ('symlink','hardlink','mode','fifo'):
            held = request.with_suffix('.held');request.rename(held)
            try:
                if injury == 'symlink': request.symlink_to(held)
                if injury == 'hardlink': os.link(held,request)
                if injury == 'mode': request.write_bytes(data);request.chmod(0o666)
                if injury == 'fifo': os.mkfifo(request,0o600)
                with self.subTest(injury=injury), self.assertRaises((ValueError,OSError)): self.read()
            finally:
                request.unlink();held.rename(request);request.chmod(mode)
        self.writer.close()
        self.assertFalse(Path(str(path)+'-wal').exists())
        before = self.pins()
        with self.assertRaisesRegex(ValueError, 'auxiliar'): self.read()
        self.assertEqual(before,self.pins())

    def test_uncommitted_foreign_rows_are_not_read_and_reader_refuses_drift(self):
        self.finish()
        # Genuine completion is committed WAL; this foreign owner is uncommitted
        # and must remain invisible to the read-only original snapshot.
        self.writer.db.execute('BEGIN IMMEDIATE')
        self.writer.db.execute("UPDATE operations SET input=? WHERE kind='drafting_prepare_binding'",('0'*64,))
        try: self.assertTrue(self.read()['complete'])
        finally: self.writer.db.rollback()
        import repository_drafting_read
        original = read_artifact
        def change_after_plan(*args,**kwargs):
            value = original(*args,**kwargs)
            request = state_directory(self.root)/self.request_ref
            request.write_bytes(request.read_bytes()+b' ')
            return value
        with patch.object(repository_drafting_read.core, 'read_artifact', side_effect=change_after_plan):
            with self.assertRaisesRegex(ValueError, 'original state bytes or identity changed during read:.*json'):
                repository_drafting_read.read(self.root,self.request_ref,self.proof)

    def test_actual_child_policy_denies_original_writes_and_creation_but_allows_the_exact_null_sink(self):
        import repository_drafting_read
        paths = [self.root/'code.py', Path(self.state_dir)/'.owned-by-cf-workflows-dk-pr-fix',
                 Path(repository_drafting_read.__file__)]
        before = [(p.read_bytes(),p.stat().st_ino,p.stat().st_mode) for p in paths]
        script = """import errno,json,os,sys
sys.path.insert(0,sys.argv[1])
import repository_drafting_read as reader
abi=reader._kernel_readonly()
refused=[]
for name in sys.argv[2:]:
 try: descriptor=os.open(name,os.O_RDWR)
 except PermissionError: refused.append(name)
 else: os.close(descriptor);raise AssertionError('original write access admitted')
new=sys.argv[2]+'.reader-forbidden-create'
try: descriptor=os.open(new,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
except PermissionError: pass
else: os.close(descriptor);raise AssertionError('original creation admitted')
sink=os.open('/dev/null',os.O_RDWR|os.O_NOFOLLOW)
os.write(sink,b'finite null-sink control');os.close(sink)
print(json.dumps({'abi':abi,'refused':refused,'creation_refused':True,'sink':True}))
"""
        child = subprocess.run([sys.executable,'-B','-c',script,str(Path(repository_drafting_read.__file__).parent),
            *(str(p) for p in paths)],capture_output=True,close_fds=True)
        self.assertEqual(child.returncode,0,child.stderr)
        actual = json.loads(child.stdout)
        self.assertGreaterEqual(actual['abi'],3)
        self.assertEqual(actual['refused'],[str(p) for p in paths])
        self.assertTrue(actual['creation_refused'] and actual['sink'])
        self.assertEqual(before,[(p.read_bytes(),p.stat().st_ino,p.stat().st_mode) for p in paths])
        self.assertFalse(Path(str(paths[0])+'.reader-forbidden-create').exists())
