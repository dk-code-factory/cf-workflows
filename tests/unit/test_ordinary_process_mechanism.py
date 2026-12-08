"""Actual reused CABCC guardian only: no configured engine/native/workflow credit."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import dk_pr_fix
from prfix import capture,ordinary_process as process
from test_ordinary_process_boundary import OrdinaryProcessSource

FIXTURE=Path(__file__).parents[1]/'fixtures/ordinary_process'




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
