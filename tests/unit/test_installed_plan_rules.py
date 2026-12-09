"""Pure prospective-plan rules, independent of package or engine fixtures."""
import copy
import hashlib
import unittest
from unittest.mock import patch

from cf_workflows import admission, installed_plans, scoped_admission


def report(**updates):
    value = {'version': 1, 'kind': 'dispatcher-plan-pure-v1', 'selection_binding': 'captured-config-only',
        'execution_authority': 'none', 'local_runtime': 'not_checked', 'live_conformance': 'not_checked',
        'policy_revision': scoped_admission.POLICY_REVISION, 'bound': True, 'pending': True, 'admitted': False,
        'selected_role': 'selected', 'selected_runtime': installed_plans.CODEX_RUNTIME,
        **{key: '1' * 64 for key in (*scoped_admission.SCOPE_FIELDS, 'identity', 'config_sha256',
                                   'sources_digest', 'inputs_digest')},
        'boundaries': [{'coordinate': 'workflows/main.yml/prepare/prepare', 'kind': 'container',
                        'identity': '2' * 64, 'status': 'pending_execution_admission'}],
        'occurrences': [{'coordinate': 'workflows/main.yml/tasks/*', 'status': 'pending',
                         'role_identity': '3' * 64, 'reason': 'unresolved_occurrence_inputs'}]}
    value.update(updates)
    return value


def validate(value):
    return installed_plans.evidence(value, scope={key: '1' * 64 for key in scoped_admission.SCOPE_FIELDS},
        config_sha256='1' * 64, inputs_sha256='1' * 64, providers={'selected': admission.CODEX_PROVIDER},
        workflow='workflows/main.yml')


class ProspectiveEvidence(unittest.TestCase):
    def setUp(self):
        # The evidence schema consumes values; package staging and engine
        # processes would turn these field checks into integrations again.
        for target in ('pathlib.Path.read_bytes', 'subprocess.Popen'):
            guard = patch(target, side_effect=AssertionError('unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_pending_is_bound_but_does_not_create_a_scoped_admission(self):
        original = report()
        checked = validate(original)
        self.assertEqual(checked, original)
        checked['occurrences'][0]['reason'] = 'Changed after validation.'
        self.assertEqual(original['occurrences'][0]['reason'], 'unresolved_occurrence_inputs')
        with self.assertRaises(admission.AdmissionError):
            scoped_admission.binding(original)
        unsupported = report(bound=False, diagnostics=['unsupported_pending_controls'])
        unsupported.pop('identity')
        self.assertEqual(validate(unsupported), unsupported)

    def test_capture_controls_and_state_tampering_reject(self):
        self.assertEqual(validate(report()), report())
        for key in (*scoped_admission.SCOPE_FIELDS, 'inputs_digest', 'config_sha256', 'policy_revision',
                    'execution_authority', 'selected_runtime', 'selected_role', 'bound', 'pending', 'admitted'):
            with self.subTest(key=key):
                changed = report()
                changed[key] = not changed[key] if isinstance(changed[key], bool) else 'f' * 64
                with self.assertRaises(admission.AdmissionError):
                    validate(changed)
        for mutation in ('unknown', 'duplicate', 'foreign', 'pending_controls', 'missing_reason', 'bad_source'):
            with self.subTest(mutation=mutation):
                changed = report()
                if mutation == 'unknown':
                    changed['provider_capabilities'] = True
                elif mutation == 'duplicate':
                    changed['boundaries'].append(copy.deepcopy(changed['boundaries'][0]))
                elif mutation == 'foreign':
                    changed['occurrences'][0]['coordinate'] = 'workflows/forged.yml/task/run'
                elif mutation == 'pending_controls':
                    changed['occurrences'][0]['effective_controls'] = {'model': 'forged'}
                elif mutation == 'missing_reason':
                    changed['occurrences'][0].pop('reason')
                else:
                    changed['sources_digest'] = 'not a digest'
                with self.assertRaises(admission.AdmissionError):
                    validate(changed)

    def test_exact_go_digest_preserves_unicode_html_escaping_and_value_types(self):
        inputs = {'prompt': '<原文>&\u2028\u2029', 'nested': {'z': False, 'a': [8, None, 'é']}}
        raw = b'{"nested":{"a":[8,null,"\xc3\xa9"],"z":false},"prompt":"\\u003c\xe5\x8e\x9f\xe6\x96\x87\\u003e\\u0026\\u2028\\u2029"}'
        self.assertEqual(installed_plans.inputs_digest(inputs), hashlib.sha256(b'dispatcher-pure-v1\0' + raw).hexdigest())

    def test_materialized_occurrence_controls_are_complete_and_cannot_forge_a_subset(self):
        item = {'coordinate': 'workflows/main.yml/native/task', 'status': 'admitted', 'role_identity': '2' * 64,
            **{key: '3' * 64 for key in ('definition_sha256', 'definition_digest', 'controls_digest', 'output_digest')},
            'effective_controls': {'model': 'configured-codex', 'effort': 'high', 'native_tools': [],
                'broker_grants': [], 'turns': 8, 'turn_ceiling': 100, 'formatting_tool': True}}
        original = report(boundaries=[], occurrences=[item], pending=False, admitted=True)
        self.assertEqual(validate(original), original)
        for key in ('definition_sha256', 'definition_digest', 'controls_digest', 'output_digest'):
            changed = copy.deepcopy(original)
            changed['occurrences'][0].pop(key)
            with self.assertRaises(admission.AdmissionError):
                validate(changed)
        for key, value in (('native_tools', ['Read']), ('broker_grants', [{'tool': 'forged'}]),
                           ('turns', 101), ('effort', 'forged'), ('model', '')):
            changed = copy.deepcopy(original)
            changed['occurrences'][0]['effective_controls'][key] = value
            with self.assertRaises(admission.AdmissionError):
                validate(changed)
        changed = copy.deepcopy(original)
        changed['admitted'] = False
        with self.assertRaises(admission.AdmissionError):
            validate(changed)
