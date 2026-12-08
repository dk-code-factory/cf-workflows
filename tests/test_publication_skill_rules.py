"""Publication selection, authority and audience rules with literal records and narrow read ports."""
import copy
import json
from pathlib import Path
import re
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix  # noqa: F401 (exposes installed production helpers only)
from cf_workflows import admission, dk_pr_publish, dk_pr_review
from cf_workflows import dk_pr_fix as fix_preflight
from prfix import app, publishing
from prfix.core import digest, identity
from prfix.prepare import ENTRY_ACTIONS, ENTRY_OWNERS, ENTRY_PRESETS, CHECKLIST, entry_preset, prepare
from prfix.publication import (EXTENSIONS, ISSUE_KINDS, SUPPORTED, Publication,
                               PublicationError, Drift, _discussion)

HEAD, BASE = 'a' * 40, 'b' * 40
PR = identity('https://github.com/owner/repo/pull/7')


def grant(name):
    return {'request_id': name, 'instruction': 'Explicitly do ' + name + ' on this PR.', 'source': 'chat:' + name}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_bytes', 'subprocess.Popen'):
            guard = patch(target, side_effect=AssertionError('unit rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class EntryRules(IsolatedRules):
    PRESETS = {'changes': (dk_pr_publish.CHANGES, 'fix', 'pr_fixture'),
               'merge': (dk_pr_publish.REVIEW, 'review', 'review_fixture'),
               'review-post': (dk_pr_publish.REVIEW, 'review', 'review_fixture')}

    def entry(self, name, authorizations, invocation=None, **changes):
        self.transport = Mock()
        result = dk_pr_publish.preflight(name, request={'authorizations': authorizations},
            invocation=invocation, deployment={}, repository=Path('/unit/repository'),
            transport=self.transport, **changes)
        self.transport.assert_not_called()
        self.assertEqual(self.transport.mock_calls, [])
        return result

    def test_declared_actions_match_the_entry_capabilities(self):
        # The installed table is the host CAPABILITIES table of these two entries; every other
        # declared action (fork-CI approval, issue writes) has its own owner in both.
        own = {action: record for action, record in dk_pr_publish.CAPABILITIES.items()
               if record["entry"] in ENTRY_ACTIONS}
        for action, record in own.items():
            self.assertEqual(ENTRY_ACTIONS[record["entry"]][action], record["preset"], action)
        self.assertEqual({a for actions in ENTRY_ACTIONS.values() for a in actions}, set(own))
        self.assertEqual(set(ENTRY_OWNERS), set(dk_pr_publish.CAPABILITIES) - set(own) | set(dk_pr_publish.OWNERS))
        for preset, (options, mode, _) in self.PRESETS.items():
            self.assertEqual(ENTRY_PRESETS[preset][0], mode)
            self.assertEqual(dk_pr_publish.PRESETS[preset]["mode"], mode)

    def test_every_supported_action_has_one_declared_capability(self):
        kinds = [kind for record in dk_pr_publish.CAPABILITIES.values() for kind in record['kinds']]
        self.assertEqual(sorted(kinds), sorted(set(SUPPORTED) - {'rewrite'}))
        for action, record in dk_pr_publish.CAPABILITIES.items():
            for kind in record['kinds']:
                self.assertEqual(SUPPORTED[kind][0], action)
            self.assertEqual(fix_preflight.PUBLICATION_ACTIONS[action], record['permission'])
        self.assertEqual(set(dk_pr_publish.CAPABILITIES) | set(dk_pr_publish.OWNERS), set(admission.ACTIONS))
        # Issue kinds are supported for cf-workflows:dk-issue (#32), never for these entries.
        self.assertEqual(set(EXTENSIONS) | set(ISSUE_KINDS), set(dk_pr_publish.OWNERS))
        self.assertNotIn('approve_pr', EXTENSIONS)

    def test_unsupported_or_misrouted_actions_reject_before_any_effect(self):
        cases = [
            ('dk-pr-publish', {}, None, 'request.authorizations', 'explicit authorization'),
            ('dk-pr-publish', {'approve_pr': grant('a')}, None, 'request.authorizations.approve_pr', 'dk-pr-review-post'),
            ('dk-pr-publish', {'post_findings': grant('a')}, None, 'request.authorizations.post_findings', 'dk-pr-review-post'),
            ('dk-pr-review-post', {'merge': grant('a')}, None, 'request.authorizations.merge', 'dk-pr-publish'),
            ('dk-pr-review-post', {'push': grant('a')}, None, 'request.authorizations.push', 'dk-pr-publish'),
            ('dk-pr-publish', {'approve_fork_ci': grant('a')}, None, 'request.authorizations.approve_fork_ci',
             'dk-ci-approve'),
            ('dk-pr-review-post', {'approve_fork_ci': grant('a')}, None, 'request.authorizations.approve_fork_ci',
             'dk-ci-approve'),
            ('dk-pr-publish', {'create_issue': grant('a')}, None, 'request.authorizations.create_issue', '#32'),
            ('dk-pr-publish', {'edit_issue': grant('a')}, None, 'request.authorizations.edit_issue', '#32'),
            ('dk-pr-publish', {'iterate': grant('a')}, None, 'request.authorizations.iterate', 'no declared'),
            ('dk-pr-publish', {'merge': grant('m'), 'push': grant('p')}, None, 'request.authorizations', 'separate'),
            ('dk-pr-publish', {'edit_pr': grant('e')}, {'options': {'tasks': ['describe-pr']}}, 'invocation', 'preset'),
            ('dk-pr-publish', {'edit_pr': grant('e')}, {'prompts': []}, 'invocation', 'preset'),
            ('dk-pr-publish', {'edit_pr': grant('e')}, {'permissions': {'merge': True}}, 'invocation.permissions.merge',
             'requested'),
        ]
        for name, authorizations, invocation, path, message in cases:
            with self.subTest(name=name, authorizations=sorted(authorizations), invocation=invocation):
                result = self.entry(name, authorizations, invocation)
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path))
                self.assertIn(message, result['error']['message'])
                self.assertEqual(self.transport.mock_calls, [])
        for name, options, path in (('dk-pr-publish', {'default_merge_method': 'rebase'}, 'options.default_merge_method'),
                                    ('dk-pr-publish', {'review_requests': {'reviewers': ['a'], 'team_reviewers': []}},
                                     'options.review_requests'),
                                    ('dk-pr-publish', {'unknown': 1}, 'options.unknown'),
                                    ('dk-pr-review-post', {'blocking_event': 'APPROVE'}, 'options.blocking_event'),
                                    ('dk-pr-review-post', {'nonblocking_event': 'REQUEST_CHANGES'},
                                     'options.nonblocking_event'),
                                    ('dk-pr-review-post', {'include_summary': 'yes'}, 'options.include_summary')):
            with self.subTest(options=options):
                result = self.entry(name, {'post_findings' if name.endswith('post') else 'edit_pr': grant('x')},
                                    options=options)
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path))
                self.assertEqual(self.transport.mock_calls, [])

    def test_routing_accepts_each_preset_and_rejects_foreign_or_mixed_actions(self):
        valid = (('dk-pr-publish', {'edit_pr': grant('e')}, 'changes'),
                 ('dk-pr-publish', {'merge': grant('m')}, 'merge'),
                 ('dk-pr-review-post', {'approve_pr': grant('a'), 'post_findings': grant('p')}, 'review-post'))
        for entry, grants, preset in valid:
            self.assertEqual(entry_preset(entry, grants), preset)
            self.assertEqual(dk_pr_publish.select(entry, grants), preset)
        for entry, grants, message in (
                ('dk-pr-publish', {}, 'explicit authorization'),
                ('dk-pr-publish', {'approve_pr': grant('a')}, 'dk-pr-review-post'),
                ('dk-pr-publish', {'post_findings': grant('p')}, 'dk-pr-review-post'),
                ('dk-pr-review-post', {'merge': grant('m')}, 'dk-pr-publish'),
                ('dk-pr-review-post', {'push': grant('p')}, 'dk-pr-publish'),
                ('dk-pr-publish', {'approve_fork_ci': grant('a')}, 'dk-ci-approve'),
                ('dk-pr-review-post', {'approve_fork_ci': grant('a')}, 'dk-ci-approve'),
                ('dk-pr-publish', {'create_issue': grant('i')}, '#32'),
                ('dk-pr-publish', {'edit_issue': grant('i')}, '#32'),
                ('dk-pr-publish', {'iterate': grant('i')}, 'no declared'),
                ('dk-pr-publish', {'merge': grant('m'), 'push': grant('p')}, 'separate invocations'),
                ('dk-pr-fix', {'edit_pr': grant('e')}, 'unknown publication entry')):
            with self.subTest(entry=entry, grants=grants), self.assertRaisesRegex(ValueError, message):
                entry_preset(entry, grants)

    def test_entry_option_defaults_provenance_and_allowed_values(self):
        options = dk_pr_publish.check_options('dk-pr-publish', None)
        self.assertEqual(options['default_merge_method'], {'value': 'squash', 'source': 'default'})
        for method in ('merge', 'squash'):
            self.assertEqual(dk_pr_publish.check_options('dk-pr-publish', {'default_merge_method': method})[
                'default_merge_method'], {'value': method, 'source': 'invocation'})
        reviewers = {'reviewers': [], 'team_reviewers': []}
        checked = dk_pr_publish.check_options('dk-pr-publish', {'review_requests': reviewers})
        reviewers['reviewers'].append('changed')
        self.assertEqual(checked['review_requests']['value'], {'reviewers': [], 'team_reviewers': []})
        for value in (False, True):
            self.assertEqual(dk_pr_publish.check_options('dk-pr-review-post', {'include_summary': value})[
                'include_summary'], {'value': value, 'source': 'invocation'})
        self.assertEqual(dk_pr_publish.check_options('dk-pr-review-post', {'blocking_event': 'COMMENT'})[
            'blocking_event']['value'], 'COMMENT')

    @staticmethod
    def admitted(settings, stages=None):
        return {'preflight': 'admitted', 'structural': 'accepted', 'semantic': None,
                'snapshot': {'options': {'settings': {'value': settings}}, 'plan': {
                    'stages': stages or [{'kind': 'tasks', 'phase': 'tasks'}, {'kind': 'reviews', 'phase': 'tasks'}],
                    'tasks': []}}, 'inputs': {'settings': settings}, 'installation': {}}

    def test_review_options_merge_only_named_settings(self):
        configured = {'strict': True, 'request_changes': False}
        for options, expected, admissions in (
                (None, configured, 1),
                ({'include_summary': True}, {**configured, 'include_summary': True}, 2),
                ({'blocking_event': 'REQUEST_CHANGES'}, {**configured, 'request_changes': True}, 2),
                ({'blocking_event': 'COMMENT'}, configured, 1),
                ({'nonblocking_event': 'COMMENT'}, configured, 1)):
            with self.subTest(options=options):
                def admit(**arguments):
                    settings = arguments['invocation']['options'].get('settings', configured)
                    return self.admitted(copy.deepcopy(settings))
                # Admission is the downstream port; the entry's actual merge and precedence rules execute.
                with patch.object(dk_pr_review, 'preflight', side_effect=admit) as port:
                    result = self.entry('dk-pr-review-post', {'post_findings': grant('p')},
                                        {'permissions': {'post_findings': True}}, options=options)
                self.assertEqual(result['inputs']['settings'], expected)
                self.assertEqual(result['snapshot']['options']['settings']['value'], expected)
                self.assertEqual(port.call_count, admissions)
                self.assertEqual(result['entry']['preset'], 'review-post')

    def test_admitted_stage_shape_cannot_override_the_entry(self):
        for stages in ([{'kind': 'reviews', 'phase': 'tasks'}],
                       [{'kind': 'tasks', 'phase': 'finalizers'}, {'kind': 'reviews', 'phase': 'tasks'}]):
            with self.subTest(stages=stages), patch.object(dk_pr_review, 'preflight',
                    return_value=self.admitted({}, stages)):
                result = self.entry('dk-pr-review-post', {'post_findings': grant('p')})
                self.assertEqual(result['preflight'], 'rejected')
                self.assertIn('exactly its review-post preset', result['error']['message'])


class InstalledPreparation(IsolatedRules):
    def compile(self, entry, authorizations, **changes):
        preset = 'changes' if 'edit_pr' in authorizations else 'merge' if 'merge' in authorizations else 'review-post'
        options = dk_pr_publish.PRESETS[preset]
        controls = {'entry': entry, 'mode': options['mode'], 'tasks': options['options']['tasks'],
                    'reviewers': options['options']['reviewers'], 'finalizers': [],
                    'adapters': {name: dict(admission.BUNDLED_ADAPTERS[name])
                                 for name in ('prepare-publication', 'describe-pr', 'read-feedback', 'review', 'simplify')},
                    'limits': {'review_cycles': 1}, **changes}
        request = {'pr': PR['url'], 'instructions': 'Publish exactly these changes.', 'authorizations': authorizations}
        definitions = {role: b'native definition' for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
        # Only state/artifact/capture readers are replaced. Production task compilation and entry shape checks run.
        with patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, **kw: path), \
                patch('prfix.prepare.state_directory'), patch('prfix.prepare.Ledger'), \
                patch('prfix.prepare._helper_manifest', return_value={}), \
                patch('prfix.capture.capture', return_value={'head': HEAD}), \
                patch('prfix.capture.resource_digests', return_value={}), \
                patch('prfix.prepare.artifact', side_effect=lambda root, plan: plan):
            return prepare(Path('/unit/repository'), request, controls, 'execution', Mock(), definitions)['plan']

    def test_installed_entry_modes_and_exact_task_shapes(self):
        for entry, grants in (('dk-pr-publish', {'edit_pr': grant('e')}),
                              ('dk-pr-publish', {'merge': grant('m')}),
                              ('dk-pr-review-post', {'post_findings': grant('p')})):
            with self.subTest(entry=entry, grants=grants):
                plan = self.compile(entry, grants)
                self.assertEqual(plan['mode'], 'fix' if 'edit_pr' in grants else 'review')
        for entry, grants, changes, message in (
                ('dk-pr-publish', {'edit_pr': grant('e')}, {'mode': 'review'}, 'fix mode only'),
                ('dk-pr-publish', {'merge': grant('m')}, {'mode': 'fix'}, 'review mode only'),
                ('dk-pr-publish', {'edit_pr': grant('e')}, {'tasks': ['describe-pr', {'stage': 'publication'}]},
                 'exactly its changes preset'),
                ('dk-pr-publish', {'edit_pr': grant('e')}, {'tasks': ['prepare-publication', {'stage': 'reviews'},
                  {'stage': 'publication'}], 'reviewers': [['review']]}, 'exactly its changes preset'),
                ('dk-pr-review-post', {'post_findings': grant('p')}, {'tasks': [{'stage': 'reviews'}]},
                 'exactly its review-post preset')):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                self.compile(entry, grants, **changes)


class ApprovalRules(IsolatedRules):
    def setUp(self):
        super().setUp()
        self.publisher = object.__new__(Publication)
        self.publisher.pr = PR
        self.publisher.plan = {'authorizations': {'approve_pr': grant('a')},
                               'options': {'permissions': {'approve_pr': True}, 'accounts': []}}
        self.evidence = {'approve': True, 'head': HEAD, 'target': BASE, 'evidence': ['accepted:review']}
        self.publisher.approval = lambda intent: copy.deepcopy(self.evidence)
        self.intent = {'head': HEAD, 'target': BASE}
        self.live = {'metadata': {'user': {'id': 21}}, 'viewer': {'id': 11}}

    def test_approval_needs_its_own_permission_and_authorization(self):
        self.publisher._permission('approve_pr')
        self.assertEqual(self.publisher._authorization('approve_pr'), grant('a'))
        self.publisher.plan['options']['permissions'] = {'post_findings': True, 'merge': True}
        with self.assertRaisesRegex(PublicationError, 'permission'):
            self.publisher._permission('approve_pr')
        self.publisher.plan['authorizations'] = {'post_findings': grant('p')}
        with self.assertRaisesRegex(PublicationError, 'authorization'):
            self.publisher._authorization('approve_pr')

    def test_approval_grants_require_exact_instruction_and_source(self):
        for authority in ({}, {'request_id': 'x', 'instruction': 'y'},
                          {**grant('a'), 'instruction': ''}, {**grant('a'), 'source': None},
                          {**grant('a'), 'extra': 'unsupported'}):
            with self.subTest(authority=authority), self.assertRaises(ValueError):
                self.publisher.plan['authorizations']['approve_pr'] = authority
                self.publisher._authorization('approve_pr')

    def test_own_pr_and_host_scoped_personal_accounts_cannot_approve(self):
        self.publisher._approval_gate(self.intent, self.live)
        for author, accounts in ((11, []), (21, [{'host': 'GITHUB.COM', 'id': 21}])):
            self.live['metadata']['user']['id'] = author
            self.publisher.plan['options']['accounts'] = accounts
            snapshot = {'pr': PR, 'author_id': author, 'actor_id': 11}
            self.assertTrue(publishing._own(snapshot, self.publisher.plan))
            with self.assertRaisesRegex(PublicationError, 'never approves its own PR'):
                self.publisher._approval_gate(self.intent, self.live)
        self.publisher.plan['options']['accounts'] = [{'host': 'other.example', 'id': 21}]
        self.assertFalse(publishing._own({'pr': PR, 'author_id': 21, 'actor_id': 11}, self.publisher.plan))
        self.publisher._approval_gate(self.intent, self.live)

    def test_approval_requires_current_complete_clean_review_evidence(self):
        self.publisher._approval_gate(self.intent, self.live)
        for evidence, message in (({**self.evidence, 'approve': False}, 'clean independent review'),
                                  ({**self.evidence, 'head': 'c' * 40}, 'another head'),
                                  ({**self.evidence, 'target': 'c' * 40}, 'another head'),
                                  ({**self.evidence, 'evidence': []}, 'evidence'),
                                  (None, 'unavailable')):
            with self.subTest(evidence=evidence), self.assertRaisesRegex(PublicationError, message):
                self.publisher.approval = (lambda intent: evidence) if evidence is not None else None
                self.publisher._approval_gate(self.intent, self.live)

    def test_no_approval_proposal_without_its_own_grant(self):
        self.publisher.plan['authorizations'] = {'post_findings': grant('p')}
        self.assertEqual(publishing.approval_proposal(None, None, None, self.publisher.plan, {}),
                         {'invoke': False, 'proposal': {}})


class AudienceRules(IsolatedRules):
    def setUp(self):
        super().setUp()
        self.publisher = object.__new__(Publication)
        self.publisher.plan = {'authorizations': {'edit_pr': grant('e')},
                               'options': {'permissions': {'edit_pr': True}}}
        self.publisher.source_validator = lambda reference: reference.startswith('accepted:')
        self.live = {'metadata': {'id': 7, 'state': 'open', 'merged': False, 'title': 'Before',
                     'head': {'sha': HEAD, 'ref': 'topic', 'repo': {'full_name': 'owner/repo'}},
                     'base': {'sha': BASE}}, 'viewer': {'id': 11}}
        self.intent = {'id': 'edit', 'kind': 'edit_pr', 'action': 'edit_pr', 'permission': 'edit_pr',
                       'authorization': grant('e'), 'head': HEAD, 'lease': HEAD, 'target': BASE,
                       'branch': 'topic', 'head_repository': 'owner/repo', 'actor_id': 11, 'pr_id': 7,
                       'sources': ['accepted:proposal'], 'discussion': _discussion(self.live),
                       'before': {'title': 'Before'}, 'payload': {'title': 'After'}}
        self.audience = {'fingerprint': digest(self.intent), 'suitable': True, 'audience': 'PR participants',
                         'evidence': ['accepted:audience']}

    def test_audience_accepts_only_the_exact_suitable_payload_and_sources(self):
        self.publisher._gate(self.intent, self.live, self.audience)
        for change, error in (({'suitable': False}, PublicationError),
                              ({'suitable': 1}, PublicationError),
                              ({'fingerprint': 'c' * 64}, PublicationError),
                              ({'evidence': []}, PublicationError),
                              ({'audience': ''}, ValueError),
                              ({'evidence': ['stale:audience']}, PublicationError)):
            with self.subTest(change=change), self.assertRaises(error):
                self.publisher._gate(self.intent, self.live, {**self.audience, **change})
        self.intent['sources'] = ['stale:proposal']
        self.audience['fingerprint'] = digest(self.intent)
        with self.assertRaisesRegex(Drift, 'source is stale'):
            self.publisher._gate(self.intent, self.live, self.audience)

    def test_audience_source_verifies_original_report_identity_and_verdict(self):
        report = {'complete': True, 'findings': [], 'blockers': [],
                  'evidence': [{'id': 'code', 'path': 'code.py', 'sha256': 'd' * 64}],
                  'checklist': [{'id': item['id'], 'status': 'completed', 'evidence': ['code']} for item in CHECKLIST],
                  'audience': self.audience}
        row = {'kind': 'audience', 'task': 'audience:edit', 'agent': 'agent_' + '1' * 32,
               'fingerprint': digest(self.intent), 'report': json.dumps(report)}
        saved = {'id': 'edit', 'fingerprint': digest(self.intent)}
        wrapper = {'intent': 'edit', 'agent': row['agent'], 'report': report}
        ledger = Mock()
        ledger.db.execute.return_value.fetchone.return_value = row
        def check():
            return publishing._source(Path('/unit/repository'), None, ledger, {}, 'accepted:audience',
                                      audience_intent=saved)
        # The retained-row, artifact and source-byte readers are ports; report, checklist,
        # producer identity and suitable-verdict validation all execute unmocked.
        with patch.object(publishing, 'read_artifact', side_effect=lambda root, ref: copy.deepcopy(wrapper)), \
                patch.object(app, 'source_file', return_value='d' * 64):
            self.assertEqual(check(), row)
            for field, value, message in (('task', 'audience:other', 'another publication'),
                                           ('fingerprint', 'c' * 64, 'fingerprint differs'),
                                           ('agent', 'login:maintainer', 'opaque native')):
                with self.subTest(field=field), self.assertRaisesRegex(PublicationError, message):
                    changed = {**row, field: value}
                    ledger.db.execute.return_value.fetchone.return_value = changed
                    # Agent mismatch has its own earlier integrity guard; keep wrapper identical to row.
                    wrapper['agent'] = changed['agent']
                    check()
                wrapper['agent'] = row['agent']
            ledger.db.execute.return_value.fetchone.return_value = row
            for change in ({'suitable': False}, {'fingerprint': 'c' * 64}):
                with self.subTest(change=change), self.assertRaisesRegex(PublicationError, 'exact payload'):
                    report['audience'] = {**self.audience, **change}
                    row['report'] = json.dumps(report)
                    check()
    def test_retained_audience_requires_unchanged_independent_native_producer(self):
        report = {'audience': self.audience}
        row = {'reference': 'accepted:audience', 'agent': 'agent_' + '1' * 32,
               'fingerprint': digest(self.intent), 'report': json.dumps(report)}
        wrapper = {'intent': 'edit', 'agent': row['agent'], 'report': report}
        saved = {'id': 'edit', 'fingerprint': digest(self.intent), 'intent': self.intent}
        ledger = Mock()
        ledger.db.execute.return_value.fetchone.return_value = row
        def check():
            return publishing._retained_audience(Path('/unit/repository'), ledger, saved)
        with patch.object(publishing, 'read_artifact', side_effect=lambda root, ref: copy.deepcopy(wrapper)), \
                patch.object(publishing, '_report_row', return_value={'agent': 'agent_' + '2' * 32}) as producer:
            self.assertEqual(check(), row)
            producer.assert_called_once_with(ledger, 'accepted:proposal')
            producer.return_value = {'agent': row['agent']}
            with self.assertRaisesRegex(PublicationError, 'not independent'):
                check()
            producer.return_value = {'agent': 'agent_' + '2' * 32}
            for changed in ({'intent': 'other'}, {'agent': 'agent_' + '3' * 32}, {'report': {}}):
                with self.subTest(changed=changed), self.assertRaisesRegex(PublicationError, 'identity changed'):
                    original = copy.deepcopy(wrapper)
                    wrapper.update(changed)
                    try:
                        check()
                    finally:
                        wrapper.clear()
                        wrapper.update(original)
            ledger.db.execute.return_value.fetchone.return_value = None
            with self.assertRaisesRegex(PublicationError, 'no retained accepted'):
                check()
