"""Recorded-engine checks of the actual staged dk-config host route.

The local HTTP listener and executable sentinels reject every provider, helper
and network effect. These cases exercise generated Codex and Claude packages,
not a replacement dispatcher or provider, and establish no live qualification.
"""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest

from cf_workflows import admission, package, runtime_package
from scripts import check_package_build as build_check


def snapshot(root):
    """Exact files and permission bits, without following directory symlinks."""
    result = {}
    for path in sorted(root.rglob('*')):
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode):
            result[path.relative_to(root).as_posix()] = (mode & 0o777, hashlib.sha256(path.read_bytes()).hexdigest())
        elif stat.S_ISDIR(mode):
            result[path.relative_to(root).as_posix()] = (mode & 0o777, None)
        else:
            raise AssertionError('unexpected nonregular fixture path: ' + str(path))
    return result


def read_only(root):
    # The engine binds every declared file/directory mode. Keep those recorded
    # modes intact, guarding only the unmanifested root directory. This portable
    # guard supplements exact before/after snapshots; it is not a read-only
    # mount or enforced write prohibition for a privileged test runner.
    root.chmod(0o555)


def writable(root):
    for directory, _, _ in os.walk(root):
        Path(directory).chmod(0o755)





def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
