"""Actual authenticated helper/source/configured controls; no provider/container."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest

from scripts.build_native_control_probe import ENGINE_COMMIT, ENGINE_SOURCE_FINGERPRINT
from scripts.build_retained_source_request import build

ROOT = Path(__file__).resolve().parents[2]
WRAPPER = ROOT / 'tests/fixtures/retained_source_consumer.py'




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
