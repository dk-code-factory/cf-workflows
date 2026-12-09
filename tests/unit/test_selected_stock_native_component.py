"""Opt-in genuine native component; exact engine/assets must be frozen first.

This intentionally consumes an explicit reviewed tuple. Missing prerequisites
are incomplete coverage, and the piece runner must reject skipped selectors.
Public CF claim/report acceptance remains held regardless of this component.
The positive Codex component admits empty selected effort. Requested high
selected effort remains unsupported and is not qualified by this component.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.build_selected_native_packet import freeze

ENGINE_COMPONENT_FILES = {
    'pkg/clirunner/cf_selected_native_component_test.go':
        'df777f7c9c464ad1159022da9444e6e0e32d5f2b93076ab4b04f150648fb14df',
    'pkg/clirunner/cf_selected_native_loopback_test.go':
        '0eceba0f5b5874fc5a2d0686603b39592b3222366405c4d0a062d9594fd22f09',
    'pkg/clirunner/cf_selected_native_gateway_test.go':
        'bc6485ff195972b96442f1692a4921a5448362c5f7c4b423bbbad342e6cd003e',
}


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while data := stream.read(1 << 20):
            h.update(data)
    return h.hexdigest()






def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
