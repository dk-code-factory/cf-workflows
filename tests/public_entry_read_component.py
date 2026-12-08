"""Original public read graph, sharing F03f's reserved runtime and cleanup."""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import time

from cf_workflows import admission
from tests import installed_feedback_fixture as original
from tests import public_entry_read_fixture as fixture
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_feedback_evidence import Closure, owned_file
from tests.installed_minigraph_component import verify_report_association
from tests.test_installed_dispatch_engine_runtime import snapshot


def verify_native_input(case, inputs, turn):
    case.assertEqual(inputs['turns'], 8)
    case.assertEqual(inputs['input'], turn['assignment'])
    case.assertEqual(inputs['prompt'], turn['prompt'].rsplit('\n\nTask input (JSON):\n', 1)[0])
    case.assertEqual(inputs['output']['format'], 'json')
    case.assertEqual(inputs['output'].get('repair_attempts', 0), 0)
    case.assertEqual(inputs['output']['schema'], turn['schema'])


class ReadClaudeIngress(FeedbackBoundary):
    host_target = 'claude'

    def __init__(self, case):
        super().__init__(case, 'pending-reentry')
        self.receipt.update(read_runtime_contract=fixture.check_contract(),
            qualification='Claude generated target ingress/reentry; scripted Codex HOLD, not Claude SDK')

    def execute(self):
        super().execute()
        self.completed = False
        latest = self.receipt['runtime_snapshots'][-1]
        self.case.assertLessEqual(latest['counts']['workers'], 1)
        self.case.assertLessEqual(latest['counts']['messages'], 1)
        # Pending cannot assert a fixed asynchronous prefix. It must never
        # accept a report, even if shutdown raced the native task's start.
        self.case.assertFalse(any(x['operation'] == 'native_accept' and
            x['record'].get('result', {}).get('output', {}).get('complete') is True
            for x in latest['action_operations']))
        self.completed = True


class ReadCodexTerminal(FeedbackBoundary):
    def __init__(self, case):
        super().__init__(case, 'pending-reentry')
        self.receipt.update(read_runtime_contract=fixture.check_contract(),
            transport='SCRIPTED Codex MODEL output; genuine original helper acceptance required')

    def provider_fixture(self):
        return fixture.FIXTURE / 'terminal_codex.py'

    def prepare_provider(self):
        bridge = super().prepare_provider()
        for name, source in (('hold_protocol.py', original.FIXTURE / 'hold_codex.py'),
                             ('contract.json', fixture.FIXTURE / 'contract.json')):
            (bridge.parent / name).write_bytes(source.read_bytes())
        return bridge

    def capture_provider_witness(self, label):
        """Preserve bounded raw diagnostic bytes, never acceptance or parsed data.

        Fixed anchored source only; no timeout/alarm reset or process operation.
        Existing enclosing work/failure/post-stop deadlines remain in force.
        """
        records = self.receipt.setdefault('provider_witnesses', [])
        record = {'label': label, 'status': 'error'}
        if len(records) >= 16:
            return {**record, 'error_type': 'WitnessCaptureLimit'}
        records.append(record)
        descriptors = []
        try:
            if self.base != self.base.resolve() or self.evidence != self.evidence.resolve():
                raise ValueError('canonical owned witness roots required')
            directory = os.open(self.base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            descriptors.append(directory)
            for name in ('workspace', '.fixture-observations'):
                if os.fstat(directory).st_uid != os.getuid():
                    raise ValueError('witness directory owner changed')
                directory = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                descriptors.append(directory)
            if os.fstat(directory).st_uid != os.getuid():
                raise ValueError('witness directory owner changed')
            source = os.open('codex-terminal.jsonl', os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW,
                             dir_fd=directory)
            descriptors.append(source)
            before = os.fstat(source)
            if not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_nlink != 1:
                raise ValueError('one owned regular witness required')
            with os.fdopen(os.dup(source), 'rb') as stream:
                raw = stream.read(1048577)
            after = os.fstat(source)
            coordinates = lambda info: (info.st_dev, info.st_ino, info.st_uid, info.st_mode,
                                        info.st_nlink, info.st_size, info.st_mtime_ns)
            record.update(source_device=before.st_dev, source_inode=before.st_ino,
                source_uid=before.st_uid, source_mode=stat.S_IMODE(before.st_mode), source_bytes=before.st_size,
                changed_during_read=coordinates(before) != coordinates(after),
                truncated=len(raw) > 1048576 or before.st_size > 1048576)
            raw = raw[:1048576]
            record.update(bytes=len(raw), sha256=original.digest(raw),
                complete=not record['truncated'] and not record['changed_during_read']
                         and len(raw) == before.st_size)
            destination = os.open(self.evidence, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            descriptors.append(destination)
            if os.fstat(destination).st_uid != os.getuid():
                raise ValueError('private witness destination owner changed')
            name = 'provider-witness-' + format(len(records), '02') + '.raw'
            target = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=destination)
            record['path'] = str(self.evidence / name)
            with os.fdopen(target, 'wb') as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(raw)
            record['status'] = 'captured'
        except Exception as error:
            record.update(status='missing' if isinstance(error, FileNotFoundError) else 'error',
                          error_type=type(error).__name__)
        finally:
            for descriptor in reversed(descriptors):
                try:
                    os.close(descriptor)
                except Exception as error:
                    record.setdefault('close_errors', []).append(type(error).__name__)
        return record

    def dispatch_public(self, label):
        try:
            return super().dispatch_public(label)
        finally:
            self.capture_provider_witness('dispatch-' + label)

    def capture_failure_evidence(self):
        self.capture_provider_witness('failure-before-cleanup')
        return super().capture_failure_evidence()

    def capture_stable(self, label):
        try:
            return super().capture_stable(label)
        finally:
            self.capture_provider_witness('poststop-' + label)

    def terminal_result(self, value, run_id, plan):
        self.case.assertEqual(value['run_id'], run_id)
        self.case.assertEqual(value['status'], 'complete', value)
        self.case.assertEqual(value['target_execution'], 'requested')
        for key in ('engine_status', 'workflow_result'):
            observed = value[key]
            self.case.assertEqual(observed['plan_identity'], plan)
            self.case.assertEqual(observed['workflow']['run_id'], run_id)
            self.case.assertIs(observed['terminal'], True)
            self.case.assertIs(observed['succeeded'], True)
        result = value['workflow_result']
        self.case.assertIs(result['ready'], True)
        self.case.assertEqual(set(result['outputs']), {'complete', 'provisional'})
        self.case.assertIs(result['outputs']['complete'], True)
        self.case.assertIs(result['outputs']['provisional'], False)
        self.case.assertIs(value['complete'], True)
        self.case.assertIs(value['provisional'], False)

    def terminal_evidence(self, label, run_id):
        witness = self.capture_provider_witness('proof-' + label)
        self.case.assertEqual(witness['status'], 'captured', witness)
        self.case.assertIs(witness['complete'], True, witness)
        capture = self._evidence_closure(self.evidence / label,
                                         time.monotonic() + self.budget(1.5))
        preserved = capture.capture(self.workspace / '.agent-workflow/state.db', run_id)
        self.receipt.setdefault('terminal_closures', []).append(preserved)
        root = Path(preserved['directory'])
        def rows(path, table):
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
                db.row_factory = sqlite3.Row
                return [dict(row) for row in capture.query(db, 'SELECT * FROM ' + table)]
        engine = root / 'engine.sqlite'
        engine_rows = {name: rows(engine, name) for name in
            ('runs', 'attempts', 'action_attempts', 'workers', 'messages', 'invocations', 'admission_requests')}
        workers = [admission.load_json(row['record']) for row in engine_rows['workers']]
        messages = [admission.load_json(row['record']) for row in engine_rows['messages']]
        attempts = [admission.load_json(row['record']) for row in engine_rows['attempts']]
        actions = [admission.load_json(row['record']) for row in engine_rows['action_attempts']]
        self.case.assertEqual(len(workers), 1); self.case.assertEqual(len(messages), 1)
        worker, message = workers[0], messages[0]
        native = [a for a in attempts if a.get('agent_task')]
        self.case.assertEqual(len(native), 1)
        native_runs = [admission.load_json(row['record']) for row in engine_rows['runs']
                       if admission.load_json(row['record'])['workflow_ref'] == 'workflows/native.yml']
        self.case.assertEqual(len(native_runs), 1)
        for name in ('retry', 'checklist', 'prepare'):
            self.case.assertEqual(native_runs[0]['jobs'][name]['status'], 'skipped')
        observed = owned_file(Path(witness['path']), self.evidence)
        with observed.open('rb') as stream:
            raw = stream.read(1048577)
        self.case.assertLessEqual(len(raw), 1048576)
        self.case.assertEqual(original.digest(raw), witness['sha256'])
        [turn] = [admission.load_json(line) for line in raw.splitlines()]
        (root / 'provider.json').write_bytes(admission.canonical(turn))
        verify_report_association(self.case, worker, message, native[0], turn)
        inputs = native[0]['agent_task']['input']
        verify_native_input(self.case, inputs, turn)
        self.case.assertEqual(worker['agent_definition']['bytes'],
                              (self.installed / 'workflows/agents/leaf.yaml').read_text())
        self.case.assertEqual(Counter(a['input'].get('operation', 'native_accept') for a in actions),
                              Counter(fixture.OPERATIONS))
        self.case.assertTrue(all(a['state'] == 'completed' for a in actions))
        accepted_output = next(a['result']['output'] for a in actions
            if a['input'].get('operation', 'native_accept') == 'native_accept')
        for key, expected in {'complete': True, 'settled': True, 'retry': False, 'checklist': False}.items():
            self.case.assertIs(accepted_output[key], expected)
        self.case.assertEqual(len(preserved['ledgers']), 1)
        ledger = root / ('ledger-' + preserved['ledgers'][0])
        ledger_rows = {name: rows(ledger, name) for name in ('claims', 'submissions', 'accepted_reports', 'operations')}
        [claim], [accepted] = ledger_rows['claims'], ledger_rows['accepted_reports']
        [submission] = ledger_rows['submissions']
        self.case.assertEqual(claim['state'], 'complete')
        self.case.assertEqual(claim['id'], turn['assignment']['claim'])
        self.case.assertEqual(claim['task'], turn['assignment']['task']['id'])
        self.case.assertEqual(claim['agent'], worker['id'])
        self.case.assertEqual(accepted['agent'], worker['id'])
        self.case.assertEqual(submission['agent'], worker['id'])
        self.case.assertEqual(submission['claim_id'], claim['id'])
        self.case.assertEqual(claim['report'], accepted['reference'])
        wrapper = admission.load_json((root / claim['report'].replace('/', '-')).read_bytes())
        self.case.assertEqual(wrapper['agent'], worker['id'])
        self.case.assertEqual(wrapper['claim'], claim['id'])
        decoded = {k: v for k, v in turn['report'].items() if k not in ('commit_message', 'audience')}
        decoded['deliverables'] = json.loads(decoded['deliverables'])
        self.case.assertEqual(wrapper['report'], decoded)
        self.case.assertEqual(json.loads(accepted['report']), decoded)
        self.case.assertEqual((accepted_output['agent'], accepted_output['claim'], accepted_output['report']),
                              (worker['id'], claim['id'], claim['report']))
        for table in ('publication_intents', 'publication_events', 'publication_effects', 'local_commits',
                      'report_rejections', 'native_failures'):
            self.case.assertEqual(rows(ledger, table), [])
        # Full rows/artifacts/operation journals stay private. Reentry compares
        # immutable captured bytes and all execution rows, not just counters.
        return {'engine': engine_rows, 'ledger': ledger_rows,
            'artifacts': {ref: preserved['files'][ref.replace('/', '-')]['sha256'] for ref in preserved['references']},
            'provider_sha256': original.digest(raw)}

    def start_original(self):
        self.start_controller()
        self.dispatch_public('first-start-response-retained-privately')
        saved = self.require_materials()
        # Discard the caller's response, retaining its raw private witness only.
        # Obtain the original root through the original saved request/lookup.
        first = self.dispatch_public('recover-discarded-response-by-original-lookup')
        self.case.assertEqual(self.require_materials(), saved)
        return first, saved

    def execute(self):
        first, saved = self.start_original()
        run_id = first['run_id']; plan = saved['workflow']['expected_identity']
        # Observe genuine engine progress without repeated public admissions.
        # The final public result below is still required; SQL is no substitute.
        root = self.observe_root(first)
        while root['status'] in ('queued', 'running', 'waiting'):
            time.sleep(self.budget(.05))
            root = self.observe_root(first)
        self.capture_provider_witness('before-root-terminal-assertion')
        self.case.assertEqual(root['status'], 'succeeded', root)
        result = self.dispatch_public('terminal-original-result')
        self.terminal_result(result, run_id, plan)
        self.case.assertEqual(self.require_materials(), saved)
        self.require_one_root(self.runtime_snapshot('terminal-before-reentry'), run_id)
        before = self.terminal_evidence('terminal-proof', run_id)
        # The first response was drained and retained. This is caller-response
        # loss/reentry, never a claim of dropped internal start_workflow ACK.
        second = self.dispatch_public('lookup-only-terminal-reentry')
        self.terminal_result(second, run_id, plan)
        self.case.assertEqual(second, result)
        self.case.assertEqual(self.require_materials(), saved)
        self.require_one_root(self.runtime_snapshot('terminal-after-reentry'), run_id)
        self.case.assertEqual(self.terminal_evidence('reentry-proof', run_id), before)
        self.case.assertEqual(snapshot(self.installed), self.original)
        self.case.assertFalse(self.forbidden.exists())
        self.receipt.update(original_root=run_id, result=second,
            qualification='original read terminal/helper acceptance and public result; SCRIPTED Codex MODEL only',
            caller_response_loss='drained first response retained privately; internal start ACK not faulted')
        self.completed = True
