"""Inventory and pinned-byte cache rules use explicit source and Git read ports."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import check_baselines as checker


class HostManifestValidation(unittest.TestCase):
    def test_missing_or_extra_host_manifest_cannot_report_success(self):
        manifests = ['.claude-plugin/plugin.json', '.codex-plugin/plugin.json']
        inventory = {'baseline_commit': 'a' * 40,
                     'skills': [{'name': name} for name in sorted(checker.EXPECTED)]}
        for invalid in ([], manifests[:1], manifests[1:], manifests + manifests[:1]):
            sources = {'sources': [{'commit': 'a' * 40, 'host_manifests': invalid}, {}]}
            reads = []
            def read(path, *args, **kwargs):
                reads.append(path.name)
                if path.name == 'sources.json':
                    return json.dumps(sources)
                if path.name == 'inventory.json':
                    return json.dumps(inventory)
                raise AssertionError('unexpected source read: ' + str(path))
            with self.subTest(manifests=invalid), patch.object(Path, 'read_text', read), \
                    patch.object(checker, 'git', side_effect=AssertionError('unexpected Git call')):
                with self.assertRaisesRegex(ValueError, 'exact Claude and Codex'):
                    checker.check(Path('/unit/dk'), Path('/unit/engine'))
            self.assertEqual(reads, ['sources.json', 'inventory.json'])


class PinnedByteCache(unittest.TestCase):
    def test_pinned_blob_reuse_keeps_repository_commit_and_path_separate(self):
        engine, clone = Path('/unit/engine'), Path('/unit/clone')
        first, second = 'a' * 40, 'b' * 40
        observed = {(engine, first, 'guard.py'): b'first\n',
                    (engine, second, 'guard.py'): b'second\n',
                    (engine, second, 'other.py'): b'other\n',
                    (clone, first, 'guard.py'): b'clone\n'}
        def git(repo, command, spec):
            self.assertEqual(command, 'show')
            commit, path = spec.split(':', 1)
            return observed[(repo, commit, path)]
        with patch.object(checker, 'git', side_effect=git) as port:
            read = checker.blob_reader()
            self.assertEqual(read(engine, first, 'guard.py'), b'first\n')
            self.assertEqual(read(engine, first, 'guard.py'), b'first\n')
            port.assert_called_once_with(engine, 'show', first + ':guard.py')
            self.assertEqual(read(engine, second, 'guard.py'), b'second\n')
            self.assertEqual(read(engine, second, 'other.py'), b'other\n')
            self.assertEqual(read(clone, first, 'guard.py'), b'clone\n')
            self.assertEqual(port.call_count, 4)
            self.assertEqual(checker.blob_reader()(engine, first, 'guard.py'), b'first\n')
            self.assertEqual(port.call_count, 5)

    def test_failed_observations_are_retried_in_the_same_check(self):
        with patch.object(checker, 'git', side_effect=[OSError('unavailable'), b'recovered']) as port:
            read = checker.blob_reader()
            with self.assertRaises(OSError):
                read(Path('/unit/repo'), 'a' * 40, 'guard.py')
            self.assertEqual(read(Path('/unit/repo'), 'a' * 40, 'guard.py'), b'recovered')
            self.assertEqual(port.call_count, 2)
