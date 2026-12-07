"""Portable source and SCRIPTED protocol controls; no engine authority."""
import ast
import copy
import hashlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from cf_workflows import admission, installed_plans
from tests import installed_feedback_fixture as fixture
from tests import public_entry_read_component as terminal
from tests import public_read_codex_settled as original
from tests import public_read_current as current
from tests.installed_feedback_component import FeedbackBoundary


class CurrentReadSource(unittest.TestCase):
    def test_current_product_source_is_closed_and_artifacts_remain_null(self):
        value = current.source_binding()
        self.assertEqual(value['selected_runtime'], installed_plans.CODEX_RUNTIME)
        self.assertEqual(value['selected_runtime'], 'codex-app-server@0.173.0')
        self.assertIsNone(value['actual_artifacts'])
        self.assertIs(value['runtime_approved'], False)
        self.assertEqual(value['native_tasks'], 1)
        self.assertEqual(value['operations'], ['snapshot_request', 'prepare', 'alignment_gate',
            'claim', 'native_accept', 'task_status', 'coverage', 'completion'])
        self.assertIn('cf_workflows/installed_plans.py', value['source_files'])

    def test_constructor_and_prepare_hold_before_inherited_allocation_with_optins(self):
        with patch.dict(os.environ, {'CF_PLAN_ENGINE': '/foreign/cli',
                    'CF_F03F_BUNDLE': '/foreign/tuple', 'CF_PUBLIC_READ_CURRENT': '1'}), \
                patch.object(original.CurrentReadCodexTerminal, '__init__',
                    side_effect=AssertionError('allocated before HOLD')) as parent:
            with self.assertRaisesRegex(ValueError, 'runtime HOLD'):
                current.CurrentReadSource(self)
            parent.assert_not_called()
        component = current.CurrentReadSource.__new__(current.CurrentReadSource)
        with patch.object(original.CurrentReadCodexTerminal, 'prepare',
                side_effect=AssertionError('engine before HOLD')) as parent:
            with self.assertRaisesRegex(ValueError, 'runtime HOLD'):
                component.prepare()
            parent.assert_not_called()

    def test_original_execute_cold_observer_collector_permissions_and_limits_are_inherited(self):
        for name in ('execute', 'start_original', 'terminal_result', 'terminal_evidence',
                     'observe_root', 'owned_get', '_evidence_closure', 'finish',
                     'capture_deadline_proof', '_dispatch_argv', 'dispose_verified_base'):
            self.assertIs(getattr(current.CurrentReadSource, name),
                          getattr(original.CurrentReadCodexTerminal, name), name)
        self.assertEqual(current.BOUNDS, original.BOUNDS)
        self.assertEqual(current.BOUNDS, {'work_seconds':45, 'foreground_seconds':30,
            'cleanup_seconds':15, 'piece_seconds':60})
        self.assertEqual(original.facade().public_request(), fixture.public_request())
        self.assertEqual(fixture.public_request()['inputs']['request']['authorizations'], {})
        self.assertEqual(original.source_binding()['evidence_profile']['depth'], 36)

    def test_real_copied_source_mutation_missing_and_symlink_are_refused(self):
        value = current.source_binding()
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            for relative in value['source_files']:
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(current.ROOT / relative, target)
            self.assertEqual(current.source_binding(root), value)
            path = root / 'cf_workflows/installed_plans.py'
            raw = path.read_bytes()
            path.write_bytes(raw + b'\n# changed source\n')
            with self.assertRaisesRegex(ValueError, 'consumed source differs'):
                current.source_binding(root)
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                current.source_binding(root)
            target = root / 'foreign.py';target.write_bytes(raw)
            path.symlink_to(target)
            with self.assertRaisesRegex(ValueError, 'canonical regular file'):
                current.source_binding(root)

    def test_foreign_manifest_or_caller_tuple_never_lifts_runtime_hold(self):
        value = current.source_binding()
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / 'manifest.json'
            changed = copy.deepcopy(value)
            changed['actual_artifacts'] = {'cli': '/foreign/cli'}
            changed['runtime_approved'] = True
            path.write_bytes(admission.canonical(changed))
            with patch.object(current, 'MANIFEST', path):
                with self.assertRaisesRegex(ValueError, 'manifest differs'):
                    current.source_binding()
            with patch.object(current, 'MANIFEST', path), \
                    patch.object(current, 'MANIFEST_SHA256', hashlib.sha256(path.read_bytes()).hexdigest()):
                with self.assertRaisesRegex(ValueError, 'scope differs'):
                    current.source_binding()
            with patch.object(current, 'source_binding', return_value=changed):
                with self.assertRaisesRegex(ValueError, 'runtime HOLD'):
                    current.require_runtime()

    def test_actual_provider_staging_changes_only_protocol_version_and_real_initialize(self):
        historical = fixture.FIXTURE / 'hold_codex.py'
        raw = historical.read_bytes()
        with tempfile.TemporaryDirectory() as name:
            component = current.CurrentReadSource.__new__(current.CurrentReadSource)
            component.workspace = Path(name)
            bridge = component.prepare_provider()
            self.assertEqual({p.name for p in bridge.parent.iterdir()},
                             {'hold_codex.py', 'hold_protocol.py', 'contract.json'})
            self.assertEqual(bridge.read_bytes(), terminal.ReadCodexTerminal.provider_fixture(component).read_bytes())
            projected = (bridge.parent / 'hold_protocol.py').read_bytes()
            self.assertEqual(projected.replace(b"VERSION = '0.173.0'", b"VERSION = '0.172.0'"), raw)
            self.assertEqual(projected.count(b"VERSION = '0.173.0'"), 1)
            self.assertEqual(historical.read_bytes(), raw)
            spec = importlib.util.spec_from_file_location('read_current_scripted_protocol', bridge.parent / 'hold_protocol.py')
            protocol = importlib.util.module_from_spec(spec);spec.loader.exec_module(protocol)
            endpoint = protocol.Endpoint(component.workspace)
            result = endpoint.handle({'id':1, 'method':'initialize', 'params':{
                'clientInfo':{'name':'agent-workflow'}, 'capabilities':{'experimentalApi':False}}})
            self.assertIn('codex_cli_rs/0.173.0', result[0]['result']['userAgent'])
            with patch.dict(sys.modules, {'hold_protocol': protocol}):
                spec = importlib.util.spec_from_file_location('read_current_scripted_terminal', bridge)
                terminal_protocol = importlib.util.module_from_spec(spec);spec.loader.exec_module(terminal_protocol)
            self.assertEqual(terminal_protocol.VERSION, '0.173.0')
            self.assertEqual(terminal_protocol.CONTRACT, admission.load_json((bridge.parent / 'contract.json').read_bytes()))

    def test_protocol_projection_refuses_foreign_bytes_and_keeps_complete_original_body(self):
        raw = (fixture.FIXTURE / 'hold_codex.py').read_bytes()
        projected = current.current_protocol(raw)
        for changed in (raw + b'\n', raw.replace(b'0.172.0', b'0.171.0'), projected):
            with self.subTest(size=len(changed)), self.assertRaisesRegex(ValueError, 'protocol differs'):
                current.current_protocol(changed)
        self.assertEqual(projected.replace(b"VERSION = '0.173.0'", b"VERSION = '0.172.0'"), raw)

    def test_materials_one_literal_inverse_and_actual_assertion_refuses_old_runtime_and_scope(self):
        def tree(method):
            return ast.dump(ast.parse(textwrap.dedent(inspect.getsource(method))), include_attributes=False)
        changed = inspect.getsource(current.CurrentReadSource.require_materials)
        self.assertEqual(changed.count('codex-app-server@0.173.0'), 1)
        self.assertEqual(ast.dump(ast.parse(textwrap.dedent(changed.replace('codex-app-server@0.173.0',
            'codex-app-server@0.172.0'))), include_attributes=False), tree(FeedbackBoundary.require_materials))
        # Only the state validator is a SCRIPTED port; no row grants authority.
        # The real adapter reads all four local files and executes every original
        # assertion. Historical method rejects173; newmethod refuses172/foreignscope.
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve();workspace=root/'workspace';installed=root/'installed'
            component = current.CurrentReadSource.__new__(current.CurrentReadSource)
            component.case=self;component.workspace=workspace;component.installed=installed
            component.terminal_facade=original.facade()
            component.retained=root/'retained';component.request_id='original-request'
            private={'original':'request'}
            saved={'attempted':True,'configured':{'bound':True,'selected_role':'native',
                'selected_runtime':'codex-app-server@0.173.0','identity':'plan'},
                'workflow':{'expected_identity':'plan','intent':{'inputs':{'request':'requests/'+admission.digest(private)+'.json'}}},
                'binding':{'request_inputs_digest':admission.digest(fixture.public_request()['inputs']),'identity':'package'}}
            values={'outer-request.json':{'scope':{'workspace':str(workspace),
                'original_root':str(installed),'request_id':component.request_id}},
                'reservation.json':saved,'private-request.json':private,'package-receipt.json':{'identity':'package'}}
            component.receipt={'material_captures':[{'directory':str(root),
                'records':{n:{'status':'captured'}for n in values}}]}
            def write():
                for n,v in values.items():(root/n).write_bytes(admission.canonical(v))
            write()
            with patch.object(current.installed_workflow_state, 'validate', return_value=None) as scripted:
                self.assertEqual(component.require_materials(), saved)
                scripted.assert_called_once_with(saved,component.retained,values['outer-request.json']['scope'])
                with self.assertRaises(AssertionError):FeedbackBoundary.require_materials(component)
                saved['configured']['selected_runtime']='codex-app-server@0.172.0';write()
                with self.assertRaises(AssertionError):component.require_materials()
                saved['configured']['selected_runtime']='codex-app-server@0.173.0'
                values['outer-request.json']['scope']['workspace']='/foreign';write()
                with self.assertRaises(AssertionError):component.require_materials()
