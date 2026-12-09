"""Inventory bounds and entry decisions through literal walk/stat/read ports.

Filesystem traversal, links, special files, permissions and ordered path traces
remain differential integration checks against the pinned original functions.
"""
import copy
import hashlib
import io
import os
from pathlib import Path
import stat
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import derived_package, dk_pr_fix

ROOT = Path('/unit/inventory')


def capture(function, walks, metadata, contents, reads=None):
    """Supply only the inventory's walk, metadata and byte-read observations."""
    reads = [] if reads is None else reads
    def opened(path, *args):
        if args != ('rb', -1, None, None, None):
            raise AssertionError('unexpected inventory read mode')
        reads.append(path)
        return io.BytesIO(contents[path])
    # _files imports io locally. Supply that local import without replacing
    # io.open, Path.open or builtins.open used by the surrounding test runner.
    reader = ModuleType('io'); reader.open = opened
    with patch.dict(sys.modules, {'io': reader}), \
            patch.object(Path, 'is_symlink', return_value=False), \
            patch.object(Path, 'is_dir', return_value=True), \
            patch.object(os, 'walk', return_value=iter(copy.deepcopy(walks))), \
            patch.object(os, 'lstat', side_effect=metadata.__getitem__):
        return function(ROOT)


def regular(raw, *, size=None, mode=0o644):
    return SimpleNamespace(st_mode=stat.S_IFREG | mode, st_size=len(raw) if size is None else size)


class InventoryPathRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('inventory rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_count_limit_is_original8192_and_overflow_is_not_read(self):
        self.assertEqual(derived_package.MAX_FILES, 8192)
        names = [str(index) for index in range(8192)]
        metadata = {str(ROOT / name): regular(b'') for name in names}
        contents = {path: b'' for path in metadata}
        reads = []
        files, directories = capture(derived_package._files, [(str(ROOT), [], names)], metadata, contents, reads)
        self.assertEqual(set(files), set(names)); self.assertEqual(directories, {})
        self.assertEqual(len(reads), 8192)
        metadata[str(ROOT / 'overflow')] = regular(b'')
        contents[str(ROOT / 'overflow')] = b''
        reads = []
        with self.assertRaisesRegex(ValueError, '^installed package exceeds staging bounds$'):
            capture(derived_package._files, [(str(ROOT), [], names + ['overflow'])], metadata, contents, reads)
        self.assertEqual(len(reads), 8192)
        self.assertNotIn(str(ROOT / 'overflow'), reads)

    def test_size_limit_accepts_exact_total_and_refuses_next_byte_before_read(self):
        self.assertEqual(derived_package.MAX_BYTES, 64 << 20)
        one, two = str(ROOT / 'one'), str(ROOT / 'two')
        metadata = {one: regular(b'1234'), two: regular(b'5')}
        contents = {one: b'1234', two: b'5'}
        # Keep the historical fixed constant asserted above; exercise the same
        # aggregate predicate with four finite bytes, as the old test did.
        with patch.object(derived_package, 'MAX_BYTES', 4):
            self.assertEqual(capture(derived_package._files, [(str(ROOT), [], ['one'])], metadata, contents),
                             ({'one': (0o644, b'1234')}, {}))
            reads = []
            with self.assertRaisesRegex(ValueError, '^installed package exceeds staging bounds$'):
                capture(derived_package._files, [(str(ROOT), [], ['one', 'two'])], metadata, contents, reads)
            self.assertEqual(reads, [one])

    def test_read_size_must_match_observed_metadata_before_capture_returns(self):
        path = str(ROOT / 'one')
        walks = [(str(ROOT), [], ['one'])]
        metadata = {path: regular(b'1234')}
        self.assertEqual(capture(derived_package._files, walks, metadata, {path: b'1234'}),
                         ({'one': (0o644, b'1234')}, {}))
        with self.assertRaisesRegex(ValueError, '^installed package changed during capture$'):
            capture(derived_package._files, walks, metadata, {path: b'123'})
        # The installation-hash reader historically hashes the bytes returned
        # by its port; only the staging reader owns the stat/read-length guard.
        self.assertEqual(capture(dk_pr_fix._files, walks, metadata, {path: b'123'}),
                         {'one': hashlib.sha256(b'123').hexdigest()})

    def test_bytecode_names_refuse_before_metadata_or_read_and_staging_keeps_original_behavior(self):
        ordinary = str(ROOT / 'ordinary.py')
        self.assertEqual(capture(dk_pr_fix._files, [(str(ROOT), [], ['ordinary.py'])],
            {ordinary: regular(b'source')}, {ordinary: b'source'}),
            {'ordinary.py': hashlib.sha256(b'source').hexdigest()})
        for name, directory in (('__pycache__', True), ('one.pyc', False), ('one.pyo', False)):
            with self.subTest(name=name):
                walks = [(str(ROOT), [name] if directory else [], [] if directory else [name])]
                reads = []
                with self.assertRaisesRegex(dk_pr_fix.InstallationError,
                                            'installed closure contains Python bytecode: ' + name):
                    capture(dk_pr_fix._files, walks, {}, {}, reads)
                self.assertEqual(reads, [])
                path = str(ROOT / name)
                info = SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_size=0) if directory else regular(b'bytecode')
                staged = capture(derived_package._files, walks, {path: info}, {path: b'bytecode'})
                self.assertEqual(staged, ({}, {name: 0o700}) if directory else ({name: (0o644, b'bytecode')}, {}))
