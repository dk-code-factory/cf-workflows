"""Relative-prefix spelling and fallback rules using literal walk/read ports.

Actual path traversal, file replacement, directory descent and mutation remain
filesystem differential integrations against the pinned historical functions.
"""
import ast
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
from tests import test_selected_relative_prefix as historical


def original(module):
    entry = historical.FROZEN_ORIGINALS[module.__name__]
    if hashlib.sha256(entry['function'].encode()).hexdigest() != entry['function_sha256']:
        raise AssertionError('historical inventory function changed')
    scope = dict(vars(module))
    node = ast.parse(entry['function']).body[0]
    exec(compile(ast.Module(body=[node], type_ignores=[]), 'exact325a-unit', 'exec'), scope)
    return scope['_files']


def observe(function, root, *, directory=None):
    events = []
    def walking(raw_root, *args, **kwargs):
        events.append(('walk', args, {key: value.__name__ if callable(value) else value
                                     for key, value in kwargs.items()}))
        normalized = os.fspath(raw_root)
        yield normalized if directory is None else directory, [], ['leaf']
    def metadata(path):
        events.append(('lstat', path))
        return SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_size=4)
    def reading(path, *args):
        events.append(('read', path, args))
        return io.BytesIO(b'data')
    # _files imports io locally; leave the runner's global open APIs alone.
    reader = ModuleType('io'); reader.open = reading
    with patch.dict(sys.modules, {'io': reader}), \
            patch.object(os, 'walk', side_effect=walking), patch.object(os, 'lstat', side_effect=metadata), \
            patch.object(Path, 'is_symlink', return_value=False), patch.object(Path, 'is_dir', return_value=True):
        try:
            outcome = ('value', function(root))
        except (ValueError, OSError, TypeError) as error:
            outcome = ('error', type(error), str(error))
    return outcome, events


class RelativePrefixRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('relative prefix rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_custom_fspath_and_path_subclasses_keep_original_calls(self):
        class Custom:
            def __init__(self): self.calls = 0
            def __fspath__(self):
                self.calls += 1
                return '/unit/package'
        class CustomPath(type(Path())):
            calls = 0
            def __fspath__(self):
                type(self).calls += 1
                return super().__fspath__()
        for module in (dk_pr_fix, derived_package):
            for factory in (Custom, lambda: CustomPath('/unit/package')):
                with self.subTest(module=module.__name__, factory=factory):
                    before, after = factory(), factory()
                    CustomPath.calls = 0
                    expected = observe(original(module), before)
                    calls = before.calls
                    CustomPath.calls = 0
                    actual = observe(module._files, after)
                    self.assertEqual(actual, expected)
                    self.assertEqual(after.calls, calls)
                    self.assertEqual(actual[0][0], 'value')
                    self.assertEqual(actual[1][-1][0], 'read')

    def test_same_anchor_delimiters_and_other_anchors_refuse_before_stat_or_read(self):
        for module in (dk_pr_fix, derived_package):
            accepted = observe(module._files, '/unit/package', directory='/unit/package/nested')
            self.assertEqual(accepted[0][0], 'value')
            for root, directory in (('/unit/package', '/unit/package2'), ('/', '//outside'),
                                    ('//', '/outside'), ('/unit/package', '/unrelated')):
                with self.subTest(module=module.__name__, root=root, directory=directory):
                    expected = observe(original(module), root, directory=directory)
                    actual = observe(module._files, root, directory=directory)
                    self.assertEqual(actual, expected)
                    self.assertEqual(actual[0][0], 'error')
                    self.assertIs(actual[0][1], ValueError)
                    self.assertEqual([event[0] for event in actual[1]], ['walk'])

    def test_literal_root_and_directory_spelling_retains_relative_keys_and_read_path(self):
        for module in (dk_pr_fix, derived_package):
            for root, directory, relative, native in (
                ('.', '.', 'leaf', 'leaf'),
                ('/unit/package', '/unit/package', 'leaf', '/unit/package/leaf'),
                ('/unit/package', '/unit/package/é space', 'é space/leaf', '/unit/package/é space/leaf'),
                ('//unit/package', '//unit/package/nested', 'nested/leaf', '//unit/package/nested/leaf'),
                ('/unit/package/a/..', '/unit/package/a/../nested', 'nested/leaf', '/unit/package/a/../nested/leaf')):
                with self.subTest(module=module.__name__, root=root, directory=directory):
                    actual = observe(module._files, root, directory=directory)
                    self.assertEqual(actual, observe(original(module), root, directory=directory))
                    result = actual[0][1]
                    self.assertEqual(result, ({relative: (0o644, b'data')}, {}) if module is derived_package
                                     else {relative: hashlib.sha256(b'data').hexdigest()})
                    self.assertEqual(actual[1][-1][1], native)
