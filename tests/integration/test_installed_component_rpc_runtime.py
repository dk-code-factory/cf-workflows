"""Tests that require the real agent-workflow engine."""
from test_installed_component_rpc import *
import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from unittest.mock import patch
import yaml
from scripts import run_test_pieces as runner
from tests import installed_component_rpc_fixture as fixture
from tests import installed_component_rpc_component as component
import dk_pr_fix
import test_initial_runtime as application_fixture
from prfix import runtime_controls as rc
import test_installed_component_rpc as _offline


@contextmanager
def claimed_assignment():
    case = application_fixture.InitialRuntime()
    case.setUp()
    try:
        def inspected(port, native, bindings):
            verified = case.inspected(port, native, bindings)
            evidence = rc.strict_json(verified.evidence_json)
            evidence['controls']['effective_controls']['turn_ceiling'] = 8
            return rc.VerifiedInitialRuntime(verified.inputs_json, rc.go_json(evidence), _seal=rc._VALIDATED)
        with patch.object(rc.RuntimeComponentPort, 'inspect_initial', autospec=True, side_effect=inspected):
            claimed = case.handle(case.envelope('fixture-association'))
        yield case, claimed
    finally:
        case.doCleanups()


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F04G2C_RUN_RPC') == '1',
    'reviewed actual27 bundle/image and explicit post-review execution authorization required')
class InstalledComponentRPCPositive(unittest.TestCase):
    def test_original_installed_claim_retains_actual_rpc_evidence_without_native(self):
        value = component.ComponentRPC(self)
        value.prepare()
        value.execute()


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F04G2C_RUN_RPC') == '1',
    'reviewed actual27 bundle/image and explicit post-review execution authorization required')
class InstalledComponentRPCUnsupported(unittest.TestCase):
    def test_actual_private_inspector_refuses_unsupported_turns_without_extra_claim(self):
        value = component.ComponentRPC(self, negative=True)
        value.prepare()
        value.execute()
