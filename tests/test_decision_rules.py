"""Decision rules with literal captures and results, without engine or ledger."""
import unittest

from cf_workflows import admission, decisions

PR = 'https://github.com/o/r/pull/7'
ALICE = {'id': 21, 'login': 'alice'}
BOB = {'id': 31, 'login': 'bob'}
CAROL = {'id': 41, 'login': 'carol'}
BOT = {'id': 51, 'login': 'ci[bot]', 'type': 'Bot'}
GRANT = {'request_id': 'user-1', 'instruction': 'Publish the settled decisions.', 'source': 'chat:1'}


def comment(ident, user, body, day, association='NONE'):
    return {'id': ident, 'user': dict(user), 'body': body, 'author_association': association,
            'created_at': f'2026-01-{day:02d}T00:00:00Z', 'html_url': f'{PR}#issuecomment-{ident}'}


def decision(ident, sources, status='settled', text=None, **extra):
    return {'id': ident, 'subject': ident.replace('-', ' '), 'text': text or f'Decision {ident}.', 'status': status,
            'scope': 'this PR', 'sources': list(sources), **extra}


def contradiction(ident, involved, sources, resolution=None):
    return {'id': ident, 'subject': ident, 'decisions': list(involved), 'sources': list(sources),
            'question': 'Which direction applies?', 'resolution': resolution}


def result(*items, contradictions=(), language=None, **extra):
    return {'summary': 'Reconciled from cited sources.', 'decisions': list(items),
            'contradictions': list(contradictions), 'questions': [],
            'language_review': language or {'passes': 1, 'changed': [False], 'ambiguities': []}, **extra}


def admitted(instructions='Record the decisions of this PR.', prompts=()):
    return {'preflight': 'admitted', 'snapshot': {
        'request': {'pr': admission.pr_identity(PR, 'pr'), 'original_instructions': instructions,
                    'logical_run': 'unit-decisions', 'authorizations': {'edit_pr': GRANT}},
        'options': {'accounts': {'value': [{'host': 'github.com', 'id': ALICE['id']}]}},
        'prompts': list(prompts), 'permissions': {'edit_pr': {'effective': True}}}}


def capture():
    return {'metadata': {'html_url': PR, 'number': 7, 'body': 'Adds run state storage.',
                         'user': BOB, 'author_association': 'MEMBER', 'created_at': '2025-12-02T00:00:00Z'},
            'comments': [comment(101, ALICE, 'Keep the v1 API stable.', 1),
                         comment(102, BOB, 'Store run state in SQLite.', 2, 'MEMBER'),
                         comment(103, CAROL, 'Maybe use Redis instead?', 3),
                         comment(104, BOB, 'Drop v1 API compatibility.', 4, 'MEMBER'),
                         comment(105, BOT, 'All checks passed.', 5)]}


API = decision('api-compat', ['comment:101'], text='Keep the v1 API stable.')
STORE = decision('state-store', ['comment:102'], text='Store run state in SQLite.')
DROP = decision('api-drop', ['comment:104'], text='Drop v1 API compatibility.')
CONFLICT = contradiction('api-conflict', ['api-compat', 'api-drop'], ['comment:101', 'comment:104'])
EMPTY = {'decisions': [], 'contradictions': []}


def check(output, *, sources=None, retained=None, previous=None, changed=None, subjects=None):
    if sources is None:
        sources, _ = decisions.collect(admitted(), capture())
    return decisions.check_result(output, sources=sources, retained=EMPTY if retained is None else retained,
        previous=previous, changed={item['id'] for item in sources} if changed is None else changed,
        subjects={'decisions': [], 'contradictions': []} if subjects is None else subjects, passes=3)


def report(*settled, excluded=(), paused=(), contested=()):
    return {'decisions': {'settled': list(settled), 'excluded': list(excluded), 'paused': list(paused),
                          'contested': list(contested)}}


class EntryRules(unittest.TestCase):
    def test_options_keep_provenance_and_reject_unknown_fields_or_bounds(self):
        self.assertEqual(decisions.check_options(None)['section_heading'], {'value': 'Decisions', 'source': 'default'})
        self.assertEqual(decisions.check_options({'section_heading': 'Choices'})['section_heading'],
                         {'value': 'Choices', 'source': 'invocation'})
        for options, path in (({'publish': True}, 'options.publish'),
                              ({'section_heading': '## Decisions'}, 'options.section_heading'),
                              ({'section_heading': 'Decisions '}, 'options.section_heading'),
                              ({'language_review_passes': 4}, 'options.language_review_passes'),
                              ({'language_review_passes': True}, 'options.language_review_passes')):
            with self.subTest(options=options), self.assertRaises(admission.AdmissionError) as raised:
                decisions.check_options(options)
            self.assertEqual(raised.exception.path, path)

    def test_preset_options_and_authority_cannot_expand(self):
        for request, invocation, options, path in (
                ({'pr': PR, 'instructions': 'x', 'authorizations': {'push': GRANT}}, None, None, 'request.authorizations'),
                (None, {'options': {'tasks': ['address-feedback']}}, None, 'invocation'),
                (None, {'permissions': {'edit_pr': True}}, None, 'invocation'),
                (None, None, {'publish': True}, 'options.publish'),
                (None, None, {'section_heading': '## Decisions'}, 'options.section_heading'),
                (None, None, {'section_heading': 'Decisions '}, 'options.section_heading'),
                (None, None, {'language_review_passes': 4}, 'options.language_review_passes'),
                ({'repository': 'github.com/o/r', 'instructions': 'x'}, None, None, 'request.pr')):
            with self.subTest(path=path):
                rejected = decisions.preflight(request=request or {'pr': PR, 'instructions': 'x'},
                    configuration=None, deployment={}, repository='/unit/repository', transport=object(),
                    invocation=invocation, options=options)
                self.assertEqual((rejected['preflight'], rejected['error']['path']), ('rejected', path), rejected)
        self.assertEqual(decisions.PRESET, {'tasks': ['reconcile-decisions', {'stage': 'publication'}],
                                          'finalizers': [], 'reviewers': []})

    def test_behavior_replacement_suppresses_the_reconciliation_prompt(self):
        default = decisions.effective(admitted())
        self.assertEqual(default['role_prompt'], decisions.ROLE_PROMPT)
        replacement = {'id': 'r', 'slot': 'behavior_replacement', 'target': decisions.ADAPTER,
                       'text': 'List decisions only.', 'applicable': True}
        reconciliation = {'id': 'c', 'slot': 'reconciliation', 'target': decisions.ADAPTER,
                          'text': 'Reconcile every source.', 'applicable': True}
        governed = decisions.effective(admitted(prompts=[replacement, reconciliation]))
        self.assertEqual((governed['role_prompt'], governed['reconciliation_prompt'], governed['reconciliation_source']),
                         ('List decisions only.', None, None))
        self.assertEqual(decisions.effective(admitted(prompts=[reconciliation]))['reconciliation_source'], 'prompt:c')
        with self.assertRaisesRegex(admission.AdmissionError, 'at most one'):
            decisions.effective(admitted(prompts=[replacement, {**replacement, 'id': 'other'}]))

    def test_plans_without_the_adapter_are_rejected(self):
        value = admitted(); value['snapshot']['plan'] = {'tasks': [{'adapter': 'address-feedback'}]}
        outcome = decisions.reconcile(value, capture={}, ledger=None, transport=object())
        self.assertEqual((outcome['status'], outcome['error']['path']), ('rejected', 'plan.tasks'))
        task = {'id': 'decision-task', 'adapter': decisions.ADAPTER}
        value['snapshot']['plan']['tasks'] = [task]
        self.assertEqual(decisions._task(value), task)
        value['snapshot']['plan']['tasks'].append({**task, 'id': 'duplicate'})
        with self.assertRaises(admission.AdmissionError):
            decisions._task(value)

    def test_publication_plan_exposes_only_effective_edit_authority(self):
        value = admitted()
        plan = decisions.publication_plan(value)
        self.assertEqual(plan['authorizations'], {'edit_pr': GRANT})
        self.assertEqual(plan['options'], {'permissions': {'edit_pr': True}})
        value['snapshot']['permissions']['edit_pr']['effective'] = False
        plan = decisions.publication_plan(value)
        self.assertEqual(plan['authorizations'], {})
        self.assertEqual(plan['options'], {'permissions': {'edit_pr': False}})


class SourceRules(unittest.TestCase):
    def test_authority_uses_immutable_host_identity_and_never_promotes_bots(self):
        accounts = {('github.com', 21)}
        self.assertEqual(decisions._authority(ALICE, 'NONE', accounts, 'github.com'), 'user')
        self.assertEqual(decisions._authority({**ALICE, 'login': 'renamed'}, 'NONE', accounts, 'github.com'), 'user')
        self.assertEqual(decisions._authority(ALICE, 'NONE', accounts, 'other.host'), 'participant')
        self.assertEqual(decisions._authority({**ALICE, 'id': '21'}, 'NONE', accounts, 'github.com'), 'participant')
        self.assertEqual(decisions._authority({**ALICE, 'type': 'Bot'}, 'OWNER', accounts, 'github.com'), 'bot')
        self.assertEqual(decisions._authority(BOB, 'MEMBER', accounts, 'github.com'), 'maintainer')

    def test_comment_edited_after_the_request_outranks_it(self):
        value = admitted('Store run state in SQLite.'); discussion = capture()
        original, _ = decisions.collect(value, discussion)
        baseline = {item['id']: decisions.fingerprint(item) for item in original if item['kind'] != 'instruction'}
        discussion['comments'][0]['body'] = 'Do not use SQLite; use a JSON file.'
        sources, _ = decisions.collect(value, discussion, baseline=baseline)
        order = [item['id'] for item in sources]
        self.assertLess(order.index('comment:102'), order.index('instruction:request'))
        self.assertLess(order.index('instruction:request'), order.index('comment:101'))
        sqlite = decision('state-sqlite', ['instruction:request'])
        json_file = decision('state-json', ['comment:101'])
        conflict = contradiction('storage', ['state-sqlite', 'state-json'], ['instruction:request', 'comment:101'])
        stale = {**conflict, 'resolution': {'direction': 'SQLite.', 'decision': 'state-sqlite',
                                          'sources': ['instruction:request']}}
        with self.assertRaisesRegex(admission.AdmissionError, 'at least as recent'):
            check(result(sqlite, json_file, contradictions=[stale]), sources=sources)
        current = {**conflict, 'resolution': {'direction': 'JSON.', 'decision': 'state-json', 'sources': ['comment:101']}}
        self.assertEqual(check(result(sqlite, json_file, contradictions=[current]), sources=sources)
                         ['contradictions'][0]['resolution']['decision'], 'state-json')

    def test_later_user_comment_outranks_the_request(self):
        value = admitted('Store run state in SQLite.'); discussion = capture()
        original, _ = decisions.collect(value, discussion)
        baseline = {item['id']: decisions.fingerprint(item) for item in original if item['kind'] != 'instruction'}
        discussion['comments'].append(comment(106, ALICE, 'Do not use SQLite; use a JSON file.', 6))
        sources, _ = decisions.collect(value, discussion, baseline=baseline)
        order = [item['id'] for item in sources]
        self.assertLess(order.index('comment:105'), order.index('instruction:request'))
        self.assertLess(order.index('instruction:request'), order.index('comment:106'))
        sqlite = decision('state-sqlite', ['instruction:request']); json_file = decision('state-json', ['comment:106'])
        conflict = contradiction('storage', ['state-sqlite', 'state-json'], ['instruction:request', 'comment:106'])
        stale = {**conflict, 'resolution': {'direction': 'SQLite.', 'decision': 'state-sqlite',
                                          'sources': ['instruction:request']}}
        with self.assertRaisesRegex(admission.AdmissionError, 'at least as recent'):
            check(result(sqlite, json_file, contradictions=[stale]), sources=sources)
        current = {**conflict, 'resolution': {'direction': 'JSON.', 'decision': 'state-json', 'sources': ['comment:106']}}
        self.assertEqual(check(result(sqlite, json_file, contradictions=[current]), sources=sources)
                         ['contradictions'][0]['resolution']['decision'], 'state-json')


class ResultRules(unittest.TestCase):
    def test_unsupported_results_are_rejected_by_the_rule(self):
        stale = {**CONFLICT, 'resolution': {'direction': 'Keep v1.', 'sources': ['comment:101']}}
        role = {**CONFLICT, 'resolution': {'direction': 'Drop v1.', 'sources': ['comment:104']}}
        self.assertEqual(check(result(API, STORE))['decisions'], [API, STORE])
        cases = {
            'participant settles': result(decision('redis', ['comment:103'])),
            'bot settles': result(decision('green', ['comment:105'])),
            'unknown source': result(decision('x', ['comment:999'])),
            'maintainer excludes': result(decision('x', ['comment:102'], status='excluded')),
            'pause without revisit': result(decision('x', ['comment:101'], status='paused')),
            'stale agreement resolves': result(API, DROP, contradictions=[stale]),
            'role resolves': result(API, DROP, contradictions=[role]),
            'publication request': result(API, operations=[{'kind': 'edit_pr'}]),
            'too many passes': result(API, language={'passes': 4, 'changed': [True] * 4, 'ambiguities': []}),
            'continues after unchanged pass': result(API, language={'passes': 2, 'changed': [False, False], 'ambiguities': []}),
            'unknown contradiction decision': result(API, contradictions=[CONFLICT])}
        for name, output in cases.items():
            with self.subTest(name=name), self.assertRaises(admission.AdmissionError):
                check(output)

    def test_current_instruction_governs_and_excluded_agreements_stay_excluded(self):
        value = admitted('Do not use SQLite for run state; use a JSON file.')
        sources, _ = decisions.collect(value, capture())
        conflict = contradiction('storage', ['state-store', 'state-json'], ['comment:102', 'instruction:request'])
        json_file = decision('state-json', ['instruction:request'])
        backwards = {**conflict, 'resolution': {'direction': 'SQLite.', 'decision': 'state-store', 'sources': ['comment:102']}}
        with self.assertRaises(admission.AdmissionError):
            check(result(STORE, json_file, contradictions=[backwards]), sources=sources)
        forward = {**conflict, 'resolution': {'direction': 'JSON.', 'decision': 'state-json', 'sources': ['instruction:request']}}
        excluded = {**STORE, 'status': 'excluded', 'sources': ['comment:102', 'instruction:request']}
        first = check(result(API, excluded, json_file, contradictions=[forward]), sources=sources)
        retained = {'decisions': [API, json_file], 'contradictions': []}
        discussion = capture(); discussion['comments'].append(comment(106, BOB, 'Use SQLite after all.', 6, 'MEMBER'))
        later, _ = decisions.collect(value, discussion)
        with self.assertRaisesRegex(admission.AdmissionError, 'restored only by a later user source'):
            check(result({**STORE, 'sources': ['comment:102', 'comment:106']}), sources=later,
                  retained=retained, previous=first, changed={'comment:106'})
        noted = decision('sqlite-again', ['comment:106'], status='proposal')
        merged = check(result(noted), sources=later, retained=first, previous=first, changed={'comment:106'})
        self.assertEqual({item['id']: item['status'] for item in merged['decisions']},
                         {'api-compat': 'settled', 'state-json': 'settled', 'state-store': 'excluded', 'sqlite-again': 'proposal'})

    def test_unchanged_request_and_unrelated_comment_cannot_revive_an_exclusion(self):
        value = admitted('Store run state in SQLite.'); discussion = capture()
        discussion['comments'].append(comment(106, ALICE, 'Drop SQLite entirely.', 6))
        sources, _ = decisions.collect(value, discussion)
        sqlite = decision('state-sqlite', ['instruction:request'])
        excluded = {**sqlite, 'status': 'excluded', 'sources': ['comment:106']}
        previous = check(result(excluded), sources=sources)
        discussion['comments'].append(comment(107, CAROL, 'Any update?', 7))
        sources, _ = decisions.collect(value, discussion)
        with self.assertRaisesRegex(admission.AdmissionError, 'restored only by a later user source'):
            check(result({**sqlite, 'sources': ['instruction:request', 'comment:107']}), sources=sources,
                  previous=previous, changed={'comment:107'})
        discussion['comments'].append(comment(108, ALICE, 'Actually, go back to SQLite.', 8))
        sources, _ = decisions.collect(value, discussion)
        restored = check(result({**sqlite, 'sources': ['comment:108']}), sources=sources,
                         previous=previous, changed={'comment:108'})
        self.assertEqual(restored['decisions'][0]['status'], 'settled')

    def test_affected_subjects_are_required_and_unaffected_decisions_are_preserved(self):
        retained = {'decisions': [API], 'contradictions': []}
        merged = check(result(STORE), retained=retained, subjects={'decisions': ['state-store'], 'contradictions': []})
        self.assertEqual(merged['decisions'], [API, STORE])
        with self.assertRaisesRegex(admission.AdmissionError, 'affected decisions'):
            check(result(), retained=retained, subjects={'decisions': ['state-store'], 'contradictions': []})
        with self.assertRaisesRegex(admission.AdmissionError, 'unaffected decision changed'):
            check(result({**API, 'text': 'Changed without source evidence.'}), retained=retained, changed={'comment:102'})
        self.assertEqual(retained['decisions'], [API])


class DraftRules(unittest.TestCase):
    def sources(self):
        return decisions.collect(admitted(), capture())[0]

    def test_bounded_section_replaces_superseded_entries_and_keeps_surrounding_body(self):
        body = ('Intro.\n\n## Decisions\n\n- Use tabs in YAML.\n'
                '- Keep state in memory. <!-- cf-workflows:decision storage-old -->\n'
                '- Keep the v1 API. <!-- cf-workflows:decision api-compat -->\n\n## Testing\n\nRan tests.')
        store = {**STORE, 'supersedes': ['storage-old']}
        private = decision('naming', ['instruction:request'], text='Name the table runs.')
        draft = decisions.draft(report(API, store, private), body, 'Decisions', self.sources())
        self.assertEqual(draft['withheld'], ['naming']); self.assertEqual(draft['removed'], ['storage-old'])
        self.assertEqual(draft['body'], 'Intro.\n\n## Decisions\n\n- Use tabs in YAML.\n'
            f'- Keep the v1 API stable. ([comment]({PR}#issuecomment-101)) <!-- cf-workflows:decision api-compat -->\n'
            f'- Store run state in SQLite. ([comment]({PR}#issuecomment-102)) <!-- cf-workflows:decision state-store -->'
            '\n\n## Testing\n\nRan tests.')

    def test_crlf_bodies_keep_one_section_and_their_line_endings(self):
        body = ('Adds storage.\r\n\r\n## Decisions\r\n\r\n'
                '- Use Redis for run state. <!-- cf-workflows:decision redis -->\r\n\r\n## Testing\r\n\r\nRan tests.\r\n')
        discussion = capture(); discussion['metadata']['body'] = body
        sources, published = decisions.collect(admitted(), discussion)
        [outside] = [item for item in sources if item['id'] == 'pr-body']
        self.assertEqual(outside['text'], 'Adds storage.\n\n## Testing\n\nRan tests.')
        self.assertTrue(published['present']); self.assertEqual(published['entries'][1]['decision'], 'redis')
        draft = decisions.draft(report(API), body, 'Decisions', sources)
        self.assertEqual(draft['body'], 'Adds storage.\r\n\r\n## Decisions\r\n\r\n'
            '- Use Redis for run state. <!-- cf-workflows:decision redis -->\r\n'
            f'- Keep the v1 API stable. ([comment]({PR}#issuecomment-101)) <!-- cf-workflows:decision api-compat -->'
            '\r\n\r\n## Testing\r\n\r\nRan tests.\r\n')

    def test_paused_decisions_leave_the_published_section(self):
        before = decisions.draft(report(API), 'Intro.\n', 'Decisions', self.sources())['body']
        paused = {**API, 'status': 'paused', 'revisit': 'At 2.0 planning.'}
        draft = decisions.draft(report(paused=[paused]), before, 'Decisions', self.sources())
        self.assertEqual(draft['removed'], ['api-compat'])
        self.assertNotIn('decision api-compat', draft['body'])
        self.assertTrue(draft['body'].startswith('Intro.\n'))

    def test_public_sources_without_authority_do_not_publish_private_decisions(self):
        sources = self.sources()
        windows = decision('no-windows', ['instruction:request', 'comment:103'], text='Windows is not supported.')
        draft = decisions.draft(report(windows, API), 'Intro.\n', 'Decisions', sources)
        self.assertEqual(draft['withheld'], ['no-windows'])
        self.assertNotIn('Windows', draft['body'])
        self.assertIn('decision api-compat', draft['body'])

    def test_decisions_settled_by_a_linked_issue_publish_with_their_links(self):
        issue = {'number': 3, 'url': 'https://github.com/o/r/issues/3', 'body': 'Run state must survive restarts.',
                 'user': ALICE, 'author_association': 'OWNER', 'created_at': '2025-12-01T00:00:00Z', 'comments': []}
        sources, _ = decisions.collect(admitted(), capture(), issues=[issue])
        durable = decision('durable-state', ['issue:3'], text='Run state survives restarts.')
        self.assertEqual(check(result(durable), sources=sources)['decisions'], [durable])
        draft = decisions.draft(report(durable), 'Intro.\n', 'Decisions', sources)
        self.assertEqual(draft['withheld'], [])
        self.assertIn('- Run state survives restarts. ([issue](https://github.com/o/r/issues/3)) '
                      '<!-- cf-workflows:decision durable-state -->', draft['body'])

    def test_contested_entries_are_kept_verbatim(self):
        entry = '- Keep the v1 API. <!-- cf-workflows:decision api-compat -->'
        body = f'Intro.\n\n## Decisions\n\n{entry}\n'
        sources = self.sources(); checked = check(result(API, STORE, DROP, contradictions=[CONFLICT]), sources=sources)
        classified = decisions._report({'value': checked, 'result_ref': 'result-1', 'claim': 'claim-1'},
            sources=sources, session=False, refreshed=[])
        self.assertEqual([item['id'] for item in classified['decisions']['contested']], ['api-compat', 'api-drop'])
        draft = decisions.draft(classified, body, 'Decisions', sources)
        self.assertIn(entry, draft['body']); self.assertIn('decision state-store', draft['body'])
        self.assertNotIn('decision api-drop', draft['body']); self.assertEqual(draft['kept'], ['api-compat'])
