"""Source-prepared actual stock-engine subtree loss; no runtime approval implied."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import acceptance, admission, recovery, runtime_package
from scripts import check_package_build
from tests import onboard_fresh_component as defaults
from tests import onboard_fresh_claude_component as observer
from tests import onboard_native_loss_component as source
from tests import test_installed_onboard_engine_runtime as original
from tests import test_installed_session_engine_runtime as sessions
from tests.test_installed_dispatch_engine_runtime import snapshot
from tests.test_recovery_runtime import remove_tree




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
