"""Private omitted archive parents, with exact declared member modes and bytes."""
import hashlib
from contextlib import nullcontext
import os
import stat
import tarfile
import unittest
from unittest.mock import patch

from tests import test_recovery_runtime as fixture

recovery = fixture.recovery


def assert_archive_contents(case, bundle, state):
    """Check every explicit non-database entry independently of the restore code."""
    count = 0
    with tarfile.open(bundle, 'r:gz') as archive:
        for member in archive:
            if member.name in recovery.BUNDLE_ROOT:
                continue
            target = state / member.name
            mode = target.lstat().st_mode
            if member.issym():
                case.assertTrue(stat.S_ISLNK(mode), member.name)
                case.assertEqual(os.readlink(target), member.linkname, member.name)
            else:
                case.assertEqual(stat.S_IMODE(mode), member.mode & 0o777, member.name)
                if member.isdir():
                    case.assertTrue(stat.S_ISDIR(mode), member.name)
                else:
                    case.assertTrue(stat.S_ISREG(mode), member.name)
                    with archive.extractfile(member) as stream:
                        expected = hashlib.sha256(stream.read()).hexdigest()
                    case.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), expected, member.name)
            count += 1
    return count


class ImplicitParents(fixture.CliEngineFixture, unittest.TestCase):
    def setUp(self):
        fixture.git_fixture.isolate(self)
        self.engine = self.engine_setup()
        self.state = self.engine.state
        self.addCleanup(lambda: fixture.remove_tree(self.state) if self.state.exists() else None)
        self.database = self.engine_base / 'database'
        self.database.write_bytes(b'original fixture database')

    def omitted_bundle(self, *, extra=()):
        original = fixture.engine_bundle(self.engine_base / 'original', [
            {'helpers/action.py': b'original helper\n', 'bin/run.sh': b'#!/bin/sh\n'}],
            versioned=True, extra=extra)
        bundle = self.engine_base / 'omitted origin parent'
        with tarfile.open(original, 'r:gz') as source, tarfile.open(bundle, 'w:gz') as target:
            for member in source:
                if member.name == 'assets/' + fixture.ORIGIN:
                    continue
                with source.extractfile(member) if member.isfile() else nullcontext() as stream:
                    target.addfile(member, stream if member.isfile() else None)
        return bundle

    def test_omitted_parents_are_private_under_both_umasks_and_all_explicit_entries_match(self):
        bundle = self.omitted_bundle(extra=[('providers/private', None)])
        for mask in (0o022, 0o002):
            with self.subTest(umask=oct(mask)):
                before = os.umask(mask)
                try:
                    result = self.engine.restore(self.database, bundle)
                finally:
                    os.umask(before)
                self.assertEqual(result['assets'], sorted(recovery.bundle_assets(bundle)))
                self.assertEqual(stat.S_IMODE((self.state / 'assets' / fixture.ORIGIN).stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE((self.state / 'invocations' / ('b' * 32)).stat().st_mode), 0o700)
                self.assertGreater(assert_archive_contents(self, bundle, self.state), 10)
                fixture.remove_tree(self.state)
                self.state.mkdir(mode=0o700)
        self.assertEqual(self.calls(), ['restore', 'restore'])

    def test_existing_implicit_parent_links_or_files_refuse_before_extraction(self):
        bundle = self.omitted_bundle()
        (self.state / 'assets').mkdir()
        outside = self.engine_base / 'outside'
        outside.mkdir()
        (outside / 'keep').write_bytes(b'untouched')
        parent = self.state / 'assets' / fixture.ORIGIN
        for kind in ('outside link', 'inside link', 'file'):
            with self.subTest(kind=kind):
                if kind == 'file':
                    parent.write_bytes(b'foreign')
                else:
                    parent.symlink_to(outside if kind == 'outside link' else self.state / 'assets',
                                      target_is_directory=True)
                original = fixture.tree_modes(self.state)
                with self.assertRaisesRegex(recovery.RecoveryError, 'parent is not a safe directory'):
                    self.engine.restore(self.database, bundle)
                self.assertEqual(fixture.tree_modes(self.state), original)
                self.assertEqual(list(outside.iterdir()), [outside / 'keep'])
                self.assertEqual((outside / 'keep').read_bytes(), b'untouched')
                parent.unlink()
        self.assertEqual(self.calls(), [])

    def test_archive_link_or_file_cannot_be_an_implicit_parent(self):
        for data in (('link', 'target'), b'foreign file'):
            with self.subTest(data=data):
                bundle = fixture.engine_bundle(self.engine_base / 'conflicting parent', extra=[
                    ('workspaces/alias', data), ('workspaces/alias/child', b'must not extract')])
                with self.assertRaisesRegex(recovery.RecoveryError, 'parent is not a directory'):
                    self.engine.restore(self.database, bundle)
                self.assertEqual(list(self.state.iterdir()), [])
        self.assertEqual(self.calls(), [])

    def test_state_directory_link_refuses_without_creating_outside_entries(self):
        bundle = self.omitted_bundle()
        outside = self.engine_base / 'outside state'
        outside.mkdir()
        self.state.rmdir()
        self.state.symlink_to(outside, target_is_directory=True)
        try:
            with self.assertRaisesRegex(recovery.RecoveryError, 'parent is not a safe directory'):
                self.engine.restore(self.database, bundle)
            self.assertEqual(list(outside.iterdir()), [])
            self.assertTrue(self.state.is_symlink())
            self.assertEqual(self.calls(), [])
        finally:
            self.state.unlink()
            self.state.mkdir(mode=0o700)

    def test_existing_explicit_entries_still_refuse_and_existing_parent_mode_stays(self):
        bundle = self.omitted_bundle()
        parent = self.state / 'assets' / fixture.ORIGIN
        parent.mkdir(parents=True, mode=0o750)
        self.engine.restore(self.database, bundle)
        self.assertEqual(stat.S_IMODE(parent.stat().st_mode), 0o750)
        before = fixture.tree_modes(self.state)
        with self.assertRaisesRegex(recovery.RecoveryError, 'restore never merges'):
            self.engine.restore(self.database, bundle)
        self.assertEqual(fixture.tree_modes(self.state), before)
        self.assertEqual(self.calls(), ['restore'])
        fixture.remove_tree(self.state)
        self.state.mkdir()

    def test_command_failure_removes_every_created_parent_and_preserves_unrelated_state(self):
        bundle = self.omitted_bundle(extra=[('workspaces/w/current', ('link', 'tree'))])
        (self.state / 'owner.lock').touch()
        (self.engine_base / 'fail').touch()
        with self.assertRaisesRegex(recovery.RecoveryError, 'fixture failure'):
            self.engine.restore(self.database, bundle)
        self.assertEqual([path.name for path in self.state.iterdir()], ['owner.lock'])
        self.assertEqual(self.calls(), ['restore'])

    def test_parent_creation_failure_cleans_up_without_calling_restore(self):
        bundle = self.omitted_bundle()
        original = recovery.os.mkdir
        created = []

        def fail_origin(path, mode=0o777, *, dir_fd=None):
            if dir_fd is not None and path == fixture.ORIGIN:
                raise OSError('injected parent creation failure')
            result = original(path, mode, dir_fd=dir_fd)
            if dir_fd is not None:
                created.append(path)
            return result

        with patch.object(recovery.os, 'mkdir', side_effect=fail_origin):
            with self.assertRaisesRegex(recovery.RecoveryError, 'parent is not a safe directory'):
                self.engine.restore(self.database, bundle)
        self.assertIn('assets', created)
        self.assertEqual(list(self.state.iterdir()), [])
        self.assertEqual(self.calls(), [])


if __name__ == '__main__':
    unittest.main()
