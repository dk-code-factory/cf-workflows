"""Closed absence authority chains over literal retained proofs and manifests."""
import copy
import hashlib
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import capture, issue_deadline, issue_disposition as disposal, issue_restore as codec, runtime_controls as runtime


def reference(value): return 'artifacts/' + codec.digest(value) + '.json'


class AbsenceRestoreRules(unittest.TestCase):
    def setUp(self):
        self.owner = {'logical_run': 'issue', 'provenance': {'workspace_digest': 'a' * 64}}
        self.key = codec.digest(self.owner); self.namespace = '/unit/original/namespace'
        self.owner_ref = 'artifacts/' + 'b' * 64 + '.json'; self.marker_ref = 'artifacts/' + 'c' * 64 + '.json'
        self.intent = 'artifacts/' + 'd' * 64 + '.json'; self.result = 'artifacts/' + 'e' * 64 + '.json'
        self.marker = {'version': 1, 'kind': 'issue-assessment-owner-v1', 'owner': self.owner_ref, 'key': self.key,
            'path': 'issue-assessments/' + self.key, 'parent': [1, 2, 1000, 0o700], 'directory': [1, 3, 1000, 0o700]}
        self.binding = {'state': 'complete', 'intent': self.intent, 'result': self.result, 'evidence': [self.intent]}
        self.prefix = 'mounted/' + self.owner['provenance']['workspace_digest'] + '/'
        self.run = 'runs/' + hashlib.sha256(b'issue').hexdigest() + '.sqlite'
        self.manifest = {'format': codec.FORMAT, 'suite': 'cf-workflows', 'installation': None, 'engine': None,
            'configuration': None, 'stores': {self.prefix + self.run: {'store': 'run', 'schema_version': 3, 'sha256': 'f' * 64}},
            'files': {self.prefix + ref: {'file': 'artifact', 'sha256': ref[10:-5]}
                for ref in (self.marker_ref, self.owner_ref, self.intent, self.result)},
            'directories': {self.prefix + 'issue-assessments': 0o700}}
        self.artifacts = {}
        self.proof = {'version': 1, 'kind': codec.ABSENCE_PROOF, 'key': self.key, 'owner': self.owner_ref,
            'marker': self.marker_ref, 'namespace': self.namespace, 'backup': self.save(self.manifest), 'previous': None,
            'run_sha256': 'f' * 64, 'disposition_intent': self.intent, 'disposition_state': 'complete',
            'disposition_result': self.result, 'parent': [4, 5, 1000, 0o700], 'directory': None}
        self.row = self.row_for(self.proof)

    def save(self, value):
        ref = reference(value); self.artifacts[ref] = copy.deepcopy(value); return ref

    def row_for(self, proof):
        return {'id': codec.absence_operation(self.key, proof), 'kind': codec.ABSENCE_KIND,
            'input': codec.digest(proof), 'state': 'complete', 'result': self.save(proof)}

    def chain(self, rows=None):
        return codec.absence_chain([self.row] if rows is None else rows, owner=self.owner, marker=self.marker,
            marker_reference=self.marker_ref, namespace=self.namespace, binding=self.binding,
            read=lambda ref: copy.deepcopy(self.artifacts[ref]))

    def test_closed_absence_chain_rejects_foreign_state_owner_geometry_and_forks(self):
        self.assertEqual(self.chain(), (self.row['result'], self.proof))
        for field, value in (('version', True), ('namespace', '/foreign'), ('owner', 'artifacts/' + '0' * 64 + '.json'),
                ('directory', [0, 0, 0, 0o700]), ('disposition_state', 'uncertain'), ('run_sha256', '0' * 64),
                ('previous', self.row['result'])):
            proof = {**self.proof, field: value}
            with self.subTest(field=field), self.assertRaises(ValueError): self.chain([self.row_for(proof)])
        fork = copy.deepcopy(self.proof); fork['parent'][1] += 1
        with self.assertRaisesRegex(ValueError, 'forks'): self.chain([self.row, self.row_for(fork)])

    def test_absence_history_is_bounded_and_duplicate_or_missing_predecessors_refuse(self):
        self.assertIsNone(self.chain([])); self.chain()
        with self.assertRaisesRegex(ValueError, '128|bounded'): self.chain([self.row] * 129)
        with self.assertRaisesRegex(ValueError, 'duplicate'): self.chain([self.row] * 2)
        previous = 'artifacts/' + '0' * 64 + '.json'
        manifest = copy.deepcopy(self.manifest)
        manifest['files'][self.prefix + previous] = {'file': 'artifact', 'sha256': previous[10:-5]}
        proof = {**self.proof, 'previous': previous, 'backup': self.save(manifest)}
        with self.assertRaisesRegex(ValueError, 'predecessor missing'): self.chain([self.row_for(proof)])

    def test_appended_restore_requires_previous_proof_in_its_verified_backup(self):
        previous = self.row['result']; manifest = copy.deepcopy(self.manifest)
        manifest['files'][self.prefix + previous] = {'file': 'artifact', 'sha256': previous[10:-5]}
        proof = {**self.proof, 'previous': previous, 'backup': self.save(manifest), 'parent': [4, 6, 1000, 0o700]}
        row = self.row_for(proof)
        self.assertEqual(self.chain([self.row, row]), (row['result'], proof))
        proof['backup'] = self.proof['backup']
        with self.assertRaisesRegex(ValueError, 'evidence missing'): self.chain([self.row, self.row_for(proof)])

    def test_backup_must_retain_exact_canonical_store_evidence_and_absent_layout(self):
        self.chain()
        for mutate in (lambda m: m['stores'][self.prefix + self.run].update(schema_version=1),
                lambda m: m['files'].pop(self.prefix + self.owner_ref),
                lambda m: m['directories'].update({self.prefix + self.marker['path']: 0o700}),
                lambda m: m['files'].update({self.prefix + self.marker['path'] + '/foreign': {'file': 'artifact'}}),
                lambda m: m['directories'].update({self.prefix + 'issue-assessments': True})):
            manifest = copy.deepcopy(self.manifest); mutate(manifest)
            proof = {**self.proof, 'backup': self.save(manifest)}
            with self.subTest(manifest=manifest), self.assertRaises(ValueError): self.chain([self.row_for(proof)])

    def test_pending_empty_geometry_requires_the_retained_uncertain_state(self):
        self.binding = {**self.binding, 'state': 'uncertain', 'result': None}
        manifest = copy.deepcopy(self.manifest); manifest['directories'][self.prefix + self.marker['path']] = 0o700
        proof = {**self.proof, 'disposition_state': 'uncertain', 'disposition_result': None,
            'directory': [4, 7, 1000, 0o700], 'backup': self.save(manifest)}
        row = self.row_for(proof); self.assertEqual(self.chain([row]), (row['result'], proof))
        proof['directory'] = None
        with self.assertRaisesRegex(ValueError, 'absence state'): self.chain([self.row_for(proof)])

    def test_restored_proof_never_supplies_an_expired_original_caller_end(self):
        context = {'run_id': 'a' * 32, 'job_id': disposal.prior.handles.JOB, 'step_id': disposal.prior.handles.DISPOSE_STEP,
            'iteration': 1, 'attempt_id': 'b' * 32, 'attempt': 1, 'generation': 1,
            'operation_key': 'absence-reconcile', 'execution_fingerprint': 'c' * 64}
        owner = {'run_id': 'd' * 32, 'generation': 2}; inputs = {'plan': 'plan', 'task': 'assessment', 'terminal': 'terminal'}
        envelope = {'protocol': 'action-v1', 'phase': 'reconcile', 'context': context, 'runtime_owner': owner,
            'input': {'operation': disposal.prior.OPERATION, 'payload': inputs}, 'task_state': {},
            'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 11_000_000_000,
                'scope': {'phase': 'reconcile', 'context': {key: value for key, value in context.items()
                    if key != 'execution_fingerprint'}, 'runtime_owner': owner}}}
        clock = SimpleNamespace(monotonic=lambda: 10., monotonic_ns=lambda: 10_000_000_000)
        with patch.object(runtime, 'time', clock), patch.object(issue_deadline, 'time', clock):
            disposal.prior.envelope(envelope, inputs)
            self.assertEqual(self.chain(), (self.row['result'], self.proof))
            envelope['caller_deadline']['end_ns'] = 1
            with self.assertRaises(runtime.RuntimeUnavailable): disposal.handle('/unit/root', {}, inputs, envelope)
            self.assertIsNone(issue_deadline.end())
