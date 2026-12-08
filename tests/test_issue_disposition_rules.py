"""Disposition authority and retained intent guards without physical removal."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import issue_disposition as disposal, runtime_controls as runtime
from prfix.core import digest

ROOT = Path('/unit/issue-disposition')
INTENT = 'artifacts/' + '1' * 64 + '.json'
TOMBSTONE = 'artifacts/' + '2' * 64 + '.json'
STATUS = 'artifacts/' + '3' * 64 + '.json'


class RetainedStatusBoundary(BaseException):
    """All intent guards passed and the next committed status read was reached."""


def disposition_values():
    owner = {'root_run_id': 'a' * 32, 'provenance': {'workspace_digest': 'b' * 64}}
    owner_ref = 'artifacts/' + '4' * 64 + '.json'
    inputs = {'plan': 'artifacts/' + '5' * 64 + '.json', 'task': 'original-alternatives',
        'terminal': 'artifacts/' + '6' * 64 + '.json'}
    receipt = {'evidence': {'artifact': 'artifacts/' + '7' * 64 + '.json'}}
    plan = {'fingerprint': '8' * 64}
    ident = digest([disposal._OPERATION, owner_ref, receipt['evidence']['artifact']])
    fingerprint = digest([plan['fingerprint'], owner_ref, inputs])
    intent = {'version': 1, 'kind': 'issue-assessment-finalized-disposition-v1',
        'owner': owner_ref, 'key': digest(owner), 'operation': ident, 'input': fingerprint,
        'inputs': copy.deepcopy(inputs), 'receipt': receipt['evidence']['artifact'], 'status': STATUS,
        'terminal': inputs['terminal'], 'marker_reference': 'artifacts/' + '9' * 64 + '.json',
        'marker': {'kind': 'original-physical-owner'}, 'physical_marker': [1, 2, 3], 'restore_tip': None,
        'files': {'issue.alignment.sqlite': {'sha256': 'a' * 64}}}
    row = {'id': digest(['issue_assessment_disposition', digest(owner)]), 'kind': 'issue_assessment_disposition',
        'input': digest(owner), 'state': 'uncertain', 'result': INTENT}
    tombstone = {'version': 1, 'kind': 'issue-assessment-disposed-v1', 'intent': INTENT,
        'owner': owner_ref, 'key': digest(owner), 'terminal': inputs['terminal'], 'absent': True}
    return owner, owner_ref, inputs, receipt, plan, ident, fingerprint, intent, row, tombstone


class IssueDispositionRules(unittest.TestCase):
    def setUp(self):
        (self.owner, self.owner_ref, self.inputs, self.receipt, self.plan, self.ident,
            self.fingerprint, self.intent, self.row, self.tombstone) = disposition_values()
        self.reads = []; self.queries = []
        def execute(sql, parameters):
            self.assertEqual((sql, parameters), ('SELECT * FROM operations WHERE id=?',
                (digest(['issue_assessment_disposition', digest(self.owner)]),)))
            self.queries.append((sql, parameters))
            return SimpleNamespace(fetchone=lambda: copy.deepcopy(self.row))
        self.ledger = SimpleNamespace(db=SimpleNamespace(execute=execute, in_transaction=False))
        def read(root, reference):
            self.assertEqual(root, ROOT); self.reads.append(reference)
            if reference == STATUS: raise RetainedStatusBoundary
            return copy.deepcopy({INTENT: self.intent, TOMBSTONE: self.tombstone, self.inputs['plan']: self.plan}[reference])
        # Both module references are the same retained artifact read port;
        # _intent and the real _status validator are never replaced.
        for module in (disposal, disposal.issue):
            reader = patch.object(module, 'read_artifact', side_effect=read)
            reader.start(); self.addCleanup(reader.stop)

    def bound(self):
        return disposal._intent(ROOT, self.ledger, self.owner, self.owner_ref, self.receipt,
            self.inputs, self.ident, self.fingerprint)

    def test_private_authority_requires_original_seal_and_transaction_before_prior_reads(self):
        with self.assertRaises(runtime.RuntimeUnavailable): disposal._Authority(object(), ROOT, self.plan, self.inputs, {})
        authority = disposal._Authority(disposal._SEAL, ROOT, self.plan, self.inputs, {})
        self.assertIs(authority.plan, self.plan)
        with self.assertRaises(runtime.RuntimeUnavailable): authority.read(self.ledger)
        self.assertEqual(self.queries, []); self.assertEqual(self.reads, [])

    def test_absent_disposition_intent_is_a_readonly_absence_decision(self):
        self.row = None
        self.assertIsNone(self.bound())
        self.assertEqual(len(self.queries), 1); self.assertEqual(self.reads, [])

    def test_pending_disposition_requires_exact_original_row_and_intent_before_status_read(self):
        with self.assertRaises(RetainedStatusBoundary): self.bound()
        self.assertEqual(self.reads, [INTENT, self.inputs['plan'], STATUS])
        original_row, original_intent = copy.deepcopy((self.row, self.intent))
        for location, field, bad in (('row', 'kind', 'foreign'), ('row', 'input', '0' * 64),
                ('row', 'state', 'pending'), ('intent', 'version', True), ('intent', 'kind', 'foreign'),
                ('intent', 'owner', 'foreign'), ('intent', 'key', '0' * 64), ('intent', 'operation', 'foreign'),
                ('intent', 'input', '0' * 64), ('intent', 'inputs', {**self.inputs, 'task': 'foreign'}),
                ('intent', 'receipt', 'foreign'), ('intent', 'terminal', 'foreign')):
            self.row, self.intent = copy.deepcopy((original_row, original_intent)); self.reads.clear()
            (self.row if location == 'row' else self.intent)[field] = bad
            with self.subTest(location=location, field=field), self.assertRaises(runtime.RuntimeUnavailable): self.bound()
            self.assertEqual(self.reads, [INTENT])

    def test_completed_tombstone_cannot_replace_exact_intent_owner_or_absence(self):
        self.row.update(state='complete', result=TOMBSTONE)
        with self.assertRaises(RetainedStatusBoundary): self.bound()
        self.assertEqual(self.reads, [TOMBSTONE, INTENT, self.inputs['plan'], STATUS])
        original = copy.deepcopy(self.tombstone)
        for field, bad in (('version', True), ('kind', 'foreign'), ('owner', 'foreign'),
                ('key', '0' * 64), ('terminal', 'foreign'), ('absent', False)):
            self.tombstone = {**original, field: bad}; self.reads.clear()
            with self.subTest(field=field), self.assertRaises(runtime.RuntimeUnavailable): self.bound()
            self.assertEqual(self.reads, [TOMBSTONE])
