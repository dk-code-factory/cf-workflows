"""Real authenticated fixture writers and command owners; no engine/provider."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401 (installed helper import path)
from prfix import capture


FIXTURE = Path(__file__).parent / 'fixtures/ci_grant'
KEY = 'CF_WORKFLOWS_COMMAND_DEADLINE_NS'
USER = ['api', '--hostname', 'github.com', '--method', 'GET', 'user']
META = ['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17']
WORKER = r'''
import importlib.util, json, os, sys
from pathlib import Path
source, descriptor, manifests, log, mode, ready, release = sys.argv[1:]
spec = importlib.util.spec_from_file_location('owned_stub', source)
stub = importlib.util.module_from_spec(spec); spec.loader.exec_module(stub)
ready, release = int(ready), int(release)
if mode == 'first':
    original = stub.os.fsync
    def fsync(fd):
        original(fd)
        os.write(ready, b'R')
        if os.read(release, 1) != b'G': raise RuntimeError('finite release missing')
    stub.os.fsync = fsync
elif mode == 'second':
    original = stub.fcntl.flock
    observed = False
    def flock(fd, flags):
        global observed
        try: return original(fd, flags)
        except BlockingIOError:
            if not observed:
                observed = True; os.write(ready, b'C')
            raise
    stub.fcntl.flock = flock
argv = ['api','--hostname','github.com','--method','GET',
        'repos/fixture/one-leaf/pulls/17' if mode == 'first' else 'user']
raw = stub.execute(argv, b'', descriptor=Path(descriptor), manifests=Path(manifests), log=Path(log))
sys.stdout.buffer.write(raw)
'''


class Journal(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='ci-grant-journal-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name); self.base.chmod(0o700)
        self.descriptor = self.base / 'scenario.json'
        self.descriptor.write_bytes((FIXTURE / 'ci-success-v1.descriptor.json').read_bytes())
        self.descriptor.chmod(0o444)
        parent = self.base / 'observations'; parent.mkdir(mode=0o700)
        self.log = parent / 'gh.jsonl'; self.log.write_bytes(b''); self.log.chmod(0o600)
        spec = importlib.util.spec_from_file_location('journal_stub', FIXTURE / 'fake_gh.py')
        self.stub = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.stub)
        self.children = []
        self.addCleanup(self.stop_children)

    def stop_children(self):
        for child in self.children:
            if child.returncode is None:
                # These unreaped direct leaders reserve their own start_new_session PGID.
                try: os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError: pass
                child.wait(timeout=1)
            self.assertIsNotNone(child.returncode)

    def token(self, fd, expected, end):
        with selectors.DefaultSelector() as watch:
            watch.register(fd, selectors.EVENT_READ)
            remaining = end - time.monotonic()
            self.assertGreater(remaining, 0)
            self.assertTrue(watch.select(remaining), 'finite writer synchronization expired')
            self.assertEqual(os.read(fd, 1), expected)

    def execute(self, argv=USER):
        return self.stub.execute(argv, b'', descriptor=self.descriptor, manifests=FIXTURE, log=self.log)

    def test_two_authenticated_writers_keep_both_rows_under_the_same_end(self):
        end = time.monotonic() + 3
        original = self.descriptor.read_bytes(); inode = self.log.stat().st_ino
        ready_r, ready_w = os.pipe(); release_r, release_w = os.pipe()
        collision_r, collision_w = os.pipe()
        try:
            environment = {**os.environ, KEY: str(int(end * 1000000000))}
            def start(mode, ready):
                argv = [sys.executable, '-B', '-c', WORKER, str(FIXTURE / 'fake_gh.py'),
                        str(self.descriptor), str(FIXTURE), str(self.log), mode, str(ready), str(release_r)]
                child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, env=environment, pass_fds=(ready, release_r), start_new_session=True)
                self.children.append(child); return child
            first = start('first', ready_w)
            self.token(ready_r, b'R', end)
            second = start('second', collision_w)
            self.token(collision_r, b'C', end)  # The REAL second flock actually collided.
            os.write(release_w, b'G')
            responses = []
            for child in (first, second):
                stdout, stderr = child.communicate(timeout=max(.001, end - time.monotonic()))
                responses.append((child.returncode, stdout, stderr))
            self.assertEqual([r[0] for r in responses], [0, 0], responses)
            selected, manifest, descriptor_sha = self.stub.load(self.descriptor, FIXTURE)
            self.assertEqual([r[1] for r in responses], [self.stub.reply(META, b'', manifest), self.stub.reply(USER, b'', manifest)])
            rows = [self.stub.decode(line) for line in self.log.read_bytes().splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertEqual([row['argv_sha256'] for row in rows], [self.stub.sha(self.stub.canonical(argv)) for argv in (META, USER)])
            self.assertTrue(all(row['accepted'] and row['case'] == selected['case'] and row['descriptor_sha256'] == descriptor_sha for row in rows))
            self.assertEqual(self.log.stat().st_ino, inode)
            self.assertEqual(self.descriptor.read_bytes(), original)
            self.assertLess(time.monotonic(), end)
        finally:
            for fd in (ready_r, ready_w, release_r, release_w, collision_r, collision_w): os.close(fd)

    def test_contended_writer_obeys_the_actual_command_deadline_and_reaps(self):
        fd = os.open(self.log, os.O_RDWR | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            script = WORKER
            argv = [sys.executable, '-B', '-c', script, str(FIXTURE / 'fake_gh.py'), str(self.descriptor),
                    str(FIXTURE), str(self.log), 'plain', '-1', '-1']
            launch = capture.subprocess.Popen; children = []
            def start(*args, **kwargs):
                child = launch(*args, **kwargs); children.append(child); return child
            started = time.monotonic()
            with patch.dict(os.environ, {KEY: '99999999999999999999'}), patch.object(capture.subprocess, 'Popen', side_effect=start):
                with self.assertRaises((TimeoutError, capture.CommandFailed)):
                    capture.run(self.base, argv, timeout=.15, export_deadline=True)
            self.assertLess(time.monotonic() - started, 1)
            self.assertEqual(len(children), 1)
            self.assertIsNotNone(children[0].returncode)
            with self.assertRaises(ChildProcessError): os.waitpid(children[0].pid, os.WNOHANG)
            self.assertEqual(self.log.read_bytes(), b'')
        finally: os.close(fd)

    def test_partial_write_and_foreign_row_preserve_raw_failure(self):
        original = self.stub.os.fdopen
        class Partial:
            def __init__(self, stream): self.stream = stream
            def __enter__(self): self.stream.__enter__(); return self
            def __exit__(self, *args): return self.stream.__exit__(*args)
            def __getattr__(self, name): return getattr(self.stream, name)
            def write(self, raw):
                self.stream.write(raw[:len(raw) // 2]); self.stream.flush()
                raise OSError('controlled partial journal append')
        def fdopen(fd, mode, *args, **kwargs):
            stream = original(fd, mode, *args, **kwargs)
            return Partial(stream) if mode == 'r+b' else stream
        with patch.dict(os.environ, {KEY: str(time.monotonic_ns() + 1000000000)}), patch.object(self.stub.os, 'fdopen', side_effect=fdopen):
            with self.assertRaisesRegex(OSError, '^controlled partial journal append$'): self.execute()
        partial = self.log.read_bytes(); self.assertTrue(partial); self.assertFalse(partial.endswith(b'\n'))
        with self.assertRaises(self.stub.Refused): self.execute()
        self.assertEqual(self.log.read_bytes(), partial)
        foreign = self.stub.canonical({'accepted': True, 'case': 'foreign'}) + b'\n'
        self.log.write_bytes(foreign)
        with self.assertRaises(self.stub.Refused): self.execute()
        self.assertEqual(self.log.read_bytes(), foreign)

    def test_export_is_explicit_same_end_and_leaves_default_environment_unchanged(self):
        argv = [sys.executable, '-B', '-c', 'import os,sys;sys.stdout.write(os.environ.get("' + KEY + '","absent"))']
        with patch.dict(os.environ, {KEY: 'caller-value'}):
            self.assertEqual(capture.run(self.base, argv, timeout=1), b'caller-value')
            before = time.monotonic_ns()
            value = int(capture.run(self.base, argv, timeout=1, export_deadline=True))
            after = time.monotonic_ns()
        self.assertGreater(value, before)
        self.assertLessEqual(value, after + 1000000000)
        with patch.object(capture, 'run', return_value=b'{}') as transport:
            capture.GitHub(self.base).request('GET', 'user')
        self.assertEqual(transport.call_args.kwargs, {'env': None, 'export_deadline': True})
