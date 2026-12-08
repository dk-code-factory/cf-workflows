"""The original native-report producer uses a literal acquired source port."""
import hashlib
import unittest
from unittest.mock import Mock

from tests.fixtures.main_workflow.reports import report


class ReviewReportRules(unittest.TestCase):
    def test_original_native_no_findings_reports_have_no_mutation_or_publication(self):
        raw = b'Read original evidence.\n'
        source = Mock(spec=['read_bytes'])
        source.read_bytes.return_value = raw
        workspace = Mock(spec=['__truediv__'])
        workspace.__truediv__ = Mock(return_value=source)
        for kind in ('inspection', 'review', 'verification'):
            with self.subTest(kind=kind):
                result = report({'task': {'kind': kind, 'checklist': []}}, workspace)
                self.assertTrue(result['complete'])
                self.assertEqual(result['findings'], [])
                self.assertEqual(result['operations'], [])
                self.assertEqual(result['changes'], [])
                self.assertEqual(result['evidence'], [{'id': 'source', 'path': 'AGENTS.md',
                    'sha256': hashlib.sha256(raw).hexdigest()}])
        self.assertEqual(workspace.__truediv__.call_count, 3)
        for call in workspace.__truediv__.call_args_list:
            self.assertEqual(call.args, ('AGENTS.md',))
        self.assertEqual(source.read_bytes.call_count, 3)
