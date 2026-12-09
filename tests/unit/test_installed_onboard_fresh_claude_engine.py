"""Prepared original fresh Claude onboarding on the immutable a039 tuple."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import acceptance,admission,recovery,runtime_package
from tests import onboard_fresh_component as source
from tests import onboard_fresh_claude_component as fixed
from tests import test_installed_session_engine_runtime as sessions
from tests import test_installed_onboard_fresh_engine_runtime as original
from tests.test_installed_dispatch_engine_runtime import snapshot




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
