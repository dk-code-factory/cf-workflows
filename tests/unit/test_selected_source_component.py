"""Selected source/call/evidence composition with real configured inspection."""
import copy
import importlib
import os
from pathlib import Path
import shutil
from unittest.mock import patch

from cf_workflows import selected_control_component
from test_admission import Fixture
from test_selected_configured_component_runtime import SelectedConfigured
from test_dk_pr_fix_runtime import git




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
