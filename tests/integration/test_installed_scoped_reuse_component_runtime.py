"""Tests that require the real agent-workflow engine."""
from test_installed_scoped_reuse_component import *
import copy
import importlib.util
import json
import os
from pathlib import Path
import signal
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import yaml
from tests import installed_scoped_reuse_fixture as fixture
from tests.installed_scoped_reuse_component import Owner, ScopedPhase, artifact, identity, read, rows, save
import test_installed_scoped_reuse_component as _offline


def load(name):
    spec = importlib.util.spec_from_file_location('scoped_' + name, fixture.FIXTURE / (name + '.py'))
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_SCOPED_REUSE_RUN') == 'seed',
                     'explicit seed-only actual authorization and owned prerequisites required')
class ScopedSeed(unittest.TestCase):
    def test_strict_seed_acceptance(self):
        component = ScopedPhase(self, 'seed'); component.prepare(); component.execute()


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_SCOPED_REUSE_RUN') == 'reuse',
                     'explicit reuse-only actual authorization and verified seed hash required')
class ScopedReuse(unittest.TestCase):
    def test_original_claim_scoped_hit(self):
        component = ScopedPhase(self, 'reuse'); component.prepare(); component.execute()
