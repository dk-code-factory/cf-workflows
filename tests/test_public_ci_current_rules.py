"""CURRENT CI guards and material policies over captured values and narrow readers."""
import copy
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission, installed_plans
from tests import current_ci_image_component as historical
from tests import public_ci_current as current
from tests.installed_feedback_component import FeedbackBoundary
from tests.test_installed_ci_rules import context, reservation

BOOT = '11111111-2222-3333-4444-555555555555'
MATERIAL_ROOT = Path('/unit/materials')


def materials(case):
    saved, retained, scope = reservation()
    private = {'instructions': 'Observe CI.', 'authorizations': {}}
    public = {'inputs': context()['request']['inputs']}
    saved['configured'].update(selected_role='native', selected_runtime=installed_plans.CODEX_RUNTIME)
    saved['binding']['pure'].update(selected_role='native', selected_runtime=installed_plans.CODEX_RUNTIME)
    for workflow in (saved['workflow'], saved['binding']['workflow']):
        workflow['intent']['inputs']['request'] = 'requests/' + hashlib.sha256(admission.canonical(private)).hexdigest() + '.json'
    saved['binding']['pure']['inputs_digest'] = installed_plans.inputs_digest(saved['workflow']['intent']['inputs'])
    saved['binding']['request_inputs_digest'] = admission.digest(public['inputs'])
    values = {'outer-request.json': {'scope': scope}, 'reservation.json': saved,
              'private-request.json': private, 'package-receipt.json': {'identity': copy.deepcopy(saved['binding']['identity'])}}
    component = object.__new__(current.CurrentCISource)
    component.case, component.retained = case, retained
    component.workspace, component.installed, component.request_id = Path(scope['workspace']), Path(scope['original_root']), scope['request_id']
    component.public_fixture = lambda: SimpleNamespace(public_request=lambda: public, canonical=admission.canonical)
    component.receipt = {'material_captures': [{'directory': str(MATERIAL_ROOT),
        'records': {name: {'status': 'captured'} for name in values}}]}
    return component, values


class CurrentCIRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen',
                       'subprocess.run', 'sqlite3.connect', 'socket.socket'):
            guard = patch(target, side_effect=AssertionError('CURRENT CI rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.boot_reads = []
        def read_boot(path, *args, **kwargs):
            self.assertEqual(path, Path('/proc/sys/kernel/random/boot_id'))
            self.boot_reads.append(path)
            return BOOT + '\n'
        reader = patch.object(Path, 'read_text', read_boot)
        reader.start()
        self.addCleanup(reader.stop)
        clock = patch.object(current.time, 'get_clock_info', return_value=SimpleNamespace(implementation='clock_gettime(CLOCK_MONOTONIC)'))
        clock.start()
        self.addCleanup(clock.stop)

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
        self.assertEqual([r['boot_id'] for r in records], [BOOT, BOOT, BOOT])
        self.assertEqual(len(self.boot_reads), 3)
        self.assertEqual(component.deadline,45.125)
        self.assertEqual(component._dispatch_argv(('version',),40.,5.),('version',))
        before=len(records)
        with patch.object(current.time,'clock_gettime_ns',return_value=45_125_000_000):
            with self.assertRaises(TimeoutError):component._dispatch_argv(args,46.,30.)
        self.assertEqual(len(records),before)


    def require_materials(self, component, values, *, historical_runtime=False):
        def read(path):
            self.assertIn(path, {MATERIAL_ROOT / name for name in values})
            return admission.canonical(values[path.name])
        with patch.object(Path, 'read_bytes', read):
            return FeedbackBoundary.require_materials(component) if historical_runtime else component.require_materials()

    def test_material_runtime_pair_uses_current_literal_and_refuses_historical_pair(self):
        component, values = materials(self)
        self.assertEqual(self.require_materials(component, values), values['reservation.json'])
        with self.assertRaisesRegex(AssertionError, '0.172.0'):
            self.require_materials(component, values, historical_runtime=True)
        saved = values['reservation.json']
        saved['configured']['selected_runtime'] = 'codex-app-server@0.172.0'
        saved['binding']['pure']['selected_runtime'] = 'codex-app-server@0.172.0'
        self.assertEqual(self.require_materials(component, values, historical_runtime=True), saved)
        with self.assertRaisesRegex(AssertionError, '0.173.0'):
            self.require_materials(component, values)

    def test_material_scope_shape_package_private_request_and_capture_fences(self):
        component, original = materials(self)
        self.assertEqual(self.require_materials(component, original), original['reservation.json'])
        for injury in ('shape', 'scope', 'configured', 'package', 'private', 'request-inputs', 'missing-capture'):
            values = copy.deepcopy(original)
            if injury == 'shape': values['reservation.json']['foreign'] = True
            elif injury == 'scope': values['reservation.json']['binding']['scope']['request_id'] = 'foreign'
            elif injury == 'configured': values['reservation.json']['configured']['identity'] = '0' * 64
            elif injury == 'package': values['package-receipt.json']['identity']['digest'] = '0' * 64
            elif injury == 'private': values['private-request.json']['instructions'] = 'foreign'
            elif injury == 'request-inputs': values['reservation.json']['binding']['request_inputs_digest'] = '0' * 64
            records = component.receipt['material_captures'][-1]['records']
            records['reservation.json']['status'] = 'missing' if injury == 'missing-capture' else 'captured'
            with self.subTest(injury=injury), self.assertRaises((ValueError, AssertionError)):
                self.require_materials(component, values)
