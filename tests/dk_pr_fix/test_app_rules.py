"""Application report and assignment decisions using literal records and read ports."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import tests.dk_pr_fix
from prfix import app, native_controls
from prfix.core import canonical
from prfix.prepare import CHECKLIST

REVIEWER = 'agent_' + '1' * 32
VERIFIER = 'agent_' + '2' * 32
FIXER = 'agent_' + '3' * 32
AUTH = {'request_id': 'user-1', 'instruction': 'Fix and publish this PR; merge when ready', 'source': 'chat:1'}


def report_value(**values):
    result = {'complete': True,
        'checklist': [{'id': item['id'], 'status': 'completed', 'evidence': ['source']} for item in CHECKLIST],
        'findings': [], 'evidence': [{'id': 'source', 'path': 'code.py', 'sha256': 'f' * 64}], 'blockers': []}
    result.update(values)
    return result


def finding_value():
    return {'id': 'original-review:R1', 'original_id': 'R1', 'agent': REVIEWER,
            'text': 'A sourced original defect', 'sources': ['source']}


def disposition_value(**values):
    result = {'finding_id': 'original-review:R1', 'status': 'confirmed',
              'sources': ['source'], 'reason': 'Independent source verification'}
    result.update(values)
    return result


class AppRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('application rule crossed I/O boundary: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        self.provider = object()
        self.ledger = SimpleNamespace(db=Mock())
        self.task = {'id': 'review', 'kind': 'review', 'checklist': CHECKLIST}
        self.plan = {'instructions': 'Review the original source.', 'tasks': [self.task], 'authorizations': {}}
        self.assignment = {'findings': [finding_value()]}

    def dispositions(self, report, *, kind='verification', agent=VERIFIER):
        return app._dispositions(self.root, self.ledger, self.plan, {'kind': kind}, report, agent, self.assignment)

    def test_empty_and_forged_evidence_checklists_cannot_complete(self):
        report = report_value()
        with patch.object(app, 'source_file', return_value='f' * 64) as source:
            self.assertTrue(app.verify_report(self.root, self.task, report))
            source.assert_called_once_with(self.root, 'code.py')
            for mutate in (
                lambda r: r.update(evidence=[]),
                lambda r: r['evidence'][0].update(sha256='0' * 64),
                lambda r: r.update(checklist=[]),
                lambda r: r['checklist'][0].update(evidence=['forged']),
                lambda r: r['checklist'].append(copy.deepcopy(r['checklist'][0])),
                lambda r: r.update(complete='true'),
            ):
                changed = copy.deepcopy(report)
                mutate(changed)
                with self.subTest(report=changed), self.assertRaises(ValueError):
                    app.verify_report(self.root, self.task, changed)
            report['complete'] = False
            report['checklist'][-1]['status'] = 'incomplete'
            self.assertFalse(app.verify_report(self.root, self.task, report))
        self.ledger.db.execute.assert_not_called()

    def test_report_blockers_and_incomplete_checks_never_grant_completion(self):
        with patch.object(app, 'source_file', return_value='f' * 64):
            self.assertTrue(app.verify_report(self.root, self.task, report_value()))
            self.assertFalse(app.verify_report(self.root, self.task, report_value(blockers=['Needs source repair'])))
            partial = report_value()
            partial['checklist'][0].update(status='incomplete', evidence=[])
            self.assertFalse(app.verify_report(self.root, self.task, partial))
            for blockers in ('blocked', [3]):
                with self.subTest(blockers=blockers), self.assertRaisesRegex(ValueError, 'invalid blocker'):
                    app.verify_report(self.root, self.task, report_value(blockers=blockers))

    def test_wire_errors_do_not_retain_invalid_findings(self):
        claim = {'id': 'claim', 'task': 'review', 'state': 'claimed', 'agent': REVIEWER}
        original = {'id': 'R1', 'text': 'Original defect', 'sources': ['source']}
        with patch.object(app, '_claim', return_value=claim) as retained, \
             patch.object(app, '_assignment_contract', return_value=self.assignment) as assignment, \
             patch.object(native_controls, 'inspection_only', return_value=False), \
             patch.object(app, 'source_file', return_value='f' * 64):
            for findings in ([original, {**original, 'text': 'Different defect with the same ID'}],
                             [{**original, 'sources': ['unknown']}]):
                for fields in ({'deliverables': '[]'}, {'operations': ['null']}):
                    with self.subTest(findings=findings, fields=fields), self.assertRaisesRegex(ValueError, 'finding sources'):
                        app.accept(self.root, self.provider, self.ledger, self.plan,
                            {'claim': 'claim', 'agent': REVIEWER, 'report': report_value(findings=findings, **fields)})
            self.assertEqual(retained.call_args_list, [call(self.ledger, 'claim')] * 4)
            self.assertEqual(assignment.call_args_list, [call(self.root, self.plan, self.task, claim)] * 4)
            self.ledger.db.execute.assert_not_called()
            corrected = app.decode_native_report(report_value(findings=[original], deliverables='{}'))
            self.assertTrue(app.verify_report(self.root, self.task, corrected))
            self.assertEqual(corrected['findings'], [original])
            self.assertEqual(corrected['deliverables'], {})

    def test_fresh_review_assignments_do_not_receive_prior_reviewer_hypotheses(self):
        original = finding_value()
        tasks = [self.task, {'id': 'finding_verification', 'kind': 'verification'},
                 {'id': 'finding_fix', 'kind': 'fix'}]
        snapshot, payload = {'paths': ['code.py']}, {'selected': 'original'}
        row = {'report': canonical({'dispositions': [disposition_value()]}).decode()}
        self.ledger.db.execute.return_value = [row]
        with patch.object(app, 'candidates', return_value=[original]) as candidates, \
             patch.object(app, '_retained_fix', return_value=None) as retained_fix:
            review = app._initial_assignment(self.root, self.provider, self.ledger, self.plan,
                tasks[0], snapshot, payload, 'claim', 'invocation')
            self.assertEqual(review['findings'], [])
            candidates.assert_not_called()
            self.ledger.db.execute.assert_not_called()
            for task in tasks[1:]:
                assignment = app._initial_assignment(self.root, self.provider, self.ledger, self.plan,
                    task, snapshot, payload, 'claim', 'invocation')
                self.assertEqual(assignment['findings'], [original])
                self.assertEqual(assignment['snapshot'], snapshot)
                self.assertEqual(assignment['payload'], payload)
                self.assertEqual(assignment['task'], task)
            self.assertEqual(candidates.call_args_list, [call(self.root, self.ledger, self.plan)] * 2)
            retained_fix.assert_called_once_with(self.root, self.ledger, original['id'])
        self.ledger.db.execute.assert_called_once_with("SELECT report FROM accepted_reports WHERE kind='verification' ORDER BY rowid")

    def test_latest_verification_selects_only_confirmed_originals_for_fixer(self):
        original = finding_value()
        other = {**original, 'id': 'original-review:R2'}
        rows = [{'report': canonical({'dispositions': [disposition_value(status='rejected'),
            disposition_value(finding_id=other['id'])]}).decode()},
            {'report': canonical({'dispositions': [disposition_value(),
            disposition_value(finding_id=other['id'], status='rejected')]}).decode()}]
        self.ledger.db.execute.return_value = rows
        with patch.object(app, 'candidates', return_value=[original, other]), \
             patch.object(app, '_retained_fix', return_value={'commit': 'original-fix'}) as retained:
            assignment = app._initial_assignment(self.root, self.provider, self.ledger, self.plan,
                {'id': 'finding_fix', 'kind': 'fix'}, {'paths': ['code.py']}, {}, 'claim', 'invocation')
        self.assertEqual(assignment['findings'], [original])
        self.assertEqual(assignment['verified_existing_fixes'], {original['id']: {'commit': 'original-fix'}})
        retained.assert_called_once_with(self.root, self.ledger, original['id'])

    def test_independent_verifier_must_account_for_every_original_finding(self):
        report = report_value(dispositions=[disposition_value()])
        self.assertIsNone(self.dispositions(report))
        with self.assertRaisesRegex(ValueError, 'independent native'):
            self.dispositions(report, agent=REVIEWER)
        with self.assertRaisesRegex(app.ReportContractError, 'omitted original'):
            self.dispositions(report_value(dispositions=[]))
        self.assertIsNone(self.dispositions(report))
        self.ledger.db.execute.assert_not_called()

    def test_verification_rejects_duplicate_unknown_unreasoned_or_invalid_verdicts(self):
        disposition = disposition_value()
        for values in ([disposition, disposition], [disposition_value(finding_id='unassigned')],
                       [disposition_value(reason='')], [disposition_value(status='fixed')]):
            with self.subTest(values=values), self.assertRaisesRegex(app.ReportContractError, 'account for original'):
                self.dispositions(report_value(dispositions=values))
        self.assertIsNone(self.dispositions(report_value(dispositions=[disposition_value(status='rejected')])))

    def test_forged_disposition_sources_are_not_evidence(self):
        for sources in (['forged'], ['source', 'artifacts/original.json'], [], 'source', [1]):
            with self.subTest(sources=sources), self.assertRaisesRegex(app.ReportContractError, 'only evidence IDs'):
                self.dispositions(report_value(dispositions=[disposition_value(sources=sources)]))
        self.assertIsNone(self.dispositions(report_value(dispositions=[disposition_value(sources=['source'])])))
        self.ledger.db.execute.assert_not_called()

    def test_accepted_and_deferred_findings_require_exact_bound_user_authority(self):
        for status in ('accepted', 'deferred'):
            report = report_value(dispositions=[disposition_value(status=status, authorization=copy.deepcopy(AUTH))])
            self.plan['authorizations'] = {}
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, 'exact retained user authority'):
                self.dispositions(report, kind='fix', agent=FIXER)
            self.plan['authorizations']['finding:' + finding_value()['id']] = copy.deepcopy(AUTH)
            self.assertIsNone(self.dispositions(report, kind='fix', agent=FIXER))
            for key in AUTH:
                changed = copy.deepcopy(report)
                changed['dispositions'][0]['authorization'][key] = 'different authority'
                with self.subTest(status=status, field=key), self.assertRaisesRegex(ValueError, 'exact retained user authority'):
                    self.dispositions(changed, kind='fix', agent=FIXER)
        self.ledger.db.execute.assert_not_called()

    def test_fixed_disposition_requires_changes_or_verified_retained_fix(self):
        report = report_value(dispositions=[disposition_value(status='fixed')])
        with patch.object(app, '_retained_fix', return_value=None) as retained:
            with self.assertRaisesRegex(app.ReportContractError, 'verified code changes'):
                self.dispositions(report, kind='fix', agent=FIXER)
            retained.assert_called_once_with(self.root, self.ledger, finding_value()['id'])
        with patch.object(app, '_retained_fix', return_value={'commit': 'original-fix'}) as retained:
            self.assertIsNone(self.dispositions(report, kind='fix', agent=FIXER))
            retained.assert_called_once_with(self.root, self.ledger, finding_value()['id'])
        with patch.object(app, '_retained_fix') as retained:
            self.assertIsNone(self.dispositions({**report, 'changes': [{'path': 'code.py'}]}, kind='fix', agent=FIXER))
            retained.assert_not_called()

    def test_rejected_finding_correction_preserves_original_until_accepted(self):
        original = {'id': 'R1', 'text': 'Original defect', 'sources': ['source']}
        row = {'report': canonical({'findings': [original]}).decode()}
        claim = {'id': 'claim'}
        def rows(query, parameters):
            self.assertEqual(parameters, ('claim',))
            if query == 'SELECT report FROM submissions WHERE claim_id=?':
                return []
            self.assertEqual(query, 'SELECT report FROM report_rejections WHERE claim_id=?')
            return [row]
        self.ledger.db.execute.side_effect = rows
        self.assertIsNone(app._preserve_rejected_findings(self.ledger, claim, report_value(findings=[original])))
        for findings in ([], [{**original, 'text': 'Rewritten'}], [{**original, 'sources': ['other']}]):
            with self.subTest(findings=findings), self.assertRaisesRegex(ValueError, 'lost or rewrote'):
                app._preserve_rejected_findings(self.ledger, claim, report_value(findings=findings))
        self.ledger.db.execute.side_effect = lambda query, parameters: [row]
        self.assertIsNone(app._preserve_rejected_findings(self.ledger, claim, report_value()))

    def test_submitted_continuation_keeps_finding_text_and_sources(self):
        original = {'id': 'R1', 'text': 'Original defect', 'sources': ['source']}
        row = {'report': canonical({'findings': [original]}).decode()}
        self.ledger.db.execute.return_value = [row]
        for findings in ([], [original], [{**original, 'location': {'kind': 'file', 'path': 'code.py', 'line': 1}}]):
            self.assertIsNone(app._preserve_submitted_findings(self.ledger, {'id': 'claim'}, report_value(findings=findings), 2))
        for change in ({'text': 'Reworded'}, {'sources': ['other']}):
            with self.subTest(change=change), self.assertRaisesRegex(app.ReportContractError, 'rewrote original finding R1'):
                app._preserve_submitted_findings(self.ledger, {'id': 'claim'}, report_value(findings=[{**original, **change}]), 2)
        self.assertEqual(self.ledger.db.execute.call_args_list,
            [call('SELECT report FROM submissions WHERE claim_id=? AND round<?', ('claim', 2))] * 5)
