"""Installed drafting adapter rules without Git, a database or engine sessions.

The library owns exhaustive shared text-validation permutations. The source
contract in test_dk_pr_fix_drafting proves those validators are shipped unchanged;
these units cover the installed adapter's envelope, settings and entry guards.
"""
import dk_pr_fix as _policy_helpers
from prfix import drafting as drafting_policy
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix as _helpers  # noqa: F401 (installed production helper import path)
from prfix import drafting, prepare as compiler
from cf_workflows import admission, drafting as library

PR = 'https://github.com/owner/repo/pull/7'
DESCRIPTION = '## Issue\n\nThe value was stale.\n\n## Fix\n\nSet the value to 2.\n'


def grant():
    return {'request_id': 'user-1', 'instruction': 'Publish it.', 'source': 'chat:1'}


def context():
    return {'kind': drafting_policy.KIND, 'entry': 'dk-pr-description',
            'options': copy.deepcopy(drafting.ENTRIES['dk-pr-description']['options']),
            'evidence': {'current': {'title': 'Change', 'body': 'Change a value'},
                         'sources': [{'id': 'diff', 'kind': 'diff', 'text': 'The value changes.'}],
                         'templates': [], 'references': [7], 'linked': [], 'urls': [],
                         'decisions': None, 'constraints': []}}


def draft():
    return {'title': 'Set the value to 2', 'body': DESCRIPTION, 'template': None, 'omitted': [],
            'claims': [{'text': 'The value changes.', 'sources': ['diff']}], 'questions': [],
            'summary': 'Drafted from the diff.'}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed drafting rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class ReportRules(RuleCase):
    def test_only_a_read_only_draft_deliverable_is_accepted(self):
        assignment = {'drafting': context()}
        supplied = {'deliverables': {'draft': draft()}, 'operations': [], 'changes': []}
        accepted = drafting.check(Path('/unit/repository'), {}, supplied, assignment)
        self.assertEqual(accepted['draft'], {'title': 'Set the value to 2', 'body': DESCRIPTION})
        for label, report, assigned, expected in (
                ('missing context', supplied, {}, 'drafting context'),
                ('operations', {**supplied, 'operations': ['edit_pr']}, assignment, 'no operations'),
                ('changes', {**supplied, 'changes': ['code.py']}, assignment, 'read-only'),
                ('other deliverable', {**supplied, 'deliverables': {'draft': draft(), 'commit': 'x'}},
                 assignment, 'only its draft'),
                ('malformed draft', {**supplied, 'deliverables': {'draft': None}}, assignment, 'must be an object')):
            with self.subTest(label), self.assertRaisesRegex(drafting.Blocked, expected):
                drafting.check(Path('/unit/repository'), {}, report, assigned)

    def test_original_context_lists_are_decoded_and_copied(self):
        ctx = context()
        original = copy.deepcopy(ctx)
        checked = drafting._evidence(ctx)
        self.assertEqual(checked['references'], {7})
        self.assertEqual(checked['linked'], set())
        self.assertEqual(checked['urls'], set())
        checked['references'].add(12)
        checked['current']['title'] = 'changed'
        self.assertEqual(ctx, original)


class SettingsRules(RuleCase):
    def test_entry_settings_keep_requested_metadata_distinct_from_configured_defaults(self):
        supplied = {'labels': ['tests'], 'metadata': {'labels': ['bug'], 'assignees': ['alice']}, 'issue': 12}
        plan = {'settings': {'drafting': {'dk-issue': supplied}}}
        values, requested = drafting.settings(plan, 'dk-issue')
        self.assertEqual(values['labels'], ['tests'])
        self.assertEqual(requested, {'metadata': {'labels': ['bug'], 'assignees': ['alice']}, 'issue': 12})
        values['labels'].append('changed')
        requested['metadata']['labels'].append('changed')
        self.assertEqual(supplied['labels'], ['tests'])
        self.assertEqual(supplied['metadata']['labels'], ['bug'])
        self.assertEqual(drafting.settings({}, 'dk-issue')[1], {'metadata': None, 'issue': None})

    def test_settings_refuse_foreign_entry_options_and_malformed_issue_metadata(self):
        for name, value, reason in (
                ('dk-pr-description', {'labels': []}, 'entry options'),
                ('dk-issue', {'issue': 0}, 'issue number'),
                ('dk-issue', {'issue': True}, 'issue number'),
                ('dk-issue', {'metadata': {'other': []}}, 'only labels and assignees'),
                ('dk-issue', {'metadata': {'labels': ['bug', 'bug']}}, 'distinct')):
            with self.subTest(name=name, value=value), self.assertRaisesRegex(drafting.Blocked, reason):
                drafting.settings({'settings': {'drafting': {name: value}}}, name)

    def issue_context(self, settings, provider):
        plan = {'pr': {'owner': 'owner', 'name': 'repo', 'number': 7},
                'instructions': 'File an issue about the missing test.',
                'settings': {'drafting': {'dk-issue': settings}}}
        # Both are file-reading ports. Metadata selection remains the real
        # installed context function and the actual provider-list port.
        with patch.object(drafting, '_guidance', return_value=[]), patch.object(drafting, 'templates', return_value=[]):
            return drafting.context(Path('/unit/repository'), provider, plan, {'skill': 'draft-issue'}, {})

    def test_missing_requested_metadata_blocks_before_any_session(self):
        provider = Mock(spec=['pages'])
        provider.pages.return_value = [{'name': 'tests'}]
        with self.assertRaisesRegex(drafting.Blocked, 'requested labels do not exist'):
            self.issue_context({'metadata': {'labels': ['nope']}}, provider)
        provider.pages.assert_called_once_with('repos/owner/repo/labels?per_page=100')
        accepted = self.issue_context({'metadata': {'labels': ['tests']}}, provider)
        self.assertEqual(accepted['evidence']['metadata']['labels'], {'value': ['tests'], 'source': 'request'})


class PreparationRules(RuleCase):
    def call(self, tasks, *, entry=None, authorizations=None, permissions=None, settings=None):
        controls = {'tasks': tasks, 'finalizers': [], 'reviewers': [],
                    'adapters': {name: dict(admission.BUNDLED_ADAPTERS[name]) for name in
                                 ('describe-pr', 'draft-issue', 'draft-commit-message', 'read-feedback')},
                    'accounts': [], 'settings': settings or {}, 'resources': [], 'turns': 8,
                    'mode': 'fix', 'permissions': permissions or {}}
        if entry is not None:
            controls['entry'] = entry
        request = {'pr': PR, 'instructions': 'Describe the change.', 'logical_run': 'unit-drafting',
                   'authorizations': authorizations or {}}
        definitions = {role: ('name: ' + role).encode() for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
        return compiler.prepare(Path('/unit/repository'), request, controls, 'execution', definitions=definitions)

    def test_entry_presets_and_issue_ownership_reject_before_any_effect(self):
        cases = [
            (['describe-pr', 'read-feedback', {'stage': 'publication'}], {'entry': 'dk-pr-description'}, 'preset'),
            (['draft-issue'], {'entry': 'dk-issue'}, 'preset'),
            (['describe-pr'], {'entry': 'dk-pr-description', 'authorizations': {'create_issue': grant()}}, 'accepts only edit_pr'),
            (['describe-pr'], {'authorizations': {'create_issue': grant()}}, 'belongs to cf-workflows:dk-issue'),
            (['draft-issue'], {'permissions': {'create_issue': True}}, 'belong to cf-workflows:dk-issue'),
            (['draft-commit-message'], {'entry': 'dk-commit-message', 'authorizations': {'edit_pr': grant()}}, 'accepts only no'),
            (['describe-pr'], {'settings': {'drafting': {'dk-pr-description': {'labels': []}}}}, 'entry options'),
            (['draft-issue'], {'settings': {'drafting': {'dk-issue': {'issue': 0}}}}, 'issue number'),
        ]
        closed_ledger = Mock(spec=['close'])
        source_read = Mock(side_effect=RuntimeError('reached-source-reader'))
        # Only canonical path lookup, state storage and source reading are
        # replaced. The actual compiler performs the selections and guards.
        with patch.object(Path, 'resolve', lambda value, *args, **kwargs: value), \
                patch.object(compiler, 'state_directory', return_value=Path('/unit/state')), \
                patch.object(compiler, 'Ledger', return_value=closed_ledger), \
                patch.object(compiler, '_helper_manifest', source_read):
            for tasks, extra, error in cases:
                with self.subTest(error), self.assertRaisesRegex(ValueError, error):
                    self.call(tasks, **extra)
            source_read.assert_not_called()
            # A valid preset reaches the source-reader boundary: none of the
            # negative cases passes because the fixture itself is malformed.
            with self.assertRaisesRegex(RuntimeError, '^reached-source-reader$'):
                self.call(['describe-pr', {'stage': 'publication'}], entry='dk-pr-description')
            source_read.assert_called_once()


class EntryRules(RuleCase):
    def test_unsupported_inputs_reject_before_the_engine(self):
        cases = (
            ('dk-pr-description', {'request': {'repository': 'github.com/owner/repo', 'instructions': 'x'}}, 'request.repository'),
            ('dk-pr-description', {'authorizations': ('create_issue',)}, 'request.authorizations'),
            ('dk-commit-message', {'authorizations': ('edit_pr',)}, 'request.authorizations'),
            ('dk-pr-description', {'invocation': {'prompts': []}}, 'invocation'),
            ('dk-pr-description', {'metadata': {'labels': ['bug']}}, 'metadata'),
            ('dk-issue', {'issue': 0}, 'issue'),
            ('dk-issue', {'options': {'update_title': False}}, 'options.update_title'),
        )
        closed = Mock(side_effect=AssertionError('invalid entry reached the shared ingress'))
        with patch.object(library.dk_pr_fix, 'preflight', closed):
            for name, extra, path in cases:
                with self.subTest(path):
                    extra = dict(extra)
                    actions = extra.pop('authorizations', ())
                    request = extra.pop('request', {'pr': PR, 'instructions': 'Draft the change.'})
                    if actions:
                        request['authorizations'] = {action: grant() for action in actions}
                        extra['invocation'] = {'permissions': {action: True for action in actions}}
                    result = library.installed(name, request=request, configuration=None, deployment={},
                                               repository=Path('/unit/repository'), transport=closed, **extra)
                    self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path))
        closed.assert_not_called()
