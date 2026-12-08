"""Tests that require the real agent-workflow engine."""
from test_public_entry_address_image_binding import *
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from cf_workflows import admission, dk_pr_fix
from tests import public_entry_address_fixture as original
from tests.ci_grant_witness import identity, closed_schedule
from tests.public_entry_address_component import AddressCodexTerminal
from tests.public_entry_address_image_component import (AddressImageCodexTerminal, AddressImageFixture,
    CASE, FIXTURE, commands)
from tests import public_entry_address_image_prerequisite as prerequisite
from tests.test_ci_grant_witness import Fixture as WitnessFixture
from tests.test_public_entry_address_image import stub, WORLD
from tests.test_public_entry_address_runtime_runtime import HelperFixture, endpoint_module
import action
from prfix import capture
from prfix.core import STATE_ENV, read_artifact, state_directory
from prfix.prepare import _validate_commit_identity
import test_public_entry_address_image_binding as _offline

@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'separate exact address-image runtime authorization required')
class InstalledPublicAddressImageRuntime(unittest.TestCase):
    def test_codex_original_three_roles_terminal_and_lookup_with_address_image(self):
        component = AddressImageCodexTerminal(self); component.prepare(); component.execute()
