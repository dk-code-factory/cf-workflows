"""Audience checkpoint rules on literal claims, reports and publication rows."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
import action
from prfix import app, core, publishing
from prfix import alternatives, ci_retry, decisions, initial_candidate, splitting
from prfix.prepare import CHECKLIST
from prfix.publication import PublicationError

ROOT = Path('/unit/audience-checkpoint')
SOURCE = 'artifacts/' + 'a' * 64 + '.json'
ASSIGNMENT = 'artifacts/' + 'b' * 64 + '.json'
OUTER = 'artifacts/' + 'c' * 64 + '.json'


def values():
    source_task = {'id': 'reply-source', 'kind': 'reply', 'definition': 'responder',
        'writes': False, 'resources': [], 'checklist': [{'id': 'source-check'}]}
    plan = {'logical_run': 'original-run', 'fingerprint': 'd' * 64,
        'pr': {'owner': 'owner', 'name': 'repo', 'number': 7}, 'tasks': [source_task],
        'definitions': {'audience': 'e' * 64}, 'helper_manifest': {'action.py': 'f' * 64}}
    snapshot = {key: 'original-' + key for key in ('pr', 'author_id', 'actor_id', 'head_repository',
        'head_branch', 'target_branch', 'target_tree', 'base_tree', 'local_tree', 'diff',
        'discussion', 'instructions', 'settings', 'head', 'target', 'local_head')}
    intent = {'kind': 'comment', 'run': plan['logical_run'], 'pr': plan['pr'],
        'sources': [SOURCE], 'body': 'exact original publication'}
    publication = 'response-original'; intent_fingerprint = core.digest(intent)
    task = {'id': 'publication_audience_' + core.digest([publication, intent_fingerprint]),
        'kind': 'publication_audience', 'definition': 'audience', 'definition_digest': plan['definitions']['audience'],
        'implementation': core.digest(plan['helper_manifest']), 'required': True, 'writes': False,
        'cacheable': True, 'head_sensitive': True, 'resources': [], 'checklist': copy.deepcopy(CHECKLIST),
        'publication': {'id': publication, 'fingerprint': intent_fingerprint},
        'assignment': 'Review the exact public intent in payload for its audience. Return a source-backed checklist and audience={fingerprint,suitable,evidence}. Do not publish or change the payload.'}
    assignment = {'task': task, 'snapshot': snapshot, 'payload': {'intent': intent, 'fingerprint': intent_fingerprint}, 'invocation': 1}
    # Explicit protocol fingerprint projection, independent of checkpoint code.
    claim_fingerprint = core.digest([core.digest([app._fingerprint(snapshot, task), assignment['payload']]), 1])
    claim = {'id': 'claim-original', 'task': task['id'], 'state': 'claimed',
        'assignment': ASSIGNMENT, 'fingerprint': claim_fingerprint}
    source_report = {'complete': True, 'checklist': [{'id': 'source-check', 'status': 'completed', 'evidence': ['source']}],
        'evidence': [{'id': 'source', 'path': 'AGENTS.md', 'sha256': '1' * 64}], 'findings': [], 'blockers': []}
    source_fingerprint = app._fingerprint(snapshot, source_task)
    source_row = {'reference': SOURCE, 'task': source_task['id'], 'kind': source_task['kind'],
        'agent': 'agent_' + '2' * 32, 'fingerprint': source_fingerprint, 'report': core.canonical(source_report).decode()}
    source_claim = {'id': 'source-claim', 'task': source_task['id'], 'state': 'complete',
        'report': SOURCE, 'coverage': source_fingerprint, 'agent': source_row['agent']}
    inputs = {'publication': publication, 'task': 'publication_audience'}
    ident = core.digest([plan['logical_run'], 'claim', 'original-operation'])
    fingerprint = core.digest([plan['fingerprint'], inputs])
    checkpoint = {'output': {'invoke': True, 'claim': claim['id']},
        'evidence': {'operation': ident, 'input': fingerprint, 'artifact': OUTER}}
    saved = copy.deepcopy(checkpoint); saved['evidence'].pop('artifact')
    records = {ASSIGNMENT: assignment, SOURCE: {'claim': source_claim['id'], 'agent': source_row['agent'], 'report': source_report},
        OUTER: {'operation': ident, 'input': fingerprint, 'result': saved}}
    return plan, snapshot, intent, inputs, claim, source_row, source_claim, ident, fingerprint, checkpoint, records


class AudienceCheckpointRules(unittest.TestCase):
    def setUp(self):
        (self.plan, self.snapshot, self.intent, self.inputs, self.claim, self.source_row,
            self.source_claim, self.ident, self.fingerprint, self.checkpoint, self.records) = values()
        self.current = copy.deepcopy(self.snapshot)
        self.ledger = SimpleNamespace(db=SimpleNamespace(execute=self.execute))
        self.provider = object()
        self.reads = []
        def read(root, reference):
            self.assertEqual(root, ROOT); self.reads.append(reference)
            return copy.deepcopy(self.records[reference])
        for module in (action, publishing):
            reader = patch.object(module, 'read_artifact', side_effect=read)
            reader.start(); self.addCleanup(reader.stop)
        def source_file(root, name):
            self.assertEqual((root, name), (ROOT, 'AGENTS.md')); return '1' * 64
        reader = patch.object(app, 'source_file', side_effect=source_file)
        reader.start(); self.addCleanup(reader.stop)
        snapshot = patch.object(app, '_snapshot', side_effect=lambda *args: copy.deepcopy(self.current))
        self.capture = snapshot.start(); self.addCleanup(snapshot.stop)

    def execute(self, sql, parameters=()):
        if sql == 'SELECT * FROM claims WHERE id=?':
            row = self.claim if parameters == (self.claim['id'],) else self.source_claim
            self.assertIn(parameters, ((self.claim['id'],), (self.source_claim['id'],)))
        elif sql == 'SELECT * FROM accepted_reports WHERE reference=?':
            self.assertEqual(parameters, (SOURCE,)); row = self.source_row
        elif sql == 'SELECT id,fingerprint,value,state,receipt,audience FROM publication_intents WHERE id=?':
            self.assertEqual(parameters, (self.inputs['publication'],))
            row = (self.inputs['publication'], core.digest(self.intent), core.canonical(self.intent).decode(), 'prepared', '', '')
        elif sql == "SELECT value FROM publication_events WHERE intent=? AND event='response' ORDER BY seq DESC LIMIT 1":
            self.assertEqual(parameters, (self.inputs['publication'],)); row = None
        else: raise AssertionError('unexpected SQL: ' + sql)
        return SimpleNamespace(fetchone=lambda: copy.deepcopy(row))

    def validate(self):
        return action._validate_checkpoint('claim', ROOT, self.provider, self.ledger, self.plan,
            self.inputs, self.ident, self.fingerprint, self.checkpoint)

    def test_other_audience_scope_calls_keep_default_fresh_capture(self):
        for count in (1, 2):
            active, observed = publishing.audience_scope(ROOT, self.provider, self.ledger, self.plan, 'claim', self.inputs)
            self.assertEqual(self.capture.call_count, count)
            self.assertEqual(active['tasks'], [self.records[ASSIGNMENT]['task']])
            self.assertEqual(observed['payload'], self.records[ASSIGNMENT]['payload'])
        self.assertEqual(self.validate(), {'valid': True})

    def test_changed_current_source_is_refused_from_the_one_fresh_snapshot(self):
        self.assertEqual(self.validate(), {'valid': True}); self.capture.reset_mock()
        self.current['discussion'] = 'changed original feedback body'
        self.assertEqual(self.validate(), {'valid': False}); self.capture.assert_called_once()

    def test_foreign_checkpoint_input_or_artifact_identity_refuses_before_capture(self):
        self.assertEqual(self.validate(), {'valid': True}); self.capture.reset_mock()
        original = copy.deepcopy(self.checkpoint)
        for injury in ('input', 'operation', 'output'):
            self.checkpoint = copy.deepcopy(original)
            if injury == 'output': self.checkpoint['output']['claim'] = 'foreign-claim'
            else: self.checkpoint['evidence'][injury] = '0' * 64
            with self.subTest(injury=injury): self.assertEqual(self.validate(), {'valid': False})
        self.capture.assert_not_called()

    def test_completed_claim_keeps_original_historical_reuse_branch(self):
        self.assertEqual(self.validate(), {'valid': True}); self.capture.reset_mock()
        for state in ('complete', 'optional_failed'):
            self.claim['state'] = state
            self.assertEqual(self.validate(), {'valid': True})
        self.capture.assert_not_called()

    def test_original_claim_and_publication_task_identity_guards_remain_effective(self):
        self.assertEqual(self.validate(), {'valid': True}); self.capture.reset_mock()
        self.claim['state'] = 'superseded'
        self.assertEqual(self.validate(), {'valid': False}); self.capture.assert_not_called()
        self.claim['state'] = 'running'; self.source_claim['coverage'] = 'foreign'
        self.assertEqual(self.validate(), {'valid': False}); self.capture.assert_called_once()

    def test_publication_source_reuses_supplied_snapshot_and_checks_exact_original_claim_and_coverage(self):
        self.assertEqual(publishing._source(ROOT, self.provider, self.ledger, self.plan, SOURCE, snapshot=self.snapshot), self.source_row)
        self.capture.assert_not_called()
        original = copy.deepcopy(self.source_claim)
        for field, value in (('task', 'foreign'), ('agent', 'agent_' + '0' * 32),
                ('state', 'claimed'), ('report', OUTER), ('coverage', 'foreign')):
            self.source_claim = {**original, field: value}
            with self.subTest(field=field), self.assertRaises(PublicationError):
                publishing._source(ROOT, self.provider, self.ledger, self.plan, SOURCE, snapshot=self.snapshot)
        self.capture.assert_not_called()
