"""Publishing facade rules with literal accepted reports and narrow memory ports."""
import copy
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix
from prfix import app, publishing, registry
from prfix.core import canonical, digest, identity
from prfix.prepare import CHECKLIST
from prfix.publication import PublicationError
from .test_publishing import PRODUCER, AUDIENCE, VERIFIER
from .test_publication import AUTH, BASE, GRANTS, HEAD, FakeGitHub, review_page, review_request


class MemoryReports:
    def __init__(self):
        self.reports, self.claims, self.calls = {}, {}, []

    def execute(self, query, parameters=()):
        self.calls.append((query, parameters))
        if query == 'SELECT * FROM accepted_reports ORDER BY rowid': rows = list(self.reports.values())
        elif query == 'SELECT * FROM accepted_reports WHERE reference=?':
            row = self.reports.get(parameters[0]); rows = [row] if row else []
        elif query == 'SELECT * FROM claims WHERE id=?':
            row = self.claims.get(parameters[0]); rows = [row] if row else []
        elif query == "SELECT * FROM claims WHERE task=? AND state='complete' AND coverage=? ORDER BY rowid DESC":
            rows = [row for row in reversed(list(self.claims.values())) if row['task'] == parameters[0] and row['state'] == 'complete' and row['coverage'] == parameters[1]]
        elif query.startswith('SELECT s.claim_id,s.round,s.agent,s.report,c.task,c.assignment FROM submissions'): return []
        elif query == 'SELECT reference FROM accepted_reports WHERE kind=? ORDER BY rowid DESC LIMIT 1': rows = []
        elif query == 'SELECT reference FROM accepted_reports WHERE reference=?':
            rows = [(parameters[0],)] if parameters[0] in self.reports else []
        elif query == 'SELECT * FROM accepted_reports WHERE task=? ORDER BY rowid DESC LIMIT 1':
            rows = [row for row in reversed(list(self.reports.values())) if row['task'] == parameters[0]]
        elif query.startswith('INSERT OR IGNORE INTO accepted_reports('):
            reference, task, kind, fingerprint, agent, report = parameters
            self.reports.setdefault(reference, dict(reference=reference, task=task, kind=kind, fingerprint=fingerprint, agent=agent, report=report))
            rows = []
        else: raise AssertionError('unexpected publishing query: ' + query)
        return SimpleNamespace(fetchone=lambda: copy.deepcopy(rows[0]) if rows else None,
                               fetchall=lambda: copy.deepcopy(rows))


class PublishingRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('publishing rule crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        self.pr = identity('https://github.com/o/r/pull/7')
        self.plan = dict(logical_run='fixture', pr=self.pr, instructions='Exact original user instruction',
            options={'permissions': {'reply_to_feedback': True, 'edit_pr': True}}, authorizations=copy.deepcopy(GRANTS),
            tasks=[self.task('description', 'description'), self.task('review', 'review'), self.task('finding_verification', 'verification')],
            definitions={'audience': 'audience-definition'}, helper_manifest={}, limits={'retries_per_task': 1})
        self.rows = MemoryReports()
        self.ledger = SimpleNamespace(root=self.root, logical_run='fixture', db=self.rows, transaction=nullcontext)
        self.artifacts = {}
        self.provider = FakeGitHub()
        self.snapshot = dict(pr=self.pr, author_id=11, actor_id=11, head_repository='github.com/o/r', head_branch='feature', target_branch='main',
            target_tree='target-tree', base_tree='base-tree', local_tree='reviewed-tree', diff='diff', discussion='discussion',
            instructions='instructions', settings='settings', resource_digests={}, definition_digests={}, head=HEAD, target=BASE, local_head=HEAD, dirty=False,
            identities={'current': True, 'pin': HEAD, 'metadata_head': HEAD, 'git_head': None, 'mismatched': []})
        self.covered = {'complete': True, 'unresolved': [], 'snapshot': self.snapshot}
        self.provider.observe_ci = Mock(side_effect=lambda pr, head: {'head': head, 'checks': [
            {'id': 'check-1', 'status': 'completed', 'conclusion': 'success'}], 'evidence': 'fixture-ci'})
        def read(root, reference):
            self.assertEqual(root, self.root)
            return copy.deepcopy(self.artifacts[reference])
        def source(root, path):
            self.assertEqual((root, path), (self.root, 'source.txt'))
            return 'f' * 64
        def artifact(root, value):
            self.assertEqual(root, self.root)
            reference = 'artifacts/' + digest(value) + '.json'
            self.artifacts[reference] = copy.deepcopy(value)
            return reference
        for target, name, kwargs in (
            (app, '_snapshot', {'side_effect': lambda *args: copy.deepcopy(self.snapshot)}),
            (app, 'source_file', {'side_effect': source}),
            (app, 'coverage', {'side_effect': lambda *args: copy.deepcopy(self.covered)}),
            (publishing, 'read_artifact', {'side_effect': read}),
            (publishing, 'artifact', {'side_effect': artifact}),
            (registry, 'state_directory', {'return_value': None})):
            guard = patch.object(target, name, **kwargs)
            mock = guard.start(); self.addCleanup(guard.stop)
            if name == 'source_file': self.source_reader = mock
        self.saved = None
        def load(ident):
            if self.saved is None or ident != self.saved['id']: raise PublicationError('unknown publication intent')
            return copy.deepcopy(self.saved)
        self.publisher = SimpleNamespace(_load=Mock(side_effect=load),
            _attempts=Mock(side_effect=lambda ident: [copy.deepcopy(self.saved)]),
            prepare=Mock(side_effect=lambda proposal: copy.deepcopy(self.saved)),
            execute=Mock(return_value={'service': 'acknowledged'}))
        guard = patch.object(publishing, '_publication', return_value=self.publisher)
        self.journal_port = guard.start(); self.addCleanup(guard.stop)

    def task(self, key, kind):
        return dict(id=key, kind=kind, definition_digest='definition-' + key,
                    resources=[], checklist=CHECKLIST, required=True, writes=False)

    def report(self, **values):
        report = dict(complete=True, checklist=[{'id': item['id'], 'status': 'completed', 'evidence': ['source']} for item in CHECKLIST],
                    findings=[], evidence=[{'id': 'source', 'path': 'source.txt', 'sha256': 'f' * 64}], blockers=[])
        report.update(values)
        return report

    def accepted(self, key, report=None, agent=PRODUCER):
        task = app._task(self.plan, key)
        report = self.report() if report is None else report
        fingerprint = app._fingerprint(self.snapshot, task, self.ledger)
        claim = 'claim_' + key
        wrapper = {'claim': claim, 'agent': agent, 'round': 0, 'report': report}
        reference = 'artifacts/' + digest(wrapper) + '.json'
        self.artifacts[reference] = copy.deepcopy(wrapper)
        self.rows.claims[claim] = dict(id=claim, task=key, fingerprint=fingerprint, state='complete', agent=agent,
            assignment='memory-assignment', report=reference, coverage=fingerprint)
        self.rows.reports[reference] = dict(reference=reference, task=key, kind=task['kind'], fingerprint=fingerprint,
                                          agent=agent, report=canonical(report).decode())
        return reference

    def proposal(self):
        return dict(id='native-reply-1', kind='reply', head=HEAD, target=BASE, payload={'body': 'Fixed with source-backed evidence.'})

    def setup_publication(self):
        reference = self.accepted('description', self.report(operations=[self.proposal()]))
        proposal = {**self.proposal(), 'sources': [reference]}
        intent = {**proposal, 'lease': HEAD, 'run': 'fixture', 'pr': self.pr, 'actor_id': 11, 'source': None}
        self.saved = dict(id=proposal['id'], fingerprint=digest(intent), intent=intent, state='prepared', receipt=None)
        report = self.report(audience={'fingerprint': self.saved['fingerprint'], 'suitable': True,
                                      'audience': 'PR participants', 'evidence': ['source']})
        return reference, proposal, self.saved, report

    def test_input_cannot_change_payload_while_reusing_accepted_source(self):
        _, proposal, _, _ = self.setup_publication()
        changed = copy.deepcopy(proposal)
        changed["payload"]["body"] = "Unreviewed publication body"
        with self.assertRaises(PublicationError):
            publishing.publication_prepare(self.root, self.provider, self.ledger, self.plan, {"proposal": changed})
        self.assertEqual(self.provider.writes, [])

    def test_changed_governing_inputs_make_original_report_stale(self):
        self.setup_publication()
        self.snapshot["instructions"] = "new user instruction fingerprint"
        self.assertEqual(publishing.publication_list(self.root, self.provider, self.ledger, self.plan, {})["items"], [])
        self.assertEqual(self.provider.writes, [])

    def test_replacement_plan_ignores_proposals_from_removed_tasks(self):
        removed = self.accepted("description", self.report(operations=[self.proposal()]))
        self.plan["tasks"] = [task for task in self.plan["tasks"] if task["id"] != "description"]
        current = self.proposal()
        current["payload"]["body"] = "Current selected task proposal."
        retained = self.accepted("review", self.report(operations=[current]))
        listed = publishing.publication_list(self.root, self.provider, self.ledger, self.plan, {})["items"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["sources"], [retained])
        self.assertEqual(listed[0]["payload"], current["payload"])
        self.assertIsNotNone(self.ledger.db.execute(
            "SELECT reference FROM accepted_reports WHERE reference=?", (removed,)).fetchone())
        with self.assertRaisesRegex(PublicationError, "outside admitted plan"):
            publishing._source(self.root, self.provider, self.ledger, self.plan, removed)
        self.assertEqual(self.provider.writes, [])

    def test_merge_proposals_wait_for_selected_coverage_independent_review_and_fresh_ci(self):
        self.accepted("description")
        review = self.accepted("review")
        verified = self.accepted("finding_verification", agent=VERIFIER)
        with patch.object(app, "coverage", side_effect=lambda *args: copy.deepcopy(self.covered)):
            current = publishing.readiness(self.root, self.provider, self.ledger, self.plan)
            self.assertTrue(current["ready"], current)
            # Merge authority alone is not enough: the permission defaults off.
            disabled = publishing.merge_proposal(self.root, self.provider, self.ledger, self.plan, {})
            self.assertEqual((disabled["invoke"], disabled["blockers"]), (False, ["configured permission forbids merge"]))
            self.plan["options"]["permissions"]["merge"] = True
            merge = publishing.merge_proposal(self.root, self.provider, self.ledger, self.plan, {})
            self.assertTrue(merge["invoke"])
            self.assertEqual(merge["proposal"]["sources"], [review, verified])
            self.covered["complete"] = False
            self.assertFalse(publishing.merge_proposal(self.root, self.provider, self.ledger, self.plan, {})["invoke"])
            self.covered["complete"] = True
            self.provider.observe_ci = lambda pr, head: {"head": "c" * 40, "checks": [], "evidence": "stale"}
            stale = publishing.readiness(self.root, self.provider, self.ledger, self.plan)
            self.assertFalse(stale["ready"])
            self.assertTrue(any("another head" in item for item in stale["blockers"]))

    def test_native_report_merge_is_listed_but_never_prepared(self):
        # code-scan #12: merge comes only from merge_proposal, never from an accepted report.
        native = {"kind": "merge", "head": HEAD, "target": BASE, "payload": {"merge_method": "squash"}}
        self.accepted("description", self.report(operations=[native]))
        self.plan["options"]["permissions"]["merge"] = True
        listed = publishing.publication_list(self.root, self.provider, self.ledger, self.plan, {"kind": "merge"})["items"]
        self.assertEqual([item["kind"] for item in listed], ["merge"])
        with self.assertRaises(PublicationError):
            publishing.publication_prepare(self.root, self.provider, self.ledger, self.plan, {"proposal": listed[0]})
        self.publisher.prepare.assert_not_called()
        self.assertEqual(self.provider.writes, [])

    def test_readiness_checks_graphql_requirements_without_publication(self):
        self.accepted("description")
        self.accepted("review")
        self.accepted("finding_verification", agent=VERIFIER)
        original = copy.deepcopy(self.provider.merge_state)
        with patch.object(app, "coverage", side_effect=lambda *args: copy.deepcopy(self.covered)):
            for fields in ({"mergeStateStatus": "BLOCKED"}, {"mergeable": "CONFLICTING"},
                           {"reviewDecision": "CHANGES_REQUESTED"}, {"headRefOid": "c" * 40}):
                with self.subTest(fields=fields):
                    self.provider.merge_state = {**original, **fields}
                    result = publishing.readiness(self.root, self.provider, self.ledger, self.plan)
                    self.assertFalse(result["ready"], result)
                    self.assertTrue(any("merge requirements" in item for item in result["blockers"]))
            self.provider.merge_state = {**original, "reviewDecision": None}
            self.assertTrue(publishing.readiness(self.root, self.provider, self.ledger, self.plan)["ready"])
            with patch.object(self.provider, "request", side_effect=OSError("requirements unavailable")):
                result = publishing.readiness(self.root, self.provider, self.ledger, self.plan)
                self.assertFalse(result["ready"])
                self.assertIn("requirements unavailable", result["blockers"])
        self.assertEqual(self.provider.writes, [])

    def test_readiness_and_merge_proposal_hold_current_user_and_team_requests(self):
        self.plan["options"]["permissions"]["merge"] = True
        self.accepted("description")
        self.accepted("review")
        self.accepted("finding_verification", agent=VERIFIER)
        self.provider.ev["reviews"] = [{"id": 41, "state": "APPROVED", "commit_id": HEAD,
                                        "user": {"login": "alice"}}]
        with patch.object(app, "coverage", side_effect=lambda *args: copy.deepcopy(self.covered)):
            for decision in ("APPROVED", None, "", "REVIEW_REQUIRED"):
                for kind, label in (("User", "user @alice"), ("Team", "team @o/alice")):
                    with self.subTest(decision=decision, kind=kind):
                        self.provider.merge_state["reviewDecision"] = decision
                        self.provider.review_pages = {None: review_page([review_request(kind)])}
                        current = publishing.readiness(self.root, self.provider, self.ledger, self.plan)
                        self.assertTrue(current["complete"])
                        self.assertFalse(current["ready"], current)
                        self.assertTrue(any(label in blocker for blocker in current["blockers"]), current)
                        self.assertFalse(publishing.merge_proposal(self.root, self.provider, self.ledger, self.plan, {})["invoke"])
            self.provider.merge_state["reviewDecision"] = "APPROVED"
            self.provider.review_pages = {None: review_page()}
            self.assertTrue(publishing.merge_proposal(self.root, self.provider, self.ledger, self.plan, {})["invoke"])
        self.assertEqual(self.provider.writes, [])

    def test_readiness_requires_complete_request_enumeration_each_time(self):
        self.accepted("description")
        self.accepted("review")
        self.accepted("finding_verification", agent=VERIFIER)
        with patch.object(app, "coverage", side_effect=lambda *args: copy.deepcopy(self.covered)):
            self.assertTrue(publishing.readiness(self.root, self.provider, self.ledger, self.plan)["ready"])
            for page in (None, {}, review_page(total=1), review_page(next_cursor="page2")):
                with self.subTest(page=page):
                    self.provider.review_pages = {None: page}
                    current = publishing.readiness(self.root, self.provider, self.ledger, self.plan)
                    self.assertFalse(current["ready"], current)
                    self.assertTrue(any("review requests" in blocker for blocker in current["blockers"]), current)
            self.provider.review_pages = {None: review_page()}
            self.provider.merge_state["reviewDecision"] = "REVIEW_REQUIRED"
            self.assertFalse(publishing.readiness(self.root, self.provider, self.ledger, self.plan)["ready"])
            self.provider.merge_state["reviewDecision"] = None
            self.assertTrue(publishing.readiness(self.root, self.provider, self.ledger, self.plan)["ready"])
        self.assertEqual(self.provider.writes, [])

    def test_empty_selected_plan_never_implies_merge_readiness(self):
        self.plan["tasks"] = []
        with patch.object(app, "coverage", return_value=copy.deepcopy(self.covered)):
            current = publishing.readiness(self.root, self.provider, self.ledger, self.plan)
            self.assertFalse(current["ready"])
            self.assertFalse(current["clean_review"])
            self.assertFalse(current["verified"])
        self.plan["authorizations"].pop("merge")
        self.assertEqual(publishing.merge_proposal(self.root, self.provider, self.ledger, self.plan, {}), {"invoke": False, "proposal": {}})

    def test_audience_finding_or_wrong_payload_fingerprint_blocks_before_write(self):
        _, _, prepared, report = self.setup_publication()
        report["audience"]["fingerprint"] = "different"
        with self.assertRaisesRegex(PublicationError, "exact publication"):
            publishing.publication_execute(self.root, self.provider, self.ledger, self.plan,
                {"id": prepared["id"], "agent": AUDIENCE, "report": report})
        report["audience"]["fingerprint"] = prepared["fingerprint"]
        report["findings"] = [{"id": "bad", "text": "Public body contains internal details", "sources": ["source"]}]
        with self.assertRaisesRegex(PublicationError, "unresolved payload"):
            publishing.publication_execute(self.root, self.provider, self.ledger, self.plan,
                {"id": prepared["id"], "agent": AUDIENCE, "report": report})
        self.assertEqual(self.provider.writes, [])

    def test_valid_publication_prepare_and_execute_forward_exact_journal_and_audience(self):
        reference, proposal, saved, report = self.setup_publication()
        prepared = publishing.publication_prepare(self.root, self.provider, self.ledger, self.plan, {'proposal': proposal})
        self.assertEqual(prepared, {'id': saved['id'], 'fingerprint': saved['fingerprint'], 'intent': saved['intent'], 'invoke': True})
        self.publisher.prepare.assert_called_once_with(proposal)
        result = publishing.publication_execute(self.root, self.provider, self.ledger, self.plan,
            {'id': saved['id'], 'agent': AUDIENCE, 'report': report})
        self.assertEqual(result, {'id': saved['id'], 'receipt': {'service': 'acknowledged'}})
        wrapper = {'intent': saved['id'], 'agent': AUDIENCE, 'report': report}
        audience_ref = 'artifacts/' + digest(wrapper) + '.json'
        self.assertEqual(self.artifacts[audience_ref], wrapper)
        self.publisher.execute.assert_called_once_with(saved['id'], {'fingerprint': saved['fingerprint'], 'suitable': True,
            'audience': 'PR participants', 'evidence': [audience_ref]})
        self.assertEqual(self.rows.reports[audience_ref]['agent'], AUDIENCE)
        self.assertEqual(self.rows.reports[audience_ref]['task'], 'audience:' + saved['id'])
        self.source_reader.assert_any_call(self.root, 'source.txt')
        self.assertEqual(self.provider.writes, [])

    def test_a_proposal_naming_foreign_sources_keeps_its_author_out_of_the_audience(self):
        foreign = self.accepted('review', agent=AUDIENCE)
        proposal = {**self.proposal(), 'sources': [foreign]}
        reference = self.accepted('description', self.report(operations=[proposal]))
        listed = publishing.publication_list(self.root, self.provider, self.ledger, self.plan, {})['items']
        self.assertEqual(listed[0]['sources'], [foreign, reference])
        intent = {**listed[0], 'lease': HEAD, 'run': 'fixture', 'pr': self.pr, 'actor_id': 11, 'source': None}
        self.saved = dict(id=intent['id'], fingerprint=digest(intent), intent=intent, state='prepared', receipt=None)
        report = self.report(audience={'fingerprint': self.saved['fingerprint'], 'suitable': True,
                                      'audience': 'PR participants', 'evidence': ['source']})
        for agent in (PRODUCER, AUDIENCE):
            with self.subTest(agent=agent), self.assertRaisesRegex(PublicationError, 'independent native agent'):
                publishing.publication_execute(self.root, self.provider, self.ledger, self.plan,
                    {'id': self.saved['id'], 'agent': agent, 'report': report})
        self.publisher.execute.assert_not_called()
        publishing.publication_execute(self.root, self.provider, self.ledger, self.plan,
            {'id': self.saved['id'], 'agent': VERIFIER, 'report': report})
        self.publisher.execute.assert_called_once()
        self.assertEqual(self.provider.writes, [])
