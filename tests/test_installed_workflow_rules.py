"""Public workflow rules use literal records and narrow result/record readers.

The shared integration fixtures retain source capture, reservation persistence,
start reconciliation and actual recovery. No installed runtime is built here.
"""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import (admission, derived_package, installed_recovery,
                         installed_workflow_state as state, installed_workflows)
from tests.test_installed_reply_rules import context as reply_context, reservation as reply_reservation

ENTRY, WORKFLOW = 'dk-pr-feedback-read', 'workflows/feedback-read.yml'


def context():
    value = reply_context()
    value['skill'] = value['scope']['skill'] = ENTRY
    return value


def reservation():
    # The constructor supplies values only: it never stages a package or opens state.
    _, original, _, value = reply_reservation()
    original['skill'] = ENTRY
    root = Path('/unit/state/installed-sessions') / installed_recovery.request_key(original)
    key = admission.digest({'source': original['original_digest'], 'host': original['host_digest'],
                            'skill': ENTRY, 'target': WORKFLOW})
    binding = value['binding']
    binding['scope'] = copy.deepcopy(original)
    binding['identity'].update(skill=ENTRY, workflow=WORKFLOW)
    binding['pure']['boundaries'][0]['coordinate'] = WORKFLOW + '/feedback/prepare'
    value['workflow']['intent'].update(scope=copy.deepcopy(original), derived_root=str(root / 'packages' / key))
    binding['workflow'] = {name: copy.deepcopy(item) for name, item in value['workflow'].items()
                           if name != 'expected_identity'}
    return value, root, original


def transport():
    value = object.__new__(installed_workflows.FeedbackReadTransport)
    value.context = context()
    value.contract = state.contract(ENTRY)
    value.identity = reservation()[0]['binding']['identity']
    value._caller_deadline = None
    value.engine = Mock(spec=['read_workflow_result', 'read_workflow_gates'])
    return value


def projection(port, status='succeeded'):
    original = port.context['scope']
    return {'version': 1, 'run_id': 'b' * 32, 'status': status, 'package': copy.deepcopy(port.identity),
            'provenance': {'version': 1, 'request_id': original['request_id'],
                'request_digest': original['request_digest'],
                'workspace_digest': hashlib.sha256(original['workspace'].encode()).hexdigest(),
                'source_digest': original['original_digest'], 'host_digest': original['host_digest'],
                'skill': ENTRY, 'purpose': 'workflow'}}


def result(port, status='succeeded', ready=True):
    value = {'version': 1, 'workflow': projection(port, status), 'plan_identity': '9' * 64,
             'terminal': status in ('succeeded', 'failed', 'canceled', 'skipped'),
             'succeeded': status == 'succeeded', 'ready': ready}
    if ready:
        value['outputs'] = {'complete': True, 'provisional': False}
    return value


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('public workflow rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class ResultRules(IsolatedRules):
    def test_engine_success_preserves_independent_boolean_application_completion(self):
        port = transport()
        workflow = {'expected_identity': '9' * 64}
        for complete, provisional in ((False, False), (False, True), (True, False)):
            value = result(port)
            value['outputs'] = {'complete': complete, 'provisional': provisional}
            port.engine.read_workflow_result.return_value = value
            accepted = port.observe(workflow, projection(port))
            self.assertEqual(accepted['status'], 'complete' if complete else 'settled')
            self.assertIs(accepted['complete'], complete)
            self.assertIs(accepted['provisional'], provisional)
        port.engine.read_workflow_result.return_value = result(port, ready=False)
        blocked = port.observe(workflow, projection(port))
        self.assertEqual(blocked['status'], 'blocked')
        self.assertNotIn('complete', blocked)

    def test_root_capture_plan_lifecycle_and_output_substitutions_refuse(self):
        port = transport()
        workflow = {'expected_identity': '9' * 64}
        valid = result(port)
        self.assertEqual(port._observation(valid, workflow, 'b' * 32, result=True), valid)
        self.assertEqual(port._outputs(valid), valid['outputs'])
        mutations = (
            lambda v: v.update(version=True),
            lambda v: v.update(plan_identity='7' * 64),
            lambda v: v['workflow'].update(run_id='8' * 32),
            lambda v: v['workflow']['package'].update(workflow='workflows/main.yml'),
            lambda v: v['workflow']['provenance'].update(request_digest='9' * 64),
            lambda v: v.update(terminal=False), lambda v: v.update(succeeded=False),
            lambda v: v.update(outputs={}), lambda v: v['outputs'].update(complete='true'),
            lambda v: v['outputs'].update(provisional=True),
        )
        for mutate in mutations:
            value = copy.deepcopy(valid)
            mutate(value)
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError):
                port._observation(value, workflow, 'b' * 32, result=True)
                port._outputs(value)

    def test_read_transport_keeps_its_preset_and_rejects_custom_or_write_authority(self):
        tasks = [{'id': name, 'adapter': name, 'kind': kind, 'resources': []}
                 for name, kind in (('read-feedback', 'inspection'),)]
        value = {'original': {'pr': {'url': 'https://github.com/owner/repo/pull/7'},
                              'logical_run': 'original', 'authorizations': {}},
                 'tasks': tasks, 'stages': [{'kind': 'tasks', 'phase': 'tasks',
                                           'groups': [[task['id']] for task in tasks]}],
                 'prompts': [], 'preferences': [], 'effective_permissions': {}, 'options': {},
                 'adapters': {}, 'limits': {}, 'semantic_required': False, 'custom': {'skills': []}}
        port = transport()
        self.assertIsNone(port._check_prepared(value))
        mutations = [lambda v: v.update(semantic_required=True),
                     lambda v: v['custom'].update(skills=['lint']),
                     lambda v: v['effective_permissions'].update(reply={'effective': True}),
                     lambda v: v['tasks'][0].update(adapter='address-feedback')]
        for mutate in mutations:
            changed = copy.deepcopy(value)
            mutate(changed)
            with self.subTest(value=changed), self.assertRaises(admission.AdmissionError):
                port._check_prepared(changed)


class ReservationRules(IsolatedRules):
    def audit(self, value):
        original, root, scope = reservation()
        key = Path(original['workflow']['intent']['derived_root']).name
        values = {root / 'outer-request.json': {'schema_version': 1, 'kind': 'installed_outer_request', 'scope': scope},
                  root / 'workflows' / (root.name + '.json'): value,
                  root / 'packages' / (key + '.json'): {'schema_version': 1, 'key': key,
                      'identity': copy.deepcopy(original['binding']['identity'])}}
        with patch.object(Path, 'exists', lambda path: path in values), \
             patch.object(Path, 'glob', lambda path, pattern: iter(candidate for candidate in values
                 if candidate.parent == path and candidate.match(pattern))), \
             patch.object(Path, 'is_dir', return_value=False), \
             patch.object(derived_package, 'read', side_effect=values.__getitem__):
            installed_recovery.audit(root)

    def test_original_schema_capture_and_configured_fields_require_their_receipt(self):
        valid, root, scope = reservation()
        self.assertEqual(state.validate(valid, root, scope)[1], root)
        self.assertIsNone(self.audit(valid))
        mutations = (
            lambda v: v.update(schema_version=True), lambda v: v.update(schema_version='1'),
            lambda v: v.update(schema_version=2), lambda v: v.update(kind='installed_session_request'),
            lambda v: v.pop('kind'), lambda v: (v.pop('kind'), v.update(version=v.pop('schema_version'))),
            lambda v: v.update(unexpected=True), lambda v: v.update(attempted=1),
            lambda v: v['binding'].update(request_inputs_digest='wrong'),
            lambda v: v['binding']['pure'].update(inputs_digest='a' * 64),
            lambda v: v['binding']['pure'].update(request_digest='a' * 64),
            lambda v: v['binding']['identity'].update(version='99.0.0'),
            lambda v: v['configured'].update(selected_role='replacement'),
            lambda v: v['workflow']['intent'].update(derived_root='/outside/captured/tree'),
            lambda v: v['binding'].update(unexpected=True),
        )
        for mutate in mutations:
            value = copy.deepcopy(valid)
            mutate(value)
            with self.subTest(value=value), self.assertRaises((ValueError, admission.AdmissionError)):
                self.audit(value)

    def test_configured_report_retains_only_typed_original_selection_evidence(self):
        valid, _, _ = reservation()
        pure = valid['binding']['pure']
        configured = valid['configured']
        selected = state.configured({**configured, 'unused_report_payload': 'x' * 100}, pure)
        self.assertEqual(selected, configured)
        self.assertIsNot(selected, configured)
        mutations = [lambda v: v.update(version=True), lambda v: v.update(bound=False),
                     lambda v: v.update(pending=1), lambda v: v.update(admitted=True),
                     lambda v: v.update(selection_binding='captured-config-only'),
                     lambda v: v.update(selected_role='replacement'),
                     lambda v: v.update(selected_runtime='replacement'),
                     lambda v: v.update(identity='wrong'), lambda v: v.update(diagnostics=['refused'])]
        for mutate in mutations:
            value = copy.deepcopy(configured)
            mutate(value)
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError):
                state.configured(value, pure)

    def test_record_bound_counts_the_exact_canonical_utf8_bytes(self):
        value = {'evidence': 'é' * 9}
        size = len(admission.canonical(value))
        self.assertGreater(size, len(str(value)))
        with patch.object(state, 'MAX_RECORD_BYTES', size):
            self.assertIsNone(state.bounded(value))
        with patch.object(state, 'MAX_RECORD_BYTES', size - 1), \
                self.assertRaisesRegex(admission.AdmissionError, 'byte bound'):
            state.bounded(value)
