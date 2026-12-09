"""Actual pinned-engine internal assessment graphs, with synthetic provider boundaries.

Temporary descriptor bindings expose internal leaves to plugin test. These are
not installed host entry or independent assessment API qualification.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cf_workflows import admission, semantic, validator_binding
from test_admission import Fixture
from test_validator_binding_runtime import ACCEPTED, FakeEngine, policy_receipt, succeeded




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
