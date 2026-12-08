"""Actual mounted compiler/source/selected controls, no native execution."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.build_selected_source_request import build
from test_selected_authenticated_component_runtime import ENGINE_COMMIT, ENGINE_FINGERPRINT, WRAPPER




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
