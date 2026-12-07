"""Real-filesystem differential against exact89 inventory functions; no cache."""
import ast
from contextlib import contextmanager
import hashlib
import json
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import derived_package, dk_pr_fix

ROOT = Path(__file__).parents[1]
ORIGINAL = ROOT / 'tests/fixtures/selected_inventory_original.json'
ORIGINAL_SHA256 = 'fa15b6cc2c0e080579ec91d16f29820049817313b2a9236d0e103421a78edba5'
PREJOIN = ROOT / 'tests/fixtures/selected_inventory_prejoin.json'
PREJOIN_SHA256 = '5d684bda9730580a4d845f5e992783b3ac7305ba901c8f5412da044ecec64b17'


def prejoin(module):
    raw = PREJOIN.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PREJOIN_SHA256:
        raise AssertionError('exact pre-join inventory fixture differs')
    value = json.loads(raw)
    if (set(value) != {'version', 'source_commit', 'functions'} or value['version'] != 1 or
            value['source_commit'] != '11e77005c76a569ea6619813f29729e5049260da'):
        raise AssertionError('closed pre-join inventory fixture required')
    name = Path(module.__file__).relative_to(ROOT).as_posix()
    entry = value['functions'][name]
    if hashlib.sha256(entry['function'].encode()).hexdigest() != entry['sha256']:
        raise AssertionError('pre-join inventory function differs')
    scope = dict(vars(module))
    exec(compile(entry['function'], name + ':prejoin11e770', 'exec'), scope)
    return scope['_files']


def original(module):
    raw = ORIGINAL.read_bytes()
    if hashlib.sha256(raw).hexdigest() != ORIGINAL_SHA256:
        raise AssertionError('exact original inventory fixture differs')
    value = json.loads(raw)
    if set(value) != {'version', 'source_commit', 'functions'} or value['version'] != 1:
        raise AssertionError('closed original inventory fixture required')
    name = Path(module.__file__).relative_to(ROOT).as_posix()
    entry = value['functions'][name]
    if hashlib.sha256(entry['function'].encode()).hexdigest() != entry['function_sha256']:
        raise AssertionError('original inventory function differs')
    function = ast.parse(entry['function']).body[0]
    scope = dict(vars(module))
    exec(compile(ast.Module(body=[function], type_ignores=[]), name + ':original89', 'exec'), scope)
    return scope['_files']


class InventoryPaths(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='inventory-prefix-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pairs = [(module, original(module)) for module in (dk_pr_fix, derived_package)]

    def outcome(self, function, root):
        try:
            return ('value', function(root))
        except (ValueError, OSError) as error:
            return ('error', type(error), str(error))

    def same(self, root=None):
        for module, old in self.pairs:
            with self.subTest(module=module.__name__, root=str(root or self.root)):
                self.assertEqual(self.outcome(old, root or self.root), self.outcome(module._files, root or self.root))

    def trace(self, function, root):
        events = []
        walk, lstat, opened, sha256 = os.walk, os.lstat, io.open, hashlib.sha256
        def walking(*args, **kwargs):
            for directory, names, leaves in walk(*args, **kwargs):
                events.append(('walk', os.fspath(directory), tuple(names), tuple(leaves)))
                yield directory, names, leaves
        def stating(path, *args, **kwargs):
            value = lstat(path, *args, **kwargs)
            events.append(('lstat', os.fspath(path), value.st_mode, value.st_size))
            return value
        def hashing(raw, *args, **kwargs):
            value = sha256(raw, *args, **kwargs)
            events.append(('sha256', len(raw), value.hexdigest()))
            return value
        @contextmanager
        def reading(path, *args, **kwargs):
            events.append(('open', os.fspath(path), args, kwargs))
            with opened(path, *args, **kwargs) as stream:
                class Read:
                    def read(inner):
                        raw = stream.read()
                        events.append(('read', os.fspath(path), len(raw), sha256(raw).hexdigest()))
                        return raw
                yield Read()
        with patch.object(os, 'walk', walking), patch.object(os, 'lstat', stating), \
             patch.object(io, 'open', reading), patch.object(hashlib, 'sha256', hashing):
            value = self.outcome(function, root)
        return value, events

    def tree(self):
        for name, raw, mode in [('a/deep/é space/.hidden', b'actual\x00bytes', 0o400),
                                ('a/file', b'', 0o755), ('日本語/one', b'one', 0o640),
                                ('root file', b'two', 0o600)]:
            path = self.root / name; path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw); path.chmod(mode)
        (self.root / 'empty directory').mkdir(mode=0o700)

    def test_nested_unicode_spaces_dotfiles_modes_and_normalized_root_forms_match(self):
        self.tree(); self.same(); self.same(str(self.root)); self.same(self.root / 'a' / '..')
        relative = Path(os.path.relpath(self.root, ROOT)); self.same(relative)
        old = Path.cwd()
        try:
            os.chdir(self.root); self.same(Path('.')); self.same(Path('./a/..'))
            for root in (Path('.'), './', './a/..'):
                for module, _ in self.pairs:
                    self.assertEqual(self.trace(prejoin(module), root), self.trace(module._files, root))
        finally:
            os.chdir(old)
        # Exact native path strings and ordered observations must also match
        # the immediate predecessor, including noncanonical string roots.
        for root in (self.root, str(self.root) + '/', str(self.root) + '/./',
                     str(self.root).replace('/tmp/', '//tmp/'), self.root / 'a' / '..'):
            for module, _ in self.pairs:
                self.assertEqual(self.trace(prejoin(module), root), self.trace(module._files, root))
        files, directories = derived_package._files(self.root)
        self.assertEqual(files['a/file'], (0o755, b''))
        self.assertIn('empty directory', directories)
        self.assertEqual(dk_pr_fix._files(self.root)['a/deep/é space/.hidden'], hashlib.sha256(b'actual\x00bytes').hexdigest())

    def test_linked_leaf_directory_and_dangling_entries_keep_exact_refusals(self):
        self.tree()
        for target in [self.root / 'root file', self.root / 'a', self.root / 'absent']:
            path = self.root / 'linked'; path.symlink_to(target)
            try:
                self.same()
                self.assertEqual(self.outcome(derived_package._files, self.root)[0], 'error')
            finally:
                path.unlink()

    def test_fifo_special_entry_and_missing_roots_match_without_opening_fifo(self):
        os.mkfifo(self.root / 'pipe', 0o600); self.same()
        self.assertEqual(self.outcome(dk_pr_fix._files, self.root)[0], 'error')
        self.same(self.root / 'absent')

    def test_bytecode_entries_keep_original_error_or_capture_behavior(self):
        for name, directory in [('__pycache__', True), ('nested/one.pyc', False), ('nested/one.pyo', False)]:
            path = self.root / name
            if directory: path.mkdir()
            else: path.parent.mkdir(exist_ok=True); path.write_bytes(b'actual bytecode marker')
            self.same()
            self.assertEqual(self.outcome(dk_pr_fix._files, self.root)[0], 'error')
            if directory: path.rmdir()
            else: path.unlink()

    def test_count_limit_is_original8192_and_each_call_recaptures_all_entries(self):
        self.assertEqual(derived_package.MAX_FILES, 8192)
        for i in range(8192): (self.root / str(i)).touch()
        self.same()
        (self.root / 'overflow').touch(); self.same()
        self.assertEqual(self.outcome(derived_package._files, self.root),
                         ('error', ValueError, 'installed package exceeds staging bounds'))

    def test_size_limit_and_changed_capture_keep_exact_original_refusals(self):
        # Exercise the unchanged aggregate-byte predicate with finite real bytes;
        # the production constant itself remains exactly64MiB.
        self.assertEqual(derived_package.MAX_BYTES, 64 << 20)
        (self.root / 'one').write_bytes(b'1234')
        with patch.object(derived_package, 'MAX_BYTES', 4), patch.dict(self.pairs[1][1].__globals__, MAX_BYTES=4):
            self.same()
        (self.root / 'two').write_bytes(b'5')
        with patch.object(derived_package, 'MAX_BYTES', 4), patch.dict(self.pairs[1][1].__globals__, MAX_BYTES=4):
            self.same()
        real = io.open
        @contextmanager
        def truncated(path, *args, **kwargs):
            with real(path, *args, **kwargs) as stream:
                class TruncatedRead:
                    def read(self): return stream.read()[:-1]
                yield TruncatedRead()
        for module, old in self.pairs:
            with patch.object(io, 'open', truncated):
                self.assertEqual(self.outcome(old, self.root), self.outcome(module._files, self.root))
            if module is derived_package:
                with patch.object(io, 'open', truncated):
                    self.assertEqual(self.outcome(module._files, self.root),
                                     ('error', ValueError, 'installed package changed during capture'))

    def test_every_actual_read_is_repeated_and_new_bytes_names_modes_are_observed(self):
        self.tree(); real = io.open
        for module, old in self.pairs:
            observed = []
            @contextmanager
            def read(path, *args, **kwargs):
                with real(path, *args, **kwargs) as stream:
                    class ObservedRead:
                        def read(inner):
                            observed.append(Path(path).relative_to(self.root).as_posix())
                            return stream.read()
                    yield ObservedRead()
            with patch.object(io, 'open', read): old_value = old(self.root)
            old_reads = observed[:]; observed.clear()
            with patch.object(io, 'open', read): new_value = module._files(self.root)
            self.assertEqual(new_value, old_value); self.assertEqual(observed, old_reads)
            self.assertEqual(len(observed), 4)
        (self.root / 'a/file').write_bytes(b'fresh actual mutation')
        (self.root / 'a/file').chmod(0o600); (self.root / 'new').write_bytes(b'new')
        self.same()
        self.assertEqual(derived_package._files(self.root)[0]['a/file'], (0o600, b'fresh actual mutation'))
        for module, _ in self.pairs:
            self.assertEqual(self.trace(prejoin(module), self.root), self.trace(module._files, self.root))
            old, old_events = self.trace(prejoin(module), self.root)
            (self.root / 'a/file').write_bytes(b'changed again without any shared-call cache')
            new, new_events = self.trace(module._files, self.root)
            self.assertNotEqual(new, old)
            self.assertNotEqual(new_events, old_events)
            self.assertEqual(self.trace(prejoin(module), self.root), self.trace(module._files, self.root))
            # Leave a different starting byte sequence for the next module.
            (self.root / 'a/file').write_bytes(b'next actual source capture')

    def test_actual_permission_and_read_errors_keep_same_exception(self):
        path = self.root / 'private'; path.write_bytes(b'real'); path.chmod(0)
        try: self.same()
        finally: path.chmod(0o600)
        for module, old in self.pairs:
            with patch.object(io, 'open', side_effect=OSError('actual read seam')):
                self.assertEqual(self.outcome(old, self.root), self.outcome(module._files, self.root))
