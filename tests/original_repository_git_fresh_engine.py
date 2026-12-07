"""One fresh original no-PR case; whole chain is observed inside its own end."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from cf_workflows import admission
from tests import original_repository_commit_engine as original
from tests.fixtures.repository_commit import evidence
from tests.fixtures.repository_git_chain import fresh, whole
from tests.fixtures.repository_git_current import binding as current
from tests.fixtures.repository_git_deadline import owned
from tests.iter_completed_observation import database_rows, unchanged
from tests.test_installed_dispatch_engine import snapshot


@unittest.skipUnless(os.environ.get('CF_REPOSITORY_GIT_COMPONENT') == fresh.PROFILE and
                     os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_MAIN_CONTROLLER'),
                     'requires coordinator-approved fresh exact-F4 Git chain case')
class FreshRepositoryGit(unittest.TestCase):
    command = original.RepositoryCommitEngine.command
    workspace = original.RepositoryCommitEngine.workspace
    start_controller = original.RepositoryCommitEngine.start_controller
    stop_controller = original.RepositoryCommitEngine.stop_controller

    def setUp(self):
        self.fresh_binding, receipt, artifacts, self.runner = fresh.inputs(os.environ)
        with patch.dict(os.environ, {'CF_REPOSITORY_COMMIT_ARTIFACTS': str(artifacts)}), \
                patch.object(original, 'binding', current):
            original.RepositoryCommitEngine.setUp(self)
        self.fault_attempted = False

    def installed(self, host):
        with patch.object(original, 'binding', current):
            return original.RepositoryCommitEngine.installed(self, host)

    def dispatch(self, installed, workspace, request_id, entry, deadline):
        result = original.RepositoryCommitEngine.dispatch(self, installed, workspace, request_id, entry, deadline)
        if (not self.fault_attempted and result.get('status') == 'complete' and
                result.get('engine_status', {}).get('terminal') and result['engine_status']['succeeded']):
            self.fault_attempted = True
            self.completed_git_fault(installed, workspace, request_id, entry, deadline, result)
        return result

    def completed_git_fault(self, installed, workspace, request_id, entry, deadline, complete):
        root = complete['run_id']; original_end_ns = int(deadline * 1e9)
        first_deadline = dict(self.first_deadline)
        fresh.durable_unchanged(first_deadline, self.first_deadline, original_end_ns=original_end_ns)
        family_before, _ = database_rows(workspace / '.agent-workflow/state.db')
        fresh.completed_family(family_before, root=root, first_deadline=first_deadline)
        key = admission.digest({'workspace': str(workspace), 'request_id': request_id, 'skill': entry})
        retained = Path(self.environment['XDG_STATE_HOME']) / 'cf-workflows/installed-sessions' / key
        reservation = retained / 'workflows' / (key + '.json')
        saved = json.loads(reservation.read_bytes())
        self.assertIs(saved['attempted'], True)
        self.assertEqual(saved['binding']['scope']['skill'], 'dk-commit-message')
        reader = Path(saved['workflow']['intent']['derived_root']) / 'workflows/helpers/repository_drafting_read.py'
        spec = json.loads((self.base / 'repository codex.json').read_bytes())
        state = Path(spec['state']); helper_log = Path(spec['log'])
        request_file = self.base / 'original request.json'
        native_log = workspace / '.git/cf-fixture/native.jsonl'
        protected_inputs = {p: p.read_bytes() for p in (reservation, request_file, helper_log, native_log)}
        package_before, state_before = snapshot(installed), snapshot(state)
        (self.base / 'before original Git fault family.json').write_text(json.dumps(evidence.family(family_before), indent=2) + '\n')
        (self.base / 'before original Git fault inputs.json').write_text(json.dumps({
            'root': root, 'durable_first_deadline': first_deadline, 'original_end_ns': original_end_ns,
            'saved_reservation': saved, 'reader': str(reader), 'reader_sha256': hashlib.sha256(reader.read_bytes()).hexdigest(),
            'package_snapshot': package_before, 'state_snapshot': state_before,
            'protected_input_sha256': {str(p): hashlib.sha256(raw).hexdigest() for p, raw in protected_inputs.items()},
            'monotonic_ns': owned.now()}, indent=2) + '\n')
        protected = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        protected_fd = owned.pidfd(protected.pid)
        process = observer = own_fd = None
        launch_ns = None
        failure_disposal = False
        try:
            with owned.index_fifo(workspace) as index:
                end_ns = fresh.observation_end(first_deadline, now_ns=owned.now())
                argv = [self.cli, 'plugin', 'dispatch', '--plugin-root', str(installed), '--workspace', str(workspace),
                    '--request-id', request_id, '--request-file', str(request_file),
                    '--caller-end-monotonic-ns', str(end_ns), entry]
                launch_ns = owned.now()
                (self.base / 'same original Git fault launch.json').write_text(json.dumps({
                    'argv': argv, 'caller_end_ns': end_ns, 'original_end_ns': original_end_ns,
                    'launch_ns': launch_ns, 'request_sha256': hashlib.sha256(request_file.read_bytes()).hexdigest()}, indent=2))
                process = subprocess.Popen(argv, cwd=workspace, env=self.environment, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, start_new_session=True)
                own_fd = owned.pidfd(process.pid)
                observer = whole.Whole(process, argv, cli=self.cli, python=sys.executable, runner=self.runner,
                    end_ns=end_ns, reader=reader, repository=workspace)
                observer.start()
                try:
                    stdout, stderr = process.communicate(timeout=max(0, (end_ns - owned.now()) / 1e9))
                except subprocess.TimeoutExpired as error:
                    (self.base / 'same original Git fault command.json').write_text(json.dumps({
                        'argv': argv, 'timeout': True, 'stdout': (error.stdout or b'').decode(errors='replace'),
                        'stderr': (error.stderr or b'').decode(errors='replace'), 'caller_end_ns': end_ns,
                        'original_end_ns': original_end_ns, 'launch_ns': launch_ns,
                        'response_ns': owned.now(), 'child_milestones': list(observer.milestones)}, indent=2))
                    raise
                (self.base / 'same original Git fault command.json').write_text(json.dumps({
                    'argv': argv, 'returncode': process.returncode, 'stdout': stdout.decode(), 'stderr': stderr.decode(),
                    'caller_end_ns': end_ns, 'original_end_ns': original_end_ns,
                    'launch_ns': launch_ns, 'response_ns': owned.now(),
                    'child_milestones': list(observer.milestones)}, indent=2))
                self.assertEqual(process.returncode, 0, stdout + stderr)
                self.assertEqual(json.loads(stdout), {'status': 'blocked', 'error': {
                    'path': 'installed_workflow', 'message': 'original caller end reached while reading original draft'}})
                facts = observer.finish()
                self.assertFalse(owned.exited(protected_fd)); self.assertIsNone(protected.poll())
            family_after, _ = database_rows(workspace / '.agent-workflow/state.db')
            unchanged(family_before, family_after)
            self.assertEqual(snapshot(state), state_before)
            self.assertEqual(snapshot(installed), package_before)
            self.assertEqual({p: p.read_bytes() for p in protected_inputs}, protected_inputs)
            with closing(sqlite3.connect((workspace / '.agent-workflow/state.db').as_uri() + '?mode=ro', uri=True)) as db:
                current = json.loads(db.execute('SELECT snapshot FROM runs WHERE id=?', (root,)).fetchone()[0])['caller_deadline']
            fresh.durable_unchanged(first_deadline, current, original_end_ns=original_end_ns)
            self.assertFalse(self.forbidden.exists())
            self.git_fault = {'root': root, 'request_id': request_id, 'durable_first_deadline': first_deadline,
                'original_end_ns': original_end_ns, 'local_observation_end_ns': end_ns, 'index': index,
                'observation': facts, 'same_original_attempt': True, 'full_family_unchanged': True,
                'helper_native_reservation_request_unchanged': True, 'suite_and_package_unchanged': True}
            evidence.write_report(self.base / 'same original Git fault qualification.json', self.git_fault,
                                  family_before=family_before, family_after=family_after)
        finally:
            if observer is not None:
                observer.stop.set()
                if observer.thread.ident is not None:
                    observer.thread.join(1)
                observer.milestone('observation-stopped', 'chain', None)
                (self.base / 'same original Git fault observation.json').write_text(json.dumps({
                    'rows': observer.rows, 'errors': observer.errors, 'simultaneous': observer.simultaneous,
                    'pidfds_exited': {kind: owned.exited(fd) for kind, fd in observer.handles.items()},
                    'observed_end_ns': owned.now(), 'observer_sent_signals': False,
                    'child_milestones': list(observer.milestones), 'launch_ns': launch_ns,
                    'per_rpc_timing_observed': False, 'protected_foreign_alive_before_disposal':
                        not owned.exited(protected_fd) and protected.poll() is None}, indent=2))
            # Failure-only disposal, never acceptance evidence or a renewed deadline.
            if process is not None and process.poll() is None:
                failure_disposal = True
                if own_fd is not None and not owned.exited(own_fd):
                    owned._syscall(424, __import__('ctypes').c_int(own_fd), __import__('ctypes').c_int(9),
                        __import__('ctypes').c_void_p(), __import__('ctypes').c_uint(0))
                process.wait(timeout=1)
            (self.base / 'same original Git fault cleanup.json').write_text(json.dumps({
                'failure_only_cli_disposal': failure_disposal,
                'cli_actual_rc': process.returncode if process is not None else None,
                'observed_ns': owned.now(), 'not_acceptance_evidence': True,
                'captured_coordinates_now': {kind: owned.identity(row[0]) for kind, row in observer.rows.items()
                    if kind != 'owner'} if observer is not None else {},
                'pidfds_exited': {kind: owned.exited(fd) for kind, fd in observer.handles.items()}
                    if observer is not None else {}}, indent=2))
            # Retain a real post-observation snapshot even after a failed local
            # end. It is diagnostic history, never evidence of on-time cleanup.
            try:
                retained_after, _ = database_rows(workspace / '.agent-workflow/state.db')
                (self.base / 'after original Git fault family.json').write_text(
                    json.dumps(evidence.family(retained_after), indent=2) + '\n')
                (self.base / 'after original Git fault inputs.json').write_text(json.dumps({
                    'root': root, 'monotonic_ns': owned.now(),
                    'post_observation_diagnostic_only': True, 'not_on_time_cleanup_credit': True,
                    'state_snapshot': snapshot(state), 'package_snapshot': snapshot(installed),
                    'protected_input_sha256': {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in protected_inputs}}, indent=2) + '\n')
            except (OSError, ValueError, sqlite3.Error) as diagnostic_error:
                (self.base / 'after original Git fault diagnostic failure.json').write_text(json.dumps({
                    'category': type(diagnostic_error).__name__, 'not_acceptance_evidence': True}))
            if observer is not None: observer.close()
            if own_fd is not None: os.close(own_fd)
            os.close(protected_fd)
            if protected.poll() is None: protected.terminate()
            protected.wait(timeout=1)

    def test_codex_original_completed_reader_git_same_call_then_original_recovery(self):
        original.RepositoryCommitEngine.test_codex_commit_original_root_reentry_restart_restore(self)
        self.assertTrue(self.fault_attempted)
        self.assertTrue(self.git_fault['same_original_attempt'])
        report = self.base / 'qualification dk-commit-message codex.json'
        self.assertEqual(json.loads(report.read_bytes())['root'], self.git_fault['root'])
        (self.base / 'fresh Git chain qualification.json').write_text(json.dumps({
            'version': 1, 'scope': 'actual generated Codex no-PR commit with simultaneous same-call reader/Git deadline fault',
            'original_case_report_sha256': hashlib.sha256(report.read_bytes()).hexdigest(),
            'git_fault_report_sha256': hashlib.sha256((self.base / 'same original Git fault qualification.json').read_bytes()).hexdigest(),
            'root': self.git_fault['root'], 'one_native_eight_helpers': True,
            'original_warm_cold_and_suite_only_restore': True, 'engine_total_loss_qualified': False,
            'live_provider_or_github_qualified': False, 'production_container_grandchild_qualified': False}, indent=2))
