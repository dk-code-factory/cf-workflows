"""Real owned original journals/SQL/artifacts; only engine ports are SCRIPTED.

The setup drives analysis before its terminal public observation; it never
asks a current five-output root to accept the old four-output terminal shape.
No controller, provider or public runtime qualification is asserted.
"""
import copy
import hashlib
from pathlib import Path
import shutil
import threading
import time
import unittest
from unittest.mock import patch

from test_issue_disposition_protocol import DispositionProtocol
from test_issue_public_execution import PublicFixture
from cf_workflows import admission, installed_dispatch, installed_issue_alternatives, issue_disposal_observation, recovery
from prfix.core import Ledger, artifact, digest, read_artifact


def _fixture(questionable=1, retry=False):
    class ReaderFixture(DispositionProtocol):
        current_disposal_root = True
        def drive(self):
            from test_issue_public_execution import SCRIPT
            original = SCRIPT['inventory']
            calls = 0
            def inventory(task):
                nonlocal calls
                calls += 1
                if retry and calls == 1:
                    return {}
                value = copy.deepcopy(original(task))
                decision = value['decisions'][0]
                decision['questionable'] = questionable > 0
                if questionable == 2:
                    second = copy.deepcopy(decision)
                    second['id'] += '-second'
                    value['decisions'].append(second)
                return value
            with patch.dict(SCRIPT, {'inventory': inventory}):
                return super().drive()

        def rpc(self, envelope):
            original = super().rpc(envelope)
            def read(*args):
                value = original(*args)
                native = value.get('native_handles', value)
                if native.get('kind') == 'helper-native-handles-v1':
                    template = native['handles'][-1]
                    native['handles'] = native['handles'][:self.native]
                    for i in range(len(native['handles']) + 1, self.native + 1):
                        handle = copy.deepcopy(template)
                        handle.update(run_id=format(200 + i, '032x'), attempt_id=format(100 + i, '032x'),
                            message_owner_attempt_id=format(100 + i, '032x'), agent='agent_' + format(i, '032x'))
                        handle['messages'][0]['message_id'] = format(300 + i, '032x')
                        native['handles'].append(handle)
                return value
            return read
        def dispatch(self):
            # Stop SCRIPTED execution after the original native stage history.
            # The real original start/journal exist, but no terminal result
            # is returned by the engine until the test finishes actual disposal.
            self.engine.pause_after = 3 + 2 * questionable + int(retry)
            result = PublicFixture.dispatch(self)
            self.engine.pause_after = None
            self.assertEqual(result['status'], 'waiting')
            self.assertTrue(self.invoke('alternatives_next')['result']['output']['settled'])
            terminal = self.invoke('alternatives_status', key='terminal')['result']['output']
            return {'analysis': terminal['terminal']}
    return ReaderFixture('runTest')


class PublicDisposalReader(unittest.TestCase):
    def setUp(self):
        self.case = _fixture()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def outputs(self):
        case = self.case
        disposed = case.call('execute')['result']['output']
        case.engine.outputs = {'complete': True, 'ready': False, 'provisional': False,
            'analysis': case.terminal, 'assessment_disposition': disposed}
        return disposed

    def observe(self):
        return installed_dispatch.dispatch(self.case.context, self.case.engine)

    def refused(self):
        # Public dispatch reports validation errors as a blocked/rejected value;
        # a private read may also raise a strict source/ownership failure.
        try:
            result = self.observe()
        except (ValueError, OSError):
            return
        self.assertIn(result['status'], ('blocked', 'rejected'), result)
        self.assertNotEqual(result.get('disposal', {}).get('status'), 'disposed')

    def test_current_fifth_output_joins_original_receipts_and_absence_readonly(self):
        disposed = self.outputs()
        before = self.case.rows()
        with patch.object(self.case.engine, 'start_workflow', side_effect=AssertionError('no restart')):
            result = self.observe()
            self.assertEqual(result['status'], 'complete', result)
            self.assertEqual(result['disposal'], {'status': 'disposed', 'tombstone': disposed['tombstone']})
            self.assertNotIn('qualification', result)
            self.assertEqual(self.observe(), result)
        self.assertEqual(self.case.rows(), before)
        self.assertEqual(self.case.mutations, 1)

    def test_current_root_requires_exact_true_disposal_shape_and_matching_tombstone(self):
        self.outputs()
        original = copy.deepcopy(self.case.engine.outputs)
        changes = (lambda out: out.pop('assessment_disposition'),
            lambda out: out['assessment_disposition'].update(disposed=1),
            lambda out: out['assessment_disposition'].update(disposed=False),
            lambda out: out['assessment_disposition'].update(extra=True),
            lambda out: out['assessment_disposition'].update(tombstone=out['analysis']),
            lambda out: out.update(analysis=out['assessment_disposition']['tombstone']),
            lambda out: out.update(ready=True))
        before = self.case.rows()
        for change in changes:
            self.case.engine.outputs = copy.deepcopy(original)
            change(self.case.engine.outputs)
            with self.subTest(injury=change):
                self.refused()
        self.assertEqual(self.case.rows(), before)

    def test_uncertain_or_missing_canonical_pair_never_completes(self):
        self.outputs()
        case = self.case
        with Ledger(case.repo, case.plan['logical_run'], None) as ledger:
            with ledger.transaction():
                ledger.db.execute("UPDATE operations SET state='uncertain' WHERE kind='issue_alternatives_dispose_finalized'")
        before = case.rows()
        self.refused()
        self.assertEqual(case.rows(), before)

    def test_recreated_scratch_or_tampered_artifact_never_completes(self):
        output = self.outputs()
        case = self.case
        namespace = Path(case.original['issue']['namespace'])
        tombstone = read_artifact(case.repo, output['tombstone'])
        directory = namespace / 'issue-assessments' / tombstone['key']
        directory.mkdir(mode=0o700)
        self.refused()
        directory.rmdir()
        path = namespace / output['tombstone']
        path.write_bytes(path.read_bytes() + b' ')
        self.refused()

    def test_changed_original_attempt_or_root_cannot_adopt_committed_disposal(self):
        self.outputs()
        original = self.case.engine.projection
        def foreign(workflow):
            result = original(workflow)
            result['run_id'] = '8' * 32
            return result
        with patch.object(self.case.engine, 'projection', side_effect=foreign):
            self.refused()

    def test_unclosed_retained_handle_is_refused_even_with_content_addressed_receipt(self):
        self.outputs()
        case = self.case
        from cf_workflows import issue_disposal_observation, issue_assessment_recovery
        namespace = Path(case.original['issue']['namespace'])
        terminal = read_artifact(case.repo, case.terminal)
        bound = issue_assessment_recovery.disposition_binding(namespace, terminal['key'],
            recovery._issue_plan, recovery._issue_identity)
        # Use a new genuine content-addressed receipt in a detached bound value;
        # do not mutate a pinned artifact or bypass the strict native validator.
        changed = copy.deepcopy(bound)
        intent = read_artifact(case.repo, changed['disposition']['intent'])
        receipt = read_artifact(case.repo, intent['receipt'])
        changes = (
            lambda native: native['handles'][0]['messages'][0].update(cleanup_confirmed=False),
            lambda native: native['handles'][0].update(closed=False),
            lambda native: native['handles'].pop(),
            lambda native: native['handles'][0].update(agent='agent_' + 'f' * 32),
            lambda native: native['handles'][0].update(message_owner_attempt_id='f' * 32),
            lambda native: native['handles'][0]['messages'][0].update(status='unknown'),
            lambda native: native.update(finalized=False),
            lambda native: native.update(root_run_id='f' * 32))
        for change in changes:
            current = copy.deepcopy(receipt)
            change(current['result']['output']['native_handles'])
            current_intent = copy.deepcopy(intent)
            current_intent['receipt'] = artifact(case.repo, current)
            changed['disposition']['intent'] = artifact(case.repo, current_intent)
            with self.subTest(injury=change), self.assertRaises(admission.AdmissionError):
                issue_disposal_observation._closed_handles(changed, namespace)

    def test_terminal_associations_refuse_missing_duplicate_extra_and_foreign_sessions(self):
        self.outputs()
        case = self.case
        from cf_workflows import issue_assessment_recovery
        namespace = Path(case.original['issue']['namespace'])
        terminal = read_artifact(case.repo, case.terminal)
        bound = issue_assessment_recovery.disposition_binding(namespace, terminal['key'],
            recovery._issue_plan, recovery._issue_identity)
        accepted = [ref for ref in terminal['operations']
                    if 'agent' in read_artifact(case.repo, read_artifact(case.repo, ref)['request'])['inputs']]
        before = case.rows()
        for injury in ('missing-operation', 'missing-attempt', 'duplicate-operation',
                       'duplicate-attempt', 'extra-association', 'foreign-session', 'claimed-attempt', 'null-complete-attempt', 'missing-attempt-state', 'malformed-attempt-key'):
            current = copy.deepcopy(terminal)
            changed = copy.deepcopy(bound)
            if injury == 'missing-operation': current['operations'].remove(accepted[0])
            elif injury == 'missing-attempt': current['attempts'].pop(0)
            elif injury == 'duplicate-operation': current['operations'].append(accepted[0])
            elif injury == 'duplicate-attempt': current['attempts'].append(current['attempts'][0])
            elif injury == 'extra-association':
                value = read_artifact(case.repo, accepted[0])
                request = read_artifact(case.repo, value['request'])
                request['inputs'].update(agent='agent_' + 'f' * 32, claim='alt-' + 'f' * 40)
                value['operation'] = digest(['unmatched-terminal-association'])
                value['input'] = digest([request['plan'], request['owner'], request['inputs']])
                value['request'] = artifact(case.repo, request)
                value['result']['evidence'] = {'operation': value['operation'], 'input': value['input']}
                reference = artifact(case.repo, value)
                current['operations'].append(reference)
                changed['journal'].append({'id': value['operation'], 'kind': 'alternatives_accept',
                    'state': 'complete', 'input': value['input'], 'result': reference})
            else:
                attempt = read_artifact(case.repo, current['attempts'][0])
                if injury == 'missing-attempt-state': attempt.pop('state')
                elif injury == 'malformed-attempt-key': attempt['operation'] = []
                elif injury == 'claimed-attempt': attempt['state'] = 'claimed'
                elif injury == 'null-complete-attempt': attempt.update(session=None, result=None)
                else: attempt['session'] = 'agent_' + 'f' * 32
                current['attempts'][0] = artifact(case.repo, attempt)
            changed['disposition']['inputs']['terminal'] = artifact(case.repo, current)
            with self.subTest(injury=injury), self.assertRaises(admission.AdmissionError):
                issue_disposal_observation._closed_handles(changed, namespace)
        self.assertEqual(case.rows(), before)
        self.assertEqual(case.mutations, 1)

    def test_distinct_unmatched_attempts_cannot_reuse_session_or_null_retry_state(self):
        self.outputs()
        case = self.case
        from cf_workflows import issue_assessment_recovery
        namespace = Path(case.original['issue']['namespace'])
        terminal = read_artifact(case.repo, case.terminal)
        bound = issue_assessment_recovery.disposition_binding(namespace, terminal['key'],
            recovery._issue_plan, recovery._issue_identity)
        issue_disposal_observation._closed_handles(bound, namespace)
        before = case.rows()
        for state in ('complete', 'superseded'):
            current = copy.deepcopy(terminal)
            extra = read_artifact(case.repo, current['attempts'][0])
            extra['operation'] = 'alt-' + 'f' * 40
            extra['reference'] = extra['key'] + '@' + extra['operation']
            extra['seq'] += 100
            if state == 'superseded': extra.update(state=state, session=None, result=None)
            current['attempts'].append(artifact(case.repo, extra))
            changed = copy.deepcopy(bound)
            changed['disposition']['inputs']['terminal'] = artifact(case.repo, current)
            with self.subTest(extra_state=state), self.assertRaisesRegex(admission.AdmissionError,
                    'terminal attempt has no committed claim'):
                issue_disposal_observation._closed_handles(changed, namespace)
        self.assertEqual(case.rows(), before)
        self.assertEqual(case.mutations, 1)

    def test_other_plan_owner_or_occurrence_acceptance_is_not_required(self):
        self.outputs()
        case = self.case
        from cf_workflows import issue_assessment_recovery
        namespace = Path(case.original['issue']['namespace'])
        terminal = read_artifact(case.repo, case.terminal)
        bound = issue_assessment_recovery.disposition_binding(namespace, terminal['key'],
            recovery._issue_plan, recovery._issue_identity)
        [source] = [row for row in bound['journal'] if row['kind'] == 'alternatives_accept'][:1]
        before = case.rows()
        for field in ('plan', 'owner', 'task'):
            value = read_artifact(case.repo, source['result'])
            request = read_artifact(case.repo, value['request'])
            if field == 'task': request['inputs']['task'] = 'other-occurrence'
            else: request[field] = 'f' * 64
            value['operation'] = digest(['other-scope-acceptance', field])
            value['input'] = digest([request['plan'], request['owner'], request['inputs']])
            value['request'] = artifact(case.repo, request)
            value['result']['evidence'] = {'operation': value['operation'], 'input': value['input']}
            changed = copy.deepcopy(bound)
            changed['journal'].append({'id': value['operation'], 'kind': 'alternatives_accept',
                'state': 'complete', 'input': value['input'], 'result': artifact(case.repo, value)})
            with self.subTest(other_scope=field):
                issue_disposal_observation._closed_handles(changed, namespace)
        self.assertEqual(case.rows(), before)
        self.assertEqual(case.mutations, 1)

    def test_additional_closed_native_history_keeps_original_subset_contract(self):
        self.outputs()
        case = self.case
        from cf_workflows import issue_assessment_recovery
        namespace = Path(case.original['issue']['namespace'])
        terminal = read_artifact(case.repo, case.terminal)
        bound = issue_assessment_recovery.disposition_binding(namespace, terminal['key'],
            recovery._issue_plan, recovery._issue_identity)
        changed = copy.deepcopy(bound)
        intent = read_artifact(case.repo, changed['disposition']['intent'])
        receipt = read_artifact(case.repo, intent['receipt'])
        original = copy.deepcopy(receipt)
        before = case.rows()
        for status in ('succeeded', 'failed', 'canceled', 'skipped'):
            receipt = copy.deepcopy(original)
            handles = receipt['result']['output']['native_handles']['handles']
            extra = copy.deepcopy(handles[-1])
            extra.update(run_id='f' * 32, attempt_id='f' * 32, message_owner_attempt_id='f' * 32,
                         agent='agent_' + 'f' * 32, attempt_status=status)
            extra['messages'][0].update(message_id='f' * 32, status=status,
                generation=1 if status == 'succeeded' else 0,
                session_fingerprint='2' * 64 if status == 'succeeded' else '')
            if status == 'skipped': extra.update(worker_present=False, messages=[])
            handles.append(extra)
            intent['receipt'] = artifact(case.repo, receipt)
            changed['disposition']['intent'] = artifact(case.repo, intent)
            with self.subTest(native_history=status):
                issue_disposal_observation._closed_handles(changed, namespace)
        self.assertEqual(case.rows(), before)
        self.assertEqual(case.mutations, 1)

    def test_wrong_saved_disposal_attempt_input_is_not_a_complete_receipt(self):
        self.outputs()
        case = self.case
        with Ledger(case.repo, case.plan['logical_run'], None) as ledger:
            with ledger.transaction():
                ledger.db.execute("UPDATE operations SET input=? WHERE kind='issue_alternatives_dispose_finalized'", ('f' * 64,))
        before = case.rows()
        self.refused()
        self.assertEqual(case.rows(), before)

    def test_authorized_absence_restore_retains_disposed_observation_without_resend(self):
        disposed = self.outputs()
        case = self.case
        backup = case.base / 'reader-disposed-backup'
        recovery.backup(case.state, backup, install=case.install)
        shutil.rmtree(case.state)
        recovery.restore(backup, case.state, install=case.install)
        with patch.object(case.engine, 'start_workflow', side_effect=AssertionError('no restart')):
            result = self.observe()
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual(result['disposal'], {'status': 'disposed', 'tombstone': disposed['tombstone']})
        self.assertNotIn('qualification', result)

    def test_elapsed_original_end_cannot_publish_an_otherwise_valid_disposal(self):
        self.outputs()
        case = self.case
        result = self.observe()
        transport = installed_issue_alternatives.IssueAlternativesTransport(case.context, case.engine,
            roots={'repository': case.repo, 'cf-workflows': case.install}, install=case.install)
        scope = transport.context['scope']
        transport.context.update(package_digest=scope['original_digest'], host_digest=scope['host_digest'])
        end = time.monotonic_ns() + 500_000_000
        transport._caller_deadline = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
            'end_ns': end, 'scope': copy.deepcopy(scope)}
        original = issue_disposal_observation._closed_handles
        def expire(*args):
            original(*args)
            while (remaining := end - time.monotonic_ns()) > 0:
                threading.Event().wait(remaining / 1_000_000_000)
        before = case.rows()
        with patch.object(issue_disposal_observation, '_closed_handles', side_effect=expire):
            with self.assertRaisesRegex(admission.AdmissionError, 'caller end elapsed'):
                issue_disposal_observation.observe(transport, case.original['workflow'], result)
        self.assertEqual(case.rows(), before)


class PublicDisposalSessionHistory(unittest.TestCase):
    def complete(self, questionable, retry=False):
        self.case = _fixture(questionable, retry)
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        expected = 3 + 2 * questionable + int(retry)
        terminal = read_artifact(self.case.repo, self.case.terminal)
        self.assertEqual(self.case.native, expected)
        self.assertEqual(len(terminal['attempts']), expected)
        if retry:
            self.assertTrue(any(read_artifact(self.case.repo, ref)['state'] == 'superseded'
                                for ref in terminal['attempts']))
        disposed = PublicDisposalReader.outputs(self)
        before = self.case.rows()
        with patch.object(self.case.engine, 'start_workflow', side_effect=AssertionError('no restart')):
            result = installed_dispatch.dispatch(self.case.context, self.case.engine)
            self.assertEqual(result['status'], 'complete', result)
            self.assertEqual(result['disposal'], {'status': 'disposed', 'tombstone': disposed['tombstone']})
            self.assertEqual(installed_dispatch.dispatch(self.case.context, self.case.engine), result)
        self.assertEqual(self.case.rows(), before)
        self.assertEqual(self.case.mutations, 1)

    def test_three_sessions_without_questionable_decisions_dispose_and_replay(self):
        self.complete(0)

    def test_seven_sessions_for_two_questionable_decisions_dispose_and_replay(self):
        self.complete(2)

    def test_superseded_retry_cannot_omit_its_committed_acceptance(self):
        self.complete(1, retry=True)
        case = self.case
        from cf_workflows import issue_assessment_recovery
        namespace = Path(case.original['issue']['namespace'])
        terminal = read_artifact(case.repo, case.terminal)
        bound = issue_assessment_recovery.disposition_binding(namespace, terminal['key'],
            recovery._issue_plan, recovery._issue_identity)
        superseded = [read_artifact(case.repo, ref) for ref in terminal['attempts']
                      if read_artifact(case.repo, ref)['state'] == 'superseded']
        self.assertEqual(len(superseded), 1)
        self.assertIsNone(superseded[0]['session'])
        self.assertIsNone(superseded[0]['result'])
        omitted = [ref for ref in terminal['operations']
                   if read_artifact(case.repo, read_artifact(case.repo, ref)['request'])['inputs'].get('claim')
                   == superseded[0]['operation'] and
                   read_artifact(case.repo, ref)['result']['output'].get('accepted') is True]
        self.assertEqual(len(omitted), 1)
        self.assertIn(omitted[0], [row['result'] for row in bound['journal'] if row['state'] == 'complete'])
        issue_disposal_observation._closed_handles(bound, namespace)
        terminal['operations'].remove(omitted[0])
        changed = copy.deepcopy(bound)
        changed['disposition']['inputs']['terminal'] = artifact(case.repo, terminal)
        before = case.rows()
        with self.assertRaisesRegex(admission.AdmissionError, 'accepted terminal operation is missing'):
            issue_disposal_observation._closed_handles(changed, namespace)
        self.assertEqual(case.rows(), before)
        self.assertEqual(case.mutations, 1)

    def test_superseded_inventory_retry_retains_six_sessions_and_replays(self):
        self.complete(1, retry=True)


class HistoricalPublicDisposalReader(unittest.TestCase):
    def test_historical_disposal_sources_need_no_git_objects_or_network(self):
        from cf_workflows import dk_pr_fix, package
        from tests.issue_historical_source import authored_two_step, unregistered_disposal
        from tests.issue_public_reader_source import historical_source
        from prfix import issue_alternatives as issue
        before = issue.handle
        @authored_two_step
        def two_step():
            self.assertEqual(hashlib.sha256((package.ROOT /
                'workflows/helpers/prfix/issue_finalization_commit.py').read_bytes()).hexdigest(),
                '819b6e8c79d50dcaf5f81eba42ee763ab0ad8465bdd8b4825bdc257e807130b5')
            self.assertEqual(dk_pr_fix.INSTALL, package.ROOT)
        with patch('subprocess.Popen', side_effect=AssertionError('subprocess unavailable')), \
                patch('socket.socket', side_effect=AssertionError('network unavailable')), \
                patch('socket.create_connection', side_effect=AssertionError('network unavailable')):
            with historical_source() as original:
                self.assertEqual(hashlib.sha256((original /
                    'workflows/issue-alternatives-repository.yml').read_bytes()).hexdigest(),
                    'f84074c7860c5c66d92a8d8f790e6b17da3241bb70eee4bd135693c19e7d6876')
            two_step()
            with unregistered_disposal():
                self.assertIsNot(issue.handle, before)
        self.assertIs(issue.handle, before)

    def test_exact_original_four_output_contract_is_preserved_independently(self):
        # Retain a real original I3 package; do not omit the fifth output from
        # the current authored root or let an old recipe activate disposal.
        case = PublicFixture('runTest')
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.assertEqual(hashlib.sha256((case.install / 'workflows/issue-alternatives-repository.yml').read_bytes()).hexdigest(),
            'f84074c7860c5c66d92a8d8f790e6b17da3241bb70eee4bd135693c19e7d6876')
        result = case.dispatch()
        self.assertEqual(result['status'], 'complete', result)
        self.assertNotIn('assessment_disposition', result)
        self.assertEqual(result['disposal']['status'], 'held')
        self.assertNotIn('qualification', result)
        case.engine.outputs['assessment_disposition'] = {'disposed': True, 'tombstone': case.engine.outputs['analysis']}
        refused = case.dispatch()
        self.assertIn(refused['status'], ('blocked', 'rejected'), refused)
