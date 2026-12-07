"""Offline SDK epoch recovery: actual canonical journals, SCRIPTED engine ports."""
import ast
import copy
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from cf_workflows import (admission, installed_recovery, installed_selected_state as state,
                          scoped_admission, semantic, recovery)
from test_installed_selected_recovery import RetentionCase, OriginalPort
from test_scoped_admission import report

FIXTURE = Path(__file__).parent / 'fixtures/retained_sdk_epoch'


def original_modules(case):
    """Private original parsers; no production globals/constants are patched."""
    manifest = json.loads((FIXTURE / 'sources.json').read_text())
    name = '_retained_sdk332_' + str(id(case))
    package = types.ModuleType(name)
    package.__path__ = [str(Path(scoped_admission.__file__).parent)]
    sys.modules[name] = package
    case.addCleanup(lambda: [sys.modules.pop(key, None) for key in list(sys.modules)
                             if key == name or key.startswith(name + '.')])
    for module in ('semantic', 'scoped_admission'):
        path = FIXTURE / (module + '_332.py')
        case.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), manifest[module]['sha256'])
        spec = importlib.util.spec_from_file_location(name + '.' + module, path)
        value = importlib.util.module_from_spec(spec); sys.modules[spec.name] = value
        spec.loader.exec_module(value); setattr(package, module, value)
    transport = importlib.import_module(name + '.installed_selected_semantics')
    return package.semantic, transport.SelectedSemanticTransport


class Original332Port(OriginalPort):
    """Actual old wire at the existing port; saved records come from the producer."""
    def inspect_plan_pure_v1(self, *, session):
        value = super().inspect_plan_pure_v1(session=session)
        value['selected_runtime'] = 'claude-sdk@0.3.332'
        if session['purpose'] == 'validation':
            value['occurrences'][0]['runtime_policy']['profile'] = 'claude-sdk@0.3.332/native-task-read-only-v1'
        value.pop('identity')
        value['identity'] = admission.digest({'session': session, 'evidence': value})
        return value

    def inspect_plan(self, *, session):
        return {**super().inspect_plan(session=session), 'selected_runtime': 'claude-sdk@0.3.332'}

    def session_result(self, *, session, run_id):
        result = super().session_result(session=session, run_id=run_id)
        result['policy']['grant']['profile'] = 'claude-sdk@0.3.332/native-task-read-only-v1'
        return result


class RetainedSDK(unittest.TestCase):
    def setUp(self):
        # This is a source-only canonical package, not GeneratedCase's CLI-built
        # artifact. Reuse its owned journal fixture, not its artifact claim.
        from cf_workflows import runtime_package
        source=tempfile.TemporaryDirectory(prefix='sdk332-canonical-source-')
        self.addCleanup(source.cleanup)
        self.f = RetentionCase('runTest')
        self.f.original=runtime_package.stage(Path(source.name)/'original')
        self.f.setUp(); self.addCleanup(self.f.doCleanups)
        f = self.f
        self.original_semantic, transport = original_modules(self)
        f.engine = Original332Port(f.install, f.repo)
        f.transport = transport(copy.deepcopy(f.transport.context), f.engine, roots=f.roots,
            install=f.install, retained_root=f.transport.retained_root)
        self.root = f.transport.retained_root

    def produce(self, *, lost=False):
        f = self.f; f.engine.lost = lost
        result = self.original_semantic.admit(**f.arguments, transport=f.transport, ledger=f.ledger)
        self.assertEqual(result['preflight'], 'waiting' if lost else 'admitted', result)
        self.assertEqual(len(f.engine.started), 1)
        self.assertEqual(scoped_admission.RUNTIME, 'claude-sdk@0.3.334')
        self.assertEqual(semantic.VALIDATOR_POLICY_PROFILE, 'claude-sdk@0.3.334/native-task-read-only-v1')
        return result

    def snapshot(self):
        f = self.f
        # Read only owned fixture SQLite; never an original or external store.
        slots = f.transport._selected_slots()
        raw = {p.relative_to(self.root).as_posix():p.read_bytes() for p in self.root.rglob('*.json')}
        rows = {table:[tuple(row) for row in f.ledger.db.execute('SELECT * FROM ' + table + ' ORDER BY 1')]
                for (table,) in f.ledger.db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")}
        return copy.deepcopy(slots), raw, rows

    def test_actual_original332_completed_backup_loss_restore_is_offline_and_byte_exact(self):
        self.produce(); f = self.f
        from cf_workflows import dk_pr_fix
        import os
        import dk_pr_fix as helper_paths
        from prfix.core import Ledger, state_directory
        namespace=dk_pr_fix.state_namespace(self.root.parents[2],f.repo)
        namespace.mkdir(parents=True,exist_ok=True)
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}):
            state_directory(f.repo,create=True)
            with Ledger(f.repo,'original332-budget',f.request['pr']) as budget:
                self.assertEqual(budget.reserve('review_cycles','original-review',1),1)
                self.assertEqual(budget.deadline('ci:original',120,start=100),220)
        before = self.snapshot()
        calls = tuple(map(len, (f.engine.started, f.engine.looked, f.engine.pures, f.engine.configured)))
        # No live admission completion or engine endpoint may be used by audit.
        with patch.object(admission, '_finish', side_effect=AssertionError('offline audit cannot finish admission')):
            installed_recovery.audit(self.root)
            home = self.root.parents[2]; backup = f.base / 'original332-backup'
            recovery.backup(home, backup); recovery.verify(backup)
            f.ledger.close(); shutil.rmtree(home)  # lose suite AND its owned mounted budget state
            recovery.restore(backup, home)
        from cf_workflows.acceptance import Ledger as SemanticLedger
        f.ledger = SemanticLedger(f.ledger_path); self.addCleanup(f.ledger.close)
        self.assertEqual(self.snapshot(), before)
        with patch.dict(os.environ,{'CF_WORKFLOWS_STATE':str(namespace)}):
            with Ledger(f.repo,'original332-budget',f.request['pr']) as budget:
                self.assertEqual(budget.reserve('review_cycles','original-review',100),1)
                self.assertEqual(budget.deadline('ci:original',86400,start=900),220)
        self.assertEqual(tuple(map(len, (f.engine.started, f.engine.looked, f.engine.pures, f.engine.configured))), calls)
        [slot] = before[0]; self.assertTrue(slot['attempted']); self.assertEqual(slot['run_id'], 'original-1')
        self.assertIn('expected_identity', slot['session'])

    def test_actual_original332_lost_ack_retains_unknown_and_original_slot_without_lookup(self):
        self.produce(lost=True); before = self.snapshot(); f = self.f
        with patch.object(f.engine, 'lookup_session', side_effect=AssertionError('offline lookup forbidden')):
            installed_recovery.audit(self.root)
        self.assertEqual(self.snapshot(), before)
        [slot] = before[0]; self.assertTrue(slot['attempted']); self.assertIsNone(slot['run_id'])
        self.assertEqual(len(f.engine.started), 1)

    def test_original332_audit_does_not_widen_live_structure_or_result_policy(self):
        self.produce(); f = self.f; value = f.transport._selected_record
        data, record, target, bundle, _ = state.load(self.root, value['key'], f.transport.context['scope'])
        with self.assertRaises(admission.AdmissionError):
            state.structure(self.root, data, record, target, bundle)
        [slot] = f.transport._selected_slots(); receipt = f.transport._receipt(slot)
        task = slot['session']['intent']['inputs']['input']['assignment']
        from cf_workflows.installed_semantics import SemanticTransport
        with self.assertRaises(admission.AdmissionError):
            SemanticTransport._validator_result(f.transport, task, slot['session'], receipt['pure_report'], {'run_id':slot['run_id']})
        self.assertEqual(len(f.engine.started), 1)

    def test_missing_or_changed_original_source_refuses_without_repair(self):
        self.produce(); f = self.f
        path = Path(f.transport._selected_target['root']) / 'workflows/native.yml'
        original = path.read_bytes(); path.write_bytes(original + b'\n# actual retained injury\n')
        with self.assertRaises((ValueError, admission.AdmissionError)):
            installed_recovery.audit(self.root)
        self.assertEqual(path.read_bytes(), original + b'\n# actual retained injury\n')

    def test_current334_audit_stays_equal_to_original_live_readables(self):
        f = self.f
        from cf_workflows.installed_selected_semantics import SelectedSemanticTransport
        f.engine = OriginalPort(f.install, f.repo)
        f.transport = SelectedSemanticTransport(copy.deepcopy(f.transport.context), f.engine,
            roots=f.roots, install=f.install, retained_root=self.root)
        value = semantic.admit(**f.arguments, transport=f.transport, ledger=f.ledger)
        self.assertEqual(value['preflight'], 'admitted', value)
        data, record, target, bundle, _ = state.load(self.root, f.transport._selected_record['key'], f.transport.context['scope'])
        _, _, original = state.structure(self.root, data, record, target, bundle)
        with patch.object(admission, '_finish', side_effect=AssertionError('no audit admission')):
            self.assertEqual(state._audit_structure(self.root, data, record, target, bundle), semantic.readable(original))
            installed_recovery.audit(self.root)


class ClosedDecoders(unittest.TestCase):
    def value(self, epoch='334'):
        value = report(); value['selected_runtime'] = 'claude-sdk@0.3.' + epoch
        value['occurrences'][0]['runtime_policy']['profile'] = 'claude-sdk@0.3.' + epoch + '/native-task-read-only-v1'
        return value

    def args(self, value):
        return {'scope':{key:value[key] for key in scoped_admission.SCOPE_FIELDS},
                'definition_sha256':'d' * 64, 'providers':{'reader':admission.CLAUDE_PROVIDER}}

    def test_both_exact_pairs_detach_original_values_and_fresh_admission_stays334(self):
        for epoch in ('332','334'):
            value = self.value(epoch); before = copy.deepcopy(value)
            decoded = scoped_admission._retained_binding(value, **self.args(value))
            self.assertEqual(decoded['selected_runtime'], before['selected_runtime'])
            decoded['occurrence']['runtime_policy']['profile'] = 'injured'; self.assertEqual(value, before)
            if epoch == '332':
                with self.assertRaises(admission.AdmissionError):scoped_admission.binding(value, **self.args(value))
            else:self.assertEqual(scoped_admission.binding(value, **self.args(value))['selected_runtime'], value['selected_runtime'])

    def test_unsupported_or_mixed_runtime_policy_and_controls_refuse(self):
        for epoch in ('331','333','335'):
            value = self.value(epoch)
            with self.assertRaises(admission.AdmissionError):scoped_admission._retained_binding(value, **self.args(value))
        value = self.value('332'); value['occurrences'][0]['runtime_policy']['profile'] = semantic.VALIDATOR_POLICY_PROFILE
        with self.assertRaises(admission.AdmissionError):scoped_admission._retained_binding(value, **self.args(value))
        for key, changed in (('native_tools',['Read']), ('formatting_tool',False), ('broker_grants',['foreign'])):
            value = self.value('332'); value['occurrences'][0]['effective_controls'][key] = changed
            with self.assertRaises(admission.AdmissionError):scoped_admission._retained_binding(value, **self.args(value))

    def test_missing_runtime_wrong_scope_provider_and_definition_keep_typed_refusals(self):
        for change in ('runtime','scope','provider','definition'):
            value = self.value('332'); args = self.args(value)
            if change == 'runtime':del value['selected_runtime']
            elif change == 'scope':args['scope']['request_digest'] = 'f' * 64
            elif change == 'provider':args['providers']['reader'] = admission.CODEX_PROVIDER
            else:args['definition_sha256'] = 'f' * 64
            with self.assertRaises(admission.AdmissionError):scoped_admission._retained_binding(value, **args)

    def test_original_shape_bodies_and_result_policy_stay_exact(self):
        witness = json.loads((FIXTURE / 'sources.json').read_text())
        for name in ('semantic','scoped_admission'):
            raw = (FIXTURE / (name + '_332.py')).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), witness[name]['sha256'])
        old = ast.parse((FIXTURE / 'scoped_admission_332.py').read_bytes())
        new = ast.parse(Path(scoped_admission.__file__).read_bytes())
        funcs = lambda tree:{n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
        a,b = funcs(old),funcs(new)
        # Shared shape is the original body with only the closed epoch checks
        # removed; all actual scope/definition/control/schema validations stay.
        body = copy.deepcopy(a['binding']); body.name = '_binding_shape'
        body.body = [n for n in body.body if not (isinstance(n,ast.Expr) and isinstance(n.value,ast.Call)
            and isinstance(n.value.func,ast.Name) and n.value.func.id=='require'
            and ('selected_runtime' in ast.unparse(n.value.args[0]) or 'policy ==' in ast.unparse(n.value.args[0])))]
        self.assertEqual(ast.dump(body), ast.dump(b['_binding_shape']))
        question=copy.deepcopy(a['question_binding']);question.name='_question_shape'
        runtime_guard=next(n for n in question.body if isinstance(n,ast.Expr) and
            isinstance(n.value,ast.Call) and n.value.args and
            isinstance(n.value.args[0],ast.BoolOp) and
            'selected_runtime' in ast.unparse(n.value.args[0]))
        runtime_guard.value.args[0]=runtime_guard.value.args[0].values[1]
        self.assertEqual(ast.dump(question),ast.dump(b['_question_shape']))
        pinned=(FIXTURE/'pure_binding_278.py').read_bytes()
        self.assertEqual(hashlib.sha256(pinned).hexdigest(),witness['pure_binding']['sha256'])
        original_pure=ast.parse(pinned).body[0]
        current=funcs(ast.parse(Path(state.__file__).read_bytes()))
        pure=copy.deepcopy(current['pure_binding']);geometry=copy.deepcopy(current['_pure_geometry'])
        coordinate=copy.deepcopy(current['_binding_coordinate'])
        self.assertEqual(ast.unparse(pure.body[0]),
            'report_scope, providers, definition_sha = _pure_geometry(root, scope, target, config_sha256, value, report, archive=archive, _incomplete=_incomplete)')
        self.assertEqual(ast.unparse(geometry.body[-1]),'return (report_scope, providers, definition_sha)')
        self.assertEqual(ast.unparse(geometry.body[-3]),'definition_sha = None')
        self.assertEqual(ast.dump(geometry.body[-2].test),ast.dump(pure.body[1].test))
        self.assertEqual(ast.dump(pure.body[1].test),ast.dump(coordinate.body[0].test))
        branch=pure.body[1]
        branch.body=geometry.body[-2].body+branch.body+coordinate.body[0].body
        branch.orelse+=coordinate.body[0].orelse
        pure.body=geometry.body[:-3]+[branch]+coordinate.body[-1:]
        self.assertEqual(ast.dump(pure),ast.dump(original_pure))
        original = (FIXTURE / 'semantic_332.py').read_text().replace('claude-sdk@0.3.332/native-task-read-only-v1',
            'claude-sdk@0.3.334/native-task-read-only-v1')
        from test_retained_selected_result import assert_inverse
        assert_inverse(self, original_semantic=original)
