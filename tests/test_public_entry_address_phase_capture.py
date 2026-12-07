"""Capture-only portable proofs. Authentication server/contexts are SCRIPTED, never engine evidence."""
import ast
from contextlib import contextmanager
import copy
import hashlib
import http.server
import importlib.util
import json
import os
from pathlib import Path
import socketserver
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, dk_pr_fix, package
from tests import public_entry_address_phase_fixture as fixture
from tests.test_public_entry_address_image_binding import OwnedHelper
from tests.test_public_entry_address_image import FIXTURE as GH_FIXTURE, stub
from tests import dk_pr_fix as _helpers  # noqa: F401
import action
from prfix import capture, runtime_controls
from prfix.core import STATE_ENV, state_directory


def module():
    spec = importlib.util.spec_from_file_location('phase_capture_under_test', fixture.FIXTURE / 'fixture_phase_capture.py')
    value = importlib.util.module_from_spec(spec); spec.loader.exec_module(value)
    return value


def envelope(operation='invoke', phase='execute'):
    native = operation == 'native_accept'
    return {'protocol': 'action-v1', 'phase': phase,
        'context': {'run_id': 'a' * 32, 'job_id': 'accept' if native else 'action',
            'step_id': 'accepted' if native else 'action', 'iteration': 1,
            'attempt_id': 'b' * 32, 'attempt': 1, 'generation': 1,
            'operation_key': 'c' * 64, 'execution_fingerprint': 'f' * 64,
            'credential_refs': '{"GH_TOKEN":"github_token"}'},
        'runtime_owner': {'run_id': 'd' * 32, 'generation': 1},
        'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'e' * 64},
        'input': {} if native else {'operation': 'alignment_gate', 'payload': {'plan': 'unused'}}}


def identity(value, operation):
    return {'version': 1, 'phase': value['phase'],
        'original_action': {'workflow': 'workflows/native.yml' if operation == 'native_accept' else 'workflows/helper.yml',
            **{k: v for k, v in value['context'].items() if k not in
               ('operation_key', 'execution_fingerprint', 'credential_refs')}},
        'runtime_owner': copy.deepcopy(value['runtime_owner']), 'root_run_id': 'd' * 32,
        'native_plan_identity': '1' * 64,
        'package': {'name': 'cf-workflows', 'version': '0.1.1', 'engine_version': '0.2.15',
            'skill': 'dk-pr-feedback-address', 'workflow': 'workflows/feedback-address.yml',
            'digest': '2' * 64, 'host_digest': '3' * 64},
        'provenance': {'version': 1, 'request_id': 'SCRIPTED-client-proof', 'request_digest': '4' * 64,
            'workspace_digest': '5' * 64, 'source_digest': '6' * 64, 'host_digest': '3' * 64,
            'skill': 'dk-pr-feedback-address', 'native_role': 'codex', 'purpose': 'workflow'}}


class Authentication:
    """Real original Unix RPC client against a finite SCRIPTED peer; no engine authority."""
    def __init__(self, root):
        self.current = None; self.requests = []; self.status = 200; self.delay = 0
        owner = self
        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_POST(self):
                raw = self.rfile.read(int(self.headers['Content-Length']))
                owner.requests.append({'body': json.loads(raw), 'authenticated':
                    self.headers['Authorization'] == 'Bearer ' + 'e' * 64})
                time.sleep(owner.delay)
                self.send_response(owner.status if owner.requests[-1]['authenticated'] else 401)
                self.send_header('Content-Type', 'application/json'); self.end_headers()
                try: self.wfile.write(admission.canonical(owner.current))
                except BrokenPipeError: pass
        self.root = Path(root)
        self.socket_storage = tempfile.TemporaryDirectory(prefix='cf-phase-auth-', dir=os.environ.get('TMPDIR', '/tmp'))
        self.path = Path(self.socket_storage.name) / 'auth.sock'; self.server = Server(str(self.path), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        self.thread.start()
    def close(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(1)
        (self.root / 'scripted-auth-requests.json').write_bytes(admission.canonical(self.requests))
        self.socket_storage.cleanup()
    def rpc(self, descriptor, request, deadline):
        # Fixed test-only socket mapping; the actual original HTTP/RPC implementation runs.
        return runtime_controls._rpc({**descriptor, 'socket': str(self.path)}, request, deadline)


def external_link_identity(raw_identity, parent):
    """Only nlink of exact ancestors above the retained parent is incidental."""
    external_links = {(info.st_dev, info.st_ino): info.st_nlink
                      for path in parent.parents for info in (path.stat(),)}
    def fixture_identity(info):
        value = raw_identity(info)
        key = (info.st_dev, info.st_ino)
        return value[:-1] + (external_links[key],) if key in external_links else value
    return fixture_identity


class PhaseCapture(unittest.TestCase):
    def setUp(self):
        configured = os.environ.get('CF_ADDRESS_PHASE_RAW_ROOT')
        if configured:
            parent = Path(configured)
        else:
            # A private external ancestor makes the deliberate sibling-change
            # controls independent of unrelated agents creating/removing /tmp dirs.
            outer = Path(tempfile.mkdtemp(prefix='cf-phase-', dir=Path(__file__).resolve().parents[2]))
            parent = outer / 'retained-raw'; parent.mkdir(mode=0o700)
            environment = patch.dict(os.environ, {'TMPDIR': str(parent)})
            environment.start(); self.addCleanup(environment.stop)
        print('PHASE_CAPTURE_RAW_PARENT', parent, 'caller_owned' if configured else 'unit_owned', flush=True)
        self.assertEqual(parent, parent.resolve(strict=True))
        self.assertEqual((parent.stat().st_uid, parent.stat().st_mode & 0o777), (os.getuid(), 0o700))
        self.temp = tempfile.TemporaryDirectory(prefix='phase-capture-', dir=parent); self.temp._finalizer.detach()
        self.root = Path(self.temp.name); self.observer = module()
        # Only ancestors outside this fixture's private top-level parent may
        # gain unrelated sibling directories while stat/fstat is in progress.
        # Keep their actual dev/inode/mode/uid, and keep EVERY owned directory's
        # real nlink. The derived observer itself remains completely unchanged.
        self.raw_identity = self.observer.identity
        self.external_ancestors = tuple(parent.parents)
        patch.object(self.observer, 'identity', side_effect=
                     external_link_identity(self.raw_identity, parent)).start()
        self.auth = Authentication(self.root); self.addCleanup(self.auth.close)
        self.addCleanup(patch.stopall)
        patch.object(self.observer, '_rpc', side_effect=self.auth.rpc).start()
        patch.dict(os.environ, {'GH_TOKEN': 'SECRET-GH-CANARY', 'GH_ENTERPRISE_TOKEN': 'SECRET-ENTERPRISE-CANARY'}).start()
        self.namespace = self.root / 'namespace'; self.namespace.mkdir(mode=0o700)
        self.workspace = self.root / 'workspace'; self.workspace.mkdir(mode=0o700)
        patch.dict(os.environ, {STATE_ENV: str(self.namespace)}).start()
        state_directory(self.workspace, create=True)
        self.log = fixture.reserve(self.namespace)

    @contextmanager
    def private_injury_fixture(self):
        # Always create a separate mutation tree INSIDE the authoritative raw
        # fixture. Never mutate a caller's external ancestors, even when the
        # configured raw parent lives directly beneath /tmp or an unwritable dir.
        original = {name: getattr(self, name) for name in
                    ('root', 'workspace', 'namespace', 'log', 'external_ancestors')}
        outer = Path(tempfile.mkdtemp(prefix='private-injury-', dir=self.root))
        parent = outer / 'retained-raw'; parent.mkdir(mode=0o700)
        root = parent / 'owned-root'; root.mkdir(mode=0o700)
        self.root = root
        self.workspace = root / 'workspace'; self.workspace.mkdir(mode=0o700)
        self.namespace = root / 'namespace'; self.namespace.mkdir(mode=0o700)
        self.external_ancestors = tuple(parent.parents)
        try:
            with patch.dict(os.environ, {STATE_ENV: str(self.namespace)}), patch.object(
                    self.observer, 'identity', side_effect=
                    external_link_identity(self.raw_identity, parent)):
                state_directory(self.workspace, create=True)
                self.log = fixture.reserve(self.namespace)
                yield
        finally:
            for name, value in original.items(): setattr(self, name, value)

    @contextmanager
    def real_link_churn(self, ancestor):
        """Change real membership after path stat but before descriptor stat."""
        ancestor = Path(ancestor); before = ancestor.stat(); changes = []
        original_stat = os.stat
        def observed_stat(path, *args, **kwargs):
            info = original_stat(path, *args, **kwargs)
            if ('dir_fd' in kwargs and not changes and
                    (info.st_dev, info.st_ino) == (before.st_dev, before.st_ino)):
                changes.append(Path(tempfile.mkdtemp(prefix='phase-real-sibling-', dir=ancestor)))
            return info
        try:
            with patch.object(self.observer.os, 'stat', side_effect=observed_stat):
                yield changes
            after = ancestor.stat()
            self.assertTrue(changes)
            self.assertNotEqual(before.st_nlink, after.st_nlink)
            self.assertEqual((before.st_dev, before.st_ino, before.st_mode, before.st_uid),
                             (after.st_dev, after.st_ino, after.st_mode, after.st_uid))
        finally:
            for path in changes: path.rmdir()

    def test_external_link_churn_still_refuses_without_fixture_isolation(self):
        with self.private_injury_fixture():
            self.assertEqual(set(self.external_ancestors), set(self.root.parent.parents))
            with self.real_link_churn(self.external_ancestors[0]):
                with patch.object(self.observer, 'identity', self.raw_identity):
                    with self.assertRaises(self.observer.Refused):
                        fd = self.observer.opened(self.log / 'journal.jsonl')
                        os.close(fd)

    def test_external_link_churn_preserves_real_original_command_failure(self):
        with self.private_injury_fixture():
            primary = capture.CommandFailed('gh', 73, b'exact-original-refusal-stdout')
            def failed(op, request, root, provider):
                return capture.run(root, ['gh', 'api', 'fixed-refusal'], b'')
            with self.real_link_churn(self.external_ancestors[0]):
                with patch.object(capture, 'run', side_effect=primary) as original_run:
                    with self.assertRaises(capture.CommandFailed) as raised: self.invoke(failed)
                    self.assertIs(raised.exception, primary); original_run.assert_called_once()
            self.assertEqual(self.rows()[-1]['kind'], 'failed')
            error = [r for r in self.rows() if r['kind'] == 'gh_response' and 'error' in r['data']][-1]
            self.assertEqual(error['data']['error']['code'], 73)
            self.assertEqual(self.cells()[error['data']['error']['stdout']], primary.stdout)
            self.assert_private()

    def test_external_mode_and_inode_changes_are_not_normalized(self):
        with self.private_injury_fixture():
            ancestor = self.external_ancestors[0]
            for injury in ('mode', 'inode'):
                with self.subTest(injury=injury):
                    before = ancestor.stat(); changed = []; saved_stat = os.stat
                    held = ancestor.with_name(ancestor.name + '.held-original')
                    def observed_stat(path, *args, **kwargs):
                        info = saved_stat(path, *args, **kwargs)
                        if ('dir_fd' in kwargs and not changed and
                                (info.st_dev, info.st_ino) == (before.st_dev, before.st_ino)):
                            changed.append(True)
                            if injury == 'mode': ancestor.chmod(0o750)
                            else:
                                ancestor.rename(held); ancestor.mkdir(mode=0o700)
                                # Return the real replacement entry against the
                                # already-held original descriptor.
                                return saved_stat(path, *args, **kwargs)
                        return info
                    original = Mock(return_value={'never': 'reached'})
                    try:
                        with patch.object(self.observer.os, 'stat', side_effect=observed_stat):
                            with self.assertRaises(self.observer.Refused): self.invoke(original)
                        self.assertTrue(changed); original.assert_not_called()
                    finally:
                        if changed:
                            if injury == 'mode': ancestor.chmod(before.st_mode & 0o777)
                            else: ancestor.rmdir(); held.rename(ancestor)

    def test_owned_link_churn_still_refuses_before_original_effect(self):
        with self.private_injury_fixture():
            original = Mock(return_value={'never': 'reached'})
            with self.real_link_churn(self.root):
                with self.assertRaises(self.observer.Refused): self.invoke(original)
            original.assert_not_called()
            # The private parent itself is also owned and is never normalized.
            with self.real_link_churn(self.root.parent):
                with self.assertRaises(self.observer.Refused): self.invoke(original)
            original.assert_not_called()

    def test_configured_raw_parent_never_mutates_external_ancestors(self):
        configured = self.root / 'configured-authoritative'; configured.mkdir(mode=0o700)
        original_metadata = (configured.stat().st_ino, configured.stat().st_mode)
        child = PhaseCapture('test_external_link_churn_still_refuses_without_fixture_isolation')
        with patch.dict(os.environ, {'CF_ADDRESS_PHASE_RAW_ROOT': str(configured)}):
            child.setUp()
        try:
            self.assertEqual(child.root.parent, configured)
            allowed = child.root
            mutations = []
            def guarded(function):
                def call(path, *args, **kwargs):
                    paths = [Path(path)]
                    for value in paths:
                        relative = value.relative_to(allowed)
                        self.assertTrue(relative.parts and relative.parts[0].startswith('private-injury-'))
                    mutations.append(function.__name__)
                    return function(path, *args, **kwargs)
                return call
            original_mkdir, original_chmod = os.mkdir, os.chmod
            original_rename, original_rmdir = os.rename, os.rmdir
            # Guard closures compare the stable original rename, not patched os.rename.
            def rename(source, target, *args, **kwargs):
                for value in (Path(source), Path(target)):
                    relative = value.relative_to(allowed)
                    self.assertTrue(relative.parts and relative.parts[0].startswith('private-injury-'))
                mutations.append('rename'); return original_rename(source, target, *args, **kwargs)
            with patch.object(os, 'mkdir', side_effect=guarded(original_mkdir)), patch.object(
                    os, 'chmod', side_effect=guarded(original_chmod)), patch.object(
                    os, 'rename', side_effect=rename), patch.object(
                    os, 'rmdir', side_effect=guarded(original_rmdir)):
                for name in (
                        'test_external_link_churn_still_refuses_without_fixture_isolation',
                        'test_external_link_churn_preserves_real_original_command_failure',
                        'test_external_mode_and_inode_changes_are_not_normalized',
                        'test_owned_link_churn_still_refuses_before_original_effect'):
                    getattr(child, name)()
            self.assertTrue({'mkdir', 'chmod', 'rename', 'rmdir'} <= set(mutations))
            self.assertEqual((configured.stat().st_ino, configured.stat().st_mode), original_metadata)
        finally:
            child.doCleanups()

    def rows(self):
        return [json.loads(line) for line in (self.log / 'journal.jsonl').read_bytes().splitlines()]

    def cells(self):
        return {p.name: p.read_bytes() for p in (self.log / 'cells').iterdir()}

    def invoke(self, original, request=None, operation='invoke'):
        request = envelope(operation) if request is None else request
        self.auth.current = identity(request, operation)
        return self.observer.observed(original)(operation, request, self.workspace, None)

    def assert_private(self):
        all_bytes = b''.join(p.read_bytes() for p in self.log.rglob('*') if p.is_file())
        for secret in ('e' * 64, 'SECRET-GH-CANARY', 'SECRET-ENTERPRISE-CANARY'):
            self.assertNotIn(secret.encode(), all_bytes)
        self.assertNotIn(b'Authorization', all_bytes)
        self.assertNotIn(b'task_state', all_bytes)
        self.assertLessEqual(sum(p.stat().st_size for p in self.log.rglob('*') if p.is_file()), 4 << 20)
        print('PHASE_CAPTURE_RETAINED', self.root, 'rows', len(self.rows()), 'cells', len(self.cells()), flush=True)

    def test_short_genuine_helper_original_checkpoint_and_native_accept_capture(self):
        root = self.root / 'helper'; root.mkdir(mode=0o700)
        case = self; auth = self.auth; observer = self.observer; saved = []
        original = action.handle; delegate = Mock(wraps=original)
        class Helper(OwnedHelper):
            def command(inner, root, argv, data=None, *, env=None, **bounds):
                if argv[:1] == ['git']:
                    return inner.original_run(root, argv, data, env=env, **bounds)
                case.assertEqual(root, inner.workspace); case.assertEqual(argv[:1], ['gh'])
                if not hasattr(inner, 'gh_descriptor'):
                    inner.gh_descriptor = inner.workspace / '.fixture-observations/scenario.json'
                    inner.gh_descriptor.write_bytes((GH_FIXTURE / 'address-empty-v1.descriptor.json').read_bytes())
                    inner.gh_descriptor.chmod(0o444)
                    inner.gh_log = inner.namespace / 'fixture-observations/gh.jsonl'
                    inner.gh_log.touch(mode=0o600)
                with inner.fixture_writer:
                    return stub.execute(argv[1:], data or b'', descriptor=inner.gh_descriptor,
                                        manifests=GH_FIXTURE, log=inner.gh_log)
            def operation(inner, name, payload):
                inner.number += 1
                operation = 'native_accept' if name == 'native_accept' else 'invoke'
                request = envelope(operation); request['context']['operation_key'] = hashlib.sha256(str(inner.number).encode()).hexdigest()
                request['input'] = payload if operation == 'native_accept' else {'operation': name, 'payload': payload}
                if not (inner.namespace / 'fixture-observations/phase').exists(): fixture.reserve(inner.namespace)
                auth.current = identity(request, operation)
                result = observer.observed(delegate)(operation, request, inner.workspace, inner.provider)
                saved.append((operation, copy.deepcopy(request), copy.deepcopy(result)))
                return result['result']['output']
        helper = Helper(root, self); self.addCleanup(helper.close)
        helper.operation('alignment_gate', {'plan': helper.plan_ref}); claim = helper.claim(0)
        _, request, response = saved[-1]
        for phase in ('bindings', 'validate_checkpoint'):
            current = copy.deepcopy(request); current['phase'] = phase
            if phase == 'validate_checkpoint': current['checkpoint'] = {'result': response['result']}
            auth.current = identity(current, 'invoke')
            result = observer.observed(delegate)('invoke', current, helper.workspace, helper.provider)
            if phase == 'validate_checkpoint': self.assertIs(result['valid'], True)
        report, _ = helper.emit(claim); accepted = helper.accept(claim, report, 0)
        self.assertTrue(accepted['complete']); self.assertFalse(accepted['retry']); self.assertFalse(accepted['checklist'])
        self.assertEqual(delegate.call_count, 7)
        with sqlite3.connect(helper.ledger) as db:
            self.assertEqual(db.execute('SELECT state FROM claims').fetchall(), [('complete',)])
            self.assertEqual(db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0], 1)
        self.log = helper.namespace / 'fixture-observations/phase'
        rows = self.rows(); cells = self.cells()
        self.assertEqual(sum(r['kind'] == 'returned' for r in rows), 7)
        self.assertEqual(sum(r['kind'] == 'authenticated' for r in rows), 7)
        requests = [json.loads(cells[r['data']['request']]) for r in rows if r['kind'] == 'authenticated']
        self.assertEqual(requests[-1]['operation'], 'native_accept')
        self.assertEqual(requests[-1]['request']['input']['claim'], claim['claim'])
        gh = [r for r in rows if r['kind'] == 'gh_request']
        self.assertEqual(len(gh), 57)
        self.assertEqual(len([r for r in rows if r['kind'] == 'gh_response']), 57)
        query_bodies = [json.loads(cells[r['data']['request']])['stdin'] for r in gh]
        self.assertTrue(any(body and 'closingIssuesReferences' in body for body in query_bodies))
        self.assertTrue(all(r['authenticated'] and r['body'] == {'operation': 'get_current_run'} for r in auth.requests))
        self.assert_private()

    def test_identity_refusals_precede_delegate_and_preserve_pending(self):
        value = envelope(); original = Mock(return_value={'valid': True})
        injuries = [lambda x: x.update(phase='execute-foreign'),
            lambda x: x['original_action'].update(workflow='workflows/native.yml'),
            lambda x: x['original_action'].update(run_id='9' * 32),
            lambda x: x['original_action'].update(job_id='foreign'),
            lambda x: x['original_action'].update(step_id='foreign'),
            lambda x: x['original_action'].update(iteration=2),
            lambda x: x['original_action'].update(attempt_id='9' * 32),
            lambda x: x['original_action'].update(attempt=2),
            lambda x: x['original_action'].update(generation=2),
            lambda x: x['runtime_owner'].update(generation=2),
            lambda x: x['package'].update(skill='dk-pr-feedback-reply'),
            lambda x: x['provenance'].update(host_digest='9' * 64)]
        for injury in injuries:
            self.auth.current = identity(value, 'invoke'); injury(self.auth.current)
            with self.subTest(injury=injuries.index(injury)), self.assertRaises(self.observer.Refused):
                self.observer.observed(original)('invoke', value, self.workspace, None)
        for operation in ('invoke', 'native_accept'):
            result = {'same': 'object'}; delegate = Mock(return_value=result)
            with self.subTest(valid_coordinate=operation):
                self.assertIs(self.invoke(delegate, operation=operation), result)
                delegate.assert_called_once()
        original.assert_not_called()
        self.assertEqual(sum(r['kind'] == 'pending' for r in self.rows()), 14)
        self.assertEqual(sum(r['kind'] == 'failed' for r in self.rows()), 12)
        self.assert_private()

    def test_original_run_result_and_primary_error_retained_before_consumer(self):
        output = b'HTTP/1.1 200 OK\r\n\r\n{"ok":true}'
        raw = b'{"query":"literal"}'; seen = []
        def low(root, argv, data=None, **kw):
            self.assertEqual(self.rows()[-1]['kind'], 'gh_request'); seen.append((root, argv, data, kw))
            return output
        original_run = Mock(side_effect=low)
        def original(op, request, root, provider):
            result = capture.run(root, ['gh', 'api', '--hostname', 'github.com', '--method', 'POST', 'graphql'], raw, timeout=1)
            self.assertEqual(self.rows()[-1]['kind'], 'gh_response')
            self.assertIs(result, output)
            return {'result': {'output': {'ok': True}}}
        with patch.object(capture, 'run', original_run):
            result = self.invoke(original)
            self.assertIs(capture.run, original_run)
        original_run.assert_called_once(); self.assertEqual(seen[0][2], raw); self.assertTrue(result['result']['output']['ok'])
        primary = capture.CommandFailed('gh', 73, b'exact-original-refusal-stdout')
        def failed(op, request, root, provider):
            return capture.run(root, ['gh', 'api', 'fixed-refusal'], b'')
        with patch.object(capture, 'run', side_effect=primary) as run:
            with self.assertRaises(capture.CommandFailed) as raised: self.invoke(failed)
            self.assertIs(raised.exception, primary); run.assert_called_once()
        self.assertEqual(self.rows()[-1]['kind'], 'failed')
        error = [r for r in self.rows() if r['kind'] == 'gh_response' and 'error' in r['data']][-1]
        self.assertEqual(error['data']['error']['code'], 73)
        self.assertEqual(self.cells()[error['data']['error']['stdout']], primary.stdout)
        # Diagnostic failure may not replace the identical original primary exception.
        with patch.object(capture, 'run', side_effect=primary), patch.object(self.observer.Journal, 'append', side_effect=
                lambda obj, kind, data: (_ for _ in ()).throw(OSError('SCRIPTED-fsync')) if kind in ('gh_response', 'failed') else None):
            with self.assertRaises(capture.CommandFailed) as raised: self.invoke(failed)
            self.assertIs(raised.exception, primary)
        # Cell/fsync refusal during error capture must also preserve the actual command error.
        actual_cell = self.observer.Journal.cell
        def refusing_cell(journal, raw, secrets):
            if raw == primary.stdout: raise OSError('SCRIPTED-cell-fsync')
            return actual_cell(journal, raw, secrets)
        with patch.object(capture, 'run', side_effect=primary), patch.object(self.observer.Journal, 'cell', refusing_cell):
            with self.assertRaises(capture.CommandFailed) as raised: self.invoke(failed)
            self.assertIs(raised.exception, primary)
        self.assert_private()

    def test_same_size_journal_swap_before_append_refuses_original_completion(self):
        for target_kind in ('returned', 'gh_response'):
            with self.subTest(target_kind=target_kind):
                actual_append, actual_read = self.observer.Journal.append, self.observer.read
                state = {'armed': False, 'swapped': False}
                path = self.log / 'journal.jsonl'; held = self.log / 'original-journal'
                def swapping_read(source, bound=self.observer.BODY):
                    raw = actual_read(source, bound)
                    if Path(source) == path and state['armed'] and not state['swapped']:
                        path.rename(held)
                        with path.open('xb') as stream:
                            os.fchmod(stream.fileno(), 0o600); stream.write(raw)
                            stream.flush(); os.fsync(stream.fileno())
                        self.assertEqual(path.stat().st_size, held.stat().st_size)
                        self.assertNotEqual(path.stat().st_ino, held.stat().st_ino)
                        state['swapped'] = True
                    return raw
                def append(journal, hook, kind, data):
                    if kind == target_kind: state['armed'] = True
                    return actual_append(journal, hook, kind, data)
                def original(op, request, root, provider):
                    if target_kind == 'gh_response':
                        capture.run(root, ['gh', 'api', 'SCRIPTED-fixed'], b'')
                    return {'exact': 'original-result'}
                delegate = Mock(side_effect=original)
                try:
                    with patch.object(self.observer, 'read', side_effect=swapping_read), \
                            patch.object(self.observer.Journal, 'append', append), \
                            patch.object(capture, 'run', return_value=b'exact-original-command-stdout'):
                        with self.assertRaises(self.observer.Refused): self.invoke(delegate)
                    delegate.assert_called_once(); self.assertTrue(state['swapped'])
                finally:
                    if state['swapped']:
                        # Retain BOTH actual inodes' bytes outside the live channel before restoration.
                        (self.root / ('swap-' + target_kind + '-original.jsonl')).write_bytes(held.read_bytes())
                        (self.root / ('swap-' + target_kind + '-replacement.jsonl')).write_bytes(path.read_bytes())
                        path.unlink(); held.rename(path)
        self.assert_private()

    def test_storage_auth_deadline_budget_and_source_materialization(self):
        raw = (package.ROOT / fixture.HELPER).read_bytes()
        derived = fixture.derive(self.root / 'derived')
        changed = {p.relative_to(derived).as_posix() for p in derived.rglob('*') if p.is_file() and
                   (not (package.ROOT / p.relative_to(derived)).exists() or p.read_bytes() != (package.ROOT / p.relative_to(derived)).read_bytes())}
        self.assertEqual(changed, {fixture.HELPER, fixture.OBSERVER, 'closure.json'})
        functions = lambda b: {x.name: ast.dump(x, include_attributes=False) for x in ast.parse(b).body
                              if isinstance(x, ast.FunctionDef)}
        self.assertEqual(functions(raw), functions((derived / fixture.HELPER).read_bytes()))
        self.assertEqual((derived / fixture.HELPER).read_bytes().replace(fixture.INSERT, b''), raw)
        self.assertNotEqual(package.check(derived)['closure_digest'], package.check()['closure_digest'])
        staged = fixture.stage(self.root / 'staged')
        source_record = json.loads((staged / 'host/cf_workflows/source-installation.json').read_bytes())
        self.assertEqual(source_record['files'][fixture.HELPER], hashlib.sha256((derived / fixture.HELPER).read_bytes()).hexdigest())
        with self.assertRaises(ValueError): fixture.derive(derived)
        # The real source hash guard rejects this owned, honestly changed bundle before copy.
        with patch.object(fixture.package, 'ROOT', derived):
            with self.assertRaisesRegex(ValueError, 'original phase source differs'):
                fixture.derive(self.root / 'refused-source')
        self.assertFalse((self.root / 'refused-source').exists())
        delegate = Mock(return_value={'ok': True})
        for injury in ('mode', 'linked', 'budget', 'overflow', 'cell-cap', 'row-cap', 'partial', 'auth-status', 'expired', 'lock'):
            with self.subTest(injury=injury):
                if injury == 'mode':
                    (self.log / 'journal.jsonl').chmod(0o644)
                    with self.assertRaises(self.observer.Refused): self.invoke(delegate)
                    (self.log / 'journal.jsonl').chmod(0o600)
                elif injury == 'linked':
                    target = self.log / 'journal.jsonl'; target.rename(self.log / 'saved'); target.symlink_to(self.log / 'saved')
                    with self.assertRaises((OSError, self.observer.Refused)): self.invoke(delegate)
                    target.unlink(); (self.log / 'saved').rename(target)
                elif injury == 'budget':
                    target = self.log / 'budget.json'; old = target.read_bytes(); target.write_bytes(b'{}')
                    with self.assertRaises(self.observer.Refused): self.invoke(delegate)
                    target.write_bytes(old)
                elif injury == 'overflow':
                    with patch.object(self.observer, 'PHASE_BYTES', 100):
                        with self.assertRaises(self.observer.Refused): self.invoke(delegate)
                elif injury in ('cell-cap', 'row-cap'):
                    bound = 'CELLS' if injury == 'cell-cap' else 'ROWS'
                    with patch.object(self.observer, bound, 0):
                        with self.assertRaises(self.observer.Refused): self.invoke(delegate)
                elif injury == 'partial':
                    target = self.log / 'journal.jsonl'; old = target.read_bytes(); target.write_bytes(old + b'{')
                    with self.assertRaises(self.observer.Refused): self.invoke(delegate)
                    target.write_bytes(old)
                elif injury == 'auth-status':
                    self.auth.status = 401
                    with self.assertRaises(ValueError): self.invoke(delegate)
                    self.auth.status = 200
                elif injury == 'expired':
                    with patch.object(self.observer.time, 'monotonic', side_effect=[0, 3]):
                        with self.assertRaises(ValueError): self.invoke(delegate)
                else:
                    import fcntl
                    with (self.log / 'lock').open('rb') as locked:
                        fcntl.flock(locked.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        with patch.object(self.observer.time, 'monotonic', side_effect=[0, 3]):
                            with self.assertRaises(self.observer.Refused): self.invoke(delegate)
        delegate.assert_not_called(); self.assert_private()
