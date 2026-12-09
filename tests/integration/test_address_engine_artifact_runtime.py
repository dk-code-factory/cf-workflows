"""Tests that require the real agent-workflow engine."""
from test_address_engine_artifact import *
import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from cf_workflows import package
from scripts import check_package_build as build_check
from scripts import container_component_artifacts as artifacts
from tests import public_entry_address_phase_component as phase
from tests.test_plan_admission_engine_runtime import SOURCE_FINGERPRINT
import test_address_engine_artifact as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_BUNDLE'),
                     'explicit genuine engine artifact component inputs required')
class CurrentArtifact(unittest.TestCase):
    def test_current_pinned_CLI_and_both_guardians_match_original_verified_bundle(self):
        bundle = Path(os.environ['CF_F03F_BUNDLE']).resolve(strict=True)
        cli = Path(os.environ['CF_PLAN_ENGINE']).resolve(strict=True)
        original = artifacts._load(bundle)
        self.assertEqual(original['build']['commit'], build_check.TOOLCHAIN_COMMIT)
        self.assertEqual(original['build']['source_fingerprint'], SOURCE_FINGERPRINT)
        consumer = artifacts._load(cli.parent, original['build'], check_key=False)
        self.assertEqual(consumer, original)
        self.assertEqual(hashlib.sha256(cli.read_bytes()).hexdigest(), original['sha256']['agent-workflow'])
        observed = subprocess.run([str(cli), 'version'], capture_output=True, check=True,
                                  timeout=3, env={'PATH': os.defpath, 'LANG': 'C.UTF-8'})
        actual = json.loads(observed.stdout)
        expected_version = package.parse_descriptor((package.ROOT / 'plugin.yaml').read_bytes())['engine-version']
        self.assertEqual({key: actual[key] for key in ('commit', 'source_fingerprint', 'version', 'dirty')},
            {'commit': build_check.TOOLCHAIN_COMMIT, 'source_fingerprint': SOURCE_FINGERPRINT,
             'version': expected_version, 'dirty': 'false'})
        self.assertEqual(artifacts._load(bundle), original)
        self.assertEqual(artifacts._load(cli.parent, original['build'], check_key=False), original)


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_ADDRESS_HISTORICAL_ARTIFACTS') == '1',
                     'explicit original historical artifact tuple required')
class HistoricalArtifact(unittest.TestCase):
    def test_original_frozen892388_CLI_bundle_and_guardians_still_match(self):
        binding = phase.runtime_contract()
        expected = {'CF_PLAN_ENGINE': binding['engine']['CLI'], 'CF_F03F_BUNDLE': binding['engine']['bundle']}
        with patch.dict(os.environ, expected):
            self.assertEqual(phase.runtime_binding(), binding)
