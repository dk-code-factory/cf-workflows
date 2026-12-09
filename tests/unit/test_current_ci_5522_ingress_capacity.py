"""Pure private recorder controls; no engine/container/provider execution."""
import fcntl
import hashlib
import importlib.util
import json
import os
import select
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from cf_workflows import dk_pr_fix, runtime_package
from cf_workflows.installed_sessions import EngineTransport
from tests.current_ci_5522_component import (INGRESS, deadline_binding, derived_ci_poll,
                                               stage_current_project, engine_binding)
from types import SimpleNamespace


def recorder():
    spec = importlib.util.spec_from_file_location('private_ingress_control', INGRESS)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


class CurrentCIIngressCapacity(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / 'current-ci-deadline-ingress'
        self.directory.mkdir(mode=0o700)
        self.module = recorder()
        self.env = patch.dict(os.environ, {'CF_WORKFLOWS_STATE': str(self.root)})
        self.env.start(); self.addCleanup(self.env.stop)

    def pair(self, index, size=2):
        for kind in ('request', 'ingress'):
            path = self.directory / f'{index}-1.{kind}.json'
            with path.open('xb') as output:
                output.truncate(size)
            path.chmod(0o600)

    def record(self, raw=b'{}', clock=999999):
        # Keep the test runner's stdin; the actual main/exec test below proves
        # the real descriptor forwarding and lock release.
        with patch.object(self.module.os, 'dup2'):
            self.module.record(raw, clock, 7, clock + 1)

    def inventory(self):
        return {p.name: (p.stat().st_size, p.stat().st_ino) for p in self.directory.iterdir()}

    def test_closed_original_graph_reservation_and_unchanged_reader_envelope(self):
        self.assertEqual(self.module.MAX_REQUESTS, 4 * 24 + 4 * sum(range(24)) + 2 * 24)
        reply = 4 * 19 + 4 * sum(range(19)) + 2 * 19 + 2 * 2 * 19 + 4
        self.assertEqual(reply, 878)
        self.assertLess(reply, self.module.MAX_REQUESTS)
        self.assertEqual(self.module.MAX_BYTES, 128 * 2 * 262144)
        self.assertEqual(self.module.LIMIT, 262144)
        self.assertEqual(deadline_binding()['ingress_capacity'],
                         dict(hooks=1248, aggregate_bytes=67108864, per_file_bytes=262144))

    def test_more_than_original_128_hooks_and_exact_final_slot_then_refusal(self):
        for index in range(self.module.MAX_REQUESTS - 1):
            self.pair(index)
        self.record()
        self.assertEqual(len(list(self.directory.iterdir())), 2 * self.module.MAX_REQUESTS)
        before = self.inventory()
        with self.assertRaisesRegex(ValueError, 'request count exceeded'):
            self.record(clock=999998)
        self.assertEqual(self.inventory(), before)

    def test_original_payload_boundary_and_overflow_preserve_existing_evidence(self):
        raw = b'{"payload":"' + b'x' * (self.module.LIMIT - 14) + b'"}'
        self.assertEqual(len(raw), self.module.LIMIT)
        self.record(raw)
        self.assertEqual(next(self.directory.glob('*.request.json')).read_bytes(), raw)
        before = self.inventory()
        with self.assertRaisesRegex(ValueError, 'evidence bound exceeded'):
            self.record(raw + b' ', clock=999998)
        self.assertEqual(self.inventory(), before)

    def test_original_aggregate_reader_envelope_refuses_without_truncating(self):
        # Sparse regular files exercise the actual fixed 64 MiB inventory limit
        # without allocating that much data or changing production constants.
        for index in range(128):
            self.pair(index, self.module.LIMIT)
        before = self.inventory()
        with self.assertRaisesRegex(ValueError, 'retained byte bound exceeded'):
            self.record()
        self.assertEqual(self.inventory(), before)

    def test_exact_aggregate_boundary_accepts_once_then_refuses(self):
        self.record()
        size = sum(p.stat().st_size for p in self.directory.iterdir())
        for path in self.directory.iterdir(): path.unlink()
        remaining = self.module.MAX_BYTES - size
        index = 0
        while remaining:
            part = min(remaining, 2 * self.module.LIMIT)
            for kind, count in (('request', min(part, self.module.LIMIT)),
                                ('ingress', max(0, part - self.module.LIMIT))):
                path = self.directory / f'{index}-1.{kind}.json'
                with path.open('xb') as output: output.truncate(count)
                path.chmod(0o600)
            remaining -= part; index += 1
        self.record()
        self.assertEqual(sum(p.stat().st_size for p in self.directory.iterdir()), self.module.MAX_BYTES)
        before = self.inventory()
        with self.assertRaisesRegex(ValueError, 'retained byte bound exceeded'):
            self.record(clock=999998)
        self.assertEqual(self.inventory(), before)

    def test_observation_reader_overflow_and_existing_name_refuse_without_overwrite(self):
        raw = b'{"context":"' + b'x' * (self.module.LIMIT - 14) + b'"}'
        self.assertEqual(len(raw), self.module.LIMIT)
        with self.assertRaisesRegex(ValueError, 'observation bound exceeded'): self.record(raw)
        self.assertEqual(self.inventory(), {})
        self.record()
        before = {p.name: p.read_bytes() for p in self.directory.iterdir()}
        with self.assertRaises(FileExistsError): self.record()
        self.assertEqual({p.name: p.read_bytes() for p in self.directory.iterdir()}, before)

    def test_foreign_directory_mode_and_symlink_refuse(self):
        self.directory.chmod(0o755)
        with self.assertRaisesRegex(ValueError, 'private current CI ingress evidence required'): self.record()
        self.directory.chmod(0o700); self.directory.rmdir()
        other = self.root / 'other'; other.mkdir(mode=0o700)
        self.directory.symlink_to(other)
        with self.assertRaises(OSError): self.record()
        self.assertEqual(list(other.iterdir()), [])

    def test_private_unknown_orphan_hardlink_and_symlink_refuse(self):
        for kind in ('unknown', 'orphan', 'hardlink', 'symlink', 'mode'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temp:
                state = Path(temp); root = state / self.directory.name; root.mkdir(mode=0o700)
                path = root / ('unknown' if kind == 'unknown' else '1-1.request.json')
                if kind == 'symlink': path.symlink_to(state / 'absent')
                else:
                    path.write_bytes(b'{}'); path.chmod(0o600)
                if kind == 'hardlink': os.link(path, state / 'link')
                if kind == 'mode': path.chmod(0o644)
                before = sorted(p.name for p in root.iterdir())
                with patch.dict(os.environ, {'CF_WORKFLOWS_STATE': temp}):
                    with self.assertRaises(ValueError): self.record()
                self.assertEqual(sorted(p.name for p in root.iterdir()), before)

    def parallel_last_slot(self, *, ready_seconds=3):
        for index in range(self.module.MAX_REQUESTS - 1): self.pair(index)
        (self.root / 'current_ci_ingress.py').write_bytes(INGRESS.read_bytes())
        # The forwarded helper must obtain the SAME lock: retaining it over exec
        # would deadlock. A concurrent writer can hold it briefly legitimately.
        (self.root / 'action.py').write_text('import fcntl,os,sys\n'
            'd=os.open(os.environ["CF_WORKFLOWS_STATE"]+"/current-ci-deadline-ingress",os.O_RDONLY|os.O_DIRECTORY)\n'
            'fcntl.flock(d,fcntl.LOCK_EX)\n'
            'os.close(d)\nsys.stdout.buffer.write(sys.stdin.buffer.read())\n')
        directory = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
        children = []
        def message(child, expected):
            end = time.monotonic() + ready_seconds
            actual = b''
            while len(actual) < len(expected):
                remaining = end - time.monotonic()
                if remaining <= 0 or not select.select([child.stdout], [], [], remaining)[0]:
                    raise TimeoutError('ingress child readiness expired')
                part = os.read(child.stdout.fileno(), len(expected) - len(actual))
                if not part: break
                actual += part
            self.assertEqual(actual, expected)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX)
            for _ in range(2):
                child = subprocess.Popen([os.sys.executable, '-B', '-c',
                    'import fcntl,runpy,sys\n'
                    'original=fcntl.flock\n'
                    'def waiting(fd,operation):\n'
                    ' print("waiting",flush=True)\n'
                    ' return original(fd,operation)\n'
                    'fcntl.flock=waiting\n'
                    'print("ready",flush=True)\n'
                    'runpy.run_path(sys.argv[1],run_name="__main__")\n',
                    str(self.root / 'current_ci_ingress.py')], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=os.environ.copy())
                children.append(child)
            for child in children: message(child, b'ready\n')
            # Both readers exist before either receives EOF. Both then reach the
            # real recorder lock while the parent still owns the final slot.
            for child in children:
                child.stdin.write(b'{ "input":{"operation":"ci"} }\n')
                child.stdin.close()
                child.stdin = None
            for child in children:
                message(child, b'waiting\n')
                self.assertIsNone(child.poll())
            self.assertEqual(len(list(self.directory.iterdir())), 2 * (self.module.MAX_REQUESTS - 1))
            fcntl.flock(directory, fcntl.LOCK_UN)
            results = [child.communicate(timeout=3) for child in children]
            self.assertEqual(sorted(child.returncode == 0 for child in children), [False, True])
            success = next(out for child, (out, _) in zip(children, results) if child.returncode == 0)
            self.assertEqual(success, b'{ "input":{"operation":"ci"} }\n')
            self.assertEqual(len(list(self.directory.iterdir())), 2 * self.module.MAX_REQUESTS)
        finally:
            os.close(directory)
            for child in children:
                if child.poll() is None: child.kill()
                child.wait(timeout=1)
                for stream in (child.stdin, child.stdout, child.stderr):
                    if stream is not None: stream.close()

    def test_parallel_last_slot_serializes_and_lock_releases_before_exec(self):
        self.parallel_last_slot()

    def test_missing_or_partial_readiness_is_bounded_and_reaps_both_children(self):
        original = subprocess.Popen
        for output in ('', 'ready'):
            with self.subTest(output=output):
                children = []
                def stalled(argv, **options):
                    child = original([os.sys.executable, '-B', '-c',
                        'import sys,time;sys.stdout.write(' + repr(output) + ');'
                        'sys.stdout.flush();time.sleep(30)'], **options)
                    children.append(child)
                    return child
                with patch.object(subprocess, 'Popen', side_effect=stalled):
                    with self.assertRaisesRegex(TimeoutError, 'readiness expired'):
                        self.parallel_last_slot(ready_seconds=0.05)
                self.assertEqual(len(children), 2)
                self.assertTrue(all(child.poll() is not None for child in children))
                for path in self.directory.iterdir(): path.unlink()

    def test_inline_ci_derivation_preserves_argv_body_and_real_installation_closure(self):
        original = dk_pr_fix.INSTALL / 'workflows/ci-poll.yml'
        before = original.read_bytes()
        derived = derived_ci_poll(before)
        self.assertEqual(derived.replace(b'      caller-deadline: original-context-v1\n', b'').replace(
            b'/actions/helpers/current_ci_ingress.py', b'/actions/helpers/action.py'), before)
        with self.assertRaises(ValueError): derived_ci_poll(derived)
        # Staging-only SCRIPTED version shape; the fixed bundle remains unqualified.
        frozen = engine_binding()
        frozen['engine_identity']['version'] = '0.2.20'
        with patch('tests.current_ci_5522_component.engine_binding', return_value=frozen):
            project = stage_current_project(self.root / 'project')
        path = project / 'workflows/ci-poll.yml'
        self.assertEqual(path.read_bytes(), derived)
        record_path = project / runtime_package.MODULES / 'source-installation.json'
        record = json.loads(record_path.read_bytes())
        self.assertEqual(record['files']['workflows/ci-poll.yml'], hashlib.sha256(derived).hexdigest())
        self.assertEqual(json.loads((project / dk_pr_fix.CLOSURE).read_bytes())['files'],
                         dk_pr_fix.closure_digests(project))
        transport = EngineTransport.__new__(EngineTransport); transport.install = project
        transport.engine = SimpleNamespace(read_asset=lambda name: (project / name).read_bytes())
        self.assertRegex(transport.verify_installation(), r'^[0-9a-f]{64}$')
        path.write_bytes(before)
        with self.assertRaisesRegex(ValueError, 'installed source file differs: workflows/ci-poll.yml'):
            transport.verify_installation()
        self.assertEqual(original.read_bytes(), before)

    def test_inline_ci_raw_original_deadline_and_argv_forward_without_rewrite(self):
        (self.root / 'current_ci_ingress.py').write_bytes(INGRESS.read_bytes())
        (self.root / 'action.py').write_text('import sys\n'
            'assert sys.argv[1:]==["ci"]\n'
            'sys.stdout.buffer.write(sys.stdin.buffer.read())\n')
        context = dict(run_id='original-child', operation_key='original-ci',
                       execution_fingerprint='captured', credential_refs={})
        owner = dict(run_id='original-child', generation=1)
        request = dict(protocol='action-v1', phase='bindings', context=context,
                       runtime_owner=owner, input=dict(plan='artifacts/original.json'))
        request['caller_deadline'] = dict(version=1, clock='linux-clock-monotonic-v1', end_ns=123,
            scope=dict(phase='bindings', context={k: v for k, v in context.items()
                if k not in ('execution_fingerprint', 'credential_refs')}, runtime_owner=owner))
        raw = (json.dumps(request, indent=1) + '\n').encode()
        result = subprocess.run([os.sys.executable, '-B', str(self.root / 'current_ci_ingress.py'), 'ci'],
                                input=raw, env=os.environ.copy(), capture_output=True, timeout=2)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, raw)
        observed, = self.directory.glob('*.ingress.json')
        evidence = json.loads(observed.read_bytes())
        self.assertEqual(evidence['caller_deadline'], request['caller_deadline'])
        self.assertEqual(evidence['raw_sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(evidence['context'], context)
        # This is raw evidence only; even an expired original end is forwarded
        # unchanged and remains the original helper's validation responsibility.
        self.assertEqual(evidence['caller_deadline']['end_ns'], 123)
