"""Planning recovery rules with literal retained records and validated source ports."""
import copy
import os
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import acceptance, admission, installed_recovery, recovery, semantic, validator_binding
from cf_workflows import installed_selected_state as state, selected_ledger_recovery as retained
from cf_workflows import selected_semantic_ledger as original
from tests.test_selected_semantic_rules import transport_values


def recovery_values():
    scope = transport_values().context['scope']
    root = Path('/unit/state/cf-workflows/installed-sessions') / installed_recovery.request_key(scope)
    raw = dict(request={'instructions': 'Review only.'}, deployment={}, configuration=None, invocation={'prompts': [{'id': 'local', 'slot': 'additional', 'text': 'Review only.'}]})
    proposal = {name: copy.deepcopy(raw[name]) for name in ('configuration', 'invocation')}
    prompt = dict(id='local', slot='additional', target=None, source='invocation:invocation',
                  path='invocation.prompts[0]', text='Review only.', resources=[], scope=None,
                  applicable=True, resource=None)
    prepared = dict(scopes={}, original=dict(original_instructions='Review only.', logical_run='original',
                    pr={'url': 'https://github.com/owner/repo/pull/7'}, upstream={}, authorizations={}),
                    config={'revision': 1, 'digest': 'a' * 64}, runtime={'digest': 'b' * 64}, catalog={},
                    resources={}, options={'requirements': {'value': []}, 'prohibitions': {'value': []}},
                    effective_permissions={}, tasks=[], stages=[], prompts=[prompt], preferences=[],
                    custom_adapters=[], adapters={}, limits={}, custom={'adapters': [], 'skills': []},
                    validator={}, invocation=copy.deepcopy(raw['invocation']), locations={}, guidance={'files': {}}, skills={}, semantic_required=True)
    capabilities = {'bindings': {'validator': {'provider': admission.CLAUDE_PROVIDER}}}
    snapshot, data, request, _, _, capability = admission._preparation_data(prepared, capabilities)
    units = acceptance._units_data(data, snapshot, capability)
    task = semantic._assignment_data(snapshot, data, request, [], {'subjects': units, 'reused': []})
    split = dict(units=units, subjects=copy.deepcopy(units), reused=[],
                 invalidated={unit['identity']: ['new'] for unit in units})
    key = state.proposal_key(scope, raw, proposal, None)
    plan = dict(version=2, kind='selected-original-assessment-split-v2', scope=scope,
                raw_request={'inputs': raw}, proposal_key=key, proposal=proposal, prepared_digest='c' * 64,
                ledger=str(root.parents[1] / 'configuration.sqlite3'),
                correlation='cfg-validation-' + admission.digest({'claim': task['claim'], 'answers': []})[:40],
                application_request=request, split=split, assignment=task)
    plan['key'] = admission.digest(plan)
    stem = admission.digest({'scope': scope, 'proposal_key': key, 'raw_request': plan['raw_request']})
    path = root / retained.CONTAINER / (stem + '.json')
    records = {path: plan, path.with_suffix('.reserved'): {'key': plan['key']}}
    saved = dict(revision=None, prepared_digest=plan['prepared_digest'], proposal=copy.deepcopy(proposal),
                 preparation_inputs={**copy.deepcopy(raw), 'roots': {}}, structural={'capabilities': capabilities,
                 'component': {'intent': {'derived_root': str(root / 'selected-targets' / ('d' * 64))}}})
    source = (saved, prepared, {'root': 'validated-retained-source'}, {'facts': {}}, {})
    def no_readables(*args):
        raise AssertionError('literal proposal has no external readables')
    legacy = validator_binding.validate_inputs(task, {}, _reader=no_readables)
    inputs = original._typed_inputs(task, legacy, plan)
    receipt = dict(proposal_key=key, application_request=request, session={'intent': {'inputs': inputs}})
    return root, path, records, source, {plan['correlation']: receipt}


class RecoveryRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect', 'pathlib.Path.read_bytes',
                       'pathlib.Path.read_text', 'pathlib.Path.write_bytes', 'pathlib.Path.read_text',
                       'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('recovery unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.root, self.path, self.records, self.source, self.receipts = recovery_values()
        self.plan = self.records[self.path]
        self.scope = copy.deepcopy(self.plan['scope'])
        directories = {self.root, self.path.parent}
        ports = (
            patch.object(Path, 'is_symlink', return_value=False),
            patch.object(Path, 'is_dir', return_value=True),
            patch.object(Path, 'lstat', return_value=SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=os.getuid())),
            patch('cf_workflows.selected_ledger_recovery.os.path.lexists', side_effect=lambda path: Path(path) in directories),
            patch.object(Path, 'iterdir', autospec=True, side_effect=lambda path: iter(sorted(self.records))),
            patch.object(state, 'read', side_effect=lambda root, name: copy.deepcopy(self.records[root / name])),
        )
        for guard in ports:
            guard.start(); self.addCleanup(guard.stop)
        load = patch.object(state, 'load', return_value=self.source)
        self.loader = load.start(); self.addCleanup(load.stop)
        # Source validation is a separately tested dependency. Supply its
        # validated value and verify its complete forwarded call in the positive.
        structure = patch.object(state, '_audit_structure', return_value={})
        self.structure = structure.start(); self.addCleanup(structure.stop)

    def rehash(self):
        self.plan['key'] = admission.digest({k: v for k, v in self.plan.items() if k != 'key'})
        self.records[self.path.with_suffix('.reserved')]['key'] = self.plan['key']

    def audit(self, **kwargs):
        return retained.audit(self.root, self.scope, self.receipts, **kwargs)

    def test_valid_complete_pair_uses_validated_source_and_real_native_input_rules(self):
        self.assertEqual(self.audit(), {self.path.stem: 'retained-data-only'})
        saved, prepared, target, bundle, _ = self.source
        self.loader.assert_called_once_with(self.root, self.plan['proposal_key'], self.scope,
            self.plan['raw_request']['inputs'], archive=False, _missing=set())
        self.structure.assert_called_once_with(self.root, saved, prepared, target, bundle,
                                              archive=False, _incomplete=False)
        self.assertTrue(self.plan['split']['units'])

    def test_changed_pair_key_is_refused(self):
        self.records[self.path.with_suffix('.reserved')]['key'] = 'e' * 64
        with self.assertRaisesRegex(admission.AdmissionError, 'pair differs'):
            self.audit()
        self.loader.assert_not_called()

    def test_changed_stem_is_refused(self):
        changed = self.path.with_name('e' * 64 + '.json')
        self.records[changed] = self.records.pop(self.path)
        with self.assertRaisesRegex(admission.AdmissionError, 'digest or source request'):
            retained.check_file(changed, retained.PLAN)

    def test_rehashed_scope_and_request_are_refused(self):
        self.plan['scope']['request_id'] = 'foreign'
        self.rehash()
        with self.assertRaisesRegex(admission.AdmissionError, 'request scope differs'):
            retained.check_file(self.path, retained.PLAN)

    def test_rehashed_proposal_is_refused(self):
        self.plan['proposal']['invocation'] = {'foreign': True}
        self.rehash()
        with self.assertRaisesRegex(admission.AdmissionError, 'digest or source request'):
            retained.check_file(self.path, retained.PLAN)

    def test_rehashed_prepared_digest_is_refused(self):
        self.plan['prepared_digest'] = 'e' * 64
        self.rehash()
        with self.assertRaisesRegex(admission.AdmissionError, 'saved source association'):
            self.audit()
        self.structure.assert_called_once()

    def test_rehashed_task_is_refused(self):
        self.plan['assignment']['publication'] = True
        self.rehash()
        with self.assertRaisesRegex(admission.AdmissionError, 'canonical units or task'):
            self.audit()

    def test_rehashed_units_are_refused(self):
        self.plan['split']['units'][0]['key'] = 'e' * 64
        self.plan['split']['subjects'][0]['key'] = 'e' * 64
        self.rehash()
        with self.assertRaisesRegex(admission.AdmissionError, 'canonical units or task'):
            self.audit()

    def test_closed_version_and_unknown_field_refuse(self):
        for field, value in (('version', 2.0), ('version', True), ('version', 1), ('extra', True)):
            with self.subTest(field=field, value=value):
                saved = copy.deepcopy(self.plan)
                self.plan[field] = value
                self.rehash()
                with self.assertRaises(admission.AdmissionError):
                    retained.check_file(self.path, retained.PLAN)
                self.plan.clear(); self.plan.update(saved)
                self.rehash()

    def test_typed_marker_cannot_lose_both_planning_files(self):
        self.records.clear()
        with patch('cf_workflows.selected_ledger_recovery.os.path.lexists', return_value=False), \
                self.assertRaisesRegex(admission.AdmissionError, 'lacks its retained planning witness'):
            self.audit()
        self.loader.assert_not_called()

    def test_source_revision_proposal_raw_request_deployment_and_ledger_are_bound(self):
        for field in ('revision', 'proposal', 'request', 'deployment', 'ledger'):
            with self.subTest(field=field):
                saved = copy.deepcopy(self.source[0])
                if field == 'ledger':
                    original_value = self.plan['ledger']
                    self.plan['ledger'] = '/unit/foreign/configuration.sqlite3'
                    self.rehash()
                elif field in ('request', 'deployment'):
                    self.source[0]['preparation_inputs'][field] = {'foreign': True}
                else:
                    self.source[0][field] = {'foreign': True}
                with self.assertRaisesRegex(admission.AdmissionError, 'saved source association'):
                    self.audit()
                self.source[0].clear(); self.source[0].update(saved)
                if field == 'ledger':
                    self.plan['ledger'] = original_value
                    self.rehash()

    def test_receipt_proposal_request_marker_and_whole_assignment_are_bound(self):
        [receipt] = self.receipts.values()
        for field in ('proposal_key', 'application_request', 'marker', 'assignment'):
            with self.subTest(field=field):
                saved = copy.deepcopy(receipt)
                if field == 'marker':
                    receipt['session']['intent']['inputs']['input']['original_assessment']['planning_key'] = 'e' * 64
                elif field == 'assignment':
                    receipt['session']['intent']['inputs']['input']['assignment']['publication'] = True
                else:
                    receipt[field] = 'foreign'
                with self.assertRaisesRegex(admission.AdmissionError, 'semantic receipt association'):
                    self.audit()
                receipt.clear(); receipt.update(saved)

    def test_full_native_inputs_are_compared_after_marker_and_assignment_match(self):
        [receipt] = self.receipts.values()
        receipt['session']['intent']['inputs']['prompt'] += ' changed'
        with self.assertRaisesRegex(admission.AdmissionError, 'full native input differs'):
            self.audit()

    def test_unproved_reservation_stays_uncertain_without_loading_source(self):
        del self.records[self.path]
        self.receipts.clear()
        self.assertEqual(self.audit(), {self.path.stem: 'orphan-reservation-unproven'})
        self.loader.assert_not_called()
        self.structure.assert_not_called()

    def test_absent_reservation_stays_partial_after_source_validation(self):
        del self.records[self.path.with_suffix('.reserved')]
        self.assertEqual(self.audit(), {self.path.stem: 'partial-plan-unproven'})
        self.structure.assert_called_once()

    def test_incomplete_source_remains_unproven_and_skips_full_native_read(self):
        def missing(*args, **kwargs):
            kwargs['_missing'].add('original/file')
            return self.source
        self.loader.side_effect = missing
        self.assertEqual(self.audit(archive=True), {self.path.stem: 'source-missing-unproven'})
        saved, prepared, target, bundle, _ = self.source
        self.structure.assert_called_once_with(self.root, saved, prepared, target, bundle,
                                              archive=True, _incomplete=True)

    def test_ledger_path_is_absolute_canonical_and_free_of_traversal(self):
        for value in ('relative.sqlite3', '/unit/../ledger.sqlite3', '/unit//ledger.sqlite3',
                      '/unit/back\\slash.sqlite3', '/unit/null\0.sqlite3'):
            with self.subTest(value=value):
                self.plan['ledger'] = value
                self.rehash()
                with self.assertRaisesRegex(admission.AdmissionError, 'ledger path differs'):
                    retained.check_file(self.path, retained.PLAN)

    def test_invalidated_reasons_and_split_shape_are_bounded(self):
        identity = self.plan['split']['units'][0]['identity']
        for reasons in ([], '', [True], [''], ['x' * 257]):
            with self.subTest(reasons=reasons):
                self.plan['split']['invalidated'][identity] = reasons
                self.rehash()
                with self.assertRaisesRegex(admission.AdmissionError, 'invalidated or assignment'):
                    retained.check_file(self.path, retained.PLAN)

    def test_marker_version_kind_digest_and_closed_shape_are_checked(self):
        [receipt] = self.receipts.values()
        inputs = receipt['session']['intent']['inputs']
        self.assertEqual(retained._marker(inputs), self.plan['key'])
        for field, value in (('version', True), ('version', 1), ('kind', 'foreign'),
                             ('planning_key', 'wrong'), ('extra', True)):
            with self.subTest(field=field):
                candidate = copy.deepcopy(inputs)
                candidate['input']['original_assessment'][field] = value
                with self.assertRaises((admission.AdmissionError, ValueError)):
                    retained._marker(candidate)


class RecoveryClassifierRules(unittest.TestCase):
    def test_exact_classifier_rejects_other_names_and_nested_paths(self):
        base = 'installed-sessions/' + 'a' * 64 + '/selected-ledger-plans/'
        self.assertEqual(recovery.classify(base + 'b' * 64 + '.json'), ('file', retained.PLAN))
        self.assertEqual(recovery.classify(base + 'b' * 64 + '.reserved'), ('file', retained.RESERVATION))
        for leaf in ('other.json', 'a' * 64 + '.txt', 'nested/' + 'b' * 64 + '.json'):
            with self.subTest(leaf=leaf), self.assertRaises(recovery.RecoveryError):
                recovery.classify(base + leaf)
