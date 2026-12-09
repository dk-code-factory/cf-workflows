"""Compatibility with the external agent-workflow source and engine."""
from test_dk_pr_fix import *
import ast
from collections import Counter
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from cf_workflows import acceptance, admission, dk_pr_fix, dk_pr_review, configuration_binding, validator_binding, writes
from test_acceptance import Interrupted, Store
from test_semantic import Engine, verdict
import test_dk_pr_fix as _offline




def git(root, *args):
    return subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull, *args], cwd=root, check=True,
                          capture_output=True, env={**os.environ, **GIT_ENV}).stdout.decode().strip()


def clean_install(destination):
    """A copy of the source installation without any developer bytecode caches."""
    shutil.copytree(INSTALL, destination, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    return destination


def workflow_files():
    return {path.name: path.read_text() for path in sorted((INSTALL / 'workflows').glob('*.yml'))}


class PersistentState(_offline.PersistentState):
    test_every_helper_container_declares_the_same_resource = None
    test_namespace_matches_engine_workspace_package_and_resource_contract = None
    test_blocker_is_named_in_package_prerequisites_and_matrix = None
    @unittest.skipUnless(os.environ.get('CF_AGENT_WORKFLOW'),
                         'set CF_AGENT_WORKFLOW to a clone containing the pinned toolchain commit')
    def test_pinned_engine_source_supports_declared_persistent_state(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('check_package_build', ROOT / 'scripts/check_package_build.py')
        build_check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build_check)

        def show(path):
            return subprocess.run(['git', '-C', os.environ['CF_AGENT_WORKFLOW'], 'show',
                                   f'{build_check.TOOLCHAIN_COMMIT}:{path}'],
                                  check=True, capture_output=True).stdout.decode()
        state = show('pkg/workflows/persistent_state.go')
        self.assertIn('filepath.EvalSymlinks(workspace)', state)
        self.assertIn('sha256.Sum256([]byte(workspace))', state)
        self.assertIn('"agent-workflow", "plugin-state", "repositories", hex.EncodeToString(hash[:])', state)
        self.assertIn('filepath.Join(root, binding.Package, binding.Name)', state)
        self.assertIn('Source: source, Target: binding.Target', state)
        self.assertIn('persistent-state requires an admitted package', state)
        launch = show('pkg/runtimeexec/api_container.go')
        self.assertIn('for _, m := range o.PersistentState', launch)
        self.assertIn('runtimeexec.PersistentStateMount{Source: source, Target: binding.Target}', state)
