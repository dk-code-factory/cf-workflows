"""Generated host plus original engine/native lifecycle; no live provider/container.

The closed submitted393 tuple is a component prerequisite, not the release pin.
The unchanged reviewed main controller replaces only container execution with
real original helpers. The app-server wire response alone is synthetic.
"""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, installed_workflow_state, recovery, runtime_package
from scripts import check_package_build as build
from tests import test_installed_main_engine_runtime as main
from tests.test_installed_dispatch_engine_runtime import snapshot

COMMIT = '4e7a46f847de4c562e6891e03fbd0555a9e0cdc7'
FINGERPRINT = '9ce137cdd30db307c163a935290cc6883bba965f5c8e7c1a699e012783cc6d7d'
FIXTURES = Path(__file__).resolve().parents[1]/'fixtures/repository_drafting'




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
