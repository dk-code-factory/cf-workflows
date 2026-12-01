"""Installed scoped admission: pure evidence only, no provider/controller effects."""
import copy
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from cf_workflows import admission, configuration_binding, dk_pr_fix, entries, scoped_admission, semantic
from test_admission import Fixture


def report(definition='d' * 64):
    scope = {key: hashlib.sha256(key.encode()).hexdigest() for key in scoped_admission.SCOPE_FIELDS}
    return {**scope, 'version': 1, 'kind': 'dispatcher-plan-pure-v1',
            'selection_binding': 'captured-config-only', 'execution_authority': 'none',
            'local_runtime': 'not_checked', 'live_conformance': 'not_checked',
            'bound': True, 'pending': False, 'admitted': True,
            'selected_role': 'reader', 'selected_runtime': scoped_admission.RUNTIME,
            'policy_revision': scoped_admission.POLICY_REVISION,
            'identity': '1' * 64, 'config_sha256': '2' * 64, 'sources_digest': '3' * 64,
            'inputs_digest': '4' * 64, 'occurrences': [{
                'coordinate': 'workflows/configure-explain.yml/jobs/explain/steps/0',
                'status': 'admitted', 'role_identity': '5' * 64,
                'definition_sha256': definition, 'definition_digest': '6' * 64,
                'controls_digest': '7' * 64, 'output_digest': '8' * 64,
                'runtime_policy': {'mode': 'read-only', 'provider': admission.CLAUDE_PROVIDER,
                                   'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
                'effective_controls': {'model': 'reader-model', 'effort': '', 'native_tools': [],
                    'broker_grants': [], 'turns': 8, 'turn_ceiling': 32, 'formatting_tool': True}}]}


class ScopedAdmission(Fixture):
    def arguments(self, **changes):
        arguments = {'request': self.request, 'configuration': None,
                     'invocation': {'options': entries.preset('dk-config', 'configure')},
                     'deployment': {**self.deployment, 'agents': {
                         'reader': {'provider': admission.CLAUDE_PROVIDER},
                         'unselected': {'provider': admission.CODEX_PROVIDER}}},
                     'roles': self.roles, 'roots': self.roots}
        return {**arguments, **changes}

    def test_local_preparation_has_no_accepted_snapshot_and_captured_bootstrap_has_no_fallback(self):
        prepared = admission.prepare(**self.arguments())
        self.assertEqual((prepared['preflight'], prepared['structural']), ('prepared', 'pending'))
        self.assertNotIn('snapshot', prepared)
        captured = admission.bootstrap_bytes()
        invocation = {'options': entries.preset('dk-config', 'configure'),
                      'prompts': [{'id': 'custom', 'slot': 'task', 'text': 'Explain carefully.'}]}
        reads = []
        def read(name):
            reads.append(name)
            return captured
        with patch.object(admission, 'BOOTSTRAP_DEFINITION', self.base / 'absent' / 'validator.toml'):
            custom = admission.prepare(**self.arguments(invocation=invocation), read_asset=read)
            self.assertEqual(custom['preflight'], 'prepared', custom)
            self.assertEqual(reads, ['bootstrap/configuration-validator.toml'])
            rejected = admission.prepare(**self.arguments(invocation=invocation), read_asset=lambda name: b'changed')
            self.assertEqual(rejected['preflight'], 'rejected')

    def test_selected_only_binding_and_stable_snapshot_do_not_depend_on_exact_assignment_hash(self):
        prepared = admission.prepare(**self.arguments())
        evidence = report()
        scope = {key: evidence[key] for key in scoped_admission.SCOPE_FIELDS}
        admitted = scoped_admission.admit(prepared, evidence, scope=scope, definition_sha256='d' * 64, engine='fixture-engine')
        self.assertEqual(admitted['preflight'], 'admitted', admitted)
        bindings = admitted['snapshot']['capabilities']['bindings']
        self.assertEqual(list(bindings), ['reader'])
        self.assertEqual(bindings['reader']['provider'], admission.CLAUDE_PROVIDER)
        self.assertNotIn('capabilities', bindings['reader'])
        exact = copy.deepcopy(evidence)
        exact.update(identity='a' * 64, inputs_digest='b' * 64)
        exact['occurrences'][0]['controls_digest'] = 'c' * 64
        exact['occurrences'][0]['role_identity'] = 'f' * 64
        repeated = scoped_admission.admit(prepared, exact, scope=scope, definition_sha256='d' * 64, engine='fixture-engine')
        self.assertEqual(admitted['snapshot_digest'], repeated['snapshot_digest'])
        exact['config_sha256'] = 'e' * 64
        changed = scoped_admission.admit(prepared, exact, scope=scope, definition_sha256='d' * 64, engine='fixture-engine')
        self.assertNotEqual(admitted['snapshot_digest'], changed['snapshot_digest'])
        prepared['prepared']['original']['original_instructions'] += ' changed'
        with self.assertRaises(admission.AdmissionError):
            scoped_admission.admit(prepared, evidence, scope=scope, definition_sha256='d' * 64, engine='fixture-engine')

    def test_pending_replay_foreign_definition_and_authority_controls_reject(self):
        baseline = report()
        scope = {key: baseline[key] for key in scoped_admission.SCOPE_FIELDS}
        changes = [
            lambda r: r.update(pending=True), lambda r: r.update(bound=False),
            lambda r: r.update(selection_binding='actual-configured-runner'),
            lambda r: r.update(request_digest='f' * 64),
            lambda r: r.update(selected_role='other'),
            lambda r: r.update(selected_runtime='codex-app-server@0.172.0'),
            lambda r: r.update(boundaries=[{'kind': 'helper'}]),
            lambda r: r['occurrences'][0].update(definition_sha256='e' * 64),
            lambda r: r['occurrences'][0].update(role_identity='invalid'),
            lambda r: r['occurrences'][0]['effective_controls'].update(native_tools=['Read']),
            lambda r: r['occurrences'][0]['effective_controls'].update(broker_grants=[{'server': 'engine'}]),
            lambda r: r['occurrences'][0]['effective_controls'].update(effort='high'),
            lambda r: r['occurrences'][0]['effective_controls'].update(turns=0),
            lambda r: r['occurrences'][0]['effective_controls'].update(formatting_tool=False),
            lambda r: r['occurrences'][0]['effective_controls'].update(model='other'),
            lambda r: r['occurrences'][0]['runtime_policy'].update(profile='fixture'),
            lambda r: r['occurrences'][0].update(status='pending'),
        ]
        for change in changes:
            candidate = copy.deepcopy(baseline)
            change(candidate)
            with self.subTest(candidate=candidate), self.assertRaises(admission.AdmissionError):
                scoped_admission.binding(candidate, scope=scope, definition_sha256='d' * 64,
                                         model='reader-model', providers={'reader': admission.CLAUDE_PROVIDER})

    def test_existing_entry_preflight_uses_typed_port_after_local_rejections(self):
        definition = hashlib.sha256((dk_pr_fix.INSTALL / configuration_binding.DEFINITION).read_bytes()).hexdigest()
        evidence = report(definition)
        class Port:
            admission_engine = 'fixture-engine'
            admission_mode = 'explain'
            read_asset = None
            admission_scope = {key: evidence[key] for key in scoped_admission.SCOPE_FIELDS}
            def __init__(self):
                self.calls = []
            def verify_installation(self):
                dk_pr_fix.verify_installation(dk_pr_fix.INSTALL)
            def prepare_admission(self, prepared):
                self.calls.append('pure')
                return copy.deepcopy(evidence)
            def capabilities(self):
                raise AssertionError('scoped admission must not query provider booleans')
        port = Port()
        kwargs = dict(request=self.request, deployment=self.arguments()['deployment'], repository=self.repo,
                      transport=port, controls={'model': 'reader-model'})
        accepted = entries.preflight('dk-config', **kwargs)
        self.assertEqual(accepted['preflight'], 'admitted', accepted)
        self.assertEqual(port.calls, ['pure'])
        port.calls.clear()
        baseline = copy.deepcopy(evidence)
        evidence['pending'] = True
        rejected = entries.preflight('dk-config', **kwargs)
        self.assertEqual(rejected['preflight'], 'rejected', rejected)
        evidence.clear()
        evidence.update(baseline)
        port.calls.clear()
        for changes in ({'controls': {'reasoning_effort': 'high'}},
                        {'invocation': {'prompts': [{'id': 'x', 'slot': 'task', 'text': 'Custom'}]}},
                        {'request': {**self.request, 'authorizations': {'push': {}}}}):
            rejected = entries.preflight('dk-config', **{**kwargs, **changes})
            self.assertEqual(rejected['preflight'], 'rejected', rejected)
        (self.repo / 'docs/guide.md').unlink()
        rejected = entries.preflight('dk-config', **kwargs)
        self.assertEqual(rejected['preflight'], 'rejected', rejected)
        self.assertEqual(port.calls, [])


if __name__ == '__main__':
    unittest.main()
