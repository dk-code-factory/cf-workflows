"""Feedback entry and assessment rules over literal captures and memory records.

No repository, helper plan, database, engine, or package staging is constructed.
Only the capture and record ports are substituted; production normalization,
assessment, retained-decision and report validators execute unchanged.
"""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix as _helpers  # noqa: F401 (installed production import path)
from cf_workflows import admission, dk_pr_feedback
from prfix import app, feedback, responses
from prfix.prepare import validation_commands

PR = {'url': 'https://github.com/owner/repo/pull/7', 'number': 7}
OWNER = {'id': 1, 'login': 'owner', 'type': 'User'}
REVIEWER = {'id': 2, 'login': 'reviewer', 'type': 'User'}
BOT = {'id': 4, 'login': 'lint[bot]', 'type': 'Bot'}


def evidence():
    return {'metadata': {'html_url': PR['url'], 'number': 7, 'user': OWNER},
            'viewer': {'id': 1, 'login': 'owner'},
            'comments': [
                {'id': 40, 'user': BOT, 'created_at': '2026-11-25T10:02:00Z',
                 'html_url': PR['url'] + '#issuecomment-40', 'body': 'Use a named constant.'},
                {'id': 41, 'user': REVIEWER, 'created_at': '2026-11-25T10:03:00Z',
                 'html_url': PR['url'] + '#issuecomment-41', 'body': '@bob confirm the release date.'}],
            'reviews': [],
            'inline': [
                {'id': 30, 'user': REVIEWER, 'created_at': '2026-11-25T10:01:00Z',
                 'html_url': PR['url'] + '#discussion_r30', 'in_reply_to_id': None, 'body': 'Rename value.'},
                {'id': 31, 'user': OWNER, 'created_at': '2026-11-25T10:04:00Z',
                 'html_url': PR['url'] + '#discussion_r31', 'in_reply_to_id': 30, 'body': 'Renamed it.'}],
            'threads': [{'id': 'T30', 'isResolved': False,
                         'comments': {'nodes': [{'databaseId': 30}]}}]}


def assessment(view, source='comment:40', **request):
    item = {'id': 'r1', 'excerpt': view.sources[source]['body'], 'addressee': 'author',
            'implementation': 'none', 'response': {'disposition': 'reply'}, **request}
    return {'source': source, 'fingerprint': feedback.View.fingerprint(view.sources[source]), 'requests': [item]}


def all_assessments(view):
    participant = {'disposition': 'no_reply', 'reason': 'addressed_to_participant', 'justification': 'Asked of bob.'}
    return [assessment(view), assessment(view, 'comment:41', addressee='participant', participant='bob',
                                        response=participant), assessment(view, 'inline:30')]


class MemoryRecord:
    """The persisted-read port, containing literal retained assessment records."""
    def __init__(self, values=(), identities=None):
        self.values = copy.deepcopy(values)
        self.identities = identities or {}

    def current(self, source, fingerprint):
        return next((value for value in reversed(self.values)
                     if value['source'] == source and value['fingerprint'] == fingerprint), None)

    def history(self, source):
        return [value for value in self.values if value['source'] == source]

    def identity(self, source):
        return self.identities.get(source)

    def decided(self, source, request_id, implementation):
        return False

    def replies(self, source_key, fingerprint):
        return []

    def recorded(self, reference):
        return False

    def close(self):
        pass


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('feedback rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class EntryRules(RuleCase):
    def test_presets_and_projection_copy_only_declared_entry_values(self):
        inputs = {key: {'value': key} for key in dk_pr_feedback.INPUTS}
        for name in dk_pr_feedback.ENTRIES:
            with self.subTest(name=name):
                preset = dk_pr_feedback.preset(name)
                original = copy.deepcopy(preset)
                preset['tasks'].clear()
                self.assertEqual(dk_pr_feedback.preset(name), original)
                options = dk_pr_feedback.check_options(name, None)
                projected = dk_pr_feedback.workflow_projection(name, inputs, options)
                self.assertEqual(set(projected), set(dk_pr_feedback.ENTRIES[name]['inputs']))
                projected['request']['value'] = 'changed'
                self.assertEqual(inputs['request']['value'], 'request')
        options = dk_pr_feedback.check_options('dk-pr-feedback-reply', {'reply_prompt': admission.REPLY_PROMPT})
        self.assertEqual(options['reply_prompt']['source'], 'invocation')
        self.assertEqual(options['resolve_answered_threads'], {'source': 'default', 'value': True})

    def test_entry_options_reject_unsupported_and_malformed_values(self):
        cases = [
            ('read', {'additional_validation_commands': []}, 'unsupported option'),
            ('reply', {'reply_prompt': 'Be terse.'}, 'custom reply prompt'),
            ('reply', {'reply_prompt': ' '}, 'nonempty'),
            ('reply', {'resolve_answered_threads': 'yes'}, 'boolean'),
            ('reply', [], 'object'),
        ]
        self.assertFalse(dk_pr_feedback.check_options('dk-pr-feedback-reply',
                                                    {'resolve_answered_threads': False})['resolve_answered_threads']['value'])
        for suffix, options, message in cases:
            with self.subTest(suffix=suffix, options=options), self.assertRaisesRegex(admission.AdmissionError, message):
                dk_pr_feedback.check_options('dk-pr-feedback-' + suffix, options)
        with self.assertRaisesRegex(admission.AdmissionError, 'unknown'):
            dk_pr_feedback.check_options('dk-pr-feedback-other', {})

    def test_validation_command_shape_and_size_bounds_match_the_installed_helper(self):
        commands = [['make', 'check'], ['python3', '-m', 'pytest', 'tests/a b.py']]
        checked = validation_commands(commands)
        option = dk_pr_feedback.check_options('dk-pr-feedback-address', {'additional_validation_commands': commands})
        self.assertEqual(option['additional_validation_commands']['value'], checked)
        checked[0].append('changed')
        self.assertEqual(commands[0], ['make', 'check'])
        self.assertEqual(validation_commands([]), [])
        cases = [([[]], 'nonempty argument'), (['make check'], 'nonempty argument'),
                 ([['make', ' ']], 'nonempty argument'), ([['make', '\0']], 'nonempty argument'),
                 ([['make']] * 33, 'at most 32'), ([['make'] * 257], 'nonempty argument'),
                 ([['x' * 70000]], '64 KiB'), ('make check', 'nonempty argument')]
        for value, message in cases:
            with self.subTest(value=str(value)[:80]):
                with self.assertRaisesRegex(ValueError, message):
                    validation_commands(value)
                with self.assertRaisesRegex(admission.AdmissionError, message):
                    dk_pr_feedback.check_options('dk-pr-feedback-address', {'additional_validation_commands': value})
        for command in (['/usr/bin/codex', 'exec'], ['claude', '-p', 'check']):
            with self.subTest(command=command), self.assertRaisesRegex(admission.AdmissionError, 'never launch'):
                dk_pr_feedback.check_options('dk-pr-feedback-address', {'additional_validation_commands': [command]})

    def test_fixed_entry_guards_reject_before_shared_preflight(self):
        cases = [('read', {'invocation': value}, 'invocation', 'preset')
                 for value in ({'options': {'tasks': ['describe-pr']}}, {'prompts': []}, {'skills': []},
                               {'preferences': []})]
        for suffix in ('read', 'address'):
            for action in ('push', 'reply', 'resolve_thread'):
                cases += [(suffix, {'request': {'authorizations': {action: {}}}},
                           'request.authorizations.' + action, 'no remote writes'),
                          (suffix, {'invocation': {'permissions': {action: True}}},
                           'invocation.permissions.' + action, 'not an action')]
        cases += [('reply', {'request': {'authorizations': {'push': {}}}}, 'request.authorizations.push', 'only'),
                  ('reply', {'request': {'authorizations': {'resolve_thread': {}}},
                             'options': {'resolve_answered_threads': False}},
                   'request.authorizations.resolve_thread', 'resolve_answered_threads is false'),
                  ('read', {'request': []}, 'request', 'object'),
                  ('read', {'request': {'authorizations': []}}, 'request.authorizations', 'object'),
                  ('reply', {'invocation': {'permissions': []}}, 'invocation.permissions', 'object')]
        with patch.object(dk_pr_feedback.dk_pr_fix, 'preflight', side_effect=AssertionError('shared preflight reached')):
            for suffix, supplied, path, message in cases:
                arguments = {'request': {}, 'deployment': {}, 'repository': Path('/unit/repository'), 'transport': None}
                arguments.update(supplied)
                with self.subTest(suffix=suffix, path=path):
                    result = dk_pr_feedback.preflight('dk-pr-feedback-' + suffix, **arguments)
                    self.assertEqual(result['error']['path'], path)
                    self.assertIn(message, result['error']['message'])

    def test_plan_requires_exact_preset_occurrences_and_phase(self):
        for name, entry in dk_pr_feedback.ENTRIES.items():
            tasks, stages = [], []
            for index, selector in enumerate(entry['preset']['tasks']):
                if isinstance(selector, str):
                    tasks.append({'id': str(index), 'adapter': selector})
                    stages.append({'kind': 'tasks', 'phase': 'tasks', 'groups': [[str(index)]]})
                else:
                    stages.append({'kind': selector['stage'], 'phase': 'tasks'})
            snapshot = {'plan': {'tasks': tasks, 'stages': stages}}
            self.assertIsNone(dk_pr_feedback._check_plan(name, snapshot))
            for bad_stages in ([], stages + stages, [{**stage, 'phase': 'finalizers'} for stage in stages]):
                with self.subTest(name=name, stages=bad_stages):
                    self.assertEqual(dk_pr_feedback._check_plan(name, {'plan': {'tasks': tasks, 'stages': bad_stages}})[0], 'plan')


class ObservationRules(RuleCase):
    def test_sources_exclude_the_author_and_keep_stable_identity(self):
        view = feedback.View(PR, evidence())
        self.assertEqual(set(view.sources), {'comment:40', 'comment:41', 'inline:30'})
        self.assertEqual(view.sources['inline:30']['thread'], 'T30')
        original = view.sources['comment:40']
        renamed = copy.deepcopy(evidence())
        renamed['comments'][0]['user'] = {**BOT, 'login': 'renamed[bot]'}
        changed = feedback.View(PR, renamed).sources['comment:40']
        self.assertEqual(view.identity(original), view.identity(changed))
        self.assertEqual(view.fingerprint(original), view.fingerprint(changed))
        changed['body'] += ' Please.'
        self.assertNotEqual(view.fingerprint(original), view.fingerprint(changed))

    def test_incomplete_or_ambiguous_discussion_is_rejected(self):
        self.assertEqual(len(feedback.View(PR, evidence()).threads), 1)
        cases = []
        for key in ('comments', 'reviews', 'inline', 'threads'):
            value = evidence()
            del value[key]
            cases.append((key, value, 'incomplete discussion'))
        value = evidence()
        value['threads'] = []
        cases.append(('missing root thread', value, 'no enumerated review thread'))
        value = evidence()
        value['comments'].append(copy.deepcopy(value['comments'][0]))
        cases.append(('duplicate', value, 'duplicate discussion item'))
        value = evidence()
        value['metadata']['number'] = 8
        cases.append(('other PR', value, 'different PR'))
        value = evidence()
        value['inline'][1]['in_reply_to_id'] = 99
        cases.append(('unobserved parent', value, 'unobserved comment'))
        for label, value, message in cases:
            with self.subTest(label), self.assertRaisesRegex(feedback.FeedbackError, message):
                feedback.View(PR, value)


class AssessmentRules(RuleCase):
    def test_schema_identity_fingerprint_and_quotes_are_checked(self):
        view = feedback.View(PR, evidence())
        valid = assessment(view)
        self.assertEqual(feedback.validate(view, valid), valid)
        cases = [({**valid, 'extra': True}, 'exactly source'),
                 ({**valid, 'source': 'comment:999'}, 'no current feedback source'),
                 ({**valid, 'fingerprint': 'stale'}, 'source changed'),
                 ({**valid, 'requests': []}, 'at least one'),
                 ({**valid, 'requests': valid['requests'] * 2}, 'duplicate request ID'),
                 (assessment(view, excerpt='Unobserved request.'), 'not quoted'),
                 (assessment(view, instructed='yes'), 'boolean')]
        for value, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(feedback.FeedbackError, message):
                feedback.validate(view, value)
        foreign = {**view.identity(view.sources['comment:40']), 'author_id': 99}
        with self.assertRaisesRegex(feedback.FeedbackError, 'identity changed'):
            feedback.check(MemoryRecord(identities={'comment:40': feedback.dumps(foreign)}), view, valid)

    def test_bot_style_and_declined_implementation_keep_the_author_reply(self):
        view = feedback.View(PR, evidence())
        for decision in ('none', 'intentional', 'rejected', 'deferred', 'fixed'):
            extra = {'paths': ['code.py']} if decision == 'fixed' else {}
            valid = assessment(view, implementation=decision, category='style', **extra)
            self.assertEqual(feedback.validate(view, valid), valid)
            invalid = copy.deepcopy(valid)
            invalid['requests'][0]['response'] = {'disposition': 'no_reply', 'reason': 'no_author_reply_needed',
                                                 'justification': 'Style suggestion from a bot.'}
            with self.subTest(decision=decision), self.assertRaisesRegex(feedback.FeedbackError, 'concrete author request'):
                feedback.validate(view, invalid)

    def test_participant_exceptions_need_a_sourced_account_and_matching_reason(self):
        view = feedback.View(PR, evidence())
        valid = all_assessments(view)[1]
        self.assertEqual(feedback.validate(view, valid), valid)
        cases = [('participant', 'alice', 'neither mentioned'), ('participant', 'owner', 'someone other'),
                 ('implementation', 'rejected', 'concrete author request'), ('instructed', True, 'concrete author request')]
        for field, value, message in cases:
            invalid = copy.deepcopy(valid)
            invalid['requests'][0][field] = value
            with self.subTest(field=field, value=value), self.assertRaisesRegex(feedback.FeedbackError, message):
                feedback.validate(view, invalid)
        invalid = copy.deepcopy(valid)
        invalid['requests'][0]['response']['reason'] = 'no_author_reply_needed'
        with self.assertRaisesRegex(feedback.FeedbackError, 'reason must be addressed_to_participant'):
            feedback.validate(view, invalid)

    def test_existing_answers_must_be_later_and_in_the_source_location(self):
        view = feedback.View(PR, evidence())
        answer = {'disposition': 'already_answered', 'reply': {'kind': 'inline', 'id': 31}, 'justification': 'Answered.'}
        self.assertEqual(feedback.validate(view, assessment(view, 'inline:30', response=answer))['source'], 'inline:30')
        for source, ident in (('comment:40', 31), ('inline:30', 30), ('inline:30', 99)):
            invalid = {**answer, 'reply': {'kind': 'inline', 'id': ident}}
            with self.subTest(source=source, ident=ident), self.assertRaisesRegex(feedback.FeedbackError, 'later reply'):
                feedback.validate(view, assessment(view, source, response=invalid))

    def test_reassessment_keeps_obligations_and_settled_decisions(self):
        view = feedback.View(PR, evidence())
        settled = assessment(view, implementation='deferred')
        record = MemoryRecord([settled])
        self.assertEqual(feedback.check(record, view, settled), settled)
        with self.assertRaisesRegex(feedback.FeedbackError, 'settled implementation decision'):
            feedback.check(record, view, assessment(view, implementation='fixed', paths=['code.py']))
        edited = evidence()
        edited['comments'][0]['body'] += ' Keep this small.'
        edited_view = feedback.View(PR, edited)
        dropped = assessment(edited_view, excerpt='Use a named constant.', addressee='none', response={
            'disposition': 'no_reply', 'reason': 'no_author_reply_needed', 'justification': 'Edited.'})
        with self.assertRaisesRegex(feedback.FeedbackError, 'drops the response obligation'):
            feedback.check(record, edited_view, dropped)
        self.assertEqual(feedback.check(record, edited_view, assessment(edited_view))['fingerprint'],
                         feedback.View.fingerprint(edited_view.sources['comment:40']))


class ReportRules(RuleCase):
    def check_report(self, values, kind='read', record=None, changes=(), fixes=None):
        provider = Mock(spec=['capture'])
        provider.capture.return_value = evidence()
        task = {'kind': 'inspection' if kind == 'read' else 'fix', 'skill': kind + '-feedback'}
        report = {'deliverables': {'feedback': {'assessments': values}}, 'changes': list(changes)}
        with patch.object(responses, '_record', return_value=record or feedback.Unrecorded()):
            result = responses.check_feedback(Path('/unit/repository'), provider, {'pr': PR}, task, report, fixes)
        provider.capture.assert_called_once_with(PR)
        return result

    def test_read_requires_every_source_once_and_decides_no_implementation(self):
        view = feedback.View(PR, evidence())
        valid = all_assessments(view)
        self.assertEqual(self.check_report(valid)[1], valid)
        cases = [(valid[:-1], 'unassessed: inline:30'), (valid + valid[:1], 'duplicate assessment'),
                 ([assessment(view, implementation='rejected'), *valid[1:]], 'decides no implementation')]
        for values, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(feedback.FeedbackError, message):
                self.check_report(values)
        self.assertEqual(self.check_report([], record=MemoryRecord(valid))[1], [])

    def test_fixed_decisions_cite_changed_or_intact_controlled_paths(self):
        view = feedback.View(PR, evidence())
        valid = all_assessments(view)
        valid[2] = assessment(view, 'inline:30', implementation='fixed', paths=['code.py'])
        self.assertEqual(self.check_report(valid, 'address', changes=[{'path': 'code.py'}])[1], valid)
        fixes = {('inline:30', 'r1'): {'code.py'}}
        self.assertEqual(self.check_report(valid, 'address', record=MemoryRecord(valid), fixes=fixes)[1], valid)
        for paths in (None, ['elsewhere.py'], []):
            invalid = copy.deepcopy(valid)
            if paths is None:
                del invalid[2]['requests'][0]['paths']
            else:
                invalid[2]['requests'][0]['paths'] = paths
            with self.subTest(paths=paths), self.assertRaisesRegex(feedback.FeedbackError, 'must cite paths|paths name'):
                self.check_report(invalid, 'address', changes=[{'path': 'code.py'}])
        with self.assertRaisesRegex(feedback.FeedbackError, 'lost their controlled fix'):
            self.check_report([], 'address', record=MemoryRecord(valid))

    def test_command_results_match_exact_arrays_and_all_exit_successfully(self):
        commands = [['python3', '-c', "print('ok')"], ['make', 'check']]
        plan = {'validation_commands': commands}
        passed = [{'argv': command, 'exit_code': 0} for command in commands]
        def report(results):
            return {'changes': [{'path': 'code.py'}], 'deliverables': {'validation_commands': results}}
        self.assertIsNone(app.check_validation(plan, report(passed)))
        self.assertIsNone(app.check_validation(plan, {'changes': []}))
        self.assertIsNone(app.check_validation({}, {'changes': [{'path': 'code.py'}]}))
        for results, message in ((None, 'each of the 2'), (passed[:1], 'each of the 2'),
                                 ([passed[0], {'argv': ['make', 'test'], 'exit_code': 0}], 'command 2 must run exactly'),
                                 ([passed[0], {'argv': commands[1], 'exit_code': 2}], 'failed with exit code 2'),
                                 ([passed[0], {'argv': commands[1], 'exit_code': True}], 'integer exit_code'),
                                 ([passed[0], {**passed[1], 'extra': 'x'}], 'each of the 2')):
            with self.subTest(message=message), self.assertRaisesRegex(app.ReportContractError, message):
                app.check_validation(plan, report(results))
