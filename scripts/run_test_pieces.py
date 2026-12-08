#!/usr/bin/env python3
"""Run explicit test pieces in isolated, bounded Python processes.

The input must be a trusted plan validated by test_piece_catalog; this executor
does not attest the tier of arbitrary caller-supplied Python code. Unit and integration processes
discard engine opt-ins; component processes require an explicit engine artifact.
The E2E tier is refused. CLI reports must be outside the source checkout.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
import traceback
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
MAX_LOG_BYTES = 1024 * 1024
PYTHON_CACHE_MODE = 'private-stdlib-startup-copy-v2'
# Fixed startup candidates keep optional interpreter tests/tools and unrelated
# installations from adding traversal or copy work to every piece. Both file
# and package forms cover the supported interpreter layouts; absent files are OK.
STDLIB_CACHE_SOURCES = tuple('''
_collections_abc.py _colorize.py _opcode_metadata.py _py_warnings.py
_sitebuiltins.py _weakrefset.py abc.py annotationlib.py argparse.py ast.py
bisect.py bz2.py codecs.py collections/__init__.py collections/abc.py
compression/__init__.py compression/_common/__init__.py
compression/_common/_streams.py compression/zstd/__init__.py
compression/zstd/_zstdfile.py contextlib.py copy.py copyreg.py dataclasses.py
difflib.py dis.py encodings/__init__.py encodings/aliases.py encodings/utf_8.py
encodings/utf_8_sig.py enum.py fnmatch.py functools.py genericpath.py gettext.py
glob.py hashlib.py heapq.py importlib/__init__.py importlib/_abc.py
importlib/_bootstrap.py importlib/_bootstrap_external.py importlib/machinery.py
importlib/util.py inspect.py io.py json/__init__.py json/decoder.py
json/encoder.py json/scanner.py keyword.py linecache.py locale.py lzma.py
ntpath.py opcode.py operator.py os.py pathlib.py pathlib/__init__.py
pathlib/_os.py posixpath.py pprint.py random.py re.py re/__init__.py
re/_casefix.py re/_compiler.py re/_constants.py re/_parser.py reprlib.py
selectors.py shutil.py signal.py site.py stat.py subprocess.py sysconfig.py
sysconfig/__init__.py tempfile.py textwrap.py threading.py token.py tokenize.py
traceback.py types.py unittest/__init__.py unittest/case.py unittest/loader.py
unittest/main.py unittest/result.py unittest/runner.py unittest/signals.py
unittest/suite.py unittest/util.py uuid.py warnings.py weakref.py zipimport.py
'''.split())
MAX_STDLIB_CACHE_BYTES = 1024 * 1024
SELECTOR = re.compile(r'^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$')
COMPONENT_ENGINE_ENV = ('CF_PLAN_ENGINE', 'CF_ASSESS_ENGINE', 'CF_CONFIG_ENGINE',
                        'CF_REVIEW_SKILL_ENGINE', 'CF_SKILL_ENGINE')
PRIVATE_DIRECTORIES = {'HOME': 'home', 'XDG_CONFIG_HOME': 'config',
                       'XDG_STATE_HOME': 'state', 'XDG_CACHE_HOME': 'cache',
                       'XDG_DATA_HOME': 'data', 'XDG_RUNTIME_DIR': 'runtime'}
GIT_DEFAULTS = ('[user]\n\tname = Test Piece\n\temail = test-piece@localhost\n'
                '[init]\n\tdefaultBranch = main\n[commit]\n\tgpgSign = false\n'
                '[tag]\n\tgpgSign = false\n')


def _digest(value):
    return hashlib.sha256(value).hexdigest()


def _write(path, value):
    temporary = Path(str(path) + '.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    os.replace(temporary, path)


def _without_git_configuration(environment):
    # Repository selection and injected config must not redirect checkout reads
    # or child fixture commands. Explicit fixture identity remains usable.
    return {key: value for key, value in environment.items()
            if not key.startswith('GIT_') or key.startswith(('GIT_AUTHOR_', 'GIT_COMMITTER_'))}


def source_identity(root):
    """Bind Git-tracked and nonignored files; reject source symlinks.

    Non-Git roots support synthetic fixtures only and bind their .py files.
    Neither mode attests external imports, dependencies or arbitrary runtime data.
    """
    root = Path(root).resolve()
    environment = _without_git_configuration(os.environ)
    environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                       GIT_DISCOVERY_ACROSS_FILESYSTEM='1', LC_ALL='C')
    probe = subprocess.run(['git', '-C', str(root), 'rev-parse', '--show-toplevel'],
                           env=environment, capture_output=True, text=True, timeout=10)
    if probe.returncode == 0:
        if Path(probe.stdout.strip()).resolve() != root:
            raise ValueError('source root must be the requested Git checkout root')
        result = subprocess.run(['git', '-C', str(root), 'ls-files', '--cached', '--others',
                                 '--exclude-standard', '-z'], env=environment,
                                capture_output=True, timeout=10)
        if result.returncode:
            raise ValueError('cannot read checkout index: ' + result.stderr.decode(errors='replace').strip())
        names = sorted(set(os.fsdecode(name) for name in result.stdout.split(b'\0') if name))
        head = subprocess.run(['git', '-C', str(root), 'rev-parse', '--verify', 'HEAD'],
                              env=environment, capture_output=True, text=True, timeout=10)
        if head.returncode:
            raise ValueError('cannot resolve checkout HEAD: ' + head.stderr.strip())
        commit = head.stdout.strip()
    else:
        has_git_marker = any(os.path.lexists(parent / '.git') for parent in (root, *root.parents))
        if (has_git_marker or not root.is_dir()
                or not probe.stderr.startswith('fatal: not a git repository (or any of the parent directories): .git')):
            raise ValueError('cannot discover source checkout: ' + probe.stderr.strip())
        if any(path.is_symlink() for path in root.rglob('*')):
            raise ValueError('source symlinks are not supported')
        names = sorted(str(path.relative_to(root)) for path in root.rglob('*.py'))
        commit = None
    digest = hashlib.sha256()
    for name in names:
        path = root / name
        ancestor = root
        for part in Path(name).parts:
            ancestor /= part
            if ancestor.is_symlink():
                raise ValueError('source symlinks are not supported: ' + name)
        if path.is_file():
            value = (b'x\0' if path.stat().st_mode & 0o111 else b'-\0') + path.read_bytes()
        else:
            value = b'missing'
        digest.update(os.fsencode(name) + b'\0' + value + b'\0')
    return {'commit': commit, 'fingerprint': digest.hexdigest()}


def _validate(pieces, jobs, engine):
    if type(jobs) is not int or not 1 <= jobs <= 32:
        raise ValueError('jobs must be an integer from 1 to 32')
    if not isinstance(pieces, list) or not pieces:
        raise ValueError('the plan must contain at least one piece')
    seen = set()
    for piece in pieces:
        if not isinstance(piece, dict) or set(piece) != {
                'id', 'tier', 'selectors', 'timeout_seconds', 'requires_engine'}:
            raise ValueError('invalid piece fields')
        if not isinstance(piece['id'], str) or not re.fullmatch(r'[A-Za-z0-9_-]+', piece['id']):
            raise ValueError('invalid piece id')
        if piece['id'] in seen:
            raise ValueError('duplicate piece id: ' + piece['id'])
        seen.add(piece['id'])
        if piece['tier'] not in ('unit', 'integration', 'component'):
            raise ValueError('E2E and unknown tiers are not enabled by this runner')
        if type(piece['requires_engine']) is not bool or (
                piece['tier'] in ('unit', 'integration') and piece['requires_engine']):
            raise ValueError('invalid engine requirement')
        if piece['requires_engine'] and engine is None:
            raise ValueError('component piece requires an explicit engine path')
        selectors = piece['selectors']
        if not isinstance(selectors, list) or not selectors or any(
                not isinstance(item, str) or not SELECTOR.fullmatch(item) for item in selectors):
            raise ValueError('explicit unittest selectors are required')
        if len(selectors) != len(set(selectors)):
            raise ValueError('duplicate selector')
        if any('test_installed_main_engine' in item or 'EngineIntegration' in item
               or 'test_pinned_unreleased_toolchain_builds_identical_packages' in item
               for item in selectors):
            raise ValueError('whole-gate selectors are not component tests')
        if type(piece['timeout_seconds']) is not int or piece['timeout_seconds'] <= 0:
            raise ValueError('timeout_seconds must be a positive integer')


def _base_environment(root, run_id):
    """Effective inherited settings before child-private paths are assigned."""
    overridden = set(PRIVATE_DIRECTORIES) | {'TMPDIR', 'GIT_CONFIG_GLOBAL', 'PYTHONPYCACHEPREFIX'}
    environment = {key: value for key, value in _without_git_configuration(os.environ).items()
                   if key not in ('CF_AGENT_WORKFLOW', 'CF_MAIN_ARTIFACTS', 'CF_WORKFLOWS_STATE')
                   and key not in overridden
                   and not (key.startswith('CF_') and key.endswith('_ENGINE'))}
    environment.update(PYTHONDONTWRITEBYTECODE='1',
                       PYTHONPATH=os.pathsep.join((str(root / 'tests/unit'), str(root / 'tests/integration'), str(root / 'tests'), str(root))),
                       CF_TEST_PIECE_RUN_ID=run_id, GIT_CONFIG_NOSYSTEM='1')
    return environment


def _interpreter_cache_roots():
    return tuple(sorted({Path(sysconfig.get_path(name)).absolute()
                         for name in ('stdlib', 'platstdlib')}))


def _copy_optional_cache(source, target):
    """Ignore unavailable input; private destination errors remain fatal."""
    try:
        incoming = source.open('rb')
    except OSError:
        return
    complete = created = False
    copied = 0
    with incoming:
        try:
            with target.open('xb') as outgoing:
                created = True
                while True:
                    try:
                        block = incoming.read(min(64 * 1024, MAX_STDLIB_CACHE_BYTES - copied + 1))
                    except OSError:
                        return
                    if not block:
                        break
                    copied += len(block)
                    if copied > MAX_STDLIB_CACHE_BYTES:
                        return
                    outgoing.write(block)
            target.chmod(0o400)
            complete = True
        finally:
            if created and not complete:
                target.unlink(missing_ok=True)


def _seed_interpreter_cache(root, prefix):
    """Copy bounded startup stdlib caches into a private read-only snapshot.

    Source remains uncached. External interpreter contents retain their existing
    trust boundary; this optimization does not establish dependency provenance.
    Site packages are excluded; entries come from normal stdlib cache locations,
    never from an inherited cache prefix. Fixed candidates avoid tree traversal;
    absent, unreadable or oversized optional caches fall back to source.
    """
    libraries = []
    for library in _interpreter_cache_roots():
        try:
            libraries.append((library, library.resolve()))
        except OSError:
            continue
    resolved_libraries = tuple(resolved for _, resolved in libraries)
    suffix = '.' + sys.implementation.cache_tag + '.pyc'
    for library, _ in libraries:
        for relative in STDLIB_CACHE_SOURCES:
            source = library / relative
            name = source.stem + suffix
            cache = source.parent / '__pycache__' / name
            try:
                if not source.is_file() or not cache.is_file():
                    continue
                paths = (source.resolve(), cache.resolve())
            except OSError:
                continue
            if any(path.is_relative_to(root)
                   or any(name in path.parts for name in ('site-packages', 'dist-packages'))
                   or not any(path.is_relative_to(base)
                   for base in resolved_libraries) for path in paths):
                continue
            target = prefix / source.parent.relative_to(source.anchor) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                continue
            _copy_optional_cache(paths[1], target)


def _environment(root, work, piece, engine, run_id):
    environment = _base_environment(root, run_id)
    environment['TMPDIR'] = str(work)
    pycache = work / 'pycache'
    pycache.mkdir()
    _seed_interpreter_cache(root, pycache)
    environment['PYTHONPYCACHEPREFIX'] = str(pycache)
    for key, name in PRIVATE_DIRECTORIES.items():
        directory = work / name
        directory.mkdir(mode=0o700)
        environment[key] = str(directory)
    git_config = work / 'gitconfig'
    git_config.write_text(GIT_DEFAULTS)
    environment['GIT_CONFIG_GLOBAL'] = str(git_config)
    if piece['requires_engine']:
        environment.update({key: str(engine) for key in COMPONENT_ENGINE_ENV})
    return environment


def receipt_context(pieces, jobs=1, *, root=ROOT, engine=None, run_id, fail_fast=False):
    """Return current reusable bindings, without private paths or secret values.

    The engine binding identifies executable bytes; it does not verify provenance.
    Callers must retain the explicit run_id and compare all returned fields.
    """
    if type(fail_fast) is not bool:
        raise ValueError('fail_fast must be a boolean')
    root = Path(root).resolve()
    engine = Path(engine).resolve() if engine else None
    if engine and (not engine.is_file() or not os.access(engine, os.X_OK)):
        raise ValueError('engine must be a recorded executable file')
    _validate(pieces, jobs, engine)
    if not isinstance(run_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', run_id):
        raise ValueError('invalid run_id')
    return {'schema_version': 1, 'run_id': run_id, 'source': source_identity(root),
            'python': {'executable': sys.executable, 'version': sys.version},
            'engine': {'path': str(engine), 'sha256': _digest(engine.read_bytes())} if engine else None,
            'configuration': {'jobs': jobs, 'fail_fast': fail_fast, 'root': str(root),
                'plan_sha256': _digest(json.dumps(pieces, sort_keys=True).encode()),
                'environment_sha256': _digest(json.dumps(_base_environment(root, run_id), sort_keys=True).encode()),
                'git_defaults_sha256': _digest(GIT_DEFAULTS.encode()),
                'python_cache_mode': PYTHON_CACHE_MODE,
                'stdlib_cache_sources': list(STDLIB_CACHE_SOURCES),
                'stdlib_cache_max_bytes': MAX_STDLIB_CACHE_BYTES,
                'stdlib_cache_roots': [str(path) for path in _interpreter_cache_roots()],
                'component_engine_optins': list(COMPONENT_ENGINE_ENV)}}


def _read_log(path):
    with path.open('rb') as log:
        return log.read(MAX_LOG_BYTES).decode(errors='replace')


def _worker(root, selectors, report):
    sys.path[:0] = [str(root / 'tests/unit'), str(root / 'tests/integration'), str(root / 'tests'), str(root)]
    cases, outcomes, errors = [], {}, []
    suite_completed = False
    loader = unittest.TestLoader()

    def flatten(suite):
        for item in suite:
            if isinstance(item, unittest.TestSuite):
                yield from flatten(item)
            else:
                yield item

    for selector in selectors:
        before = len(loader.errors)
        try:
            loaded = list(flatten(loader.loadTestsFromName(selector)))
        except Exception:
            loaded = []
            errors.append({'selector': selector, 'error': traceback.format_exc()[-4096:]})
        if len(loader.errors) != before:
            errors.append({'selector': selector, 'error': loader.errors[-1][-4096:]})
        elif not loaded:
            errors.append({'selector': selector, 'error': 'selector loaded no tests'})
        else:
            cases.extend(loaded)
    ids = [case.id() for case in cases]
    if len(ids) != len(set(ids)):
        errors.append({'selector': None, 'error': 'selectors overlap: duplicate test ids'})
        cases = []
    for case in cases:
        outcomes[case.id()] = {'id': case.id(), 'outcome': 'not_run', 'duration_seconds': 0}

    def save():
        _write(report, {'tests': list(outcomes.values()), 'errors': errors,
                        'suite_completed': suite_completed})

    def failure_frames(error):
        frames = []
        for frame, line in traceback.walk_tb(error[2]):
            try:
                path = Path(frame.f_code.co_filename).resolve().relative_to(root.resolve())
            except (OSError, ValueError, RuntimeError):
                continue
            if path.parts[:1] == ('tests',):
                frames.append({'path': path.as_posix(), 'line': line})
        return frames

    class Result(unittest.TestResult):
        def startTest(self, test):
            super().startTest(test)
            self.started = time.monotonic()
            outcomes[test.id()]['started_monotonic_seconds'] = self.started
            outcomes[test.id()]['outcome'] = 'running'
            save()

        def stopTest(self, test):
            outcomes[test.id()]['duration_seconds'] = time.monotonic() - self.started
            outcomes[test.id()]['finished_monotonic_seconds'] = time.monotonic()
            super().stopTest(test)
            save()

        def record(self, test, outcome, error=None):
            if test.id() not in outcomes:
                errors.append({'selector': test.id(), 'error': self._exc_info_to_string(error, test)
                               [-4096:] if error else outcome})
            elif outcomes[test.id()]['outcome'] in ('running', 'not_run'):
                outcomes[test.id()]['outcome'] = outcome
                if error:
                    outcomes[test.id()]['error'] = self._exc_info_to_string(error, test)[-4096:]
                    outcomes[test.id()]['failure_frames'] = failure_frames(error)
            save()

        def addSuccess(self, test):
            self.record(test, 'passed')

        def addFailure(self, test, error):
            self.record(test, 'failed', error)

        def addError(self, test, error):
            self.record(test, 'error', error)

        def addSkip(self, test, reason):
            if hasattr(test, 'test_case'):
                outcomes[test.test_case.id()].setdefault('subtests', []).append(
                    {'id': test.id(), 'outcome': 'skipped', 'reason': reason})
            test = getattr(test, 'test_case', test)
            self.record(test, 'skipped')
            if test.id() in outcomes:
                outcomes[test.id()]['reason'] = reason
                save()

        def addExpectedFailure(self, test, error):
            self.record(test, 'expected_failure', error)

        def addUnexpectedSuccess(self, test):
            self.record(test, 'unexpected_success')

        def addSubTest(self, test, subtest, error):
            outcome = ('failed' if issubclass(error[0], test.failureException) else 'error') if error else 'passed'
            detail = {'id': subtest.id(), 'outcome': outcome}
            if error:
                detail['error'] = self._exc_info_to_string(error, subtest)[-4096:]
            outcomes[test.id()].setdefault('subtests', []).append(detail)
            if error is not None:
                self.record(test, outcome, error)
            else:
                save()
            super().addSubTest(test, subtest, error)

    save()
    unittest.TestSuite(cases).run(Result())
    suite_completed = True
    save()


def _leader_exited(process):
    """Observe our child without releasing its PID/process-group reservation."""
    if process.returncode is not None:
        raise RuntimeError('worker leader was already reaped; process-group ownership released')
    try:
        return os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    except ChildProcessError as error:
        raise RuntimeError('worker leader ownership lost; refusing process-group access') from error


def _proc_fields(path):
    try:
        return path.read_text().rsplit(') ', 1)[1].split()
    except (FileNotFoundError, ProcessLookupError):
        return None


def _live_descendants(process):
    _leader_exited(process)
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit() or int(entry.name) == process.pid:
            continue
        fields = _proc_fields(entry / 'stat')
        if fields and fields[0] not in ('Z', 'X') and fields[2:4] == [str(process.pid)] * 2:
            return True
    return False


def _signal_owned_group(process, signum):
    _leader_exited(process)
    try:
        os.killpg(process.pid, signum)
    except ProcessLookupError:
        pass


def _stop(process):
    """Keep the leader unreaped through the last group signal, then release it.

    This runner owns reaping its children; an external reaper is unsupported.
    There is no numeric-group fallback if ownership has already been released.
    """
    if process.returncode is not None:
        return
    try:
        _signal_owned_group(process, signal.SIGTERM)
        deadline = time.monotonic() + .25
        while not _leader_exited(process) and time.monotonic() < deadline:
            time.sleep(.01)
    finally:
        _signal_owned_group(process, signal.SIGKILL)
        process.wait(timeout=1)


def run_pieces(pieces, jobs=1, *, root=ROOT, engine=None, run_id=None, fail_fast=False):
    """Execute a trusted validated plan; skips, incomplete suites and timeouts fail."""
    if not sys.platform.startswith('linux') or not hasattr(os, 'WNOWAIT'):
        raise ValueError('safe process-group ownership requires Linux waitid WNOWAIT')
    if signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
        raise ValueError('worker ownership requires the default SIGCHLD handler')
    root = Path(root).resolve()
    engine = Path(engine).resolve() if engine else None
    run_id = run_id or uuid.uuid4().hex
    context = receipt_context(pieces, jobs, root=root, engine=engine, run_id=run_id, fail_fast=fail_fast)
    started = time.monotonic()
    results, pending, active = {}, list(pieces), []

    def stop_pending(piece):
        if fail_fast and pending:
            print('Failed test piece ' + piece['id'] + '; not starting ' + str(len(pending))
                  + ' remaining pieces.', file=sys.stderr, flush=True)
            pending.clear()

    with tempfile.TemporaryDirectory(prefix='cf-piece-run-') as temporary:
        base = Path(temporary)
        try:
            while pending or active:
                while pending and len(active) < jobs:
                    piece = pending.pop(0)
                    work = base / piece['id']
                    work.mkdir()
                    report = work / 'outcomes.json'
                    stdout, stderr = (work / name for name in ('stdout', 'stderr'))
                    output, errors = stdout.open('wb'), stderr.open('wb')
                    environment = _environment(root, work, piece, engine, run_id)
                    argv = [sys.executable, '-B', '-X', 'pycache_prefix=' + environment['PYTHONPYCACHEPREFIX'],
                            str(Path(__file__).resolve()), '--worker',
                            str(root), str(report), json.dumps(piece['selectors'])]
                    try:
                        process = subprocess.Popen(argv, cwd=root, env=environment,
                                                   stdout=output, stderr=errors, start_new_session=True)
                    except OSError as error:
                        output.close()
                        errors.close()
                        results[piece['id']] = {'id': piece['id'], 'tier': piece['tier'],
                            'selectors': piece['selectors'], 'outcome': 'failed',
                            'reason': 'launch_error', 'exit_code': None, 'duration_seconds': 0,
                            'suite_completed': False,
                            'tests': [], 'errors': [{'error': str(error)}],
                            'environment_sha256': _digest(json.dumps(environment, sort_keys=True).encode()),
                            'stdout': '', 'stderr': ''}
                        shutil.rmtree(work)
                        stop_pending(piece)
                        continue
                    active.append({'piece': piece, 'process': process, 'started': time.monotonic(),
                                   'report': report, 'stdout': stdout, 'stderr': stderr,
                                   'handles': (output, errors),
                                   'environment_sha256': _digest(json.dumps(environment, sort_keys=True).encode())})
                for item in list(active):
                    process, piece = item['process'], item['piece']
                    elapsed = time.monotonic() - item['started']
                    reason = None
                    if elapsed >= piece['timeout_seconds']:
                        reason = 'timed_out'
                    if max(item['stdout'].stat().st_size, item['stderr'].stat().st_size) > MAX_LOG_BYTES:
                        reason = 'output_limit'
                    if reason:
                        _stop(process)
                    else:
                        if not _leader_exited(process):
                            continue
                        if _live_descendants(process):
                            reason = 'process_leak'
                        # The /proc scan is diagnostic only: a descendant can
                        # fork during enumeration. Always finish the reserved
                        # group before releasing its leader, even on clean exit.
                        _stop(process)
                    for handle in item['handles']:
                        handle.close()
                    try:
                        data = json.loads(item['report'].read_text())
                    except (OSError, ValueError):
                        data = {'tests': [], 'errors': [{'error': 'worker did not produce a valid report'}]}
                    for test in data['tests']:
                        if ('started_monotonic_seconds' in test
                                and 'finished_monotonic_seconds' not in test):
                            test['duration_seconds'] = max(0, time.monotonic() - test['started_monotonic_seconds'])
                        if test['outcome'] == 'running':
                            test['outcome'] = reason or 'process_error'
                    if data.get('suite_completed') is not True:
                        reason = reason or 'suite_incomplete'
                    passed = (not reason and process.returncode == 0 and not data['errors']
                              and bool(data['tests'])
                              and all(test['outcome'] == 'passed' for test in data['tests']))
                    results[piece['id']] = {'id': piece['id'], 'tier': piece['tier'],
                        'selectors': piece['selectors'], 'outcome': 'passed' if passed else 'failed',
                        'reason': reason, 'exit_code': process.returncode,
                        'suite_completed': data.get('suite_completed') is True,
                        'duration_seconds': time.monotonic() - item['started'],
                        'tests': data['tests'], 'errors': data['errors'],
                        'environment_sha256': item['environment_sha256'],
                        'stdout': _read_log(item['stdout']), 'stderr': _read_log(item['stderr'])}
                    # Outcomes and bounded logs are now in the result. The
                    # owned group has stopped; keeping its private caches and
                    # fixtures until the full catalog ends grows disk use with
                    # every completed piece instead of the active worker count.
                    shutil.rmtree(item['report'].parent)
                    active.remove(item)
                    if not passed:
                        stop_pending(piece)
                if active:
                    time.sleep(0.01)
        finally:
            cleanup_error = None
            for item in active:
                try:
                    _stop(item['process'])
                except BaseException as error:
                    cleanup_error = cleanup_error or error
                finally:
                    for handle in item['handles']:
                        handle.close()
            if cleanup_error:
                raise cleanup_error
    try:
        after = receipt_context(pieces, jobs, root=root, engine=engine, run_id=run_id, fail_fast=fail_fast)
    except (OSError, ValueError):
        after = None
    try:
        source_after = after['source'] if after else source_identity(root)
    except (OSError, ValueError):
        source_after = None
    source_unchanged = context['source'] == source_after
    engine_unchanged = bool(after and context['engine'] == after['engine'])
    test_ids = [test['id'] for result in results.values() for test in result['tests']]
    duplicates = sorted(test_id for test_id, count in Counter(test_ids).items() if count > 1)
    return {**context, 'context_unchanged': context == after,
            'source_unchanged': source_unchanged, 'engine_unchanged': engine_unchanged,
            'duplicate_test_ids': duplicates, 'duration_seconds': time.monotonic() - started,
            # Unstarted pieces have no evidence and cannot satisfy coverage checks.
            'pieces': [results[piece['id']] for piece in pieces if piece['id'] in results],
            'outcome': 'passed' if context == after and not duplicates and all(
                result['outcome'] == 'passed' for result in results.values()) else 'failed'}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == '--worker':
        _, root, report, selectors = argv
        _worker(Path(root), json.loads(selectors), Path(report))
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=1)
    parser.add_argument('--report', type=Path, required=True, help='new JSON file outside the source checkout')
    parser.add_argument('--engine', type=Path)
    parser.add_argument('--run-id')
    parser.add_argument('--fail-fast', action='store_true',
                        help='stop launching pieces after a failure; finish and clean up active pieces')
    args = parser.parse_args(argv)
    try:
        if args.report.resolve().is_relative_to(ROOT.resolve()):
            raise ValueError('report path must be outside the source checkout')
        if args.report.exists():
            raise ValueError('report path already exists')
        plan = json.loads(args.plan.read_text())
        if (not isinstance(plan, dict) or set(plan) != {'schema_version', 'pieces'}
                or type(plan['schema_version']) is not int or plan['schema_version'] != 1):
            raise ValueError('unsupported plan')
        result = run_pieces(plan['pieces'], args.jobs, engine=args.engine, run_id=args.run_id,
                            fail_fast=args.fail_fast)
        descriptor = os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, 'w') as report:
            os.fchmod(report.fileno(), 0o600)
            json.dump(result, report, indent=2)
            report.write('\n')
        return 0 if result['outcome'] == 'passed' else 1
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    sys.exit(main())
