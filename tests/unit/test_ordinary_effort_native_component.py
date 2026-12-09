"""Opt-in actual no-skill requested-control lifecycle; public execution holds."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import signal
import tempfile
import unittest

from cf_workflows import ordinary_effort_component

ROOT = Path(__file__).resolve().parents[2]
ASSETS_SHA256 = 'e7317bfdd0bc93086ad214d77fab7552f3ed1f31ffa380d3b43be2ef6d399823'
# Filled from the reviewed source closure before any build/runtime qualification.
COMPONENT_FILES = {'pkg/clirunner/cf_ordinary_effort_component_test.go': '86c56434a0e833b1f94c4ace095cc5d366453482042d965d21949f4eb7187829', 'pkg/clirunner/cf_selected_native_component_test.go': 'df777f7c9c464ad1159022da9444e6e0e32d5f2b93076ab4b04f150648fb14df', 'pkg/clirunner/cf_selected_native_gateway_test.go': 'bc6485ff195972b96442f1692a4921a5448362c5f7c4b423bbbad342e6cd003e', 'pkg/clirunner/cf_selected_native_loopback_test.go': '0eceba0f5b5874fc5a2d0686603b39592b3222366405c4d0a062d9594fd22f09'}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
