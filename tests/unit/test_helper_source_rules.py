"""Captured codec selection uses literal bytes and has no filesystem boundary."""
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

from cf_workflows import helper_sources


class CapturedCodecs(unittest.TestCase):
    def test_retained_bytes_are_selected_without_a_filesystem_read(self):
        module = types.ModuleType('cf_workflows._retained_helper_sources')
        module.SOURCES = {'alignment': b'alignment', 'alternatives': b'alternatives',
                          'issue_original': b'original', 'issue_restore': b'restore', 'persistence': b'persistence'}
        with patch.object(helper_sources, '__file__', 'captured:host/cf_workflows/helper_sources.py'), \
                patch.dict(sys.modules, {module.__name__: module}), \
                patch.object(Path, 'read_bytes', side_effect=AssertionError('unexpected source read')):
            for name, raw in module.SOURCES.items():
                self.assertEqual(helper_sources.read(name, '/absent'), raw)
            with self.assertRaisesRegex(ValueError, 'unsupported'):
                helper_sources.read('action', '/absent')
            module.SOURCES['extra'] = b''
            with self.assertRaisesRegex(ValueError, 'closure differs'):
                helper_sources.read('issue_original', '/absent')
