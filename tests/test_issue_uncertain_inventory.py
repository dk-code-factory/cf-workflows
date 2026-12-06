"""Actual SQLite BLOB inventory writing; no engine/action/session authority."""
import ast
import base64
from contextlib import closing
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from tests import issue_uncertain_absent_runtime as fixed

class UncertainInventory(unittest.TestCase):
    def test_actual_scope_SQLite_BLOB_reaches_original_inventory_writer_losslessly(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);path=root/'real-scope.sqlite'
            # Exact captured E613 scope table shape. The record is a SQLite
            # BLOB even when its bytes happen to encode JSON. Include a second
            # non-UTF8 BLOB to prove evidence does not reinterpret payloads.
            with closing(sqlite3.connect(path)) as db:
                db.execute('CREATE TABLE runs(id TEXT PRIMARY KEY)')
                db.execute('CREATE TABLE native_handle_scopes(id TEXT PRIMARY KEY,root_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,record BLOB NOT NULL)')
                db.execute('INSERT INTO runs VALUES(?)',('owned-original-root',))
                raw=b'{"version":1,"original":"fence","joined":true}\n'
                foreign_bytes=b'\x00\xff\xfe\x80raw\n\x00'
                db.executemany('INSERT INTO native_handle_scopes VALUES(?,?,?)',[
                    ('actual-scope','owned-original-root',sqlite3.Binary(raw)),
                    ('binary-evidence','owned-original-root',sqlite3.Binary(foreign_bytes))]);db.commit()
                db.row_factory=sqlite3.Row;rows=[dict(row) for row in db.execute('SELECT * FROM native_handle_scopes ORDER BY id')]
            before=copy.deepcopy(rows)
            value={'kind':'historical-observation-no-authority','root':{'id':'owned-original-root'},
                'dispose_action':{'state':'admitted','attempt':1},'native_handles':{'finalized':True},
                'native_attempts':[{'id':'retained-native'}],'messages':[{'status':'succeeded'}],
                'workers':[{'status':'closed'}],'scope_fences':rows,
                'worker_fences':[{'scope_id':'actual-scope','worker_id':'original-worker','generation':1}]}
            output=root/'actual original injury inventory.json'
            fixed._write_original_injury_inventory(output,value)
            observed=json.loads(output.read_bytes())
            self.assertEqual({k:v for k,v in observed.items() if k!='scope_fences'},
                {k:v for k,v in value.items() if k!='scope_fences'})
            self.assertEqual(rows,before)
            for source,record in zip(rows,observed['scope_fences'],strict=True):
                self.assertEqual({k:v for k,v in record.items() if k!='record'},
                    {k:v for k,v in source.items() if k!='record'})
                blob=record['record'];self.assertEqual(set(blob),{'kind','data','size','sha256'})
                self.assertEqual(blob['kind'],'sqlite-blob-base64-v1')
                self.assertEqual(base64.b64decode(blob['data'],validate=True),source['record'])
                self.assertEqual(blob['size'],len(source['record']))
                self.assertEqual(blob['sha256'],hashlib.sha256(source['record']).hexdigest())
            # Ensure the repaired writer is the actual call at the previously
            # failing point, not a standalone codec disconnected from runtime.
            tree=ast.parse(Path(fixed.__file__).read_text())
            calls=[node for node in ast.walk(tree) if isinstance(node,ast.Call) and
                isinstance(node.func,ast.Name) and node.func.id=='_write_original_injury_inventory']
            self.assertEqual(len(calls),1)
            self.assertEqual(calls[0].args[0].right.value,'actual original injury inventory.json')
            fields={key.value:value for key,value in zip(calls[0].args[1].keys,calls[0].args[1].values)}
            self.assertEqual(ast.unparse(fields['scope_fences']),"first['native_handle_scopes']")
            self.assertEqual(ast.unparse(fields['worker_fences']),"first['native_handle_workers']")

    def test_non_BLOB_scope_record_refuses_without_losing_or_publishing_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            target=Path(temporary)/'actual original injury inventory.json'
            for raw in (None,'already-decoded',{'invented':'JSON'},bytearray(b'not-original-type')):
                with self.subTest(type=type(raw).__name__),self.assertRaisesRegex(ValueError,'SQLite BLOB'):
                    fixed._write_original_injury_inventory(target,{'scope_fences':[{'id':'scope','record':raw}]})
                self.assertFalse(target.exists())
