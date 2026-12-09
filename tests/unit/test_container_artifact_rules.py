"""Artifact validators over literal bytes and a narrow captured-file reader."""
import copy
from contextlib import contextmanager
import json
from pathlib import Path
import stat
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import container_component_artifacts as bundle
from scripts import engine_artifacts as artifacts


def elf_bytes(machine=62, *, sections=False):
    data = bytearray(264 if sections else 120)
    data[:7] = b'\x7fELF\x02\x01\x01'
    struct.pack_into('<HHI', data, 16, 2, machine, 1)
    struct.pack_into('<Q', data, 32, 64)
    struct.pack_into('<HHH', data, 52, 64, 56, 1)
    struct.pack_into('<I', data, 64, 1)
    if sections:
        struct.pack_into('<Q', data, 40, 136)
        struct.pack_into('<HHH', data, 58, 64, 2, 1)
        strings = b'\0.shstrtab\0'
        data[120:120 + len(strings)] = strings
        struct.pack_into('<IIQQQQIIQQ', data, 200, 1, 3, 0, 0, 120, len(strings), 0, 0, 1, 0)
    return bytes(data)


@contextmanager
def captured_files(files, directories=()):
    """Exact captured metadata/byte ports; validators execute unchanged."""
    directories = set(directories)
    allowed = set(files) | directories
    def known(path):
        if path not in allowed:
            raise AssertionError('undeclared captured path: ' + str(path))
    def metadata(path):
        known(path)
        return SimpleNamespace(st_mode=(stat.S_IFDIR | 0o555) if path in directories else
                               stat.S_IFREG | (0o444 if path.suffix == '.json' else 0o555))
    def read(path):
        known(path)
        return files[path]
    def children(path):
        known(path)
        return iter(item for item in allowed if item.parent == path)
    def is_dir(path):
        known(path)
        return path in directories
    def is_link(path):
        known(path)
        return False
    with patch.object(Path, 'lstat', metadata), patch.object(Path, 'stat', metadata), \
            patch.object(Path, 'read_bytes', read), patch.object(Path, 'iterdir', children), \
            patch.object(Path, 'is_dir', is_dir), patch.object(Path, 'is_symlink', is_link):
        yield


def bundle_values():
    cli_bytes = b'literal original CLI bytes; never executed'
    identity = {'toolchain': {'version': 'unit'}, 'flags': [], 'environment': {}}
    cli_record = {'schema_version': 1, 'build': {'commit': 'a' * 40, 'source_fingerprint': 'b' * 64,
                   'identity': identity}, 'sha256': bundle._digest(cli_bytes)}
    build = {'commit': 'a' * 40, 'source_fingerprint': 'b' * 64, 'cli': cli_record,
             'guardians': {'flags': list(bundle.FLAGS), 'target': bundle.TARGET, 'machines': dict(bundle.MACHINES),
                           'toolchains': {'amd64': {'original': 'compiler'}, 'arm64': {'original': 'compiler'}},
                           'environment_sha256': {'amd64': 'c' * 64, 'arm64': 'd' * 64}}}
    root = Path('/unit/bundles') / bundle._digest(artifacts._json(build))
    files = {root / 'agent-workflow': cli_bytes}
    for arch, machine in bundle.MACHINES.items():
        files[root / 'guardians' / ('linux-' + arch)] = elf_bytes(machine)
    checksums = {'linux-' + arch: bundle._digest(files[root / 'guardians' / ('linux-' + arch)])
                 for arch in bundle.MACHINES}
    files[root / 'guardians/checksums.json'] = artifacts._json(checksums) + b'\n'
    record = {'schema_version': 1, 'build': build,
              'sha256': {str(path.relative_to(root)): bundle._digest(raw) for path, raw in files.items()}}
    files[root / 'bundle.json'] = artifacts._json(record) + b'\n'
    return root, files, record


class ContainerArtifactRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen',
                       'subprocess.run', 'sqlite3.connect', 'socket.socket'):
            guard = patch(target, side_effect=AssertionError('artifact rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_static_elf_headers_machine_and_program_bounds_use_literal_bytes(self):
        path = Path('/unit/guardian')
        for machine in bundle.MACHINES.values():
            raw = elf_bytes(machine)
            with captured_files({path: raw}):
                self.assertEqual(bundle._elf(path, machine), bundle._digest(raw))
        for injury in ('dynamic', 'wrong_machine', 'truncated', 'magic', 'encoding', 'entry-size', 'program-count'):
            changed = bytearray(elf_bytes())
            if injury == 'dynamic': struct.pack_into('<I', changed, 64, 3)
            elif injury == 'wrong_machine': struct.pack_into('<H', changed, 18, 0)
            elif injury == 'truncated': changed = changed[:70]
            elif injury == 'magic': changed[:4] = b'NOPE'
            elif injury == 'encoding': changed[5] = 2
            elif injury == 'entry-size': struct.pack_into('<H', changed, 54, 55)
            else: struct.pack_into('<H', changed, 56, 0)
            with self.subTest(injury=injury), captured_files({path: bytes(changed)}), self.assertRaises(artifacts.ArtifactError):
                bundle._elf(path, 62)

    def test_inconsistent_or_unbounded_elf_sections_are_refused(self):
        path = Path('/unit/guardian')
        data = elf_bytes(sections=True)
        with captured_files({path: data}):
            self.assertEqual(bundle._elf(path, 62), bundle._digest(data))
        names_header = 200
        cases = {'missing_table': (40, '<Q', 0), 'short_table': None,
                 'wrong_entry_size': (58, '<H', 63), 'bad_names_index': (62, '<H', 2),
                 'extended_count': (60, '<H', 0), 'out_of_bounds_data': (names_header + 24, '<Q', 300),
                 'negative_data_offset': (names_header + 24, '<Q', 1 << 63),
                 'bad_name': (names_header, '<I', 1000), 'bad_names_type': (names_header + 4, '<I', 1),
                 'compressed_section': (names_header + 8, '<Q', 0x800)}
        for case, mutation in cases.items():
            changed = bytearray(data)
            if mutation is None: changed = changed[:-1]
            else: struct.pack_into(mutation[1], changed, mutation[0], mutation[2])
            with self.subTest(case=case), captured_files({path: bytes(changed)}), \
                    self.assertRaisesRegex(artifacts.ArtifactError, 'guardian ELF'):
                bundle._elf(path, 62)

    def test_bundle_record_schema_cli_and_guardian_build_identity_are_closed(self):
        root, files, original = bundle_values()
        directories = (root, root / 'guardians')
        with captured_files(files, directories):
            self.assertEqual(bundle._load(root), original)
            self.assertEqual(bundle._load(root, original['build']), original)
            with self.assertRaisesRegex(artifacts.ArtifactError, 'build identity'):
                bundle._load(root, {**original['build'], 'commit': 'e' * 40})
        mutations = [
            lambda r: r.update(schema_version=True), lambda r: r.update(extra=True), lambda r: r.pop('sha256'),
            lambda r: r['build'].update(extra=True), lambda r: r['build']['cli'].update(schema_version=True),
            lambda r: r['build']['cli'].update(extra=True), lambda r: r['build']['cli']['build'].update(commit='e' * 40),
            lambda r: r['build']['cli']['build'].update(source_fingerprint='e' * 64),
            lambda r: r['build']['cli']['build']['identity'].update(toolchain={}),
            lambda r: r['build']['guardians'].update(flags=['build']),
            lambda r: r['build']['guardians'].update(target='./arbitrary'),
            lambda r: r['build']['guardians'].update(machines={'amd64': 0}),
            lambda r: r['build']['guardians'].update(toolchains={'amd64': {}}),
            lambda r: r['build']['guardians'].update(environment_sha256={'amd64': 'c' * 64}),
        ]
        for index, mutate in enumerate(mutations):
            changed = copy.deepcopy(original)
            mutate(changed)
            records = {**files, root / 'bundle.json': artifacts._json(changed)}
            with self.subTest(mutation=index), captured_files(records, directories), self.assertRaises(artifacts.ArtifactError):
                bundle._load(root)

    def test_checksums_cli_hash_and_cache_key_are_independently_bound(self):
        root, files, original = bundle_values()
        for injury in ('checksums', 'cli-bytes', 'cli-receipt', 'manifest-hash', 'cache-key'):
            changed = copy.deepcopy(files)
            record = copy.deepcopy(original)
            selected_root = root
            if injury == 'checksums': changed[root / 'guardians/checksums.json'] = b'{}'
            elif injury == 'cli-bytes': changed[root / 'agent-workflow'] += b'foreign'
            elif injury == 'cli-receipt': record['build']['cli']['sha256'] = 'e' * 64
            elif injury == 'manifest-hash': record['sha256']['guardians/linux-amd64'] = 'e' * 64
            else:
                selected_root = root.with_name('foreign-cache-key')
                changed = {selected_root / path.relative_to(root): raw for path, raw in changed.items()}
            changed[selected_root / 'bundle.json'] = artifacts._json(record)
            with self.subTest(injury=injury), captured_files(changed, (selected_root, selected_root / 'guardians')), \
                    self.assertRaises(artifacts.ArtifactError):
                bundle._load(selected_root)

    def test_cli_source_receipt_requires_exact_commit_fingerprint_and_frozen_identity(self):
        _, _, bundled = bundle_values()
        original = bundled['build']['cli']
        root = Path('/unit/cli-cache/original')
        files = {root / 'agent-workflow': b'literal original CLI bytes; never executed',
                 root / 'build.json': artifacts._json(original)}
        with captured_files(files, (root,)):
            self.assertEqual(bundle._cli_record(root / 'agent-workflow', 'a' * 40, 'b' * 64), original)
        for injury in ('receipt-type', 'missing-build', 'commit', 'source', 'identity', 'binary-digest'):
            changed = copy.deepcopy(original)
            if injury == 'receipt-type': changed = []
            elif injury == 'missing-build': changed.pop('build')
            elif injury == 'commit': changed['build']['commit'] = 'e' * 40
            elif injury == 'source': changed['build']['source_fingerprint'] = 'e' * 64
            elif injury == 'identity': changed['build']['identity']['flags'] = [True]
            else: changed['sha256'] = 'e' * 64
            records = {**files, root / 'build.json': artifacts._json(changed)}
            with self.subTest(injury=injury), captured_files(records, (root,)), self.assertRaises(artifacts.ArtifactError):
                bundle._cli_record(root / 'agent-workflow', 'a' * 40, 'b' * 64)
