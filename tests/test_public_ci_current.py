"""Finite source, clock and genuine saved-CI records; engine ports are SCRIPTED."""
import ast
import copy
import hashlib
import inspect
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import textwrap
import tokenize
import unittest
from unittest.mock import patch

from cf_workflows import admission
from tests import current_ci_image_component as historical
from tests import public_ci_current as current
from tests import public_entry_ci_fixture as fixture
from tests.installed_feedback_component import FeedbackBoundary
from tests.public_entry_ci_component import CIRuntimeBoundary
from tests.test_installed_ci import CICase, CIEngine


class CurrentCISource(unittest.TestCase):
    def test_current_source_and_four_original_scenarios_remain_closed_and_held(self):
        value=current.source_binding()
        self.assertIsNone(value['actual_artifacts']);self.assertIs(value['runtime_approved'],False)
        self.assertEqual(value['selected_runtime'],'codex-app-server@0.173.0')
        self.assertEqual(value['bounds'],{'work_seconds':45,'foreground_seconds':30,
            'cleanup_seconds':15,'piece_seconds':60})
        self.assertEqual(value['cases'],[['success','codex'],['failure','codex'],
            ['configured-exception','codex'],['success','claude']])
        for name,counts in [('success',(8,64)),('failure',(24,216)),('configured-exception',(8,70))]:
            transcript=fixture.transcript(name)
            self.assertEqual((transcript['execute_helper_count'],transcript['gh_count']),counts)
            self.assertEqual(len(fixture.commands(name)),counts[1])
        literal=fixture.contract()['inputs']
        self.assertEqual(literal['limits']['review_cycles'],5)

    def test_constructor_and_prepare_refuse_before_all_parent_artifact_or_image_effects(self):
        with patch.dict(os.environ,{'CF_PLAN_ENGINE':'/foreign/cli','CF_F03F_BUNDLE':'/foreign/tuple'}), \
                patch.object(historical.CurrentCIRuntimeBoundary,'__init__',
                    side_effect=AssertionError('parent allocated before HOLD'))as parent, \
                patch.object(historical,'current_engine',side_effect=AssertionError('artifact read'))as artifact:
            for name,host in current.CASES:
                with self.subTest(name=name,host=host),self.assertRaisesRegex(ValueError,'runtime HOLD'):
                    current.CurrentCISource(self,name,host)
            parent.assert_not_called();artifact.assert_not_called()
        component=current.CurrentCISource.__new__(current.CurrentCISource)
        with patch.object(historical.CurrentCIRuntimeBoundary,'prepare',
                side_effect=AssertionError('prepare before HOLD'))as parent:
            with self.assertRaisesRegex(ValueError,'runtime HOLD'):component.prepare()
            parent.assert_not_called()
        for name,host in [('failure','claude'),('new','codex'),('success','foreign')]:
            with self.subTest(name=name,host=host),self.assertRaisesRegex(ValueError,'four original'):
                current.CurrentCISource(self,name,host)

    def test_all_original_execution_evidence_permissions_and_cleanup_methods_are_inherited(self):
        for name in ('execute','terminal_evidence','capture_stable','capture_deadline_proof',
                     'finish','dispose_verified_base','retain_full_runtime','witness_schedule',
                     'observe_root','owned_get','start_controller','stop_controller','require_one_root'):
            self.assertIs(getattr(current.CurrentCISource,name),getattr(historical.CurrentCIRuntimeBoundary,name),name)
        self.assertIs(current.CurrentCISource.execute,CIRuntimeBoundary.execute)
        for name,host in current.CASES:
            request=fixture.Case(name).public_request()
            self.assertEqual(request['inputs']['request']['authorizations'],{})
            self.assertEqual(request['inputs']['request'],fixture.contract()['inputs']['request'])
            self.assertEqual(len(fixture.witness_schedule(name)),len(fixture.contract()['witness_schedules']['cases'][name]))

    def test_exact_qualified_carrier_keeps_work_end_separate_from_foreground_and_refuses_expiry(self):
        component=current.CurrentCISource.__new__(current.CurrentCISource)
        component.deadline=45.125;component.receipt={}
        args=('plugin','dispatch','--request-id','same-original')
        with patch.object(current.time,'clock_gettime_ns',return_value=1):
            first=component._dispatch_argv(args,1.,30.)
            later=component._dispatch_argv(args,40.,5.)
            old=historical.CurrentCIRuntimeBoundary._dispatch_argv(component,args,1.,30.)
        self.assertEqual(first,later);self.assertEqual(int(first[3]),45_125_000_000)
        self.assertEqual(int(old[3]),31_000_000_000)
        records=component.receipt['caller_deadline_cli_ingresses']
        self.assertEqual([r['foreground_end_ns']for r in records[:2]],[31_000_000_000,45_000_000_000])
        self.assertEqual([r['timeout_seconds']for r in records[:2]],[30.,5.])
        self.assertEqual(component.deadline,45.125)
        self.assertEqual(component._dispatch_argv(('version',),40.,5.),('version',))
        before=len(records)
        with patch.object(current.time,'clock_gettime_ns',return_value=45_125_000_000):
            with self.assertRaises(TimeoutError):component._dispatch_argv(args,46.,30.)
        self.assertEqual(len(records),before)
        raw=textwrap.dedent(inspect.getsource(current.CurrentCISource._dispatch_argv))
        ignored={tokenize.ENCODING,tokenize.INDENT,tokenize.DEDENT,tokenize.NL,
                 tokenize.NEWLINE,tokenize.COMMENT,tokenize.ENDMARKER}
        proof=[(tokenize.tok_name[t.type],t.string)for t in tokenize.generate_tokens(io.StringIO(raw).readline)
               if t.type not in ignored]
        self.assertEqual(hashlib.sha256(admission.canonical(proof)).hexdigest(),
                         current.source_binding()['work_carrier_tokens_sha256'])

    def test_current_source_drift_missing_and_links_refuse_without_runtime(self):
        value=current.source_binding()
        with tempfile.TemporaryDirectory()as name:
            root=Path(name).resolve()
            for relative in value['source_files']:
                path=root/relative;path.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(current.ROOT/relative,path)
            self.assertEqual(current.source_binding(root),value)
            path=root/'tests/public_entry_ci_component.py';raw=path.read_bytes()
            path.write_bytes(raw+b'\n# changed\n')
            with self.assertRaisesRegex(ValueError,'consumed source differs'):current.source_binding(root)
            path.unlink()
            with self.assertRaises(FileNotFoundError):current.source_binding(root)
            target=root/'foreign.py';target.write_bytes(raw);path.symlink_to(target)
            with self.assertRaisesRegex(ValueError,'canonical regular file'):current.source_binding(root)

    def test_caller_manifest_or_foreign_tuple_cannot_lift_intrinsic_hold(self):
        value=current.source_binding()
        with tempfile.TemporaryDirectory()as name:
            path=Path(name)/'manifest.json';value['actual_artifacts']={'cli':'/foreign'};value['runtime_approved']=True
            path.write_bytes(admission.canonical(value))
            with patch.object(current,'MANIFEST',path):
                with self.assertRaisesRegex(ValueError,'manifest differs'):current.source_binding()
            with patch.object(current,'MANIFEST',path),patch.object(current,'MANIFEST_SHA256',hashlib.sha256(path.read_bytes()).hexdigest()):
                with self.assertRaisesRegex(ValueError,'scope differs'):current.source_binding()
            with patch.object(current,'source_binding',return_value=value):
                with self.assertRaisesRegex(ValueError,'runtime HOLD'):current.require_runtime()

    def test_staged_scripted_hold_changes_only_version_and_keeps_original_scenario_bytes(self):
        for name in fixture.CASES:
            with self.subTest(name=name),tempfile.TemporaryDirectory()as directory:
                component=current.CurrentCISource.__new__(current.CurrentCISource)
                component.workspace=Path(directory).resolve();component.ci_case=name
                component.current_facade=fixture.Case(name)
                (component.workspace/'.fixture-observations').mkdir()
                bridge=component.prepare_provider()
                raw=(fixture.FIXTURE/'hold_codex.py').read_bytes()
                self.assertEqual(bridge.read_bytes().replace(b"VERSION = '0.173.0'",b"VERSION = '0.172.0'"),raw)
                self.assertEqual(bridge.stat().st_mode&0o777,0o700)
                self.assertEqual((component.workspace/'.fixture-observations/scenario.json').read_bytes(),
                    (fixture.SERVICES/(fixture.descriptor(name)+'.descriptor.json')).read_bytes())


class NativeCIEngine(CIEngine):
    """Existing SCRIPTED engine port, no native process or accepted authority."""
    def inspect_workflow_pure_v1(self,*,workflow):
        value=super().inspect_workflow_pure_v1(workflow=workflow)
        value['selected_role']='native'
        value['identity']=admission.digest({k:v for k,v in value.items()if k!='identity'})
        return value


class CurrentCIMaterials(unittest.TestCase):
    def setUp(self):
        self.port=CICase();self.port.setUp();self.addCleanup(self.port.doCleanups)
        port=self.port;port.context['request']['inputs']=fixture.Case('success').public_request()['inputs']
        port.engine=NativeCIEngine(port);port.engine.configured={'selected_role':'native'}
        self.assertEqual(port.dispatch()['status'],'complete')
        self.saved=json.loads(port.saved_path().read_bytes())
        self.assertEqual(self.saved['configured']['selected_runtime'],'codex-app-server@0.173.0')
        self.temp=tempfile.TemporaryDirectory(prefix='ci-current-materials-');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.bodies={'outer-request.json':json.loads((port.retained/'outer-request.json').read_bytes()),
            'reservation.json':copy.deepcopy(self.saved),'private-request.json':port.private_request(),
            'package-receipt.json':{'identity':copy.deepcopy(self.saved['binding']['identity'])}}
        self.component=current.CurrentCISource.__new__(current.CurrentCISource)
        self.component.case=self;self.component.retained=port.retained;self.component.workspace=port.repo
        self.component.installed=port.install;self.component.request_id=port.context['scope']['request_id']
        self.component.public_fixture=lambda:fixture.Case('success')
        self.component.receipt={'material_captures':[{'directory':str(self.root),
            'records':{name:{'status':'captured'}for name in self.bodies}}]}
        self.save()

    def save(self):
        for name,value in self.bodies.items():(self.root/name).write_bytes(admission.canonical(value))

    def test_real_saved_173_materials_pass_while_historical_172_assertion_refuses(self):
        self.assertEqual(self.component.require_materials(),self.saved)
        with self.assertRaisesRegex(AssertionError,'0.172.0'):FeedbackBoundary.require_materials(self.component)
        self.assertEqual(self.port.engine.calls['start'],1)
        self.assertEqual(self.component.require_materials(),self.saved)
        self.assertEqual(self.port.engine.calls['start'],1)

    def test_historical_172_pair_stays_retained_but_current_assertion_refuses(self):
        saved=self.bodies['reservation.json'];saved['configured']['selected_runtime']='codex-app-server@0.172.0'
        saved['binding']['pure']['selected_runtime']='codex-app-server@0.172.0';self.save()
        self.assertEqual(FeedbackBoundary.require_materials(self.component),saved)
        with self.assertRaisesRegex(AssertionError,'0.173.0'):self.component.require_materials()

    def test_original_scope_shape_package_private_input_and_capture_fences_remain_strict(self):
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
                self.save();records=self.component.receipt['material_captures'][-1]['records']
                records['reservation.json']['status']='missing'if injury=='missing-capture'else'captured'
                with self.assertRaises((ValueError,AssertionError)):self.component.require_materials()
                records['reservation.json']['status']='captured'
