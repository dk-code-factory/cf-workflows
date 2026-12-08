"""Installed scoped admission: pure evidence only, no provider/controller effects."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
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

    def skill_arguments(self):
        return self.arguments(deployment=self.skill_deployment('codex-app-server'), invocation={
            'skills': [self.skill(model='reader-model')],
            'options': {'tasks': [{'task': 'read-feedback', 'skill': 'lint-skill'}], 'finalizers': []}})

    def test_selected_skill_preparation_digests_profiles_without_mutating_internal_sets(self):
        arguments = self.skill_arguments()
        original = copy.deepcopy(arguments)
        prepared = admission.prepare(**arguments)
        self.assertEqual((prepared['preflight'], prepared['structural'], prepared['semantic']),
                         ('prepared', 'pending', None), prepared)
        self.assertNotIn('snapshot', prepared)
        record = prepared['prepared']
        self.assertEqual(record['profiles'], {'task': {admission.CODEX_SKILL_PROFILE}})
        wire = copy.deepcopy(record)
        wire['profiles'] = {'task': [admission.CODEX_SKILL_PROFILE]}
        expected = hashlib.sha256(json.dumps(wire, sort_keys=True, separators=(',', ':'),
            ensure_ascii=False, allow_nan=False).encode()).hexdigest()
        self.assertEqual(prepared['prepared_digest'], expected)
        self.assertEqual(arguments, original)
        self.assertIsInstance(record['profiles']['task'], set)
        with self.assertRaises(TypeError):
            admission.canonical(record)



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

    def test_selected_only_binding_and_snapshot_tracks_captured_configuration(self):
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
        exact['config_sha256'] = 'e' * 64
        changed = scoped_admission.admit(prepared, exact, scope=scope, definition_sha256='d' * 64, engine='fixture-engine')
        self.assertNotEqual(admitted['snapshot_digest'], changed['snapshot_digest'])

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
