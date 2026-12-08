"""Recorded installed public-graph inspection; no controller or live runtime."""
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_installed_dispatch_engine_runtime as harness
from cf_workflows import admission, dk_pr_fix
from cf_workflows.installed_plans import PUBLIC_WORKFLOWS, inputs_digest




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
