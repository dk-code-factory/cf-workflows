"""ISSUE journal schemas and associations through literal retained read ports."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission, installed_issue_journal as journal

H = journal._H
HOME = Path('/unit/state')


def journal_values():
    scope = {'version': 1, 'skill': 'dk-issue-alternatives', 'request_id': 'original',
        'workspace': '/unit/repo', 'original_root': '/unit/installed', 'original_digest': 'a' * 64,
        'host_digest': 'b' * 64, 'request_digest': 'c' * 64}
    namespace = HOME / 'agent-workflow/plugin-state/repositories' / hashlib.sha256(scope['workspace'].encode()).hexdigest() / 'cf-workflows/ledger'
    document = {'repository': 'github.com/owner/repo', 'instructions': 'Compare the whole issue.', 'logical_run': 'original_issue'}
    inputs = {'schema_version': 1, 'kind': 'cf-workflows-admission', 'request': document, 'phase': 'run'}
    part = {'nonce': 'd' * 64, 'namespace': str(namespace), 'request_reference': 'requests/' + H.digest(document) + '.json',
        'request_document_sha256': H.digest(document), 'logical_run': 'original_issue'}
    original = {'schema_version': 1, 'kind': 'installed_issue_workflow_request', 'scope': scope,
        'request_inputs_digest': admission.digest(inputs), 'issue': part, 'attempted': False}
    pointer = {'schema_version': 1, 'kind': 'installed_issue_workflow_index', 'scope': copy.deepcopy(scope),
        'nonce': part['nonce'], 'namespace': str(namespace),
        'attempt_ref': 'issue-original-attempts/' + part['nonce'] + '.json', 'attempt_sha256': H.digest(original)}
    transport = SimpleNamespace(retained_root=HOME / 'cf-workflows/installed-sessions' / H.key(scope),
        enclosing_root=HOME / 'cf-workflows/installed-sessions/enclosing-original',
        context={'scope': copy.deepcopy(scope), 'request': {'inputs': copy.deepcopy(inputs)}}, request_key=H.key(scope))
    return original, pointer, namespace, transport


class IssueJournalRules(unittest.TestCase):
    def setUp(self):
        self.original, self.pointer, self.namespace, self.transport = journal_values()
        self.index_coordinate = (str(self.transport.retained_root), journal._index_relative(self.transport))
        self.original_coordinate = (str(self.namespace), self.pointer['attempt_ref'])
        self.records = {self.index_coordinate: H.canonical(self.pointer), self.original_coordinate: H.canonical(self.original)}
        self.reads = []
        def content(root, relative):
            coordinate = (str(root), relative); self.reads.append(coordinate)
            return self.records[coordinate]
        reader = patch.object(H, 'content', side_effect=content)
        reader.start(); self.addCleanup(reader.stop)
        def lexists(path):
            self.assertEqual(path, self.transport.enclosing_root / 'outer-request.json')
            return True
        port = patch.object(journal, 'os', SimpleNamespace(path=SimpleNamespace(lexists=lexists)))
        port.start(); self.addCleanup(port.stop)

    def test_closed_reader_refuses_unsafe_bytes_types_and_paths_without_ports(self):
        self.assertEqual(journal._read(self.transport), (self.pointer, self.original))
        raw = self.records[self.index_coordinate]
        for injured in (b'{"schema_version":1,"schema_version":1}', raw + b'\n',
                H.canonical({**self.pointer, 'foreign': True}), H.canonical({**self.pointer, 'schema_version': True}),
                H.canonical({**self.pointer, 'namespace': '/foreign'}),
                H.canonical({**self.pointer, 'attempt_ref': '../foreign.json'}), b'{"number":NaN}'):
            self.records[self.index_coordinate] = injured; self.reads.clear()
            with self.subTest(injured=injured[:60]), self.assertRaises(ValueError): journal._read(self.transport)
            self.assertEqual(self.reads, [self.index_coordinate])

    def test_foreign_raw_input_refuses_without_reminting_or_using_engine_ports(self):
        self.assertEqual(journal._read(self.transport), (self.pointer, self.original))
        self.transport.context['request']['inputs']['phase'] = 'foreign'
        with self.assertRaisesRegex(ValueError, 'original raw request differs'): journal._read(self.transport)
        self.assertEqual(self.records[self.original_coordinate], H.canonical(self.original))

    def test_pointer_and_original_must_keep_exact_nonce_digest_scope_and_namespace(self):
        self.assertIs(H.associated(self.pointer, self.original), self.original)
        for field, bad in (('attempt_sha256', '0' * 64), ('nonce', '0' * 64),
                ('scope', {**self.pointer['scope'], 'request_id': 'foreign'})):
            pointer = {**self.pointer, field: bad}
            with self.subTest(field=field), self.assertRaises(ValueError): H.associated(pointer, self.original)

    def test_reserved_and_attempted_journal_shapes_remain_closed_and_bounded(self):
        self.assertEqual(H.journal(self.original), self.original['scope'])
        attempted = {'schema_version': 1, 'kind': 'installed_issue_workflow_request', 'attempted': True,
            'issue': self.original['issue'], 'workflow': {}, 'configured': {}, 'binding': {
                'scope': self.original['scope'], 'prepared_digest': 'e' * 64, 'workflow': {}, 'pure': {},
                'identity': {}, 'request_inputs_digest': self.original['request_inputs_digest']}}
        self.assertEqual(H.journal(attempted), self.original['scope'])
        for base in (self.original, attempted):
            for field, bad in (('schema_version', True), ('kind', 'foreign'), ('attempted', 1), ('extra', True)):
                with self.subTest(attempted=base['attempted'], field=field), self.assertRaises(ValueError):
                    H.journal({**base, field: bad})
        oversized = copy.deepcopy(self.original); oversized['scope']['request_id'] = 'x' * H.LIMIT
        with self.assertRaisesRegex(ValueError, 'record exceeds'): H.journal(oversized)

    def test_original_scope_and_request_coordinates_refuse_foreign_or_noncanonical_values(self):
        for field, bad in (('version', True), ('skill', 'foreign'), ('workspace', '/unit/../repo'),
                ('original_root', '/unit//installed'), ('request_digest', 'foreign')):
            original = copy.deepcopy(self.original); original['scope'][field] = bad
            with self.subTest(field=field), self.assertRaises(ValueError): H.journal(original)
        for field, bad in (('request_reference', 'requests/' + '0' * 64 + '.json'),
                ('logical_run', 'foreign/run'), ('namespace', '/foreign')):
            original = copy.deepcopy(self.original); original['issue'][field] = bad
            with self.subTest(field=field), self.assertRaises(ValueError): H.journal(original)

    def test_recovery_index_requires_original_workspace_namespace_before_read(self):
        workspace = hashlib.sha256(self.original['scope']['workspace'].encode()).hexdigest()
        self.assertIsNone(journal.audit_index(self.pointer, self.transport.retained_root, self.original['scope'], {workspace: self.namespace}))
        self.reads.clear()
        with self.assertRaisesRegex(ValueError, 'original mounted namespace missing'):
            journal.audit_index(self.pointer, self.transport.retained_root, self.original['scope'], {'0' * 64: self.namespace})
        self.assertEqual(self.reads, [])
