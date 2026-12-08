"""Tests that require the real agent-workflow engine."""
from test_installed_minigraph_component import *
import copy
from contextlib import contextmanager
import fcntl
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import select
import signal
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch
import yaml
from scripts import run_test_pieces as runner
from tests import installed_minigraph_fixture as fixture
import test_installed_minigraph_component as _offline


def transport():
    spec = importlib.util.spec_from_file_location('f03c_fake_gh', fixture.FIXTURE / 'image/fake_gh.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and
    os.environ.get('CF_F03C_RUN_MINIGRAPH') == '1',
    'explicit reviewed bundle/image prerequisites and minigraph execution authorization required')
class InstalledMinigraphCodex(unittest.TestCase):
    def test_four_helper_native_accept_boundary(self):
        from tests.installed_minigraph_component import Minigraph
        component = Minigraph(self)
        component.prepare()
        component.execute()
