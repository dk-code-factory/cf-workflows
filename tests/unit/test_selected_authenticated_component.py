"""Genuine selected helper capability/source/controls; no native execution."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.build_selected_source_request import build

ENGINE_COMMIT = '002bb499323cbb3a46be41f95602a127e3b8854f'
ENGINE_FINGERPRINT = 'f756b603463c9fe29b7b04d3272f918bae7f4c9d390ada6742a141d7c6866322'
WRAPPER = Path(__file__).resolve().parents[1] / 'fixtures/selected_source_consumer.py'
MODES = ('selected', 'selected-stale-owner', 'selected-expired', 'selected-remap', 'selected-final-revoked')




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
