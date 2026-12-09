"""Closed optional real transport probe; no full entry acceptance credit."""
from contextlib import closing
import hashlib
import http.client
import json
import os
import re
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import sys
import time
import unittest

from scripts import run_test_pieces as runner
from tests.test_installed_dispatch_engine_runtime import read_only, writable

FIXTURE = Path(__file__).parents[1] / 'fixtures/first_observation'
TUPLE = Path('/extra/dkropachev/tmp/cf-engine-performance-a039-build-proposal-20261206/performance-tuple.json')
TUPLE_SHA = '0bbe6d6c5802e422acd817afe0db2387fcd2b9f59e9292edc868e9cf929817a9'
SHA = lambda value: hashlib.sha256(value).hexdigest()
SYNTHETIC_AUTH = {'tokens': {'access_token': 'SYNTHETIC_NOT_A_CREDENTIAL',
                           'account_id': 'SYNTHETIC_UNUSED_ACCOUNT_ID_7D6D907A'}}


ProbeNotReady = OSError


def validate_health(value, selected):
    if (type(value) is not dict or set(value) != {'version', 'engine_version', 'build',
            'capabilities', 'roles_hash', 'parallel'} or type(value['version']) is not int
            or value['version'] != 1 or value['engine_version'] != '0.2.20'
            or type(value['build']) is not dict or set(value['build']) != {
                'version', 'commit', 'dirty', 'source_fingerprint', 'go', 'os', 'arch'}
            or value['build'] != {'version': '0.2.20', 'commit': selected['commit'], 'dirty': 'false',
                'source_fingerprint': selected['source_fingerprint'], 'go': 'go1.27.3', 'os': 'linux', 'arch': 'amd64'}
            or type(value['parallel']) is not int or value['parallel'] != 4
            or type(value['roles_hash']) is not str or not re.fullmatch('[0-9a-f]{64}', value['roles_hash'])
            or type(value['capabilities']) is not list or not value['capabilities']
            or any(type(item) is not str for item in value['capabilities'])
            or len(set(value['capabilities'])) != len(value['capabilities'])
            or 'structured-containers-v1' not in value['capabilities']):
        raise ValueError('original probe controller health identity differs')
    return value


def validate_ready(value):
    checks = {'storage', 'scheduler', 'cleanup', 'state_permissions', 'state_capacity',
              'temporary_capacity', 'temporary_write'}
    if (type(value) is not dict or set(value) != {'ready', 'checks', 'filesystems'}
            or type(value['ready']) is not bool or type(value['checks']) is not dict
            or set(value['checks']) != checks or type(value['filesystems']) is not dict
            or set(value['filesystems']) != {'state', 'temporary'}):
        raise ValueError('original probe controller readiness schema differs')
    if not value['ready'] or any(state != 'ok' for state in value['checks'].values()):
        raise ProbeNotReady('original probe controller is not ready')
    return value


def validate_deadline_captures(raw_end, host_end, retained_end):
    # Python ingress and each authenticated RPC independently shorten the same
    # original CLI end. Their sampling loss need not order the two captures.
    if any(type(end) is not int or end <= 0 or end > raw_end
           for end in (raw_end, host_end, retained_end)):
        raise ValueError('captured deadline exceeds the original raw CLI end')


def validate_task_state_temp_path(root):
    # The real Go service uses MkdirTemp("aw-task-state-") and rpc.sock.
    # Linux sockaddr_un.sun_path includes its terminating NUL byte.
    candidate = Path(root) / 'aw-task-state-4294967295/rpc.sock'
    if len(os.fsencode(candidate)) >= 108:
        raise ValueError('original probe temporary socket path exceeds Linux limit')
    return candidate


def stage_probe(source):
    """Finite source assembly shared by pure preflight and the actual probe."""
    (source / 'skills/probe').mkdir(parents=True)
    (source / 'workflows/helpers').mkdir(parents=True)
    (source / 'host').mkdir()
    modules = Path(__file__).parents[2] / 'cf_workflows'
    target = source / 'host/cf_workflows'; target.mkdir()
    for path in modules.glob('*.py'):
        (target / path.name).write_bytes(path.read_bytes())
    shutil.copytree(modules / 'bootstrap', target / 'bootstrap',
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    from cf_workflows.helper_sources import NAMES
    codecs = {name: (modules / ('workflows/dk-pr-fix/workflows/helpers/prfix/' + name + '.py')).read_bytes()
              for name in NAMES}
    (target / '_retained_helper_sources.py').write_text('SOURCES = ' + repr(codecs) + '\n')
    (source / 'host/main.py').write_bytes((FIXTURE / 'host.py').read_bytes())
    (source / 'skills/probe/SKILL.md').write_text('---\nname: probe\n'
        'description: Inspect the original finite transport probe.\n---\nUse only the fixed workflow.\n')
    (source / 'workflows/probe.yml').write_bytes((FIXTURE / 'probe.yml').read_bytes())
    (source / 'workflows/helpers/action.py').write_text('raise RuntimeError("physical helper bypass forbidden")\n')
    (source / 'plugin.yaml').write_text('schema-version: 1\nname: first-observation-probe\nversion: 0.0.1\n'
        'engine-version: 0.2.20\nhosts: [codex]\nskills:\n  - name: probe\n'
        '    path: skills/probe/SKILL.md\n    workflow: workflows/probe.yml\n'
        '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
        '      dependencies: [host/cf_workflows]\nresources: [workflows/]\n')
    return source




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
