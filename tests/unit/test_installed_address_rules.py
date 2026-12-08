"""Installed feedback-address rule checks with in-memory inputs, records and result readers."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import (admission, derived_package, dk_pr_feedback, dk_pr_fix, installed_admission,
                         installed_recovery, installed_workflow_state, installed_workflows, installed_plans)
from tests.test_installed_reply_rules import context as reply_context, reservation as reply_reservation

ENTRY, WORKFLOW = 'dk-pr-feedback-address', 'workflows/feedback-address.yml'


def context():
    value = reply_context()
    value['skill'] = value['scope']['skill'] = ENTRY
    return value


def reservation():
    # Shared value constructor has no fixture, process, file or engine dependency.
    _, scope, _, record = reply_reservation()
    scope['skill'] = ENTRY
    root = Path('/unit/state/installed-sessions') / installed_recovery.request_key(scope)
    key = admission.digest({'source': scope['original_digest'], 'host': scope['host_digest'],
                            'skill': ENTRY, 'target': WORKFLOW})
    inputs = {**record['workflow']['intent']['inputs'], 'validation_commands': []}
    binding = record['binding']
    binding['scope'] = copy.deepcopy(scope)
    binding['identity'].update(skill=ENTRY, workflow=WORKFLOW)
    binding['pure']['boundaries'][0]['coordinate'] = WORKFLOW + '/feedback/prepare'
    binding['pure']['inputs_digest'] = installed_plans.inputs_digest(inputs)
    record['workflow']['intent'].update(scope=copy.deepcopy(scope), derived_root=str(root / 'packages' / key), inputs=inputs)
    binding['workflow'] = {k: copy.deepcopy(v) for k, v in record['workflow'].items() if k != 'expected_identity'}
    return root, scope, key, record


def transport():
    value = object.__new__(installed_workflows.FeedbackAddressTransport)
    value.context = context()
    value.contract = installed_workflow_state.contract(ENTRY)
    value.identity = reservation()[3]['binding']['identity']
    value.engine = Mock(spec=['read_workflow_result', 'read_workflow_gates'])
    return value


def projection(port, status='succeeded'):
    scope = port.context['scope']
    return {'version': 1, 'run_id': 'b' * 32, 'status': status, 'package': copy.deepcopy(port.identity),
        'provenance': {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
            'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'],
            'skill': ENTRY, 'purpose': 'workflow'}}


def result(port, outputs=None, status='succeeded', ready=True):
    value = {'version': 1, 'workflow': projection(port, status), 'plan_identity': '9' * 64,
             'terminal': status in ('succeeded', 'failed', 'canceled', 'skipped'), 'succeeded': status == 'succeeded',
             'ready': ready}
    if ready:
        value['outputs'] = outputs if outputs is not None else {'complete': True, 'provisional': False}
    return value


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed address rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(IsolatedRules):
    def test_validation_commands_keep_exact_arguments_and_reject_provider_or_malformed_inputs(self):
        commands = [['python3', '-c', 'print("validation")']]
        selected = dk_pr_feedback.check_options(ENTRY, {'additional_validation_commands': commands})
        self.assertEqual(selected['additional_validation_commands'], {'value': commands, 'source': 'invocation'})
        for options in ({'invented': True}, {'additional_validation_commands': [['codex', 'run']]},
                        {'additional_validation_commands': [['/usr/bin/claude', 'run']]},
                        {'additional_validation_commands': [['x']] * 33},
                        {'additional_validation_commands': [['x' * (65 << 10)]]},
                        {'additional_validation_commands': 'not-argument-arrays'}):
            with self.subTest(options=options), self.assertRaises(admission.AdmissionError):
                dk_pr_feedback.check_options(ENTRY, options)

    def test_remote_authority_custom_prompt_and_selection_refuse_before_admission(self):
        values = context()['request']['inputs']
        for request, invocation in (({**values['request'], 'authorizations': {'reply': {'request_id': 'forged'}}}, None),
                                    (values['request'], {'prompts': {'address-feedback': 'custom'}}),
                                    (values['request'], {'options': {'tasks': []}}),
                                    (values['request'], {'adapters': {}}),
                                    (values['request'], {'permissions': {'push': True}})):
            with self.subTest(request=request, invocation=invocation):
                port = Mock()
                actual = dk_pr_feedback.preflight(ENTRY, request=request, invocation=invocation,
                    deployment=values['deployment'], repository=Path('/unit/repository'), transport=port)
                self.assertEqual(actual['preflight'], 'rejected')
                self.assertEqual(port.mock_calls, [])

    def test_missing_result_api_and_forged_entry_controls_refuse(self):
        original = context()
        original['request']['inputs']['entry_inputs'] = {'controls': {'turns': 1}}
        with self.assertRaisesRegex(admission.AdmissionError, 'native controls'):
            installed_admission.dispatch(original, Mock())
        with self.assertRaisesRegex(admission.AdmissionError, 'workflow-result API'):
            installed_workflows.dispatch(context(), Mock(spec=[]))

    def test_fixed_three_task_projection_preserves_commands_without_aliasing(self):
        commands = [['python3', '-c', 'print("validation")']]
        selected = dk_pr_feedback.check_options(ENTRY, {'additional_validation_commands': commands})
        inputs = {key: [] if key in ('accounts', 'resources') else {} for key in dk_pr_feedback.INPUTS}
        actual = dk_pr_feedback.workflow_projection(ENTRY, inputs, selected)
        self.assertEqual(actual['validation_commands'], commands)
        actual['validation_commands'][0].append('changed')
        self.assertEqual(selected['additional_validation_commands']['value'], commands)
        tasks = [{'id': name, 'adapter': name, 'kind': kind, 'resources': []} for name, kind in
                 (('read-feedback', 'inspection'), ('reconcile-decisions', 'decisions'), ('address-feedback', 'fix'))]
        snapshot = {'request': {'pr': {'url': 'https://github.com/owner/repo/pull/7'},
                                'logical_run': 'unit-address', 'authorizations': {}},
                    'plan': {'tasks': tasks, 'stages': [{'kind': 'tasks', 'phase': 'tasks',
                             'groups': [[task['id']] for task in tasks]}]}, 'prompts': [], 'preferences': [],
                    'permissions': {action: {'effective': False} for action in admission.ACTIONS},
                    'options': {}, 'adapters': {}, 'limits': {}}
        record = {'original': snapshot['request'], 'tasks': tasks, 'stages': snapshot['plan']['stages'],
                  'prompts': [], 'preferences': [], 'effective_permissions': snapshot['permissions'],
                  'options': {}, 'adapters': {}, 'limits': {}, 'semantic_required': False, 'custom': {'skills': []}}
        port = transport()
        port._check_prepared(record)
        for changes, message in (({'semantic_required': True}, 'custom inputs'),
                                  ({'custom': {'skills': ['lint-skill']}}, 'custom inputs'),
                                  ({'effective_permissions': {'push': {'effective': True}}}, 'remote-write')):
            with self.subTest(changes=changes), self.assertRaisesRegex(admission.AdmissionError, message):
                port._check_prepared({**record, **changes})
        changed = copy.deepcopy(record)
        changed['tasks'][0]['adapter'] = 'address-feedback'
        with self.assertRaisesRegex(admission.AdmissionError, 'exactly its preset'):
            port._check_prepared(changed)


class ResultRules(IsolatedRules):
    def test_engine_success_does_not_invent_complete_or_provisional(self):
        port = transport()
        for complete, provisional in ((False, False), (False, True), (True, False)):
            with self.subTest(complete=complete, provisional=provisional):
                port.engine.read_workflow_result.return_value = result(port, {'complete': complete, 'provisional': provisional})
                observed = port.observe({'expected_identity': '9' * 64}, projection(port))
                self.assertEqual(observed['status'], 'complete' if complete else 'settled')
                self.assertIs(observed['complete'], complete)
                self.assertIs(observed['provisional'], provisional)

    def test_result_root_runtime_capture_and_typed_output_substitutions_refuse(self):
        port = transport()
        original = result(port)
        workflow = {'expected_identity': '9' * 64}
        port._observation(original, workflow, 'b' * 32, result=True)
        port._outputs(original)
        mutations = [lambda v: v.update(plan_identity='7' * 64), lambda v: v['workflow'].update(run_id='8' * 32),
            lambda v: v['workflow']['package'].update(workflow='workflows/feedback-read.yml'),
            lambda v: v['workflow']['package'].update(skill='dk-pr-feedback-read'),
            lambda v: v['workflow']['provenance'].update(host_digest='9' * 64),
            lambda v: v['workflow']['provenance'].update(skill='dk-pr-feedback-read'),
            lambda v: v.update(terminal=False), lambda v: v.update(succeeded=False),
            lambda v: v['outputs'].update(complete=1), lambda v: v['outputs'].update(provisional=True),
            lambda v: v['outputs'].update(unexpected=True), lambda v: v.update(unexpected=True)]
        for mutate in mutations:
            with self.subTest(mutate=mutate), self.assertRaises(admission.AdmissionError):
                changed = copy.deepcopy(original)
                mutate(changed)
                port._observation(changed, workflow, 'b' * 32, result=True)
                port._outputs(changed)

    def test_pending_and_terminal_unreadable_do_not_supply_outputs(self):
        port = transport()
        workflow = {'expected_identity': '9' * 64}
        for status, expected in (('running', 'waiting'), ('canceled', 'blocked')):
            with self.subTest(status=status):
                port.engine.read_workflow_result.return_value = result(port, status=status, ready=False)
                port.engine.read_workflow_gates.return_value = {'version': 1, 'session': projection(port, status),
                    'plan_identity': workflow['expected_identity'], 'gates': []}
                actual = port.observe(workflow, projection(port, status))
                self.assertEqual(actual['status'], expected)
                self.assertNotIn('complete', actual)
                self.assertNotIn('outputs', actual['workflow_result'])


class ReservationRules(IsolatedRules):
    def test_retained_runtime_and_address_projection_must_match_original(self):
        root, scope, key, original = reservation()
        self.assertEqual(installed_workflow_state.validate(original, root, scope), (key, root))
        for mutate in (lambda v: v['configured'].update(selected_runtime='replacement'),
                       lambda v: v['workflow']['intent']['inputs']['validation_commands'].append(['true']),
                       lambda v: v['workflow']['intent']['scope'].update(skill='dk-pr-feedback-read')):
            with self.subTest(mutate=mutate), self.assertRaises((admission.AdmissionError, ValueError)):
                changed = copy.deepcopy(original)
                mutate(changed)
                installed_workflow_state.validate(changed, root, scope)

    def test_receipt_and_workflow_substitutions_refuse(self):
        root, scope, key, record = reservation()
        outer = {'schema_version': 1, 'kind': 'installed_outer_request', 'scope': scope}
        receipt = {'schema_version': 1, 'key': key, 'identity': copy.deepcopy(record['binding']['identity'])}
        values = {root / 'outer-request.json': outer, root / 'workflows' / (root.name + '.json'): record,
                  root / 'packages' / (key + '.json'): receipt}
        def audit():
            with patch.object(Path, 'glob', lambda path, pattern: iter(candidate for candidate in values
                    if candidate.parent == path and candidate.match(pattern))), \
                    patch.object(Path, 'exists', lambda path: path in values), patch.object(Path, 'is_dir', return_value=False), \
                    patch.object(derived_package, 'read', side_effect=lambda path: copy.deepcopy(values[path])):
                installed_recovery.audit(root)
        audit()
        mutations = [lambda v: v['identity'].update(workflow='workflows/feedback-read.yml'),
            lambda v: v['identity'].update(workflow='workflows/main.yml'),
            lambda v: v['identity'].update(skill='dk-pr-feedback-read'), lambda v: v['identity'].update(skill='unknown'),
            lambda v: v['identity'].update(host_digest='a' * 64), lambda v: v['identity'].update(digest='a' * 64)]
        original = copy.deepcopy(receipt)
        for mutate in mutations:
            with self.subTest(mutate=mutate), self.assertRaises((admission.AdmissionError, ValueError)):
                receipt.clear()
                receipt.update(copy.deepcopy(original))
                mutate(receipt)
                audit()
        del values[root / 'packages' / (key + '.json')]
        with self.assertRaisesRegex(ValueError, 'no matching original package receipt'):
            audit()
