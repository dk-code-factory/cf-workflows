"""The original inventory writer validates SQLite BLOB values before output."""
import base64
import copy
import hashlib
import json
import unittest
from unittest.mock import Mock

from tests import issue_uncertain_absent_runtime as fixed


class BlobInventory(unittest.TestCase):
    def test_non_blob_scope_record_refuses_before_any_output(self):
        target = Mock(spec=['write_text'])
        target.write_text.side_effect = AssertionError('invalid record wrote output')
        for raw in (None, 'already-decoded', {'invented': 'JSON'}, bytearray(b'not-original-type')):
            with self.subTest(value=raw), self.assertRaisesRegex(ValueError, 'SQLite BLOB'):
                fixed._write_original_injury_inventory(target,
                    {'scope_fences': [{'id': 'scope', 'record': raw}]})
        target.write_text.assert_not_called()

    def test_original_blob_bytes_are_encoded_losslessly_without_mutating_records(self):
        raw = b'\x00\xff\xfe\x80raw\n\x00'
        value = {'scope_fences': [{'id': 'scope', 'record': raw}], 'original': ['preserved']}
        before = copy.deepcopy(value)
        target = Mock(spec=['write_text'])
        fixed._write_original_injury_inventory(target, value)
        target.write_text.assert_called_once()
        observed = json.loads(target.write_text.call_args.args[0])
        self.assertEqual(value, before)
        self.assertEqual(observed['original'], value['original'])
        self.assertEqual(observed['scope_fences'], [{'id': 'scope', 'record': {
            'kind': 'sqlite-blob-base64-v1', 'data': base64.b64encode(raw).decode(),
            'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}}])
