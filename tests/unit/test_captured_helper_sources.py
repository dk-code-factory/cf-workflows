"""Finite codecs remain ordinary hash-bound host bytes in captured execution."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from cf_workflows import helper_sources, package, runtime_package


class CapturedHelperSources(unittest.TestCase):
    def test_stage_captures_exact_canonical_codecs_and_memory_reads_need_no_disk(self):
        with tempfile.TemporaryDirectory() as temporary:
            staged=runtime_package.stage(Path(temporary)/'package')
            generated=staged/runtime_package.MODULES/'_retained_helper_sources.py'
            module=types.ModuleType('cf_workflows._retained_helper_sources')
            exec(compile(generated.read_bytes(),'captured:host/cf_workflows/_retained_helper_sources.py','exec'),module.__dict__)
            self.assertEqual(set(module.SOURCES),{'alignment','alternatives','issue_original','issue_restore','persistence'})
            for name in helper_sources.NAMES:
                self.assertEqual(module.SOURCES[name],(package.ROOT/('workflows/helpers/prfix/'+name+'.py')).read_bytes())

    def test_source_library_consumers_import_their_fixed_owned_codecs(self):
        from cf_workflows import alignment, alternatives
        self.assertIs(alignment._R.Ledger, alignment.Ledger)
        self.assertIs(alternatives._procedure()._RECORDS, alignment._R)
