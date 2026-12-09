"""Original public description with genuine helpers/native lifecycle; offline ports.

The closed 1f3 source tuple is a component input, not a released engine pin.
The unchanged reviewed controller runs installed helpers locally. Provider and
GitHub responses are scripted; no image, stock host or live conformance is proved.
"""
from collections import Counter
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, drafting, installed_recovery, installed_workflow_state, recovery, runtime_package
from scripts import check_package_build as build
from tests import test_installed_main_engine_runtime as main
from tests.test_installed_dispatch_engine_runtime import read_only, snapshot

COMMIT = '1f3c991604866064df7b1d4b0d818578b365bd68'
FINGERPRINT = '78e0f89f0515b92ce1817b7c31ffc909c9fbac1643f2fe801f5452c55e5103d9'
ENTRY = 'dk-pr-description'
DESCRIPTION_FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/description'
FIXTURE = DESCRIPTION_FIXTURES / 'manifest.json'


def controller_identity(cli, binary):
    expected = json.loads(FIXTURE.read_text())['controller']
    return {'commit': COMMIT, 'source_fingerprint': FINGERPRINT,
        'fixture_sources': expected['fixture_sources'],
        'cli_sha256': hashlib.sha256(Path(cli).read_bytes()).hexdigest(),
        'binary_sha256': hashlib.sha256(Path(binary).read_bytes()).hexdigest()}



def completed_observation_end(record, snapshot, original_deadline, now_ns):
    """A new read-only caller action cannot renew an incomplete original run."""
    assert record['status'] == 'succeeded', 'only an already-completed original root may be observed anew'
    assert snapshot['caller_deadline'] == original_deadline, 'original execution deadline changed'
    return math.nextafter((now_ns + 30_000_000_000) / 1e9, -math.inf)


class DescriptionFixtureIdentity(unittest.TestCase):
    def test_closed_sources_and_original_native_draft_shape(self):
        manifest = json.loads(FIXTURE.read_text())
        self.assertEqual(manifest['engine'], {'commit': COMMIT, 'source_fingerprint': FINGERPRINT, 'version': '0.2.19'})
        for name, digest in manifest['sources'].items():
            self.assertEqual(hashlib.sha256((main.FIXTURES / name).read_bytes()).hexdigest(), digest, name)
        self.assertEqual(hashlib.sha256((DESCRIPTION_FIXTURES / 'helper.py').read_bytes()).hexdigest(),
                         manifest['driver_sha256'])
        self.assertEqual(manifest['controller']['sha256'],
                         'fc55e53522cbaaa6ee18bb2fdac976983ba5e30494a12434181fab21e260cadf')
        self.assertEqual(manifest['controller']['receipt_sha256'],
                         'ba9f91a4fada446b27d4f80889cc88ebc242f92b97167da7b63ef7b2bf18ae82')
        import runpy
        report = runpy.run_path(str(main.FIXTURES / 'reports.py'))['report']
        with __import__('tempfile').TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'AGENTS.md').write_text('Read the original diff.\n')
            result = report({'task': {'kind': 'description', 'checklist': []},
                'drafting': {'entry': ENTRY}}, root)
        draft = json.loads(result['deliverables'])['draft']
        self.assertEqual(draft['title'], 'Set fixture value to 2')
        self.assertEqual(draft['claims'][0]['sources'], ['diff'])
        self.assertEqual(result['operations'], [])
        self.assertEqual(result['changes'], [])
        self.assertEqual(drafting.preset(ENTRY)['tasks'], ['describe-pr', {'stage': 'publication'}])







def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
