"""The default leaf receipt formatter is independent of disk and cleanup."""
import contextlib
import io
import json
import unittest
from tests.installed_session_component import Leaf


class ReceiptFormatting(unittest.TestCase):
    def test_default_leaf_marker_and_full_json_remain_exact(self):
        leaf = Leaf.__new__(Leaf)
        leaf.receipt = {'full': ['original', {'body': 'retained'}]}
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            leaf._emit_cleanup_receipt()
        self.assertEqual(output.getvalue(),
            'INSTALLED_LEAF_RECEIPT ' + json.dumps(leaf.receipt, sort_keys=True) + '\n')
        self.assertEqual(json.loads(output.getvalue().split('INSTALLED_LEAF_RECEIPT ', 1)[1]), leaf.receipt)
