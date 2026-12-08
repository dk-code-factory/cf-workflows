"""Actual phase observer/authentication/journal rules over explicit memory ports."""
from contextlib import nullcontext
import copy
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission
from tests import dk_pr_fix  # noqa: F401 (installed helper imports)
from tests.fixtures.public_entry_address_phase import fixture_phase_capture as observer
from prfix import capture


JOURNAL = observer.Journal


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


class MemoryJournal:
    """Only the observer's journal storage port; no authentication rule here."""
    def __init__(self):
        self.rows, self.cells, self.events = [], {}, []
        self.deadline = 5.0
        self.closed = False

    def cell(self, raw, secrets):
        JOURNAL.safe(self, raw, secrets)
        key = hashlib.sha256(raw).hexdigest(); self.cells[key] = raw
        return key

    def append(self, hook, kind, data):
        self.events.append(kind)
        self.rows.append(admission.canonical({'version': 1, 'hook': hook, 'kind': kind, 'data': data}))

    def transaction(self):
        return nullcontext()

    def close(self):
        self.closed = True


class InventoryInputs:
    def __init__(self):
        self.root = Path('/unit/namespace/fixture-observations/phase')
        self.budget = admission.canonical({'version': 1, 'phase_bytes': 4 << 20, 'legacy_bytes': 4 << 20,
            'aggregate_bytes': 8 << 20, 'rows': 2048, 'cells': 128})
        self.cells = {}
        def cell(raw):
            key = hashlib.sha256(raw).hexdigest(); self.cells[key] = raw; return key
        request = cell(b'{"request":"literal"}')
        observed = cell(b'{"identity":"literal"}')
        response = cell(b'{"response":"literal"}')
        stdout = cell(b'literal output')
        self.rows = [{'version': 1, 'hook': hook, 'kind': kind, 'data': data} for hook, kind, data in (
            (1, 'pending', {'request': request}), (1, 'authenticated', {'request': request, 'identity': observed}),
            (1, 'gh_request', {'ordinal': 1, 'request': request}), (1, 'gh_response', {'ordinal': 1, 'stdout': stdout}),
            (1, 'returned', {'response': response}), (2, 'pending', {'request': request}), (2, 'failed', {'error': 'Refused'}))]
        self.raw_override = None
        self.paths = {}
        self.next_fd = 10

    def raw(self):
        return self.raw_override if self.raw_override is not None else b''.join(admission.canonical(row) + b'\n' for row in self.rows)

    def opened(self, path, directory=False):
        path = Path(path)
        assert path == self.root or path.parent == self.root
        self.next_fd += 1; self.paths[self.next_fd] = path
        return self.next_fd

    def listdir(self, fd):
        if self.paths[fd] == self.root: return ['lock', 'budget.json', 'journal.jsonl', 'cells']
        assert self.paths[fd] == self.root / 'cells'
        return list(self.cells)

    def read(self, path, bound=observer.BODY):
        path = Path(path)
        if path == self.root / 'budget.json': return self.budget
        if path == self.root / 'lock': return b''
        if path == self.root / 'journal.jsonl': return self.raw()
        assert path.parent == self.root / 'cells'
        return self.cells[path.name]

    def run(self):
        info = SimpleNamespace(st_dev=1, st_ino=2, st_mode=0o700, st_uid=os.getuid(), st_nlink=1)
        with patch.object(observer, 'state_directory', return_value=self.root.parents[1]), \
                patch.object(observer, 'opened', side_effect=self.opened), \
                patch.object(observer, 'read', side_effect=self.read), \
                patch.object(observer.os, 'listdir', side_effect=self.listdir), \
                patch.object(observer.os, 'fstat', return_value=info), \
                patch.object(observer.os, 'close'), patch.object(observer.fcntl, 'flock'):
            journal = JOURNAL(Path('/unit/repository'))
            journal.close()
            return journal


class StorageReadReached(BaseException):
    """Validated rule reached the separately tested physical storage port."""


class AddressPhaseCaptureRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('phase capture rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def invoke(self, delegate, request=None, operation='invoke', *, current=None, prior=None):
        request = envelope(operation) if request is None else request
        current = identity(request, operation) if current is None else current
        journal = MemoryJournal()
        prior = Mock(return_value=b'literal command output') if prior is None else prior
        self.last_journal = journal
        with patch.object(observer, 'Journal', return_value=journal), \
                patch.object(observer, '_rpc', return_value=current), patch.object(capture, 'run', prior):
            result = observer.observed(delegate)(operation, request, Path('/unit/repository'), None)
            self.assertIs(capture.run, prior)
        return result, journal

    def test_identity_refusals_precede_delegate_and_preserve_pending(self):
        request = envelope(); delegate = Mock(return_value={'valid': True})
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
        for index, injury in enumerate(injuries):
            current = identity(request, 'invoke'); injury(current)
            with self.subTest(injury=index), self.assertRaises(observer.Refused):
                self.invoke(delegate, request, current=current)
            self.assertEqual(self.last_journal.events, ['pending', 'failed'])
            self.assertTrue(self.last_journal.closed)
        delegate.assert_not_called()
        for operation in ('invoke', 'native_accept'):
            result = {'same': 'object'}; delegate = Mock(return_value=result)
            with self.subTest(operation=operation):
                output, journal = self.invoke(delegate, operation=operation)
            self.assertIs(output, result); delegate.assert_called_once()
            self.assertEqual(journal.events, ['pending', 'authenticated', 'returned'])
            self.assertTrue(journal.closed)

    def test_observer_validates_entry_before_opening_journal_and_redacts_credentials(self):
        for injury in ('operation', 'protocol', 'phase', 'input', 'context', 'owner', 'socket', 'token'):
            value = envelope(); operation = 'invoke'
            if injury == 'operation': operation = 'foreign'
            elif injury == 'protocol': value['protocol'] = 'foreign'
            elif injury == 'phase': value['phase'] = 'reconcile'
            elif injury == 'input': value['input']['extra'] = True
            elif injury == 'context': value['context'].pop('attempt_id')
            elif injury == 'owner': value['runtime_owner']['extra'] = True
            elif injury == 'socket': value['task_state']['socket'] = '/foreign.sock'
            else: value['task_state']['token'] = 'invalid'
            with self.subTest(injury=injury), patch.object(observer, 'Journal') as opened, self.assertRaises(observer.Refused):
                observer.observed(Mock())(operation, value, Path('/unit/repository'), None)
            opened.assert_not_called()
        with patch.dict(os.environ, {'GH_TOKEN': 'SECRET-GH-CANARY', 'GH_ENTERPRISE_TOKEN': 'SECRET-ENTERPRISE-CANARY'}):
            _, journal = self.invoke(Mock(return_value={'ok': True}))
        raw = b''.join(journal.cells.values())
        for secret in (b'credential_refs', b'task_state', b'SECRET-GH-CANARY', b'SECRET-ENTERPRISE-CANARY', b'e' * 64):
            self.assertNotIn(secret, raw)

    def test_original_command_failure_codec_preserves_type_identity_and_raw_stdout(self):
        def delegate(operation, request, root, provider): return capture.run(root, ['gh', 'api', 'unit'], b'')
        for error in (capture.CommandFailed('gh', 73, b'original stdout'), TimeoutError('expired'),
                      OSError('read failed'), ValueError('bad request'), RuntimeError('primary')):
            prior = Mock(side_effect=error)
            with self.subTest(error=type(error).__name__), self.assertRaises(type(error)) as raised:
                self.invoke(delegate, prior=prior)
            self.assertIs(raised.exception, error)
            journal = self.last_journal
            self.assertEqual(journal.events, ['pending', 'authenticated', 'gh_request', 'gh_response', 'failed'])
            rows = [observer.strict(raw) for raw in journal.rows]
            response = rows[-2]['data']['error']
            self.assertEqual(response['type'], type(error).__name__ if type(error) is not RuntimeError else 'other')
            self.assertEqual(response['stderr'], 'not retained by original capture.run')
            if type(error) is capture.CommandFailed:
                self.assertEqual(response['code'], 73)
                self.assertEqual(journal.cells[response['stdout']], b'original stdout')
            else: self.assertIsNone(response['code']); self.assertIsNone(response['stdout'])
            self.assertTrue(journal.closed); prior.assert_called_once()

    def test_journal_inventory_and_exact_budget_accept_literal_raw_records(self):
        values = InventoryInputs(); journal = values.run()
        self.assertEqual(journal.rows, values.raw().splitlines())
        self.assertEqual(journal.cells, set(values.cells))
        self.assertEqual(journal.bytes, len(values.raw()) + len(values.budget) + sum(map(len, values.cells.values())))
        self.assertIsNone(journal.fd); self.assertIsNone(journal.lock)
        values = InventoryInputs(); values.budget = b'{}'
        with self.assertRaises(observer.Refused): values.run()

    def test_inventory_refuses_cell_row_byte_partial_and_schema_injuries(self):
        for injury in ('cells', 'rows', 'bytes', 'partial', 'cell-hash', 'version', 'hook', 'kind', 'reference', 'ordinal'):
            values = InventoryInputs()
            if injury == 'cells': values.cells = {format(i, '064x'): b'' for i in range(129)}
            elif injury == 'rows': values.rows = values.rows[:1] * 2049
            elif injury == 'bytes':
                for byte in range(4):
                    raw = bytes([byte]) * (1 << 20); values.cells[hashlib.sha256(raw).hexdigest()] = raw
            elif injury == 'partial': values.raw_override = values.raw() + b'{'
            elif injury == 'cell-hash': values.cells[next(iter(values.cells))] = b'foreign'
            elif injury == 'version': values.rows[0]['version'] = True
            elif injury == 'hook': values.rows[0]['hook'] = False
            elif injury == 'kind': values.rows[0]['kind'] = 'foreign'
            elif injury == 'reference': values.rows[0]['data']['request'] = '0' * 64
            else: values.rows[2]['data']['ordinal'] = True
            with self.subTest(injury=injury), self.assertRaises(observer.Refused): values.run()

    def test_cell_safety_and_capacity_refuse_before_physical_creation(self):
        holder = SimpleNamespace(cells=set(), bytes=0, root=Path('/unit/phase'), verify=Mock())
        holder.safe = lambda raw, secrets: JOURNAL.safe(holder, raw, secrets)
        self.assertEqual(holder.safe(b'visible', ('', 'secret')), b'visible')
        for raw in (b'secret', b'x' * ((1 << 20) + 1), 'text'):
            with self.subTest(raw=type(raw).__name__), self.assertRaises(observer.Refused): holder.safe(raw, ('secret',))
        with patch.object(observer, 'opened', side_effect=StorageReadReached) as opened:
            with self.assertRaises(StorageReadReached): JOURNAL.cell(holder, b'new cell', ())
            opened.assert_called_once_with(holder.root / 'cells', directory=True)
        for injury in ('cells', 'bytes'):
            holder.cells = {format(i, '064x') for i in range(128)} if injury == 'cells' else set()
            holder.bytes = 4 << 20 if injury == 'bytes' else 0
            with self.subTest(injury=injury), patch.object(observer, 'opened') as opened, self.assertRaises(observer.Refused):
                JOURNAL.cell(holder, b'new cell', ())
            opened.assert_not_called()

    def test_append_kind_row_and_aggregate_capacity_refuse_before_physical_read(self):
        for injury in ('valid', 'kind', 'rows', 'bytes'):
            holder = SimpleNamespace(rows=[b'{}'] * (2048 if injury == 'rows' else 0),
                bytes=(4 << 20) if injury == 'bytes' else 0, verify=Mock(side_effect=StorageReadReached))
            if injury == 'valid':
                with self.assertRaises(StorageReadReached): JOURNAL.append(holder, 1, 'pending', {'request': 'a' * 64})
                holder.verify.assert_called_once()
            else:
                with self.subTest(injury=injury), self.assertRaises(observer.Refused):
                    JOURNAL.append(holder, 1, 'unknown' if injury == 'kind' else 'pending', {'request': 'a' * 64})
                holder.verify.assert_not_called()
