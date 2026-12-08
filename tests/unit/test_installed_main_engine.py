"""Unchanged installed main graph, real helpers and synthetic provider protocol.

This reconstructs the full default scenario; the inaccessible historical #14
harness is not represented as bit-identical provenance. No live effects run.
"""
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unittest

from cf_workflows import admission, dk_pr_fix, installed_workflow_state, package
from scripts import check_package_build as build_check
from tests import test_installed_session_engine_runtime as session_harness
from tests.test_installed_dispatch_engine_runtime import snapshot, writable
from tests.test_plan_admission_engine_runtime import SOURCE_FINGERPRINT

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/main_workflow'
# One full, no-findings/default-permission scenario, derived from the shipped
# graph: twelve task calls (the responder is selected twice), eleven fresh
# native claims, two CI passes and their empty publication barriers. The older
# unavailable harness reported 10/56; its source cannot establish this scenario.
EXPECTED_HELPERS = Counter(snapshot_request=1, prepare=1, alignment_gate=1,
    claim=12, native_accept=11, task_status=12, decisions_gate=1, decisions_status=1,
    publication_list=8, responses_settle=2, responses_status=2, alignment=1, ci=2,
    coverage=1, completion=1)


def require_pidfd():
    if not callable(getattr(os, 'pidfd_open', None)) or not callable(getattr(signal, 'pidfd_send_signal', None)):
        raise RuntimeError('full-main ownership cleanup requires interpreter pidfd APIs before spawning')


def process_identity(pid):
    """Linux process birth and isolated session identity; never trust a PID alone."""
    try:
        root = Path('/proc') / str(pid)
        fields = (root / 'stat').read_text().rsplit(')', 1)[1].split()
        return (pid, int(fields[19]), int(fields[3]), root.stat().st_uid)
    except (FileNotFoundError, ProcessLookupError):
        # An opened proc-stat fd can report ESRCH after the task is reaped.
        return None


def session_processes(owner):
    current = process_identity(owner[0])
    if current is not None and current != owner:
        raise AssertionError('controller PID identity changed; refusing signals')
    members = []
    for entry in Path('/proc').iterdir():
        if entry.name.isdigit():
            identity = process_identity(int(entry.name))
            if identity and identity[2:] == owner[2:] and identity[1] >= owner[1]:
                # Zombies have exited and cannot execute effects. Popen.wait
                # still reaps the controller itself below.
                try:
                    fields = (entry / 'stat').read_text().rsplit(')', 1)[1].split()
                except (FileNotFoundError, ProcessLookupError):
                    # The member can exit after its identity was observed.
                    continue
                if fields[0] != 'Z':
                    members.append(identity)
    return members


def signal_owned(identity, signum):
    # pidfd prevents PID reuse between the identity check and signal delivery.
    try:
        descriptor = os.pidfd_open(identity[0])
    except ProcessLookupError:
        return
    try:
        current = process_identity(identity[0])
        if current is None:
            return
        if current != identity:
            raise AssertionError('process identity changed; refusing signal')
        signal.pidfd_send_signal(descriptor, signum)
    except ProcessLookupError:
        pass
    finally:
        os.close(descriptor)


def address_identity(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise AssertionError('controller address is not a regular file')
    return (info.st_dev, info.st_ino, info.st_uid, hashlib.sha256(path.read_bytes()).hexdigest())


def short_root():
    return tempfile.TemporaryDirectory(prefix='cf-main-', dir='/tmp')


def compiler_identity(go, environment, source):
    result = subprocess.run([str(go), 'env', '-json', 'GOVERSION', 'GOTOOLDIR'], cwd=source,
        env=environment, capture_output=True, timeout=60, check=True)
    settings = json.loads(result.stdout)
    paths = {'go': go, 'compile': Path(settings['GOTOOLDIR']) / 'compile',
             'link': Path(settings['GOTOOLDIR']) / 'link'}
    return {'settings': settings, 'tools': {name: hashlib.sha256(path.read_bytes()).hexdigest()
                                          for name, path in paths.items()}}


def controller_identity(cli, binary):
    return {'commit': build_check.TOOLCHAIN_COMMIT, 'source_fingerprint': SOURCE_FINGERPRINT,
        'fixture_sources': {name: hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest()
                            for name in ('controller.go', 'controller_test.go')},
        'cli_sha256': hashlib.sha256(Path(cli).read_bytes()).hexdigest(),
        'binary_sha256': hashlib.sha256(binary.read_bytes()).hexdigest()}


def build_controller(engine, work, *, cli=None):
    """Fresh archive only; this command overlay never mutates source/cache inputs."""
    cli = cli or build_check.build_cli(engine, work)
    source = work / 'agent-workflow source'
    fingerprint = build_check.source_fingerprint(engine, build_check.TOOLCHAIN_COMMIT, source)
    build_check.require(fingerprint == SOURCE_FINGERPRINT, 'main fixture source fingerprint changed')
    command = source / 'cmd/cf-main-fixture'
    binary = work / 'bin/cf-main-fixture'
    metadata = 'github.com/dk-code-factory/agent-workflow/internal/buildinfo.'
    flags = (f'-X {metadata}Commit={build_check.TOOLCHAIN_COMMIT} -X {metadata}Dirty=false '
             f'-X {metadata}SourceFingerprint={fingerprint}')
    selected_go = shutil.which('go')
    build_check.require(selected_go is not None, 'fixture build requires a Go compiler')
    go = Path(selected_go).resolve(strict=True)
    environment = {**os.environ, **build_check.GO_ENV, 'GOTOOLCHAIN': 'local', 'GOENV': 'off'}
    primary = None
    command.mkdir()  # A preexisting/unowned command is never removed.
    try:
        for original, target in [('controller.go', 'main.go'), ('controller_test.go', 'main_test.go')]:
            shutil.copyfile(FIXTURES / original, command / target)
        compiler = compiler_identity(go, environment, source)
        checked = subprocess.run([str(go), 'test', './cmd/cf-main-fixture'], cwd=source,
            env=environment, capture_output=True, timeout=120)
        build_check.require(checked.returncode == 0, checked.stderr.decode() + checked.stdout.decode())
        result = subprocess.run([str(go), 'build', '-ldflags', flags, '-o', str(binary), './cmd/cf-main-fixture'],
            cwd=source, env=environment, capture_output=True, timeout=600)
        build_check.require(result.returncode == 0, result.stderr.decode())
        build_check.require(compiler_identity(go, environment, source) == compiler, 'fixture compiler changed')
    except BaseException as error:
        primary = error
    finally:
        try:
            shutil.rmtree(command)
            build_check.require(build_check.source_fingerprint(engine, build_check.TOOLCHAIN_COMMIT, source) == fingerprint,
                                'production source changed while building fixture command')
        except BaseException as error:
            if primary is None: raise
            primary.add_note('fixture source cleanup/check failed: ' + str(error))
    if primary is not None: raise primary
    receipt = {**controller_identity(cli, binary), 'compiler': compiler,
        'flags': flags, 'environment_sha256': admission.digest(environment)}
    binary.with_suffix('.json').write_text(json.dumps(receipt))
    return cli, binary


def declared_outputs(completion):
    return {'complete': completion['complete'], 'ready': completion['ready'],
        'provisional': completion['provisional']['provisional'], 'clean_review': completion['clean_review'],
        'repository_drafting': completion.get('repository_drafting')}


def observe_value(case, value, binding, root):
    """Independently bind public observations to the genuine retained reservation."""
    identity, scope = binding['identity'], binding['scope']
    expected_provenance = {'version': 1, 'request_id': scope['request_id'],
        'request_digest': scope['request_digest'], 'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'], 'skill': 'dk-pr-fix', 'purpose': 'workflow'}
    case.assertEqual(value['run_id'], root)
    case.assertEqual(value['target_execution'], 'requested')
    for name in ('engine_status', 'workflow_result'):
        item = value[name]; projection = item['workflow']
        case.assertEqual(item['version'], 1); case.assertIs(type(item['version']), int)
        case.assertEqual(projection['version'], 1); case.assertIs(type(projection['version']), int)
        case.assertEqual(projection['run_id'], root)
        case.assertEqual(projection['package'], identity)
        case.assertEqual(projection['provenance'], expected_provenance)
        case.assertEqual(item['plan_identity'], binding['configured_identity'])
        case.assertIs(type(item['terminal']), bool); case.assertIs(type(item['succeeded']), bool)
        case.assertEqual(item['terminal'], projection['status'] in ('succeeded', 'failed', 'canceled', 'skipped'))
        case.assertEqual(item['succeeded'], projection['status'] == 'succeeded')
        case.assertFalse(item['terminal'] and not item['succeeded'], value)
    result = value['workflow_result']
    case.assertIs(type(result['ready']), bool)
    if result['ready']:
        case.assertTrue(result['terminal'] and result['succeeded'])
        outputs = result['outputs']
        case.assertEqual(outputs, {'complete': True, 'ready': True, 'provisional': False,
                                   'clean_review': True, 'repository_drafting': None})
        public = {name: outputs[name] for name in ('complete', 'ready', 'provisional', 'clean_review')}
        case.assertTrue(all(type(v) is bool for v in public.values()))
        case.assertEqual({name: value[name] for name in public}, public)
        case.assertNotIn('repository_drafting', value)
        case.assertEqual(value['status'], 'complete')
    else:
        case.assertNotIn('outputs', result)
        case.assertTrue(all(name not in value for name in ('complete', 'ready', 'provisional', 'clean_review')))
        case.assertFalse(result['terminal'], value)
        case.assertEqual(value['status'], 'waiting')
    return result['ready'] and value['engine_status']['terminal'] and value['engine_status']['succeeded']




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
