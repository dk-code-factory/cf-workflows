"""Installed approver projection, authority and result rules without staging or state."""
import copy
import hashlib
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, installed_approvers, installed_workflow_state

ENTRY, HEAD = 'dk-pr-approvers', 'a' * 40
PR = 'https://github.com/owner/repo/pull/7'
OVERRIDE = {'reviewers': ['OriginalUser'], 'team_reviewers': ['original-team']}


def context():
    return {'version': 1, 'skill': ENTRY, 'scope': {'skill': ENTRY, 'workspace': '/unit/repository',
        'original_root': '/unit/installed'}, 'request': {'inputs': {'configuration': None,
            'request': {'pr': PR, 'instructions': 'Select reviewers.'}, 'deployment': {},
            'entry_inputs': {'head': HEAD, 'override': copy.deepcopy(OVERRIDE)}}}}


def prepared():
    options = {**copy.deepcopy(admission.DEFAULTS), 'tasks': ['discover-approvers'], 'finalizers': [], 'reviewers': []}
    return {'original': {'pr': admission.pr_identity(PR, 'request.pr'), 'logical_run': 'original',
                         'original_instructions': 'Select reviewers.', 'authorizations': {}},
            'semantic_required': False, 'custom': {'skills': [], 'prompts': [], 'preferences': []},
            'effective_permissions': {},
            'tasks': [{'id': 'selection', 'adapter': 'discover-approvers', 'kind': 'inspection', 'writes': False}],
            'stages': [{'kind': 'tasks', 'phase': 'tasks', 'groups': [['selection']]}],
            'adapters': {'discover-approvers': {**copy.deepcopy(admission.BUNDLED_ADAPTERS['discover-approvers']),
                         'resources': [], 'history': False, 'head_sensitive': False, 'cacheable': True}},
            'prompts': [], 'preferences': [], 'limits': {},
            'options': {key: {'value': value, 'source': 'default'} for key, value in options.items()}}


def transport():
    value = object.__new__(installed_approvers.ApproversTransport)
    value.context = context()
    value.contract = installed_workflow_state.contract(ENTRY)
    value.workflow = {'intent': {'inputs': {'head': HEAD, 'override': copy.deepcopy(OVERRIDE)}}}
    return value


def outputs():
    return {'complete': True, 'selection': {'status': 'complete', 'complete': True, 'pr': PR,
            'head': HEAD, 'authority': 'none', 'requested': False, 'source': 'override',
            **copy.deepcopy(OVERRIDE), 'reasons': [], 'evidence': {}, 'blockers': [], 'evidence_refs': []}}


class StopBeforeTransport(BaseException):
    pass


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed approver rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(IsolatedRules):
    def test_missing_head_bad_override_and_undeclared_controls_refuse_before_transport(self):
        engine = Mock(spec=['read_workflow_result'])
        mutations = [lambda v: v.pop('head'),
            lambda v: v.update(override={'reviewers': ['@not-a-login'], 'team_reviewers': []}),
            lambda v: v.update(controls={'model': 'ignored'}), lambda v: v.update(options={'model': 'ignored'})]
        with patch.object(installed_approvers, 'ApproversTransport', side_effect=StopBeforeTransport('valid transport boundary')) as source:
            for mutate in mutations:
                supplied = context()
                mutate(supplied['request']['inputs']['entry_inputs'])
                with self.subTest(supplied=supplied), self.assertRaises(admission.AdmissionError):
                    installed_approvers.dispatch(supplied, engine)
            source.assert_not_called()
            with self.assertRaisesRegex(StopBeforeTransport, 'valid transport boundary'):
                installed_approvers.dispatch(context(), engine)
        self.assertEqual(engine.mock_calls, [])

    def test_reserved_head_turns_and_recipient_values_are_checked(self):
        inputs = {'request': 'requests/' + 'a' * 64 + '.json', 'head': HEAD,
                  'override': copy.deepcopy(OVERRIDE), 'turns': 8}
        self.assertIsNone(installed_approvers.check_inputs(inputs))
        for change in ({'head': 'main'}, {'head': HEAD.upper()}, {'turns': True}, {'turns': 0},
                       {'override': {'reviewers': ['@not-a-login'], 'team_reviewers': []}}):
            with self.subTest(change=change), self.assertRaises(admission.AdmissionError):
                installed_approvers.check_inputs({**inputs, **change})


class PreparationRules(IsolatedRules):
    def test_absent_empty_and_explicit_overrides_keep_distinct_request_projection(self):
        for override in (None, {'reviewers': [], 'team_reviewers': []}, OVERRIDE):
            port, record = transport(), prepared()
            selected = port.context['request']['inputs']['entry_inputs']
            if override is None:
                selected.pop('override')
            else:
                selected['override'] = copy.deepcopy(override)
            projected = port._prepared_projection(record)
            document = {'pr': PR, 'instructions': 'Select reviewers.', 'logical_run': 'original'}
            reference = 'requests/' + hashlib.sha256(admission.canonical(document)).hexdigest() + '.json'
            self.assertEqual(projected['request_document'], document)
            self.assertEqual(projected['request_reference'], reference)
            self.assertEqual(projected['inputs'], {'request': reference, 'head': HEAD,
                'override': {} if override is None else override, 'turns': 8})
            if override is not None:
                projected['inputs']['override']['reviewers'].append('AnotherUser')
                self.assertEqual(selected['override'], override)

    def test_prepared_plan_is_one_read_only_selection_with_no_custom_inputs_or_authority(self):
        port, valid = transport(), prepared()
        self.assertIsNone(port._check_prepared(valid))
        mutations = [lambda v: v.update(semantic_required=True), lambda v: v['custom'].update(skills=['custom']),
            lambda v: v['original']['authorizations'].update(request_review={}),
            lambda v: v['effective_permissions'].update(request_review={'effective': True}),
            lambda v: v['tasks'].append(copy.deepcopy(v['tasks'][0])),
            lambda v: v['tasks'][0].update(adapter='read-feedback'),
            lambda v: v['tasks'][0].update(kind='fix'), lambda v: v['tasks'][0].update(writes=True),
            lambda v: v['stages'][0].update(kind='publication')]
        for mutate in mutations:
            changed = copy.deepcopy(valid)
            mutate(changed)
            with self.subTest(value=changed), self.assertRaises(admission.AdmissionError):
                port._check_prepared(changed)


class ResultRules(IsolatedRules):
    def test_foreign_selection_identity_authority_recipients_and_types_refuse(self):
        port = transport()
        self.assertEqual(port._outputs({'outputs': outputs()}), outputs())
        changes = (('head', 'b' * 40), ('pr', 'https://github.com/foreign/repo/pull/8'),
                   ('requested', True), ('authority', 'request_review'), ('reviewers', ['ReplacementUser']),
                   ('complete', 1), ('source', 'automatic'), ('status', 'incomplete'), ('reasons', {}),
                   ('evidence', []), ('blockers', [1]), ('evidence_refs', [1]))
        for key, replacement in changes:
            value = outputs()
            value['selection'][key] = replacement
            with self.subTest(key=key), self.assertRaises(admission.AdmissionError):
                port._outputs({'outputs': value})
        with self.assertRaises(admission.AdmissionError):
            port._outputs({'outputs': {**outputs(), 'complete': False}})

    def test_discovery_incompleteness_and_explicit_empty_override_preserve_their_meaning(self):
        port, value = transport(), outputs()
        empty = {'reviewers': [], 'team_reviewers': []}
        port.workflow['intent']['inputs']['override'] = empty
        value['selection'].update(empty)
        self.assertEqual(port._outputs({'outputs': value}), value)
        port.workflow['intent']['inputs']['override'] = {}
        value['selection'].update(source='automatic', evidence={'digest': 'b' * 64})
        self.assertEqual(port._outputs({'outputs': value}), value)
        value['complete'] = False
        value['selection'].update(complete=False, status='incomplete', blockers=['Discovery evidence is incomplete.'])
        accepted = port._outputs({'outputs': value})
        self.assertFalse(accepted['complete'])
        self.assertFalse(accepted['selection']['requested'])
        self.assertEqual(accepted['selection']['authority'], 'none')
