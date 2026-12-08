"""Incoming finding eligibility, placement and privacy use literal records and read ports."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (exposes installed production helpers only)
from prfix import app, findings, publishing
from prfix.core import digest, identity
from prfix.publication import PublicationError

HEAD, BASE = 'a' * 40, 'b' * 40
PR = identity('https://github.com/owner/repo/pull/7')
GRANT = {'request_id': 'post-1', 'instruction': 'Post the verified findings.', 'source': 'chat:1'}
SUBJECT = "Subject of the second commit violates the repository's imperative-mood rule."
DESCRIPTION = 'The PR description still names the removed helper `old_value()`.'
INLINE = 'The new value is not covered by a test.'
DIFF = b'''diff --git a/code.py b/code.py
--- a/code.py
+++ b/code.py
@@ -1 +1 @@
-value = 1
+value = 2
@@ -3,0 +4 @@
+extra = 3
diff --git a/notes file.md b/notes file.md
--- a/notes file.md
+++ b/notes file.md
@@ -2 +1,0 @@
-second
'''
CHANGED = {('code.py', 'LEFT', 1), ('code.py', 'RIGHT', 1), ('code.py', 'RIGHT', 4), ('notes file.md', 'LEFT', 2)}


def finding(key, text, kind, sources=('code',), **fields):
    return {'id': key, 'text': text, 'sources': list(sources),
            'location': {'kind': kind, 'path': None, 'line': None, 'side': None, 'commit': None, **fields}}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class LocationRules(IsolatedRules):
    def test_locations_accept_only_the_exact_kind_fields(self):
        for raw, expected in (({'kind': 'diff', 'path': 'code.py', 'line': 1, 'side': 'RIGHT'},
                               {'kind': 'diff', 'path': 'code.py', 'line': 1, 'side': 'RIGHT'}),
                              ({'kind': 'file', 'path': 'code.py', 'line': 2},
                               {'kind': 'file', 'path': 'code.py', 'line': 2}),
                              ({'kind': 'commit_message', 'commit': HEAD}, {'kind': 'commit_message', 'commit': HEAD}),
                              ({'kind': 'pr_title', 'path': None, 'line': None, 'side': None, 'commit': None},
                               {'kind': 'pr_title'})):
            self.assertEqual(findings.location(raw), expected)
        for raw in ({'kind': 'diff', 'path': '/abs', 'line': 1, 'side': 'RIGHT', 'commit': None},
                    {'kind': 'diff', 'path': 'a/../b', 'line': 1, 'side': 'RIGHT'},
                    {'kind': 'diff', 'path': 'a', 'line': 0, 'side': 'RIGHT'},
                    {'kind': 'diff', 'path': 'a', 'line': True, 'side': 'RIGHT'},
                    {'kind': 'diff', 'path': 'a', 'line': 1, 'side': 'UP'},
                    {'kind': 'file', 'path': 'a', 'line': 1, 'side': 'RIGHT'},
                    {'kind': 'commit_message', 'commit': 'abc'}, {'kind': 'anywhere'}, None, 'code.py:1'):
            with self.subTest(raw=raw), self.assertRaises(findings.LocationError):
                findings.location(raw)

    def test_diff_parser_counts_only_added_and_removed_lines(self):
        with patch.object(app, 'git', return_value=DIFF) as port:
            self.assertEqual(findings.changed_lines(Path('/unit/repository'), BASE, HEAD), CHANGED)
        port.assert_called_once_with(Path('/unit/repository'), '-c', 'core.quotePath=false', 'diff', '-U0',
            '--no-color', '--no-ext-diff', '--no-renames', '--src-prefix=a/', '--dst-prefix=b/', BASE, HEAD, '--')


class ListingRules(IsolatedRules):
    def setUp(self):
        super().setUp()
        self.root = Path('/unit/repository')
        self.plan = {'mode': 'review', 'logical_run': 'review_literal', 'authorizations': {'post_findings': GRANT},
                     'options': {'permissions': {'post_findings': True}, 'accounts': []}, 'settings': {},
                     'tasks': [{'id': 'review', 'kind': 'review'}, {'id': 'verify', 'kind': 'verification'},
                               {'id': 'read-feedback', 'kind': 'inspection'}]}
        self.snapshot = {'pr': PR, 'head': HEAD, 'base': BASE, 'target': BASE, 'actor_id': 1, 'author_id': 2,
                         'identities': {'current': True}}
        self.review = {'outcome': 'findings', 'partial': False}
        self.ledger = Mock()
        self.ledger.db.execute.return_value = []
        self.publisher = Mock()
        self.files = {(HEAD, 'code.py'): b'value = 2\nother = 1\nlast = 1\nextra = 3\n',
                      (BASE, 'code.py'): b'value = 1\nother = 1\nlast = 1\n',
                      (HEAD, 'notes file.md'): b'first\n', (BASE, 'notes file.md'): b'first\nsecond\n',
                      (HEAD, 'AGENTS.md'): b'Use imperative commit subjects.\n'}
        self.current = {'review': {'id': 'claim-review', 'report': 'report:review', 'agent': 'agent_' + '1' * 32},
                        'verify': {'id': 'claim-verifier', 'report': 'report:verify', 'agent': 'agent_' + '2' * 32}}
        self.source_ok = True

    def git_read(self, root, *arguments, **options):
        if arguments[0] == '-c':
            return DIFF
        if arguments[0] == 'rev-list':
            return (HEAD + '\n').encode()
        if arguments[0] == 'cat-file':
            revision, path = arguments[2].split(':', 1)
            value = self.files.get((revision, path))
            return (b'blob\n' if value is not None else b'') if arguments[1] == '-t' else value
        raise AssertionError('unconfigured Git read: ' + repr(arguments))

    def listing(self, reported, statuses=None, *, candidate_changes=None, report_changes=None):
        candidates = [{'id': 'finding:' + item['id'], 'original_id': item['id'], 'task': 'review',
                       'report': 'report:review', 'agent': self.current['review']['agent'],
                       'text': item['text'], 'sources': item['sources'], 'location': item['location']}
                      for item in reported]
        if candidate_changes:
            for value in candidates:
                value.update(candidate_changes)
        dispositions = [{'finding_id': item['id'], 'status': (statuses or {}).get(item['original_id'], 'confirmed')}
                        for item in candidates]
        reports = {'report:review': {'claim': 'claim-review', 'report': {'findings': reported,
                   'evidence': [{'id': 'code', 'path': 'code.py'}, {'id': 'rules', 'path': 'AGENTS.md'}]}},
                   'report:verify': {'claim': 'claim-verifier', 'report': {'dispositions': dispositions}}}
        if report_changes:
            reports['report:review']['report'].update(report_changes)
        # Coverage, current report records, immutable artifact values and Git byte reads
        # are the only ports. The production eligibility and rendering loop is unmodified.
        with patch.object(app, 'coverage', return_value={'snapshot': self.snapshot, 'review': self.review}), \
                patch.object(app, 'candidates', return_value=candidates), \
                patch.object(app, '_current', side_effect=lambda ledger, snapshot, task: self.current.get(task['id'])), \
                patch.object(app, 'git', side_effect=self.git_read), \
                patch.object(findings.os.path, 'realpath', side_effect=lambda path: path), \
                patch.object(findings, 'read_artifact', side_effect=lambda root, ref: copy.deepcopy(reports[ref])):
            return findings.listing(self.root, None, self.ledger, self.plan, self.publisher,
                                    lambda reference, snapshot: self.source_ok)

    def test_mixed_findings_keep_honest_anchors_and_never_duplicate(self):
        self.plan['settings']['include_summary'] = True
        reported = [finding('inline', INLINE, 'diff', path='code.py', line=1, side='RIGHT'),
                    finding('added', 'The appended line needs a comment.', 'file', path='code.py', line=4),
                    finding('removed', 'Removing the second note loses context.', 'diff',
                            path='notes file.md', line=2, side='LEFT'),
                    finding('unchanged', '`other` is never read.', 'diff', path='code.py', line=2, side='RIGHT'),
                    finding('subject', SUBJECT, 'commit_message', ('rules',), commit=HEAD),
                    finding('title', 'The title does not say what changes.', 'pr_title'),
                    finding('missing', 'Line 99 is wrong.', 'file', path='code.py', line=99),
                    finding('foreign', 'The base commit message is wrong.', 'commit_message', commit=BASE),
                    finding('deleted', 'Gone file.', 'diff', path='gone.py', line=1, side='RIGHT'),
                    {'id': 'unlocated', 'text': 'Something is off somewhere.', 'sources': ['code'], 'location': None},
                    finding('local', 'See /unit/repository/code.py for details.', 'diff',
                            path='code.py', line=1, side='RIGHT')]
        listing = self.listing(reported, {'title': 'rejected'})
        payload = listing['items'][0]['payload']
        self.assertEqual(sorted((c['path'], c['line'], c['side']) for c in payload['comments']),
                         [('code.py', 1, 'RIGHT'), ('code.py', 4, 'RIGHT'), ('notes file.md', 2, 'LEFT')])
        self.assertTrue(payload['body'].startswith('5 independently verified findings: 3 inline, 2 below.\n\n'))
        self.assertIn(f'`code.py` line 2](https://github.com/owner/repo/blob/{HEAD}/code.py#L2)**: `other` is never read.',
                      payload['body'])
        text = payload['body'] + '\n'.join(c['body'] for c in payload['comments'])
        for item in reported[:6]:
            self.assertEqual(text.count(item['text']), 0 if item['id'] == 'title' else 1)
        for item in reported[6:]:
            self.assertNotIn(item['text'], text)
        reasons = {item['finding']: item['reasons'] for item in listing['withheld']}
        self.assertEqual(set(reasons), {'finding:' + key for key in ('missing', 'foreign', 'deleted', 'unlocated', 'local')})
        self.assertEqual(reasons['finding:local'], ['private_details'])

    def test_own_pr_and_configured_event_comment_instead_of_requesting_changes(self):
        item = finding('subject', SUBJECT, 'commit_message', commit=HEAD)
        self.assertEqual(self.listing([item])['items'][0]['payload']['event'], 'REQUEST_CHANGES')
        for changes in ('setting', 'actor', 'partial', 'outcome'):
            with self.subTest(changes=changes):
                self.plan['settings'] = {'request_changes': False} if changes == 'setting' else {}
                self.snapshot['actor_id'] = 2 if changes == 'actor' else 1
                self.review = {'outcome': 'incomplete' if changes == 'outcome' else 'findings',
                               'partial': changes == 'partial'}
                self.assertEqual(self.listing([item])['items'][0]['payload']['event'], 'COMMENT')

    def test_configured_personal_account_pr_is_own_only_on_its_host(self):
        item = finding('subject', SUBJECT, 'commit_message', commit=HEAD)
        for host, event in (('github.com', 'COMMENT'), ('GITHUB.COM', 'COMMENT'),
                            ('ghe.example.com', 'REQUEST_CHANGES')):
            with self.subTest(host=host):
                self.plan['options']['accounts'] = [{'host': host, 'id': 2}]
                self.assertEqual(self.listing([item])['items'][0]['payload']['event'], event)

    def test_state_references_and_execution_identities_are_withheld(self):
        hexes = '0123456789abcdef' * 4
        quoted = {'mount': 'The assignment at /cf-workflows-state/requests/' + hexes + '.json says so.',
                  'namespace': 'Read /literal/state/namespace/runs first.',
                  'xdg': 'See $XDG_STATE_HOME/cf-workflows/repositories/abc/ for the ledger.',
                  'artifact': 'The retry assignment_reference artifacts/' + hexes + '.json is stale.',
                  'preparation': 'preparations/' + hexes + '.json differs.',
                  'task': 'Occurrence task_' + hexes[:24] + ' was skipped.',
                  'claim': 'claim_' + hexes + ' never finished.', 'finding': 'Duplicate of finding_' + hexes + '.',
                  'agent': 'Session agent_' + hexes[:32] + ' timed out.',
                  'publication': 'Intent findings_' + hexes + ' is pending.',
                  'run': 'Default run review_' + hexes[:32] + ' is partial.'}
        with patch.dict('os.environ', {'CF_WORKFLOWS_STATE': '/literal/state/namespace'}):
            listing = self.listing([finding(key, value, 'pr_description') for key, value in quoted.items()] +
                                   [finding('subject', SUBJECT, 'commit_message', commit=HEAD)])
        self.assertEqual({entry['finding']: entry['reasons'] for entry in listing['withheld']},
                         {'finding:' + key: ['private_details'] for key in quoted})
        self.assertEqual(len(listing['blockers']), len(quoted))
        self.assertIn(SUBJECT, listing['items'][0]['payload']['body'])
        for text in quoted.values():
            self.assertNotIn(text, listing['items'][0]['payload']['body'])

    def test_engine_selected_host_state_paths_are_withheld_in_mounted_helpers(self):
        quoted = ['The ledger at /host/state/agent-workflow/plugin-state/repositories/abc/cf-workflows/ledger/runs/a.sqlite is locked.',
                  'See $XDG_STATE_HOME/agent-workflow/plugin-state/repositories/<workspace-sha256>/cf-workflows/ledger/runs.',
                  'Inspect ${XDG_STATE_HOME:-$HOME/.local/state}/agent-workflow/plugin-state/repositories/<workspace-sha256>/cf-workflows/ledger.',
                  'Check the agent-workflow/plugin-state directory for recovery.']
        mounted = SimpleNamespace(environ={'CF_WORKFLOWS_STATE': '/cf-workflows-state'},
                                  path=SimpleNamespace(realpath=lambda path: path))
        with patch.object(findings, 'os', mounted):
            listing = self.listing([finding(str(n), value, 'pr_description') for n, value in enumerate(quoted)] +
                                   [finding('subject', SUBJECT, 'commit_message', commit=HEAD)])
        self.assertEqual([item['reasons'] for item in listing['withheld']], [['private_details']] * len(quoted))
        self.assertIn(SUBJECT, listing['items'][0]['payload']['body'])

    def test_ordinary_code_identifiers_and_user_chosen_run_names_stay_publishable(self):
        self.plan['logical_run'] = 'fix'
        texts = ['This does not fix the overflow in `value`.', '`group_2` is assigned but never read.',
                 'The `merge_20240115` migration is not reversible.', 'Rename `push_add` and `merge_base`.',
                 '`task_12345678` collides with `pr_deadbeef` and `review_cafe`.',
                 '`claim_' + 'a' * 63 + '` is one character short of a generated claim ID.']
        listing = self.listing([finding(str(n), value, 'pr_description') for n, value in enumerate(texts)])
        self.assertEqual((listing['withheld'], listing['blockers']), ([], []))
        body = listing['items'][0]['payload']['body']
        for text in texts:
            self.assertEqual(body.count(text), 1)

    def test_publication_needs_its_own_permission_and_authorization(self):
        item = finding('subject', SUBJECT, 'commit_message', commit=HEAD)
        for authorizations, permissions in (({}, {'post_findings': True}), ({'post_findings': GRANT}, {}),
                                            ({'post_findings': GRANT}, {'post_findings': 1})):
            with self.subTest(authorizations=authorizations, permissions=permissions):
                self.plan['authorizations'] = authorizations
                self.plan['options']['permissions'] = permissions
                listing = self.listing([item])
                self.assertEqual(listing['items'], [])
                self.assertIn('post_findings', listing['blockers'][0])

    def test_unverified_rejected_and_dependent_findings_are_never_published(self):
        item = finding('subject', SUBJECT, 'commit_message', commit=HEAD)
        self.assertEqual(len(self.listing([item])['items']), 1)
        self.assertEqual(self.listing([item], {'subject': 'rejected'})['withheld'], [])
        self.assertEqual(self.listing([item], {'subject': 'unknown'})['withheld'][0]['reasons'], ['unverified'])
        self.current['verify']['agent'] = self.current['review']['agent']
        self.assertEqual(self.listing([item])['withheld'][0]['reasons'], ['not_independent'])

    def test_current_source_and_original_report_must_match(self):
        item = finding('subject', SUBJECT, 'commit_message', commit=HEAD)
        self.assertEqual(len(self.listing([item])['items']), 1)
        self.assertEqual(self.listing([item], report_changes={'findings': []})['withheld'][0]['reasons'], ['stale'])
        self.source_ok = False
        reasons = self.listing([item])['withheld'][0]['reasons']
        self.assertEqual(reasons, ['stale', 'unverified'])

    def test_duplicate_anchors_and_review_size_bounds_are_private_gaps(self):
        first = finding('one', INLINE, 'diff', path='code.py', line=1, side='RIGHT')
        second = finding('two', 'Also wrong.', 'diff', path='code.py', line=1, side='RIGHT')
        result = self.listing([first, second])
        self.assertEqual(len(result['items'][0]['payload']['comments']), 1)
        self.assertIn('already uses this inline anchor', result['withheld'][0]['reasons'][0])
        with patch.object(findings, 'MAX_INLINE', 1):
            second['location']['line'] = 4
            result = self.listing([first, second])
        self.assertIn('inline bound', result['withheld'][0]['reasons'][0])
        with patch.object(findings, 'MAX_BODY', 10):
            result = self.listing([finding('title', DESCRIPTION, 'pr_description')])
        self.assertEqual(result['items'], [])
        self.assertIn('exceed one review body', result['blockers'][0])


class PublicationSelection(IsolatedRules):
    def test_incoming_review_lists_only_findings_and_waits_for_reconciled_identity(self):
        snapshot = {'pr': PR, 'head': HEAD, 'base': BASE, 'target': BASE,
                    'identities': {'current': True, 'pin': HEAD, 'metadata_head': BASE, 'git_head': HEAD,
                                   'reason': 'PR metadata is behind the pinned head'}, 'blockers': []}
        with patch.object(app, '_snapshot', return_value=snapshot):
            for selector in ('ordinary', 'responses', 'all'):
                with self.subTest(selector=selector), self.assertRaisesRegex(PublicationError, 'belongs to incoming review'):
                    publishing.publication_list(None, None, None, {'mode': 'review'}, {'kind': selector})
            snapshot['identities']['current'] = False
            result = publishing.publication_list(None, None, None, {'mode': 'review'}, {'kind': 'findings'})
            self.assertEqual(result['items'], [])
            self.assertTrue(result['provisional']['provisional'])
