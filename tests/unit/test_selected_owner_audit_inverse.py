"""Frozen selected-owner audit bytes and seams, independent of live sources."""
import ast
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import selected_owner_audit_inverse as inverse


class SelectedOwnerAuditInverse(unittest.TestCase):
    def test_original_two_seam_relation_restores_exact_f327_source_and_ast(self):
        row=json.loads(inverse.MANIFEST.read_bytes())['current_audit']
        selected=inverse.selected_owner_source()
        self.assertEqual(len(selected),48311)
        self.assertEqual(hashlib.sha256(selected).hexdigest(),inverse.SELECTED_SHA256)
        self.assertEqual(row['current_owner_commit'],'4b882a6156ef469631aad66845d2808d4bd69576')
        self.assertEqual([(c['start'],c['stop'])for c in row['changes']],[(464,467),(486,510)])
        restored=inverse.restore_current_audit(inverse.PATH,selected)
        self.assertEqual(restored,row['original_source'].encode())
        self.assertEqual(hashlib.sha256(restored).hexdigest(),inverse.ORIGINAL_SHA256)
        self.assertEqual(ast.dump(ast.parse(restored)),ast.dump(ast.parse(row['original_source'])))
        self.assertEqual(inverse.restore_current_audit(inverse.PATH,restored),restored)

    def test_historical_factor_refuses_changed_guard_and_unrelated_statement(self):
        selected=inverse.selected_owner_source()
        changed=selected.replace(b'archive=False,_incomplete=False):',
            b'archive=True,_incomplete=False):',1)
        self.assertNotEqual(changed,selected)
        for injury in (changed,selected+b'\npass\n'):
            with self.assertRaises(ValueError):inverse.restore_current_audit(inverse.PATH,injury)

    def test_historical_factor_refuses_foreign_source_and_path(self):
        selected=inverse.selected_owner_source()
        with self.assertRaises(ValueError):
            inverse.restore_current_audit('cf_workflows/installed_admission.py',selected)
        with self.assertRaises(ValueError):inverse.restore_current_audit(inverse.PATH,b'pass\n')

    def test_historical_factor_refuses_changed_witness(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'witness.json'
            path.write_bytes(inverse.MANIFEST.read_bytes()+b' ')
            with patch.object(inverse,'MANIFEST',path),self.assertRaises(ValueError):
                inverse.selected_owner_source()
