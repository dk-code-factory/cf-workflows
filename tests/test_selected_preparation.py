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

    def test_foreign_original_inputs_refuse_before_compilation_or_state(self):
        for injury in ('request','controls','task','model-control'):
            request=copy.deepcopy(self.prepared['state']['request_document'])
            controls=copy.deepcopy(self.controls);task=self.task
            if injury=='request':request['instructions']+=' foreign'
            elif injury=='controls':controls['turns']+=1
            elif injury=='task':task='foreign'
            else:controls['reviewers']=[{'task':'review','agent':{'model':'foreign'}}]
            port=ControlledReader.port(self,operation='prepare');calls=[]
            def rpc(descriptor,query,end):
                calls.append((query['operation'],end))
                if query['operation']=='get_current_run':return copy.deepcopy(self.proof['current_run'])
                self.assertEqual(query['operation'],'get_current_source_closure_v1')
                return copy.deepcopy(self.proof)
            with self.subTest(injury=injury),patch.object(self.rc,'_rpc',side_effect=rpc), \
                    patch.object(self.prepare.prepare,'prepare',side_effect=AssertionError('compiler before original input binding')):
                with self.assertRaises(self.rc.RuntimeUnavailable):
                    self.prepare.prepare_initial(port,self.fixture.repo,request,controls,task=task,payload={},
                        provider=object(),_actions_root=self.actions)
            self.assertEqual([row[0] for row in calls],['get_current_run','get_current_source_closure_v1'])
            self.assertEqual(len({row[1] for row in calls}),1)

    def test_missing_original_deadline_and_foreign_operation_refuse_before_rpc(self):
        for carried,operation in ((False,'prepare'),(True,'claim')):
            with self.subTest(carried=carried,operation=operation), \
                    patch.object(self.rc,'_rpc',side_effect=AssertionError('RPC before original deadline/prepare occurrence')):
                with self.assertRaises(self.rc.RuntimeUnavailable):
                    self.prepare.prepare_initial(ControlledReader.port(self,carried=carried,operation=operation),
                        self.fixture.repo,self.prepared['state']['request_document'],self.controls,task=self.task,
                        payload={},provider=object(),_actions_root=self.actions)

    def test_prepared_candidate_and_read_context_require_internal_seals(self):
        with self.assertRaises(ValueError):self.prepare.SelectedPreparedInitial({},object())
        with self.assertRaises(ValueError):self.module._SelectedRead(object(),0,{}, {},{}, {},{}, [])
        with self.assertRaises(ValueError):self.module.SelectedInitialEvidence({}, {}, {})
