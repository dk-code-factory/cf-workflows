"""Original selected claim decisions over acquired values and narrow readers.

Canonical compilation, native inspection, SQLite ownership and recovery stay
integrated. These checks do not create a repository, package, or claim.
"""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] /
                       'cf_workflows/workflows/dk-pr-fix/workflows/helpers'))
from prfix import selected_claim as claim

rc = claim.rc


class ApplicationBoundaryReached(BaseException):
    """Exact application dispatch reached its downstream selected validator."""


def bound_values():
    root = Path('/unit/workspace')
    port = object.__new__(rc.RuntimeComponentPort)
    port._phase = 'execute'; port._operation = 'claim'; port._caller_end_ns = 200_000_000_000
    port._context = {'operation_key': 'original-operation', 'execution_fingerprint': 'a' * 64}
    request = {'instructions': 'Review the declared sources.', 'logical_run': 'original'}
    skill = {'binding': 'b' * 64}
    task = {'id': 'selected-reviewer', 'kind': 'review', 'writes': False, 'definition': 'reviewer',
            'supplied_skill': skill, 'assignment': 'Review the change.'}
    sibling = {'id': 'sibling-reviewer', 'kind': 'review', 'writes': False, 'definition': 'reviewer'}
    verifier = {'id': 'independent-verifier', 'kind': 'verification', 'writes': False, 'definition': 'verifier'}
    files = {'workflows/agents/' + role + '.yaml': (0o644, ('Explicit ' + role).encode())
             for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
    plan = {'logical_run': 'original', 'instructions': request['instructions'], 'turns': 8,
        'execution_fingerprint': port._context['execution_fingerprint'], 'tasks': [task, sibling, verifier],
        'snapshot': {}, 'definitions': {role: hashlib.sha256(files['workflows/agents/' + role + '.yaml'][1]).hexdigest()
            for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}, 'helper_manifest': {}}
    inputs = {'task': task['id'], 'turns': 8, 'payload': {},
              'plan': 'artifacts/' + claim.core.digest(plan) + '.json',
              '_operation': claim.core.digest(['original', 'claim', port._context['operation_key']])}
    original = {'scope': {'workspace': str(root)}, 'workflow_projection': {'request_document': request}}
    contract = {'inputs': {'request': 'requests/' + claim.core.digest(request) + '.json'},
                'specialization': {'bindings': {task['id']: skill}}}
    selected = [{'id': task['id']}]
    context = object.__new__(claim.selected_mounted_inputs.SelectedMountedInputContext)
    for key, value in {'files': tuple((path, mode, raw) for path, (mode, raw) in files.items()),
        'mounted': (), 'port': port, 'deadline': 200.0, 'caller_end_ns': port._caller_end_ns,
        'capsule_json': rc.go_json({'original': original}),
        'association_json': rc.go_json({'current_run': {'original_action': {'attempt_id': 'original-attempt'},
            'root_run_id': 'c' * 32, 'native_plan_identity': 'd' * 64}})}.items():
        object.__setattr__(context, key, value)
    return root, port, context, plan, inputs, contract, selected


def control_values():
    runtime = claim.selected_runtime
    definition = b'name: "reader"\ndescription: "Review"\ninstructions: "Inspect declared sources."\nmodel: "gpt-5.4"\n'
    schema = {'type': 'object'}
    projection = {'selection': {'children': [], 'arguments': '', 'resources': []}, 'model': 'gpt-5.4'}
    value = {'status': 'controls_admitted', 'definition_sha256': hashlib.sha256(definition).hexdigest(),
        'definition_digest': rc.definition_digest(definition),
        'output_digest': rc.output_digest({'format': 'json', 'schema': schema}),
        'selected_role': 'reader', 'selected_runtime': 'codex-app-server@0.173.0',
        'effective_controls': {'model': projection['model'], 'effort': '', 'native_tools': [],
            'broker_grants': [], 'turns': 8, 'turn_ceiling': 16, 'formatting_tool': True},
        'scoped': {'version': 1, 'status': 'admitted', 'skill_status': 'admitted', 'identity': '1' * 64,
            'runtime_identity': '2' * 64, 'workspace_identity': '3' * 64, 'skill_identity': '4' * 64},
        'selected_skill': {'identity': '4' * 64, 'binding_ref': '5' * 64,
            'profile': 'codex-app-server@0.173.0/local-skill-no-delegation-v1',
            'arguments_digest': rc._digest(runtime._PLAN_DOMAIN, rc.go_json('')),
            'children_digest': runtime._children_digest(projection['selection'], projection['model']),
            'resources': [], 'effective_parent_tools': [], 'resolved_effort': '',
            'continuation_requires_evidence': True}}
    return value, definition, schema, {'turns': 8}, projection, {}


class OriginalClaimStateRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('original claim rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        for name, value in (('monotonic', 100.0), ('monotonic_ns', 100_000_000_000)):
            clock = patch.object(rc.time, name, return_value=value)
            clock.start(); self.addCleanup(clock.stop)

    def test_current_profile_refuses_old_runtime_profile_model_and_effort(self):
        values = control_values()
        claim.selected_runtime._current_controls(*values)
        for section, field, value in ((None, 'selected_runtime', 'codex-app-server@0.172.0'),
            ('selected_skill', 'profile', 'foreign'), ('effective_controls', 'model', 'foreign'),
            ('effective_controls', 'effort', 'high')):
            with self.subTest(field=field):
                changed = copy.deepcopy(values)
                target = changed[0] if section is None else changed[0][section]
                target[field] = value
                with self.assertRaises(rc.RuntimeUnavailable):
                    claim.selected_runtime._current_controls(*changed)

    def test_sibling_or_verifier_cannot_consume_selected_initial_capsule(self):
        root, port, context, plan, inputs, contract, selected = bound_values()
        # Source parsing and workspace resolution are already acquired reader
        # results. All capsule/task/request/definition comparisons stay real.
        with patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, **kwargs: path), \
                patch.object(claim.selected_runtime.selected_source, 'validate', return_value=(contract, selected)):
            bound = claim._bound(context, root, port, inputs, plan)
            self.assertEqual(bound[6], plan['tasks'][0])
            for task in plan['tasks'][1:]:
                with self.subTest(task=task['id']), self.assertRaises(rc.RuntimeUnavailable):
                    claim._bound(context, root, port, {**inputs, 'task': task['id']}, plan)

    def test_expired_original_end_refuses_before_artifact_or_source_reader(self):
        root, port, _, plan, inputs, _, _ = bound_values()
        with patch.object(claim.core, 'read_artifact', return_value=plan) as reader:
            claim._inputs(root, port, plan, inputs)
            reader.assert_called_once_with(root, inputs['plan'])
            reader.reset_mock(); port._caller_end_ns = 1
            with self.assertRaises(rc.RuntimeUnavailable): claim._inputs(root, port, plan, inputs)
            reader.assert_not_called()

    def test_input_schema_operation_and_plan_identity_remain_closed(self):
        root, port, _, plan, inputs, _, _ = bound_values()
        with patch.object(claim.core, 'read_artifact', return_value=plan):
            claim._inputs(root, port, plan, inputs)
            for field, value in (('_operation', 'foreign'), ('plan', 'artifacts/' + 'f' * 64 + '.json'),
                                 ('authority', 'granted')):
                with self.subTest(field=field), self.assertRaises(rc.RuntimeUnavailable):
                    claim._inputs(root, port, plan, {**inputs, field: value})
        with patch.object(claim.core, 'read_artifact', return_value={**plan, 'instructions': 'Foreign.'}):
            with self.assertRaises(rc.RuntimeUnavailable): claim._inputs(root, port, plan, inputs)

    def test_only_exact_selected_intent_enters_original_application_slot(self):
        root, _, _, plan, inputs, _, _ = bound_values()
        task = plan['tasks'][0]
        for forged in ({'task': task}, object()):
            with self.assertRaises(ValueError):
                claim.app.prepare_claim(root, None, object(), plan, inputs, _ordinary_claim=forged)
        with patch.object(claim, '_validate', side_effect=ApplicationBoundaryReached) as validate:
            with self.assertRaises(ApplicationBoundaryReached):
                claim.app.prepare_claim(root, None, object(), plan, inputs,
                                        _ordinary_claim=object.__new__(claim._Intent))
            validate.assert_called_once()
        with self.assertRaises(rc.RuntimeUnavailable):
            claim._Intent(None, root, object(), plan, task, inputs, {}, 'operation', 'identity', 'reference')

    def test_intent_retains_exact_ledger_connection_binding_and_assignment(self):
        root, _, context, plan, inputs, _, _ = bound_values()
        task = plan['tasks'][0]
        connection = SimpleNamespace(in_transaction=False)
        ledger = SimpleNamespace(db=connection)
        assignment = {'claim': 'claim_original', 'invocation': 0, 'task': task}
        intent = claim._Intent(context, root, ledger, plan, task, inputs, assignment,
                               'operation', 'identity', 'reference', _seal=claim._SEAL)
        self.assertIs(intent.connection, connection)
        self.assertEqual(rc.strict_json(intent.assignment_json), assignment)
        with patch.object(claim, '_ledger_target'):
            intent._target()
            ledger.db = SimpleNamespace(in_transaction=False)
            with self.assertRaises(rc.RuntimeUnavailable): intent._target()
            ledger.db = connection
        # Storage ownership and source reobservation are separate I/O ports.
        # Stop before a SQL count read after the actual identity checks pass.
        with patch.object(claim, '_ledger_target'), \
                patch.object(claim._Intent, 'before_reserve', side_effect=ApplicationBoundaryReached) as reserve:
            with self.assertRaises(ApplicationBoundaryReached):
                claim._validate(intent, root, ledger, plan, task, inputs)
            reserve.assert_called_once_with(assignment, 'claim_original', 0)
            reserve.reset_mock()
            cases = [('/unit/foreign', ledger, plan, task, inputs),
                (root, SimpleNamespace(db=connection), plan, task, inputs),
                (root, ledger, {**plan, 'instructions': 'Foreign.'}, task, inputs),
                (root, ledger, plan, {**task, 'id': 'foreign'}, inputs),
                (root, ledger, plan, task, {**inputs, 'turns': 9})]
            for args in cases:
                with self.subTest(root=str(args[0])), self.assertRaises(rc.RuntimeUnavailable):
                    claim._validate(intent, *args)
            connection.in_transaction = True
            with self.assertRaises(rc.RuntimeUnavailable):
                claim._validate(intent, root, ledger, plan, task, inputs)
            reserve.assert_not_called()

    def test_claim_proof_constructor_is_closed_and_serializes_detached_history(self):
        with self.assertRaises(rc.RuntimeUnavailable): claim.SelectedClaim({}, False)
        record = {'result': {'claim': 'claim_original'}, 'execution_authority': 'none'}
        proof = claim.SelectedClaim(record, True, _seal=claim._SEAL)
        saved = copy.deepcopy(record)
        record['result']['claim'] = 'changed-after-construction'
        first = rc.strict_json(proof.record_json); first['result']['claim'] = 'changed-after-reading'
        self.assertEqual(rc.strict_json(proof.record_json), saved)
        self.assertTrue(proof.reentry)
