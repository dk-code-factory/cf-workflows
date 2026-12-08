"""One cold baseline-controls RPC through a genuinely generated host package.

Host-package generation is bounded separately; no Go build or workflow runs.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from cf_workflows import admission, dk_pr_fix, package, runtime_package
from scripts.check_package_build import TOOLCHAIN_COMMIT
from tests.test_plan_admission_engine_runtime import SOURCE_FINGERPRINT

HOST = '''from cf_workflows.installed_dispatch import dispatch as canonical_dispatch

def dispatch(context, engine):
    calls, components = [], []
    class ColdOnly:
        def read_asset(self, name):
            if name not in ('host/cf_workflows/source-installation.json',
                            'host/cf_workflows/bootstrap/configuration-validator.toml'):
                raise AssertionError('unexpected captured asset: ' + name)
            calls.append('read_asset:' + name)
            return engine.read_asset(name)
        def package_identity(self, **kw):
            calls.append('package_identity')
            return engine.package_identity(**kw)
        def inspect_plan_pure_v1(self, **kw):
            calls.append('inspect_plan_pure_v1')
            return engine.inspect_plan_pure_v1(**kw)
        def inspect_component_controls_v1(self, **kw):
            calls.append('inspect_component_controls_v1')
            result = engine.inspect_component_controls_v1(**kw)
            components.append({'request': kw, 'response': result})
            return result
        def __getattr__(self, name):
            raise AssertionError('forbidden engine operation: ' + name)
    result = canonical_dispatch(context, ColdOnly())
    return {'result': result, 'calls': calls, 'components': components}
'''


def snapshot(root):
    return {path.relative_to(root).as_posix(): [stat.S_IMODE(path.stat().st_mode),
            hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None]
            for path in sorted(root.rglob('*'))}




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
