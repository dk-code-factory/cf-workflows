"""Uncertain absent geometry remains historical proof rather than completion."""
import copy
import hashlib
import unittest

import tests.dk_pr_fix
from prfix import issue_restore as codec


class UnknownAbsentRestoreRules(unittest.TestCase):
    def setUp(self):
        self.owner = {'logical_run': 'issue', 'provenance': {'workspace_digest': 'a' * 64}}
        self.key = codec.digest(self.owner); self.namespace = '/unit/original/namespace'
        self.owner_ref = 'artifacts/' + 'b' * 64 + '.json'; self.marker_ref = 'artifacts/' + 'c' * 64 + '.json'
        self.intent = 'artifacts/' + 'd' * 64 + '.json'
        self.marker = {'version': 1, 'kind': 'issue-assessment-owner-v1', 'owner': self.owner_ref, 'key': self.key,
            'path': 'issue-assessments/' + self.key, 'parent': [1, 2, 1000, 0o700], 'directory': [1, 3, 1000, 0o700]}
        self.binding = {'state': 'uncertain', 'intent': self.intent, 'result': None, 'evidence': [self.intent]}
        self.prefix = 'mounted/' + 'a' * 64 + '/'
        self.run = 'runs/' + hashlib.sha256(b'issue').hexdigest() + '.sqlite'
        self.manifest = {'format': codec.FORMAT, 'suite': 'cf-workflows', 'installation': None, 'engine': None,
            'configuration': None, 'stores': {self.prefix + self.run: {'store': 'run', 'schema_version': 3, 'sha256': 'e' * 64}},
            'files': {self.prefix + ref: {'file': 'artifact', 'sha256': ref[10:-5]}
                for ref in (self.marker_ref, self.owner_ref, self.intent)},
            'directories': {self.prefix + 'issue-assessments': 0o700}}
        self.artifacts = {}
        self.proof = {'version': 2, 'kind': codec.UNKNOWN_ABSENCE_PROOF, 'geometry': 'uncertain-absent',
            'key': self.key, 'owner': self.owner_ref, 'marker': self.marker_ref, 'namespace': self.namespace,
            'backup': self.save(self.manifest), 'previous': None, 'run_sha256': 'e' * 64,
            'disposition_intent': self.intent, 'disposition_state': 'uncertain', 'disposition_result': None,
            'parent': [4, 5, 1000, 0o700], 'directory': None}
        self.row = self.row_for(self.proof)

    def save(self, value):
        reference = 'artifacts/' + codec.digest(value) + '.json'
        self.artifacts[reference] = copy.deepcopy(value); return reference

    def row_for(self, proof):
        return {'id': codec.absence_operation(self.key, proof), 'kind': codec.ABSENCE_KIND,
            'input': codec.digest(proof), 'state': 'complete', 'result': self.save(proof)}

    def chain(self, rows=None, read=None):
        return codec.absence_chain([self.row] if rows is None else rows, owner=self.owner, marker=self.marker,
            marker_reference=self.marker_ref, namespace=self.namespace, binding=self.binding,
            read=read or (lambda reference: copy.deepcopy(self.artifacts[reference])))

    def test_closed_v2_manifest_and_linear_chain_never_infer_completion(self):
        self.assertEqual(self.chain(), (self.row['result'], self.proof))
        for invalid in (None, [], True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError): self.chain(read=lambda ref: invalid)
        for field, value in (('version', True), ('version', 1), ('version', 3), ('geometry', 'complete'),
                ('kind', codec.ABSENCE_PROOF), ('directory', [0, 0, 0, 0o700]), ('disposition_state', 'complete'),
                ('disposition_result', self.intent), ('extra', True), ('namespace', '/foreign'),
                ('previous', self.row['result'])):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.chain([self.row_for({**self.proof, field: value})])
        self.assertEqual(self.binding['state'], 'uncertain'); self.assertIsNone(self.binding['result'])

    def test_uncertain_absent_manifest_cannot_contain_key_or_any_child_entry(self):
        self.chain()
        for group in ('files', 'stores', 'directories'):
            for suffix in ('', '/unexpected'):
                manifest = copy.deepcopy(self.manifest); manifest[group][self.prefix + self.marker['path'] + suffix] = 0o700
                proof = {**self.proof, 'backup': self.save(manifest)}
                with self.subTest(group=group, suffix=suffix), self.assertRaises(ValueError): self.chain([self.row_for(proof)])

    def test_v2_history_remains_bounded_and_rejects_duplicate_references_and_forks(self):
        self.chain(); self.assertIsNone(self.chain([]))
        with self.assertRaisesRegex(ValueError, 'bounded'): self.chain([self.row] * 129)
        with self.assertRaisesRegex(ValueError, 'duplicate'): self.chain([self.row] * 2)
        proof = copy.deepcopy(self.proof); proof['parent'][1] += 1
        with self.assertRaisesRegex(ValueError, 'forks'): self.chain([self.row, self.row_for(proof)])

    def test_v1_pending_predecessor_retains_own_directory_before_v2_absent_tip(self):
        manifest = copy.deepcopy(self.manifest); manifest['directories'][self.prefix + self.marker['path']] = 0o700
        v1 = {key: value for key, value in self.proof.items() if key != 'geometry'}
        v1.update(version=1, kind=codec.ABSENCE_PROOF, directory=[4, 6, 1000, 0o700], backup=self.save(manifest))
        predecessor = self.row_for(v1)
        manifest = copy.deepcopy(self.manifest)
        manifest['files'][self.prefix + predecessor['result']] = {'file': 'artifact', 'sha256': predecessor['result'][10:-5]}
        v2 = {**self.proof, 'previous': predecessor['result'], 'backup': self.save(manifest)}
        tip = self.row_for(v2)
        self.assertEqual(self.chain([predecessor, tip]), (tip['result'], v2))
        self.assertEqual(self.artifacts[predecessor['result']]['directory'], [4, 6, 1000, 0o700])
        self.assertIsNone(v2['directory']); self.assertEqual(self.binding['state'], 'uncertain')

    def test_v2_proof_cannot_relabel_a_completed_binding_as_uncertain(self):
        self.chain(); result = 'artifacts/' + 'f' * 64 + '.json'
        self.binding = {**self.binding, 'state': 'complete', 'result': result}
        manifest = copy.deepcopy(self.manifest); manifest['files'][self.prefix + result] = {'file': 'artifact', 'sha256': result[10:-5]}
        proof = {**self.proof, 'disposition_state': 'complete', 'disposition_result': result, 'backup': self.save(manifest)}
        with self.assertRaisesRegex(ValueError, 'association'): self.chain([self.row_for(proof)])
