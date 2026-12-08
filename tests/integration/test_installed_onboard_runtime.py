"""Tests that require the real agent-workflow engine."""
from test_installed_onboard import *
import copy
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from test_installed_configuration import Engine
from test_installed_dispatch import ClosedEngine
from cf_workflows import (acceptance, admission, configuration, configuration_binding, derived_package,
    dk_pr_fix, installed_configuration, installed_dispatch, installed_recovery, package, recovery,
    runtime_package, writes)
from test_installed_onboard import OnboardFixture
import test_installed_onboard as _offline


def checked_report(task):
    inventory = task['context']['inventory']['sources']
    return {'sources': [{'path': source['path'], 'status': 'inspected' if source['status'] == 'inspected'
                        else 'uninspected'} for source in inventory],
            'rules': [{'text': source['path'] + ' guidance', 'source': source['path'], 'line': 1, 'scope': '.',
                       'authority': 'selected repository rule' if source['selection'] == 'selected' else 'evidence only'}
                      for source in inventory if source['status'] == 'inspected'],
            'facts': [{'fact': 'Documented guidance.', 'source': 'AGENTS.md', 'line': 1, 'documented': True}],
            'configuration': [{'path': path, 'status': 'active'} for path in task['context']['configuration']['paths']],
            'conflicts': [], 'gaps': [], 'outcome': 'Saved configuration and sources inspected.'}


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'source-only generated fixture needs pinned CLI')
class GeneratedOnboard(OnboardFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.fixtures.cleanup)
        base = Path(cls.fixtures.name)
        staged = runtime_package.stage(base / 'stage')
        cli = Path(os.environ['CF_PLAN_ENGINE']).resolve()
        if hashlib.sha256(cli.read_bytes()).hexdigest() != 'edfec0879ac8bf108de0c9757e642ef0db8283ba0da3b0156e1549f956f303a7':
            raise AssertionError('fixture generation requires the authorized old engine artifact')
        cls.generated = {}
        for host in ('codex', 'claude'):
            output = base / host
            completed = subprocess.run([str(cli), 'plugin', 'build', '--target', host, '--output', str(output),
                                        str(staged)], capture_output=True, text=True, timeout=12)
            if completed.returncode:
                raise AssertionError(completed.stdout + completed.stderr)
            cls.generated[host] = output / 'cf-workflows/plugins/cf-workflows'
            binding = next(s for s in package.check(staged)['descriptor']['skills'] if s['name'] == 'dk-repo-onboard')
            expected = package.dispatcher_manifest(staged, binding, build_modes=True)
            actual = json.loads((cls.generated[host] / 'dispatchers/dk-repo-onboard.json').read_bytes())
            if actual != expected:
                raise AssertionError('generated dispatcher must bind this exact staged candidate')

    def generated_positive(self, host):
        shutil.rmtree(self.install)
        shutil.copytree(self.generated[host], self.install)
        self.engine = OnboardEngine(self.install)
        # Load the generated host's own captured package, independently of the
        # source package already imported by the test harness/scripted ports.
        original_modules = {name: value for name, value in sys.modules.copy().items()
                            if name == 'cf_workflows' or name.startswith('cf_workflows.')}
        for name in original_modules:
            del sys.modules[name]
        sys.path.insert(0, str(self.install / 'host'))
        try:
            dispatch = runpy.run_path(str(self.install / 'host/main.py'))['dispatch']
            self.assertEqual(Path(dispatch.__code__.co_filename),
                             self.install / 'host/cf_workflows/installed_dispatch.py')
            self.assert_positive(dispatch(self.context(), self.engine))
        finally:
            sys.path.pop(0)
            for name in list(sys.modules):
                if name == 'cf_workflows' or name.startswith('cf_workflows.'):
                    del sys.modules[name]
            sys.modules.update(original_modules)

    def test_codex_generated_public_onboard_dispatch(self):
        self.generated_positive('codex')

    def test_claude_generated_public_onboard_dispatch(self):
        self.generated_positive('claude')
