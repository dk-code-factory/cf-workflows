"""Small local cache checks; synthetic executables, no engine or Go build."""
import copy
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from scripts import engine_artifacts
from scripts.engine_artifacts import ArtifactError, build_once


class EngineArtifacts(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='engine cache fixture ')
        self.addCleanup(self.cleanup)
        self.root = Path(self.temporary.name)
        self.repository = self.root / 'repository'
        self.repository.mkdir()
        self.cache = self.root / 'cache'
        self.git('init', '-q')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'commit.gpgsign', 'false')
        (self.repository / 'main.go').write_text('fixture source\n')
        (self.repository / 'run.sh').write_text('#!/bin/sh\nexit 0\n')
        (self.repository / 'run.sh').chmod(0o755)
        self.git('add', '.')
        self.git('commit', '-qm', 'Initial fixture source')
        self.commit = self.git('rev-parse', 'HEAD').decode().strip()
        self.identity = {'toolchain': {'name': 'synthetic fixture', 'sha256': 'a' * 64},
                         'flags': ['-fixture'], 'environment': {'CGO_ENABLED': '0'}}
        self.calls = []

    def cleanup(self):
        if hasattr(self, 'root') and self.root.exists():
            for path in [self.root, *self.root.rglob('*')]:
                if path.is_dir() and not path.is_symlink():
                    path.chmod(0o700)
        self.temporary.cleanup()

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repository), *args], check=True,
                              capture_output=True, timeout=5).stdout

    def builder(self, source, output):
        self.assertEqual((source / 'main.go').read_text(), 'fixture source\n')
        self.assertEqual((source / 'main.go').stat().st_mode & 0o777, 0o444)
        self.assertEqual((source / 'run.sh').stat().st_mode & 0o777, 0o555)
        self.calls.append(str(source))
        output.write_bytes(b'#!/bin/sh\nprintf "fixture-only\\n"\n')
        output.chmod(0o755)

    def get(self, builder=None, identity=None, **kwargs):
        return build_once(self.repository, self.commit, self.cache,
                          identity if identity is not None else self.identity,
                          builder or self.builder, **kwargs)

    def test_hit_builds_once_and_reuses_read_only_binary(self):
        binary = self.get()
        self.assertEqual(self.get(), binary)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(binary.stat().st_mode & 0o777, 0o555)
        self.assertEqual(binary.parent.stat().st_mode & 0o777, 0o555)
        completed = subprocess.run([str(binary)], capture_output=True, check=True, timeout=1)
        self.assertEqual(completed.stdout, b'fixture-only\n')
        self.assertEqual({p.name for p in binary.parent.iterdir()}, {'agent-workflow', 'build.json'})

    def test_declared_flags_environment_and_toolchain_each_select_fresh_build(self):
        original = self.get()
        variants = []
        for field, value in [('flags', ['-other']), ('environment', {'CGO_ENABLED': '1'}),
                             ('toolchain', {'name': 'different fixture', 'sha256': 'b' * 64})]:
            identity = copy.deepcopy(self.identity)
            identity[field] = value
            variants.append(self.get(identity=identity))
        self.assertEqual(len(set([original, *variants])), 4)
        self.assertEqual(len(self.calls), 4)

    def test_exact_commit_ignores_dirty_checkout(self):
        original = self.get()
        (self.repository / 'main.go').write_text('dirty working copy\n')
        (self.repository / 'untracked').write_text('not in archive\n')
        self.assertEqual(self.get(), original)
        self.assertEqual(len(self.calls), 1)

    def test_changed_committed_source_gets_another_artifact(self):
        original = self.get()
        (self.repository / 'new.txt').write_text('new tracked source\n')
        self.git('add', 'new.txt')
        self.git('commit', '-qm', 'Add another input')
        self.commit = self.git('rev-parse', 'HEAD').decode().strip()
        changed = self.get()
        self.assertNotEqual(changed, original)
        self.assertEqual(len(self.calls), 2)

    def test_source_mutation_is_refused_without_publishing(self):
        for fault in ('bytes', 'mode', 'extra'):
            with self.subTest(fault=fault):
                def mutate(source, output):
                    self.builder(source, output)
                    if fault == 'bytes':
                        (source / 'main.go').chmod(0o644)
                        (source / 'main.go').write_text('changed source\n')
                    elif fault == 'mode':
                        (source / 'main.go').chmod(0o555)
                    else:
                        source.chmod(0o755)
                        (source / 'extra').write_text('extra source\n')
                with self.assertRaises(ValueError):
                    self.get(builder=mutate)
                self.assertFalse(any(p.is_dir() for p in self.cache.iterdir()))

    def test_binary_record_and_directory_mutations_fail_closed(self):
        for fault in ('bytes', 'mode', 'record', 'extra', 'symlink'):
            with self.subTest(fault=fault):
                self.cache = self.root / ('cache-' + fault)
                binary = self.get()
                if fault == 'bytes':
                    binary.chmod(0o755)
                    binary.write_bytes(b'changed')
                    binary.chmod(0o555)
                elif fault == 'mode':
                    binary.chmod(0o755)
                elif fault == 'record':
                    record = binary.parent / 'build.json'
                    value = json.loads(record.read_bytes())
                    value['build']['identity']['flags'] = ['undeclared']
                    record.chmod(0o644)
                    record.write_text(json.dumps(value))
                    record.chmod(0o444)
                else:
                    binary.parent.chmod(0o755)
                    if fault == 'extra':
                        (binary.parent / 'runtime-state').mkdir()
                    else:
                        binary.unlink()
                        binary.symlink_to(self.repository / 'run.sh')
                    binary.parent.chmod(0o555)
                calls = len(self.calls)
                with self.assertRaises(ArtifactError):
                    self.get()
                self.assertEqual(len(self.calls), calls)

    def test_builder_failure_leaves_no_entry_and_can_retry(self):
        def fail(source, output):
            self.builder(source, output)
            raise RuntimeError('fixture compiler failed')
        with self.assertRaisesRegex(RuntimeError, 'fixture compiler failed'):
            self.get(builder=fail)
        self.assertFalse(any(p.is_dir() for p in self.cache.iterdir()))
        self.get()
        self.assertEqual(len(self.calls), 2)

    def test_schema_version_requires_the_exact_integer(self):
        binary = self.get()
        record = binary.parent / 'build.json'
        original = json.loads(record.read_bytes())
        for version in (True, 1.0, '1', None, 0, 2):
            with self.subTest(version=version):
                record.chmod(0o644)
                record.write_text(json.dumps({**original, 'schema_version': version}))
                record.chmod(0o444)
                with self.assertRaises(ArtifactError):
                    self.get()
        self.assertEqual(len(self.calls), 1)

    def test_builder_cannot_publish_extra_files_or_nonexecutables(self):
        for fault in ('extra', 'nonexecutable', 'symlink'):
            with self.subTest(fault=fault):
                def invalid(source, output):
                    self.builder(source, output)
                    if fault == 'extra':
                        (output.parent / 'state').write_text('must not cache mutable state')
                    elif fault == 'nonexecutable':
                        output.chmod(0o644)
                    else:
                        output.unlink()
                        output.symlink_to(source / 'run.sh')
                with self.assertRaises(ArtifactError):
                    self.get(builder=invalid)
                self.assertFalse(any(p.is_dir() for p in self.cache.iterdir()))

    def test_concurrent_consumers_observe_one_complete_build(self):
        entered, release, contender = threading.Event(), threading.Event(), threading.Event()
        real_flock = fcntl.flock
        def observe_contention(descriptor, operation):
            try:
                return real_flock(descriptor, operation)
            except BlockingIOError:
                if operation & fcntl.LOCK_NB:
                    contender.set()
                raise
        def blocked(source, output):
            self.builder(source, output)
            entered.set()
            if not release.wait(2):
                raise AssertionError('fixture builder release timed out')
        with patch.object(engine_artifacts.fcntl, 'flock', observe_contention), ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.get, blocked)
            try:
                self.assertTrue(entered.wait(1))
                self.assertFalse(any(p.is_dir() and not p.name.startswith('.')
                                     for p in self.cache.iterdir()))
                second = pool.submit(self.get)
                self.assertTrue(contender.wait(0.5), 'second consumer did not encounter real lock contention')
                self.assertEqual(len(self.calls), 1)
                self.assertFalse(second.done())
            finally:
                release.set()
            self.assertEqual(first.result(timeout=2), second.result(timeout=2))
        self.assertEqual(len(self.calls), 1)

    def test_lock_wait_has_a_local_deadline(self):
        binary = self.get()
        lock = self.cache / (binary.parent.name + '.lock')
        with lock.open('a+b') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ArtifactError, 'timed out'):
                self.get(lock_timeout_seconds=0.02)

    def test_invalid_identity_and_commit_are_rejected(self):
        for identity in ({}, {'toolchain': {}, 'flags': [], 'environment': {}},
                         {**self.identity, 'flags': '-string'},
                         {**self.identity, 'environment': {'x': None}}):
            with self.subTest(identity=identity), self.assertRaises(ArtifactError):
                self.get(identity=identity)
        self.commit = 'main'
        with self.assertRaisesRegex(ArtifactError, 'full Git object ID'):
            self.get()

    def test_lock_timeout_must_be_positive_and_finite(self):
        for timeout in (0, -1, True, float('nan'), float('inf')):
            with self.subTest(timeout=timeout), self.assertRaises(ArtifactError):
                self.get(lock_timeout_seconds=timeout)


if __name__ == '__main__':
    unittest.main()
