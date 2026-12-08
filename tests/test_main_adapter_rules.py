"""Installed main admission/result policies over literal captured values and engine ports."""
import copy
import hashlib
import itertools
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, installed_workflows as workflows, installed_workflow_state as state

RUN = '5' * 32


def identity():
    return {'name': 'cf-workflows', 'version': '0.1.1', 'engine_version': '0.2.14',
            'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml', 'digest': '1' * 64, 'host_digest': '2' * 64}


def scope():
    return {'skill': 'dk-pr-fix', 'request_id': 'original', 'request_digest': '6' * 64,
            'workspace': '/literal/workspace', 'original_digest': '1' * 64, 'host_digest': '2' * 64}


def projection(status='succeeded'):
    current = scope()
    return {'version': 1, 'run_id': RUN, 'status': status, 'package': identity(),
        'provenance': {'version': 1, 'request_id': current['request_id'], 'request_digest': current['request_digest'],
            'workspace_digest': hashlib.sha256(current['workspace'].encode()).hexdigest(),
            'source_digest': current['original_digest'], 'host_digest': current['host_digest'],
            'skill': 'dk-pr-fix', 'purpose': 'workflow'}}


def result(status='succeeded', ready=True):
    value = {'version': 1, 'workflow': projection(status), 'plan_identity': '4' * 64,
             'terminal': status in ('succeeded', 'failed', 'canceled', 'skipped'),
             'succeeded': status == 'succeeded', 'ready': ready}
    if ready: value['outputs'] = {'complete': True, 'ready': True, 'provisional': False, 'clean_review': True}
    return value


def prepared():
    return {'semantic_required': False, 'custom': {'skills': []},
        'original': {'pr': {'url': 'https://github.com/owner/repo/pull/7', 'repository': 'github.com/owner/repo'},
                     'logical_run': 'literal-run', 'authorizations': {}},
        'tasks': [{'adapter': 'address-feedback', 'kind': 'fix', 'writes': True, 'resources': []}], 'stages': [],
        'prompts': [], 'preferences': [], 'effective_permissions': {name: {'effective': False} for name in admission.ACTIONS},
        'options': {key: {'value': value} for key, value in {'tasks': ['address-feedback'], 'finalizers': [],
            'reviewers': [], 'ci': {}, 'merge_method': 'squash', 'accounts': [], 'settings': {},
            'turns': {}, 'requirements': [], 'prohibitions': []}.items()},
        'adapters': {'address-feedback': {'kind': 'fix'}}, 'limits': {'max_tasks': 8}}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('main adapter rule attempted I/O: ' + target)))
        self.transport = object.__new__(workflows.MainTransport)
        self.transport.contract = state.contract('dk-pr-fix')
        self.transport.context = {'scope': scope()}
        self.transport.identity = identity()
        self.transport._caller_deadline = None
        self.workflow = {'expected_identity': '4' * 64}


class MainGuardRules(RuleCase):
    def test_main_guard_rejects_semantic_or_selected_skill_custom_data_before_projection(self):
        self.assertIsNone(self.transport._check_prepared(prepared()))
        for changes in ({'semantic_required': True}, {'custom': {'skills': ['literal-skill']}}):
            value = {**prepared(), **changes, 'profiles': {'selected': {admission.CODEX_SKILL_PROFILE}}}
            with self.subTest(changes=changes), self.assertRaises(admission.AdmissionError) as raised:
                self.transport._check_prepared(value)
            self.assertEqual(raised.exception.path, 'custom')
            self.assertEqual(raised.exception.message, 'the installed main preset accepts no custom inputs')
        value = prepared(); value['original']['pr'] = None
        with self.assertRaises(admission.AdmissionError) as raised:
            self.transport._check_prepared(value)
        self.assertEqual(raised.exception.path, 'request.pr')


class OutputRules(RuleCase):
    def test_all_boolean_outputs_follow_existing_readiness_implication(self):
        for values in itertools.product((False, True), repeat=4):
            outputs = dict(zip(('complete', 'ready', 'provisional', 'clean_review'), values))
            valid = not outputs['ready'] or outputs['complete'] and outputs['clean_review'] and not outputs['provisional']
            with self.subTest(outputs=outputs):
                if valid: self.assertEqual(self.transport._outputs({'outputs': outputs}), outputs)
                else:
                    with self.assertRaises(admission.AdmissionError): self.transport._outputs({'outputs': outputs})

    def test_output_schema_types_and_repository_drafting_proof_are_checked(self):
        good = result()['outputs']
        self.assertEqual(self.transport._outputs({'outputs': {**good, 'repository_drafting': None}}), good)
        for field in good:
            for value in (1, 0, None, 'true', [], {}):
                with self.subTest(field=field, value=value), self.assertRaises(admission.AdmissionError):
                    self.transport._outputs({'outputs': {**good, field: value}})
            with self.subTest(missing=field), self.assertRaises(admission.AdmissionError):
                self.transport._outputs({'outputs': {key: value for key, value in good.items() if key != field}})
        for value in ({**good, 'secret': 'not declared'}, {**good, 'repository_drafting': {'ready': True}}, None):
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError): self.transport._outputs({'outputs': value})


class ObservationRules(RuleCase):
    def observe(self, observed):
        calls = []
        def read(**arguments):
            calls.append(arguments)
            return copy.deepcopy(observed)
        def gates(**arguments):
            self.assertEqual(arguments, {'workflow': self.workflow, 'run_id': RUN})
            return {'version': 1, 'session': copy.deepcopy(observed['workflow']),
                    'plan_identity': '4' * 64, 'gates': []}
        self.transport.engine = SimpleNamespace(read_workflow_result=read, read_workflow_gates=gates)
        value = self.transport.observe(self.workflow, projection())
        self.assertEqual(calls, [{'workflow': self.workflow, 'run_id': RUN}])
        return value

    def test_pending_and_unreadable_terminal_have_no_application_fields(self):
        for status in ('queued', 'running', 'failed', 'canceled', 'skipped', 'succeeded'):
            with self.subTest(status=status):
                value = self.observe(result(status, ready=False))
                self.assertEqual(value['status'], 'waiting' if status in ('queued', 'running') else 'blocked')
                self.assertNotIn('complete', value)
                self.assertNotIn('ready', value)
        value = result(); value['outputs']['ready'] = False
        actual = self.observe(value)
        self.assertEqual(actual['status'], 'complete')
        self.assertTrue(actual['workflow_result']['ready'])
        self.assertFalse(actual['ready'])

    def test_untyped_extra_foreign_and_contradictory_results_refuse(self):
        self.assertEqual(self.observe(result())['status'], 'complete')
        for mutate in (lambda v: v['outputs'].pop('ready'), lambda v: v['outputs'].update(ready=1),
                       lambda v: v['outputs'].update(secret='not declared'), lambda v: v.update(succeeded=False),
                       lambda v: v.update(terminal=False), lambda v: v['workflow'].update(run_id='f' * 32),
                       lambda v: v.update(plan_identity='f' * 64), lambda v: v.update(ready=False),
                       lambda v: v.update(version=True), lambda v: v.update(ready=1),
                       lambda v: v.update(terminal=1), lambda v: v.update(succeeded=1),
                       lambda v: v.update(extra=True)):
            value = result(); mutate(value)
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError): self.observe(value)
        value = result(); value['outputs']['complete'] = False; value['outputs']['ready'] = False
        self.assertEqual(self.observe(value)['status'], 'settled')


class ProjectionRules(RuleCase):
    def test_projection_requires_original_scope_package_run_and_closed_schema(self):
        good = projection()
        self.assertIs(self.transport._projection(good, RUN), good)
        variants = [{**good, 'version': True}, {**good, 'run_id': 'f' * 32}, {**good, 'run_id': 'bad'},
                    {**good, 'extra': True}, {key: value for key, value in good.items() if key != 'package'}]
        for section in ('package', 'provenance'):
            for field in good[section]:
                changed = copy.deepcopy(good); changed[section][field] = 'foreign'
                variants.append(changed)
        for value in variants:
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError): self.transport._projection(value, RUN)


class ConfiguredSelectionRules(RuleCase):
    def test_configured_selection_is_typed_and_excludes_unrelated_report_payload(self):
        pure = {'selected_role': 'selected', 'selected_runtime': 'codex-app-server@0.172.0'}
        good = {'version': 1, 'bound': True, 'pending': True, 'admitted': False,
                'selection_binding': 'actual-configured-runner', **pure, 'identity': '4' * 64}
        self.assertEqual(state.configured({**good, 'unused_report_payload': 'private'}, pure), good)
        self.assertEqual(state.configured({**good, 'pending': False, 'admitted': True}, pure),
                         {**good, 'pending': False, 'admitted': True})
        for field, value in (('version', True), ('bound', 1), ('bound', False), ('pending', 1),
                             ('admitted', 0), ('admitted', True), ('selected_role', 'foreign'),
                             ('selected_runtime', 'foreign'), ('selection_binding', 'invented'),
                             ('identity', 'g' * 64), ('diagnostics', ['refused'])):
            with self.subTest(field=field, value=value), self.assertRaises(admission.AdmissionError):
                state.configured({**good, field: value}, pure)
        for field in good:
            with self.subTest(missing=field), self.assertRaises(admission.AdmissionError):
                state.configured({key: value for key, value in good.items() if key != field}, pure)

    def test_record_limit_counts_exact_canonical_bytes_at_the_inclusive_boundary(self):
        record = {'literal': 'é' * 64, 'attempted': False}
        size = len(admission.canonical(record))
        with patch.object(state, 'MAX_RECORD_BYTES', size): self.assertIsNone(state.bounded(record))
        with patch.object(state, 'MAX_RECORD_BYTES', size - 1), self.assertRaises(admission.AdmissionError) as raised:
            state.bounded(record)
        self.assertEqual(raised.exception.path, 'workflow_reservation')
