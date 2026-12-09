"""Real local Git/context with SCRIPTED provider reads; no engine or live writes."""
import copy

from test_dk_pr_review_findings import Fixture, git
from prfix import drafting, repository_drafting, repository_issue_capture as issue


class Provider:
    def __init__(self):
        self.actor = {'id': 17, 'login': 'actual-user'}
        self.repository = {'id': 29, 'full_name': 'owner/repo'}
        self.existing = {'id': 71, 'number': 7, 'title': 'Actual issue', 'body': 'Original body',
                         'html_url': 'https://github.com/owner/repo/issues/7', 'state': 'open',
                         'user': {'id': 17, 'login': 'actual-user'}, 'labels': [], 'assignees': [],
                         'updated_at': '2026-12-08T00:00:00Z'}
        self.calls = []
        self.after = None
        self.metadata = {'labels': [{'name': 'bug'}], 'assignees': [{'login': 'alice'}]}

    def request(self, method, path, payload=None):
        if method != 'GET' or payload is not None:
            raise AssertionError('SCRIPTED provider refuses every write')
        self.calls.append((method, path))
        if path == 'user':
            value = copy.deepcopy(self.actor)
        elif path == 'repos/owner/repo':
            value = copy.deepcopy(self.repository)
        elif path == 'repos/owner/repo/issues/7':
            value = copy.deepcopy(self.existing)
        else:
            raise AssertionError(('unscripted read', path))
        if self.after:
            self.after(path)
        return value

    def pages(self, path):
        self.calls.append(('GET', path))
        if path == 'repos/owner/repo/labels?per_page=100':
            return copy.deepcopy(self.metadata['labels'])
        if path == 'repos/owner/repo/assignees?per_page=100':
            return copy.deepcopy(self.metadata['assignees'])
        raise AssertionError(('unscripted listing', path))


class RepositoryIssueCapture(Fixture):
    def capture(self, options=None, provider=None):
        return issue.capture(self.root, provider or Provider(), request=self.request(),
                             settings={'drafting': {'dk-issue': options or {}}})

    def request(self):
        return {'repository': 'github.com/owner/repo', 'instructions': 'Draft the evidenced bug.',
                'logical_run': 'issue_capture'}

    def test_original_context_and_local_source_are_preserved_without_authority(self):
        provider = Provider()
        options = {'labels': ['bug', 'unknown'], 'assignees': ['alice']}
        captured = self.capture(options, provider)
        request = self.request()
        plan = {'pr': None, 'target': repository_drafting.target(request, entry='dk-issue'),
                'instructions': request['instructions'], 'settings': captured['settings']}
        original = drafting.context(self.root, Provider(), plan, {'skill': 'draft-issue'},
                                    {'paths': captured['local']['paths']})
        self.assertEqual(captured['drafting'], original)
        self.assertEqual(captured['identity'], {'actor': {'id': 17, 'login': 'actual-user'},
                         'repository': {'id': 29, 'name': 'github.com/owner/repo'}})
        self.assertEqual(original['evidence']['metadata']['labels']['value'], ['bug'])
        self.assertIn('unknown', original['evidence']['notes'][0])
        self.assertFalse(original['writes'])
        self.assertFalse(original['publication'])
        self.assertNotIn('authorizations', captured)
        self.assertTrue(all(method == 'GET' for method, _ in provider.calls))

    def test_explicit_empty_metadata_overrides_configured_names(self):
        provider = Provider()
        captured = self.capture({'labels': ['bug'], 'assignees': ['alice'],
                                 'metadata': {'labels': [], 'assignees': []}}, provider)
        self.assertEqual(captured['drafting']['evidence']['metadata'],
                         {'labels': {'value': [], 'source': 'request'},
                          'assignees': {'value': [], 'source': 'request'}})
        self.assertEqual(captured['reads'], [])

    def test_missing_explicit_metadata_refuses_before_any_session_or_write(self):
        provider = Provider()
        with self.assertRaisesRegex(drafting.Blocked, 'requested labels'):
            self.capture({'metadata': {'labels': ['missing']}}, provider)
        self.assertTrue(all(method == 'GET' for method, _ in provider.calls))

    def test_update_uses_real_issue_and_omits_unrequested_metadata(self):
        captured = self.capture({'issue': 7, 'labels': ['bug'], 'assignees': ['alice']})
        evidence = captured['drafting']['evidence']
        self.assertEqual(evidence['metadata'], {})
        self.assertEqual(evidence['current'], {'title': 'Actual issue', 'body': 'Original body'})
        self.assertEqual(evidence['number'], 7)
        self.assertEqual(len(captured['reads']), 2)
        self.assertTrue(all(row['value']['id'] == 71 for row in captured['reads']))

    def test_bot_issue_authors_preserve_prompt_and_numeric_identity_guards(self):
        human = self.capture({'issue': 7})
        provider = Provider()
        bot = {'id': 41898282, 'login': 'github-actions[bot]'}
        provider.existing['user'] = {**bot, 'type': 'Bot'}
        captured = self.capture({'issue': 7}, provider)
        self.assertEqual(captured['issue']['user'], bot)
        self.assertEqual(captured['drafting'], human['drafting'])
        self.assertEqual(issue.replay(self.root, captured), captured)
        for changed in ({'id': True}, {'login': '[bot]'},
                        {'login': 'github-actions[bot]extra'},
                        {'login': 'github-actions[bot][bot]'}):
            with self.subTest(changed=changed):
                provider.existing['user'] = {**bot, **changed}
                with self.assertRaises(ValueError):
                    self.capture({'issue': 7}, provider)

    def test_pull_request_cannot_be_an_issue_update(self):
        provider = Provider()
        provider.existing['pull_request'] = {}
        with self.assertRaisesRegex(ValueError, 'pull request'):
            self.capture({'issue': 7}, provider)

    def test_remote_actor_drift_refuses_capture(self):
        provider = Provider()
        provider.after = lambda path: provider.actor.update(id=18) if path == 'repos/owner/repo' else None
        with self.assertRaisesRegex(ValueError, 'changed during capture'):
            self.capture(provider=provider)

    def test_numeric_repository_identity_and_name_are_required(self):
        for changes in ({'id': True}, {'full_name': 'other/repo'}):
            with self.subTest(changes=changes):
                provider = Provider()
                provider.repository.update(changes)
                with self.assertRaises(ValueError):
                    self.capture(provider=provider)

    def test_update_identity_url_and_drift_are_checked(self):
        for changes in ({'id': False}, {'html_url': 'https://github.com/other/repo/issues/7'},
                        {'number': True}):
            with self.subTest(changes=changes):
                provider = Provider()
                provider.existing.update(changes)
                with self.assertRaises(ValueError):
                    self.capture({'issue': 7}, provider)
        provider = Provider()
        provider.after = lambda path: provider.existing.update(body='Changed') if path.endswith('/issues/7') else None
        with self.assertRaisesRegex(ValueError, 'issue changed'):
            self.capture({'issue': 7}, provider)

    def test_local_source_mutation_during_remote_observation_refuses(self):
        provider = Provider()
        provider.after = lambda path: (self.root / 'mutated.txt').write_text('new local input')
        with self.assertRaisesRegex(ValueError, 'local sources changed'):
            self.capture(provider=provider)

    def test_detached_inputs_and_bounded_recorded_data(self):
        request = self.request()
        settings = {'drafting': {'dk-issue': {'labels': ['bug']}}}
        provider = Provider()
        captured = issue.capture(self.root, provider, request=request, settings=settings)
        request['instructions'] = 'Changed caller data'
        settings['drafting']['dk-issue']['labels'].clear()
        provider.actor['id'] = 91
        self.assertEqual(captured['request']['instructions'], 'Draft the evidenced bug.')
        self.assertEqual(captured['settings']['drafting']['dk-issue']['labels'], ['bug'])
        self.assertEqual(captured['identity']['actor']['id'], 17)
        provider = Provider()
        provider.actor['oversize'] = 'x' * issue.MAX_JSON
        with self.assertRaisesRegex(ValueError, 'JSON bound'):
            self.capture(provider=provider)

    def test_ignored_guidance_and_templates_drift_after_context_refuses(self):
        git(self.root, 'rm', '--cached', 'AGENTS.md')
        (self.root / '.git/info').mkdir(exist_ok=True)
        (self.root / '.git/info/exclude').write_text('AGENTS.md\n.github/ISSUE_TEMPLATE/\n')
        for relative in ('AGENTS.md', '.github/ISSUE_TEMPLATE/bug.md'):
            with self.subTest(relative=relative):
                path = self.root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('Original source\n')
                provider = Provider()
                def change(route):
                    if route == 'repos/owner/repo' and provider.calls.count(('GET', route)) == 2:
                        path.write_text('Changed source\n')
                provider.after = change
                with self.assertRaisesRegex(ValueError, 'local sources changed'):
                    self.capture(provider=provider)
                path.unlink()

    def test_metadata_drift_after_context_refuses_and_stable_reads_replay(self):
        for field, name in (('labels', 'bug'), ('assignees', 'alice')):
            with self.subTest(field=field):
                provider = Provider()
                def change(route):
                    if route == 'repos/owner/repo' and provider.calls.count(('GET', route)) == 2:
                        provider.metadata[field] = []
                provider.after = change
                with self.assertRaisesRegex(ValueError, 'metadata changed'):
                    self.capture({field: [name]}, provider)
                stable = self.capture({field: [name]})
                self.assertEqual(issue.replay(self.root, stable), stable)
                self.assertEqual(len(stable['reads']), 2)

    def test_invalid_settings_and_extra_request_authority_refuse_before_reads(self):
        provider = Provider()
        with self.assertRaises(ValueError):
            issue.capture(self.root, provider, request={**self.request(), 'authorizations': {}}, settings={})
        with self.assertRaises(ValueError):
            issue.capture(self.root, provider, request=self.request(), settings={'policy': {}})
        self.assertEqual(provider.calls, [])

    def test_read_recorder_refuses_foreign_routes_and_writes(self):
        reads = issue._Reads(Provider(), 'github.com/owner/repo', 7)
        for call in (lambda: reads.request('POST', 'repos/owner/repo/issues/7', {}),
                     lambda: reads.request('GET', 'repos/other/repo/issues/7'),
                     lambda: reads.pages('repos/owner/repo/issues?per_page=100')):
            with self.assertRaises(ValueError):
                call()
        self.assertEqual(reads.rows, [])
