"""Audience operation entry and evidence rules with literal retained values."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import app, core, native_controls, publishing
from prfix import alternatives, ci_retry, decisions, drafting, feedback, initial_candidate, responses, splitting
from prfix import prepare  # Preload audience_scope's checklist declaration.
from prfix.publication import PublicationError

ROOT = Path('/unit/audience-operation')
SOURCE = 'artifacts/' + 'a' * 64 + '.json'
ASSIGNMENT = 'artifacts/' + 'b' * 64 + '.json'
AGENT = 'agent_' + 'c' * 32
EVIDENCE = b'literal source evidence\n'


class ReadBoundary(BaseException):
    """The real rules reached the next retained-row port."""


def operation_values():
    task = {'id': 'publication-audience-original', 'kind': 'publication_audience',
        'definition': 'audience', 'writes': False, 'required': True, 'checklist': [], 'resources': []}
    source_task = {'id': 'reply-original', 'kind': 'reply', 'definition': 'responder',
        'writes': False, 'required': True, 'checklist': [], 'resources': []}
    snapshot = {key: 'original-' + key for key in ('pr', 'author_id', 'actor_id', 'head_repository',
        'head_branch', 'target_branch', 'target_tree', 'base_tree', 'local_tree', 'diff',
        'discussion', 'instructions', 'settings')}
    plan = {'logical_run': 'original-run', 'tasks': [task], 'mode': 'fix',
        'pr': {'owner': 'owner', 'name': 'repo', 'number': 7},
        'helper_manifest': {'action.py': 'd' * 64}, 'definitions': {'audience': 'e' * 64}}
    report = {'complete': True, 'checklist': [], 'findings': [], 'blockers': [],
        'evidence': [{'id': 'source', 'path': 'source.txt', 'sha256': hashlib.sha256(EVIDENCE).hexdigest()}]}
    claim = {'id': 'claim-original', 'task': task['id'], 'assignment': ASSIGNMENT, 'state': 'claimed', 'agent': ''}
    assignment = {'task': copy.deepcopy(task), 'findings': [], 'snapshot': copy.deepcopy(snapshot)}
    source_fingerprint = app._fingerprint(snapshot, source_task)
    source_row = {'reference': SOURCE, 'task': source_task['id'], 'kind': 'reply',
        'agent': AGENT, 'report': core.canonical(report).decode(), 'fingerprint': source_fingerprint}
    source_claim = {'id': 'source-claim', 'task': source_task['id'], 'state': 'complete',
        'agent': AGENT, 'report': SOURCE, 'coverage': source_fingerprint}
    intent = {'kind': 'comment', 'run': plan['logical_run'], 'pr': plan['pr'], 'sources': [SOURCE], 'body': 'exact original reply'}
    return plan, snapshot, report, claim, assignment, source_task, source_row, source_claim, intent


class AudienceOperationRules(unittest.TestCase):
    def setUp(self):
        (self.plan, self.snapshot, self.report, self.claim, self.assignment, self.source_task,
            self.source_row, self.source_claim, self.intent) = operation_values()
        self.current = copy.deepcopy(self.snapshot)
        self.publication_exists = True; self.source_exists = True
        self.sql = []
        self.ledger = SimpleNamespace(db=SimpleNamespace(execute=self.execute))
        self.inputs = {'claim': self.claim['id'], 'agent': AGENT, 'report': self.report, 'round': 0}
        def read(root, reference):
            self.assertEqual(root, ROOT)
            if reference == ASSIGNMENT: return copy.deepcopy(self.assignment)
            self.assertEqual(reference, SOURCE)
            return {'claim': self.source_claim['id'], 'agent': AGENT, 'report': copy.deepcopy(self.report)}
        for module in (app, publishing):
            reader = patch.object(module, 'read_artifact', side_effect=read)
            reader.start(); self.addCleanup(reader.stop)
        def source_file(root, name):
            self.assertEqual((root, name), (ROOT, 'source.txt')); return hashlib.sha256(EVIDENCE).hexdigest()
        reader = patch.object(app, 'source_file', side_effect=source_file)
        reader.start(); self.addCleanup(reader.stop)
        snapshot = patch.object(app, '_snapshot', side_effect=lambda *args: copy.deepcopy(self.current))
        self.capture = snapshot.start(); self.addCleanup(snapshot.stop)
        def lexists(path):
            self.assertIn(path, (native_controls.PACKAGE / native_controls.MANIFEST,
                native_controls.PACKAGE / native_controls.ORIGINALS))
            return False
        mounted = patch.object(native_controls, 'os', SimpleNamespace(path=SimpleNamespace(lexists=lexists)))
        mounted.start(); self.addCleanup(mounted.stop)

    def execute(self, sql, parameters=()):
        self.sql.append((sql, parameters))
        if sql == 'SELECT * FROM claims WHERE id=?':
            self.assertIn(parameters, ((self.claim['id'],), (self.source_claim['id'],)))
            row = self.claim if parameters == (self.claim['id'],) else self.source_claim
        elif sql == 'SELECT * FROM accepted_reports WHERE reference=?':
            self.assertEqual(parameters, (SOURCE,)); row = self.source_row if self.source_exists else None
        elif sql == 'SELECT id,fingerprint,value,state,receipt,audience FROM publication_intents WHERE id=?':
            self.assertEqual(parameters, ('response-original',))
            row = ('response-original', core.digest(self.intent), core.canonical(self.intent).decode(), 'prepared', '', '') if self.publication_exists else None
        elif sql == 'SELECT canonical_id FROM publication_aliases WHERE id=?':
            self.assertEqual(parameters, ('response-original',)); row = None
        elif sql == "SELECT value FROM publication_events WHERE intent=? AND event='response' ORDER BY seq DESC LIMIT 1":
            self.assertEqual(parameters, ('response-original',)); row = None
        elif sql in ("SELECT 1 FROM report_rejections WHERE claim_id=? AND round=?",
                "SELECT id FROM claims WHERE task=? AND state IN ('claimed','incomplete') LIMIT 1"):
            raise ReadBoundary
        else: raise AssertionError('unexpected SQL: ' + sql)
        return SimpleNamespace(fetchone=lambda: copy.deepcopy(row))

    def scope(self, operation='claim'):
        plan = {**self.plan, 'tasks': [self.source_task]}
        return publishing.audience_scope(ROOT, None, self.ledger, plan, operation,
            {'publication': 'response-original', 'task': 'publication_audience', 'claim': self.claim['id']})

    def accept(self, inputs=None):
        return app.accept(ROOT, None, self.ledger, self.plan, self.inputs if inputs is None else inputs)

    def test_foreign_source_and_original_intent_identity_are_still_checked(self):
        active, observed = self.scope()
        self.assertEqual(active['tasks'][0]['publication'], {'id': 'response-original', 'fingerprint': core.digest(self.intent)})
        self.assertEqual(observed['payload']['intent'], self.intent)
        self.source_exists = False
        with self.assertRaisesRegex(PublicationError, 'not an accepted original report'): self.scope()
        self.source_exists = True; self.publication_exists = False
        with self.assertRaisesRegex(PublicationError, 'unknown publication intent'): self.scope()

    def test_next_native_callback_observes_changed_source_and_refuses(self):
        self.scope(); self.capture.reset_mock()
        self.current['discussion'] = 'changed original feedback'
        with self.assertRaisesRegex(PublicationError, 'source no longer covers'): self.scope('turn_result')
        self.capture.assert_called_once()

    def test_wrong_native_agent_and_forged_report_never_gain_coverage(self):
        with self.assertRaises(ReadBoundary): self.accept()
        self.sql.clear()
        with self.assertRaisesRegex(ValueError, 'native agent'):
            self.accept({**self.inputs, 'agent': 'not-an-engine-agent'})
        self.assertEqual(self.sql, [('SELECT * FROM claims WHERE id=?', (self.claim['id'],))])
        self.claim['agent'] = 'agent_' + '0' * 32
        with self.assertRaisesRegex(ValueError, 'native session'): self.accept()
        self.claim['agent'] = ''
        bad = copy.deepcopy(self.report); bad['evidence'][0]['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'source evidence'): self.accept({**self.inputs, 'report': bad})

    def test_plain_task_cannot_consume_internal_audience_observation(self):
        task = self.plan['tasks'][0]
        with self.assertRaises(ReadBoundary):
            app.prepare_claim(ROOT, None, self.ledger, self.plan, {'task': task['id']}, _audience_snapshot=self.snapshot)
        self.capture.assert_not_called(); self.sql.clear()
        for kind, writes in (('reply', False), ('publication_audience', True)):
            changed = {**task, 'kind': kind, 'writes': writes}
            with self.subTest(kind=kind, writes=writes), self.assertRaisesRegex(ValueError, 'exact read-only publication task'):
                app.prepare_claim(ROOT, None, self.ledger, {**self.plan, 'tasks': [changed]},
                    {'task': task['id']}, _audience_snapshot=self.snapshot)
        self.capture.assert_not_called(); self.assertEqual(self.sql, [])

    def test_default_direct_audience_claim_captures_again_without_internal_observation(self):
        for count in (1, 2):
            with self.assertRaises(ReadBoundary):
                app.prepare_claim(ROOT, None, self.ledger, self.plan, {'task': self.claim['task']})
            self.assertEqual(self.capture.call_count, count)
