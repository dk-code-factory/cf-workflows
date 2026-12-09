"""Pinned-engine static configuration leaves via disposable internal skill bindings.

These scripted receipts prove control flow and completed-run recovery, not the
public host route or provider enforcement. The shipped descriptor stays unchanged.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cf_workflows import admission, configuration, configuration_binding, dk_pr_fix
from test_configuration_binding import ACCEPTED, Binding, ENABLE, Port, change, onboarding




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
