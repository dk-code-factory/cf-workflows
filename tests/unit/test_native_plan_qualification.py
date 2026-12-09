"""Exact projection/source refusal controls; no provider or runtime execution."""
import copy
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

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

    def test_scratch_setup_and_cleanup_failures_retain_diagnostic_without_passing(self):
        # Admission/archive identity has separate controls. Reuse deterministic
        # source bytes here to exercise the actual projection and scratch lifecycle.
        for path in self.spec['added_paths']:
            target = self.source / path
            target.parent.mkdir(parents=True, exist_ok=True)
            # The qualification fixture keeps its original, pinned layout.
            source = Path(__file__) if path == 'tests/test_native_plan_qualification.py' else qualification.ROOT / path
            shutil.copyfile(source, target)
        consumer = self.base / 'consumer'
        shutil.copytree(self.source, consumer)
        for args in (('init', '-q'), ('add', '.'), ('-c', 'user.name=Fixture',
                '-c', 'user.email=fixture@localhost', '-c', 'commit.gpgSign=false',
                'commit', '-qm', 'Original qualification layout')):
            qualification.git(consumer, *args)
        original_run = subprocess.run
        original_temporary = tempfile.TemporaryDirectory
        summary = {'toolchain_commit': self.spec['engine']['commit'],
            'engine_version': self.spec['engine']['version'], 'installed_main_tests': 2,
            'installed_main_report_tests': 1, 'package_digest': 'package', 'source_digest': 'source'}
        gate_calls = []
        def execute(command, **kwargs):
            if command[:3] != [sys.executable, '-B', 'scripts/check_package_build.py']:
                return original_run(command, **kwargs)
            gate_calls.append(command)
            kwargs['stdout'].write(json.dumps(summary).encode())
            return subprocess.CompletedProcess(command, 0)
        def archived(repo, commit, destination):
            shutil.copytree(self.source, destination)
        def audit(root, engine):
            if mode == 'audit':
                raise qualification.QualificationError('sentinel root audit failure')
            return {}
        with patch.object(qualification, 'validate_consumer'), \
                patch.object(qualification, 'validate_engine'), \
                patch.object(qualification, 'archive', side_effect=archived), \
                patch.object(qualification, 'audit_roots', side_effect=audit), \
                patch.object(qualification.subprocess, 'run', side_effect=execute):
            prepared = qualification.run(consumer, self.base / 'engine',
                self.base / 'prepare', 'prepare', self.base / 'missing')
            self.assertEqual(prepared['status'], 'prepared')
            self.assertNotIn('elapsed_seconds', prepared)
            for mode in ('missing', 'file', 'audit', 'cleanup'):
                with self.subTest(mode=mode):
                    output, parent = self.base / mode, self.base / (mode + '-scratch')
                    if mode == 'file':
                        parent.write_text('not a directory')
                    if mode in ('audit', 'cleanup'):
                        parent.mkdir()
                    previous_calls = len(gate_calls)
                    @contextmanager
                    def cleanup_error(*args, **kwargs):
                        with original_temporary(*args, **kwargs) as scratch:
                            yield scratch
                        saved = json.loads((output / 'report.json').read_bytes())
                        self.assertNotEqual(saved['status'], 'passed')
                        raise OSError('sentinel scratch cleanup failure')
                    factory = cleanup_error if mode == 'cleanup' else original_temporary
                    with patch.object(qualification.tempfile, 'TemporaryDirectory', side_effect=factory):
                        expected_error = qualification.QualificationError if mode == 'audit' else OSError
                        with self.assertRaises(expected_error) as caught:
                            qualification.run(consumer, self.base / 'engine', output, 'package', parent)
                    saved = json.loads((output / 'report.json').read_bytes())
                    self.assertEqual(saved['status'], 'failed')
                    self.assertGreaterEqual(saved['elapsed_seconds'], 0)
                    self.assertEqual(saved['error'], {'type': type(caught.exception).__name__,
                        'message': str(caught.exception)})
                    self.assertEqual(len(gate_calls) - previous_calls, int(mode in ('audit', 'cleanup')))
                    if mode in ('audit', 'cleanup'):
                        self.assertEqual(saved['returncode'], 0)
                        self.assertFalse(Path(saved['scratch']).exists())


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
        (self.repo / 'runner').chmod(0o755)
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
        self.assertEqual(result['runner']['mode'], '100755')
        original_git = qualification.git
        damaged = io.BytesIO()
        raw = original_git(self.repo, 'archive', '--format=tar', self.head)
        with tarfile.open(fileobj=io.BytesIO(raw)) as original, \
                tarfile.open(fileobj=damaged, mode='w') as modified:
            for member in original:
                contents = original.extractfile(member) if member.isfile() else None
                if member.name == 'runner':
                    member.mode = 0o644
                modified.addfile(member, contents)
        def corrupt_archive(repo, *args):
            return damaged.getvalue() if args[0] == 'archive' else original_git(repo, *args)
        refused = self.repo.parent / (self.repo.name + '-bad-mode')
        self.addCleanup(shutil.rmtree, refused, True)
        with patch.object(qualification, 'git', side_effect=corrupt_archive):
            with self.assertRaisesRegex(qualification.QualificationError, 'archive bytes or modes differ'):
                qualification.archive(self.repo, self.head, refused)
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


class RepeatRecording(unittest.TestCase):
    def test_real_package_module_forwards_results_and_preserves_gate_and_assertion_failures(self):
        # Load the same real module and selected test as REPEAT, replacing only
        # the expensive gate/test bodies with deterministic contract sentinels.
        driver = '''import json, os
from pathlib import Path
from tests import test_package
summary = {'sentinel': ['unchanged', 7]}
engine = Path('/sentinel-engine')
mode = os.environ['CF_REPEAT_TEST_MODE']
def original(*args, **kwargs):
    assert args == (engine,) and kwargs == {'marker': 'forwarded'}
    Path(os.environ['CF_REPEAT_TEST_CALL']).write_text('called')
    if mode == 'gate-failure':
        raise RuntimeError('sentinel gate failure')
    return summary
test_package.build_check.main = original
def selected(self):
    self.assertIs(test_package.build_check.main(engine, marker='forwarded'), summary)
    if mode == 'assertion-failure':
        self.fail('sentinel assertion failure')
test_package.PackageBuild.test_pinned_unreleased_toolchain_builds_identical_packages = selected
exec(REPEAT)
'''
        with tempfile.TemporaryDirectory(prefix='cf480-repeat-') as directory:
            root = Path(directory)
            for mode in ('success', 'gate-failure', 'assertion-failure'):
                with self.subTest(mode=mode):
                    output, called = root / (mode + '.json'), root / (mode + '.called')
                    environment = {**os.environ, 'CF_AGENT_WORKFLOW': '/sentinel-engine',
                        'CF_REPEAT_TEST_MODE': mode, 'CF_REPEAT_TEST_CALL': str(called),
                        'CF_QUALIFICATION_SUMMARY': str(output)}
                    command = 'REPEAT = ' + repr(qualification.REPEAT) + '\n' + driver
                    result = subprocess.run([sys.executable, '-B', '-c', command],
                        cwd=qualification.ROOT, env=environment, capture_output=True, timeout=15)
                    self.assertTrue(called.exists(), result.stderr.decode())
                    self.assertEqual(result.returncode, int(mode != 'success'), result.stderr.decode())
                    if mode == 'gate-failure':
                        self.assertFalse(output.exists())
                        self.assertIn(b'sentinel gate failure', result.stderr)
                    else:
                        self.assertEqual(json.loads(output.read_bytes()), {'sentinel': ['unchanged', 7]})
                    if mode == 'assertion-failure':
                        self.assertIn(b'sentinel assertion failure', result.stderr)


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
