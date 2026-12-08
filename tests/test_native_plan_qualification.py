"""Exact projection/source refusal controls; no provider or runtime execution."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from scripts import native_plan_qualification as qualification


class SourceProjection(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='cf480-source-')
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        self.source = self.base / 'source'
        self.source.mkdir()
        self.spec = json.loads((qualification.ROOT / (qualification.FIXTURE + 'manifest.json')).read_bytes())
        self.patch = (qualification.ROOT / (qualification.FIXTURE + 'compatibility.patch')).read_bytes()
        for path in self.spec['files']:
            target = self.source / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(qualification.git(qualification.ROOT, 'show', self.spec['consumer_base'] + ':' + path))
            mode = qualification.entries(qualification.ROOT, self.spec['consumer_base'])[path]['mode']
            target.chmod(0o755 if mode == '100755' else 0o644)
        (self.source / 'unchanged').write_bytes(b'preserve all nonprojected bytes\n')

    def test_exact_projection_preserves_unrelated_source_and_all_target_hashes(self):
        before, after = qualification.project(self.source, self.patch, self.spec)
        self.assertNotEqual(before, after)
        self.assertEqual(before['unchanged'], after['unchanged'])
        for path, expected in self.spec['files'].items():
            self.assertEqual(before[path]['sha256'], expected['before_sha256'])
            self.assertEqual(after[path]['sha256'], expected['after_sha256'])
        self.assertNotIn('tests/test_installed_main_engine.py', self.spec['files'])
        self.assertNotIn('cf_workflows/workflows/dk-pr-fix/workflows/main.yml', self.spec['files'])

    def test_tampered_patch_or_input_refuses_before_any_projection(self):
        before = qualification.inventory(self.source)
        with self.assertRaisesRegex(qualification.QualificationError, 'patch differs'):
            qualification.project(self.source, self.patch + b'\n', self.spec)
        self.assertEqual(qualification.inventory(self.source), before)
        path = next(iter(self.spec['files']))
        (self.source / path).write_bytes((self.source / path).read_bytes() + b'\n')
        changed = qualification.inventory(self.source)
        with self.assertRaisesRegex(qualification.QualificationError, 'input differs'):
            qualification.project(self.source, self.patch, self.spec)
        self.assertEqual(qualification.inventory(self.source), changed)
        manifest = self.source / (qualification.FIXTURE + 'manifest.json')
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(json.dumps(self.spec).encode())
        from unittest.mock import patch
        with patch.object(qualification, 'git', return_value=('a' * 40 + '\n').encode()):
            with self.assertRaisesRegex(qualification.QualificationError, 'manifest differs'):
                qualification.run(self.source, self.base, self.base / 'rejected', 'prepare')
        self.assertFalse((self.base / 'rejected').exists())

    def test_foreign_output_hash_and_added_patch_effect_refuse(self):
        spec = copy.deepcopy(self.spec)
        spec['files'][next(iter(spec['files']))]['after_sha256'] = '0' * 64
        with self.assertRaisesRegex(qualification.QualificationError, 'output differs'):
            qualification.project(self.source, self.patch, spec)
        for path in self.spec['files']:
            (self.source / path).write_bytes(qualification.git(
                qualification.ROOT, 'show', self.spec['consumer_base'] + ':' + path))
        extended = self.patch + (b'diff --git a/unexpected b/unexpected\n'
            b'new file mode 100644\n--- /dev/null\n+++ b/unexpected\n@@ -0,0 +1 @@\n+extra\n')
        spec = {**self.spec, 'patch_sha256': qualification.digest(extended)}
        with self.assertRaisesRegex(qualification.QualificationError, 'unexpected paths'):
            qualification.project(self.source, extended, spec)

    def test_source_symlink_is_never_followed(self):
        outside = self.base / 'outside'
        outside.write_bytes(b'outside')
        (self.source / 'link').symlink_to(outside)
        with self.assertRaisesRegex(qualification.QualificationError, 'symlink refused'):
            qualification.project(self.source, self.patch, self.spec)
        self.assertEqual(outside.read_bytes(), b'outside')


class ConsumerIdentity(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='cf480-git-')
        self.addCleanup(self.directory.cleanup)
        self.repo = Path(self.directory.name)
        self.command('init', '-q')
        self.command('config', 'user.name', 'Fixture')
        self.command('config', 'user.email', 'fixture@example.invalid')
        (self.repo / 'product').write_text('original\n')
        self.commit('base')
        self.base = self.command('rev-parse', 'HEAD').strip()
        self.tree = self.command('rev-parse', 'HEAD^{tree}').strip()
        (self.repo / 'runner').write_text('qualification tooling\n')
        self.commit('tooling')
        self.head = self.command('rev-parse', 'HEAD').strip()
        self.spec = {'consumer_base': self.base, 'consumer_base_tree': self.tree, 'added_paths': ['runner']}

    def command(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], text=True)

    def commit(self, message):
        self.command('add', '.')
        self.command('-c', 'commit.gpgsign=false', 'commit', '-qm', message)

    def test_exact_committed_tooling_additions_accept_and_dirty_or_changed_product_refuse(self):
        qualification.validate_consumer(self.repo, self.head, self.spec)
        (self.repo / 'product').write_text('changed\n')
        with self.assertRaisesRegex(qualification.QualificationError, 'must be clean'):
            qualification.validate_consumer(self.repo, self.head, self.spec)
        self.commit('product drift')
        with self.assertRaisesRegex(qualification.QualificationError, 'source differs'):
            qualification.validate_consumer(self.repo, self.command('rev-parse', 'HEAD').strip(), self.spec)

    def test_foreign_commit_tree_or_undeclared_addition_refuse(self):
        with self.assertRaisesRegex(qualification.QualificationError, 'HEAD differs'):
            qualification.validate_consumer(self.repo, self.base, self.spec)
        spec = {**self.spec, 'consumer_base_tree': '0' * 40}
        with self.assertRaisesRegex(qualification.QualificationError, 'base tree differs'):
            qualification.validate_consumer(self.repo, self.head, spec)
        (self.repo / 'unexpected').write_text('extra\n')
        self.commit('extra')
        with self.assertRaisesRegex(qualification.QualificationError, 'unexpected consumer additions'):
            qualification.validate_consumer(self.repo, self.command('rev-parse', 'HEAD').strip(), self.spec)
        self.command('checkout', '--orphan', 'foreign')
        self.commit('foreign root')
        with self.assertRaisesRegex(qualification.QualificationError, 'foreign consumer base'):
            qualification.validate_consumer(self.repo, self.command('rev-parse', 'HEAD').strip(), self.spec)

    def test_clean_worktree_modes_and_archive_are_bound(self):
        output = self.repo.parent / (self.repo.name + '-archive')
        self.addCleanup(shutil.rmtree, output, True)
        result = qualification.archive(self.repo, self.head, output)
        self.assertEqual(result, qualification.inventory(output))
        self.assertEqual(result['product']['sha256'], hashlib.sha256(b'original\n').hexdigest())
        # Engine input uses a selected Git archive, never another checkout HEAD
        # or its dirty bytes. Preserve the exact earlier commit under both changes.
        (self.repo / 'product').write_text('another HEAD\n')
        self.commit('different current head')
        (self.repo / 'product').write_text('uncommitted work\n')
        repeated = self.repo.parent / (self.repo.name + '-selected-archive')
        self.addCleanup(shutil.rmtree, repeated, True)
        self.assertEqual(qualification.archive(self.repo, self.head, repeated), result)
        engine = self.repo.parent / (self.repo.name + '-engine')
        with self.assertRaisesRegex(qualification.QualificationError, 'outside engine checkout'):
            qualification.evidence_destination(self.repo, engine, engine / 'evidence')
        with self.assertRaisesRegex(qualification.QualificationError, 'outside consumer checkout'):
            qualification.evidence_destination(self.repo, engine, self.repo / 'evidence')


class EngineIdentity(unittest.TestCase):
    def test_wrong_engine_tree_fingerprint_and_version_are_rejected(self):
        expected = {'commit': 'a' * 40, 'tree': 'b' * 40, 'source_fingerprint': 'c' * 64, 'version': '0.2.20'}
        from unittest.mock import patch
        with patch.object(qualification, 'git', return_value=b'wrong\n'):
            with self.assertRaisesRegex(qualification.QualificationError, 'engine tree differs'):
                qualification.validate_engine(Path('/unused'), expected)
        with patch.object(qualification, 'entries', return_value={}), \
                patch.object(qualification, 'git', return_value=(expected['tree'] + '\n').encode()):
            with self.assertRaisesRegex(qualification.QualificationError, 'fingerprint differs'):
                qualification.validate_engine(Path('/unused'), expected)
        expected['source_fingerprint'] = hashlib.sha256().hexdigest()
        with patch.object(qualification, 'entries', return_value={}), \
                patch.object(qualification, 'git', side_effect=[(expected['tree'] + '\n').encode(),
                    b'const Version = "foreign"\n']):
            with self.assertRaisesRegex(qualification.QualificationError, 'version differs'):
                qualification.validate_engine(Path('/unused'), expected)
