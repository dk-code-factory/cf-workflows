"""Retained issue Walk with genuine compiler/Record/protocol APIs, scripted original-owner RPC only."""
import copy
import json
import multiprocessing
import os
from pathlib import Path
from unittest.mock import patch

from test_dk_pr_review_findings import Fixture
import test_issue_alternatives_prepare as compiler_tests
from test_dk_pr_fix_alternatives import SCRIPT, comparison, manual
import action
from prfix import alignment, alternatives, issue_alternatives as issue, runtime_controls
from prfix.core import Ledger, artifact, digest, ledger_path, read_artifact, state_directory

EXECUTION = 'e' * 64


class RetainedFixture(Fixture):
    request = compiler_tests.IssueCompiler.request
    controls = compiler_tests.IssueCompiler.controls
    snapshot = compiler_tests.IssueCompiler.snapshot
    call = compiler_tests.IssueCompiler.call

    def setUp(self):
        super().setUp()
        compiled = self.call(self.snapshot(self.request()), execution=EXECUTION)['result']['output']
        self.reference = compiled['plan']
        self.plan = read_artifact(self.root, self.reference)
        self.task = alternatives.occurrence(self.plan)['id']
        self.context = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
            'attempt_id': 'attempt', 'attempt': 1, 'generation': 1, 'execution_fingerprint': EXECUTION}
        self.current = {'version': 1, 'phase': 'execute',
            'original_action': {'workflow': 'workflows/helper.yml', **{k: v for k, v in self.context.items()
                if k != 'execution_fingerprint'}}, 'runtime_owner': {'run_id': 'b' * 32, 'generation': 2},
            'root_run_id': 'c' * 32, 'native_plan_identity': 'd' * 64,
            'package': {'name': 'cf-workflows', 'version': 'fixture', 'engine_version': 'fixture',
                'skill': 'dk-issue-alternatives', 'workflow': 'workflows/issue-alternatives.yml',
                'digest': '1' * 64, 'host_digest': '2' * 64},
            'provenance': {'version': 1, 'request_id': 'scripted-original-reservation',
                'request_digest': '3' * 64, 'workspace_digest': '4' * 64, 'source_digest': '5' * 64,
                'host_digest': '2' * 64, 'skill': 'dk-issue-alternatives', 'purpose': 'workflow'}}
        self.owner = {'version': 1, 'kind': 'issue-alternatives-original-owner',
            'plan': self.plan['fingerprint'], 'repository': self.plan['repository'],
            'request': digest(self.plan['issue_request']), 'logical_run': self.plan['logical_run'],
            'occurrence': self.task, 'execution_fingerprint': EXECUTION,
            **{k: copy.deepcopy(self.current[k]) for k in ('root_run_id', 'native_plan_identity', 'package', 'provenance')}}
        self.calls = 0
        self.native = 0
        self.rpc_calls = 0

    def stage(self):
        # This is the explicitly scripted, independently held reservation producer, never accepted SQL/report data.
        with Ledger(self.root, self.plan['logical_run'], None) as ledger:
            reference = artifact(self.root, self.owner)
            with ledger.transaction():
                ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',
                    (digest(['issue_original_owner', self.plan['fingerprint']]), 'issue_original_owner',
                     digest(self.owner), 'complete', reference))

    def invoke(self, operation, *, key=None, phase='execute', checkpoint=None, **inputs):
        self.calls += 1
        context = {**self.context, 'operation_key': key or 'operation-' + str(self.calls)}
        request = {'protocol': 'action-v1', 'phase': phase, 'context': context,
            'runtime_owner': self.current['runtime_owner'],
            'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'f' * 64},
            'input': {'operation': operation, 'payload': {'plan': self.reference, 'task': self.task, **inputs}}}
        if checkpoint is not None:
            request['checkpoint'] = {'result': checkpoint}
        def rpc(descriptor, query, deadline):
            self.rpc_calls += 1
            self.assertEqual(query, {'operation': 'get_current_run'})
            return {**copy.deepcopy(self.current), 'phase': phase}
        with patch.object(action, 'GitHub', side_effect=AssertionError('PR provider forbidden')), \
                patch.object(runtime_controls, '_rpc', side_effect=rpc):
            return action.handle('invoke', request, self.root)

    def start(self):
        # First invoke on OLD must reach the actual compiler-only guard, not fail fixture setup.
        try:
            result = self.invoke('alternatives_next', key='first')
        except ValueError as error:
            print('F11_EXECUTION_CAUSAL ' + json.dumps({'type': type(error).__name__, 'message': str(error),
                'plan': self.plan['kind'], 'pr': self.plan['pr']}), flush=True)
            raise
        return result

    def drive(self, *, manual_gate=False):
        script = dict(SCRIPT)
        def issue_comparison(task):
            value = comparison(task)
            value['solutions'] = [s for s in value['solutions'] if s['kind'] != 'pr']
            return value
        script['comparison'] = issue_comparison
        if manual_gate:
            script['selection'] = lambda task: manual(task) if task['context']['user_choice'] else {
                'mode': 'auto', 'choice': None, 'confident': False, 'sensitivity': 'User choice required.',
                'evidence': ['git:code.py']}
        for _ in range(40):
            step = self.invoke('alternatives_next')['result']['output']
            if step['settled']:
                self.assertEqual(step['status'], 'complete', step)
                return step
            if step['ask']:
                self.invoke('alternatives_answer', evidence_id=step['evidence_id'], answer='smallest',
                    answer_id='user-answer', gate_id='original-gate')
                continue
            self.native += 1
            task = step['task_input']
            accepted = self.invoke('alternatives_accept', claim=step['claim'], status='succeeded',
                agent='agent_' + format(self.native, '032x'),
                report={'stage': step['stage'], 'result': json.dumps(script[task['mode']](task))})['result']['output']
            self.assertTrue(accepted['accepted'], accepted)
        self.fail('original full Walk did not settle')

    def terminal(self):
        self.drive()
        return self.invoke('alternatives_status', key='terminal')['result']

    def scratch(self):
        return state_directory(self.root) / 'issue-assessments' / digest(self.owner)


class IssueWalk(RetainedFixture):
    def test_full_walk_retains_all_results_before_disposition_and_exact_replay(self):
        # Staging follows the OLD compiler guard so this same test has a genuine original causal refusal.
        self.stage()
        self.start()
        first = self.invoke('alternatives_next', key='admitted')['result']
        self.assertTrue(first['output']['invoke'])
        replay = self.invoke('alternatives_next', key='admitted')['result']
        self.assertEqual(first, replay)
        settled = self.drive()
        self.assertEqual(self.native, 5)
        self.assertEqual(settled['outcome']['selections']['whole']['choice'], 'smallest')
        status = self.invoke('alternatives_status', key='terminal')['result']
        terminal = read_artifact(self.root, status['output']['terminal'])
        self.assertTrue(status['output']['complete'])
        self.assertEqual((terminal['persisted'], terminal['ready'], terminal['clean_review'], terminal['publication']),
                         (False, False, False, False))
        self.assertEqual(len(terminal['attempts']), 5)
        for reference in terminal['attempts']:
            self.assertIsNotNone(read_artifact(self.root, reference)['result'])
        before = self.rpc_calls
        for phase in ('reconcile', 'validate_checkpoint'):
            observed = self.invoke('alternatives_status', key='terminal', phase=phase, checkpoint=status)
            self.assertTrue(observed.get('valid', observed.get('outcome') == 'completed'))
        self.assertGreater(self.rpc_calls, before)
        disposed = self.invoke('issue_alternatives_dispose', key='dispose', status=status['evidence']['artifact'])['result']
        self.assertTrue(disposed['output']['disposed'])
        self.assertFalse(self.scratch().exists())
        self.assertEqual(self.invoke('issue_alternatives_dispose', key='dispose',
            status=status['evidence']['artifact'])['result'], disposed)
        self.assertEqual(self.invoke('alternatives_status', key='terminal')['result'], status)
        with self.assertRaisesRegex(ValueError, 'dispos'):
            self.invoke('alternatives_next', key='new-after-dispose')
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            for table in ('groups', 'claims', 'accepted_reports'):
                self.assertEqual(ledger.db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)
        print('F11_EXECUTION_CAUSAL ' + json.dumps({'stages': self.native, 'disposed': True,
            'scope': 'pure scripted original-owner/native boundary; no public qualification'}), flush=True)

    def test_manual_gate_same_root_claim_resume_and_unresolved_key_hold(self):
        controls = self.controls()
        controls['settings']['alternatives']['options'] = {'selection': {'mode': 'manual'}}
        result = self.call(self.snapshot(self.request(instructions='Manual complete issue.')), controls,
                           execution=EXECUTION, key='manual')['result']['output']
        self.reference = result['plan']; self.plan = read_artifact(self.root, self.reference)
        self.task = alternatives.occurrence(self.plan)['id']
        self.owner.update(plan=self.plan['fingerprint'], request=digest(self.plan['issue_request']),
                          logical_run=self.plan['logical_run'], occurrence=self.task)
        self.stage()
        first = self.invoke('alternatives_next', key='claim')['result']['output']
        self.assertEqual(self.invoke('alternatives_next')['result']['output']['claim'], first['claim'])
        self.drive(manual_gate=True)
        status = self.invoke('alternatives_status')['result']['output']
        self.assertTrue(status['complete'])
        with patch.object(alternatives, 'next_step', side_effect=OSError('lost helper effect')):
            with self.assertRaisesRegex(OSError, 'lost helper'):
                self.invoke('alternatives_next', key='lost')
        with patch.object(alignment, 'Ledger', side_effect=AssertionError('read phase opened writable assessment')):
            observed = self.invoke('alternatives_next', key='lost', phase='reconcile')
            self.assertFalse(self.invoke('alternatives_next', key='lost', phase='validate_checkpoint', checkpoint={})['valid'])
        self.assertEqual(observed['outcome'], 'unknown')
        with self.assertRaisesRegex(ValueError, 'unresolved'):
            self.invoke('alternatives_next', key='lost')


class IssueAuthority(RetainedFixture):
    def test_closed_owner_and_current_identity_refuse_before_scratch(self):
        with self.assertRaisesRegex(ValueError, 'original.owner'):
            self.invoke('alternatives_next')
        self.stage()
        original = copy.deepcopy(self.current)
        variants = [('root_run_id', '0' * 32), ('native_plan_identity', '0' * 64),
            ('package', {**original['package'], 'digest': '0' * 64}),
            ('provenance', {**original['provenance'], 'source_digest': '0' * 64}),
            ('version', 2), ('original_action', {**original['original_action'], 'step_id': 'foreign'}),
            ('package', {**original['package'], 'name': 'foreign'}),
            ('provenance', {**original['provenance'], 'request_id': 'other'})]
        for key, value in variants:
            self.current = {**copy.deepcopy(original), key: value}
            with self.subTest(identity=key), self.assertRaises(ValueError):
                self.invoke('alternatives_next')
            self.assertFalse(self.scratch().exists())
        self.current = original
        with Ledger(self.root, self.plan['logical_run'], None) as ledger:
            row = dict(ledger.db.execute("SELECT * FROM operations WHERE kind='issue_original_owner'").fetchone())
            with ledger.transaction():
                ledger.db.execute("UPDATE operations SET state='uncertain' WHERE id=?", (row['id'],))
        with self.assertRaisesRegex(ValueError, 'original owner'):
            self.invoke('alternatives_next')
        with Ledger(self.root, self.plan['logical_run'], None) as ledger:
            with ledger.transaction():
                ledger.db.execute("UPDATE operations SET state='complete' WHERE id=?", (row['id'],))
        for operation in ('claim', 'native_accept', 'completion', 'ci', 'decisions_status', 'publication_execute', 'continue'):
            with self.subTest(operation=operation), self.assertRaisesRegex(ValueError, 'closed issue'):
                self.invoke(operation)
            self.assertFalse(self.scratch().exists())

    def test_source_native_contract_and_unsafe_scratch_preserve_evidence(self):
        self.stage()
        first = self.invoke('alternatives_next')['result']['output']
        self.assertTrue(first['invoke'])
        for name in ('.owner', '.lock'):
            path = self.scratch() / name; path.write_text('foreign')
            with self.subTest(path=name), self.assertRaisesRegex(ValueError, 'unexpected'):
                self.invoke('alternatives_next')
            self.assertEqual(path.read_text(), 'foreign'); path.unlink()
        accepted = self.invoke('alternatives_accept', claim=first['claim'], status='succeeded', agent='session',
            report={'stage': 'inventory', 'result': '{}'})['result']['output']
        self.assertTrue(accepted['accepted'])  # The original nonpersisted Walk advances its bounded retry.
        with alignment.Records.open(self.scratch() / 'issue.alignment.sqlite', logical_run='issue',
                pr_url=None, scope='whole-problem', _subject='repository:' + self.plan['repository']) as reader:
            self.assertEqual([r['state'] for r in reader.history('assessment')], ['superseded', 'claimed'])
            self.assertIsNone(reader.latest('assessment'))
        (self.root / 'AGENTS.md').write_text('drift\n')
        with self.assertRaisesRegex(ValueError, 'local issue capture changed'):
            self.invoke('alternatives_next')


    def test_completed_replay_revalidates_plan_and_original_owner_after_gate_and_read(self):
        from contextlib import contextmanager
        from prfix import core
        self.stage()
        saved = self.invoke('alternatives_next', key='cached')['result']
        original_owner = copy.deepcopy(self.current)
        guidance = (self.root / 'AGENTS.md').read_bytes()
        real_transaction = core.Ledger.transaction
        real_retained = issue._retained
        real_ledger = core.Ledger
        cases = [(phase, seam, injury) for phase, seam in
            [('execute', 'gate'), ('execute', 'read'), ('reconcile', 'read'), ('validate_checkpoint', 'read')]
            for injury in ('root', 'generation', 'guidance')]
        for phase, seam, injury in cases:
            self.current = copy.deepcopy(original_owner)
            (self.root / 'AGENTS.md').write_bytes(guidance)
            fired, opened = [], []
            def change():
                if fired:
                    return
                fired.append(True)
                if injury == 'root':
                    self.current['root_run_id'] = '0' * 32
                elif injury == 'generation':
                    original_envelope_owner = self.current['runtime_owner']
                    self.current['runtime_owner'] = {**self.current['runtime_owner'],
                        'generation': self.current['runtime_owner']['generation'] + 1}
                    self.assertEqual(original_envelope_owner, original_owner['runtime_owner'])
                    self.assertNotEqual(original_envelope_owner['generation'], self.current['runtime_owner']['generation'])
                else:
                    (self.root / 'AGENTS.md').write_bytes(b'Changed during retained replay.\n')
            @contextmanager
            def transaction(ledger):
                with real_transaction(ledger) as db:
                    if seam == 'gate':
                        change()  # Actual BEGIN IMMEDIATE has returned; old earlier proof is now stale.
                    yield db
            def retained(*args, **kwargs):
                value = real_retained(*args, **kwargs)
                if seam == 'read':
                    change()  # Preserve real immutable read/return; only the low-level proof/source drifts.
                return value
            def ledger(*args, **kwargs):
                opened.append(kwargs.get('read_only', False))
                return real_ledger(*args, **kwargs)
            with self.subTest(phase=phase, seam=seam, injury=injury):
                try:
                    with patch.object(core.Ledger, 'transaction', transaction), \
                            patch.object(issue, '_retained', side_effect=retained), \
                            patch.object(alignment, 'Ledger', side_effect=AssertionError('replay opened writable assessment')):
                        if phase == 'execute':
                            with self.assertRaises(ValueError):
                                self.invoke('alternatives_next', key='cached', phase=phase, checkpoint=saved)
                        else:
                            with patch.object(core, 'Ledger', side_effect=ledger):
                                with self.assertRaises(ValueError):
                                    self.invoke('alternatives_next', key='cached', phase=phase, checkpoint=saved)
                    self.assertEqual(fired, [True])
                    if phase != 'execute':
                        self.assertEqual(opened, [True, True, True])
                finally:
                    self.current = copy.deepcopy(original_owner)
                    (self.root / 'AGENTS.md').write_bytes(guidance)
        self.assertEqual(self.invoke('alternatives_next', key='cached')['result'], saved)
        self.assertEqual(self.invoke('alternatives_next', key='cached', phase='reconcile')['result'], saved)
        self.assertTrue(self.invoke('alternatives_next', key='cached', phase='validate_checkpoint', checkpoint=saved)['valid'])


class IssueDisposition(RetainedFixture):
    def test_status_closure_and_partial_disposal_same_intent_only(self):
        self.stage()
        with self.assertRaises(ValueError):
            self.invoke('issue_alternatives_dispose', key='uncommitted', status=artifact(self.root, {'complete': True}))
        self.assertFalse(self.scratch().exists())
        status = self.terminal()
        for number, name in enumerate(('.owner', '.lock', 'unknown', 'issue.alignment.sqlite-extra')):
            extra = self.scratch() / name; extra.write_text('foreign')
            with self.subTest(unlisted=name), self.assertRaisesRegex(ValueError, 'unexpected'):
                self.invoke('issue_alternatives_dispose', key='bad-' + str(number), status=status['evidence']['artifact'])
            self.assertEqual(extra.read_text(), 'foreign'); extra.unlink()
        database = self.scratch() / 'issue.alignment.sqlite'
        database.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'unsafe issue assessment'):
            self.invoke('issue_alternatives_dispose', key='wrong-mode', status=status['evidence']['artifact'])
        database.chmod(0o600)
        link = self.root.parent / 'owned-test-hardlink'; os.link(database, link)
        try:
            with self.assertRaisesRegex(ValueError, 'unsafe issue assessment'):
                self.invoke('issue_alternatives_dispose', key='hardlink', status=status['evidence']['artifact'])
        finally:
            link.unlink()
        output = self.invoke('issue_alternatives_dispose', key='dispose', status=status['evidence']['artifact'])['result']['output']
        self.assertTrue(output['disposed'])
        from cf_workflows import recovery
        self.assertEqual(recovery.check_store(ledger_path(state_directory(self.root), self.plan['logical_run']), 'run'), 3)
        import shutil
        home = self.root.parent / 'recovery-home'
        namespace = home / recovery.SUITE_DIR / 'repositories' / ('0' * 32)
        namespace.parent.mkdir(parents=True, mode=0o700)
        shutil.copytree(state_directory(self.root), namespace)
        backup = self.root.parent / 'terminal-backup'
        recovery.backup(home, backup)
        recovery.verify(backup)

    def test_canonical_gate_waiter_and_prepared_fence_prevent_scratch_reopen(self):
        self.stage()
        status = self.terminal()
        real = os.unlink
        def fail_once(name, *args, **kw):
            if name == 'issue.alignment.sqlite':
                real(name, *args, **kw)
                raise OSError('after exact unlink')
            return real(name, *args, **kw)
        with patch.object(issue.os, 'unlink', side_effect=fail_once):
            with self.assertRaisesRegex(OSError, 'after exact unlink'):
                self.invoke('issue_alternatives_dispose', key='dispose', status=status['evidence']['artifact'])
        with self.assertRaisesRegex(ValueError, 'dispos'):
            self.invoke('alternatives_next', key='waiter')
        with self.assertRaisesRegex(ValueError, 'another original intent'):
            self.invoke('issue_alternatives_dispose', key='foreign-intent', status=status['evidence']['artifact'])
        replacement = self.scratch() / 'issue.alignment.sqlite'; replacement.write_bytes(b'foreign')
        replacement.chmod(0o600)
        with self.assertRaisesRegex(ValueError, 'file changed'):
            self.invoke('issue_alternatives_dispose', key='dispose', status=status['evidence']['artifact'])
        self.assertEqual(replacement.read_bytes(), b'foreign'); replacement.unlink()
        path = ledger_path(state_directory(self.root), self.plan['logical_run']); inode = path.stat().st_ino
        parent, child = multiprocessing.Pipe()
        def contender():
            with Ledger(self.root, self.plan['logical_run'], None) as ledger:
                child.send('opened')
                child.recv()
                with ledger.transaction():
                    child.send(issue.disposition(ledger, self.owner) is not None)
        process = multiprocessing.get_context('fork').Process(target=contender)
        process.start()
        def reap():
            process.join(.1)
            if process.is_alive():
                process.terminate(); process.join(2)
        self.addCleanup(reap)
        self.assertTrue(parent.poll(3)); self.assertEqual(parent.recv(), 'opened')
        with Ledger(self.root, self.plan['logical_run'], None) as ledger:
            with ledger.transaction():
                parent.send('contend')
                self.assertFalse(parent.poll(.05))
            self.assertTrue(parent.poll(3)); self.assertTrue(parent.recv())
            process.join(3); self.assertEqual(process.exitcode, 0)
        self.assertEqual(path.stat().st_ino, inode)
        real_rmdir = os.rmdir
        def after_rmdir(name, *args, **kw):
            real_rmdir(name, *args, **kw)
            if name == digest(self.owner):
                raise OSError('after exact rmdir')
        with patch.object(issue.os, 'rmdir', side_effect=after_rmdir):
            with self.assertRaisesRegex(OSError, 'after exact rmdir'):
                self.invoke('issue_alternatives_dispose', key='dispose', status=status['evidence']['artifact'])
        self.assertFalse(self.scratch().exists())
        with patch.object(alignment, 'Ledger', side_effect=AssertionError('reconcile wrote assessment')):
            self.assertEqual(self.invoke('issue_alternatives_dispose', key='dispose', phase='reconcile',
                status=status['evidence']['artifact'])['outcome'], 'unknown')
        done = self.invoke('issue_alternatives_dispose', key='dispose', status=status['evidence']['artifact'])['result']
        self.assertTrue(done['output']['disposed'])
        self.assertFalse(self.scratch().exists())
        self.assertTrue(read_artifact(self.root, status['output']['terminal'])['complete'])


class AssessmentFinalization(RetainedFixture):
    def observe_records(self):
        opened = []
        original = alternatives.issue_ledger
        def open_record(*args, **kwargs):
            record = original(*args, **kwargs)
            opened.append(record)
            return record
        return opened, patch.object(alternatives, 'issue_ledger', side_effect=open_record)

    def assert_closed(self, opened):
        import sqlite3
        self.assertTrue(opened)
        for record in opened:
            with self.assertRaisesRegex(sqlite3.ProgrammingError, 'closed'):
                record.db.execute('SELECT 1')

    def construction_failure(self, constructor):
        self.stage()
        opened, observer = self.observe_records()
        with observer, patch.object(alternatives, constructor,
                side_effect=RuntimeError('assessment construction interrupted')):
            with self.assertRaisesRegex(RuntimeError, 'construction interrupted'):
                self.invoke('alternatives_next', key='constructor')
        self.assert_closed(opened)
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute("SELECT state FROM operations WHERE kind='alternatives_next'")
                .fetchone()[0], 'uncertain')
        self.assertTrue((self.scratch() / 'issue.alignment.sqlite').is_file())

    def test_session_adapter_failure_closes_assessment_and_keeps_uncertainty(self):
        self.construction_failure('_Installed')

    def test_walk_constructor_failure_closes_assessment_and_keeps_uncertainty(self):
        self.construction_failure('Walk')

    def test_terminal_usage_failure_closes_assessment_and_retains_history(self):
        self.stage()
        self.drive()
        opened, observer = self.observe_records()
        with observer, patch.object(alternatives.Walk, 'usage',
                side_effect=RuntimeError('assessment usage interrupted')):
            with self.assertRaisesRegex(RuntimeError, 'usage interrupted'):
                self.invoke('alternatives_status', key='usage-failure')
        self.assert_closed(opened)
        with alignment.Records.open(self.scratch() / 'issue.alignment.sqlite', logical_run='issue',
                pr_url=None, scope='whole-problem', _subject='repository:' + self.plan['repository']) as reader:
            self.assertGreater(reader.db.execute("SELECT count(*) FROM attempts WHERE state='complete'").fetchone()[0], 0)
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute("SELECT state FROM operations WHERE kind='alternatives_status'")
                .fetchone()[0], 'uncertain')
        with self.assertRaisesRegex(ValueError, 'did not settle|unresolved|status'):
            self.invoke('issue_alternatives_dispose', key='unresolved-dispose', status=artifact(self.root, {}))

    def test_database_initialization_failure_closes_its_connection(self):
        import sqlite3
        connections = []
        original = sqlite3.connect
        def connect(*args, **kwargs):
            connection = original(*args, **kwargs)
            connections.append(connection)
            return connection
        with patch.object(alignment.sqlite3, 'connect', side_effect=connect), \
                patch.object(alignment.os, 'chmod', side_effect=PermissionError('private mode refused')):
            with self.assertRaisesRegex(PermissionError, 'private mode refused'):
                alternatives.issue_ledger(self.root.parent / 'constructor-assessment', self.plan['repository'])
        self.assertEqual(len(connections), 1)
        with self.assertRaisesRegex(sqlite3.ProgrammingError, 'closed'):
            connections[0].execute('SELECT 1')

    def test_full_walk_closes_each_assessment_before_terminal_disposal(self):
        self.stage()
        opened, observer = self.observe_records()
        with observer:
            self.drive(manual_gate=True)
            terminal = self.invoke('alternatives_status', key='closed-terminal')['result']
        self.assert_closed(opened)
        self.assertGreater(len(opened), 5)
        self.assertTrue(self.invoke('issue_alternatives_dispose', key='closed-dispose',
            status=terminal['evidence']['artifact'])['result']['output']['disposed'])
        self.assertFalse(self.scratch().exists())

    def test_disposition_waits_for_active_writer_and_observes_closed_handles(self):
        self.stage()
        terminal = self.terminal()
        writer_parent, writer_child = multiprocessing.Pipe()
        disposer_parent, disposer_child = multiprocessing.Pipe()
        for connection in (writer_parent, writer_child, disposer_parent, disposer_child):
            self.addCleanup(connection.close)
        original = alternatives.next_step
        def held_next(*args, **kwargs):
            writer_child.send(('writing', None))
            writer_child.recv()
            return original(*args, **kwargs)
        def writer():
            try:
                opened, observer = self.observe_records()
                with observer, patch.object(alternatives, 'next_step', side_effect=held_next):
                    self.invoke('alternatives_next', key='active-writer')
                self.assert_closed(opened)
                writer_child.send(('closed', len(opened)))
            except BaseException as error:
                writer_child.send(('error', repr(error)))
            finally:
                writer_child.close()
        def disposer():
            try:
                disposer_child.send(('started', None))
                output = self.invoke('issue_alternatives_dispose', key='waiting-disposer',
                    status=terminal['evidence']['artifact'])['result']['output']
                disposer_child.send(('disposed', output['disposed']))
            except BaseException as error:
                disposer_child.send(('error', repr(error)))
            finally:
                disposer_child.close()
        context = multiprocessing.get_context('fork')
        processes = [context.Process(target=writer), context.Process(target=disposer)]
        def reap():
            for process in processes:
                if process.pid is not None:
                    process.join(.1)
                    if process.is_alive():
                        process.terminate(); process.join(2)
                    process.close()
        self.addCleanup(reap)
        processes[0].start()
        self.assertTrue(writer_parent.poll(3))
        self.assertEqual(writer_parent.recv(), ('writing', None))
        processes[1].start()
        self.assertTrue(disposer_parent.poll(3))
        self.assertEqual(disposer_parent.recv(), ('started', None))
        self.assertFalse(disposer_parent.poll(.05), 'disposition raced the active writer')
        self.assertTrue(self.scratch().is_dir())
        writer_parent.send('finish original writer')
        self.assertTrue(writer_parent.poll(3))
        self.assertEqual(writer_parent.recv(), ('closed', 1))
        self.assertTrue(disposer_parent.poll(3))
        self.assertEqual(disposer_parent.recv(), ('disposed', True))
        for process in processes:
            process.join(3)
            self.assertEqual(process.exitcode, 0)
        self.assertFalse(self.scratch().exists())
