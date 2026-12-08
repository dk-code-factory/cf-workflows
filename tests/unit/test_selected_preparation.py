"""Closed prepare-input/refusal tests; source/socket records are scripted here."""
import copy
import importlib
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from test_selected_source import SelectedSource
from test_retained_source import RetainedReader
from test_controlled_runtime import ControlledReader


class SelectedPreparationGuards(unittest.TestCase):
    def setUp(self):
        fixture=SelectedSource('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        self.fixture=fixture
        self.prepared,self.source,controls,_=fixture.component()
        self.module=importlib.import_module(controls.__package__+'.selected_runtime')
        self.prepare=importlib.import_module(controls.__package__+'.selected_prepare')
        self.rc=self.module.rc
        self.actions=fixture.base/'actions';self.actions.mkdir()
        for name in ('helpers','agents','native.yml'):
            source=self.source/'workflows'/name
            if source.is_dir():shutil.copytree(source,self.actions/name)
            else:shutil.copyfile(source,self.actions/name)
        for path in self.actions.rglob('*'):
            if path.is_file():path.chmod(0o444)
        _,self.proof,_=RetainedReader.proof(self)
        self.contract=self.rc.strict_json((self.source/'workflows/helpers/prfix/selected_control_contract.json').read_bytes())
        self.controls={key:value for key,value in self.contract['inputs'].items() if key!='request' and
            (not key.startswith('supplied_') or key=='supplied_bindings')}
        self.task=next(iter(self.contract['specialization']['bindings']))
