"""Provider-bound issue subjects and genuine original compiler/SQLite; SCRIPTED HTTP."""
import copy
from unittest.mock import patch

from test_dk_pr_review_findings import Fixture
import test_repository_issue_drafting_prepare as original
from test_repository_issue_capture import Provider
from prfix import repository_drafting, repository_issue as issue
from prfix.core import Ledger, digest, read_artifact

GRANT = {'request_id': 'original-user-request', 'instruction': 'Create the reviewed issue.', 'source': 'chat:original'}


class RepositoryIssueSubject(Fixture):
    def request(self, **changes):
        return {'repository': 'github.com/owner/repo', 'instructions': 'Draft the evidenced issue.',
                'logical_run': 'repository_issue_subject', **changes}

    def controls(self, **options):
        controls = original.RepositoryIssueCompiler.controls(self)
        controls['settings'] = {'drafting': {'dk-issue': options}}
        return controls

    def prepared(self, *, request=None, controls=None):
        result = issue.prepare_issue(self.root, Provider(), request or self.request(),
                                     controls or self.controls(), 'execution-original')
        return result, read_artifact(self.root, result['plan'])

    def test_original_compiler_binds_metadata_and_actual_sql_before_any_effect(self):
        controls = self.controls(labels=['bug', 'missing'], metadata={'assignees': ['alice']})
        controls['permissions'] = {'create_issue': True, 'edit_issue': False}
        request = self.request(authorizations={'create_issue': copy.deepcopy(GRANT)})
        result, plan = self.prepared(request=request, controls=controls)
        self.assertIsNone(plan['pr'])
        self.assertEqual(plan['repository'], {'host': 'github.com', 'owner': 'owner', 'name': 'repo'})
        self.assertEqual(plan['target'], issue.target(request))
        self.assertEqual(plan['authorizations'], request['authorizations'])
        self.assertEqual(plan['options']['permissions'], controls['permissions'])
        self.assertEqual([stage['kind'] for stage in plan['stages']], ['tasks', 'publication'])
        self.assertEqual([(task['skill'], task['writes']) for task in plan['tasks']], [('draft-issue', False)])
        self.assertEqual(plan['snapshot']['drafting']['evidence']['metadata'],
                         {'labels': {'source': 'configuration', 'value': ['bug']},
                          'assignees': {'source': 'request', 'value': ['alice']}})
        reads = plan['snapshot']['issue_observation']['reads']
        routes = ['repos/owner/repo/labels?per_page=100',
                  'repos/owner/repo/assignees?per_page=100']
        self.assertEqual([row['path'] for row in reads], routes + routes)
        self.assertEqual(reads[:2], reads[2:])
        issue.validate_plan(self.root, Provider(), plan, 'execution-original')
        issue.verify_binding(self.root, plan, result['plan'])
        with Ledger(self.root, plan['logical_run'], None, read_only=True) as ledger:
            rows = [dict(row) for row in ledger.db.execute('SELECT * FROM operations')]
            self.assertEqual(rows, [{'id': digest(['repository_issue_prepare_binding', plan['logical_run']]),
                                    'kind': 'repository_issue_prepare_binding', 'input': plan['fingerprint'],
                                    'state': 'complete', 'result': result['plan']}])
            for table in ('claims', 'accepted_reports', 'reservations', 'publication_intents', 'publication_effects'):
                self.assertEqual(ledger.db.execute('SELECT count(*) FROM ' + table).fetchone()[0], 0)

    def test_missing_grant_remains_a_private_draft_even_with_enabled_permission(self):
        controls = self.controls(labels=['bug'])
        controls['permissions'] = {'create_issue': True}
        _, plan = self.prepared(controls=controls)
        self.assertEqual(plan['authorizations'], {})
        self.assertFalse(plan['snapshot']['drafting']['publication'])
        self.assertFalse(plan['snapshot']['drafting']['writes'])

    def test_disabled_permission_and_foreign_grants_refuse_before_provider_reads(self):
        provider = Provider()
        for grants in ({'create_issue': GRANT}, {'create_pr': GRANT}, {'edit_issue': {**GRANT, 'extra': 'bad'}}):
            with self.subTest(grants=grants), self.assertRaises(ValueError):
                issue.subject(self.root, provider, self.request(authorizations=grants), self.controls(), 'exec')
        self.assertEqual(provider.calls, [])

    def test_old_readonly_family_still_refuses_new_subject_and_metadata(self):
        controls = self.controls(metadata={'labels': ['bug']})
        selected = issue.target(self.request())
        with self.assertRaises(ValueError):
            repository_drafting.validate_target(selected)
        with self.assertRaisesRegex(ValueError, 'metadata and updates await'):
            repository_drafting.subject(self.root, self.request(), controls, 'exec', entry='dk-issue')
        self.assertEqual(repository_drafting.target(self.request(), entry='dk-issue')['kind'], 'repository_drafting')

    def test_subject_preserves_full_request_and_controls_and_rejects_substitution(self):
        controls = self.controls(issue=7, metadata={'labels': []})
        controls['permissions'] = {'edit_issue': True}
        request = self.request(authorizations={'edit_issue': copy.deepcopy(GRANT)})
        captured = issue.subject(self.root, Provider(), request, controls, 'exec')
        request['authorizations']['edit_issue']['instruction'] = 'Changed'
        controls['settings']['drafting']['dk-issue']['issue'] = 8
        self.assertEqual(captured['target']['request']['authorizations']['edit_issue']['instruction'], GRANT['instruction'])
        self.assertEqual(captured['controls']['settings']['drafting']['dk-issue']['issue'], 7)
        with self.assertRaises(ValueError):
            issue.validate_subject(self.root, Provider(), request, captured['controls'], 'exec', captured)

    def test_existing_owner_cannot_be_rebound_to_another_request_or_grant(self):
        result, plan = self.prepared()
        with self.assertRaisesRegex(ValueError, 'already initialized'):
            self.prepared(request=self.request(instructions='A different original issue request.'))
        issue.verify_binding(self.root, plan, result['plan'])
        with Ledger(self.root, plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM operations').fetchone()[0], 1)
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM publication_intents').fetchone()[0], 0)

    def test_source_provider_drift_cannot_validate_a_retained_plan(self):
        _, plan = self.prepared()
        provider = Provider()
        provider.repository['id'] = 30
        with self.assertRaisesRegex(ValueError, 'inputs changed'):
            issue.validate_plan(self.root, provider, plan, 'execution-original')
        injured = copy.deepcopy(plan)
        injured['authorizations'] = {'create_issue': GRANT}
        injured['fingerprint'] = digest({key: value for key, value in injured.items() if key != 'fingerprint'})
        with self.assertRaisesRegex(ValueError, 'original request'):
            issue._validate_immutable(self.root, injured, 'execution-original')

    def test_other_presets_extra_controls_and_changed_definitions_are_not_admitted(self):
        for change in ({'tasks': ['read-feedback']}, {'foreign': {}}, {'accounts': [{'host': 'github.com', 'id': 17}]}):
            controls = self.controls()
            controls.update(change)
            provider = Provider()
            with self.subTest(change=change), self.assertRaises(ValueError):
                issue.subject(self.root, provider, self.request(), controls, 'exec')
            self.assertEqual(provider.calls, [])
        controls = self.controls()
        valid = issue.subject(self.root, Provider(), self.request(), controls, 'exec')
        changed = copy.deepcopy(controls)
        changed['adapters']['draft-issue']['definition'] = 'reviewer'
        def reject_changed_definition():
            provider = Provider()
            with self.assertRaisesRegex(ValueError, 'original fixed adapter'):
                issue.subject(self.root, provider, self.request(), changed, 'exec')
            self.assertEqual(provider.calls, [])
        reject_changed_definition()
        # A deliberate validator bypass must make the refusal assertion fail.
        with patch.object(repository_drafting, 'subject', return_value={'capture': valid['capture']}):
            with self.assertRaises(self.failureException):
                reject_changed_definition()
        reject_changed_definition()
