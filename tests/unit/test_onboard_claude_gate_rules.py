"""Fresh Claude opt-ins stop at the original physical artifact boundary."""
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import onboard_fresh_claude_component as source
from tests import onboard_fresh_component as original


class ArtifactBoundary(BaseException):
    pass


class FreshClaudeGateRules(unittest.TestCase):
    def record(self):
        return {'cli': '/literal/agent-workflow', 'cli_sha256': 'a' * 64,
            'tuple': '/literal/tuple.json', 'tuple_sha256': 'b' * 64,
            'cli_receipt_sha256': 'c' * 64, 'coordinator_receipt': '/literal/coordinator.json',
            'coordinator_receipt_sha256': 'd' * 64,
            'node': {'path': '/literal/node', 'sha256': 'e' * 64}}

    def environment(self):
        return {'CF_ONBOARD_FRESH_CLAUDE_COMPONENT': '1', 'CF_ONBOARD_FRESH_COMPONENT': '1',
            'CF_PLAN_ENGINE': '/literal/agent-workflow'}

    def test_host_and_original_optins_and_cli_reject_before_artifact_acquisition(self):
        for change, message in (({'CF_ONBOARD_FRESH_CLAUDE_COMPONENT': '0'}, 'fixed Claude component opt-in'),
                ({'CF_ONBOARD_FRESH_COMPONENT': '0'}, 'explicit component opt-in'),
                ({'CF_PLAN_ENGINE': '/usr/bin/false'}, 'fixed qualified CLI path')):
            with self.subTest(change=change), patch.object(source, 'manifest', return_value={'qualification': 'literal'}), \
                    patch.object(original, 'source_manifest', return_value=self.record()), \
                    patch.object(Path, 'resolve', side_effect=ArtifactBoundary) as acquire, \
                    self.assertRaisesRegex(AssertionError, message):
                source.qualify({**self.environment(), **change})
            acquire.assert_not_called()

    def test_valid_original_gates_reach_the_first_physical_tuple_read(self):
        seen = []
        def acquire(path):
            seen.append(path)
            raise ArtifactBoundary
        with patch.object(source, 'manifest', return_value={'qualification': 'literal'}), \
                patch.object(original, 'source_manifest', return_value=self.record()), \
                patch.object(Path, 'resolve', acquire), self.assertRaises(ArtifactBoundary):
            source.qualify(self.environment())
        self.assertEqual(seen, [Path('/literal/tuple.json')])
