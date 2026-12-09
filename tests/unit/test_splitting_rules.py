"""Splitting rules over literal histories, plans and publication ports; no checkout or workflow engine."""
import copy
import subprocess
import unittest
from unittest import mock

from cf_workflows import admission, splitting

PR = 'https://github.com/o/r/pull/7'
ADA = ('Ada Lovelace', 'ada@example.invalid')
BOB = ('Bob Builder', 'bob@example.invalid')
GRANTS = {action: {'request_id': 'user-1', 'instruction': f'Allow {action}.', 'source': 'chat:1'}
          for action in ('push', 'create_pr', 'edit_pr')}
LOCAL = {'request_id': 'user-2', 'instruction': 'Organize locally.', 'source': 'chat:2'}


def history():
    return [
        {'sha': 'a' * 40, 'author': {'name': BOB[0], 'email': BOB[1]},
         'paths': {'lib/helper.py': None}, 'trailers': ['Signed-off-by: Bob Builder <bob@example.invalid>']},
        {'sha': 'b' * 40, 'author': {'name': ADA[0], 'email': ADA[1]},
         'paths': {'src/feature.py': None, 'docs/notes.md': None}, 'trailers': []},
        {'sha': 'c' * 40, 'author': {'name': ADA[0], 'email': ADA[1]},
         'paths': {'src/feature.py': None}, 'trailers': []},
    ]


def evidence():
    return {'records': history(), 'owners': [ADA[1]], 'changes': {
        path: [None, ['100644', 'd' * 40]] for path in ('lib/helper.py', 'src/feature.py', 'docs/notes.md')},
        'pr': {'url': PR, 'head_ref': 'feature', 'base_ref': 'main'}}


def admitted(name='dk-pr-split', enabled=()):
    return {'preflight': 'admitted', 'snapshot': {
        'prompts': [], 'plan': {'tasks': [{'adapter': splitting.ENTRIES[name]['adapter'], 'id': 'task-1'}]},
        'request': {'logical_run': 'run-1', 'original_instructions': 'Organize.',
                    'authorizations': copy.deepcopy(GRANTS),
                    'pr': {'url': PR, 'repository': 'github.com/o/r', 'number': 7}},
        'permissions': {action: {'effective': action in enabled} for action in GRANTS}}}


def governing(name='dk-pr-split', options=None):
    return splitting.effective(name, admitted(name), options)


def prepared():
    return {'status': 'prepared', 'operation': 'operation-1', 'reviewed': {'head': 'a' * 40},
            'target': 'b' * 40, 'head_repository': 'o/r', 'base_ref': 'main',
            'source': {'head': 'c' * 40}, 'final': {'head': 'c' * 40},
            'splits': [{'id': 'notes', 'commit': 'd' * 40, 'branch': 'split/notes',
                        'paths': ['docs/notes.md'], 'reason': 'Unrelated typo.',
                        'title': 'Fix notes', 'body': 'Split from ' + PR}]}


def scope(task, outcome='split', **split):
    paths = task['context']['changes']
    scopes = {path: 'unrelated' if path == 'docs/notes.md' else 'core' for path in paths}
    body = {'outcome': outcome, 'assessments': [{'path': path, 'scope': scopes[path], 'reason': 'r'} for path in paths],
            'splits': [], 'source_message': None, 'summary': 'Assessed.', 'questions': []}
    if outcome == 'split':
        body['splits'] = [{'id': 'notes', 'kind': 'unrelated', 'paths': ['docs/notes.md'], 'branch': 'split/notes',
                           'title': 'Fix a typo in the notes', 'body': 'Split from ' + PR + ' to keep it focused.',
                           'message': 'Fix a typo in the notes', 'reason': 'Unrelated to the feature.', **split}]
        body['source_message'] = 'Move the notes fix to its own pull request'
    return body

class EntryRules(unittest.TestCase):
    def test_presets_options_and_authority_cannot_expand(self):
        cases = [
            ('dk-commit-split', {'authorizations': {'create_pr': GRANTS['create_pr']}}, None, None,
             'request.authorizations'),
            ('dk-pr-split', {'authorizations': {'edit_pr': GRANTS['edit_pr']}}, None, None, 'request.authorizations'),
            ('dk-pr-split', {'pr': None, 'repository': 'github.com/o/r'}, None, None, 'request.pr'),
            ('dk-commit-split', {}, {'options': {'tasks': ['describe-pr']}}, None, 'invocation'),
            ('dk-commit-split', {}, {'permissions': {'push': True}}, None, 'invocation'),
            ('dk-commit-split', {}, None, {'policy': {'skill': 'my:policy'}}, 'options.policy'),
            ('dk-commit-split', {}, None, {'max_passes': 6}, 'options.max_passes'),
            ('dk-pr-split', {}, None, {'evacuate_unrelated': 'sometimes'}, 'options.evacuate_unrelated'),
            ('dk-pr-split', {}, None, {'added_lines_threshold': 0}, 'options.added_lines_threshold'),
            ('dk-pr-split', {}, None, {'max_passes': 2}, 'options.max_passes'),
        ]
        for name, request, invocation, options, path in cases:
            with self.subTest(name=name, path=path):
                body = {'pr': PR, 'instructions': 'x', **request}
                if body.get('pr') is None:
                    body.pop('pr')
                rejected = splitting.preflight(name, request=body, configuration={},
                                               deployment={}, repository='unused',
                                               transport=None, invocation=invocation, options=options)
                self.assertEqual((rejected['preflight'], rejected['error']['path']), ('rejected', path))


class CommitRules(unittest.TestCase):
    def test_ownership_coverage_order_and_authorship_bound_a_series(self):
        evidence_value = evidence()
        governing_value = governing('dk-commit-split')
        records = evidence_value['records']
        foreign, mixed, fixup = (item['sha'] for item in records)
        base = {'outcome': 'reorganize', 'assessments': [{'commit': sha, 'reason': 'r'} for sha in
                                                          (foreign, mixed, fixup)], 'summary': 's', 'questions': []}
        good = [{'message': 'Fix a typo in the notes', 'units': [{'commit': mixed, 'paths': ['docs/notes.md']}],
                 'reason': 'r'},
                {'message': 'Add the feature', 'units': [{'commit': mixed, 'paths': ['src/feature.py']},
                                                         {'commit': fixup, 'paths': ['src/feature.py']}],
                 'reason': 'r'}]
        splitting.check_commits({**base, 'series': good}, evidence_value, records, governing_value)
        cases = {
            'series[0].units[0].commit': [{'message': 'Rewrite helper', 'units': [
                {'commit': foreign, 'paths': ['lib/helper.py']}], 'reason': 'r'}] + good,
            'series': good[1:],  # The typo fix would be dropped.
            'series[1].units[2].paths': good[:1] + [{**good[1], 'units': good[1]['units'] + [
                {'commit': fixup, 'paths': ['src/feature.py']}]}],
            'series[0].message': [{**good[0], 'message': 'Fix typo\n\nCo-authored-by: Claude <noreply@anthropic.com>'}]
            + good[1:],
        }
        for path, series in cases.items():
            with self.subTest(path), self.assertRaises(admission.AdmissionError) as raised:
                splitting.check_commits({**base, 'series': series}, evidence_value, records, governing_value)
            self.assertEqual(raised.exception.path, path)
        reordered = [{'message': 'Fixup first', 'units': [{'commit': fixup, 'paths': ['src/feature.py']}],
                      'reason': 'r'},
                     {'message': 'Then the rest', 'units': [{'commit': mixed, 'paths': ['src/feature.py',
                                                                                      'docs/notes.md']}],
                      'reason': 'r'}]
        with self.assertRaisesRegex(admission.AdmissionError, 'original order'):
            splitting.check_commits({**base, 'series': reordered}, evidence_value, records, governing_value)
        with self.assertRaisesRegex(admission.AdmissionError, 'every commit is assessed'):
            splitting.check_commits({**base, 'assessments': base['assessments'][1:], 'series': good}, evidence_value,
                                    records, governing_value)
        # With Bob's commit owned too, folding his and Ada's work would merge two authors into one commit.
        owned = {**evidence_value, 'owners': [ADA[1], BOB[1]]}
        mixed_authors = [{'message': 'Everything\n\nSigned-off-by: Bob Builder <bob@example.invalid>', 'units': [
            {'commit': foreign, 'paths': ['lib/helper.py']}, {'commit': mixed, 'paths': ['src/feature.py',
                                                                                   'docs/notes.md']},
            {'commit': fixup, 'paths': ['src/feature.py']}], 'reason': 'r'}]
        with self.assertRaisesRegex(admission.AdmissionError, 'one author'):
            splitting.check_commits({**base, 'series': mixed_authors}, owned, owned['records'], governing_value)


class ScopeRules(unittest.TestCase):
    def test_policies_core_work_and_other_authors_bound_the_split(self):
        evidence_value = evidence()
        governing_value = governing()
        task = {'context': {'changes': sorted(evidence_value['changes'])}}
        splitting.check_split(scope(task), evidence_value, governing_value)
        bodies = {
            'splits[0].paths': lambda body: body['splits'][0].update(paths=['lib/helper.py']) or body['assessments'][
                [item['path'] for item in body['assessments']].index('lib/helper.py')].update(scope='unrelated'),
            'splits[0].body': lambda body: body['splits'][0].update(body='No link back.'),
            'splits[0].branch': lambda body: body['splits'][0].update(branch='feature'),
            # Nothing core would stay: no size-only excuse discards the PR's required work.
            'splits': lambda body: [item.update(scope='related' if item['path'] == 'lib/helper.py' else 'unrelated')
                                    for item in body['assessments']] and
            body['splits'][0].update(paths=['docs/notes.md', 'src/feature.py']),
        }
        for path, change in bodies.items():
            body = scope(task)
            change(body)
            with self.subTest(path), self.assertRaises(admission.AdmissionError) as raised:
                splitting.check_split(body, evidence_value, governing_value)
            self.assertEqual(raised.exception.path, path)
        for branch in ('a//b', 'a/.b', 'x.lock/y', 'a/b.'):
            body = scope(task, branch=branch)
            with self.subTest(branch), self.assertRaises(admission.AdmissionError) as raised:
                splitting.check_split(body, evidence_value, governing_value)
            self.assertEqual(raised.exception.path, 'splits[0].branch')
        submodule = copy.deepcopy(evidence_value)
        submodule['changes']['docs/notes.md'][1] = ['160000', 'd' * 40]
        with self.assertRaisesRegex(admission.AdmissionError, 'submodule') as raised:
            splitting.check_split(scope(task), submodule, governing_value)
        self.assertEqual(raised.exception.path, 'splits[0].paths')
        disabled = governing(options={'evacuate_unrelated': 'disabled'})
        with self.assertRaisesRegex(admission.AdmissionError, 'disabled'):
            splitting.check_split(scope(task), evidence_value, disabled)


class GitPortRules(unittest.TestCase):
    def test_a_git_timeout_or_missing_git_is_blocked(self):
        for error in (subprocess.TimeoutExpired(['git'], 60), FileNotFoundError('git')):
            with self.subTest(type(error).__name__), mock.patch.object(splitting.subprocess, 'run', side_effect=error):
                with self.assertRaises(splitting.Blocked) as caught:
                    splitting.git('.', 'status')
                self.assertEqual(caught.exception.path, 'git')


class OptionsAndContextRules(unittest.TestCase):
    def test_defaults_overrides_and_presets_are_isolated_values(self):
        for name, entry in splitting.ENTRIES.items():
            with self.subTest(name=name):
                checked = splitting.check_options(name, None)
                self.assertEqual({key: value['value'] for key, value in checked.items()}, entry['options'])
                self.assertTrue(all(value['source'] == 'default' for value in checked.values()))
                self.assertEqual(splitting.preset(name), {'tasks': [entry['adapter'], {'stage': 'publication'}],
                                                        'reviewers': [], 'finalizers': []})
        options = {'policy': {'prompt': 'Keep a short subject.'}, 'max_passes': 1}
        checked = splitting.check_options('dk-commit-split', options)
        checked['policy']['value']['prompt'] = 'changed'
        self.assertEqual(options['policy']['prompt'], 'Keep a short subject.')
        self.assertEqual(checked['max_passes'], {'value': 1, 'source': 'invocation'})
        for mode in splitting.MODES:
            self.assertEqual(governing(options={'split_related': mode})['options']['split_related'], mode)

    def test_numeric_bounds_types_policy_shape_and_unknown_options_are_rejected(self):
        for name, key, values in (
            ('dk-commit-split', 'max_passes', (False, 0, 6, 1.0, '2')),
            ('dk-pr-split', 'added_lines_threshold', (True, 0, 10000001, 1.5)),
            ('dk-commit-split', 'policy', ('policy', {}, {'prompt': ''}, {'prompt': 'x', 'extra': True})),
            ('dk-pr-split', 'unknown', (1,)),
        ):
            for value in values:
                with self.subTest(name=name, key=key, value=value), self.assertRaises(admission.AdmissionError):
                    splitting.check_options(name, {key: value})
        for name, options in (('dk-commit-split', {'max_passes': 5}),
                              ('dk-pr-split', {'added_lines_threshold': 10000000})):
            self.assertEqual(set(splitting.check_options(name, options)), set(splitting.ENTRIES[name]['options']))

    def test_governing_prompts_filter_targets_and_bind_policy_and_replacement(self):
        run = admitted('dk-commit-split')
        run['snapshot']['prompts'] = [
            {'id': 'replace', 'slot': 'behavior_replacement', 'target': 'inspect-commits',
             'applicable': True, 'text': 'Keep logical boundaries.'},
            {'id': 'policy', 'slot': 'cleanup', 'target': None, 'applicable': True, 'text': 'Use imperative subjects.'},
            {'id': 'commit', 'slot': 'commit', 'target': 'inspect-commits', 'applicable': True, 'text': 'Keep trailers.'},
            {'id': 'other', 'slot': 'commit', 'target': 'assess-scope', 'applicable': True, 'text': 'Ignored.'},
            {'id': 'off', 'slot': 'commit', 'target': None, 'applicable': False, 'text': 'Ignored.'},
        ]
        value = splitting.effective('dk-commit-split', run)
        self.assertEqual((value['role_prompt'], value['role_source']), ('Keep logical boundaries.', 'prompt:replace'))
        self.assertEqual(value['policy'], 'Use imperative subjects.\n\nKeep trailers.')
        self.assertEqual([item['id'] for item in value['additions']], ['policy', 'commit'])
        run['snapshot']['prompts'].append({**run['snapshot']['prompts'][0], 'id': 'replace-2'})
        with self.assertRaisesRegex(admission.AdmissionError, 'at most one'):
            splitting.effective('dk-commit-split', run)
        with self.assertRaisesRegex(admission.AdmissionError, 'composed plan'):
            splitting.effective('dk-commit-split', admitted('dk-commit-split'), {'policy': {'prompt': 'x'}})
        run = admitted('dk-commit-split')
        run['entry'] = {'skill': splitting.ENTRIES['dk-commit-split']['skill'],
                        'options': splitting.check_options('dk-commit-split', {'max_passes': 1})}
        self.assertEqual(splitting.effective('dk-commit-split', run)['options']['max_passes'], 1)
        with self.assertRaisesRegex(admission.AdmissionError, 'already bound'):
            splitting.effective('dk-commit-split', run, {'max_passes': 2})

    def test_exactly_one_occurrence_and_an_admitted_run_are_required(self):
        run = admitted('dk-commit-split')
        task, context = splitting._prepare('dk-commit-split', run, None)
        self.assertEqual(task['id'], 'task-1')
        self.assertEqual(context['options']['max_passes'], 5)
        for tasks in ([], run['snapshot']['plan']['tasks'] * 2, [{'adapter': 'assess-scope'}]):
            run['snapshot']['plan']['tasks'] = tasks
            with self.subTest(tasks=tasks), self.assertRaises(admission.AdmissionError) as caught:
                splitting.occurrence('dk-commit-split', run)
            self.assertEqual(caught.exception.path, 'plan.tasks')
        with self.assertRaises(admission.AdmissionError) as caught:
            splitting._prepare('dk-commit-split', {'preflight': 'rejected'}, None)
        self.assertEqual(caught.exception.path, 'admission')

    def test_local_authorization_is_an_explicit_complete_record(self):
        self.assertIsNone(splitting._local(None, 'rewrite'))
        self.assertEqual(splitting._local(LOCAL, 'rewrite'), LOCAL)
        for value in (True, {}, {'request_id': 'r', 'instruction': 'x'}, {**LOCAL, 'instruction': ''}):
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError):
                splitting._local(value, 'rewrite')


class ResultRules(unittest.TestCase):
    def test_unchanged_series_still_requires_each_commit_exactly_once(self):
        records = history()
        output = {'outcome': 'no_change', 'assessments': [{'commit': item['sha'], 'reason': 'Keep boundary.'}
                  for item in records], 'series': [], 'summary': 'Boundaries hold.', 'questions': []}
        self.assertEqual(splitting.check_commits(output, evidence(), records, governing('dk-commit-split')), output)
        for key, value in (('assessments', output['assessments'][:-1]),
                           ('assessments', output['assessments'] + output['assessments'][:1]),
                           ('series', [{}]), ('questions', ['']), ('outcome', 'unknown'), ('summary', '')):
            with self.subTest(key=key, value=value), self.assertRaises(admission.AdmissionError):
                splitting.check_commits({**output, key: value}, evidence(), records, governing('dk-commit-split'))
        with self.assertRaises(admission.AdmissionError) as caught:
            splitting.check_commits({**output, 'unknown': True}, evidence(), records, governing('dk-commit-split'))
        self.assertEqual(caught.exception.path, 'result')

    def test_fixed_prefix_extends_through_the_last_other_author(self):
        records = history()
        self.assertEqual(splitting._fixed(records, {ADA[1]}), 1)
        self.assertEqual(splitting._fixed(records, {ADA[1], BOB[1]}), 0)
        records.append({**records[0], 'sha': 'd' * 40})
        records.append({**records[1], 'sha': 'e' * 40})
        self.assertEqual(splitting._fixed(records, {ADA[1]}), 4)
        self.assertTrue(splitting._owned({'author': {'email': 'ADA@EXAMPLE.INVALID'}}, {ADA[1]}))

    def test_commit_message_format_trailers_policy_and_limits(self):
        signed = 'Signed-off-by: Ada Lovelace <ada@example.invalid>'
        self.assertEqual(splitting.check_message('\nFix notes\n', 'message', policy=None), 'Fix notes\n')
        self.assertEqual(splitting.check_message('Fix notes\n\n' + signed, 'message', policy=None,
                                               required=[signed]), 'Fix notes\n\n' + signed + '\n')
        for value in ('', ' Fix notes', 'Fix notes\nBody', 'Fix notes\n\n# dropped', 'Fix\x00notes',
                      'x' * 100, 'Fix notes\n\n' + signed,
                      'Fix notes\n\nCo-authored-by: Claude <noreply@anthropic.com>'):
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError):
                splitting.check_message(value, 'message', policy=None)
        with self.assertRaisesRegex(admission.AdmissionError, 'source trailers'):
            splitting.check_message('Fix notes', 'message', policy=None, required=[signed])
        long = 'x' * 100 + '\n\n' + 'y' * 150
        self.assertEqual(splitting.check_message(long, 'message', policy='Project permits long lines.'), long + '\n')

    def test_keep_assesses_all_paths_and_proposes_no_mutation(self):
        data = evidence()
        task = {'context': {'changes': sorted(data['changes'])}}
        output = scope(task, 'keep')
        self.assertEqual(splitting.check_split(output, data, governing()), output)
        for key, value in (('assessments', output['assessments'][:-1]),
                           ('assessments', output['assessments'] + output['assessments'][:1]),
                           ('splits', scope(task)['splits']), ('source_message', 'Fix notes')):
            with self.subTest(key=key), self.assertRaises(admission.AdmissionError):
                splitting.check_split({**output, key: value}, data, governing())

    def test_split_ids_paths_modes_and_public_text_are_checked(self):
        data = evidence()
        task = {'context': {'changes': sorted(data['changes'])}}
        output = scope(task)
        checked = splitting.check_split(output, data, governing())
        self.assertEqual(checked['splits'][0]['message'], 'Fix a typo in the notes\n')
        for field, value, path in (
            ('id', 'Uppercase', 'id'), ('paths', [], 'paths'), ('paths', ['missing'], 'paths'),
            ('paths', ['docs/notes.md'] * 2, 'paths'), ('kind', 'core', 'kind'),
            ('title', 'Two\nlines', 'title'), ('body', 'See src/a.py:4 and ' + PR, 'body'),
            ('body', 'See https://github.com/o/r/blob/main/a.py and ' + PR, 'body'),
        ):
            with self.subTest(field=field, value=value), self.assertRaises((admission.AdmissionError,
                                                                            splitting.Blocked)) as caught:
                splitting.check_split(scope(task, **{field: value}), data, governing())
            self.assertEqual(caught.exception.path, 'splits[0].' + path)
        for field in ('id', 'branch', 'paths'):
            other = {**output['splits'][0], 'id': 'other', 'branch': 'split/other'}
            if field in ('id', 'branch'):
                other[field] = output['splits'][0][field]
            with self.subTest(duplicate=field), self.assertRaises(admission.AdmissionError) as caught:
                splitting.check_split({**output, 'splits': output['splits'] + [other]}, data, governing())
            self.assertEqual(caught.exception.path, 'splits[1].' + field)
        related = scope(task, kind='related')
        next(item for item in related['assessments'] if item['path'] == 'docs/notes.md')['scope'] = 'related'
        self.assertEqual(splitting.check_split(related, data, governing())['splits'][0]['kind'], 'related')
        with self.assertRaisesRegex(admission.AdmissionError, 'split_related is disabled'):
            splitting.check_split(related, data, governing(options={'split_related': 'disabled'}))
        pinned = scope(task, body='From ' + PR + '\nhttps://github.com/o/r/blob/' + 'a' * 40 + '/a.py')
        self.assertEqual(splitting.check_split(pinned, data, governing())['splits'][0]['body'], pinned['splits'][0]['body'])

    def test_split_with_multiple_owned_authors_requires_source_trailers(self):
        data = evidence()
        data['owners'].append(BOB[1])
        data['records'][0]['paths'] = {'docs/notes.md': None}
        task = {'context': {'changes': sorted(data['changes'])}}
        output = scope(task)
        required = '\n\nSigned-off-by: Bob Builder <bob@example.invalid>\nCo-authored-by: Bob Builder <bob@example.invalid>'
        with self.assertRaisesRegex(admission.AdmissionError, 'source trailers'):
            splitting.check_split(output, data, governing())
        output['splits'][0]['message'] += required
        self.assertEqual(splitting.check_split(output, data, governing())['splits'][0]['message'],
                         output['splits'][0]['message'] + '\n')


class PublicationRules(unittest.TestCase):
    def test_permission_and_authorization_projection_is_limited_to_the_entry(self):
        for name, enabled, expected in (
            ('dk-commit-split', (), {'rewrite_commits': False}),
            ('dk-commit-split', ('push', 'edit_pr'), {'rewrite_commits': True}),
            ('dk-pr-split', ('create_pr', 'edit_pr'), {'create_draft_prs': True, 'push_commits': False}),
            ('dk-pr-split', ('create_pr', 'push'), {'create_draft_prs': True, 'push_commits': True}),
        ):
            with self.subTest(name=name, enabled=enabled):
                plan = splitting.publication_plan(name, admitted(name, enabled))
                self.assertEqual(plan['options']['permissions'], expected)
                self.assertEqual(set(plan['authorizations']), set(enabled) & set(splitting.ENTRIES[name]['actions']))
                self.assertEqual(plan['pr'], {'url': PR, 'host': 'github.com', 'owner': 'o', 'name': 'r',
                                              'repository': 'github.com/o/r', 'number': 7})

    def test_proposals_keep_split_creation_before_source_removal_and_bind_identity(self):
        run, report = admitted(), prepared()
        steps = splitting.proposals('dk-pr-split', run, report)
        self.assertEqual([step['kind'] for step in steps], ['split_push', 'split_pr', 'push'])
        self.assertEqual(steps[1]['payload']['push_operation'], steps[0]['id'])
        self.assertEqual(steps[1]['payload']['head'], 'o:split/notes')
        self.assertTrue(steps[1]['payload']['draft'])
        self.assertTrue(all(step['lease'] == report['reviewed']['head'] for step in steps if step['kind'] != 'split_pr'))
        self.assertEqual(steps[-1]['payload'], {'new_head': report['source']['head']})
        self.assertEqual(steps, splitting.proposals('dk-pr-split', run, copy.deepcopy(report)))
        changed = splitting.proposals('dk-pr-split', run, {**report, 'operation': 'operation-2'})
        self.assertTrue(all(a['id'] != b['id'] for a, b in zip(steps, changed)))
        [rewrite] = splitting.proposals('dk-commit-split', run, report)
        self.assertEqual((rewrite['kind'], rewrite['head'], rewrite['lease']),
                         ('rewrite', report['final']['head'], report['reviewed']['head']))

    def test_only_prepared_reports_with_all_permissions_can_reach_the_publisher(self):
        for status, expected in (('no_op', 'nothing'), ('kept', 'nothing'), ('proposed', 'blocked'),
                                 ('assessed', 'blocked'), ('blocked', 'blocked')):
            with self.subTest(status=status):
                result = splitting.publish('dk-pr-split', {}, {'status': status}, publisher=None, audience=None)
                self.assertEqual(result['status'], expected)
        result = splitting.publish('dk-pr-split', admitted(enabled=('create_pr',)), prepared(),
                                   publisher=None, audience=None)
        self.assertEqual(result, {'status': 'not_authorized', 'needs': ['push_commits']})

    def test_an_applied_step_that_raises_blocks_instead_of_reporting_success(self):
        class Publisher:
            def __init__(self):
                self.executed = []

            def events(self, ident):
                return [{'event': 'dispatch'}, {'event': 'applied'}]

            def execute(self, ident, audience):
                self.executed.append(ident)
                raise ValueError('retained publication receipt no longer validates')

        publisher = Publisher()
        run, report = admitted(enabled=('create_pr', 'push')), prepared()
        first = splitting.proposals('dk-pr-split', run, report)[0]
        result = splitting.publish('dk-pr-split', run, report, publisher=publisher, audience=None)
        self.assertEqual(result['status'], 'blocked', result)
        self.assertEqual([step['status'] for step in result['steps']], ['blocked'])
        self.assertEqual(publisher.executed, [first['id']])

    def test_source_validation_requires_the_latest_applied_operation(self):
        class Ledger:
            latest_value = None

            def latest(self, name):
                self.name = name
                return self.latest_value

        ledger = Ledger()
        valid = splitting.source_validator(ledger, 'dk-pr-split')
        self.assertFalse(valid('splitting:op-1'))
        for state in ('prepared', 'applying', 'applied'):
            ledger.latest_value = {'state': state, 'id': 'op-1'}
            self.assertEqual(valid('splitting:op-1'), state == 'applied')
            self.assertFalse(valid('splitting:old'))
        self.assertEqual(ledger.name, 'dk-pr-split')

    def test_manual_plan_digest_binds_only_the_concrete_mutations(self):
        output = scope({'context': {'changes': list(evidence()['changes'])}})
        plan = splitting.plan_digest(output)
        self.assertEqual(plan, splitting.plan_digest({**output, 'summary': 'Another explanation.'}))
        for body in ({**output, 'source_message': 'Different commit'},
                     {**output, 'splits': [{**output['splits'][0], 'branch': 'split/other'}]}):
            self.assertNotEqual(plan, splitting.plan_digest(body))

    def test_commit_request_rejects_missing_authority_or_an_unaccepted_report_before_git(self):
        for grant, report, path in ((None, {}, 'authorization'), (LOCAL, {}, 'report'),
                                    (LOCAL, {'status': 'drafted', 'result_ref': 'draft-1'}, 'report')):
            with self.subTest(grant=grant, report=report):
                result = splitting.commit({}, report, repository='unused', drafting_ledger=None,
                                          ledger=None, authorization=grant)
                self.assertEqual((result['status'], result['error']['path']), ('rejected', path))


class EncodingRules(unittest.TestCase):
    def test_git_text_is_strict_utf8_but_dirty_names_are_replaced_for_reporting(self):
        self.assertEqual(splitting._text('Café'.encode(), 'commits', 'message'), 'Café')
        for path in ('commits', 'changes'):
            with self.subTest(path=path), self.assertRaises(splitting.Blocked) as caught:
                splitting._text(b'caf\xe9', path, 'Git data')
            self.assertEqual(caught.exception.path, path)
        with mock.patch.object(splitting, 'git', return_value=b'?? new\xe9.txt\0 M src/file.py\0') as port:
            dirty = splitting._dirty('checkout')
        port.assert_called_once_with('checkout', 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--no-renames')
        self.assertEqual(dirty, ['new\ufffd.txt', 'src/file.py'])
        admission.canonical(dirty)


class SizeReportRules(unittest.TestCase):
    def test_kept_report_threshold_is_strict_and_comes_from_current_evidence(self):
        class Ledger:
            def latest(self, name):
                return None

            def result(self, binding):
                return None

            def attempts(self, binding):
                return 0

            def claimed(self, claim):
                return None

            def record(self, **row):
                return row

            def reject(self, **row):
                raise AssertionError('valid assessment was rejected: ' + repr(row))

        run = admitted()
        task = run['snapshot']['plan']['tasks'][0]
        task.update(definition='leaf', definition_sha256='e' * 64, assignment_sha256='f' * 64,
                    instructions='Assess the scope.')
        run['snapshot'].update(
            options={'requirements': {'value': []}, 'prohibitions': {'value': []}},
            resources={'guidance': {'files': {}}},
            capabilities={'bindings': {'reviewer': {'provider': 'native'}}},
            adapters={'assess-scope': {'assignment': 'Assess paths.', 'checklist': ['Keep core work.']}},
            limits={'retries_per_task': 0})
        for added, oversized in ((9, False), (10, False), (11, True)):
            data = evidence()
            data.update(added_lines=added, tree='d' * 40, merge_base='e' * 40,
                        branch='refs/heads/feature', identity={'name': ADA[0], 'email': ADA[1]}, dirty=[])
            data['pr'].update(head='c' * 40, base='f' * 40, head_repository='o/r')
            for record in data['records']:
                record['message'] = 'Source commit'
            output = scope({'context': {'changes': sorted(data['changes'])}}, 'keep')
            with self.subTest(added=added), mock.patch.object(splitting, 'collect', return_value=data), \
                    mock.patch.object(splitting, 'git', return_value=b'') as git_port, \
                    mock.patch.object(splitting.configuration, 'run_session',
                                      return_value=('result-1', 'session-1', output)) as result_port:
                report = splitting.partition(run, repository='checkout', capture={}, ledger=Ledger(), transport=None,
                                             rewrite=LOCAL, options={'added_lines_threshold': 10})
            self.assertEqual(report['status'], 'kept', report)
            self.assertEqual(report['size'], {'added_lines': added, 'threshold': 10, 'oversized': oversized})
            self.assertEqual(result_port.call_args.args[1]['context']['added_lines'], added)
            self.assertEqual(report['assessments'], output['assessments'])
            self.assertTrue(all(call.args[1] == 'show' for call in git_port.call_args_list))
