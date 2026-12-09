"""Installed splitting envelope, settings, compiler and publication rules over memory ports.

The source-parity integration proves shared validators are shipped unchanged;
these units cover installed adapter rules without Git, a database or agent sessions.
"""
import dk_pr_fix as _policy_helpers
from prfix import splitting as splitting_policy
import copy
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix as _helpers  # noqa: F401 (installed production helper import path)
from prfix import prepare as compiler, splitting
from cf_workflows import admission, splitting as library

PR_URL = 'https://github.com/owner/repo/pull/7'
LOCAL = {'request_id': 'user-2', 'instruction': 'Organize locally.', 'source': 'chat:2'}
ACTOR = ('Fixture', 'fixture@example.invalid')
BOB = ('Bob Builder', 'bob@example.invalid')
PASS = ['python3', '-c', 'print("validated")']


def grant(action):
    return {'request_id': 'user-1', 'instruction': 'Allow ' + action, 'source': 'chat:1'}


def assignment(name='dk-commit-split'):
    records = [
        {'sha': 'a' * 40, 'author': {'name': BOB[0], 'email': BOB[1]},
         'paths': {'lib/helper.py': None}, 'trailers': ['Signed-off-by: Bob Builder <bob@example.invalid>']},
        {'sha': 'b' * 40, 'author': {'name': ACTOR[0], 'email': ACTOR[1]},
         'paths': {'src/feature.py': None, 'notes file.md': None}, 'trailers': []},
        {'sha': 'c' * 40, 'author': {'name': ACTOR[0], 'email': ACTOR[1]},
         'paths': {'src/feature.py': None}, 'trailers': []},
    ]
    changes = {path: [None, ['100644', 'd' * 40]]
               for path in ('lib/helper.py', 'src/feature.py', 'notes file.md')}
    return {'splitting': {'kind': splitting_policy.KIND, 'entry': name,
        'options': copy.deepcopy(splitting.ENTRIES[name]['options']), 'policy': None,
        'context': {'commits': records, 'changes': sorted(changes)},
        'evidence': {'records': records, 'owners': [ACTOR[1]], 'changes': changes,
                     'pr': {'url': PR_URL, 'head_ref': 'change', 'base_ref': 'main'}}}}


def plan(name='dk-commit-split', **settings):
    return {'logical_run': 'unit-split', 'pr': {'url': PR_URL},
            'tasks': [{'id': 'task-1', 'skill': splitting.ENTRIES[name]['adapter'], 'splitting': name}],
            'settings': {'splitting': {name: settings}}}


def assessed(ctx, reason='One logical change.'):
    return [{'commit': item['sha'], 'reason': reason} for item in ctx['context']['commits']]


def unchanged(ctx):
    return {'outcome': 'no_change', 'assessments': assessed(ctx), 'series': [], 'summary': 'Boundaries hold.',
            'questions': []}


def reorganize(ctx, typo='Fix a typo in the notes\n'):
    """Fix the typo first, then the feature with its fixup folded in: a tree-preserving reorder."""
    _, mixed, fixup = [item['sha'] for item in ctx['context']['commits']]
    return {'outcome': 'reorganize', 'assessments': assessed(ctx, 'Mixed commit and a fixup.'), 'series': [
        {'message': typo, 'units': [{'commit': mixed, 'paths': ['notes file.md']}], 'reason': 'An unrelated fix.'},
        {'message': 'Add the feature\n', 'units': [{'commit': mixed, 'paths': ['src/feature.py']},
                                                   {'commit': fixup, 'paths': ['src/feature.py']}],
         'reason': 'The feature with its fixup folded in.'}],
        'summary': 'Split the mixed commit and fold the fixup.', 'questions': []}


def scoped(ctx, path='notes file.md'):
    return [{'path': name, 'scope': 'unrelated' if name == path else 'core', 'reason': 'Assessed.'}
            for name in ctx['context']['changes']]


def split(ctx):
    return {'outcome': 'split', 'assessments': scoped(ctx), 'splits': [{
        'id': 'notes', 'kind': 'unrelated', 'paths': ['notes file.md'], 'branch': 'split/notes',
        'title': 'Fix a typo in the notes', 'body': 'Moved out of ' + PR_URL + '.\n',
        'message': 'Fix a typo in the notes\n', 'reason': 'Unrelated to the feature.'}],
        'source_message': 'Move the notes fix to its own pull request\n', 'summary': 'Move the typo fix.',
        'questions': []}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('installed splitting rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class PreparationRules(RuleCase):
    def compile(self, entry, *, authorizations=None, permissions=None, settings=None, tasks=None):
        adapter = splitting.ENTRIES[entry or 'dk-commit-split']['adapter']
        controls = {'tasks': tasks or [adapter, {'stage': 'publication'}], 'finalizers': [], 'reviewers': [],
                    'adapters': {adapter: dict(admission.BUNDLED_ADAPTERS[adapter])},
                    'accounts': [], 'settings': settings or {}, 'resources': [], 'turns': 8,
                    'mode': 'fix', 'permissions': permissions or {}}
        if entry is not None:
            controls['entry'] = entry
        request = {'pr': PR_URL, 'instructions': 'Organize this PR.', 'logical_run': 'unit-split',
                   'authorizations': authorizations or {}}
        definitions = {role: ('name: ' + role).encode() for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
        return compiler.prepare(Path('/unit/repository'), request, controls, 'execution', definitions=definitions)

    def test_entry_presets_permissions_and_settings_reject_before_any_effect(self):
        cases = [
            ('dk-commit-split', {'tasks': ['inspect-commits']}, 'runs exactly its preset'),
            ('dk-commit-split', {'authorizations': {'create_pr': grant('c')}}, 'accepts only push'),
            ('dk-commit-split', {'permissions': {'push_commits': True}}, 'enables only rewrite_commits'),
            ('dk-pr-split', {'permissions': {'rewrite_commits': True}}, 'belong to cf-workflows:dk-commit-split'),
            ('dk-pr-split', {'settings': {'splitting': {'dk-pr-split': {'policy': None}}}}, 'library procedure'),
            ('dk-pr-split', {'settings': {'splitting': {'dk-pr-split': {'rewrite': {'request_id': 'x'}}}}},
             'explicit'),
            ('dk-commit-split', {'settings': {'splitting': {'dk-commit-split': {'max_passes': 9}}}}, '1 to 5'),
            ('dk-commit-split', {'settings': {'splitting': {'dk-commit-split': {'validation_commands': [[]]}}}},
             'validation commands'),
        ]
        closed_ledger = Mock(spec=['close'])
        source_reader = Mock(side_effect=RuntimeError('reached-source-reader'))
        with patch.object(Path, 'resolve', lambda value, *args, **kwargs: value), \
                patch.object(compiler, 'state_directory', return_value=Path('/unit/state')), \
                patch.object(compiler, 'Ledger', return_value=closed_ledger), \
                patch.object(compiler, '_helper_manifest', source_reader):
            for entry, extra, error in cases:
                with self.subTest(error), self.assertRaisesRegex(ValueError, error):
                    self.compile(entry, **extra)
            source_reader.assert_not_called()
            for name in splitting.ENTRIES:
                with self.subTest(valid=name), self.assertRaisesRegex(RuntimeError, '^reached-source-reader$'):
                    self.compile(name)
            self.assertEqual(source_reader.call_count, 2)

    def test_composed_plans_reject_installed_history_permissions_and_settings(self):
        source_reader = Mock(side_effect=RuntimeError('reached-source-reader'))
        with patch.object(Path, 'resolve', lambda value, *args, **kwargs: value), \
                patch.object(compiler, 'state_directory', return_value=Path('/unit/state')), \
                patch.object(compiler, 'Ledger', return_value=Mock(spec=['close'])), \
                patch.object(compiler, '_helper_manifest', source_reader):
            for extra, message in (({'permissions': {'rewrite_commits': True}}, 'dk-commit-split'),
                                   ({'settings': {'splitting': {}}}, 'settings.splitting')):
                with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, message):
                    self.compile(None, **extra)
            source_reader.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, '^reached-source-reader$'):
                self.compile(None)
            source_reader.assert_called_once()


class ReportRules(RuleCase):
    def test_unsupported_series_and_remote_operations_are_rejected(self):
        supplied = assignment('dk-commit-split')
        ctx = supplied['splitting']
        bob = ctx['context']['commits'][0]['sha']
        rewritten = reorganize(ctx)
        rewritten['series'][0]['units'].append({'commit': bob, 'paths': ['lib/helper.py']})
        dropped = reorganize(ctx)
        dropped['series'][1]['units'].pop()
        operation = {'kind': 'rewrite', 'payload': {'new_head': 'c' * 40}}
        cases = [(rewritten, {}, 'never rewritten'), (dropped, {}, 'exactly once'),
                 (reorganize(ctx), {'operations': [operation]}, 'no operations')]
        for output, extra, error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(splitting_policy.Blocked, error):
                splitting.check(None, {}, {'deliverables': {'split': output}, **extra}, supplied)
        self.assertEqual(splitting.check(None, {}, {'deliverables': {'split': reorganize(ctx)}}, supplied)['outcome'],
                         'reorganize')

    def test_foreign_unlinked_and_core_removing_splits_are_rejected(self):
        supplied = assignment('dk-pr-split')
        ctx = supplied['splitting']
        foreign = split(ctx)
        foreign['assessments'] = scoped(ctx, path='lib/helper.py')
        foreign['splits'][0]['paths'] = ['lib/helper.py']
        unlinked = split(ctx)
        unlinked['splits'][0]['body'] = 'Moved out.\n'
        everything = split(ctx)
        everything['assessments'] = [{'path': name, 'scope': 'unrelated', 'reason': 'x'}
                                     for name in ctx['context']['changes']]
        everything['splits'][0]['paths'] = ['notes file.md', 'src/feature.py']
        cases = [(foreign, "another author's work"), (unlinked, 'links back'), (everything, 'core work')]
        for output, error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(splitting_policy.Blocked, error):
                splitting.check(None, {}, {'deliverables': {'split': output}}, supplied)
        self.assertEqual(splitting.check(None, {}, {'deliverables': {'split': split(ctx)}}, supplied)['outcome'], 'split')

    def test_invalid_branches_are_rejected_before_git(self):
        supplied = assignment('dk-pr-split')
        ctx = supplied['splitting']
        for branch in ('split//notes', 'split/.notes', 'split.lock/notes'):
            output = split(ctx)
            output['splits'][0]['branch'] = branch
            with self.subTest(branch=branch), self.assertRaisesRegex(splitting_policy.Blocked, 'a new distinct branch name'):
                splitting.check(None, {}, {'deliverables': {'split': output}}, supplied)
        self.assertEqual(splitting.check(None, {}, {'deliverables': {'split': split(ctx)}}, supplied)['outcome'], 'split')


class EntryRules(RuleCase):
    def test_unsupported_inputs_reject_before_the_engine(self):
        cases = (
            ('dk-commit-split', {'authorizations': ('create_pr',)}, 'request.authorizations'),
            ('dk-commit-split', {'invocation': {'prompts': []}}, 'invocation'),
            ('dk-commit-split', {'options': {'policy': {'skill': 'fixture:policy'}}}, 'options.policy'),
            ('dk-pr-split', {'rewrite': {'request_id': 'x'}}, 'rewrite'),
            ('dk-pr-split', {'owners': ['nobody']}, 'owners[0]'),
            ('dk-pr-split', {'validation_commands': [['codex', 'exec']]}, 'validation_commands[0]'),
            ('dk-pr-split', {'options': {'split_related': 'sometimes'}}, 'options.split_related'),
        )
        shared_ingress = Mock(side_effect=AssertionError('invalid entry reached shared preflight'))
        with patch.object(library.dk_pr_fix, 'preflight', shared_ingress):
            for name, extra, path in cases:
                with self.subTest(path):
                    extra = dict(extra)
                    actions = extra.pop('authorizations', ())
                    request = {'pr': PR_URL, 'instructions': 'Organize.'}
                    if actions:
                        request['authorizations'] = {action: grant(action) for action in actions}
                    result = library.installed(name, request=request, configuration=None, deployment={},
                                               repository=Path('/unit/repository'), transport=None, **extra)
                    self.assertEqual((result['preflight'], result['error']['path']), ('rejected', path))
        shared_ingress.assert_not_called()


class GitFailureRules(RuleCase):
    def test_a_git_timeout_or_missing_git_is_blocked(self):
        for error in (subprocess.TimeoutExpired(['git'], 60), FileNotFoundError('git')):
            with self.subTest(type(error).__name__), patch.object(splitting.subprocess, 'run', side_effect=error):
                with self.assertRaises(splitting_policy.Blocked) as caught:
                    splitting_policy.git('.', 'status')
                self.assertEqual(caught.exception.path, 'git')


class SettingsRules(RuleCase):
    def test_options_and_local_execution_settings_keep_defaults_and_copy_input(self):
        for name, entry in splitting.ENTRIES.items():
            values, extra = splitting.settings({}, name)
            self.assertEqual(values, entry['options'])
            self.assertEqual(extra, {'rewrite': None, 'owners': [], 'validation_commands': []})
        supplied = plan(max_passes=1, rewrite=LOCAL, owners=['other@example.invalid'], validation_commands=[PASS])
        values, extra = splitting.settings(supplied, 'dk-commit-split')
        self.assertEqual(values['max_passes'], 1)
        self.assertEqual(extra['rewrite'], LOCAL)
        self.assertEqual(extra['validation_commands'], [PASS])
        extra['owners'].append('changed@example.invalid')
        extra['validation_commands'][0].append('changed')
        self.assertEqual(supplied['settings']['splitting']['dk-commit-split']['owners'], ['other@example.invalid'])
        self.assertEqual(supplied['settings']['splitting']['dk-commit-split']['validation_commands'], [PASS])
        for mode in splitting.MODES:
            values, _ = splitting.settings(plan('dk-pr-split', split_related=mode), 'dk-pr-split')
            self.assertEqual(values['split_related'], mode)
        self.assertIsNone(splitting._policy({}))
        self.assertEqual(splitting._policy({'prompts': [{'slot': 'cleanup', 'text': 'Short subjects.'},
                                                        {'slot': 'task', 'text': 'Ignored.'},
                                                        {'slot': 'commit', 'text': 'Keep trailers.'}]}),
                         'Short subjects.\n\nKeep trailers.')

    def test_malformed_options_grants_owners_and_commands_fail_in_their_setting(self):
        cases = (
            ('dk-commit-split', 'max_passes', (True, 0, 6, 1.0)),
            ('dk-pr-split', 'added_lines_threshold', (False, 0, 10000001)),
            ('dk-pr-split', 'split_related', ('sometimes', None)),
            ('dk-commit-split', 'rewrite', ({}, {'request_id': 'r'}, {**LOCAL, 'source': ''})),
            ('dk-pr-split', 'owners', ('me@example.invalid', ['nobody'], [' leading@example.invalid'], [0])),
            ('dk-commit-split', 'validation_commands', ('pytest', [[]], [['']], [['a\x00b']])),
            ('dk-commit-split', 'policy', (None,)),
        )
        for name, key, values in cases:
            for value in values:
                with self.subTest(name=name, key=key, value=value), self.assertRaises(splitting_policy.Blocked) as caught:
                    splitting.settings(plan(name, **{key: value}), name)
                expected = 'settings.splitting.' + name + ('' if key == 'policy' else '.' + key)
                self.assertEqual(caught.exception.path, expected)
        for settings in ([], {'foreign-entry': {}}):
            with self.subTest(settings=settings), self.assertRaises(splitting_policy.Blocked) as caught:
                splitting.settings({'settings': {'splitting': settings}}, 'dk-pr-split')
            self.assertEqual(caught.exception.path, 'settings.splitting')

    def test_occurrence_is_installed_only_and_has_one_exact_adapter(self):
        installed = plan()
        self.assertEqual(splitting.occurrence(installed), installed['tasks'][0])
        self.assertIsNone(splitting.occurrence({'tasks': [{'skill': 'inspect-commits'}]}))
        self.assertIsNone(splitting.occurrence({'tasks': [{'skill': 'assess-scope', 'splitting': 'dk-commit-split'}]}))
        with self.assertRaisesRegex(splitting_policy.Blocked, 'exactly once'):
            splitting.occurrence({'tasks': installed['tasks'] * 2})
        self.assertEqual(splitting.build(None, None, None, {'tasks': []}, {}),
                         {'operation': None, 'items': [], 'status': 'not_splitting'})


class ReportEnvelopeRules(RuleCase):
    def test_only_the_current_read_only_split_deliverable_is_accepted(self):
        for name, output in (('dk-commit-split', unchanged), ('dk-pr-split', split)):
            supplied = assignment(name)
            report = {'deliverables': {'split': output(supplied['splitting'])}, 'operations': [], 'changes': []}
            self.assertEqual(splitting.check(None, {}, report, supplied)['outcome'],
                             'no_change' if name == 'dk-commit-split' else 'split')
            cases = (
                ({**report, 'operations': [{'kind': 'push'}]}, supplied, 'operations'),
                ({**report, 'changes': [{'path': 'code.py'}]}, supplied, 'changes'),
                ({**report, 'deliverables': {}}, supplied, 'deliverables'),
                ({**report, 'deliverables': {**report['deliverables'], 'other': {}}}, supplied, 'deliverables'),
                (report, {}, 'assignment'),
                (report, {'splitting': {'kind': 'wrong'}}, 'assignment'),
            )
            for body, given, path in cases:
                with self.subTest(name=name, path=path), self.assertRaises(splitting_policy.Blocked) as caught:
                    splitting.check(None, {}, body, given)
                self.assertEqual(caught.exception.path, path)
            for value in (None, [], {'outcome': 'split'}):
                with self.subTest(name=name, result=value), self.assertRaises(splitting_policy.Blocked):
                    splitting.check(None, {}, {'deliverables': {'split': value}}, supplied)


class InstalledProjectionRules(RuleCase):
    def test_direct_entries_project_only_bound_options_and_admitted_permissions(self):
        cases = (
            ('dk-commit-split', ('push',), {'options': {'max_passes': 2}, 'rewrite': LOCAL,
                                         'validation_commands': [PASS]},
             {'max_passes': 2, 'rewrite': LOCAL, 'validation_commands': [PASS]}, {'rewrite_commits': True}),
            ('dk-pr-split', ('create_pr',), {'owners': ['me@example.invalid']},
             {'owners': ['me@example.invalid']}, {'create_draft_prs': True, 'push_commits': False}),
            ('dk-pr-split', (), {}, None, {'create_draft_prs': False, 'push_commits': False}),
        )
        for name, actions, extra, settings, permissions in cases:
            boundary = {'preflight': 'admitted', 'inputs': {'settings': {'existing': {'keep': True}}},
                        'snapshot': {'permissions': {action: {'effective': action in actions}
                                                    for action in ('create_pr', 'push')}}}
            request = {'pr': PR_URL, 'instructions': 'Organize.',
                       'authorizations': {action: grant(action) for action in actions}}
            with self.subTest(name=name, actions=actions), \
                    patch.object(library.dk_pr_fix, 'preflight', return_value=boundary) as ingress:
                result = library.installed(name, request=request, configuration=None, deployment={},
                                           repository=Path('/unit/repository'), transport=None,
                                           invocation={'permissions': {action: True for action in actions}}, **extra)
            self.assertEqual(result['inputs']['permissions'], permissions)
            self.assertEqual(result['inputs']['settings'].get('splitting'), None if settings is None else {name: settings})
            self.assertEqual(result['inputs']['settings']['existing'], {'keep': True})
            self.assertEqual(ingress.call_args.kwargs['defaults'], library.preset(name))
            self.assertEqual(ingress.call_args.kwargs['entry'], library.ENTRY_WORKFLOWS[name])
            self.assertEqual(result['entry']['publication'], {action: action in actions
                                                            for action in library.ENTRIES[name]['actions']})


class PublicationRules(RuleCase):
    def test_permissions_and_grants_are_both_required_for_only_the_entry_actions(self):
        for name in splitting.ENTRIES:
            record = splitting.ENTRIES[name]
            authorized = {action: grant(action) for action in record['actions']}
            permissions = {value: True for value in record['permissions'].values()}
            self.assertEqual(splitting._permitted({'options': {'permissions': permissions},
                                                  'authorizations': authorized}, name), [])
            self.assertEqual(set(splitting._permitted({}, name)), set(permissions) | set(authorized))
            self.assertEqual(set(splitting._permitted({'options': {'permissions': permissions}}, name)), set(authorized))
            self.assertEqual(set(splitting._permitted({'authorizations': authorized}, name)), set(permissions))
        self.assertEqual(splitting._permitted({'options': {'permissions': {'rewrite_commits': 1}},
                                              'authorizations': {'push': grant('push')}}, 'dk-commit-split'),
                         ['rewrite_commits'])

    def test_passes_that_revisit_an_earlier_head_lease_the_first_revision(self):
        operations = [{'id': 'op' + str(n), 'seq': n + 1,
                       'value': {'entry': 'dk-commit-split', 'original': old, 'final': new,
                                 'report': {'target': 'base'}}}
                      for n, (old, new) in enumerate((('x', 'y'), ('y', 'z'), ('z', 'y')))]
        # Keep the production Store's sequence filter and JSON decoding; only
        # its database row reader is replaced.
        store = object.__new__(splitting.Store)
        store.db = Mock(spec=['execute'])
        store.db.execute.return_value = [{**row, 'value': json.dumps(row['value'])} for row in reversed(operations)]
        [proposal] = splitting_policy.proposals({'logical_run': 'unit-split'}, store, operations[-1])
        self.assertEqual((proposal['kind'], proposal['head'], proposal['lease']), ('rewrite', 'y', 'x'))
        self.assertEqual(store.db.execute.call_count, 3)
        self.assertEqual(proposal['sources'], ['splitting:op2'])

    def test_split_proposals_push_and_create_before_removing_source_work(self):
        supplied = assignment('dk-pr-split')
        output = split(supplied['splitting'])
        operation = {'id': 'operation-1', 'value': {'entry': 'dk-pr-split', 'original': 'a' * 40,
                      'final': 'b' * 40, 'report': {'target': 'c' * 40, 'head_repository': 'owner/repo',
                       'base_ref': 'main', 'splits': [{**output['splits'][0], 'commit': 'd' * 40}]}}}
        proposals = splitting_policy.proposals({'logical_run': 'unit-split'}, None, operation)
        self.assertEqual([item['kind'] for item in proposals], ['split_push', 'split_pr', 'push'])
        self.assertEqual(proposals[1]['payload']['push_operation'], proposals[0]['id'])
        self.assertEqual(proposals[1]['payload']['head'], 'owner:split/notes')
        self.assertTrue(proposals[1]['payload']['draft'])
        self.assertEqual(proposals[2]['payload'], {'new_head': 'b' * 40})
        self.assertEqual({tuple(item['sources']) for item in proposals}, {('splitting:operation-1',)})


class ValidationRequestRules(RuleCase):
    def test_validation_rejects_foreign_operations_and_commits_and_reuses_retained_results(self):
        operation = {'id': 'op-1', 'entry': 'dk-commit-split', 'state': 'built',
                     'value': {'validate': ['new-commit']}}
        class Store:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get(self, ident):
                return operation if ident == 'op-1' else None

            def validation(self, ident, commit):
                return {'state': 'passed', 'result': {'commands': []}}

        with patch.object(splitting, 'Store', return_value=Store()):
            for inputs, error in (({'operation': 'missing', 'commit': 'new-commit'}, 'built splitting operation'),
                                  ({'operation': 'op-1', 'commit': 'original'}, 'new intermediate commits')):
                with self.subTest(inputs=inputs), self.assertRaisesRegex(ValueError, error):
                    splitting.validate(None, None, None, plan(), inputs)
            self.assertEqual(splitting.validate(None, None, None, plan(), {'operation': 'op-1', 'commit': 'new-commit'}),
                             {'commit': 'new-commit', 'state': 'passed', 'result': {'commands': []}})
            operation['entry'] = 'dk-pr-split'
            with self.assertRaisesRegex(ValueError, 'built splitting operation'):
                splitting.validate(None, None, None, plan(), {'operation': 'op-1', 'commit': 'new-commit'})

    def test_command_runner_strips_private_environment_and_bounds_output(self):
        process = Mock(returncode=0)
        process.communicate.return_value = (b'prefix' + b'x' * splitting.VALIDATION_OUTPUT, b'error')
        with patch.object(splitting.subprocess, 'Popen', return_value=process) as port, \
                patch.dict(splitting.os.environ, {'GH_TOKEN': 'private', 'UNIT_SPLITTING_KEEP': 'public'}):
            result = splitting._run(['python3', '-V'], '/unit/tree')
        self.assertEqual(result, {'argv': ['python3', '-V'], 'exit': 0,
                                  'output': ('x' * splitting.VALIDATION_OUTPUT + 'error')[-splitting.VALIDATION_OUTPUT:]})
        self.assertNotIn('GH_TOKEN', port.call_args.kwargs['env'])
        self.assertEqual(port.call_args.kwargs['env']['UNIT_SPLITTING_KEEP'], 'public')
        self.assertTrue(port.call_args.kwargs['start_new_session'])
        process.communicate.assert_called_once_with(timeout=splitting.VALIDATION_TIMEOUT)
        with patch.object(splitting.subprocess, 'Popen', side_effect=FileNotFoundError('python')):
            self.assertEqual(splitting._run(['python3'], '/unit/tree')['output'], 'could not start: FileNotFoundError')

    def test_command_timeout_kills_the_group_and_closes_unreleased_output_pipes(self):
        process = Mock(pid=123)
        process.communicate.side_effect = subprocess.TimeoutExpired(['command'], 1)
        with patch.object(splitting.subprocess, 'Popen', return_value=process), \
                patch.object(splitting.os, 'killpg') as kill:
            result = splitting._run(['command'], '/unit/tree')
        kill.assert_called_once_with(123, splitting.signal.SIGKILL)
        self.assertEqual(process.communicate.call_count, 2)
        process.stdout.close.assert_called_once_with()
        process.stderr.close.assert_called_once_with()
        process.wait.assert_called_once_with()
        self.assertEqual(result['exit'], None)
        self.assertIn('timed out', result['output'])


class BuildPolicyRules(RuleCase):
    def test_unchanged_kept_and_ungranted_results_build_nothing(self):
        from prfix import app
        class Store:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def latest(self, name, states):
                return None

            def by_claim(self, claim):
                return None

            def applied(self, name):
                return 0

        current = {'id': 'claim-1', 'agent': 'agent-1', 'assignment': 'assignment-1', 'report': 'report-1'}
        for name, output, extra, status in (
            ('dk-commit-split', unchanged, {}, 'no_op'),
            ('dk-commit-split', reorganize, {}, 'assessed'),
            ('dk-pr-split', lambda ctx: {'outcome': 'keep', 'assessments': scoped(ctx, path=None),
                                        'splits': [], 'source_message': None, 'summary': 'One change.', 'questions': []},
             {'rewrite': LOCAL}, 'kept'),
        ):
            supplied = assignment(name)
            artifacts = {'assignment-1': supplied, 'report-1': {'report': {
                         'deliverables': {'split': output(supplied['splitting'])}}}}
            with self.subTest(name=name, outcome=status), \
                    patch.object(splitting, 'Store', return_value=Store()), \
                    patch.object(app, '_snapshot', return_value={'local_head': 'c' * 40}), \
                    patch.object(app, '_current', return_value=current), \
                    patch.object(splitting, 'read_artifact', side_effect=lambda root, ref: copy.deepcopy(artifacts[ref])):
                self.assertEqual(splitting.build(None, None, None, plan(name, **extra), {}),
                                 {'operation': None, 'items': [], 'status': status})

    def test_without_push_authority_the_applied_series_is_not_listed(self):
        from prfix import app
        operation = {'id': 'op-1', 'seq': 1, 'value': {'entry': 'dk-commit-split',
                     'original': 'a' * 40, 'final': 'b' * 40, 'report': {'target': 'c' * 40}}}
        class Store:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def latest(self, name, states):
                return operation

            def applied(self, name):
                return 1

            def ending_at(self, final, *, before):
                return None

        for enabled, authorized, blockers in ((False, False, ('rewrite_commits', 'push')),
                                               (True, False, ('push',)),
                                               (False, True, ('rewrite_commits',)),
                                               (True, True, ())):
            run = plan()
            run['options'] = {'permissions': {'rewrite_commits': enabled}}
            run['authorizations'] = {'push': grant('push')} if authorized else {}
            with self.subTest(enabled=enabled, authorized=authorized), \
                    patch.object(splitting, 'Store', return_value=Store()), \
                    patch.object(app, '_current', return_value={'id': 'claim-1'}):
                listing = splitting.listing(None, None, None, run, {'local_head': 'b' * 40})
            if blockers:
                self.assertEqual(listing['items'], [])
                self.assertTrue(listing['unpublished'])
                for missing in blockers:
                    self.assertIn(missing, listing['blockers'][0])
            else:
                self.assertEqual([item['kind'] for item in listing['items']], ['rewrite'])
                self.assertEqual(listing['items'][0]['lease'], 'a' * 40)
