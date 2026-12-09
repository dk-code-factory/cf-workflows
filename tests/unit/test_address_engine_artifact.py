"""Genuine pinned engine artifacts; historical bytes retain separate attribution."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from cf_workflows import package
from scripts import check_package_build as build_check
from scripts import container_component_artifacts as artifacts
from tests import public_entry_address_phase_component as phase
from tests.test_plan_admission_engine_runtime import SOURCE_FINGERPRINT






def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
