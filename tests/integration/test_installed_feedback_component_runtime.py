"""Tests that require the real agent-workflow engine."""
from test_installed_feedback_component import *
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import yaml
from cf_workflows import admission, package, runtime_package
from scripts import run_test_pieces as runner
from tests import installed_feedback_fixture as fixture
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_feedback_evidence import Closure
from tests import installed_feedback_evidence as evidence
from tests.installed_session_component import Leaf
import test_installed_feedback_component as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'explicit reviewed public-boundary execution authorization required')
class InstalledFeedbackReadBoundary(unittest.TestCase):
    def test_pending_same_request_reentry(self):
        component = FeedbackBoundary(self, 'pending-reentry')
        component.prepare(); component.execute()

    def test_public_canceled_original_root_restart_reentry(self):
        component = FeedbackBoundary(self, 'public-canceled-restart')
        component.prepare(); component.execute()
