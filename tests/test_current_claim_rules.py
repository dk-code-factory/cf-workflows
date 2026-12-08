"""Current claim boundaries with literal acquired values and narrow source/read ports."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Establish the installed helper package import path.
from prfix import selected_current_claim as current
from prfix import selected_current_mounted_inputs as mounted
from prfix import selected_runtime as runtime

original = current.original
rc = current.rc
source = mounted.source


def values(provider='codex-app-server', *, child=False):
    role = 'task'
    runtime_name = 'codex-app-server@0.173.0' if provider == 'codex-app-server' else 'claude-sdk@0.3.334'
    profile = runtime_name + ('/local-skill-no-delegation-v1' if provider == 'codex-app-server' else
                              '/sonnet46-one-read-child-v1' if child else '/local-skill-v1')
    raw = {'inputs': {'request': {'instructions': 'Review only.'}, 'configuration': None, 'invocation': {}}}
    scope = dict(version=1, purpose='workflow', skill='dk-pr-fix', request_id='original', request_digest='a' * 64,
                 workspace='/unit/workspace', original_digest='b' * 64, host_digest='c' * 64)
    request = dict(pr='https://github.com/owner/repo/pull/7', logical_run='original', instructions='Review only.')
    capsule = {'original': dict(scope=scope, raw_request=copy.deepcopy(raw),
                raw_request_value_sha256=source.original.digest(raw),
                prepared={'runtime': {'providers': {role: provider}}, 'profiles': {role: [profile]}},
                source_proposal={'structural': {'component_report': {
                    'selected_role': role, 'selected_runtime': runtime_name}}},
                workflow_projection={'request_document': request})}
    provenance = {name: scope[name] for name in ('version', 'skill', 'request_id', 'request_digest')}
    provenance.update(purpose='workflow', source_digest=scope['original_digest'], host_digest=scope['host_digest'],
                      workspace_digest=hashlib.sha256(scope['workspace'].encode()).hexdigest())
    before = dict(provenance=provenance, original_action={'operation_key': 'operation'}, root_run_id='root-run',
                  native_plan_identity='d' * 64)
    port = object.__new__(rc.RuntimeComponentPort)
    for name, value in dict(_phase='execute', _operation='claim', _caller_end_ns=200_000_000_000,
                            _context={'execution_fingerprint': 'e' * 64, 'operation_key': 'operation'}).items():
        object.__setattr__(port, name, value)
    files = {'workflows/agents/' + role + '.yaml': (0o444, ('role: ' + role).encode())
             for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
    captured = mounted.mount.MountedSource(files, files, {'current_run': before}, 200, _seal=mounted.mount._SEAL)
    context = mounted.CurrentSelectedMountedInputContext(files, captured, capsule,
        {'helpers/prfix/core.py': (0o444, b'explicit helper')}, port, Path('/unit/actions'), _seal=mounted._SEAL)
    controls = dict(selected_role=role, selected_runtime=runtime_name, selected_skill={'profile': profile})
    task = dict(id='selected', kind='review', writes=False, supplied_skill={'profile': 'selected-skill'})
    plan = dict(tasks=[task, {'id': 'sibling', 'kind': 'review', 'writes': False},
                       {'id': 'verifier', 'kind': 'verification', 'writes': False}],
                turns=8, execution_fingerprint=port._context['execution_fingerprint'], instructions=request['instructions'],
                logical_run=request['logical_run'], definitions={r: hashlib.sha256(b).hexdigest()
                    for path, (_, b) in files.items() for r in [Path(path).stem]},
                helper_manifest={'prfix/core.py': hashlib.sha256(b'explicit helper').hexdigest()})
    inputs = dict(plan='artifacts/' + original.core.digest(plan) + '.json', task='selected', turns=8, payload={},
                  _operation=original.core.digest([plan['logical_run'], 'claim', 'operation']))
    contract = dict(inputs={'request': 'requests/' + original.core.digest(request) + '.json',
                            'turns': 8, 'supplied_bindings': {'selected': 'binding'}, 'supplied_private': 'skip'},
                    specialization={'bindings': {'selected': copy.deepcopy(task['supplied_skill'])}})
    return context, port, capsule, raw, before, controls, plan, inputs, contract


class UnitRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('current claim unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(rc.time, 'monotonic', return_value=100)
        self.now = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(rc.time, 'monotonic_ns', return_value=100_000_000_000)
        self.now_ns = guard.start(); self.addCleanup(guard.stop)


class CurrentContextRules(UnitRules):
    def test_context_constructor_and_inspector_reject_foreign_types_and_subclasses_before_rpc(self):
        class Subclass(mounted.CurrentSelectedMountedInputContext):
            pass
        class OldSubclass(source.SelectedMountedInputContext):
            pass
        with patch.object(rc, '_rpc', side_effect=AssertionError('foreign context RPC')):
            for value in ({}, object(), object.__new__(Subclass), object.__new__(OldSubclass)):
                with self.subTest(type=type(value).__name__):
                    with self.assertRaises(rc.RuntimeUnavailable): source._family(value)
                    with self.assertRaises(rc.RuntimeUnavailable):
                        runtime.inspect_current_mounted(None, value, None, None, None, None, None)
            with self.assertRaises(rc.RuntimeUnavailable):
                mounted.CurrentSelectedMountedInputContext(None, None, None, None, None, None)
            with self.assertRaises(rc.RuntimeUnavailable):
                runtime.inspect_mounted(None, object.__new__(mounted.CurrentSelectedMountedInputContext),
                                        None, None, None, None, None)

    def test_closed_current_claim_constructor_and_internal_detached_record(self):
        for seal in (None, object(), True):
            with self.assertRaises(rc.RuntimeUnavailable):
                current.CurrentSelectedClaim({'claimed': True}, False, _seal=seal)
        record = {'nested': {'claim': 'original'}}
        proof = current.CurrentSelectedClaim(record, True, _seal=current._SEAL)
        record['nested']['claim'] = 'changed'
        self.assertEqual(rc.strict_json(proof.record_json), {'nested': {'claim': 'original'}})
        self.assertTrue(proof.reentry)

    def test_exact_current_and_original_contexts_keep_separate_family_and_receipt_names(self):
        context, *_ = values()
        self.assertIs(source._family(context), source._CURRENT)
        self.assertEqual(original._names(context), ('selected_current_claim_', 'selected-current-claim-source-v1',
                                                  'cf-selected-current-claimed-delivery-v1'))
        self.assertIs(type(original._data(context, {'claim': 'original'}, False)), current.CurrentSelectedClaim)
        legacy = object.__new__(source.SelectedMountedInputContext)
        self.assertIs(source._family(legacy), source._LEGACY)
        self.assertIs(type(original._data(legacy, {'claim': 'original'}, False)), original.SelectedClaim)

    def test_context_copies_captured_values_and_requires_original_deadline(self):
        context, _, capsule, *_ = values()
        expected = copy.deepcopy(capsule['original'])
        capsule['original']['scope']['request_id'] = 'changed'
        context.original_inputs()['scope']['request_id'] = 'changed again'
        self.assertEqual(context.original_inputs(), expected)
        self.now.return_value = context.deadline
        with self.assertRaises(rc.RuntimeUnavailable):
            context.original_inputs()


class CurrentTupleAndRequestRules(UnitRules):
    def test_codex_claude_and_declared_child_match_the_original_role_provider_profile(self):
        for provider, child in (('codex-app-server', False), ('claude-sdk', False), ('claude-sdk', True)):
            with self.subTest(provider=provider, child=child):
                context, _, capsule, raw, before, controls, *_ = values(provider, child=child)
                runtime._current_tuple(context, controls)
                source._current_request(capsule, before, raw)

    def test_current_role_provider_tuple_cannot_switch_to_other_self_consistent_current_profile(self):
        context, _, _, _, _, controls, *_ = values()
        controls['selected_runtime'] = 'claude-sdk@0.3.334'
        controls['selected_skill']['profile'] = 'claude-sdk@0.3.334/local-skill-v1'
        with self.assertRaises(rc.RuntimeUnavailable):
            runtime._current_tuple(context, controls)

    def test_role_runtime_profile_and_singleton_provider_must_match_original_source(self):
        for field in ('role', 'runtime', 'profile', 'providers', 'profiles', 'original-role', 'original-runtime'):
            with self.subTest(field=field):
                context, _, capsule, _, _, controls, *_ = values()
                if field == 'role': controls['selected_role'] = 'foreign'
                elif field == 'runtime': controls['selected_runtime'] = 'foreign'
                elif field == 'profile': controls['selected_skill']['profile'] = 'foreign'
                else:
                    value = capsule['original']
                    if field == 'providers': value['prepared']['runtime']['providers']['foreign'] = 'claude-sdk'
                    elif field == 'profiles': value['prepared']['profiles']['task'].append('foreign')
                    else: value['source_proposal']['structural']['component_report'][
                        'selected_role' if field == 'original-role' else 'selected_runtime'] = 'foreign'
                    object.__setattr__(context, 'capsule_json', rc.go_json(capsule))
                with self.assertRaises(rc.RuntimeUnavailable):
                    runtime._current_tuple(context, controls)

    def test_changed_raw_request_refuses_before_claim(self):
        _, _, capsule, raw, before, *_ = values()
        raw['inputs']['request']['instructions'] += ' foreign'
        with self.assertRaises(rc.RuntimeUnavailable):
            source._current_request(capsule, before, raw)

    def test_scope_provenance_and_raw_request_digest_are_exact(self):
        for field in ('request_id', 'request_digest', 'workspace_digest', 'source_digest', 'host_digest', 'digest'):
            with self.subTest(field=field):
                _, _, capsule, raw, before, *_ = values()
                if field == 'digest': capsule['original']['raw_request_value_sha256'] = '0' * 64
                else: before['provenance'][field] = 'foreign'
                with self.assertRaises(rc.RuntimeUnavailable):
                    source._current_request(capsule, before, raw)


class CurrentBoundInputRules(UnitRules):
    def setUp(self):
        super().setUp()
        (self.context, self.port, self.capsule, self.raw, self.before, self.controls,
         self.plan, self.inputs, self.contract) = values()
        guard = patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, **kwargs: path)
        guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(original.selected_runtime.selected_source, 'validate',
                             return_value=(self.contract, [{'id': 'selected'}]))
        self.validated = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(original.initial_candidate, 'validate_plan', return_value='legacy')
        self.plan_validator = guard.start(); self.addCleanup(guard.stop)

    def bound(self):
        return original._bound(self.context, Path('/unit/workspace'), self.port, self.inputs, self.plan)

    def test_authenticated_source_and_plan_dependencies_forward_exact_values(self):
        result = self.bound()
        self.validated.assert_called_once_with({p: (m, b) for p, m, b in self.context.files})
        self.plan_validator.assert_called_once_with(self.plan)
        self.assertEqual(result[0], self.capsule['original'])
        self.assertEqual(result[5], {'turns': 8, 'supplied_bindings': {'selected': 'binding'}})
        self.assertEqual(result[6]['id'], 'selected')
        self.assertEqual(result[8], self.before)
        self.assertEqual(result[9], original.core.digest({'inputs': self.inputs,
            'original_inputs': self.capsule['original'], 'original_action': self.before['original_action'],
            'root_run_id': self.before['root_run_id'], 'native_plan_identity': self.before['native_plan_identity']}))

    def test_sibling_or_verifier_cannot_consume_selected_current_capsule(self):
        for task in ('sibling', 'verifier'):
            with self.subTest(task=task):
                self.inputs['task'] = task
                with self.assertRaises(rc.RuntimeUnavailable):
                    self.bound()
        self.plan_validator.assert_not_called()

    def test_selected_task_payload_turns_and_original_instructions_stay_bound(self):
        for field, value in (('payload', {'foreign': True}), ('turns', 9), ('instructions', 'foreign'),
                             ('logical_run', 'foreign'), ('execution_fingerprint', 'foreign')):
            with self.subTest(field=field):
                saved_plan, saved_inputs = copy.deepcopy(self.plan), copy.deepcopy(self.inputs)
                (self.inputs if field in self.inputs else self.plan)[field] = value
                with self.assertRaises(rc.RuntimeUnavailable):
                    self.bound()
                self.plan.clear(); self.plan.update(saved_plan)
                self.inputs.clear(); self.inputs.update(saved_inputs)

    def test_task_writes_native_overrides_and_selected_skill_changes_refuse(self):
        for field, value in (('writes', True), ('kind', 'fix'), ('agent', {}),
                             ('native_control', {}), ('supplied_skill', {'foreign': True})):
            with self.subTest(field=field):
                saved = copy.deepcopy(self.plan['tasks'][0])
                self.plan['tasks'][0][field] = value
                with self.assertRaises(rc.RuntimeUnavailable):
                    self.bound()
                self.plan['tasks'][0] = saved

    def test_definition_and_mounted_helper_digests_cannot_be_rebound(self):
        for field in ('definitions', 'helper_manifest'):
            with self.subTest(field=field):
                saved = copy.deepcopy(self.plan[field])
                self.plan[field][next(iter(self.plan[field]))] = '0' * 64
                with self.assertRaises(rc.RuntimeUnavailable):
                    self.bound()
                self.plan[field] = saved


class CurrentCheckpointRules(UnitRules):
    def setUp(self):
        super().setUp()
        self.context, self.port, _, self.raw, _, _, self.plan, self.inputs, _ = values()
        self.artifacts = {self.inputs['plan']: copy.deepcopy(self.plan)}
        guard = patch.object(original.core, 'read_artifact', side_effect=lambda root, ref: copy.deepcopy(self.artifacts[ref]))
        self.reader = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(current.source, 'read', return_value=self.context)
        self.source_reader = guard.start(); self.addCleanup(guard.stop)
        guard = patch.object(original, '_checkpoint_context', return_value=SimpleNamespace(record_json=b'original', reentry=True))
        self.checkpoint_reader = guard.start(); self.addCleanup(guard.stop)

    def checkpoint(self):
        return current.checkpoint(self.port, Path('/unit/workspace'), self.raw, self.inputs,
                                  _actions_root=Path('/unit/actions'))

    def test_checkpoint_keeps_validated_plan_when_source_observation_replaces_plan_file(self):
        def source_observation(*args, **kwargs):
            self.artifacts[self.inputs['plan']] = {'changed-after-initial-validation': True}
            return self.context
        self.source_reader.side_effect = source_observation
        result = self.checkpoint()
        self.assertTrue(result.reentry)
        self.assertEqual(self.reader.call_count, 2)  # Initial plan and real _inputs validation only.
        self.checkpoint_reader.assert_called_once_with(self.context, self.port, Path('/unit/workspace'), self.plan, self.inputs)
        self.source_reader.assert_called_once_with(self.port, self.raw, _actions_root=Path('/unit/actions'))

    def old_extra_read(self, injury):
        def source_observation(*args, **kwargs):
            if injury == 'remove': del self.artifacts[self.inputs['plan']]
            else: self.artifacts[self.inputs['plan']] = {'changed-after-initial-validation': True}
            return self.context
        def old_reader(context, port, root, plan, inputs):
            plan = original.core.read_artifact(root, inputs['plan'])
            rc._require(plan == self.plan)
            return None
        self.source_reader.side_effect = source_observation
        self.checkpoint_reader.side_effect = old_reader
        with self.assertRaises(rc.RuntimeUnavailable):
            self.checkpoint()
        self.assertEqual(self.reader.call_count, 3)

    def test_old_extra_plan_read_refuses_when_source_observation_removes_plan_file(self):
        self.old_extra_read('remove')

    def test_old_extra_plan_read_refuses_when_source_observation_replaces_plan_file(self):
        self.old_extra_read('replace')

    def test_expired_original_end_refuses_before_source_observation(self):
        self.now_ns.return_value = self.port._caller_end_ns
        with self.assertRaises(rc.RuntimeUnavailable):
            self.checkpoint()
        self.source_reader.assert_not_called()
        self.checkpoint_reader.assert_not_called()

    def test_claim_rechecks_connection_after_validated_source_observation(self):
        original_connection = object()
        ledger = SimpleNamespace(db=original_connection)
        def source_observation(*args, **kwargs):
            ledger.db = object()
            return self.context
        self.source_reader.side_effect = source_observation
        with patch.object(original, '_preclaim', return_value=(self.plan, self.inputs)) as preclaim, \
                patch.object(original, '_claim_context', side_effect=AssertionError('retargeted claim')) as claim_reader:
            with self.assertRaises(rc.RuntimeUnavailable):
                current.claim(self.port, Path('/unit/workspace'), self.raw, ledger, self.plan, self.inputs,
                              provider='validated-provider', _actions_root=Path('/unit/actions'))
        preclaim.assert_called_once_with(Path('/unit/workspace'), self.port, ledger, self.plan, self.inputs, 'validated-provider')
        claim_reader.assert_not_called()
