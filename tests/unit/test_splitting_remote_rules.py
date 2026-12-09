"""Closed remote route policy runs before any world or Git access."""
import unittest
from unittest.mock import Mock

import dk_pr_fix
from prfix import decisions
from tests import test_splitting_remote_boundary as original
from tests.module_overrides import module_overrides

github = original.load('_split_rules_read_github', original.ROOT / 'fixtures/main_workflow/github.py')
with module_overrides({'github': github}):
    boundary = original.load('_split_rules_world', original.FIXTURE / 'world.py')


class ClosedRemoteRules(unittest.TestCase):
    def test_foreign_routes_refuse_before_world_reads_or_effects(self):
        provider = boundary.GitHub.__new__(boundary.GitHub)
        provider.spec = {'pr': 'https://github.com/fixture/repository/pull/7',
            'evidence': {'metadata': {'number': 7,
                'base': {'repo': {'full_name': 'fixture/repository'}}}}}
        provider.world = Mock(side_effect=AssertionError('forbidden route read world'))
        provider.save = Mock(side_effect=AssertionError('forbidden route saved world'))
        for method, path, body in [('POST', 'repos/foreign/repository/pulls', {}),
                ('PATCH', 'repos/fixture/repository/pulls/7', {}),
                ('POST', 'repos/fixture/repository/issues', {})]:
            with self.subTest(path=path), self.assertRaises(AssertionError) as raised:
                provider.request(method, path, body)
            self.assertEqual(raised.exception.args, ((method, path),))
        with self.assertRaises(AssertionError) as raised:
            provider.pages('repos/foreign/repository/pulls?state=all&per_page=100')
        self.assertEqual(raised.exception.args, ('repos/foreign/repository/pulls?state=all&per_page=100',))
        provider.world.assert_not_called()
        provider.save.assert_not_called()
