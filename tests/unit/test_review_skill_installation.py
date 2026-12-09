"""Incoming-review specialization on the pinned engine's synthetic skill fixture ports."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cf_workflows import admission, dk_pr_fix, dk_pr_review, skill_installation, skills
from test_admission import Fixture, skill_offering
from test_semantic import Engine, Transport, verdict
import test_skill_installation_runtime as skill_fixture




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
