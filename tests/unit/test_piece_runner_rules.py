"""Piece-runner policy, cache-copy and process ownership rules over memory ports."""
import copy
import errno
import json
import os
from pathlib import Path
import signal
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import run_test_pieces as runner


def piece(selector='test_literal.Case.test_ok', **changes):
    return {'id': 'one', 'tier': 'unit', 'selectors': [selector],
            'timeout_seconds': 5, 'requires_engine': False, **changes}


READ_TEXT = Path.read_text
READ_BYTES = Path.read_bytes


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('runner rule attempted I/O: ' + target)))


class ProcessOwnershipRules(RuleCase):
    def test_descendant_scan_skips_disappeared_unowned_proc_stat_reads(self):
        process = SimpleNamespace(pid=12345, returncode=None)
        vanished, unrelated, child = (Path('/proc') / str(pid) for pid in (23456, 23457, 23458))
        for error in (FileNotFoundError(errno.ENOENT, 'vanished'),
                      ProcessLookupError(errno.ESRCH, 'vanished')):
            for has_child in (False, True):
                entries = [Path('/proc/self'), Path('/proc') / str(process.pid), vanished, unrelated]
                if has_child:
                    entries.append(child)
                reads = []

                def read_stat(path):
                    reads.append(path)
                    if path == vanished / 'stat':
                        raise error
                    if path == unrelated / 'stat':
                        return '23457 (unowned process) S 1 9 9 0'
                    self.assertEqual(path, child / 'stat')
                    return '23458 (owned child) S 12345 12345 12345 0'

                with self.subTest(errno=error.errno, has_child=has_child), patch.object(
                        runner.os, 'waitid', return_value=None) as leader, patch.object(
                        Path, 'iterdir', return_value=iter(entries)), patch.object(
                        Path, 'read_text', autospec=READ_TEXT, side_effect=read_stat), patch.object(
                        runner.os, 'killpg') as signal_group:
                    self.assertEqual(runner._live_descendants(process), has_child)
                    leader.assert_called_once_with(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                    signal_group.assert_not_called()
                    self.assertEqual(reads, [vanished / 'stat', unrelated / 'stat'] +
                                     ([child / 'stat'] if has_child else []))

    def test_descendant_scan_preserves_other_proc_read_errors(self):
        process = SimpleNamespace(pid=12345, returncode=None)
        entry = Path('/proc/23456')
        for error in (PermissionError(errno.EACCES, 'unreadable'),
                      OSError(errno.EIO, 'read failed'), InterruptedError(errno.EINTR, 'interrupted')):
            with self.subTest(errno=error.errno), patch.object(
                    runner.os, 'waitid', return_value=None) as leader, patch.object(
                    Path, 'iterdir', return_value=iter([entry])), patch.object(
                    Path, 'read_text', autospec=READ_TEXT, side_effect=error) as read, patch.object(
                    runner.os, 'killpg') as signal_group:
                with self.assertRaises(type(error)) as raised:
                    runner._live_descendants(process)
                self.assertIs(raised.exception, error)
                read.assert_called_once_with(entry / 'stat')
                leader.assert_called_once_with(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                signal_group.assert_not_called()

    def test_group_signals_finish_before_reap_and_reused_identity_is_refused(self):
        events = []
        process = SimpleNamespace(pid=12345, returncode=None)

        def observe(*args):
            self.assertIsNone(process.returncode, 'ownership was released before observation')
            self.assertTrue(args[2] & os.WNOWAIT)
            events.append('observe')
            return SimpleNamespace(si_pid=process.pid)

        def group_signal(pid, signum):
            self.assertIsNone(process.returncode, 'ownership was released before signal')
            events.append(signum)

        def reap(**kwargs):
            events.append('reap')
            process.returncode = 0
            return 0

        process.wait = reap
        with patch.object(runner.os, 'waitid', side_effect=observe), \
                patch.object(runner.os, 'killpg', side_effect=group_signal):
            runner._stop(process)
            self.assertEqual([event for event in events if event != 'observe'],
                             [signal.SIGTERM, signal.SIGKILL, 'reap'])
            # Simulate this numeric PID/PGID now belonging to somebody else.
            released = list(events)
            runner._stop(process)
            with self.assertRaisesRegex(RuntimeError, 'reaped'):
                runner._live_descendants(process)
            self.assertEqual(events, released)
        process.returncode = None
        with patch.object(runner.os, 'waitid', side_effect=ChildProcessError), \
                patch.object(runner.os, 'killpg') as signal_group:
            with self.assertRaisesRegex(RuntimeError, 'ownership lost'):
                runner._stop(process)
            signal_group.assert_not_called()

    def test_term_failure_still_kills_reserved_group_before_reaping(self):
        process = SimpleNamespace(pid=12345, returncode=None)
        events = []

        def group_signal(pid, signum):
            events.append(signum)
            if signum == signal.SIGTERM:
                raise OSError('fixture TERM failure')

        def reap(**kwargs):
            events.append('reap')
            process.returncode = -9

        process.wait = reap
        with patch.object(runner.os, 'waitid', return_value=SimpleNamespace(si_pid=12345)), \
                patch.object(runner.os, 'killpg', side_effect=group_signal):
            with self.assertRaisesRegex(OSError, 'fixture TERM failure'):
                runner._stop(process)
        self.assertEqual(events, [signal.SIGTERM, signal.SIGKILL, 'reap'])

    def test_fixture_process_disappearance_is_gone(self):
        with patch.object(Path, 'read_text', return_value='12345 (literal (process) name) S 1 12345 12345 0'):
            self.assertEqual(runner._proc_fields(Path('/proc/fixture/stat')), ['S', '1', '12345', '12345', '0'])
        for error in (FileNotFoundError(errno.ENOENT, 'fixture disappeared'),
                      ProcessLookupError(errno.ESRCH, 'fixture disappeared')):
            with self.subTest(errno=error.errno), patch.object(
                    Path, 'read_text', side_effect=error) as read:
                self.assertIsNone(runner._proc_fields(Path('/proc/fixture/stat')))
                read.assert_called_once_with()
        for error in (PermissionError(errno.EACCES, 'fixture unreadable'),
                      OSError(errno.EIO, 'fixture read failed'),
                      InterruptedError(errno.EINTR, 'fixture interrupted')):
            with self.subTest(errno=error.errno), patch.object(
                    Path, 'read_text', side_effect=error) as read:
                with self.assertRaises(type(error)) as raised:
                    runner._proc_fields(Path('/proc/fixture/stat'))
                self.assertIs(raised.exception, error)
                read.assert_called_once_with()


class PlanRules(RuleCase):
    def test_e2e_unsafe_inputs_and_missing_component_engine_reject_before_spawn(self):
        for pieces in ([], [piece(tier='e2e')], [piece(tier='component', requires_engine=True)],
                       [piece('test_installed_main_engine.InstalledMainEngine')],
                       [piece('test_recovery.EngineIntegration')], [piece(timeout_seconds=0)]):
            with self.subTest(pieces=pieces), self.assertRaises(ValueError):
                runner._validate(pieces, 1, None)
        for tier in ('unit', 'integration', 'component'):
            runner._validate([piece(tier=tier)], 1, None)
        runner._validate([piece(tier='component', requires_engine=True)], 32, Path('/literal/engine'))
    def test_exact_piece_schema_ids_and_scheduler_bounds(self):
        runner._validate([piece(), piece(id='second_2-3')], 1, None)
        for jobs in (True, False, 0, 33, 1.0, None, '1'):
            with self.subTest(jobs=jobs), self.assertRaisesRegex(ValueError, 'jobs'):
                runner._validate([piece()], jobs, None)
        for pieces in (None, {}, (), [None], [{**piece(), 'extra': True}],
                       [{key: value for key, value in piece().items() if key != 'tier'}],
                       [piece(id='')], [piece(id='../one')], [piece(id=1)], [piece(), piece()]):
            with self.subTest(pieces=pieces), self.assertRaises(ValueError):
                runner._validate(pieces, 1, None)
    def test_selectors_timeouts_tiers_and_engine_flags_are_explicit(self):
        for selectors in (None, (), [], [''], ['test_literal.*'], ['test_literal.Case;exit'],
                          [1], ['test_literal.Case', 'test_literal.Case'],
                          ['test_literal.Case.test_pinned_unreleased_toolchain_builds_identical_packages']):
            with self.subTest(selectors=selectors), self.assertRaises(ValueError):
                runner._validate([piece(selectors=selectors)], 1, None)
        for timeout in (True, False, 0, -1, 1.0, None):
            with self.subTest(timeout=timeout), self.assertRaisesRegex(ValueError, 'timeout'):
                runner._validate([piece(timeout_seconds=timeout)], 1, None)
        for tier, flag in (('unknown', False), ('e2e', False), ('unit', True),
                           ('integration', True), ('component', 1), ('unit', None)):
            with self.subTest(tier=tier, flag=flag), self.assertRaises(ValueError):
                runner._validate([piece(tier=tier, requires_engine=flag)], 1, Path('/literal/engine'))
        runner._validate([piece(selectors=['tests.nested.Case.test_ok', 'test_other.Case'])], 2, None)
    def test_fail_fast_and_run_identity_types_refuse_before_source_discovery(self):
        with patch.object(runner, 'source_identity') as discover, patch.object(Path, 'resolve', lambda path: path):
            for value in (1, 0, None, 'true', []):
                with self.subTest(fail_fast=value), self.assertRaisesRegex(ValueError, 'boolean'):
                    runner.receipt_context([piece()], root=Path('/literal/root'), run_id='valid', fail_fast=value)
            for value in (None, '', 'a' * 129, 'bad id', '../escape', 1, True):
                with self.subTest(run_id=value), self.assertRaisesRegex(ValueError, 'run_id'):
                    runner.receipt_context([piece()], root=Path('/literal/root'), run_id=value)
            with self.assertRaises(TypeError):
                runner.receipt_context([piece()], root=Path('/literal/root'))
            discover.assert_not_called()


class EnvironmentRules(RuleCase):
    def test_private_paths_engine_optins_and_foreign_git_settings_are_removed(self):
        inherited = {'PATH': '/literal/bin', 'LANG': 'C', 'HOME': '/foreign/home',
            'TMPDIR': '/foreign/tmp', 'PYTHONPYCACHEPREFIX': '/foreign/cache',
            'GIT_DIR': '/foreign/repo', 'GIT_WORK_TREE': '/foreign/tree',
            'GIT_INDEX_FILE': '/foreign/index', 'GIT_CONFIG_COUNT': '1',
            'GIT_CONFIG_KEY_0': 'core.worktree', 'GIT_CONFIG_VALUE_0': '/foreign/tree',
            'GIT_CONFIG_GLOBAL': '/foreign/config', 'GIT_COMMON_DIR': '/foreign/common',
            'GIT_AUTHOR_NAME': 'Explicit Author', 'GIT_COMMITTER_EMAIL': 'explicit@example.test',
            'CF_AGENT_WORKFLOW': '/foreign/build', 'CF_MAIN_ARTIFACTS': '/foreign/artifacts',
            'CF_WORKFLOWS_STATE': '/foreign/state', 'CF_MAIN_ENGINE': '/foreign/main',
            'CF_PLAN_ENGINE': '/foreign/plan', 'CF_CONFIG_ENGINE': '/foreign/config',
            **{key: '/foreign/xdg' for key in runner.PRIVATE_DIRECTORIES if key != 'HOME'}}
        with patch.dict(os.environ, inherited, clear=True):
            actual = runner._base_environment(Path('/literal/root'), 'literal-run')
        self.assertEqual(actual, {'PATH': '/literal/bin', 'LANG': 'C',
            'GIT_AUTHOR_NAME': 'Explicit Author', 'GIT_COMMITTER_EMAIL': 'explicit@example.test',
            'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONPATH': '/literal/root/tests/unit:/literal/root/tests/integration:/literal/root/tests:/literal/root',
            'CF_TEST_PIECE_RUN_ID': 'literal-run', 'GIT_CONFIG_NOSYSTEM': '1'})
        self.assertEqual(runner._without_git_configuration(inherited)['GIT_AUTHOR_NAME'], 'Explicit Author')
        self.assertNotIn('GIT_DIR', runner._without_git_configuration(inherited))
    def test_receipt_context_binds_effective_configuration_without_secret_values(self):
        root = Path('/literal/root')
        identity = {'commit': 'a' * 40, 'fingerprint': 'b' * 64}
        def context(**changes):
            return runner.receipt_context(changes.pop('pieces', [piece()]), root=root,
                run_id=changes.pop('run_id', 'reuse-context'), **changes)
        with patch.object(Path, 'resolve', lambda path: path), \
                patch.object(runner, 'source_identity', return_value=identity) as source, \
                patch.object(runner, '_interpreter_cache_roots', return_value=(Path('/literal/stdlib'),)), \
                patch.dict(os.environ, {'PATH': '/literal/bin'}, clear=True):
            first = context()
            self.assertEqual(first, context())
            self.assertEqual(first['source'], identity)
            source.assert_called_with(root)
            config = first['configuration']
            self.assertEqual(config['python_cache_mode'], 'private-stdlib-startup-copy-v2')
            self.assertEqual(config['stdlib_cache_sources'], list(runner.STDLIB_CACHE_SOURCES))
            self.assertEqual(config['stdlib_cache_max_bytes'], runner.MAX_STDLIB_CACHE_BYTES)
            self.assertEqual(config['stdlib_cache_roots'], ['/literal/stdlib'])
            self.assertEqual(config['component_engine_optins'], list(runner.COMPONENT_ENGINE_ENV))
            self.assertEqual(config['git_defaults_sha256'], runner._digest(runner.GIT_DEFAULTS.encode()))
            self.assertIs(config['fail_fast'], False)
            with patch.dict(os.environ, {'HOME': '/unused', 'TMPDIR': '/unused',
                'XDG_STATE_HOME': '/unused', 'CF_PLAN_ENGINE': '/unused'}):
                self.assertEqual(first, context())
            with patch.dict(os.environ, {'PIECE_BEHAVIOR_SECRET': 'literal-secret-value'}):
                changed = context()
                self.assertNotEqual(config['environment_sha256'], changed['configuration']['environment_sha256'])
                self.assertNotIn('literal-secret-value', json.dumps(changed))
            for changes in ({'jobs': 2}, {'fail_fast': True}, {'run_id': 'other'},
                            {'pieces': [piece(timeout_seconds=6)]}):
                with self.subTest(changes=changes): self.assertNotEqual(first, context(**changes))
    def test_engine_binding_requires_executable_bytes_and_records_the_digest(self):
        root, engine = Path('/literal/root'), Path('/literal/engine')
        with patch.object(Path, 'resolve', lambda path: path), \
                patch.object(runner, 'source_identity', return_value={'commit': None, 'fingerprint': 'b' * 64}), \
                patch.object(runner, '_interpreter_cache_roots', return_value=()), \
                patch.object(Path, 'is_file', return_value=True) as is_file, \
                patch.object(runner.os, 'access', return_value=True) as access, \
                patch.object(Path, 'read_bytes', autospec=READ_BYTES, return_value=b'literal engine bytes') as read:
            context = runner.receipt_context([piece(tier='component', requires_engine=True)],
                root=root, engine=engine, run_id='engine')
            self.assertEqual(context['engine'], {'path': str(engine), 'sha256': runner._digest(b'literal engine bytes')})
            is_file.assert_called_once_with()
            access.assert_called_once_with(engine, os.X_OK)
            read.assert_called_once_with(engine)
            for file_exists, executable in ((False, True), (True, False)):
                with patch.object(Path, 'is_file', return_value=file_exists), \
                        patch.object(runner.os, 'access', return_value=executable), self.assertRaisesRegex(ValueError, 'executable'):
                    runner.receipt_context([piece()], root=root, engine=engine, run_id='invalid')
    def test_interpreter_cache_roots_are_unique_absolute_and_finite(self):
        with patch.object(runner.sysconfig, 'get_path', side_effect=lambda key: {
                'stdlib': '/literal/stdlib', 'platstdlib': '/literal/stdlib'}[key]) as lookup:
            self.assertEqual(runner._interpreter_cache_roots(), (Path('/literal/stdlib'),))
            self.assertEqual([call.args for call in lookup.call_args_list], [('stdlib',), ('platstdlib',)])
        with patch.object(runner.sysconfig, 'get_path', side_effect=lambda key: {
                'stdlib': '/literal/z', 'platstdlib': '/literal/a'}[key]):
            self.assertEqual(runner._interpreter_cache_roots(), (Path('/literal/a'), Path('/literal/z')))


class MemoryCache:
    """The cache copier's source/destination stream and file-metadata ports."""
    def __init__(self, data=b'', *, open_error=None, read_error=False, write_error=False, chmod_error=False):
        self.data = data
        self.open_error = open_error
        self.read_error = read_error
        self.write_error = write_error
        self.chmod_error = chmod_error
        self.created = False
        self.removed = False
        self.mode = None
        self.calls = []

    def open(self, mode):
        self.calls.append(('open', mode))
        if self.open_error: raise self.open_error
        self.created = mode == 'xb'
        return MemoryStream(self, mode)

    def chmod(self, mode):
        self.calls.append(('chmod', mode))
        if self.chmod_error: raise PermissionError('mandatory destination chmod')
        self.mode = mode

    def unlink(self, *, missing_ok):
        self.calls.append(('unlink', missing_ok))
        self.removed = True
        self.data = b''


class MemoryStream:
    def __init__(self, owner, mode):
        self.owner, self.mode, self.offset = owner, mode, 0

    def __enter__(self): return self
    def __exit__(self, *error): return False

    def read(self, size):
        if self.owner.read_error and self.offset:
            raise PermissionError('optional source became unreadable')
        block = self.owner.data[self.offset:self.offset + (1 if self.owner.read_error else size)]
        self.offset += len(block)
        return block

    def write(self, block):
        if self.owner.write_error: raise PermissionError('mandatory destination write')
        self.owner.data += block


class CacheCopyRules(RuleCase):
    def test_optional_cache_read_failure_falls_back_but_target_failure_is_fatal(self):
        for source in (MemoryCache(open_error=PermissionError('optional source unreadable')),
                       MemoryCache(b'partial bytecode', read_error=True)):
            with self.subTest(source=source):
                target = MemoryCache()
                runner._copy_optional_cache(source, target)
                self.assertEqual(target.data, b'')
                self.assertEqual(target.removed, source.read_error)
                self.assertIsNone(target.mode)
        for target in (MemoryCache(open_error=PermissionError('mandatory target open')),
                       MemoryCache(write_error=True), MemoryCache(chmod_error=True)):
            with self.subTest(target=target), self.assertRaisesRegex(PermissionError, 'mandatory'):
                runner._copy_optional_cache(MemoryCache(b'bytecode'), target)
            self.assertEqual(target.removed, target.created)
    def test_completed_copy_is_read_only_and_oversized_copy_is_removed(self):
        for size in (0, 1, runner.MAX_STDLIB_CACHE_BYTES, runner.MAX_STDLIB_CACHE_BYTES + 1):
            with self.subTest(size=size):
                source, target = MemoryCache(b'x' * size), MemoryCache()
                runner._copy_optional_cache(source, target)
                self.assertEqual(source.calls, [('open', 'rb')])
                if size <= runner.MAX_STDLIB_CACHE_BYTES:
                    self.assertEqual(target.data, source.data)
                    self.assertEqual(target.mode, 0o400)
                    self.assertFalse(target.removed)
                else:
                    self.assertTrue(target.removed)
                    self.assertEqual(target.data, b'')
                    self.assertIsNone(target.mode)


class Destination:
    """Private cache path metadata and directory creation, without disk writes."""
    def __init__(self, path=Path('/literal/private-cache'), events=None, failure=None, present=False):
        self.path = path
        self.events = events if events is not None else []
        self.failure = failure
        self.present = present

    def __truediv__(self, other):
        return Destination(self.path / other, self.events, self.failure, self.present)

    @property
    def parent(self): return Destination(self.path.parent, self.events, self.failure, self.present)

    def mkdir(self, **options):
        self.events.append(('mkdir', self.path, options))
        if self.failure == 'mkdir': raise PermissionError('mandatory destination mkdir')

    def exists(self):
        self.events.append(('exists', self.path))
        if self.failure == 'exists': raise PermissionError('mandatory destination exists')
        return self.present


class CacheSelectionRules(RuleCase):
    def select(self, *, resolved=None, failure=None, destination=None, candidates=('argparse.py',)):
        library = Path('/literal/stdlib')
        self.source = library / 'argparse.py'
        self.cache = library / '__pycache__' / ('argparse.' + sys.implementation.cache_tag + '.pyc')
        destination = destination if destination is not None else Destination()
        resolved = resolved if resolved is not None else {}
        probes = []
        def resolve(path):
            probes.append(('resolve', path))
            if failure == ('resolve', path): raise PermissionError('optional input probe denied')
            return resolved.get(path, path)
        def is_file(path):
            probes.append(('is_file', path))
            if failure == ('is_file', path): raise PermissionError('optional input probe denied')
            return path in (self.source, self.cache)
        with patch.object(runner, '_interpreter_cache_roots', return_value=(library,)), \
                patch.object(runner, 'STDLIB_CACHE_SOURCES', candidates), \
                patch.object(Path, 'resolve', resolve), patch.object(Path, 'is_file', is_file), \
                patch.object(runner, '_copy_optional_cache') as copy_cache, \
                patch.object(Path, 'rglob', side_effect=AssertionError('unbounded interpreter traversal')), \
                patch.object(runner.os, 'walk', side_effect=AssertionError('unbounded interpreter walk')):
            runner._seed_interpreter_cache(Path('/literal/source'), destination)
        return copy_cache.call_args_list, probes, destination
    def test_optional_cache_probe_errors_skip_but_private_destination_errors_propagate(self):
        library = Path('/literal/stdlib')
        source = library / 'argparse.py'
        cache = library / '__pycache__' / ('argparse.' + sys.implementation.cache_tag + '.pyc')
        for failure in (('resolve', library), ('resolve', source), ('resolve', cache),
                        ('is_file', source), ('is_file', cache)):
            with self.subTest(failure=failure):
                copies, _, destination = self.select(failure=failure)
                self.assertEqual(copies, [])
                self.assertEqual(destination.events, [])
        for failure in ('exists', 'mkdir'):
            with self.subTest(failure=failure), self.assertRaisesRegex(PermissionError, 'mandatory destination'):
                self.select(destination=Destination(failure=failure))
        copies, _, destination = self.select(destination=Destination(present=True))
        self.assertEqual(copies, [])
        self.assertEqual([event[0] for event in destination.events], ['mkdir', 'exists'])
    def test_startup_cache_selection_does_not_walk_optional_interpreter_trees(self):
        candidates = tuple(runner.STDLIB_CACHE_SOURCES)
        self.assertIn('argparse.py', candidates)
        self.assertEqual(len(candidates), len(set(candidates)))
        copies, probes, destination = self.select(candidates=candidates)
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].args[0], self.cache)
        self.assertEqual(copies[0].args[1].path, Path('/literal/private-cache/literal/stdlib') / self.cache.name)
        source_probes = {path.relative_to('/literal/stdlib').as_posix() for kind, path in probes if kind == 'is_file' and path.suffix == '.py'}
        self.assertEqual(source_probes, set(candidates))
        self.assertEqual(destination.events[0], ('mkdir', Path('/literal/private-cache/literal/stdlib'), {'parents': True, 'exist_ok': True}))
    def test_resolved_sources_and_cache_targets_stay_within_stdlib_and_outside_packages(self):
        library = Path('/literal/stdlib')
        source = library / 'argparse.py'
        cache = library / '__pycache__' / ('argparse.' + sys.implementation.cache_tag + '.pyc')
        for original in (source, cache):
            for resolved in (Path('/literal/source/internal.py'), Path('/literal/outside/cache.pyc'),
                             library / 'site-packages/external.py', library / 'dist-packages/external.py'):
                with self.subTest(original=original, resolved=resolved):
                    copies, _, destination = self.select(resolved={original: resolved})
                    self.assertEqual(copies, [])
                    self.assertEqual(destination.events, [])
        copies, _, _ = self.select()
        self.assertEqual(len(copies), 1)


def literal_case(kind):
    class Literal(unittest.TestCase):
        def id(self): return 'test_literal.Case.' + kind

        def runTest(self):
            if kind in ('fail', 'expected'): self.fail('literal assertion failure')
            if kind == 'error': raise ValueError('literal test error')
            if kind == 'skip': self.skipTest('literal skip')
            if kind == 'subtest':
                with self.subTest(example=1): self.fail('literal subtest failure')
            if kind == 'subskip':
                with self.subTest(example=1): self.skipTest('literal subtest skip')

    if kind in ('expected', 'unexpected'):
        Literal.runTest = unittest.expectedFailure(Literal.runTest)
    if kind == 'setup':
        def setup(cls): raise ValueError('literal class setup error')
        Literal.setUpClass = classmethod(setup)
    return Literal()


class WorkerReportRules(RuleCase):
    def worker(self, selections):
        snapshots = []
        errors = []
        def load(selector):
            action = selections[selector]
            if action == 'raise': raise RuntimeError('literal loader failure')
            if action == 'missing':
                errors.append('literal missing selector')
                return unittest.TestSuite()
            return unittest.TestSuite(action)
        loader = SimpleNamespace(errors=errors, loadTestsFromName=load)
        with patch.object(runner.unittest, 'TestLoader', return_value=loader), \
                patch.object(runner, '_write', side_effect=lambda path, data: snapshots.append(copy.deepcopy(data))), \
                patch.object(sys, 'path', list(sys.path)):
            runner._worker(Path('/literal/root'), list(selections), Path('/literal/report'))
        self.assertTrue(snapshots)
        self.assertFalse(snapshots[0]['suite_completed'])
        self.assertTrue(snapshots[-1]['suite_completed'])
        return snapshots
    def test_outcomes_are_per_test_and_skip_subtest_or_lifecycle_errors_fail(self):
        kinds = ('pass', 'fail', 'error', 'skip', 'expected', 'unexpected', 'subtest', 'subskip')
        snapshots = self.worker({'literal': [literal_case(kind) for kind in kinds]})
        tests = {test['id'].split('.')[-1]: test for test in snapshots[-1]['tests']}
        self.assertEqual({kind: test['outcome'] for kind, test in tests.items()}, {
            'pass': 'passed', 'fail': 'failed', 'error': 'error', 'skip': 'skipped',
            'expected': 'expected_failure', 'unexpected': 'unexpected_success',
            'subtest': 'failed', 'subskip': 'skipped'})
        self.assertTrue(all(test['duration_seconds'] >= 0 for test in tests.values()))
        for test in tests.values():
            self.assertLessEqual(test['started_monotonic_seconds'], test['finished_monotonic_seconds'])
        self.assertEqual(tests['subtest']['subtests'][0]['outcome'], 'failed')
        self.assertIn('example=1', tests['subtest']['subtests'][0]['id'])
        self.assertEqual(tests['subskip']['subtests'][0]['outcome'], 'skipped')
        self.assertEqual(tests['skip']['reason'], 'literal skip')
        self.assertIn('literal assertion failure', tests['fail']['error'])
        self.assertEqual(snapshots[-1]['errors'], [])
        self.assertTrue(any(test['outcome'] == 'running' for snapshot in snapshots for test in snapshot['tests']))
    def test_missing_empty_overlapping_and_raising_selectors_cannot_pass(self):
        for selections, error in (({'missing': 'missing'}, 'literal missing selector'),
                                  ({'empty': []}, 'loaded no tests'),
                                  ({'first': [literal_case('pass')], 'second': [literal_case('pass')]}, 'overlap'),
                                  ({'raises': 'raise'}, 'literal loader failure')):
            with self.subTest(selections=selections):
                report = self.worker(selections)[-1]
                self.assertEqual(report['tests'], [])
                self.assertIn(error, report['errors'][0]['error'])
        report = self.worker({'positive': [literal_case('pass')]})[-1]
        self.assertEqual(report['errors'], [])
        self.assertEqual(report['tests'][0]['outcome'], 'passed')
    def test_lifecycle_error_keeps_unstarted_test_and_reports_class_failure(self):
        report = self.worker({'setup': [literal_case('setup')]})[-1]
        self.assertEqual(report['tests'][0]['outcome'], 'not_run')
        self.assertEqual(report['tests'][0]['duration_seconds'], 0)
        self.assertIn('literal class setup error', report['errors'][0]['error'])


class SourceIdentityRules(RuleCase):
    def identity(self, files, *, executable=(), missing=(), entries=None, commit='a' * 40):
        root = Path('/literal/source')
        calls = []
        def command(argv, **options):
            calls.append((argv, options))
            tail = argv[3:]
            if tail == ['rev-parse', '--show-toplevel']:
                return SimpleNamespace(returncode=0, stdout=str(root) + '\n', stderr='')
            if tail == ['ls-files', '--cached', '--others', '--exclude-standard', '-z']:
                names = list(files) if entries is None else entries
                return SimpleNamespace(returncode=0, stdout=b'\0'.join(name.encode() for name in names) + b'\0', stderr=b'')
            self.assertEqual(tail, ['rev-parse', '--verify', 'HEAD'])
            return SimpleNamespace(returncode=0, stdout=commit + '\n', stderr='')
        def read(path):
            return files[str(path.relative_to(root))]
        with patch.object(Path, 'resolve', lambda path: path), \
                patch.object(runner.subprocess, 'run', side_effect=command), \
                patch.object(Path, 'is_symlink', return_value=False), \
                patch.object(Path, 'is_file', lambda path: str(path.relative_to(root)) not in missing), \
                patch.object(Path, 'stat', lambda path: SimpleNamespace(st_mode=0o755 if str(path.relative_to(root)) in executable else 0o644)), \
                patch.object(Path, 'read_bytes', read):
            result = runner.source_identity(root)
        return result, calls
    def test_source_fingerprint_uses_sorted_unique_names_bytes_modes_missing_files_and_head(self):
        files = {'b.py': b'B', 'a.py': b'A'}
        original, _ = self.identity(files)
        self.assertEqual(original['commit'], 'a' * 40)
        self.assertEqual(original['fingerprint'], runner._digest(b'a.py\0-\0A\0b.py\0-\0B\0'))
        self.assertEqual(original, self.identity(files, entries=['b.py', 'a.py', 'a.py'])[0])
        for options in ({'files': {**files, 'a.py': b'changed'}},
                        {'files': files, 'executable': ('a.py',)},
                        {'files': files, 'missing': ('a.py',)},
                        {'files': files, 'commit': 'c' * 40}):
            with self.subTest(options=options): self.assertNotEqual(original, self.identity(**options)[0])
    def test_git_source_commands_receive_sanitized_repository_configuration(self):
        with patch.dict(os.environ, {'GIT_DIR': '/foreign/repo', 'GIT_WORK_TREE': '/foreign/tree',
                                     'GIT_CONFIG_COUNT': '1', 'GIT_AUTHOR_NAME': 'Literal Author'}):
            _, calls = self.identity({'literal.py': b'literal'})
        self.assertEqual(len(calls), 3)
        for argv, options in calls:
            self.assertEqual(argv[:3], ['git', '-C', '/literal/source'])
            self.assertNotIn('GIT_DIR', options['env'])
            self.assertNotIn('GIT_WORK_TREE', options['env'])
            self.assertNotIn('GIT_CONFIG_COUNT', options['env'])
            self.assertEqual(options['env']['GIT_AUTHOR_NAME'], 'Literal Author')
            self.assertEqual(options['env']['GIT_CONFIG_GLOBAL'], os.devnull)
            self.assertEqual(options['env']['GIT_CONFIG_NOSYSTEM'], '1')
            self.assertEqual(options['env']['GIT_DISCOVERY_ACROSS_FILESYSTEM'], '1')
            self.assertEqual(options['timeout'], 10)


class CoverageRules(RuleCase):
    def test_unstarted_pieces_cannot_satisfy_coverage_even_with_a_forged_passed_outcome(self):
        from scripts import test_piece_summary, unit_ci_shards
        pieces = [piece(id='first'), piece('test_literal.Other.test_ok', id='pending')]
        def receipt(rows):
            return {'outcome': 'passed', 'duration_seconds': 0.1, 'pieces': rows,
                    'duplicate_test_ids': [], 'context_unchanged': True,
                    'source_unchanged': True, 'engine_unchanged': True,
                    'configuration': {'jobs': 1}, 'run_id': 'literal-run',
                    'source': {'commit': 'a' * 40, 'fingerprint': 'b' * 64},
                    'python': {'executable': '/literal/python', 'version': 'literal-version'}}
        rows = [{'id': item['id'], 'tier': item['tier'], 'selectors': item['selectors'],
                 'outcome': 'passed', 'duration_seconds': 0.01, 'suite_completed': True,
                 'reason': None, 'exit_code': 0, 'errors': [],
                 'tests': [{'id': item['selectors'][0], 'outcome': 'passed', 'duration_seconds': 0.01}]} for item in pieces]
        expected = {item['selectors'][0] for item in pieces}
        summary = test_piece_summary.summarize(receipt(rows))
        unit_ci_shards.check_piece_results(summary, pieces, expected)
        forged = test_piece_summary.summarize(receipt(rows[:1]))
        with self.assertRaisesRegex(ValueError, 'piece coverage differs'):
            unit_ci_shards.check_piece_results(forged, pieces, expected)
