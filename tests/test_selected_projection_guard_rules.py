"""Selected projection guards evaluate literal prepared and accepted records."""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, derived_package, dk_pr_fix, semantic
from cf_workflows.installed_selected_semantics import SelectedSemanticTransport
from cf_workflows.validator_binding import BindingError
from tests.test_claude_input_rules import prepared_value


class OriginalReadReached(BaseException):
    pass


def values():
    record = prepared_value()
    record.update(original={'pr': admission.pr_identity('https://github.com/owner/repo/pull/7', 'request.pr'),
        'logical_run': 'selected-original', 'original_instructions': 'Review the selected skill.', 'authorizations': {}},
        options={key: {'value': value, 'source': 'default'} for key, value in copy.deepcopy(admission.DEFAULTS).items()},
        adapters={'review': admission.check_adapter('review', admission.BUNDLED_ADAPTERS['review'], 'unit')},
        prompts=[], preferences=[], limits={})
    prepared = {'prepared': record, 'prepared_digest': admission.preparation_digest(record)}
    manifest = {'key': '7' * 64, 'prepared_digest': prepared['prepared_digest']}
    component = {'original': 'selected-component'}
    proof = {'prepared_digest': prepared['prepared_digest'], 'manifest_key': manifest['key'],
             'manifest_sha256': admission.digest(manifest), 'component': component}
    snapshot = dk_pr_fix.prepared_snapshot(record)
    snapshot.update(resources={'skills': copy.deepcopy(record['skills']), 'configured': {}, 'guidance': {'files': {}}},
        admission_input_digest='d' * 64, capabilities={'purposes': {'validation': 'configuration-validator'},
            'bindings': {'task': {'provider': admission.CLAUDE_PROVIDER, 'scoped_evidence': proof},
                         'configuration-validator': {'provider': admission.CLAUDE_PROVIDER}}})
    admission_input = {'request': {'authorizations': {}}, 'requirements': [], 'prohibitions': [],
        'custom': {'prompts': [], 'instructions': [], 'adapters': {}, 'skills': {'lint-skill': {
            'record': 'invocation.skills[0]', 'references': ['invocation.options.tasks[0]'],
            'files': copy.deepcopy(record['skills']['lint-skill']['files'])}}}}
    expected = {'structural': 'accepted', 'semantic': 'blocked', 'request_id': 'application-request',
        'context_digest': 'a' * 64, 'resource_digest': 'b' * 64, 'capability_digest': 'c' * 64,
        'evidence_refs': ['snapshot:original']}
    structural = {'structural': 'accepted', 'semantic': 'blocked', 'preflight': 'semantic_required',
        'snapshot': snapshot, 'snapshot_digest': admission.digest(snapshot), 'admission_input': admission_input,
        'admission': expected}
    proposal = {'configuration': None, 'invocation': {'skills': [{'model': 'claude-sonnet-4-6'}]}}
    accepted = copy.deepcopy(structural)
    accepted.update(preflight='admitted', semantic='accepted', proposal=copy.deepcopy(proposal), clarifications=[],
        reuse={'reused': {}, 'subjects': [], 'invalidated': {}}, assessment={
            'request_id': expected['request_id'], 'evidence_id': semantic.evidence_id(structural),
            'validator': {'role': admission.VALIDATOR_ROLE, 'definition_sha256': admission.BOOTSTRAP_SHA256,
                'agent': 'configuration-validator', 'claim': 'cfg-assess-' + 'd' * 32,
                'session_id': 'original-session', 'result_ref': 'original-native-result'},
            'summary': 'Accepted original proposal.', 'conflicts': [], 'uncertainties': [], 'resolved': []})
    accepted['admission'].update(semantic='accepted', evidence_refs=['snapshot:original', 'native:original-native-result'])
    port = object.__new__(SelectedSemanticTransport)
    port._selected_prepared, port._selected_target = prepared, {'manifest': manifest, 'component': component}
    port._selected_structural, port._selected_proof, port._selected_proposal = structural, copy.deepcopy(proof), proposal
    port.enclosing_root = Path('/unit/retained/enclosing')
    port.engine = Mock(spec=[])
    return port, accepted, dk_pr_fix.prepared_projection(record)['inputs']


class ProjectionGuardRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('selected projection rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def project(self, port, accepted, inputs, entry='workflows/main.yml'):
        return port._selected_specialization(accepted, inputs=inputs, entry=entry)

    def original_read(self, path):
        self.assertEqual(path, Path('/unit/retained/enclosing/outer-request.json'))
        raise OriginalReadReached('validated projection reached original immutable scope reader')

    def valid_reaches_original_reader(self, port, accepted, inputs):
        with patch.object(Path, 'exists', return_value=True), \
                patch.object(derived_package, 'read', side_effect=self.original_read), \
                self.assertRaises(OriginalReadReached):
            self.project(port, accepted, inputs)
        port.engine.assert_not_called()

    def test_current_preparation_and_original_entry_are_required_before_any_port_read(self):
        port, accepted, inputs = values()
        self.valid_reaches_original_reader(port, accepted, inputs)
        for field in ('_selected_prepared', '_selected_target', '_selected_structural', '_selected_proof'):
            port, accepted, inputs = values()
            setattr(port, field, None)
            with self.subTest(field=field), self.assertRaisesRegex(BindingError, 'no current original preparation'):
                self.project(port, accepted, inputs)
        port, accepted, inputs = values()
        with self.assertRaisesRegex(BindingError, 'no current original preparation'):
            self.project(port, accepted, inputs, entry='workflows/review.yml')

    def test_unaccepted_foreign_or_altered_proposal_and_snapshot_refuse(self):
        mutations = [lambda v: v.update(preflight='waiting'), lambda v: v.update(semantic='rejected'),
            lambda v: v.update(error={'path': 'custom.skills'}),
            lambda v: v['snapshot']['request'].update(original_instructions='Changed request.'),
            lambda v: v.update(snapshot_digest='0' * 64),
            lambda v: v['admission_input']['custom']['skills']['lint-skill'].update(model='wrong'),
            lambda v: v['proposal']['invocation']['skills'][0].update(model='wrong')]
        port, accepted, inputs = values()
        self.valid_reaches_original_reader(port, accepted, inputs)
        for mutate in mutations:
            changed = copy.deepcopy(accepted)
            mutate(changed)
            with self.subTest(accepted=changed), self.assertRaises(BindingError):
                self.project(port, changed, inputs)
        forged = copy.deepcopy(port._selected_structural)
        forged.update(preflight='admitted', semantic='accepted', proposal=copy.deepcopy(port._selected_proposal))
        forged['admission']['semantic'] = 'accepted'
        with self.assertRaises(BindingError):
            self.project(port, forged, inputs)

    def test_original_admission_native_evidence_and_validator_assignment_cannot_be_replaced(self):
        mutations = [lambda v: v['admission'].update(capability_digest='0' * 64),
            lambda v: v['admission'].update(evidence_refs=[]),
            lambda v: v['assessment'].update(request_id='foreign'),
            lambda v: v['assessment'].update(evidence_id='foreign'),
            lambda v: v['assessment']['validator'].update(agent='task'),
            lambda v: v['assessment']['validator'].update(result_ref='foreign'),
            lambda v: v['assessment'].update(conflicts=[{'id': 'c', 'paths': ['request.instructions'],
                                                        'detail': 'Unresolved restriction.'}])]
        port, accepted, inputs = values()
        self.valid_reaches_original_reader(port, accepted, inputs)
        for mutate in mutations:
            changed = copy.deepcopy(accepted)
            mutate(changed)
            with self.subTest(assessment=changed['assessment']), self.assertRaises((BindingError, admission.AdmissionError)):
                self.project(port, changed, inputs)

    def test_prepared_digest_component_proof_and_exact_projected_inputs_remain_bound(self):
        port, accepted, inputs = values()
        self.valid_reaches_original_reader(port, accepted, inputs)
        changed_inputs = copy.deepcopy(inputs)
        changed_inputs['turns'] += 1
        with self.assertRaisesRegex(BindingError, 'original task or inputs'):
            self.project(port, accepted, changed_inputs)
        for field, value in (('prepared_digest', '0' * 64), ('manifest_key', '0' * 64),
                             ('manifest_sha256', '0' * 64), ('component', {'foreign': True})):
            port, accepted, inputs = values()
            port._selected_proof[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(BindingError, 'original task or inputs'):
                self.project(port, accepted, inputs)
