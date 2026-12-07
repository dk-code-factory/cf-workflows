"""Stateless path spelling only; real full scans against exact325a functions."""
import ast
from contextlib import contextmanager
import hashlib
import io
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import derived_package, dk_pr_fix


def restore_current_derived_profile(case, raw):
    """Invert only the qualified current-profile factor before the older factors."""
    import json
    from test_selected_current_capsule import restore_current_q1_function
    witness=json.loads((Path(__file__).parent/'fixtures/selected_current_inputs/inverses.json').read_bytes())
    original=witness['functions']['derived_package:_selected_profile']
    case.assertEqual(hashlib.sha256(original['source'].encode()).hexdigest(),original['sha256'])
    expected=witness['current_q1_reader']
    tree=ast.parse(raw);lines=raw.splitlines(keepends=True)
    functions={node.name:node for node in tree.body if isinstance(node,ast.FunctionDef)}
    names=('_selected_profile_shape','_selected_profile','_current_selected_plan','stage_current_selected')
    for name in names:
        case.assertEqual(sum(isinstance(node,ast.FunctionDef) and node.name==name for node in tree.body),1)
    segments={name:''.join(lines[functions[name].lineno-1:functions[name].end_lineno]) for name in names}
    case.assertEqual(segments['_selected_profile_shape'],expected['profile_shape']+'\n')
    case.assertEqual(segments['_selected_profile'],expected['profile_wrapper']+'\n')
    restored=restore_current_q1_function(case,'derived_package.py','_selected_profile',functions['_selected_profile'])
    case.assertEqual(ast.dump(restored),ast.dump(ast.parse(original['source']).body[0]))
    # These fixed hashes bind every statement removed from immutable d3402c9;
    # a changed current guard cannot be discarded as an ignored extension.
    added={'_current_selected_plan':'ece7b8979d98426e9907572cdc750c9dd419bc2b1b7200ce237366491465b783',
           'stage_current_selected':'b7c1797b17b98223da47f2b66d5a049a484f31d3307025800e892d6cd82537be'}
    for name,digest in added.items():
        case.assertEqual(hashlib.sha256(segments[name].encode()).hexdigest(),digest,name)
        block=segments[name]+'\n\n';case.assertEqual(raw.count(block),1)
        raw=raw.replace(block,'')
    block=segments['_selected_profile_shape']+'\n\n'+segments['_selected_profile']
    case.assertEqual(raw.count(block),1)
    return raw.replace(block,original['source']+'\n')


# FROZEN_ORIGINALS is generated below from immutable325a before qualification.
FROZEN_ORIGINALS = {'cf_workflows.dk_pr_fix': {'file_sha256': '56a357351a682b56a12c0f395694bdff141bd132b3e65c94f9449adaab5cbd8b', 'function': 'def _files(root):\n    """Every regular file below root; symlinks, special files and bytecode caches reject.\n\n    Python would load a cached .pyc instead of its verified source, so a cache is\n    never part of a verified installation.\n    """\n    import io\n\n    result = {}\n    for directory, names, files in os.walk(root):\n        directory_path = Path(directory)\n        relative_directory = directory_path.relative_to(root).as_posix()\n        prefix = "" if relative_directory == "." else relative_directory + "/"\n        native_directory = os.fspath(directory_path)\n        names.sort()\n        for name in names + sorted(files):\n            path = name if native_directory == "." else os.path.join(native_directory, name)\n            relative = prefix + name\n            if name == \'__pycache__\' or name.endswith((\'.pyc\', \'.pyo\')):\n                raise InstallationError(\'installed closure contains Python bytecode: \'\n                                        + relative)\n            mode = os.lstat(path).st_mode\n            if stat.S_ISLNK(mode):\n                raise InstallationError(\'installed closure contains a symlink: \' + relative)\n            if stat.S_ISDIR(mode):\n                continue\n            if not stat.S_ISREG(mode):\n                raise InstallationError(\'installed closure contains a special file: \' + relative)\n            with io.open(path, "rb", -1, None, None, None) as stream:\n                result[relative] = hashlib.sha256(stream.read()).hexdigest()\n    return result', 'function_sha256': '4a8a0563ef0f395af311f515016d7f09417e6f466ccbd627e153346c5243e856'}, 'cf_workflows.derived_package': {'file_sha256': 'a22613c66d993e6ccd00a58814955810c21bda88b3d2b177b82d2d4558b84790', 'function': 'def _files(root):\n    import io\n\n    def unreadable(error):\n        raise ValueError(\'cannot completely capture installed package: \' + str(error)) from error\n\n    root = Path(root)\n    if root.is_symlink() or not root.is_dir():\n        raise ValueError(\'installed package root must be an unlinked directory\')\n    files, directories, size = {}, {}, 0\n    for directory, names, leaves in os.walk(root, followlinks=False, onerror=unreadable):\n        directory_path = Path(directory)\n        relative_directory = directory_path.relative_to(root).as_posix()\n        prefix = "" if relative_directory == "." else relative_directory + "/"\n        native_directory = os.fspath(directory_path)\n        for name in sorted(names + leaves):\n            path = name if native_directory == "." else os.path.join(native_directory, name)\n            info = os.lstat(path)\n            relative = prefix + name\n            if stat.S_ISDIR(info.st_mode):\n                directories[relative] = stat.S_IMODE(info.st_mode)\n            elif stat.S_ISREG(info.st_mode):\n                size += info.st_size\n                if len(files) >= MAX_FILES or size > MAX_BYTES:\n                    raise ValueError(\'installed package exceeds staging bounds\')\n                with io.open(path, "rb", -1, None, None, None) as stream:\n                    content = stream.read()\n                if len(content) != info.st_size:\n                    raise ValueError(\'installed package changed during capture\')\n                files[relative] = (stat.S_IMODE(info.st_mode), content)\n            else:\n                raise ValueError(\'installed package contains a linked or special entry\')\n    return files, directories', 'function_sha256': '57d6dcc95c497214415aac18bdd7ef634c0fe2fc67f63c17a465c5698cb7c0d3'}}


class RelativePrefix(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='relative-prefix-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'package'
        self.root.mkdir()
        self.modules = (dk_pr_fix, derived_package)

    def original(self, module):
        entry = FROZEN_ORIGINALS[module.__name__]
        self.assertEqual(hashlib.sha256(entry['function'].encode()).hexdigest(), entry['function_sha256'])
        scope = dict(vars(module))
        node = ast.parse(entry['function']).body[0]
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'exact325a-original', 'exec'), scope)
        return scope['_files']

    def tree(self):
        for name, body, mode in [('a/deep/é space/.hidden', b'actual\x00bytes', 0o400),
                                 ('a/file', b'', 0o755), ('日本語/one', b'one', 0o640),
                                 ('root file', b'two', 0o600), ('back\\slash', b'back', 0o600)]:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
            path.chmod(mode)
        (self.root / 'empty directory').mkdir(mode=0o700)

    def outcome(self, function, root):
        try:
            return ('value', function(root))
        except (ValueError, OSError, TypeError) as error:
            return ('error', type(error), str(error))

    @contextmanager
    def observations(self, mutate=None):
        calls = []
        walk, lstat, opened, sha = os.walk, os.lstat, io.open, hashlib.sha256

        def observe_walk(*args, **kwargs):
            for directory, names, files in walk(*args, **kwargs):
                calls.append(('walk', os.fspath(directory), tuple(names), tuple(files)))
                yield directory, names, files

        def observe_stat(path, *args, **kwargs):
            calls.append(('lstat', os.fspath(path), args, kwargs))
            if mutate is not None:
                mutate(path)
            return lstat(path, *args, **kwargs)

        @contextmanager
        def observe_open(path, *args, **kwargs):
            calls.append(('open', os.fspath(path), args, kwargs))
            with opened(path, *args, **kwargs) as stream:
                class Read:
                    def read(inner):
                        body = stream.read()
                        calls.append(('read', os.fspath(path), body))
                        return body
                yield Read()

        def observe_hash(body=b'', *args, **kwargs):
            calls.append(('hash', body, args, kwargs))
            return sha(body, *args, **kwargs)

        with patch.object(os, 'walk', observe_walk), patch.object(os, 'lstat', observe_stat), \
                patch.object(io, 'open', observe_open), patch.object(hashlib, 'sha256', observe_hash):
            yield calls

    def same(self, root):
        for module in self.modules:
            with self.subTest(module=module.__name__, root=str(root)):
                old = self.original(module)
                with self.observations() as before:
                    expected = self.outcome(old, root)
                with self.observations() as after:
                    actual = self.outcome(module._files, root)
                self.assertEqual(actual, expected)
                self.assertEqual(after, before)

    def test_real_root_forms_preserve_every_ordered_observation_and_bytes(self):
        self.tree()
        for root in (self.root, str(self.root), str(self.root) + '//./', self.root / 'a' / '..',
                     Path(os.path.relpath(self.root))):
            self.same(root)
        cwd = Path.cwd()
        try:
            os.chdir(self.root)
            for root in (Path('.'), '.', './', Path('a/..')):
                self.same(root)
        finally:
            os.chdir(cwd)

    def test_custom_fspath_and_path_subclasses_keep_original_calls(self):
        self.tree()
        for module in self.modules:
            old = self.original(module)
            class Custom:
                def __init__(inner): inner.calls = 0
                def __fspath__(inner):
                    inner.calls += 1
                    return str(self.root)
            class CustomPath(type(Path())):
                calls = 0
                def __fspath__(inner):
                    type(inner).calls += 1
                    return super().__fspath__()
            for factory in (Custom, lambda: CustomPath(self.root)):
                original, current = factory(), factory()
                CustomPath.calls = 0
                with self.observations() as before:
                    expected = self.outcome(old, original)
                count = original.calls
                CustomPath.calls = 0
                with self.observations() as after:
                    actual = self.outcome(module._files, current)
                self.assertEqual(actual, expected)
                self.assertEqual(after, before)
                self.assertEqual(current.calls, count)

    def test_same_anchor_delimiters_and_other_anchors_keep_original_refusal(self):
        # Iterator-only spelling injuries; never scan uncontrolled root '/'.
        pairs = [(self.root, str(self.root) + '2'), ('/', '//outside'),
                 ('//', '/outside'), (self.root, '/unrelated')]
        for module in self.modules:
            old = self.original(module)
            for root, directory in pairs:
                with self.subTest(module=module.__name__, root=str(root), directory=directory):
                    def walk(*args, **kwargs): yield directory, [], ['leaf']
                    with patch.object(os, 'walk', walk), patch.object(os, 'lstat', wraps=os.lstat):
                        expected = self.outcome(old, root)
                        actual = self.outcome(module._files, root)
                    self.assertEqual(actual, expected)
                    self.assertEqual(actual[0], 'error')

    def test_missing_invalid_and_bytes_roots_keep_original_outcomes(self):
        self.tree()
        for root in (self.root / 'missing', None, os.fsencode(self.root)):
            self.same(root)

    def replacement(self, module, function):
        if self.root.exists(): shutil.rmtree(self.root)
        self.root.mkdir()
        target = self.root / 'member'
        target.write_bytes(b'old')
        replacement = self.base / 'replacement'
        replacement.write_bytes(b'actual-new-inode-and-bytes')
        old_inode = target.stat().st_ino
        changed = []
        def mutate(path):
            if os.fspath(path) == str(target) and not changed:
                os.replace(replacement, target)
                changed.append(True)
        with self.observations(mutate) as calls:
            result = self.outcome(function, self.root)
        self.assertEqual(changed, [True])
        self.assertNotEqual(target.stat().st_ino, old_inode)
        self.assertTrue(any(c[0] == 'read' and c[2] == b'actual-new-inode-and-bytes' for c in calls))
        return result, calls

    def test_real_entry_replacement_before_lstat_reads_new_inode_full_bytes(self):
        for module in self.modules:
            expected = self.replacement(module, self.original(module))
            actual = self.replacement(module, module._files)
            self.assertEqual(actual, expected)

    def directory_replacement(self, module, function, after_member_stat):
        if self.root.exists(): shutil.rmtree(self.root)
        self.root.mkdir()
        target = self.root / 'branch'
        target.mkdir()
        (target / 'secret').write_bytes(b'never-follow-replaced-directory')
        destination = self.base / 'moved'
        if destination.exists(): shutil.rmtree(destination)
        delegated_lstat = None
        changed = []
        def replace(path, *args, **kwargs):
            if os.fspath(path) == str(target) and not changed:
                if after_member_stat:
                    original = delegated_lstat(path, *args, **kwargs)
                target.rename(destination)
                target.symlink_to(destination, target_is_directory=True)
                changed.append(True)
                if after_member_stat: return original
            return delegated_lstat(path, *args, **kwargs)
        with self.observations() as calls:
            delegated_lstat = os.lstat
            with patch.object(os, 'lstat', replace):
                value = self.outcome(function, self.root)
        self.assertEqual(changed, [True])
        if after_member_stat:
            self.assertGreaterEqual(sum(v[0] == 'lstat' and v[1] == str(target) for v in calls), 2)
        self.assertFalse(any(v[0] == 'read' and v[2] == b'never-follow-replaced-directory' for v in calls))
        return value, calls

    def test_directory_replacement_before_member_stat_keeps_link_refusal(self):
        for module in self.modules:
            expected = self.directory_replacement(module, self.original(module), False)
            actual = self.directory_replacement(module, module._files, False)
            self.assertEqual(actual, expected)
            self.assertEqual(actual[0][0], 'error')

    def test_directory_replacement_after_member_stat_keeps_fresh_descent_check(self):
        for module in self.modules:
            expected = self.directory_replacement(module, self.original(module), True)
            actual = self.directory_replacement(module, module._files, True)
            self.assertEqual(actual, expected)
            self.assertEqual(actual[0][0], 'value')

    def test_each_scan_observes_actual_add_remove_mode_and_content_changes(self):
        self.tree()
        self.same(self.root)
        (self.root / 'a/file').write_bytes(b'fresh-content')
        (self.root / 'a/file').chmod(0o600)
        (self.root / '日本語/one').unlink()
        (self.root / 'new-entry').write_bytes(b'new')
        self.same(self.root)
        files, directories = derived_package._files(self.root)
        self.assertEqual(files['a/file'], (0o600, b'fresh-content'))
        self.assertNotIn('日本語/one', files)
        self.assertIn('new-entry', files)

    def test_exact_source_inverse_preserves_all_other_statements(self):
        for module in self.modules:
            entry = FROZEN_ORIGINALS[module.__name__]
            raw = Path(module.__file__).read_text()
            profile_restored = restore_current_derived_profile(self, raw) if module is derived_package else raw
            # Compose the later entry-path factor's exact inverse before the
            # original relative-prefix inverse; the historical file stays exact.
            self.assertEqual(raw.count(ENTRY_INIT), 1)
            self.assertEqual(raw.count(ENTRY_NEW), 1)
            entry_restored = profile_restored.replace(ENTRY_INIT, '').replace(ENTRY_NEW, ENTRY_OLD)
            restored = entry_restored.replace(INIT, '').replace(NEW_BLOCK, OLD_BLOCK)
            self.assertEqual(hashlib.sha256(restored.encode()).hexdigest(), entry['file_sha256'])
            self.assertEqual(raw.count(INIT), 1)
            self.assertEqual(raw.count(NEW_BLOCK), 1)
            if module is derived_package:
                guard="if record['custom']['prompts']:"
                current=next(node for node in ast.parse(raw).body
                             if isinstance(node,ast.FunctionDef) and node.name=='_current_selected_plan')
                current=ast.get_source_segment(raw,current)
                self.assertEqual(raw.count(current),1);self.assertEqual(current.count(guard),1)
                changed_guard=raw.replace(current,current.replace(guard,'if False:'))
                for injury in (changed_guard,raw+'\nUNRELATED_SOURCE_STATEMENT = None\n'):
                    with self.assertRaises(AssertionError):
                        changed=restore_current_derived_profile(self,injury)
                        changed=changed.replace(ENTRY_INIT,'').replace(ENTRY_NEW,ENTRY_OLD)
                        changed=changed.replace(INIT,'').replace(NEW_BLOCK,OLD_BLOCK)
                        self.assertEqual(hashlib.sha256(changed.encode()).hexdigest(),entry['file_sha256'])


INIT = '    # Pure path spelling only; every original filesystem observation remains.\n    normalized_path = Path(root) if os.sep == "/" and type(root) in (str, type(Path())) else None\n    normalized_root = os.fspath(normalized_path) if normalized_path is not None else None\n    root_prefix = (normalized_root if normalized_root.endswith("/") else normalized_root + "/") if normalized_root is not None else None\n'
OLD_BLOCK = '        directory_path = Path(directory)\n        relative_directory = directory_path.relative_to(root).as_posix()\n        prefix = "" if relative_directory == "." else relative_directory + "/"\n        native_directory = os.fspath(directory_path)\n'
NEW_BLOCK = '        directory_path = Path(directory)\n        native_directory = os.fspath(directory_path)\n        if normalized_root is not None and native_directory == normalized_root:\n            prefix = ""\n        elif (root_prefix is not None and directory_path.anchor == normalized_path.anchor\n              and native_directory.startswith(root_prefix)):\n            prefix = native_directory[len(root_prefix):] + "/"\n        else:\n            relative_directory = directory_path.relative_to(root).as_posix()\n            prefix = "" if relative_directory == "." else relative_directory + "/"\n'
ENTRY_INIT = '        entry_prefix = ("" if native_directory == "." else native_directory +\n                        ("" if native_directory.endswith(os.sep) else os.sep))\n'
ENTRY_NEW = '            path = entry_prefix + name\n'
ENTRY_OLD = '            path = name if native_directory == "." else os.path.join(native_directory, name)\n'

