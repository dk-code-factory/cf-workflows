"""Component receipt and opt-in policy validation with literal values/read ports."""
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission, component_controls as controls, installed_admission

CONFIG = b'agent-runtime: selected\n'
DEFINITION = b'role: literal selected role\n'
ORIGINAL = Path('/literal/original')
DERIVED = Path('/literal/derived')
REPOSITORY = Path('/literal/repository')


def component():
    return {'intent': {'scope': {'original_digest': '5' * 64, 'host_digest': '6' * 64,
                'request_digest': '7' * 64, 'workspace': str(REPOSITORY)},
            'derived_root': str(DERIVED), 'derived_digest': '4' * 64,
            'inputs': {'turns': 8, 'request': 'requests/' + '8' * 64 + '.json'},
            'secret_refs': {'github_token': 'CF_WORKFLOWS_GITHUB_TOKEN'}},
        'component': controls.COMPONENT, 'job': 'initial', 'step': 1, 'inputs_classification': 'nonsecret',
        'inputs': {'mode': 'initial', 'definition': 'leaf', 'turns': 8},
        'original_component_file_sha256': hashlib.sha256(b'original component\n').hexdigest(),
        'derived_component_file_sha256': hashlib.sha256(b'derived component\n').hexdigest()}


def evidence(value=None):
    value = component() if value is None else value
    scope = value['intent']['scope']
    domain = 'native-occurrence-reuse-v1'
    workspace = controls.digest(scope['workspace'], domain)
    return {'version': 1, 'kind': 'dispatcher-component-controls-v1', 'identity': 'a' * 64,
        'status': 'controls_admitted', 'execution_authority': 'none', 'task_payload': 'not_validated',
        'provenance': {'caller_digest': 'b' * 64, 'original_package_digest': scope['original_digest'],
            'derived_package_digest': value['intent']['derived_digest'], 'host_digest': scope['host_digest'],
            'request_digest': scope['request_digest'], 'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
            'component': controls.COMPONENT, 'coordinate': controls.COORDINATE,
            **{key: value[key] for key in ('original_component_file_sha256', 'derived_component_file_sha256')},
            'original_closure_digest': 'c' * 64, 'derived_closure_digest': 'd' * 64, 'catalog_digest': 'e' * 64,
            'config_sha256': hashlib.sha256(CONFIG).hexdigest(), 'sources_digest': 'f' * 64,
            'inputs_digest': controls.digest(value['inputs'], 'dispatcher-component-controls-v1')},
        'definition_sha256': hashlib.sha256(DEFINITION).hexdigest(), 'definition_digest': '1' * 64,
        'output_digest': '2' * 64, 'selected_role': 'selected', 'selected_runtime': 'codex-app-server@0.172.0',
        'effective_controls': {'model': 'configured', 'effort': '', 'native_tools': [], 'broker_grants': [],
            'turns': 8, 'turn_ceiling': 8, 'formatting_tool': True},
        'scoped': {'version': 1, 'status': 'admitted', 'runtime_identity': '3' * 64,
            'workspace_identity': workspace, 'skill_status': 'none',
            'identity': controls.digest(['3' * 64, workspace, 'none', ''], domain)}}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('component rule attempted I/O: ' + target)))


class ReceiptRules(RuleCase):
    def check(self, value):
        return controls.validate(value, component=component(), config_sha256=hashlib.sha256(CONFIG).hexdigest(),
            definition_sha256=hashlib.sha256(DEFINITION).hexdigest(), selected_role='selected')

    def rejects(self, value, reason=None):
        with self.assertRaises(controls.ControlsError) as raised:
            self.check(value)
        if reason is not None: self.assertEqual(str(raised.exception), reason)

    def test_malformed_or_other_proof_domains_cannot_become_controls(self):
        self.assertEqual(self.check(evidence()), evidence())
        for key, value in [('version', True), ('kind', 'dispatcher-plan-pure-v1'), ('execution_authority', 'start'),
                           ('task_payload', 'validated'), ('identity', ''), ('extra', 'unexpected')]:
            with self.subTest(key=key): self.rejects({**evidence(), key: value})
        changed = evidence(); changed.pop('scoped')
        self.rejects(changed, 'component_schema_invalid')

    def test_omitted_or_empty_baseline_fields_are_valid(self):
        self.assertEqual(self.check(evidence()), evidence())
        for scoped, key in ((False, 'reason'), (True, 'reason'), (True, 'skill_identity')):
            value = evidence()
            (value['scoped'] if scoped else value)[key] = ''
            with self.subTest(scoped=scoped, key=key): self.assertEqual(self.check(value), value)
        original = evidence()
        checked = self.check(original)
        checked['effective_controls']['model'] = 'changed'
        checked['provenance']['caller_digest'] = '0' * 64
        self.assertEqual(original, evidence())

    def test_present_baseline_fields_reject_nonempty_or_nonstring_values(self):
        for scoped, key, reason in ((False, 'reason', 'component_domain_invalid'),
                                   (True, 'reason', 'component_scoped_not_admitted'),
                                   (True, 'skill_identity', 'component_baseline_only')):
            for value in (False, 0, None, [], {}, True, 1, 'unsupported'):
                changed = evidence()
                (changed['scoped'] if scoped else changed)[key] = value
                with self.subTest(scoped=scoped, key=key, value=value): self.rejects(changed, reason)

    def test_foreign_captured_provenance_and_definition_reject(self):
        fields = ('original_package_digest', 'derived_package_digest', 'host_digest', 'request_digest',
                  'workspace_digest', 'component', 'coordinate', 'original_component_file_sha256',
                  'derived_component_file_sha256', 'config_sha256', 'inputs_digest')
        for field in fields:
            changed = evidence(); changed['provenance'][field] = '9' * 64
            with self.subTest(field=field): self.rejects(changed, 'component_provenance_changed')
        for field in ('definition_sha256', 'selected_role', 'selected_runtime'):
            changed = evidence(); changed[field] = '9' * 64
            with self.subTest(field=field): self.rejects(changed, 'component_selection_changed')

    def test_unsupported_selected_skills_and_changed_scoped_controls_reject(self):
        for status in ('pending', 'inactive', 'unsupported'):
            with self.subTest(status=status): self.rejects({**evidence(), 'status': status}, 'component_not_admitted')
        for scoped in ({'skill_status': 'admitted', 'skill_identity': 'a' * 64}, {'version': True},
                       {'workspace_identity': 'b' * 64}, {'identity': 'c' * 64}):
            changed = evidence(); changed['scoped'].update(scoped)
            with self.subTest(scoped=scoped): self.rejects(changed)
        for value in (True, 7):
            changed = evidence(); changed['effective_controls']['turns'] = value
            with self.subTest(turns=value): self.rejects(changed, 'component_controls_unsupported')

    def test_receipt_sections_are_closed_and_all_attested_identities_are_sha256(self):
        for section in (None, 'provenance', 'effective_controls', 'scoped'):
            original = evidence() if section is None else evidence()[section]
            for missing in original:
                changed = evidence()
                target = changed if section is None else changed[section]
                target.pop(missing)
                with self.subTest(section=section, missing=missing): self.rejects(changed)
            changed = evidence()
            (changed if section is None else changed[section])['foreign'] = True
            with self.subTest(section=section, extra=True): self.rejects(changed)
        identities = [(None, key) for key in ('identity', 'definition_digest', 'output_digest')]
        identities += [('provenance', key) for key in ('caller_digest', 'original_closure_digest',
                         'derived_closure_digest', 'catalog_digest', 'sources_digest')]
        identities += [('scoped', 'runtime_identity')]
        for section, key in identities:
            for value in ('', 'A' * 64, 'a' * 63, 'g' * 64, None, True, 1):
                changed = evidence()
                (changed if section is None else changed[section])[key] = value
                with self.subTest(section=section, key=key, value=value): self.rejects(changed, 'component_identity_invalid')

    def test_effective_controls_require_bounded_baseline_values_and_exact_types(self):
        for effort in ('', 'minimal', 'low', 'medium', 'high', 'xhigh'):
            changed = evidence(); changed['effective_controls']['effort'] = effort
            self.assertEqual(self.check(changed), changed)
        for field, value in (('model', ''), ('model', ' '), ('model', 'x' * 513), ('model', None),
                             ('effort', 'max'), ('native_tools', ['read']), ('broker_grants', ['write']),
                             ('formatting_tool', 1), ('formatting_tool', False), ('turn_ceiling', True),
                             ('turn_ceiling', 7), ('turn_ceiling', 0), ('turns', 8.0)):
            changed = evidence(); changed['effective_controls'][field] = value
            with self.subTest(field=field, value=value): self.rejects(changed, 'component_controls_unsupported')
        changed = evidence(); changed['effective_controls'].update(model='x' * 512, turn_ceiling=9)
        self.assertEqual(self.check(changed), changed)


class InspectionRules(RuleCase):
    def setUp(self):
        super().setUp()
        self.identity = {'digest': '4' * 64}
        self.calls = []
        self.mutate = lambda value: None
        self.documents = {(ORIGINAL, controls.COMPONENT): b'original component\n',
            (DERIVED, controls.COMPONENT): b'derived component\n',
            (DERIVED, 'workflows/agents/leaf.yaml'): DEFINITION, (REPOSITORY, 'agents.yml'): CONFIG}
        def read(root, path, where):
            self.calls.append(('read', root, path, where))
            return self.documents[(root, path)]
        self.enterContext(patch.object(admission, 'read_file', side_effect=read))
        def inspect(*, component):
            self.calls.append(('inspect', copy.deepcopy(component)))
            value = evidence(component)
            self.mutate(value)
            return value
        self.transport = SimpleNamespace(install=ORIGINAL, roots={'repository': REPOSITORY},
            context={'scope': component()['intent']['scope']}, engine=SimpleNamespace(
                inspect_component_controls_v1=inspect, package_identity=lambda **kw: self.identity))

    def inspect(self):
        return controls.inspect(self.transport, root=DERIVED, identity=self.identity,
            inputs=component()['intent']['inputs'], selected_role='selected', config=CONFIG)

    def test_inspect_builds_the_fixed_component_from_independent_original_and_derived_bytes(self):
        actual = self.inspect()
        self.assertEqual(actual, {'status': 'inspected', 'evidence': evidence()})
        queries = [call[1] for call in self.calls if call[0] == 'inspect']
        self.assertEqual(queries, [component()])
        self.assertEqual(self.calls[-1], ('read', REPOSITORY, 'agents.yml', 'engine_configuration'))
        self.assertNotIn('request', queries[0]['inputs'])
        self.assertNotIn('prompt', queries[0]['inputs'])

    def test_changed_capture_or_engine_failure_returns_only_bounded_diagnostic(self):
        self.assertEqual(self.inspect()['status'], 'inspected')
        self.transport.engine.package_identity = lambda **kw: {'digest': '9' * 64}
        self.assertEqual(self.inspect(), {'status': 'unsupported', 'reason': 'component_capture_changed'})
        def failed(**kw): raise RuntimeError('PRIVATE source and credential detail')
        self.transport.engine.inspect_component_controls_v1 = failed
        self.assertEqual(self.inspect(), {'status': 'unsupported', 'reason': 'component_inspection_failed'})

    def test_changed_configuration_and_reader_errors_do_not_escape_private_details(self):
        self.documents[(REPOSITORY, 'agents.yml')] = b'changed capture'
        self.assertEqual(self.inspect(), {'status': 'unsupported', 'reason': 'component_capture_changed'})
        for error in (OSError('PRIVATE source'), ValueError('PRIVATE source'), RuntimeError('PRIVATE credential')):
            with self.subTest(error=error), patch.object(admission, 'read_file', side_effect=error):
                self.assertEqual(self.inspect(), {'status': 'unsupported', 'reason': 'component_inspection_failed'})
        self.mutate = lambda value: value.update(execution_authority='start')
        self.assertEqual(self.inspect(), {'status': 'unsupported', 'reason': 'component_domain_invalid'})


class RequestReached(BaseException):
    pass


class IngressRules(RuleCase):
    def test_ingress_option_is_typed_and_limited_to_feedback_read_inspection(self):
        for skill, phase, value in (('dk-pr-fix', 'inspect', True), ('dk-pr-feedback-read', 'admit', True),
                                    ('dk-pr-feedback-read', 'inspect', 1), ('dk-pr-feedback-read', 'run', False)):
            with self.subTest(skill=skill, phase=phase, value=value):
                context = {'skill': skill, 'scope': {'skill': skill}, 'request': {'inputs': {
                    'schema_version': 1, 'kind': 'cf-workflows-admission', 'request': {}, 'deployment': {},
                    'configuration': None, 'phase': phase, 'component_controls': value}}}
                with self.assertRaises(admission.AdmissionError) as raised:
                    installed_admission.dispatch(context, object(), retained_root=Path('/literal/retained'))
                self.assertEqual(raised.exception.path, 'inputs.component_controls')
        for value in (False, True):
            context = {'skill': 'dk-pr-feedback-read', 'scope': {'skill': 'dk-pr-feedback-read'},
                'request': {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
                    'request': {}, 'deployment': {}, 'configuration': None,
                    'phase': 'inspect', 'component_controls': value}}}
            with patch.object(admission, 'resolve_request', side_effect=RequestReached), self.assertRaises(RequestReached):
                installed_admission.dispatch(context, object(), retained_root=Path('/literal/retained'))


class DigestRules(RuleCase):
    def test_digest_uses_go_json_escaping_stable_keys_and_an_explicit_proof_domain(self):
        value = {'z': '\u2028\u2029', 'a': '<&>é'}
        raw = '{"a":"\\u003c\\u0026\\u003eé","z":"\\u2028\\u2029"}'.encode()
        expected = hashlib.sha256(b'literal-domain\0' + raw).hexdigest()
        self.assertEqual(controls.digest(value, 'literal-domain'), expected)
        self.assertEqual(controls.digest({'a': '<&>é', 'z': '\u2028\u2029'}, 'literal-domain'), expected)
        self.assertNotEqual(controls.digest(value, 'other-domain'), expected)
        for value in (float('nan'), float('inf'), float('-inf')):
            with self.subTest(value=value), self.assertRaises(ValueError): controls.digest(value, 'literal-domain')
