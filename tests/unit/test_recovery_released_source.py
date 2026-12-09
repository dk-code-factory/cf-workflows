"""Actual tagged release generates state before the current upgrade/restore API.

The release already uses schema3. This proves a real source/release transition;
it does not relabel hand-written legacy SQL as an old released schema.
"""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import dk_pr_fix as helper_imports  # noqa: F401 (original installed helper imports)
from cf_workflows import admission,dk_pr_fix,recovery

ROOT=Path(__file__).resolve().parents[2]
RELEASE='11221e7563d3cd4713140d7cf98de5646dbfb19e'
TAG='v0.1.0-dev'
SEED=ROOT/'tests/fixtures/recovery_release/seed.py'


def rows(path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        schema=db.execute('PRAGMA user_version').fetchone()[0]
        names=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return schema,{name:[list(row) for row in db.execute('SELECT * FROM "'+name+'" ORDER BY rowid')] for name in names}


class ReleasedSourceUpgrade(unittest.TestCase):
    def test_real_old_release_state_preserves_original_budgets_unknown_effects_and_preupgrade_restore(self):
        with tempfile.TemporaryDirectory(prefix='released-source-recovery-') as temporary:
            base=Path(temporary);old=base/'old source';old.mkdir()
            # CI checkouts can be shallow: the exact tagged archive is a closed
            # fixture, with no history discovery or network during this test.
            manifest=json.loads((SEED.parent/'manifest.json').read_text())
            tagged=manifest['tag_object_contents'].encode()
            self.assertEqual(hashlib.sha1(b'tag '+str(len(tagged)).encode()+b'\0'+tagged).hexdigest(),
                             manifest['tag_object'])
            self.assertEqual(tagged.splitlines()[:3],
                             [b'object '+RELEASE.encode(),b'type commit',b'tag '+TAG.encode()])
            fixed=SEED.parent/manifest['archive']['path']
            self.assertEqual(fixed.name,'v0.1.0-dev-11221e7.tar')
            self.assertEqual(fixed.stat().st_size,manifest['archive']['bytes'])
            self.assertEqual(hashlib.sha256(fixed.read_bytes()).hexdigest(),manifest['archive']['sha256'])
            with fixed.open('rb') as stream:
                resolved=subprocess.run(['git','get-tar-commit-id'],stdin=stream,check=True,
                    capture_output=True,text=True,timeout=5).stdout.strip()
            self.assertEqual(resolved,RELEASE)
            archive=base/'released.tar'
            subprocess.run([sys.executable,'-I','-B','-c',
                'import shutil,sys; shutil.copyfile(sys.argv[1],sys.argv[2])',str(fixed),str(archive)],
                check=True,timeout=10)
            self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(),manifest['archive']['sha256'])
            with tarfile.open(archive) as source:
                members={}
                for member in source.getmembers():
                    self.assertTrue(member.isfile() or member.isdir())
                    self.assertNotIn(member.name,members)
                    members[member.name]={'mode':member.mode,'kind':'file' if member.isfile() else 'directory',
                        'bytes':member.size,'sha256':hashlib.sha256(source.extractfile(member).read()).hexdigest()
                        if member.isfile() else None}
                self.assertEqual(members,manifest['archive']['members'])
                source.extractall(old,filter='data')
            self.assertEqual(manifest['commit'],RELEASE)
            for name,digest in manifest['files'].items():
                self.assertEqual(hashlib.sha256((old/name).read_bytes()).hexdigest(),digest,name)
            for name,digest in manifest['source_files'].items():
                self.assertEqual(hashlib.sha256((ROOT/name).read_bytes()).hexdigest(),digest,name)
            previous=old/'cf_workflows/workflows/dk-pr-fix'
            self.assertEqual(recovery.installation(previous)['version'],'0.1.0-dev')
            home=base/'state';namespace=home/'cf-workflows/repositories'/('0'*32);namespace.mkdir(parents=True)
            (namespace/dk_pr_fix.STATE_MARKER).write_bytes(admission.canonical({'format':dk_pr_fix.STATE_FORMAT}))
            workspace=base/'target';workspace.mkdir();receipt=base/'old producer receipt.json'
            result=subprocess.run([sys.executable,'-I','-B',str(SEED),str(old),str(home),str(namespace),str(workspace),str(receipt)],
                env={'PATH':os.defpath,'HOME':str(base/'home')},capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            produced=json.loads(receipt.read_text());self.assertEqual(produced['source_schema_version'],3)
            ledger=namespace/'runs'/(hashlib.sha256(b'released-original').hexdigest()+'.sqlite')
            original=rows(ledger)
            self.assertEqual(original[0],3)
            self.assertEqual([r[3] for r in original[1]['publication_intents']],['applied','pending'])
            with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}):
                journal=recovery.upgrade(home)
            self.assertEqual(journal['from'],recovery.installation(previous))
            self.assertEqual(journal['to'],recovery.installation())
            self.assertNotEqual(journal['from']['closure'],journal['to']['closure'])
            self.assertEqual(journal['status'],'applied');self.assertEqual(rows(ledger),original)
            backup=home/'cf-workflows'/journal['backup']
            before={str(p.relative_to(backup)):hashlib.sha256(p.read_bytes()).hexdigest() for p in backup.rglob('*') if p.is_file()}
            self.assertEqual(recovery.upgrade(home),journal)
            self.assertEqual({str(p.relative_to(backup)):hashlib.sha256(p.read_bytes()).hexdigest() for p in backup.rglob('*') if p.is_file()},before)
            with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}):
                from prfix.core import Ledger
                with Ledger(workspace,'released-original') as current:
                    self.assertEqual(current.reserve('review_cycles','original-review',1),1)
                    self.assertEqual(current.deadline('ci:original',86400,start=900),220)
                    self.assertEqual(current.granted('review_cycles'),1)
            self.assertEqual(rows(ledger),original,'reopening cannot refill budgets or settle pending publication')
            restored=base/'restored home';report=recovery.restore(backup,restored)
            recovered=restored/'cf-workflows/repositories'/('0'*32)/'runs'/ledger.name
            self.assertEqual(rows(recovered),original)
            self.assertTrue(any(item['publications'] for item in report['runs'].values()))
            self.assertEqual(produced['dispatched'],2)
