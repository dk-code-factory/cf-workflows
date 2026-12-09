"""Actual configured selected inspector with original CF source and compiler.

Semantic assessment and remote snapshot are scripted. No helper socket,
provider turn, child execution, continuation or recovery is qualified here.
"""
import base64
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix
from test_admission import Fixture
from test_dk_pr_fix_runtime import git
from test_native_control_delivery import DeliveryFixture
import test_native_control_configured_component_runtime as component_fixture
import test_skill_installation_runtime as skill_fixture

CLAUDE_CONFIG = b'''agent-runtime: coder
agents:
  coder:
    provider: claude-sdk
    bridge: fixture-bridge/bridge.mjs
    model: claude-sonnet-4-6
    tools: [Read]
    execution: {mode: local}
    authentication: {mode: native, credential-env: FIXTURE_TOKEN_REFERENCE}
'''




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
