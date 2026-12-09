"""Compatibility with the external agent-workflow source and engine."""
from test_validator_binding import *
from collections import Counter
import copy
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
from cf_workflows import acceptance, admission, semantic, validator_binding
from test_admission import Fixture
from test_semantic import UNCERTAIN, verdict
import test_validator_binding as _offline



def succeeded(verdict_body, provider='fixture-provider', **outputs):
    """A succeeded `validate` run as the engine records it: no operation receipt."""
    return lambda inputs: {'status': 'succeeded', 'outputs': {'agent': 'agent-ref-1', 'provider': provider,
                                                              'verdict': verdict_body, **outputs}}


def policy_receipt(**changes):
    return {'grant': {'mode': 'read-only', 'provider': 'claude-sdk',
                      'profile': semantic.VALIDATOR_POLICY_PROFILE, 'native_tools': []},
            'agent': 'agent-ref-1', 'invocation_id': 'message-original', 'task_attempt_id': 'attempt-original',
            'session_fingerprint': 'b' * 64, 'formatting_tool': True, **changes}


@unittest.skipUnless(os.environ.get('CF_AGENT_WORKFLOW'),
                     'set CF_AGENT_WORKFLOW to a local agent-workflow clone with the pinned toolchain commit')
class EngineVocabulary(unittest.TestCase):
    """The mapped names against the engine source at the pinned unreleased toolchain commit."""

    def source(self, path):
        import importlib.util
        spec = importlib.util.spec_from_file_location('check_package_build',
                                                      Path(__file__).resolve().parents[2] / 'scripts/check_package_build.py')
        build_check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build_check)
        return subprocess.run(['git', '-C', os.environ['CF_AGENT_WORKFLOW'], 'show',
                               f'{build_check.TOOLCHAIN_COMMIT}:{path}'],
                              check=True, capture_output=True, text=True).stdout

    def test_provider_fields_are_the_engine_provider_capabilities_record(self):
        body = re.search(r'type ProviderCapabilities struct \{(.*?)\n\}', self.source('pkg/workflows/context.go'), re.S)
        self.assertEqual(tuple(re.findall(r'json:"([a-z_]+)"', body.group(1))), validator_binding.ENGINE_PROVIDER_FIELDS)

    def test_mapped_contracts_are_engine_contracts(self):
        listed = re.search(r'func Capabilities\(\) \[\]string \{\s*return \[\]string\{([^}]*)\}',
                           self.source('pkg/workflows/application_actions.go')).group(1)
        constants = dict(re.findall(r'const (\w+) = "([^"]+)"', self.source('pkg/workflows/external_input.go')))
        self.assertIn('DurableExternalInputV1', [name.strip() for name in listed.split(',')])
        self.assertEqual(set(validator_binding.ENGINE_CAPABILITIES), {constants['DurableExternalInputV1']})
        profiles = dict(re.findall(r'const (\w+) = "([^"]+)"', self.source('pkg/clirunner/skill.go')))
        current_profiles = []
        child = {'name': 'read-child', 'prompt': 'Read the selected reference.',
                 'description': 'Read selected reference', 'resources': []}
        for provider, children in ((admission.CLAUDE_PROVIDER, []),
                                   (admission.CLAUDE_PROVIDER, [child]),
                                   (admission.CODEX_PROVIDER, [])):
            agent = {'provider': provider, 'execution': {'mode': 'local'}}
            selected = [{'id': 'selected-skill', 'children': children, 'arguments': ''}]
            [profile] = admission._current_selected_skill_profiles(agent, selected, 'task')
            current_profiles.append(profile)
        self.assertEqual(tuple(current_profiles),
                         (profiles['claudeSkillProfile'], profiles['claudeSkillChildProfile'],
                          profiles['codexSkillProfile']))
        policy = dict(re.findall(r'const (\w+) = "([^"]+)"',
                                 self.source('pkg/clirunner/native_task_policy.go')))
        self.assertEqual(semantic.VALIDATOR_POLICY_PROFILE, policy['claudeNativeReadOnlyProfile'])
