"""The fixed F4 profile grammar uses explicit acquired source bytes."""
import copy
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from tests import issue_f4_runtime as fixed


def literal_profile():
    sources = {'original_engine.py': b'literal original body', 'controller.go': b'literal controller body'}
    return {'version': 1, 'kind': 'issue-f4-original-runtime-profile-v1',
        'status': 'source-only-artifacts-missing',
        'engine_commit': '9a3f89010288cf56d74e2b8ba2daa11f13f06c96',
        'engine_source_fingerprint': '1e1622a22bf3b49222125ca98a8310c62d64f9408d8cc6bb90bd778425123088',
        'common_artifacts': None, 'disposition_artifacts': None,
        'original_caller_seconds': 180, 'piece_seconds': 240, 'authenticated_read_seconds': 2,
        'transaction_hold_seconds': .5, 'controller_ready_seconds': 30,
        'runtime_execution_authorized': False, 'public_disposal': 'held-unregistered',
        'retained_sources': {name: hashlib.sha256(raw).hexdigest() for name, raw in sources.items()}}, sources


class F4RuntimeRules(unittest.TestCase):
    def read_profile(self, value, sources, function):
        def read(path):
            if path == fixed.PROFILE:
                return json.dumps(value).encode()
            self.assertIn(path, {fixed.ROOT / name for name in sources})
            return sources[path.name]
        with patch.object(Path, 'read_bytes', read), \
                patch.object(Path, 'iterdir', return_value=iter(fixed.ROOT / name for name in sources)), \
                patch.object(Path, 'is_file', return_value=True), \
                patch.object(fixed, 'original_source', side_effect=AssertionError('fixture loaded before HOLD')):
            return function()

    def test_literal_closed_profile_retains_hold_before_original_fixture_load(self):
        value, sources = literal_profile()
        self.assertEqual(self.read_profile(value, sources, fixed.contract), value)
        for host in ('codex', 'claude'):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, 'artifacts are missing'):
                self.read_profile(value, sources, lambda: fixed.compatibility(self, host))

    def test_foreign_bounds_source_and_artifact_shape_fail_before_fixture_load(self):
        original, sources = literal_profile()
        changes = (lambda v: v.update(original_caller_seconds=True),
            lambda v: v.update(authenticated_read_seconds=3),
            lambda v: v.update(engine_commit='0' * 40),
            lambda v: v.update(public_disposal='enabled'),
            lambda v: v['retained_sources'].update({'original_engine.py': '0' * 64}),
            lambda v: v.update(common_artifacts={'cli': 'caller-supplied'}))
        for number, change in enumerate(changes):
            damaged = copy.deepcopy(original)
            change(damaged)
            with self.subTest(injury=number), self.assertRaises(ValueError):
                self.read_profile(damaged, sources, lambda: fixed.compatibility(self, 'codex'))
