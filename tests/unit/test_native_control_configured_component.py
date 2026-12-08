"""Opt-in actual configured inspector; no helper socket, container or provider.

CF_PLAN_ENGINE is the separately built immutable component-probe artifact from
scripts/build_native_control_probe.py; its immutable bytes carry the fixture hash.
"""
import base64
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import unittest

from cf_workflows import admission, dk_pr_fix
from scripts.build_native_control_probe import ENGINE_COMMIT, ENGINE_SOURCE_FINGERPRINT, FIXTURE
from test_native_control_delivery import DeliveryFixture

CONFIG = b'''agent-runtime: coder
agents:
  coder:
    provider: codex-app-server
    model: gpt-5.4
    authentication: {mode: native, credential-file: /fixture-unopened/codex-auth.json}
'''




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
