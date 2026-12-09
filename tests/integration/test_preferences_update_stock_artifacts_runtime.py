"""Tests that require the real agent-workflow engine."""
from test_preferences_update_stock_artifacts import *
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
import test_preferences_update_stock_artifacts as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'),'requires explicitly selected genuine stock CLI bytes')
class GenuineStockArtifact(unittest.TestCase):
    def test_actual_stock_tuple_receipt_source_and_full_version_join_without_execution(self):
        with patch('subprocess.Popen',side_effect=AssertionError('no CLI execution')):
            actual=artifacts.qualified_inputs({**os.environ,'CF_PREFERENCES_UPDATE_STOCK_COMPONENT':'1'})
        self.assertEqual(actual['engine']['commit'],'4e162b2b2f6954e79e616fda516a5dc030827089')
        self.assertIs(actual['runtime_approved'],False)
