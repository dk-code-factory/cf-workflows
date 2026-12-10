"""Real saved public-CI material validation with explicit SCRIPTED engine ports."""
import ast
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import admission
from tests.current_ci_5522_component import CurrentCIRuntimeBoundary
from tests.installed_feedback_component import FeedbackBoundary
from tests import public_entry_ci_fixture as fixture
from test_installed_ci import CICase, CIEngine


class NativeCIEngine(CIEngine):
    """The existing pure port renamed to the fixture's native role; no runtime."""
    def inspect_workflow_pure_v1(self, *, workflow):
        value=super().inspect_workflow_pure_v1(workflow=workflow)
        value['selected_role']='native'
        value['identity']=admission.digest({k:v for k,v in value.items() if k!='identity'})
        return value


class CurrentCIMaterialRuntime(unittest.TestCase):
    def setUp(self):
        self.port=CICase();self.addCleanup(self.port.doCleanups);self.port.setUp()
        port=self.port
        port.context['request']['inputs']=fixture.Case('success').public_request()['inputs']
        port.engine=NativeCIEngine(port);port.engine.configured={'selected_role':'native'}
        result=port.dispatch()
        self.assertEqual(result['status'],'complete',result)
        self.saved=json.loads(port.saved_path().read_bytes())
        self.assertEqual(self.saved['configured']['selected_runtime'],'codex-app-server@0.173.0')
        self.temp=tempfile.TemporaryDirectory(prefix='current-ci-materials-');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.bodies={'outer-request.json':json.loads((port.retained/'outer-request.json').read_bytes()),
            'reservation.json':copy.deepcopy(self.saved),'private-request.json':port.private_request(),
            'package-receipt.json':{'identity':copy.deepcopy(self.saved['binding']['identity'])}}
        self.component=CurrentCIRuntimeBoundary.__new__(CurrentCIRuntimeBoundary)
        self.component.case=self;self.component.retained=port.retained;self.component.workspace=port.repo
        self.component.installed=port.install;self.component.request_id=port.context['scope']['request_id']
        self.component.public_fixture=lambda:fixture.Case('success')
        self.component.receipt={'material_captures':[{'directory':str(self.root),
            'records':{name:{'status':'captured'} for name in self.bodies}}]}
        self.save()

    def save(self):
        for name,value in self.bodies.items():
            (self.root/name).write_bytes(admission.canonical(value))

    def test_real_saved_materials_current173_positive_and_old_observer_refusal(self):
        self.assertEqual(self.component.require_materials(),self.saved)
        before=copy.deepcopy(self.bodies)
        with self.assertRaisesRegex(AssertionError,'0.172.0'):
            FeedbackBoundary.require_materials(self.component)
        self.assertEqual(self.bodies,before)
        self.assertEqual(self.port.engine.calls['start'],1)
        self.assertEqual(self.component.require_materials(),self.saved)
        self.assertEqual(self.port.engine.calls['start'],1)

    def test_old172_pair_is_retained_but_private_current_observer_refuses(self):
        saved=self.bodies['reservation.json']
        saved['configured']['selected_runtime']='codex-app-server@0.172.0'
        saved['binding']['pure']['selected_runtime']='codex-app-server@0.172.0'
        self.save()
        # The historical retained validator still admits its original172 data.
        self.assertEqual(FeedbackBoundary.require_materials(self.component),saved)
        with self.assertRaisesRegex(AssertionError,'0.173.0'):
            self.component.require_materials()

    def test_original_saved_scope_shape_capture_and_public_associations_remain_strict(self):
        original=copy.deepcopy(self.bodies)
        for injury in ('shape','scope','configured','package','private','request-inputs','missing-capture'):
            with self.subTest(injury=injury):
                self.bodies=copy.deepcopy(original)
                if injury=='shape':self.bodies['reservation.json']['foreign']=True
                if injury=='scope':self.bodies['reservation.json']['binding']['scope']['request_id']='foreign'
                if injury=='configured':self.bodies['reservation.json']['configured']['identity']='0'*64
                if injury=='package':self.bodies['package-receipt.json']['identity']['digest']='0'*64
                if injury=='private':self.bodies['private-request.json']['instructions']='foreign'
                if injury=='request-inputs':self.bodies['reservation.json']['binding']['request_inputs_digest']='0'*64
                self.save()
                records=self.component.receipt['material_captures'][-1]['records']
                records['reservation.json']['status']='missing' if injury=='missing-capture' else 'captured'
                with self.assertRaises((ValueError,AssertionError)):self.component.require_materials()
                records['reservation.json']['status']='captured'

    def test_private_method_exact_historical_body_inverse_except_one_runtime_literal(self):
        root=Path(__file__).parents[2]
        def method(path,cls):
            tree=ast.parse(path.read_bytes())
            return next(n for c in tree.body if isinstance(c,ast.ClassDef) and c.name==cls
                for n in c.body if isinstance(n,ast.FunctionDef) and n.name=='require_materials')
        old=method(root/'tests/installed_feedback_component.py','FeedbackBoundary')
        new=method(root/'tests/current_ci_5522_component.py','CurrentCIRuntimeBoundary')
        literals=[n for n in ast.walk(new) if isinstance(n,ast.Constant) and n.value=='codex-app-server@0.173.0']
        self.assertEqual(len(literals),1);literals[0].value='codex-app-server@0.172.0'
        self.assertEqual(ast.dump(new,include_attributes=False),ast.dump(old,include_attributes=False))

    def test_nested_setup_failure_restores_environment_and_private_fixture(self):
        before = dict(os.environ)
        nested = CurrentCIMaterialRuntime('test_private_method_exact_historical_body_inverse_except_one_runtime_literal')
        try:
            with patch.object(CIEngine, 'package_identity', side_effect=RuntimeError('capture failed')):
                result = unittest.TestResult()
                nested.run(result)
            self.assertEqual(len(result.errors), 1)
            self.assertIn('capture failed', result.errors[0][1])
            self.assertEqual(dict(os.environ), before)
            self.assertFalse(nested.port.base.exists())
        finally:
            if hasattr(nested, 'port'): nested.port.doCleanups()
