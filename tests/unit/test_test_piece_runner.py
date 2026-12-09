"""Piece-runner integration checks for real source, processes, signals and reports."""
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import py_compile
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

SPEC = importlib.util.spec_from_file_location(
    'piece_runner', Path(__file__).resolve().parents[2] / 'scripts/run_test_pieces.py')
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def fixture_process_fields(path):
    """Independent fixture cleanup tolerates a process disappearing at read."""
    try:
        return path.read_text().rsplit(') ', 1)[1].split()
    except (FileNotFoundError, ProcessLookupError):
        return None


class CliFixture(unittest.TestCase):
    def test_pass(self):
        """A tiny real CLI target, not a product or engine scenario."""


class PieceRunner(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='piece-runner-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def fixture(self, source):
        (self.root / 'fixture.py').write_text(textwrap.dedent(source))

    def piece(self, selector, *, id='one', tier='unit', timeout=5, engine=False):
        return {'id': id, 'tier': tier, 'selectors': [selector],
                'timeout_seconds': timeout, 'requires_engine': engine}

    def run_piece(self, selector, **options):
        return runner.run_pieces([self.piece(selector, **options)], root=self.root)
    def test_completed_piece_storage_is_removed_before_the_next_worker(self):
        self.fixture('''
            from pathlib import Path
            import os, unittest
            class Case(unittest.TestCase):
                def test_ok(self):
                    Path(os.environ['TMPDIR'], 'private-fixture').write_bytes(b'x' * 65536)
                    print('retained output')
        ''')
        environment = runner._environment
        workdirs = []
        def observed(root, work, piece, engine, run_id):
            self.assertTrue(all(not path.exists() for path in workdirs))
            workdirs.append(work)
            return environment(root, work, piece, engine, run_id)
        pieces = [self.piece('fixture.Case', id=name) for name in ('first', 'second')]
        # Distinct modules keep the test IDs unique while exercising identical
        # storage, logging and cleanup behavior in sequential fresh workers.
        (self.root / 'other.py').write_bytes((self.root / 'fixture.py').read_bytes())
        pieces[1]['selectors'] = ['other.Case']
        with patch.object(runner, '_environment', side_effect=observed):
            result = runner.run_pieces(pieces, root=self.root)
        self.assertEqual(result['outcome'], 'passed')
        self.assertEqual(len(result['pieces']), 2)
        self.assertTrue(all(not path.exists() for path in workdirs))
        for piece in result['pieces']:
            self.assertIn('retained output', piece['stdout'])
            self.assertEqual(piece['tests'][0]['outcome'], 'passed')

    def git_fixture(self, path):
        path.mkdir(exist_ok=True)
        environment = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
        commands = [('init', '-q'), ('add', '.'), ('-c', 'commit.gpgSign=false',
                    '-c', 'user.name=Fixture', '-c', 'user.email=fixture@localhost',
                    'commit', '-q', '-m', 'Fixture')]
        for args in commands:
            subprocess.run(['git', '-C', str(path), *args], env=environment,
                           check=True, capture_output=True, timeout=5)
    def test_foreign_git_environment_cannot_redirect_checkout_or_children(self):
        self.fixture('''
            import os, subprocess, unittest
            class Case(unittest.TestCase):
                def test_ok(self):
                    self.assertNotIn('GIT_DIR', os.environ)
                    self.assertNotIn('GIT_WORK_TREE', os.environ)
                    root = subprocess.check_output(['git', 'rev-parse', '--show-toplevel'], text=True).strip()
                    self.assertEqual(root, os.getcwd())
        ''')
        self.git_fixture(self.root)
        with tempfile.TemporaryDirectory(prefix='piece-foreign-repo-') as temporary:
            foreign = Path(temporary)
            (foreign / 'foreign.txt').write_text('foreign')
            self.git_fixture(foreign)
            original = runner.source_identity(self.root)
            with patch.dict(os.environ, {'GIT_DIR': str(foreign / '.git'),
                                         'GIT_WORK_TREE': str(foreign),
                                         'GIT_INDEX_FILE': str(foreign / '.git/index'),
                                         'GIT_COMMON_DIR': str(foreign / '.git'),
                                         'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'core.worktree',
                                         'GIT_CONFIG_VALUE_0': str(foreign)}):
                self.assertEqual(original, runner.source_identity(self.root))
                self.assertEqual(self.run_piece('fixture.Case')['outcome'], 'passed')
                (self.root / 'real-runtime-data.txt').write_text('changed requested checkout')
                self.assertNotEqual(original, runner.source_identity(self.root))
            with self.assertRaisesRegex(ValueError, 'checkout root'):
                nested = self.root / 'nested'
                nested.mkdir()
                runner.source_identity(nested)
    def test_git_index_and_discovery_errors_cannot_become_fixture_contexts(self):
        self.fixture('import unittest\nclass Case(unittest.TestCase):\n def test_ok(self): pass\n')
        self.git_fixture(self.root)
        (self.root / '.git/index').write_bytes(b'corrupt private fixture index')
        with self.assertRaisesRegex(ValueError, 'checkout index'):
            runner.receipt_context([self.piece('fixture.Case')], root=self.root, run_id='corrupt-index')
        with patch.object(runner, '_environment') as launch:
            with self.assertRaisesRegex(ValueError, 'checkout index'):
                self.run_piece('fixture.Case')
            launch.assert_not_called()
        # An invalid Git marker is also an error, even if Git calls it non-Git.
        (self.root / '.git/HEAD').unlink()
        with self.assertRaisesRegex(ValueError, 'discover source checkout'):
            runner.source_identity(self.root)
    def test_private_startup_cache_rejects_ignored_stale_bytecode(self):
        self.fixture('''
            import unittest
            class Case(unittest.TestCase):
                def test_value(self): self.assertEqual(1, 1)
        ''')
        (self.root / '.gitignore').write_text('__pycache__/\n*.pyc\n')
        self.git_fixture(self.root)
        source = self.root / 'fixture.py'
        original = source.read_text()
        stamp = int(source.stat().st_mtime)
        os.utime(source, (stamp, stamp))
        cache = self.root / '__pycache__' / ('fixture.' + sys.implementation.cache_tag + '.pyc')
        cache.parent.mkdir()
        py_compile.compile(str(source), cfile=str(cache), doraise=True,
                           invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
        changed = original.replace('assertEqual(1, 1)', 'assertEqual(1, 2)')
        self.assertEqual(len(changed), len(original))
        source.write_text(changed)
        os.utime(source, (stamp, stamp))
        environment = {key: value for key, value in os.environ.items()
                       if key != 'PYTHONPYCACHEPREFIX'}
        stale = subprocess.run([sys.executable, '-B', '-m', 'unittest', 'fixture.Case'],
                               cwd=self.root, env=environment, capture_output=True, timeout=5)
        self.assertEqual(stale.returncode, 0, 'fixture must demonstrate the stale-cache false pass')
        with patch.dict(os.environ, {'PYTHONPYCACHEPREFIX': str(self.root / 'foreign-cache')}):
            report = self.run_piece('fixture.Case')
        self.assertEqual(report['pieces'][0]['tests'][0]['outcome'], 'failed', report)
        self.assertTrue(report['context_unchanged'])
        self.assertTrue(report['source_unchanged'])
        self.assertEqual(report['outcome'], 'failed')
        (self.root / 'driver.py').write_text(textwrap.dedent('''
            import json, os, pathlib, subprocess, sys, unittest
            class Nested(unittest.TestCase):
                def test_child_reads_current_source(self):
                    code = ('import json,os,pathlib;'
                            'path=pathlib.Path(json.__spec__.cached);'
                            'assert path.is_relative_to(os.environ["PYTHONPYCACHEPREFIX"]);'
                            'assert not path.exists() or path.stat().st_mode & 0o777 == 0o400')
                    subprocess.run([sys.executable, '-B', '-c', code], check=True, timeout=3)
                    child = subprocess.run([sys.executable, '-B', '-m', 'unittest', 'fixture.Case'],
                                           capture_output=True, timeout=3)
                    self.assertNotEqual(child.returncode, 0, 'nested child read stale first-party bytecode')
                    self.assertIn(b'AssertionError: 1 != 2', child.stderr)
        '''))
        nested = self.run_piece('driver.Nested')
        self.assertEqual(nested['outcome'], 'passed', nested)
        with patch.object(runner, '_seed_interpreter_cache'):
            source_only = self.run_piece('driver.Nested')
        self.assertEqual(source_only['outcome'], 'passed', source_only)

    def test_resolved_package_sources_and_cache_targets_are_excluded(self):
        with tempfile.TemporaryDirectory(prefix='piece-fake-stdlib-') as temporary:
            library = Path(temporary)
            for package in ('site-packages', 'dist-packages'):
                excluded = library / package
                excluded.mkdir()
                external_source = excluded / 'external.py'
                external_source.write_text('value = 1\n')
                external_cache = excluded / 'external.pyc'
                external_cache.write_bytes(b'excluded bytecode')
                source_link = library / (package + '_source.py')
                source_link.symlink_to(external_source)
                cache_directory = library / '__pycache__'
                cache_directory.mkdir(exist_ok=True)
                suffix = '.' + sys.implementation.cache_tag + '.pyc'
                (cache_directory / (source_link.stem + suffix)).write_bytes(b'excluded bytecode')
                cache_source = library / (package + '_cache.py')
                cache_source.write_text('value = 1\n')
                (cache_directory / (cache_source.stem + suffix)).symlink_to(external_cache)
            prefix = self.root / 'private-cache'
            candidates = tuple(package + ending for package in ('site-packages', 'dist-packages')
                               for ending in ('_source.py', '_cache.py'))
            with patch.object(runner, '_interpreter_cache_roots', return_value=(library,)), \
                    patch.object(runner, 'STDLIB_CACHE_SOURCES', candidates):
                runner._seed_interpreter_cache(self.root, prefix)
            self.assertEqual(list(prefix.rglob('*.pyc')), [])

    def test_stdlib_cache_copies_are_private_and_exclude_source_and_other_caches(self):
        def compiled(source):
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text('value = 1\n')
            cache = source.parent / '__pycache__' / (source.stem + '.' + sys.implementation.cache_tag + '.pyc')
            cache.parent.mkdir(exist_ok=True)
            py_compile.compile(str(source), cfile=str(cache), doraise=True,
                               invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
            return cache

        internal = self.root / 'internal.py'
        internal_cache = compiled(internal)
        with tempfile.TemporaryDirectory(prefix='piece-fake-stdlib-') as temporary:
            library = Path(temporary)
            external = library / 'external.py'
            external_cache = compiled(external)
            original = external_cache.read_bytes()
            # Mutable toolcache files are snapshotted, never shared by links.
            external_cache.chmod(0o600)
            linked = library / 'linked.py'
            linked.symlink_to(internal)
            linked_cache = linked.parent / '__pycache__' / ('linked.' + sys.implementation.cache_tag + '.pyc')
            py_compile.compile(str(linked), cfile=str(linked_cache), doraise=True)
            cache_link_source = library / 'cache_link.py'
            cache_link = compiled(cache_link_source)
            cache_link.unlink()
            cache_link.symlink_to(internal_cache)
            third_party = compiled(library / 'site-packages' / 'third_party.py')
            inherited = compiled(self.root / 'arbitrary-prefix' / 'untrusted.py')
            works = [self.root / 'a', self.root / 'b']
            for work in works:
                work.mkdir()
            with patch.object(runner, '_interpreter_cache_roots', return_value=(library,)), \
                    patch.object(runner, 'STDLIB_CACHE_SOURCES',
                                 ('external.py', 'linked.py', 'cache_link.py',
                                  'site-packages/third_party.py', 'arbitrary-prefix/untrusted.py')), \
                    patch.dict(os.environ, {'PYTHONPYCACHEPREFIX': str(inherited.parent)}):
                first = runner._environment(self.root, works[0], self.piece('fixture.Case'), None, 'copies')
                prefix = Path(first['PYTHONPYCACHEPREFIX'])
                target = prefix / external.parent.relative_to(external.anchor) / external_cache.name
                self.assertEqual(target.read_bytes(), original)
                self.assertFalse(target.is_symlink())
                self.assertNotEqual(target.stat().st_ino, external_cache.stat().st_ino)
                self.assertEqual(target.stat().st_mode & 0o777, 0o400)
                for source, cache in ((internal, internal_cache), (linked, linked_cache),
                                      (cache_link_source, cache_link),
                                      (library / 'site-packages' / 'third_party.py', third_party),
                                      (self.root / 'arbitrary-prefix' / 'untrusted.py', inherited)):
                    self.assertFalse((prefix / source.parent.relative_to(source.anchor) / cache.name).exists())
                target.chmod(0o600)
                target.write_bytes(b'private mutation')
                second = runner._environment(self.root, works[1], self.piece('fixture.Case'), None, 'copies')
                other = Path(second['PYTHONPYCACHEPREFIX']) / external.parent.relative_to(external.anchor) / external_cache.name
                self.assertEqual(other.read_bytes(), original)
                self.assertEqual(external_cache.read_bytes(), original)

    def test_outcomes_are_per_test_and_skip_subtest_or_lifecycle_errors_fail(self):
        self.fixture('''
            import unittest
            class Outcomes(unittest.TestCase):
                def test_pass(self): pass
                def test_fail(self): self.fail('expected fixture failure')
                @unittest.skip('fixture skip')
                def test_skip(self): pass
                def test_subtest(self):
                    with self.subTest(example=1): self.fail('subtest failure')
            class BrokenSetup(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise ValueError('class setup error')
                def test_never(self): pass
        ''')
        result = runner.run_pieces([
            self.piece('fixture.Outcomes'), self.piece('fixture.BrokenSetup', id='setup')],
            root=self.root, jobs=2)
        self.assertEqual(result['outcome'], 'failed')
        tests = {test['id'].split('.')[-1]: test for test in result['pieces'][0]['tests']}
        self.assertEqual({name: test['outcome'] for name, test in tests.items()}, {
            'test_pass': 'passed', 'test_fail': 'failed',
            'test_skip': 'skipped', 'test_subtest': 'failed'})
        self.assertTrue(all(test['duration_seconds'] >= 0 for test in tests.values()))
        self.assertEqual(tests['test_subtest']['subtests'][0]['outcome'], 'failed')
        self.assertIn('example=1', tests['test_subtest']['subtests'][0]['id'])
        self.assertEqual(result['pieces'][1]['tests'][0]['outcome'], 'not_run')
        self.assertIn('class setup error', result['pieces'][1]['errors'][0]['error'])
    def test_missing_empty_and_overlapping_selectors_cannot_pass(self):
        self.fixture('''
            import unittest
            class Case(unittest.TestCase):
                def test_ok(self): pass
        ''')
        self.assertEqual(self.run_piece('fixture.Case.test_absent')['outcome'], 'failed')
        self.assertEqual(self.run_piece('fixture')['outcome'], 'passed')
    def test_parallel_pieces_overlap_without_exceeding_jobs(self):
        self.fixture('''
            import pathlib, time, unittest
            class Concurrent(unittest.TestCase):
                def exchange(self, mine, other):
                    pathlib.Path(mine).write_text(str(time.monotonic()))
                    deadline = time.monotonic() + 2
                    while not pathlib.Path(other).exists():
                        self.assertLess(time.monotonic(), deadline, 'pieces were serialized')
                        time.sleep(.005)
                def test_a(self): self.exchange('a', 'b')
                def test_b(self): self.exchange('b', 'a')
                def test_c(self):
                    self.assertTrue(pathlib.Path('a').exists() and pathlib.Path('b').exists())
        ''')
        processes, maximum = [], []
        original = subprocess.Popen

        def launch(argv, **kwargs):
            process = original(argv, **kwargs)
            if '--worker' in argv:
                processes.append(process)
                maximum.append(sum(item.returncode is None and not runner._leader_exited(item)
                                   for item in processes))
            return process

        with patch.object(runner.subprocess, 'Popen', side_effect=launch):
            result = runner.run_pieces([
                self.piece('fixture.Concurrent.test_a', id='a'),
                self.piece('fixture.Concurrent.test_b', id='b'),
                self.piece('fixture.Concurrent.test_c', id='c')], root=self.root, jobs=2)
        self.assertEqual(result['outcome'], 'passed', result)
        self.assertEqual(max(maximum), 2)
        self.assertLess(abs(float((self.root / 'a').read_text()) -
                            float((self.root / 'b').read_text())), 1)
    def test_unit_process_discards_engine_optins_and_environment_changes(self):
        self.fixture('''
            import os, unittest
            class Environment(unittest.TestCase):
                def test_first(self):
                    self.assertNotIn('CF_AGENT_WORKFLOW', os.environ)
                    self.assertNotIn('CF_PLAN_ENGINE', os.environ)
                    self.assertNotIn('CF_CONFIG_ENGINE', os.environ)
                    self.assertNotIn('CF_WORKFLOWS_STATE', os.environ)
                    self.assertNotIn('CF_MAIN_ARTIFACTS', os.environ)
                    os.environ['ONLY_THIS_PIECE'] = 'yes'
                def test_second(self): self.assertNotIn('ONLY_THIS_PIECE', os.environ)
        ''')
        with patch.dict(os.environ, {'CF_AGENT_WORKFLOW': '/never/build',
                                     'CF_PLAN_ENGINE': '/never/launch',
                                     'CF_CONFIG_ENGINE': '/never/launch',
                                     'CF_WORKFLOWS_STATE': '/never/old-state',
                                     'CF_MAIN_ARTIFACTS': '/never/old-artifacts'}):
            result = runner.run_pieces([
                self.piece('fixture.Environment.test_first', id='first'),
                self.piece('fixture.Environment.test_second', id='second')],
                root=self.root, jobs=2)
        self.assertEqual(result['outcome'], 'passed', result)
        self.assertEqual(result['source'], runner.source_identity(self.root))
        self.assertTrue(result['source_unchanged'])
        self.assertEqual(result['python']['executable'], sys.executable)
        self.assertEqual(len(result['run_id']), 32)
        self.assertEqual(len(result['pieces'][0]['environment_sha256']), 64)
    def test_private_home_xdg_and_git_defaults_do_not_share_state(self):
        self.fixture('''
            import os, pathlib, subprocess, unittest
            class State(unittest.TestCase):
                def check_private(self):
                    for key in ('HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME',
                                'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_RUNTIME_DIR'):
                        path = pathlib.Path(os.environ[key]) / 'piece-state'
                        self.assertFalse(path.exists(), key)
                        path.write_text('private')
                    result = subprocess.run(['git', 'config', '--global', 'user.name'],
                                            capture_output=True, text=True, check=True)
                    self.assertEqual(result.stdout.strip(), 'Test Piece')
                    os.environ['GIT_AUTHOR_NAME'] = 'Fixture override'
                    repo = str(pathlib.Path(os.environ['HOME']) / 'repo')
                    subprocess.run(['git', 'init', '-q', repo], check=True)
                    result = subprocess.run(['git', '-C', repo, 'var', 'GIT_AUTHOR_IDENT'],
                                            capture_output=True, text=True, check=True)
                    self.assertTrue(result.stdout.startswith('Fixture override <'))
                def test_a(self): self.check_private()
                def test_b(self): self.check_private()
        ''')
        # Sequential execution makes a shared state directory fail deterministically.
        result = runner.run_pieces([self.piece('fixture.State.test_a', id='a'),
                                    self.piece('fixture.State.test_b', id='b')], root=self.root)
        self.assertEqual(result['outcome'], 'passed', result)
    def test_launch_failure_is_a_failed_piece_receipt(self):
        original = subprocess.Popen

        def launch(argv, **kwargs):
            if '--worker' in argv:
                raise OSError('fixture launch failed')
            return original(argv, **kwargs)

        with patch.object(runner.subprocess, 'Popen', side_effect=launch):
            result = self.run_piece('fixture.Case')
        self.assertEqual(result['outcome'], 'failed')
        self.assertEqual(result['pieces'][0]['reason'], 'launch_error')
        self.assertIn('fixture launch failed', result['pieces'][0]['errors'][0]['error'])
    def test_receipt_context_is_stable_and_binds_effective_configuration(self):
        self.fixture('''
            import unittest
            class Case(unittest.TestCase):
                def test_ok(self): pass
        ''')
        pieces = [self.piece('fixture.Case')]
        context = runner.receipt_context(pieces, root=self.root, run_id='reuse-context')
        reports = [runner.run_pieces(pieces, root=self.root, run_id='reuse-context') for _ in range(2)]
        for report in reports:
            self.assertTrue(report['context_unchanged'])
            self.assertEqual(context, {key: report[key] for key in context})
        self.assertNotEqual(reports[0]['pieces'][0]['environment_sha256'],
                            reports[1]['pieces'][0]['environment_sha256'])
    def test_configuration_change_during_run_invalidates_receipt(self):
        self.fixture('''
            import unittest
            class Case(unittest.TestCase):
                def test_ok(self): pass
        ''')
        original = runner._environment

        def environment(*args):
            result = original(*args)
            os.environ['PIECE_CONFIG_MUTATION'] = 'changed'
            return result

        with patch.dict(os.environ), patch.object(runner, '_environment', side_effect=environment):
            report = self.run_piece('fixture.Case')
        self.assertEqual(report['pieces'][0]['outcome'], 'passed')
        self.assertFalse(report['context_unchanged'])
        self.assertTrue(report['source_unchanged'])
        self.assertEqual(report['outcome'], 'failed')
    def test_timeout_kills_owned_descendants_and_preserves_completed_tests(self):
        self.fixture('''
            import json, os, pathlib, signal, subprocess, sys, time, unittest
            class Timeout(unittest.TestCase):
                def test_a_finished(self): pass
                def test_b_hangs(self):
                    code = ('import json,os,pathlib,signal,time;'
                        'signal.signal(signal.SIGTERM,signal.SIG_IGN);'
                        'birth=pathlib.Path("/proc/self/stat").read_text().rsplit(") ",1)[1].split()[19];'
                        'pathlib.Path("child.identity.tmp").write_text(json.dumps([os.getpid(),birth]));'
                        'os.replace("child.identity.tmp","child.identity");time.sleep(20)')
                    child = subprocess.Popen([sys.executable, '-B', '-c', code])
                    deadline = time.monotonic() + .5
                    while not pathlib.Path('child.identity').exists():
                        self.assertIsNone(child.poll(), 'child failed before readiness')
                        self.assertLess(time.monotonic(), deadline, 'child did not acknowledge SIG_IGN')
                        time.sleep(.005)
                    time.sleep(20)
                def test_c_never(self): pass
        ''')
        identity = self.root / 'child.identity'

        def cleanup_fixture_child():
            # Independent fallback: pin this exact process, never a reused PID.
            if not identity.exists():
                return
            pid, birth = json.loads(identity.read_text())
            try:
                descriptor = os.pidfd_open(pid)
            except ProcessLookupError:
                return
            try:
                proc = Path('/proc') / str(pid) / 'stat'
                fields = fixture_process_fields(proc)
                if fields is None or fields[19] != birth or fields[0] == 'Z':
                    return
                signal.pidfd_send_signal(descriptor, signal.SIGKILL)
                deadline = time.monotonic() + .5
                while True:
                    fields = fixture_process_fields(proc)
                    if fields is None or fields[19] != birth or fields[0] == 'Z':
                        break
                    self.assertLess(time.monotonic(), deadline, 'fixture child survived independent cleanup')
                    time.sleep(.01)
            finally:
                os.close(descriptor)

        self.addCleanup(cleanup_fixture_child)
        started = time.monotonic()
        result = self.run_piece('fixture.Timeout', timeout=1)
        self.assertLess(time.monotonic() - started, 3)
        piece = result['pieces'][0]
        self.assertEqual(piece['reason'], 'timed_out')
        self.assertEqual([test['outcome'] for test in piece['tests']], ['passed', 'timed_out', 'not_run'])
        self.assertGreater(piece['tests'][1]['duration_seconds'], .1)
        self.assertEqual(piece['tests'][2]['duration_seconds'], 0)
        pid, _ = json.loads(identity.read_text())
        proc = Path('/proc') / str(pid) / 'stat'
        fields = fixture_process_fields(proc)
        if fields is not None:
            self.assertEqual(fields[0], 'Z')

        # Exercise the normal-exit leak path too: the unreaped leader reserves
        # its group while the acknowledged TERM-resistant descendant is killed.
        identity.unlink()
        source = (self.root / 'fixture.py').read_text()
        self.assertIn('        time.sleep(20)\n', source)
        (self.root / 'fixture.py').write_text(source.replace('        time.sleep(20)\n', '        return\n'))
        original_signal = runner._signal_owned_group
        observed = []

        def signal_reserved_group(process, signum):
            self.assertIsNone(process.returncode)
            self.assertIsNotNone(os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT))
            observed.append(signum)
            return original_signal(process, signum)

        with patch.object(runner, '_signal_owned_group', side_effect=signal_reserved_group):
            leaked = self.run_piece('fixture.Timeout.test_b_hangs')
        self.assertEqual(leaked['pieces'][0]['reason'], 'process_leak')
        self.assertEqual(observed, [signal.SIGTERM, signal.SIGKILL])
        pid, _ = json.loads(identity.read_text())
        fields = fixture_process_fields(Path('/proc') / str(pid) / 'stat')
        if fields is not None:
            self.assertEqual(fields[0], 'Z')
    def test_scheduler_exception_cleans_all_owned_workers(self):
        self.fixture('''
            import pathlib, time, unittest
            class Case(unittest.TestCase):
                def test_a(self):
                    deadline = time.monotonic() + 1
                    while not pathlib.Path('ready').exists():
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(.005)
                def test_b(self):
                    pathlib.Path('ready').write_text('running')
                    time.sleep(20)
        ''')
        processes = []
        original = subprocess.Popen

        def launch(argv, **kwargs):
            process = original(argv, **kwargs)
            if '--worker' in argv:
                processes.append(process)
            return process

        def independent_cleanup():
            for process in processes:
                if process.returncode is None:
                    descriptor = os.pidfd_open(process.pid)
                    try:
                        signal.pidfd_send_signal(descriptor, signal.SIGKILL)
                        process.wait(timeout=1)
                    finally:
                        os.close(descriptor)

        self.addCleanup(independent_cleanup)
        with patch.object(runner.subprocess, 'Popen', side_effect=launch), \
                patch.object(runner, '_read_log', side_effect=OSError('fixture report-read failure')):
            with self.assertRaisesRegex(OSError, 'fixture report-read failure'):
                runner.run_pieces([self.piece('fixture.Case.test_a', id='a'),
                                   self.piece('fixture.Case.test_b', id='b')], root=self.root, jobs=2)
        self.assertEqual(len(processes), 2)
        self.assertTrue(all(process.returncode is not None for process in processes))

    def test_fork_during_proc_snapshot_cannot_escape_final_group_cleanup(self):
        original_iterdir = Path.iterdir
        original_descendants = runner._live_descendants
        original_stop = runner._stop
        for cleanup_enabled in (False, True):
            with self.subTest(final_group_cleanup=cleanup_enabled):
                root = self.root / str(cleanup_enabled)
                root.mkdir()
                child_code = ('import json,os,pathlib,signal,time;'
                    'signal.signal(signal.SIGTERM,signal.SIG_IGN);'
                    'birth=pathlib.Path("/proc/self/stat").read_text().rsplit(") ",1)[1].split()[19];'
                    'pathlib.Path("b.tmp").write_text(json.dumps([os.getpid(),birth]));'
                    'os.replace("b.tmp","b.identity");time.sleep(20)')
                parent_code = textwrap.dedent(f'''
                    import json,os,pathlib,signal,subprocess,sys,time
                    signal.signal(signal.SIGTERM,signal.SIG_IGN)
                    birth=pathlib.Path('/proc/self/stat').read_text().rsplit(') ',1)[1].split()[19]
                    pathlib.Path('a.identity').write_text(json.dumps([os.getpid(),birth]))
                    deadline=time.monotonic()+2
                    while not pathlib.Path('fork').exists():
                        if time.monotonic()>deadline: raise RuntimeError('fork stimulus missing')
                        time.sleep(.005)
                    subprocess.Popen([sys.executable,'-B','-c',{child_code!r}])
                    while not pathlib.Path('b.identity').exists():
                        if time.monotonic()>deadline: raise RuntimeError('child readiness missing')
                        time.sleep(.005)
                    os._exit(0)
                ''')
                (root / 'fixture.py').write_text(textwrap.dedent(f'''
                    import pathlib,subprocess,sys,time,unittest
                    class Case(unittest.TestCase):
                        def test_ok(self):
                            subprocess.Popen([sys.executable,'-B','-c',{parent_code!r}])
                            deadline=time.monotonic()+1
                            while not pathlib.Path('a.identity').exists():
                                self.assertLess(time.monotonic(),deadline)
                                time.sleep(.005)
                '''))

                def cleanup_identity(identity):
                    try:
                        pid, birth = json.loads(identity.read_text())
                        descriptor = os.pidfd_open(pid)
                    except (FileNotFoundError, ProcessLookupError):
                        return
                    try:
                        fields = fixture_process_fields(Path('/proc') / str(pid) / 'stat')
                        if fields is not None and fields[19] == birth and fields[0] != 'Z':
                            signal.pidfd_send_signal(descriptor, signal.SIGKILL)
                    finally:
                        os.close(descriptor)

                for name in ('a.identity', 'b.identity'):
                    self.addCleanup(cleanup_identity, root / name)
                observed = []

                def snapshot(path):
                    entries = list(original_iterdir(path))
                    if path == Path('/proc'):
                        # A is in this snapshot. B is born afterward, and A
                        # exits before its stat can be read from that snapshot.
                        self.assertFalse((root / 'b.identity').exists())
                        (root / 'fork').write_text('fork now')
                        deadline = time.monotonic() + 1
                        pid, _ = json.loads((root / 'a.identity').read_text())
                        while True:
                            fields = fixture_process_fields(Path('/proc') / str(pid) / 'stat')
                            if (root / 'b.identity').exists() and (fields is None or fields[0] == 'Z'):
                                break
                            self.assertLess(time.monotonic(), deadline, 'fork/exit handshake incomplete')
                            time.sleep(.005)
                    return iter(entries)

                def descendants(process):
                    result = original_descendants(process)
                    observed.append(result)
                    return result

                def stop(process):
                    if cleanup_enabled:
                        return original_stop(process)
                    # Negative control: the former snapshot-only release path.
                    return process.wait(timeout=1)

                with patch.object(Path, 'iterdir', snapshot), \
                        patch.object(runner, '_live_descendants', side_effect=descendants), \
                        patch.object(runner, '_stop', side_effect=stop):
                    result = runner.run_pieces([self.piece('fixture.Case')], root=root)
                self.assertEqual(observed, [False], 'the snapshot must actually miss B')
                self.assertEqual(result['outcome'], 'passed', result)
                pid, birth = json.loads((root / 'b.identity').read_text())
                proc = Path('/proc') / str(pid) / 'stat'
                deadline = time.monotonic() + .5
                fields = fixture_process_fields(proc)
                if cleanup_enabled:
                    while fields is not None and fields[19] == birth and fields[0] != 'Z':
                        self.assertLess(time.monotonic(), deadline, 'B survived final group cleanup')
                        time.sleep(.005)
                        fields = fixture_process_fields(proc)
                else:
                    self.assertIsNotNone(fields)
                    self.assertEqual(fields[19], birth)
                    self.assertNotEqual(fields[0], 'Z', 'negative control must leave B alive')
                    cleanup_identity(root / 'b.identity')
    def test_unexpected_worker_exit_and_source_change_fail(self):
        self.fixture('''
            import os, unittest
            class Exit(unittest.TestCase):
                def test_exit(self): os._exit(7)
        ''')
        result = self.run_piece('fixture.Exit')
        self.assertEqual(result['outcome'], 'failed')
        self.assertEqual(result['pieces'][0]['exit_code'], 7)
        self.assertEqual(result['pieces'][0]['tests'][0]['outcome'], 'process_error')
        self.assertGreater(result['pieces'][0]['tests'][0]['duration_seconds'], 0)
        self.fixture('''
            import pathlib, unittest
            class Change(unittest.TestCase):
                def test_change(self): pathlib.Path('changed.py').write_text('# changed')
        ''')
        result = self.run_piece('fixture.Change')
        self.assertFalse(result['source_unchanged'])
        self.assertEqual(result['outcome'], 'failed')
    def test_output_limit_and_cross_piece_duplicates_fail(self):
        self.fixture('''
            import unittest
            class Output(unittest.TestCase):
                def test_output(self): print('x' * 20000)
            class Interrupted(unittest.TestCase):
                def test_output(self):
                    import time
                    print('x' * 20000, flush=True)
                    time.sleep(20)
        ''')
        original_read = Path.read_bytes

        def bounded_log_read(path):
            self.assertNotIn(path.name, ('stdout', 'stderr'), 'log read must be bounded')
            return original_read(path)

        with patch.object(runner, 'MAX_LOG_BYTES', 8192), patch.object(Path, 'read_bytes', bounded_log_read):
            result = self.run_piece('fixture.Interrupted')
        self.assertEqual(result['outcome'], 'failed')
        self.assertEqual(result['pieces'][0]['reason'], 'output_limit')
        self.assertEqual(len(result['pieces'][0]['stdout']), 8192)
        self.assertGreater(result['pieces'][0]['tests'][0]['duration_seconds'], 0)
        self.assertEqual(result['pieces'][0]['tests'][0]['outcome'], 'output_limit')
        result = runner.run_pieces([self.piece('fixture.Output', id='a'),
                                    self.piece('fixture.Output.test_output', id='b')],
                                   root=self.root, jobs=2)
        self.assertEqual(result['outcome'], 'failed')
        self.assertEqual(result['duplicate_test_ids'], ['fixture.Output.test_output'])
    def test_component_engine_optins_are_explicit_and_binary_is_bound(self):
        self.fixture('''
            import os, unittest
            class Engine(unittest.TestCase):
                def test_engine(self):
                    self.assertNotIn('CF_AGENT_WORKFLOW', os.environ)
                    self.assertNotIn('CF_MAIN_ENGINE', os.environ)
                    self.assertNotIn('CF_MAIN_ARTIFACTS', os.environ)
                    self.assertEqual(os.environ['CF_PLAN_ENGINE'], os.environ['CF_CONFIG_ENGINE'])
        ''')
        engine = self.root / 'fake-engine'
        engine.write_text('#!/bin/sh\nexit 91\n')
        engine.chmod(0o700)
        with patch.dict(os.environ, {'CF_MAIN_ENGINE': 'never', 'CF_MAIN_ARTIFACTS': 'never'}):
            result = runner.run_pieces([self.piece('fixture.Engine', tier='component', engine=True)],
                                       root=self.root, engine=engine)
        self.assertEqual(result['outcome'], 'passed', result)
        self.assertEqual(result['engine']['sha256'], runner._digest(engine.read_bytes()))
        self.assertTrue(result['engine_unchanged'])

    def test_zero_status_teardown_exit_cannot_pass_an_incomplete_suite(self):
        self.fixture('''
            import unittest
            class Incomplete(unittest.TestCase):
                def test_ok(self): pass
                @classmethod
                def tearDownClass(cls): raise SystemExit(0)
        ''')
        report = self.run_piece('fixture.Incomplete')
        piece = report['pieces'][0]
        self.assertEqual(piece['exit_code'], 0)
        self.assertEqual(piece['tests'][0]['outcome'], 'passed')
        self.assertFalse(piece['suite_completed'])
        self.assertEqual(piece['reason'], 'suite_incomplete')
        self.assertEqual(report['outcome'], 'failed')
    def test_source_symlink_target_mutation_cannot_reuse_context(self):
        self.fixture('import unittest\nclass Case(unittest.TestCase):\n def test_ok(self): pass\n')
        pieces = [self.piece('fixture.Case')]
        runner.receipt_context(pieces, root=self.root, run_id='symlink-context')
        target = self.root / 'target.py'
        target.write_text((self.root / 'fixture.py').read_text())
        (self.root / 'fixture.py').unlink()
        (self.root / 'fixture.py').symlink_to(target)
        for source in ('# first target', '# mutated target'):
            target.write_text(source)
            with self.assertRaisesRegex(ValueError, 'source symlinks'):
                runner.receipt_context(pieces, root=self.root, run_id='symlink-context')
        with patch.object(runner, '_environment') as launch:
            with self.assertRaisesRegex(ValueError, 'source symlinks'):
                runner.run_pieces(pieces, root=self.root)
            launch.assert_not_called()
    def test_tracked_source_under_ignored_symlink_ancestor_is_rejected(self):
        package = self.root / 'pkg'
        package.mkdir()
        (package / 'module.py').write_text('value = 1\n')
        self.git_fixture(self.root)
        original = runner.source_identity(self.root)
        with tempfile.TemporaryDirectory(prefix='piece-linked-source-') as temporary:
            target = Path(temporary)
            (target / 'module.py').write_bytes((package / 'module.py').read_bytes())
            (package / 'module.py').unlink()
            package.rmdir()
            (self.root / '.git/info/exclude').write_text('/pkg\n')
            package.symlink_to(target, target_is_directory=True)
            self.assertEqual((package / 'module.py').read_text(), 'value = 1\n')
            with self.assertRaisesRegex(ValueError, 'source symlinks'):
                runner.source_identity(self.root)
            self.assertIsNotNone(original['commit'])
    def test_cli_inside_checkout_report_rejects_before_execution(self):
        plan = self.root / 'plan.json'
        plan.write_text(json.dumps({'schema_version': 1, 'pieces': [self.piece('fixture.Case')]}))
        report = self.root / 'report.json'
        with patch.object(runner, 'ROOT', self.root), patch.object(runner, 'run_pieces') as execute:
            with patch('sys.stderr'), self.assertRaises(SystemExit) as result:
                runner.main(['--plan', str(plan), '--report', str(report)])
            self.assertEqual(result.exception.code, 2)
            execute.assert_not_called()
        self.assertFalse(report.exists())
    def test_cli_writes_the_complete_report_and_refuses_overwrite(self):
        plan = self.root / 'plan.json'
        plan.write_text(json.dumps({'schema_version': 1,
                                   'pieces': [self.piece('test_test_piece_runner.CliFixture.test_pass')]}))
        report_area = tempfile.TemporaryDirectory(prefix='piece-public-report-dir-')
        self.addCleanup(report_area.cleanup)
        report_directory = Path(report_area.name)
        report_directory.chmod(0o755)
        report = report_directory / 'report.json'
        launcher = 'import os,runpy,sys;os.umask(0);sys.argv=sys.argv[1:];runpy.run_path(sys.argv[0],run_name="__main__")'
        command = [sys.executable, '-B', '-c', launcher, str(runner.__file__), '--plan', str(plan),
                   '--run-id', 'cli-context', '--report', str(report)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(report.stat().st_mode & 0o777, 0o600)
        receipt = json.loads(report.read_text())
        self.assertEqual(receipt['outcome'], 'passed')
        self.assertEqual(receipt['run_id'], 'cli-context')
        self.assertEqual(receipt['pieces'][0]['tests'][0]['id'],
                         'test_test_piece_runner.CliFixture.test_pass')
        preserved = report.read_bytes()
        result = subprocess.run(command, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(report.read_bytes(), preserved)
        plan.write_text(json.dumps({'schema_version': 1, 'pieces': []}))
        command[-1] = str(self.root / 'invalid-report.json')
        result = subprocess.run(command, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.root / 'invalid-report.json').exists())


class FailFast(unittest.TestCase):
    setUp = PieceRunner.setUp
    fixture = PieceRunner.fixture
    piece = PieceRunner.piece
    def test_failed_skipped_timed_out_and_unlaunchable_piece_stops_pending_work(self):
        self.fixture('''
            import pathlib, time, unittest
            class Case(unittest.TestCase):
                def test_fail(self): self.fail('expected failure')
                @unittest.skip('expected skip')
                def test_skip(self): pass
                def test_timeout(self): time.sleep(5)
                def test_later(self): pathlib.Path('later').write_text('unexpected')
        ''')
        real_launch = subprocess.Popen
        for fault in ('fail', 'skip', 'timeout', 'launch'):
            def launch(argv, **kwargs):
                if fault == 'launch' and '--worker' in argv:
                    raise OSError('expected launch failure')
                return real_launch(argv, **kwargs)
            pieces = [self.piece('fixture.Case.test_' + ('fail' if fault == 'launch' else fault), id='first', timeout=1),
                      self.piece('fixture.Case.test_later', id='later')]
            with self.subTest(fault=fault), patch.object(runner.subprocess, 'Popen', side_effect=launch):
                result = runner.run_pieces(pieces, root=self.root, fail_fast=True)
            self.assertEqual(result['outcome'], 'failed')
            self.assertEqual([row['id'] for row in result['pieces']], ['first'])
            self.assertFalse((self.root / 'later').exists())
            self.assertIs(result['configuration']['fail_fast'], True)
    def test_default_collects_later_results_and_successful_fast_run_covers_every_piece(self):
        self.fixture('''
            import unittest
            class Case(unittest.TestCase):
                def test_fail(self): self.fail('expected failure')
                def test_ok(self): pass
                def test_other(self): pass
        ''')
        failed = runner.run_pieces([self.piece('fixture.Case.test_fail', id='first'),
            self.piece('fixture.Case.test_ok', id='later')], root=self.root)
        self.assertEqual(failed['outcome'], 'failed')
        self.assertEqual([row['id'] for row in failed['pieces']], ['first', 'later'])
        complete = runner.run_pieces([self.piece('fixture.Case.test_ok', id='first'),
            self.piece('fixture.Case.test_ok', id='later')], root=self.root, fail_fast=True)
        # Deliberately duplicate identities still fail even though both pieces pass.
        self.assertEqual(complete['outcome'], 'failed')
        self.assertEqual(len(complete['pieces']), 2)
        passed = runner.run_pieces([self.piece('fixture.Case.test_ok', id='ok'),
            self.piece('fixture.Case.test_other', id='other')], root=self.root, fail_fast=True)
        self.assertEqual(passed['outcome'], 'passed')
        self.assertEqual([row['id'] for row in passed['pieces']], ['ok', 'other'])
        self.assertTrue(passed['context_unchanged'])
    def test_parallel_failure_finishes_active_owned_worker_without_launching_another(self):
        self.fixture('''
            import pathlib, time, unittest
            class Case(unittest.TestCase):
                def await_file(self, name):
                    end = time.monotonic() + 2
                    while not pathlib.Path(name).exists():
                        self.assertLess(time.monotonic(), end)
                        time.sleep(.005)
                def test_fail(self):
                    self.await_file('active'); self.fail('expected failure')
                def test_active(self):
                    pathlib.Path('active').write_text('started')
                    self.await_file('failed-reaped')
                    pathlib.Path('drained').write_text('finished')
                def test_pending(self): pathlib.Path('pending').write_text('unexpected')
        ''')
        real_stop, real_launch = runner._stop, subprocess.Popen
        children = []
        def launch(argv, **kwargs):
            child = real_launch(argv, **kwargs)
            if '--worker' in argv: children.append((argv, child))
            return child
        def stop(child):
            real_stop(child)
            if any(process is child and 'test_fail' in argv[-1] for argv, process in children):
                (self.root / 'failed-reaped').write_text('closed')
        pieces = [self.piece('fixture.Case.test_fail', id='failed'),
                  self.piece('fixture.Case.test_active', id='active'),
                  self.piece('fixture.Case.test_pending', id='pending')]
        with patch.object(runner.subprocess, 'Popen', side_effect=launch), patch.object(runner, '_stop', side_effect=stop):
            result = runner.run_pieces(pieces, root=self.root, jobs=2, fail_fast=True)
        self.assertEqual(result['outcome'], 'failed')
        self.assertEqual([row['id'] for row in result['pieces']], ['failed', 'active'])
        self.assertEqual(result['pieces'][1]['outcome'], 'passed')
        self.assertTrue((self.root / 'drained').exists())
        self.assertFalse((self.root / 'pending').exists())
        self.assertEqual(len(children), 2)
        self.assertTrue(all(child.returncode is not None for _, child in children))
    def test_cli_forwards_flag_and_invalid_policy_refuses_before_spawning(self):
        plan = self.root / 'plan.json'
        plan.write_text(json.dumps({'schema_version': 1, 'pieces': [self.piece('fixture.Case')]}))
        report = self.root.parent / (self.root.name + '-report.json')
        self.addCleanup(report.unlink, missing_ok=True)
        with patch.object(runner, 'ROOT', self.root), patch.object(runner, 'run_pieces', return_value={'outcome': 'failed'}) as run:
            self.assertEqual(runner.main(['--plan', str(plan), '--report', str(report), '--fail-fast']), 1)
        self.assertIs(run.call_args.kwargs['fail_fast'], True)


if __name__ == '__main__':
    unittest.main()
