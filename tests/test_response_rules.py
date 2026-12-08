"""Response-stage rules over literal captured feedback and memory record ports.

The integration suite retains actual records and publication recovery. These
units call the production responder validators and proposal rules directly.
"""
import copy
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import dk_pr_fix as _helpers  # noqa: F401 (installed production import path)
from cf_workflows import admission
from prfix import feedback, publishing, responses, prepare as compiler

PR = {'url': 'https://github.com/o/r/pull/7', 'number': 7}
OWNER = {'id': 11, 'login': 'maintainer', 'type': 'User'}
REVIEWER = {'id': 2, 'login': 'reviewer', 'type': 'User'}
BOT = {'id': 4, 'login': 'lint[bot]', 'type': 'Bot'}
SNAPSHOT = {'head': 'a' * 40, 'target': 'b' * 40, 'local_head': 'a' * 40,
            'identities': {'current': True}}


def evidence():
    return {'metadata': {'html_url': PR['url'], 'number': 7, 'user': OWNER},
            'viewer': {'id': 11, 'login': 'maintainer'}, 'reviews': [],
            'comments': [
                {'id': 40, 'user': BOT, 'created_at': '2026-11-25T10:02:00Z',
                 'html_url': PR['url'] + '#issuecomment-40', 'body': 'Use a named constant.'},
                {'id': 41, 'user': REVIEWER, 'created_at': '2026-11-25T10:03:00Z',
                 'html_url': PR['url'] + '#issuecomment-41', 'body': '@bob confirm the release date.'}],
            'inline': [{'id': 30, 'user': REVIEWER, 'created_at': '2026-11-25T10:01:00Z',
                        'html_url': PR['url'] + '#discussion_r30', 'in_reply_to_id': None, 'body': 'Rename value.'}],
            'threads': [{'id': 'T30', 'isResolved': False, 'comments': {'nodes': [{'databaseId': 30}]}}]}


def assessment(view, key, **values):
    request = {'id': 'r1', 'excerpt': view.sources[key]['body'], 'addressee': 'author',
               'implementation': 'none', 'response': {'disposition': 'reply'}, **values}
    return {'source': key, 'fingerprint': feedback.View.fingerprint(view.sources[key]), 'requests': [request]}


def drafts(view):
    return {'assessments': [
        assessment(view, 'inline:30', implementation='fixed'),
        assessment(view, 'comment:40', implementation='rejected', category='style'),
        assessment(view, 'comment:41', addressee='participant', participant='bob', response={
            'disposition': 'no_reply', 'reason': 'addressed_to_participant', 'justification': 'Asked of bob.'})],
        'replies': [{'source': 'inline:30', 'body': 'Renamed to count.'},
                    {'source': 'comment:40', 'body': 'Kept the protocol version.'}]}


class MemoryRecord:
    """Only the read port used during validation, with no assess/write API."""
    def __init__(self, values=()):
        self.values = copy.deepcopy(list(values))

    def current(self, source, fingerprint):
        return next((value for value in reversed(self.values)
                     if value['source'] == source and value['fingerprint'] == fingerprint), None)

    def history(self, source):
        return [value for value in self.values if value['source'] == source]

    def identity(self, source):
        return None

    def decided(self, source, request_id, implementation):
        return False

    def replies(self, source, fingerprint):
        return []

    def recorded(self, reference):
        return False

    def close(self):
        pass


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            boundary = patch(target, side_effect=AssertionError('response rule attempted I/O: ' + target))
            boundary.start()
            self.addCleanup(boundary.stop)


class ReportRules(RuleCase):
    def accept(self, value, record=None):
        provider = Mock(spec=['capture'])
        provider.capture.return_value = evidence()
        with patch.object(responses, '_record', return_value=record or MemoryRecord()):
            accepted = responses.accept(Path('/unit/repository'), provider, {'pr': PR},
                                        {'deliverables': {'feedback': value}})
        provider.capture.assert_called_once_with(PR)
        return accepted

    def test_responder_must_assess_everything_and_draft_every_owed_reply(self):
        view = feedback.View(PR, evidence())
        valid = drafts(view)
        self.assertEqual(self.accept(valid)[1], valid['assessments'])
        missing = copy.deepcopy(valid)
        missing['assessments'].pop()
        undrafted = copy.deepcopy(valid)
        undrafted['replies'].pop()
        declined = copy.deepcopy(valid)
        declined['assessments'][1]['requests'][0]['response'] = {
            'disposition': 'no_reply', 'reason': 'no_author_reply_needed', 'justification': 'Bot noise.'}
        unknown = copy.deepcopy(valid)
        unknown['replies'].append({'source': 'comment:999', 'body': 'Done.'})
        for value, message in ((missing, 'unassessed: comment:41'),
                               (undrafted, 'drafted no reply for: comment:40'),
                               (declined, 'concrete author request needs a reply'),
                               (unknown, 'no current feedback source: comment:999')):
            with self.subTest(message=message), self.assertRaisesRegex(feedback.FeedbackError, message):
                self.accept(value)

    def test_rejected_reports_retain_nothing_and_bind_no_same_session_correction(self):
        view = feedback.View(PR, evidence())
        record = MemoryRecord()
        missing = drafts(view)
        missing['assessments'].pop()
        with self.assertRaisesRegex(feedback.FeedbackError, 'unassessed: comment:41'):
            self.accept(missing, record)
        self.assertEqual(record.values, [])
        corrected = drafts(view)
        corrected['assessments'][0]['requests'][0]['implementation'] = 'rejected'
        corrected['replies'][0]['body'] = 'Kept value: it is a public field.'
        self.assertEqual(self.accept(corrected, record)[1], corrected['assessments'])
        self.assertEqual(record.values, [])

    def test_draft_envelope_has_only_assessments_and_unique_sourced_nonempty_replies(self):
        valid = drafts(feedback.View(PR, evidence()))
        self.assertEqual(responses.drafts({'deliverables': {'feedback': valid}}),
                         (valid['assessments'], {reply['source']: reply['body'] for reply in valid['replies']}))
        cases = [({}, 'exactly assessments and replies'),
                 ({**valid, 'extra': []}, 'exactly assessments and replies'),
                 ({**valid, 'assessments': {}}, 'must be arrays'),
                 ({**valid, 'replies': valid['replies'] * 2}, 'duplicate drafted reply'),
                 ({**valid, 'replies': [{'source': 'inline:30', 'body': ' '}]}, 'requires nonempty text'),
                 ({**valid, 'replies': [{'source': 'inline:30', 'body': 'Done.', 'extra': True}]}, 'exactly source and body')]
        for value, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(feedback.FeedbackError, message):
                responses.drafts({'deliverables': {'feedback': value}})


class AuthorityRules(RuleCase):
    def test_response_actions_need_both_boolean_permission_and_explicit_grant(self):
        for action, field in (('reply', 'reply_to_feedback'), ('resolve_thread', 'resolve_threads')):
            for enabled, granted in ((False, False), (False, True), (True, False), (True, True), (1, True)):
                plan = {'options': {'permissions': {field: enabled}}, 'authorizations': {action: {}} if granted else {}}
                with self.subTest(action=action, enabled=enabled, granted=granted):
                    self.assertEqual(responses.permissions(plan)[action]['effective'], enabled is True and granted)

    def test_denied_reply_authority_blocks_without_claiming_completion(self):
        view = feedback.View(PR, evidence())
        record = MemoryRecord(drafts(view)['assessments'])
        for enabled, granted in ((False, True), (True, False), (True, True)):
            plan = {'options': {'permissions': {'reply_to_feedback': enabled}},
                    'authorizations': {'reply': {}} if granted else {}}
            status = feedback.stage(record, view, responses.permissions(plan))
            with self.subTest(enabled=enabled, granted=granted):
                self.assertEqual(status['status'], 'pending' if enabled and granted else 'blocked')
                self.assertEqual(status['replies_needed'], ['comment:40', 'inline:30'])
                self.assertEqual(status['unanswered'][0]['reason'], 'addressed_to_participant')


class ProposalRules(RuleCase):
    def test_a_prefix_link_is_not_the_source_link_and_the_exact_link_is_added(self):
        captured = evidence()
        view = feedback.View(PR, captured)
        url = PR['url'] + '#issuecomment-40'
        self.assertFalse(feedback.links('see ' + url + '1', url))
        self.assertTrue(feedback.links('see ' + url + '.', url))
        plan = {'logical_run': 'unit'}
        supplied = 'Kept the literal; see ' + url + '1 for the protocol.'
        proposal = responses._reply(plan, SNAPSHOT, captured, view, 'comment:40', supplied, 'report1')
        self.assertEqual(proposal['payload']['body'], url + '\n\n' + supplied)
        self.assertEqual(proposal['kind'], 'reply')
        linked = 'Kept it; see ' + url + '.'
        self.assertEqual(responses._reply(plan, SNAPSHOT, captured, view, 'comment:40', linked, 'report1')
                         ['payload']['body'], linked)

    def test_follow_up_inline_sources_reply_at_the_thread_root(self):
        captured = evidence()
        root = captured['inline'][0]
        captured['inline'].append({**copy.deepcopy(root), 'id': 31, 'in_reply_to_id': 30,
                                    'created_at': '2026-11-25T10:04:00Z'})
        root.update(user=OWNER, body='Which name?')
        proposal = responses._reply({'logical_run': 'unit'}, SNAPSHOT, captured, feedback.View(PR, captured),
                                    'inline:31', 'Renamed to count.', 'report1')
        self.assertEqual(proposal['payload'], {'body': 'Renamed to count.', 'comment_id': 30})
        self.assertEqual(proposal['kind'], 'reply_inline')
        self.assertEqual(proposal['source']['id'], 31)

    def test_proposal_identity_uses_the_body_version_while_dispatch_pins_raw_evidence(self):
        captured = evidence()
        first = responses._reply({'logical_run': 'unit'}, SNAPSHOT, captured, feedback.View(PR, captured),
                                 'comment:40', 'Kept it.', 'report1')
        reacted = copy.deepcopy(captured)
        reacted['comments'][0]['reactions'] = {'total_count': 1, '+1': 1}
        second = responses._reply({'logical_run': 'unit'}, SNAPSHOT, reacted, feedback.View(PR, reacted),
                                  'comment:40', 'Kept it.', 'report2')
        self.assertEqual(first['id'], second['id'])
        self.assertEqual(first['source']['version'], second['source']['version'])
        self.assertNotEqual(first['source']['fingerprint'], second['source']['fingerprint'])
        saved = {'id': 'original1', 'state': 'pending', 'intent': first}
        with patch.object(responses, '_intents', return_value=iter([saved])):
            self.assertEqual(responses._dispatched(object(), {}, second['source'])['id'], 'original1')
        edited = copy.deepcopy(second['source'])
        edited['version'] = 'new-body'
        with patch.object(responses, '_intents', return_value=iter([saved])):
            self.assertIsNone(responses._dispatched(object(), {}, edited))


class SelectionRules(RuleCase):
    def test_unselected_or_empty_plans_never_claim_settlement_or_observe_feedback(self):
        root, provider, ledger = Path('/unit/repository'), Mock(spec=[]), Mock(spec=[])
        for tasks in ([], [{'id': 'review', 'kind': 'review'}]):
            plan = {'mode': 'fix', 'tasks': tasks, 'stages': []}
            status = responses.status(root, provider, ledger, plan)
            self.assertEqual((status['selected'], status['status'], status['settled']), (False, 'not_selected', False))
            self.assertTrue(status['blockers'])
            self.assertEqual(responses.proposals(root, provider, ledger, plan, SNAPSHOT),
                             {'items': [], 'reconcile': [], 'blockers': []})
            # The snapshot is the publication layer's read port; selection and
            # response listing below it remain the actual production rules.
            with patch('prfix.app._snapshot', return_value=SNAPSHOT):
                self.assertEqual(publishing.publication_list(root, provider, ledger, plan, {'kind': 'responses'})['items'], [])

    def test_stage_shape_has_one_shared_responder_for_all_response_stages(self):
        task = {'id': 'reply1', 'kind': 'reply'}
        plan = {'tasks': [task], 'stages': [{'kind': 'responses', 'task': 'reply1'},
                                           {'kind': 'responses', 'task': 'reply1'}]}
        self.assertIs(responses.responder(plan), task)
        for tasks, stages in (([task, {**task, 'id': 'reply2'}], plan['stages']),
                              ([task], []), ([], plan['stages']),
                              ([task], [{'kind': 'responses', 'task': 'other'}])):
            with self.subTest(tasks=tasks, stages=stages), self.assertRaisesRegex(ValueError, 'exactly one shared responder'):
                responses.responder({'tasks': tasks, 'stages': stages})

    def test_admission_rejects_a_plain_responder_task(self):
        self.assertLess(admission.DEFAULTS['tasks'].index({'stage': 'responses'}),
                        admission.DEFAULTS['tasks'].index({'stage': 'reviews'}))
        adapters = {name: admission.check_adapter(name, value, name) for name, value in admission.BASELINE_ADAPTERS.items()}
        roles = {role: {'sha256': '0' * 64} for role in admission.ADMITTED_ROLES}
        def plan(selection):
            options = {'tasks': {'value': selection, 'source': 'default'},
                       'finalizers': {'value': [], 'source': 'default'}, 'reviewers': {'value': [], 'source': 'default'}}
            return admission.build_plan(options, adapters, roles, {}, {}, {'default': 'default'})
        self.assertEqual(plan([{'stage': 'responses'}])[0][0]['kind'], 'reply')
        with self.assertRaisesRegex(admission.AdmissionError, 'only inside the response stage'):
            plan(['reply-feedback'])

    def test_installed_compiler_rejects_a_plain_responder_task(self):
        definitions = {role: b'fixture' for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
        adapters = {'reply-feedback': {'kind': 'reply', 'assignment': 'Reply to the feedback.'}}
        def compile_selection(selection):
            return compiler.prepare(Path('/unit/repository'), {'pr': PR['url'], 'instructions': 'Reply.'},
                                    {'tasks': selection, 'finalizers': [], 'adapters': adapters}, 'exec-unit',
                                    Mock(spec=[]), definitions=definitions)
        source_read = Mock(side_effect=RuntimeError('reached-source-reader'))
        with patch.object(Path, 'resolve', lambda path, *args, **kwargs: path), \
                patch.object(compiler, 'state_directory', return_value=Path('/unit/state')), \
                patch.object(compiler, 'Ledger', return_value=Mock(spec=['close'])), \
                patch.object(compiler, '_helper_manifest', source_read):
            with self.assertRaisesRegex(ValueError, 'only inside the response stage'):
                compile_selection(['reply-feedback'])
            source_read.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, '^reached-source-reader$'):
                compile_selection([{'stage': 'responses'}])
            source_read.assert_called_once()
