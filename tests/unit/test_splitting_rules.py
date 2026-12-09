"""Splitting rules over literal histories, plans and publication ports; no checkout or workflow engine."""
import dk_pr_fix as _policy_helpers
from prfix import splitting as splitting_policy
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
            ('dk-commit-split', {}, {'prompts': [{'id': 'outside'}]}, None, 'invocation'),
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
                rejected = splitting.installed(name, request=body, configuration={},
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
        splitting_policy.check_commits({**base, 'series': good}, evidence_value, records, governing_value)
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
            with self.subTest(path), self.assertRaises(splitting_policy.Blocked) as raised:
                splitting_policy.check_commits({**base, 'series': series}, evidence_value, records, governing_value)
            self.assertEqual(raised.exception.path, path)
        reordered = [{'message': 'Fixup first', 'units': [{'commit': fixup, 'paths': ['src/feature.py']}],
                      'reason': 'r'},
                     {'message': 'Then the rest', 'units': [{'commit': mixed, 'paths': ['src/feature.py',
                                                                                      'docs/notes.md']}],
                      'reason': 'r'}]
        with self.assertRaisesRegex(splitting_policy.Blocked, 'original order'):
            splitting_policy.check_commits({**base, 'series': reordered}, evidence_value, records, governing_value)
        with self.assertRaisesRegex(splitting_policy.Blocked, 'every commit is assessed'):
            splitting_policy.check_commits({**base, 'assessments': base['assessments'][1:], 'series': good}, evidence_value,
                                    records, governing_value)
        # With Bob's commit owned too, folding his and Ada's work would merge two authors into one commit.
        owned = {**evidence_value, 'owners': [ADA[1], BOB[1]]}
        mixed_authors = [{'message': 'Everything\n\nSigned-off-by: Bob Builder <bob@example.invalid>', 'units': [
            {'commit': foreign, 'paths': ['lib/helper.py']}, {'commit': mixed, 'paths': ['src/feature.py',
                                                                                   'docs/notes.md']},
            {'commit': fixup, 'paths': ['src/feature.py']}], 'reason': 'r'}]
        with self.assertRaisesRegex(splitting_policy.Blocked, 'one author'):
            splitting_policy.check_commits({**base, 'series': mixed_authors}, owned, owned['records'], governing_value)


class ScopeRules(unittest.TestCase):
    def test_policies_core_work_and_other_authors_bound_the_split(self):
        evidence_value = evidence()
        governing_value = governing()
        task = {'context': {'changes': sorted(evidence_value['changes'])}}
        splitting_policy.check_split(scope(task), evidence_value, governing_value)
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
            with self.subTest(path), self.assertRaises(splitting_policy.Blocked) as raised:
                splitting_policy.check_split(body, evidence_value, governing_value)
            self.assertEqual(raised.exception.path, path)
        for branch in ('a//b', 'a/.b', 'x.lock/y', 'a/b.'):
            body = scope(task, branch=branch)
            with self.subTest(branch), self.assertRaises(splitting_policy.Blocked) as raised:
                splitting_policy.check_split(body, evidence_value, governing_value)
            self.assertEqual(raised.exception.path, 'splits[0].branch')
        submodule = copy.deepcopy(evidence_value)
        submodule['changes']['docs/notes.md'][1] = ['160000', 'd' * 40]
        with self.assertRaisesRegex(splitting_policy.Blocked, 'submodule') as raised:
            splitting_policy.check_split(scope(task), submodule, governing_value)
        self.assertEqual(raised.exception.path, 'splits[0].paths')
        disabled = governing(options={'evacuate_unrelated': 'disabled'})
        with self.assertRaisesRegex(splitting_policy.Blocked, 'disabled'):
            splitting_policy.check_split(scope(task), evidence_value, disabled)


class GitPortRules(unittest.TestCase):
    def test_a_git_timeout_or_missing_git_is_blocked(self):
        for error in (subprocess.TimeoutExpired(['git'], 60), FileNotFoundError('git')):
            with self.subTest(type(error).__name__), mock.patch.object(splitting_policy.subprocess, 'run', side_effect=error):
                with self.assertRaises(splitting_policy.Blocked) as caught:
                    splitting_policy.git('.', 'status')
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


    def test_local_authorization_is_an_explicit_complete_record(self):
        self.assertEqual(splitting._grant(LOCAL, 'rewrite'), LOCAL)
        for value in (True, {}, {'request_id': 'r', 'instruction': 'x'}, {**LOCAL, 'instruction': ''}):
            with self.subTest(value=value), self.assertRaises(admission.AdmissionError):
                splitting._grant(value, 'rewrite')


class ResultRules(unittest.TestCase):
    def test_unchanged_series_still_requires_each_commit_exactly_once(self):
        records = history()
        output = {'outcome': 'no_change', 'assessments': [{'commit': item['sha'], 'reason': 'Keep boundary.'}
                  for item in records], 'series': [], 'summary': 'Boundaries hold.', 'questions': []}
        self.assertEqual(splitting_policy.check_commits(output, evidence(), records, governing('dk-commit-split')), output)
        for key, value in (('assessments', output['assessments'][:-1]),
                           ('assessments', output['assessments'] + output['assessments'][:1]),
                           ('series', [{}]), ('questions', ['']), ('outcome', 'unknown'), ('summary', '')):
            with self.subTest(key=key, value=value), self.assertRaises(splitting_policy.Blocked):
                splitting_policy.check_commits({**output, key: value}, evidence(), records, governing('dk-commit-split'))
        with self.assertRaises(splitting_policy.Blocked) as caught:
            splitting_policy.check_commits({**output, 'unknown': True}, evidence(), records, governing('dk-commit-split'))
        self.assertEqual(caught.exception.path, 'result')

    def test_fixed_prefix_extends_through_the_last_other_author(self):
        records = history()
        self.assertEqual(splitting_policy._fixed(records, {ADA[1]}), 1)
        self.assertEqual(splitting_policy._fixed(records, {ADA[1], BOB[1]}), 0)
        records.append({**records[0], 'sha': 'd' * 40})
        records.append({**records[1], 'sha': 'e' * 40})
        self.assertEqual(splitting_policy._fixed(records, {ADA[1]}), 4)
        self.assertTrue(splitting_policy._owned({'author': {'email': 'ADA@EXAMPLE.INVALID'}}, {ADA[1]}))

    def test_commit_message_format_trailers_policy_and_limits(self):
        signed = 'Signed-off-by: Ada Lovelace <ada@example.invalid>'
        self.assertEqual(splitting_policy.check_message('\nFix notes\n', 'message', policy=None), 'Fix notes\n')
        self.assertEqual(splitting_policy.check_message('Fix notes\n\n' + signed, 'message', policy=None,
                                               required=[signed]), 'Fix notes\n\n' + signed + '\n')
        for value in ('', ' Fix notes', 'Fix notes\nBody', 'Fix notes\n\n# dropped', 'Fix\x00notes',
                      'x' * 100, 'Fix notes\n\n' + signed,
                      'Fix notes\n\nCo-authored-by: Claude <noreply@anthropic.com>'):
            with self.subTest(value=value), self.assertRaises(splitting_policy.Blocked):
                splitting_policy.check_message(value, 'message', policy=None)
        with self.assertRaisesRegex(splitting_policy.Blocked, 'source trailers'):
            splitting_policy.check_message('Fix notes', 'message', policy=None, required=[signed])
        long = 'x' * 100 + '\n\n' + 'y' * 150
        self.assertEqual(splitting_policy.check_message(long, 'message', policy='Project permits long lines.'), long + '\n')

    def test_keep_assesses_all_paths_and_proposes_no_mutation(self):
        data = evidence()
        task = {'context': {'changes': sorted(data['changes'])}}
        output = scope(task, 'keep')
        self.assertEqual(splitting_policy.check_split(output, data, governing()), output)
        for key, value in (('assessments', output['assessments'][:-1]),
                           ('assessments', output['assessments'] + output['assessments'][:1]),
                           ('splits', scope(task)['splits']), ('source_message', 'Fix notes')):
            with self.subTest(key=key), self.assertRaises(splitting_policy.Blocked):
                splitting_policy.check_split({**output, key: value}, data, governing())

    def test_split_ids_paths_modes_and_public_text_are_checked(self):
        data = evidence()
        task = {'context': {'changes': sorted(data['changes'])}}
        output = scope(task)
        checked = splitting_policy.check_split(output, data, governing())
        self.assertEqual(checked['splits'][0]['message'], 'Fix a typo in the notes\n')
        for field, value, path in (
            ('id', 'Uppercase', 'id'), ('paths', [], 'paths'), ('paths', ['missing'], 'paths'),
            ('paths', ['docs/notes.md'] * 2, 'paths'), ('kind', 'core', 'kind'),
            ('title', 'Two\nlines', 'title'), ('body', 'See src/a.py:4 and ' + PR, 'body'),
            ('body', 'See https://github.com/o/r/blob/main/a.py and ' + PR, 'body'),
        ):
            with self.subTest(field=field, value=value), self.assertRaises((splitting_policy.Blocked,
                                                                            splitting_policy.Blocked)) as caught:
                splitting_policy.check_split(scope(task, **{field: value}), data, governing())
            self.assertEqual(caught.exception.path, 'splits[0].' + path)
        for field in ('id', 'branch', 'paths'):
            other = {**output['splits'][0], 'id': 'other', 'branch': 'split/other'}
            if field in ('id', 'branch'):
                other[field] = output['splits'][0][field]
            with self.subTest(duplicate=field), self.assertRaises(splitting_policy.Blocked) as caught:
                splitting_policy.check_split({**output, 'splits': output['splits'] + [other]}, data, governing())
            self.assertEqual(caught.exception.path, 'splits[1].' + field)
        related = scope(task, kind='related')
        next(item for item in related['assessments'] if item['path'] == 'docs/notes.md')['scope'] = 'related'
        self.assertEqual(splitting_policy.check_split(related, data, governing())['splits'][0]['kind'], 'related')
        with self.assertRaisesRegex(splitting_policy.Blocked, 'split_related is disabled'):
            splitting_policy.check_split(related, data, governing(options={'split_related': 'disabled'}))
        pinned = scope(task, body='From ' + PR + '\nhttps://github.com/o/r/blob/' + 'a' * 40 + '/a.py')
        self.assertEqual(splitting_policy.check_split(pinned, data, governing())['splits'][0]['body'], pinned['splits'][0]['body'])

    def test_split_with_multiple_owned_authors_requires_source_trailers(self):
        data = evidence()
        data['owners'].append(BOB[1])
        data['records'][0]['paths'] = {'docs/notes.md': None}
        task = {'context': {'changes': sorted(data['changes'])}}
        output = scope(task)
        required = '\n\nSigned-off-by: Bob Builder <bob@example.invalid>\nCo-authored-by: Bob Builder <bob@example.invalid>'
        with self.assertRaisesRegex(splitting_policy.Blocked, 'source trailers'):
            splitting_policy.check_split(output, data, governing())
        output['splits'][0]['message'] += required
        self.assertEqual(splitting_policy.check_split(output, data, governing())['splits'][0]['message'],
                         output['splits'][0]['message'] + '\n')




class EncodingRules(unittest.TestCase):
    def test_git_text_is_strict_utf8_but_dirty_names_are_replaced_for_reporting(self):
        self.assertEqual(splitting_policy._text('Café'.encode(), 'commits', 'message'), 'Café')
        for path in ('commits', 'changes'):
            with self.subTest(path=path), self.assertRaises(splitting_policy.Blocked) as caught:
                splitting_policy._text(b'caf\xe9', path, 'Git data')
            self.assertEqual(caught.exception.path, path)
        with mock.patch.object(splitting_policy, 'git', return_value=b'?? new\xe9.txt\0 M src/file.py\0') as port:
            dirty = splitting_policy._dirty('checkout')
        port.assert_called_once_with('checkout', 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--no-renames')
        self.assertEqual(dirty, ['new\ufffd.txt', 'src/file.py'])
        admission.canonical(dirty)
