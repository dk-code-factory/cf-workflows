"""Bounded synthetic compiler checks; no guardian, engine or container is run."""
import json
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from scripts import container_component_artifacts as bundle
from scripts import engine_artifacts as artifacts
from scripts.check_package_build import BuildCheckError


class ContainerComponentArtifacts(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='container bundle ')
        self.root = Path(self.temporary.name)
        self.addCleanup(self.cleanup)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'commit.gpgsign', 'false')
        (self.repo / 'source').write_text('fixture source\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'Fixture')
        self.commit = self.git('rev-parse', 'HEAD').decode().strip()
        self.cli = artifacts.build_once(self.repo, self.commit, self.root / 'cli-cache',
            {'toolchain': {'version': 'fixture'}, 'flags': [], 'environment': {}}, self.make_cli)
        self.original_cli = {p.name: (p.read_bytes(), p.stat().st_mode) for p in self.cli.parent.iterdir()}
        self.goroot = self.root / 'goroot'
        (self.goroot / 'bin').mkdir(parents=True)
        self.tools = self.goroot / 'pkg' / 'tool' / 'fixture'
        self.tools.mkdir(parents=True)
        for name in ('compile', 'link'):
            path = self.tools / name
            path.write_text('fixture compiler\n')
            path.chmod(0o755)
        self.behavior = self.root / 'behavior.json'
        self.behavior.write_text('{}')
        self.log = self.root / 'builds.jsonl'
        self.go = self.goroot / 'bin' / 'go'
        self.go.write_text('#!' + sys.executable + '\n' + r'''
import json, os, struct, sys
from pathlib import Path
settings = {'GOVERSION':'fixture-go', 'GOROOT':FIXTURE_ROOT, 'GOTOOLDIR':FIXTURE_TOOLS}
if sys.argv[1] == 'env':
    print(json.dumps({key: os.environ.get(key, settings.get(key, '')) for key in sys.argv[3:]}))
elif sys.argv[1] == 'build':
    behavior = json.loads(Path(FIXTURE_BEHAVIOR).read_text())
    with Path(FIXTURE_LOG).open('a') as stream:
        stream.write(json.dumps({'argv':sys.argv[1:], 'environment':dict(os.environ), 'cwd':str(Path.cwd())})+'\n')
    if behavior.get('fail'): raise SystemExit(2)
    path = Path(sys.argv[sys.argv.index('-o')+1])
    data = bytearray(120)
    data[:7] = b'\x7fELF\x02\x01\x01'
    struct.pack_into('<HHI', data, 16, 2, {'amd64':62,'arm64':183}[os.environ['GOARCH']], 1)
    struct.pack_into('<Q', data, 32, 64)
    struct.pack_into('<HHH', data, 52, 64, 56, 1)
    struct.pack_into('<I', data, 64, 1)
    if behavior.get('dynamic'): struct.pack_into('<I', data, 64, 3)
    if behavior.get('wrong_machine'): struct.pack_into('<H', data, 18, 0)
    if behavior.get('truncated'): data = data[:70]
    if behavior.get('link'):
        path.symlink_to(FIXTURE_BEHAVIOR)
    else:
        path.write_bytes(data)
        path.chmod(0o755)
    if behavior.get('extra'): (path.parent/'extra').write_text('undeclared')
    if behavior.get('mutate_tool'): (Path(FIXTURE_TOOLS)/'compile').write_text('changed tool')
    if behavior.get('mutate_source'):
        source = Path('source'); source.chmod(0o644); source.write_text('changed source')
else: raise SystemExit('unsupported fixture command')
'''.replace('FIXTURE_ROOT', repr(str(self.goroot))).replace('FIXTURE_TOOLS', repr(str(self.tools)))
            .replace('FIXTURE_BEHAVIOR', repr(str(self.behavior))).replace('FIXTURE_LOG', repr(str(self.log))))
        self.go.chmod(0o755)
        self.environment = patch.dict(os.environ, {'PATH': str(self.go.parent) + os.pathsep + os.environ['PATH'],
                                                   'CF_BUNDLE_TEST_SECRET': 'must-not-persist'})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.cache = self.root / 'bundles'

    def cleanup(self):
        for path in [self.root, *self.root.rglob('*')]:
            if path.is_dir() and not path.is_symlink():
                path.chmod(0o700)
        self.temporary.cleanup()

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], capture_output=True,
                              check=True, timeout=5).stdout

    @staticmethod
    def make_cli(source, output):
        output.write_bytes(b'fixture CLI bytes; never executed')
        output.chmod(0o755)

    def build(self, **kwargs):
        return bundle.build_bundle(self.repo, self.commit, self.cli, self.cache, **kwargs)

    def builds(self):
        return [json.loads(row) for row in self.log.read_text().splitlines()] if self.log.exists() else []

    def entries(self):
        return list(self.cache.glob('*/bundle.json')) if self.cache.exists() else []

    def test_complete_canonical_bundle_reuses_cli_and_builds_both_architectures_once(self):
        first = self.build()
        self.assertEqual(first, self.build())
        calls = self.builds()
        self.assertEqual([c['environment']['GOARCH'] for c in calls], ['amd64', 'arm64'])
        for call in calls:
            self.assertEqual(call['argv'][:len(bundle.FLAGS)], bundle.FLAGS)
            self.assertEqual(call['argv'][-1], bundle.TARGET)
            self.assertEqual(call['environment']['CGO_ENABLED'], '0')
            self.assertEqual(call['environment']['GOOS'], 'linux')
            self.assertEqual(call['environment']['GOPROXY'], 'off')
            self.assertNotIn('CF_BUNDLE_TEST_SECRET', call['environment'])
            self.assertFalse(Path(call['cwd']).exists())
        record = bundle._load(first)
        self.assertEqual(record['build']['commit'], self.commit)
        self.assertEqual(set(record['build']['guardians']['toolchains']), {'amd64', 'arm64'})
        self.assertEqual(self.original_cli, {p.name: (p.read_bytes(), p.stat().st_mode)
                                             for p in self.cli.parent.iterdir()})
        self.assertNotEqual(self.cli.stat().st_ino, (first / 'agent-workflow').stat().st_ino)
        self.assertNotIn('must-not-persist', (first / 'bundle.json').read_text())

    def test_stages_are_atomic_independent_copies_and_existing_destination_is_refused(self):
        artifact = self.build()
        first = bundle.stage_bundle(artifact, self.root / 'first')
        second = bundle.stage_bundle(artifact, self.root / 'second')
        for relative in ('agent-workflow', 'guardians/linux-amd64', 'guardians/linux-arm64'):
            paths = [artifact / relative, first.parent / relative, second.parent / relative]
            self.assertEqual(len({p.stat().st_ino for p in paths}), 3)
            self.assertEqual(len({p.read_bytes() for p in paths}), 1)
        first.chmod(0o755)
        first.write_bytes(b'consumer changed its own copy')
        self.assertEqual(second.read_bytes(), self.cli.read_bytes())
        self.assertEqual(bundle._load(artifact)['sha256']['agent-workflow'],
                         bundle._digest(self.cli.read_bytes()))
        with self.assertRaisesRegex(artifacts.ArtifactError, 'destination must be absent'):
            bundle.stage_bundle(artifact, second.parent)

    def test_mutated_missing_extra_linked_and_mode_changed_entries_are_refused_on_reuse(self):
        mutations = ('bytes', 'missing', 'extra', 'link', 'mode', 'manifest')
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                self.cache = self.root / ('cache-' + mutation)
                entry = self.build()
                guardian = entry / 'guardians' / 'linux-amd64'
                (entry / 'guardians').chmod(0o755)
                if mutation == 'bytes':
                    data = guardian.read_bytes()
                    guardian.chmod(0o755); guardian.write_bytes(data[:-1] + b'\x01'); guardian.chmod(0o555)
                elif mutation == 'missing': guardian.unlink()
                elif mutation == 'extra': (entry / 'guardians' / 'extra').touch()
                elif mutation == 'link': guardian.unlink(); guardian.symlink_to(self.cli)
                elif mutation == 'mode': guardian.chmod(0o755)
                else:
                    record = entry / 'bundle.json'; record.chmod(0o644); record.write_text('{}')
                    record.chmod(0o444)
                # Restore directory mode so each failure tests the requested content.
                (entry / 'guardians').chmod(0o555)
                with self.assertRaises(artifacts.ArtifactError): self.build()
                with self.assertRaises(artifacts.ArtifactError):
                    bundle.stage_bundle(entry, self.root / ('stage-' + mutation))
                self.assertFalse((self.root / ('stage-' + mutation)).exists())

    def test_bad_elf_failure_extra_and_mutation_never_publish_a_complete_bundle(self):
        cases = {'dynamic': 'must be static', 'wrong_machine': 'machine or program headers',
                 'truncated': 'machine or program headers', 'link': 'regular executable',
                 'extra': 'entries differ', 'mutate_tool': 'toolchain changed',
                 'mutate_source': 'bytes or mode differ', 'fail': None}
        for failure, message in cases.items():
            with self.subTest(failure=failure):
                self.cache = self.root / ('failure-' + failure)
                self.behavior.write_text(json.dumps({failure: True}))
                if failure == 'mutate_source':
                    with self.assertRaisesRegex(BuildCheckError, message): self.build()
                elif message:
                    with self.assertRaisesRegex(artifacts.ArtifactError, message): self.build()
                else:
                    with self.assertRaises(subprocess.CalledProcessError): self.build()
                self.assertEqual(self.entries(), [])
                self.assertEqual([p for p in self.cache.glob('.*-*') if not p.name.startswith('.compiler-')], [])

    def test_cli_wrong_source_or_changed_bytes_are_refused_before_compilation(self):
        cli = self.cli
        cli.chmod(0o755)
        with self.assertRaises(artifacts.ArtifactError): self.build()
        self.assertEqual(self.builds(), [])
        original = cli.read_bytes()
        cli.write_bytes(original + b'changed')
        cli.chmod(0o555)
        with self.assertRaisesRegex(artifacts.ArtifactError, 'artifact bytes or build identity differs'):
            self.build()
        self.assertEqual(self.builds(), [])
        cli.chmod(0o755)
        cli.write_bytes(original)
        cli.chmod(0o555)
        (self.repo / 'source').write_text('new source\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'New source')
        self.commit = self.git('rev-parse', 'HEAD').decode().strip()
        with self.assertRaisesRegex(artifacts.ArtifactError, 'source identity differs'): self.build()
        self.assertEqual(self.builds(), [])

    def test_toolchain_change_selects_fresh_bundle_and_timeout_leaves_no_bundle(self):
        first = self.build()
        (self.tools / 'compile').write_text('different compiler')
        self.assertNotEqual(first, self.build())
        self.assertEqual(len(self.builds()), 4)
        self.cache = self.root / 'timeout'
        real_run = subprocess.run
        def timeout(argv, **kwargs):
            if argv[0] == str(self.go) and argv[1] == 'build':
                self.assertEqual(kwargs['timeout'], 3)
                raise subprocess.TimeoutExpired(argv, 3)
            return real_run(argv, **kwargs)
        with patch.object(bundle.subprocess, 'run', side_effect=timeout):
            with self.assertRaises(subprocess.TimeoutExpired): self.build(build_timeout_seconds=3)
        self.assertEqual(self.entries(), [])

    def test_staging_copy_failure_leaves_no_destination_or_partial_directory(self):
        artifact = self.build()
        with patch.object(bundle.shutil, 'copyfile', side_effect=OSError('fixture copy failure')):
            with self.assertRaises(OSError): bundle.stage_bundle(artifact, self.root / 'stage')
        self.assertFalse((self.root / 'stage').exists())
        self.assertEqual(list(self.root.glob('.stage-*')), [])

    def test_concurrent_requests_publish_one_complete_bundle(self):
        entered, release, contender = threading.Event(), threading.Event(), threading.Event()
        real_run, real_flock = subprocess.run, fcntl.flock
        def blocked_build(argv, **kwargs):
            if argv[0] == str(self.go) and argv[1] == 'build' and not entered.is_set():
                entered.set()
                if not release.wait(2): raise AssertionError('fixture build release timed out')
            return real_run(argv, **kwargs)
        def observe_contention(descriptor, operation):
            try:
                return real_flock(descriptor, operation)
            except BlockingIOError:
                if operation & fcntl.LOCK_NB: contender.set()
                raise
        with patch.object(bundle.subprocess, 'run', side_effect=blocked_build), \
                patch.object(artifacts.fcntl, 'flock', side_effect=observe_contention), \
                ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(self.build)
            try:
                self.assertTrue(entered.wait(1), 'first build did not enter')
                second = workers.submit(self.build)
                self.assertTrue(contender.wait(0.5), 'second request did not encounter real lock contention')
                self.assertFalse(second.done())
                self.assertEqual(self.entries(), [])
            finally:
                release.set()
            result = first.result(timeout=3)
            self.assertEqual(result, second.result(timeout=3))
        self.assertEqual(len(self.builds()), 2)
        self.assertEqual(len(self.entries()), 1)
        bundle._load(result)

    def test_inconsistent_or_unbounded_elf_sections_are_refused(self):
        table, names_header = 136, 200
        data = bytearray(table + 128)
        data[:7] = b'\x7fELF\x02\x01\x01'
        struct.pack_into('<HHI', data, 16, 2, 62, 1)
        struct.pack_into('<Q', data, 32, 64)
        struct.pack_into('<Q', data, 40, table)
        struct.pack_into('<HHHHHH', data, 52, 64, 56, 1, 64, 2, 1)
        struct.pack_into('<I', data, 64, 1)
        strings = b'\0.shstrtab\0'
        data[120:120 + len(strings)] = strings
        struct.pack_into('<IIQQQQIIQQ', data, names_header, 1, 3, 0, 0, 120, len(strings), 0, 0, 1, 0)
        path = self.root / 'elf'
        path.write_bytes(data); path.chmod(0o555)
        bundle._elf(path, 62)
        cases = {'missing_table': (40, '<Q', 0), 'short_table': None,
                 'wrong_entry_size': (58, '<H', 63), 'bad_names_index': (62, '<H', 2),
                 'extended_count': (60, '<H', 0), 'out_of_bounds_data': (names_header + 24, '<Q', 300),
                 'negative_data_offset': (names_header + 24, '<Q', 1 << 63),
                 'bad_name': (names_header, '<I', 1000), 'bad_names_type': (names_header + 4, '<I', 1),
                 'compressed_section': (names_header + 8, '<Q', 0x800)}
        for case, mutation in cases.items():
            with self.subTest(case=case):
                changed = bytearray(data)
                if mutation is None: changed = changed[:-1]
                else: struct.pack_into(mutation[1], changed, mutation[0], mutation[2])
                path.chmod(0o755); path.write_bytes(changed); path.chmod(0o555)
                with self.assertRaisesRegex(artifacts.ArtifactError, 'guardian ELF'):
                    bundle._elf(path, 62)

    @contextmanager
    def fail_final_check(self, port, *, existing):
        calls = 0
        if port == 'archive':
            original = artifacts._archive
            @contextmanager
            def failure(*args):
                with original(*args) as source:
                    yield source
                raise artifacts.ArtifactError('injected archive exit failure')
            with patch.object(artifacts, '_archive', side_effect=failure): yield
        else:
            name = '_cli_record' if port == 'cli' else '_compiler'
            original = getattr(bundle, name)
            last_call = (2 if existing else 3) if port == 'cli' else (3 if existing else 5)
            def failure(*args):
                nonlocal calls
                calls += 1
                value = original(*args)
                if calls == last_call: raise artifacts.ArtifactError('injected final ' + port + ' failure')
                return value
            with patch.object(bundle, name, side_effect=failure): yield

    def test_final_input_and_archive_checks_fail_before_new_bundle_publication(self):
        for port in ('cli', 'compiler', 'archive'):
            with self.subTest(port=port):
                self.cache = self.root / ('late-' + port)
                with self.fail_final_check(port, existing=False):
                    with self.assertRaisesRegex(artifacts.ArtifactError, 'injected'): self.build()
                self.assertEqual(self.entries(), [])
                self.assertEqual([p for p in self.cache.glob('.*-*')
                                  if not p.name.startswith('.compiler-')], [])

    def test_lookup_check_failure_preserves_preexisting_valid_bundle(self):
        for port in ('cli', 'compiler', 'archive'):
            with self.subTest(port=port):
                self.cache = self.root / ('lookup-' + port)
                entry = self.build()
                record = (entry / 'bundle.json').read_bytes()
                builds = len(self.builds())
                with self.fail_final_check(port, existing=True):
                    with self.assertRaisesRegex(artifacts.ArtifactError, 'injected'): self.build()
                self.assertEqual(self.entries(), [entry / 'bundle.json'])
                self.assertEqual((entry / 'bundle.json').read_bytes(), record)
                self.assertEqual(len(self.builds()), builds)
                bundle._load(entry)

    def test_staging_rejects_a_copied_symlink_without_changing_its_target(self):
        artifact = self.build()
        target = self.root / 'outside'
        target.write_text('outside staging authority')
        target.chmod(0o600)
        real_copytree = bundle.shutil.copytree
        def linked_copy(source, destination, **kwargs):
            result = real_copytree(source, destination, **kwargs)
            destination.chmod(0o755)
            path = destination / 'linux-amd64'
            path.unlink()
            path.symlink_to(target)
            return result
        with patch.object(bundle.shutil, 'copytree', side_effect=linked_copy):
            with self.assertRaisesRegex(artifacts.ArtifactError, 'unsafe entry'):
                bundle.stage_bundle(artifact, self.root / 'stage')
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(target.read_text(), 'outside staging authority')
        self.assertFalse((self.root / 'stage').exists())


if __name__ == '__main__':
    unittest.main()
