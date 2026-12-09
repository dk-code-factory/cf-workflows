"""Original app/native/audience/SQL transactions with SCRIPTED service responses.

No validator callback is replaced: native_accept produces the actual original
claim/submission/accepted rows and publishing checks them independently. This
does not establish live GitHub, model, engine or installed-host conformance.
"""
import copy
import time
from unittest.mock import patch

from test_dk_pr_review_findings import Fixture
import action
from test_dk_pr_review import AGENTS
from test_dk_pr_fix_drafting import draft
from test_repository_issue_capture import Provider
from test_repository_issue_subject import GRANT
import test_repository_issue_drafting_prepare as compiler
from prfix import repository_issue as issue
from prfix.core import Ledger, atomic_json, digest, read_artifact, state_directory


class Service(Provider):
    def __init__(self, host='github.com'):
        super().__init__()
        self.host = host
        self.existing['html_url'] = f'https://{host}/owner/repo/issues/7'
        self.issues = []
        self.writes = []
        self.lose_after = False
        self.lose_before = False
        self.read_only = False
        self.after_effect = None

    def pages(self, path):
        if path == 'repos/owner/repo/issues?state=all&creator=actual-user&per_page=100':
            self.calls.append(('GET', path))
            return copy.deepcopy(self.issues)
        return super().pages(path)

    def request(self, method, path, payload=None):
        if method == 'GET':
            if path.startswith('repos/owner/repo/issues/'):
                self.calls.append((method, path))
                number = int(path.rsplit('/', 1)[1])
                return copy.deepcopy(next(row for row in self.issues if row['number'] == number))
            return super().request(method, path, payload)
        if self.read_only:
            raise AssertionError('SCRIPTED read-only source attempted a write')
        if self.lose_before:
            self.writes.append((method, path, copy.deepcopy(payload)))
            raise OSError('SCRIPTED lost response before actual effect')
        if method == 'POST' and path == 'repos/owner/repo/issues':
            value = copy.deepcopy(self.existing)
            value.update(id=7100 + len(self.issues), number=100 + len(self.issues),
                         html_url=f'https://{self.host}/owner/repo/issues/' + str(100 + len(self.issues)))
            self.issues.append(value)
        elif method == 'PATCH' and path.startswith('repos/owner/repo/issues/'):
            value = next(row for row in self.issues if row['number'] == int(path.rsplit('/', 1)[1]))
        else:
            raise AssertionError(('unconfigured write', method, path))
        self.writes.append((method, path, copy.deepcopy(payload)))
        for key, item in payload.items():
            if key == 'labels':
                value[key] = [{'name': name} for name in item]
            elif key == 'assignees':
                value[key] = [{'id': 41, 'login': login} for login in item]
            else:
                value[key] = copy.deepcopy(item)
        value['updated_at'] = '2026-12-08T01:00:00Z'
        if self.after_effect:
            self.after_effect(value)
        if self.lose_after:
            raise OSError('SCRIPTED lost response after actual effect')
        return copy.deepcopy(value)


class RepositoryIssuePublication(Fixture):
    def world(self, *, update=False, metadata=None, authorize=True, existing=None, default_provider=False):
        compiler.RepositoryIssueCompiler.template(self)
        self.default_provider = default_provider
        self.github = Service('ghe.example.com' if default_provider else 'github.com')
        if update:
            self.github.issues.append({**copy.deepcopy(self.github.existing), **copy.deepcopy(existing or {})})
        controls = compiler.RepositoryIssueCompiler.controls(self)
        action_name = 'edit_issue' if update else 'create_issue'
        controls['permissions'] = {action_name: True}
        options = controls['settings']['drafting']['dk-issue']
        if update:
            options['issue'] = 7
        if metadata is not None:
            options['metadata'] = metadata
        request = compiler.RepositoryIssueCompiler.request(self, logical_run='public_issue',
            repository=f'{self.github.host}/owner/repo')
        if authorize:
            request['authorizations'] = {action_name: copy.deepcopy(GRANT)}
        self.controls = controls
        if default_provider:
            state_directory(self.root, create=True)
            from prfix.core import artifact
            envelope = self.envelope('prepare', {'snapshot': artifact(self.root, request), 'controls': controls},
                                     caller_end=time.monotonic_ns() + 5_000_000_000)
            prepared = action.handle('prepare', envelope, self.root)['result']['output']
        else:
            prepared = issue.prepare_issue(self.root, self.github, request, controls, 'e' * 64)
        self.reference = prepared['plan']
        self.plan = read_artifact(self.root, self.reference)
        self.task_id = self.plan['tasks'][0]['id']
        self.request_reference = 'requests/' + digest(self.plan['target']['request']) + '.json'
        staged = state_directory(self.root) / self.request_reference
        staged.parent.mkdir(exist_ok=True)
        atomic_json(staged, self.plan['target']['request'])
        return self.plan

    def envelope(self, operation, inputs, *, key=None, phase='execute', checkpoint=None, caller_end=None):
        envelope = {'protocol': 'action-v1', 'phase': phase,
            'context': {'operation_key': key or operation, 'execution_fingerprint': 'e' * 64}, 'input': inputs}
        if checkpoint is not None:
            envelope['checkpoint'] = {'result': checkpoint}
        if caller_end is not None:
            context = envelope['context']
            context.update(run_id='a' * 32, job_id=operation, step_id='action', iteration=0,
                           attempt_id='original-attempt', attempt=1, generation=1)
            owner = {'run_id': context['run_id'], 'generation': 1}
            envelope['runtime_owner'] = owner
            envelope['caller_deadline'] = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
                'end_ns': caller_end, 'scope': {'phase': phase, 'context': {key: value for key, value in context.items()
                    if key != 'execution_fingerprint'}, 'runtime_owner': owner}}
        return envelope

    def invoke(self, operation, payload=None, *, key=None, phase='execute', checkpoint=None, caller_end=None):
        envelope = self.envelope(operation, {'plan': self.reference, **(payload or {})}, key=key,
                                 phase=phase, checkpoint=checkpoint, caller_end=caller_end)
        return action.handle(operation, envelope, self.root, None if self.default_provider else self.github)

    def command(self, root, argv, data=None, **limits):
        from prfix.core import canonical
        self.assertEqual(root, self.root)
        self.assertEqual(argv[:3], ['gh', 'api', '--hostname'])
        self.assertEqual(argv[3], self.github.host)
        self.assertTrue(limits['export_deadline'])
        method, path = argv[5:7]
        if method == 'GET' and ('?per_page=' in path or '&per_page=' in path):
            self.assertTrue(path.endswith('&page=1'), path)
            value = self.github.pages(path.removesuffix('&page=1'))
        else:
            import json
            value = self.github.request(method, path, json.loads(data) if data is not None else None)
        raw = canonical(value)
        return b'HTTP/2 200 OK\r\n\r\n' + raw if '--include' in argv else raw

    def deliver_native(self, claimed, report, *, agent, publication='', key='native'):
        return self.invoke('native_accept', {'claim': claimed['claim'], 'mode': 'initial', 'round': 0,
            'publication': publication, 'results': {'initial': {'status': 'succeeded', 'output': {
                'agent': agent, 'report': report, 'status': 'succeeded'}},
                'retry': {'status': 'skipped'}, 'checklist': {'status': 'skipped'}}}, key=key)['result']

    def drafted(self):
        claimed = self.invoke('claim', {'task': self.task_id})['result']['output']
        report = self.report(deliverables={'draft': draft('Request the missing test',
            '## Problem\n\nA test is missing.\n\n## Expected behavior\n\nThe missing test is added.\n',
            template='.github/issue_template.md',
            claims=[{'text': 'A test is missing.', 'sources': ['instruction:request']}])})
        accepted = self.deliver_native(claimed, report, agent=AGENTS[0])
        self.assertTrue(accepted['output']['complete'], accepted)
        return claimed, accepted

    def prepared_publication(self):
        self.drafted()
        [proposal] = self.invoke('publication_list', {'kind': 'ordinary'})['result']['output']['items']
        prepared = self.invoke('publication_prepare', {'proposal': proposal})['result']['output']
        self.assertTrue(prepared['invoke'])
        claimed = self.invoke('claim', {'task': 'publication_audience', 'publication': prepared['id']},
                              key='audience-claim')['result']['output']
        report = self.report(audience={'fingerprint': prepared['fingerprint'], 'suitable': True,
                                      'audience': 'Repository issue readers', 'evidence': ['code']})
        accepted = self.deliver_native(claimed, report, agent=AGENTS[1], publication=prepared['id'], key='audience-native')
        self.assertTrue(accepted['output']['complete'], accepted)
        return proposal, prepared, report

    def publish(self, prepared, report):
        return self.invoke('publication_execute', {'id': prepared['id'], 'agent': AGENTS[1], 'report': report})

    def test_create_uses_actual_native_and_independent_audience_then_original_completion(self):
        self.world(metadata={'labels': ['bug'], 'assignees': ['alice']})
        proposal, prepared, report = self.prepared_publication()
        output = self.publish(prepared, report)['result']['output']
        receipt = output['receipt']
        self.assertEqual(receipt['result']['number'], 100)
        image = receipt['result']['repository_issue']
        self.assertIsNone(image['before'])
        self.assertEqual(image['after']['updated_at'], '2026-12-08T01:00:00Z')
        self.assertEqual(image['source'], proposal['sources'][0])
        done = self.invoke('completion')['result']['output']
        self.assertTrue(done['complete'])
        self.assertFalse(done['ready'])
        self.assertEqual(done['repository_drafting']['kind'], 'repository-issue-public-proof-v1')
        self.assertEqual(len(self.github.writes), 1)
        import repository_issue_read
        result = repository_issue_read.read(self.root, self.request_reference, done['repository_drafting'])
        self.assertEqual(result['remote_observation'], 'retained-original-completion')
        from cf_workflows.installed_repository_issue import _publications
        _publications(result, done['repository_drafting'])
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 2)
            self.assertEqual(ledger.db.execute("SELECT count(*) FROM publication_intents WHERE state='applied'").fetchone()[0], 1)
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM publication_effects').fetchone()[0], 1)

    def test_lost_create_response_reconciles_original_effect_without_a_second_write(self):
        self.world()
        proposal, prepared, report = self.prepared_publication()
        self.github.lose_after = True
        with self.assertRaises(OSError):
            self.publish(prepared, report)
        self.github.lose_after = False
        recovered = self.invoke('publication_recover', {'id': prepared['id']})['result']['output']
        self.assertEqual(recovered['receipt']['result']['number'], 100)
        again = self.invoke('publication_prepare', {'proposal': proposal}, key='prepare-reentry')['result']['output']
        self.assertFalse(again['invoke'])
        self.assertTrue(self.invoke('completion')['result']['output']['complete'])
        self.assertEqual((len(self.github.issues), len(self.github.writes)), (1, 1))

    def test_update_retains_raw_before_after_and_maps_only_written_semantics(self):
        self.world(update=True, metadata={'labels': ['bug'], 'assignees': ['alice']})
        _, prepared, report = self.prepared_publication()
        receipt = self.publish(prepared, report)['result']['output']['receipt']
        image = receipt['result']['repository_issue']
        self.assertEqual(image['before']['updated_at'], '2026-12-08T00:00:00Z')
        self.assertEqual(image['after']['updated_at'], '2026-12-08T01:00:00Z')
        self.assertEqual(image['written_fields'], ['assignees', 'body', 'labels', 'title'])
        self.assertTrue(self.invoke('completion')['result']['output']['complete'])
        current = self.invoke('claim', {'task': self.task_id}, key='native-reuse')['result']['output']
        self.assertFalse(current['invoke'])
        self.assertEqual(len(self.github.writes), 1)

    def test_fresh_full_afterimage_drift_refuses_completion_without_resending(self):
        self.world(update=True)
        _, prepared, report = self.prepared_publication()
        self.publish(prepared, report)
        self.github.issues[0]['updated_at'] = '2026-12-08T02:00:00Z'
        with self.assertRaises(ValueError):
            self.invoke('completion')
        self.assertEqual(len(self.github.writes), 1)

    def test_no_grant_is_private_and_old_readonly_validator_stays_strict(self):
        self.world(metadata={'labels': ['bug']}, authorize=False)
        self.drafted()
        self.assertEqual(self.invoke('publication_list', {'kind': 'ordinary'})['result']['output'], {'items': []})
        self.assertTrue(self.invoke('completion')['result']['output']['complete'])
        self.assertEqual(self.github.writes, [])

    def test_unknown_untouched_semantic_field_is_not_ignored_by_owned_effect(self):
        from prfix.publication import Publication, UncertainEffect
        self.world(update=True, existing={'milestone': {'id': 19, 'title': 'Original release'}})
        _, prepared, report = self.prepared_publication()
        self.github.after_effect = lambda value: value['milestone'].update(title='External release')
        with self.assertRaisesRegex(UncertainEffect, 'effect is not yet verified'):
            self.publish(prepared, report)
        self.assertEqual(len(self.github.writes), 1)
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute('SELECT state FROM publication_intents').fetchone()[0], 'pending')
            observed = Publication(ledger, self.github, self.root, self.plan).reconcile(prepared['id'])
            self.assertEqual(observed['outcome'], 'unknown')
            self.assertIn('untouched', observed['proof']['reason'])

    def test_pending_absence_never_resends_or_completes_a_new_issue(self):
        from prfix.publication import PublicationError
        self.world()
        proposal, prepared, report = self.prepared_publication()
        self.github.lose_before = True
        with self.assertRaisesRegex(OSError, 'before actual effect'):
            self.publish(prepared, report)
        self.github.lose_before = False
        with self.assertRaisesRegex(PublicationError, 'remains unresolved'):
            self.invoke('publication_recover', {'id': prepared['id']})
        replay = self.invoke('publication_prepare', {'proposal': proposal}, key='pending-reentry')['result']['output']
        self.assertFalse(replay['invoke'])
        with self.assertRaises(ValueError):
            self.invoke('completion')
        self.assertEqual((len(self.github.issues), len(self.github.writes)), (0, 1))

    def test_producer_cannot_act_as_its_independent_publication_audience(self):
        from prfix.publication import PublicationError
        self.world()
        _, prepared, report = self.prepared_publication()
        with self.assertRaisesRegex(PublicationError, 'independent native agent'):
            self.invoke('publication_execute', {'id': prepared['id'], 'agent': AGENTS[0], 'report': report})
        self.assertEqual(self.github.writes, [])

    def test_malformed_retained_effect_image_refuses_original_completion(self):
        from prfix.core import bounded_json, canonical
        self.world()
        _, prepared, report = self.prepared_publication()
        self.publish(prepared, report)
        with Ledger(self.root, self.plan['logical_run'], None, journal_mode='DELETE') as ledger:
            row = ledger.db.execute('SELECT receipt FROM publication_intents WHERE id=?', (prepared['id'],)).fetchone()
            receipt = bounded_json(row['receipt'])
            receipt['result']['repository_issue']['after_semantics']['id'] += 1
            ledger.db.execute('UPDATE publication_intents SET receipt=? WHERE id=?',
                              (canonical(receipt).decode(), prepared['id']))
        with self.assertRaises(ValueError):
            self.invoke('completion')
        self.assertEqual(len(self.github.writes), 1)

    def test_original_actor_and_issue_state_remain_fresh_leases_after_publication(self):
        self.world(update=True)
        _, prepared, report = self.prepared_publication()
        self.publish(prepared, report)
        self.github.actor['id'] = 18
        with self.assertRaises(ValueError):
            self.invoke('completion')
        self.github.actor['id'] = 17
        self.github.issues[0]['state'] = 'closed'
        with self.assertRaises(ValueError):
            self.invoke('completion')
        self.assertEqual(len(self.github.writes), 1)

    def test_original_preparation_protocol_keeps_complete_request_and_same_caller_end(self):
        import time
        from prfix.core import artifact
        from prfix.runtime_controls import RuntimeUnavailable
        self.world(metadata={'labels': ['bug']})
        context = {'run_id': 'a' * 32, 'job_id': 'prepare', 'step_id': 'action', 'iteration': 0,
                   'attempt_id': 'original-attempt', 'attempt': 1, 'generation': 1,
                   'operation_key': 'original-prepare', 'execution_fingerprint': 'e' * 64}
        owner = {'run_id': 'a' * 32, 'generation': 1}
        request = {'protocol': 'action-v1', 'phase': 'execute', 'context': context, 'runtime_owner': owner,
            'input': {'snapshot': artifact(self.root, self.plan['target']['request']), 'controls': self.controls}}
        request['caller_deadline'] = {'version': 1, 'clock': 'linux-clock-monotonic-v1',
            'end_ns': time.monotonic_ns() + 5_000_000_000,
            'scope': {'phase': 'execute', 'context': {key: value for key, value in context.items()
                                                   if key != 'execution_fingerprint'}, 'runtime_owner': owner}}
        value = action.handle('prepare', request, self.root, self.github)
        self.assertEqual(value['result']['output']['plan'], self.reference)
        self.assertEqual(self.github.writes, [])
        request['context']['operation_key'] = 'expired-prepare'
        request['caller_deadline']['scope']['context']['operation_key'] = 'expired-prepare'
        request['caller_deadline']['end_ns'] = 1
        before = list(self.github.calls)
        with self.assertRaises(RuntimeUnavailable):
            action.handle('prepare', request, self.root, self.github)
        self.assertEqual(self.github.calls, before)

    def default_host_publication(self, *, update=False):
        with patch('prfix.capture.run', self.command):
            self.world(update=update, default_provider=True)
            _, prepared, report = self.prepared_publication()
            self.publish(prepared, report)
            completed = self.invoke('completion')['result']['output']
            self.assertTrue(completed['complete'])
            import repository_issue_read
            retained = repository_issue_read.read(self.root, self.request_reference, completed['repository_drafting'])
            self.assertEqual(retained['repository'], 'ghe.example.com/owner/repo')
            self.assertEqual(retained['remote_observation'], 'retained-original-completion')
        self.assertEqual(len(self.github.writes), 1)
        self.assertTrue(all(row['html_url'].startswith('https://ghe.example.com/') for row in self.github.issues))

    def test_default_transport_retains_enterprise_host_through_create_and_completion(self):
        self.default_host_publication()

    def test_default_transport_retains_enterprise_host_through_update_and_completion(self):
        self.default_host_publication(update=True)

    def test_expired_original_action_end_refuses_before_observation_or_publication(self):
        from prfix.runtime_controls import RuntimeUnavailable
        from prfix import issue_deadline
        self.world()
        _, prepared, report = self.prepared_publication()
        inputs = {'plan': self.reference, 'id': prepared['id'], 'agent': AGENTS[1], 'report': report}
        before = list(self.github.calls)
        for wrapped in (False, True):
            for phase in ('execute', 'validate_checkpoint', 'reconcile', 'bindings'):
                with self.subTest(wrapped=wrapped, phase=phase):
                    envelope = self.envelope('publication_execute', inputs, phase=phase, caller_end=1)
                    if wrapped:
                        envelope['input'] = {'operation': 'publication_execute', 'payload': inputs}
                    with patch('action.GitHub', side_effect=AssertionError('expired action allocated transport')) as source:
                        with self.assertRaises(RuntimeUnavailable):
                            action.handle('invoke' if wrapped else 'publication_execute', envelope, self.root)
                        source.assert_not_called()
                    self.assertEqual(self.github.calls, before)
                    self.assertEqual(self.github.writes, [])
                    self.assertIsNone(issue_deadline.end())
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute('SELECT state FROM publication_intents').fetchone()[0], 'prepared')

    def test_supplied_original_action_end_bounds_every_default_transport_observation_and_write(self):
        from prfix import issue_deadline
        with patch('prfix.capture.run', self.command):
            self.world(default_provider=True)
            _, prepared, report = self.prepared_publication()
            original_end = time.monotonic_ns() + 4_000_000_000
            ends = []
            def command(root, argv, data=None, **limits):
                ends.append(issue_deadline.end())
                self.assertIsNotNone(ends[-1])
                self.assertLessEqual(ends[-1], original_end / 1_000_000_000)
                return self.command(root, argv, data, **limits)
            with patch('prfix.capture.run', command):
                result = self.invoke('publication_execute', {'id': prepared['id'], 'agent': AGENTS[1], 'report': report},
                                     caller_end=original_end)
            self.assertTrue(result['result']['output']['receipt'])
            self.assertGreater(len(ends), 1)
            self.assertEqual(len(set(ends)), 1)
            self.assertIsNone(issue_deadline.end())
        self.assertEqual(len(self.github.writes), 1)

    def test_authorized_unchanged_update_retains_completion_without_an_effect(self):
        import repository_issue_read
        self.world(update=True, existing={'title': 'Request the missing test',
            'body': '## Problem\n\nA test is missing.\n\n## Expected behavior\n\nThe missing test is added.\n'})
        self.drafted()
        self.assertEqual(self.invoke('publication_list', {'kind': 'ordinary'})['result']['output'], {'items': []})
        completed = self.invoke('completion')['result']['output']
        self.assertTrue(completed['complete'])
        retained = repository_issue_read.read(self.root, self.request_reference, completed['repository_drafting'])
        self.assertEqual(retained['remote_observation'], 'retained-original-completion')
        self.assertEqual(self.github.writes, [])
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM publication_intents').fetchone()[0], 0)

    def test_authorized_create_without_effect_refuses_retained_completion(self):
        self.world()
        self.drafted()
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            with self.assertRaisesRegex(ValueError, 'no retained completed effect'):
                issue.retained_covered(self.root, ledger, self.plan)
        self.assertEqual(self.github.writes, [])

    def retained_preparation(self, operation):
        from prfix.core import artifact
        with patch('prfix.capture.run', self.command):
            self.world(default_provider=True)
            inputs = {'snapshot': artifact(self.root, self.plan['target']['request']), 'controls': self.controls}
            def invoke(phase, wrapped):
                envelope = self.envelope(operation, inputs, phase=phase,
                    caller_end=time.monotonic_ns() + 5_000_000_000)
                if phase == 'validate_checkpoint':
                    envelope['checkpoint'] = {'result': original}
                if wrapped:
                    envelope['input'] = {'operation': operation, 'payload': inputs}
                return action.handle('invoke' if wrapped else operation, envelope, self.root)
            original = invoke('execute', False)['result']
            before = list(self.github.calls)
            for wrapped in (False, True):
                for phase in ('execute', 'validate_checkpoint', 'reconcile', 'bindings'):
                    with self.subTest(operation=operation, wrapped=wrapped, phase=phase):
                        result = invoke(phase, wrapped)
                        if phase == 'execute':
                            self.assertEqual(result['result'], original)
                        elif phase == 'validate_checkpoint':
                            self.assertTrue(result['valid'])
                        elif phase == 'reconcile':
                            self.assertEqual(result['outcome'], 'completed')
                            self.assertEqual(result['result'], original)
                        else:
                            self.assertEqual(result['bindings']['execution_fingerprint'], 'e' * 64)
                        self.assertGreater(len(self.github.calls), len(before))
                        before = list(self.github.calls)
            self.assertEqual(original['output']['plan'], self.reference)
            self.assertEqual(self.plan['target']['repository'], 'ghe.example.com/owner/repo')
            self.assertEqual(self.github.writes, [])

    def test_saved_prepare_revalidates_original_enterprise_source_in_every_phase(self):
        self.retained_preparation('prepare')

    def test_saved_drafting_prepare_revalidates_original_enterprise_source_in_every_phase(self):
        self.retained_preparation('drafting_prepare')

    def test_late_issue_drift_at_proposal_read_never_settles_coverage_or_completion(self):
        self.world(update=True)
        self.drafted()
        original = self.github.request
        body = self.github.issues[0]['body']
        for operation in ('coverage', 'completion'):
            self.github.issues[0]['body'] = body
            reads = []
            def request(method, path, payload=None):
                if method == 'GET' and path == 'repos/owner/repo/issues/7':
                    reads.append(path)
                    if len(reads) == 3:
                        self.github.issues[0]['body'] = 'An external edit after the captured source.'
                return original(method, path, payload)
            with self.subTest(operation=operation), patch.object(self.github, 'request', request):
                with self.assertRaisesRegex(ValueError, 'current draft is stale'):
                    self.invoke(operation)
                self.assertEqual(len(reads), 3)
                self.assertEqual(self.github.writes, [])
            with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
                self.assertEqual(ledger.db.execute('SELECT count(*) FROM publication_intents').fetchone()[0], 0)
                self.assertEqual(ledger.db.execute("SELECT count(*) FROM operations WHERE kind=? AND state='complete'",
                                                  (operation,)).fetchone()[0], 0)

    def large_publication(self, count):
        self.world()
        body = ('## Problem\n\nA test is missing. ' + '\U0001f600' * count +
                '\n\n## Expected behavior\n\nThe missing test is added.\n')
        self.assertLess(len(body), 1 << 16)
        def drafted():
            claimed = self.invoke('claim', {'task': self.task_id})['result']['output']
            report = self.report(deliverables={'draft': draft('Request the missing test', body,
                template='.github/issue_template.md',
                claims=[{'text': 'A test is missing.', 'sources': ['instruction:request']}])})
            accepted = self.deliver_native(claimed, report, agent=AGENTS[0])
            self.assertTrue(accepted['output']['complete'], accepted)
            return claimed, accepted
        with patch.object(self, 'drafted', drafted):
            proposal, prepared, report = self.prepared_publication()
        published = self.publish(prepared, report)['result']['output']
        return proposal, prepared, published

    def test_multibyte_readback_fits_maximum_abi_envelope_and_real_reader_rendering(self):
        import io
        import json
        import sys
        from types import SimpleNamespace
        import repository_issue_read
        from prfix.core import canonical, MAX_JSON
        self.assertIs(repository_issue_read.local, issue)
        self.large_publication(65000)
        completed = self.invoke('completion')['result']['output']
        proof = completed['repository_drafting']
        retained = repository_issue_read.read(self.root, self.request_reference, proof)
        maximum = issue.reader_output(retained)
        actual = issue.reader_output(retained, landlock_abi=3)
        self.assertEqual(maximum, canonical({'version': 1, 'kind': 'repository-issue-reader-v1',
            'result': retained, 'landlock_abi': issue.READER_ABI_MAX}) + b'\n')
        self.assertEqual(len(maximum) - len(actual), 18)
        self.assertLessEqual(len(maximum), MAX_JSON)
        self.assertGreater(len(maximum), MAX_JSON - 8192)
        output = io.BytesIO()
        request = canonical({'version': 1, 'kind': 'repository-issue-reader-v1',
                             'request': self.request_reference, 'proof': proof})
        with patch.object(sys, 'argv', ['repository_issue_read.py']), \
             patch.object(sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(request))), \
             patch.object(sys, 'stdout', SimpleNamespace(buffer=output)), \
             patch.object(repository_issue_read.Path, 'cwd', return_value=self.root), \
             patch.object(repository_issue_read, '_kernel_readonly', return_value=3) as kernel:
            repository_issue_read.main()
        kernel.assert_called_once_with()
        self.assertEqual(output.getvalue(), actual)
        self.assertEqual(json.loads(actual)['result'], retained)
        for abi in (True, 2, issue.READER_ABI_MAX + 1):
            with self.subTest(abi=abi), self.assertRaises(ValueError):
                issue.reader_output(retained, landlock_abi=abi)
        self.assertEqual(len(self.github.writes), 1)

    def test_oversized_multibyte_readback_never_commits_proof_or_resends_applied_effect(self):
        from prfix.core import canonical, MAX_JSON
        proposal, prepared, published = self.large_publication(65400)
        namespace = state_directory(self.root)
        artifacts = set((namespace / 'artifacts').iterdir())
        sizes = []
        encode = issue.reader_output
        def output(result, *, landlock_abi=issue.READER_ABI_MAX):
            sizes.append(len(canonical({'version': 1, 'kind': 'repository-issue-reader-v1',
                'result': result, 'landlock_abi': landlock_abi})) + 1)
            return encode(result, landlock_abi=landlock_abi)
        for attempt in range(2):
            with patch.object(issue, 'reader_output', output):
                with self.assertRaisesRegex(ValueError, 'reader response exceeds byte bound'):
                    self.invoke('completion')
            self.assertGreater(sizes[-1], MAX_JSON)
            self.assertLess(sizes[-1], MAX_JSON + 8192)
            self.assertEqual(set((namespace / 'artifacts').iterdir()), artifacts)
            self.assertEqual(len(self.github.writes), 1)
            with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
                self.assertEqual(ledger.db.execute("SELECT count(*) FROM operations WHERE kind='completion'").fetchone()[0], 0)
                self.assertEqual(ledger.db.execute('SELECT state FROM publication_intents').fetchone()[0], 'applied')
        self.assertEqual(sizes[0], sizes[1])
        retained = self.invoke('publication_recover', {'id': prepared['id']})['result']['output']
        self.assertEqual(retained['receipt'], published['receipt'])
        again = self.invoke('publication_prepare', {'proposal': proposal}, key='large-effect-reentry')['result']['output']
        self.assertFalse(again['invoke'])
        with self.assertRaisesRegex(ValueError, 'reader response exceeds byte bound'):
            self.invoke('completion')
        self.assertEqual(len(self.github.writes), 1)

    def test_restored_original_state_rechecks_completion_without_a_new_native_or_write(self):
        import shutil
        import repository_issue_read
        self.world(update=True, metadata={'labels': ['bug']})
        _, prepared, report = self.prepared_publication()
        self.publish(prepared, report)
        completed = self.invoke('completion')['result']
        proof = completed['output']['repository_drafting']
        namespace = state_directory(self.root)
        original = namespace.with_name(namespace.name + '-retained-original')
        namespace.rename(original)
        shutil.copytree(original, namespace)
        self.assertTrue(self.invoke('completion', phase='validate_checkpoint', checkpoint=completed)['valid'])
        retained = repository_issue_read.read(self.root, self.request_reference, proof)
        self.assertEqual(retained['proof'], proof)
        self.assertEqual(retained['remote_observation'], 'retained-original-completion')
        self.assertEqual(len(self.github.writes), 1)
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0], 2)
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM submissions').fetchone()[0], 2)


    def test_audience_retry_rejection_checklist_status_and_checkpoints_keep_original_owner(self):
        self.world()
        self.drafted()
        [proposal] = self.invoke('publication_list', {'kind': 'ordinary'})['result']['output']['items']
        prepared = self.invoke('publication_prepare', {'proposal': proposal})['result']['output']
        claimed_result = self.invoke('claim', {'task': 'publication_audience', 'publication': prepared['id']},
                                     key='audience-claim')['result']
        claimed = claimed_result['output']
        publication = {'publication': prepared['id']}
        def checked(operation, payload, key):
            result = self.invoke(operation, payload, key=key)['result']
            self.assertTrue(self.invoke(operation, payload, key=key, phase='validate_checkpoint',
                                        checkpoint=result)['valid'])
            self.assertEqual(self.invoke(operation, payload, key=key, phase='reconcile')['result'], result)
            return result['output']
        def turn(mode, round_number, report, **fields):
            output = {'agent': AGENTS[1], 'status': 'succeeded', 'report': report, **fields}
            return checked('native_accept', {**publication, 'claim': claimed['claim'], 'mode': mode,
                'round': round_number, 'results': {name: ({'status': 'succeeded', 'output': output}
                    if name == mode else {'status': 'skipped'}) for name in ('initial', 'retry', 'checklist')}},
                'audience-' + mode + '-' + str(round_number))
        failure = turn('initial', 0, None, status='failed', failure_class='usage_exhausted',
                       unsafe_failure_class='', error='SCRIPTED original allowance exhausted')
        self.assertTrue(failure['retry'])
        rejected = turn('retry', 0, self.report(checklist=[]))
        self.assertTrue(rejected['checklist'])
        first = checked('check_prepare', {**publication, 'claim': claimed['claim'], 'agent': AGENTS[1],
                                         'round': 1}, 'audience-check-1')
        self.assertEqual(first['task_input']['round'], 1)
        self.assertTrue(first['task_input']['contract_error'])
        report = self.report(audience={'fingerprint': prepared['fingerprint'], 'suitable': True,
                                      'audience': 'Repository issue readers', 'evidence': ['code']})
        incomplete = copy.deepcopy(report)
        incomplete['complete'] = False
        incomplete['checklist'][0]['status'] = 'incomplete'
        self.assertFalse(turn('checklist', 1, incomplete)['complete'])
        checked('check_prepare', {**publication, 'claim': claimed['claim'], 'agent': AGENTS[1],
                                 'round': 2}, 'audience-check-2')
        self.assertTrue(turn('checklist', 2, report)['complete'])
        status = checked('task_status', {**publication, 'claim': claimed['claim']}, 'audience-status')
        self.assertEqual((status['agent'], status['structured']), (AGENTS[1], report))
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            from prfix.publishing import audience_task
            from prfix.publication import Publication
            active = {**self.plan, 'tasks': [audience_task(self.plan,
                Publication(ledger, self.github, self.root, self.plan)._load(prepared['id']))]}
            self.assertEqual(issue._audience_parent(self.root, active, 'e' * 64), self.plan)
            for field in ('instructions', 'logical_run', 'task', 'intent'):
                foreign = copy.deepcopy(active)
                if field in ('instructions', 'logical_run'):
                    foreign[field] += '-foreign'
                elif field == 'task':
                    foreign['tasks'][0]['assignment'] += ' foreign'
                else:
                    foreign['tasks'][0]['publication']['fingerprint'] = '0' * 64
                with self.subTest(foreign=field), self.assertRaises(ValueError):
                    issue.capture(self.root, self.github, foreign)
            self.assertEqual(ledger.db.execute('SELECT amount FROM reservations WHERE name=?',
                ('native-retry:' + claimed['claim'],)).fetchone()[0], 1)
        with Ledger(self.root, self.plan['logical_run'], None) as ledger:
            owner_id = digest(['repository_issue_prepare_binding', self.plan['logical_run']])
            try:
                with ledger.transaction():
                    ledger.db.execute('UPDATE operations SET input=? WHERE id=?', ('0' * 64, owner_id))
                with self.assertRaisesRegex(ValueError, 'another repository issue plan'):
                    issue.capture(self.root, self.github, active)
            finally:
                with ledger.transaction():
                    ledger.db.execute('UPDATE operations SET input=? WHERE id=?',
                                      (self.plan['fingerprint'], owner_id))
        self.publish(prepared, status['structured'])
        self.assertTrue(self.invoke('completion')['result']['output']['complete'])
        self.assertEqual(len(self.github.writes), 1)

    def test_assignee_alias_gain_reconciles_lost_acknowledgement_without_resend(self):
        self.world(update=True, metadata={'assignees': ['alice']}, existing={'assignee': None})
        _, prepared, report = self.prepared_publication()
        self.github.after_effect = lambda value: value.update(assignee=copy.deepcopy(value['assignees'][0]))
        self.github.lose_after = True
        with self.assertRaises(OSError):
            self.publish(prepared, report)
        self.github.lose_after = False
        recovered = self.invoke('publication_recover', {'id': prepared['id']})['result']['output']
        image = recovered['receipt']['result']['repository_issue']
        self.assertIsNone(image['before']['assignee'])
        self.assertEqual(image['after']['assignee'], image['after']['assignees'][0])
        done = self.invoke('completion')['result']['output']
        self.assertTrue(done['complete'])
        import repository_issue_read
        self.assertEqual(repository_issue_read.read(self.root, self.request_reference,
            done['repository_drafting'])['publications'][0]['receipt']['result']['repository_issue'], image)
        self.assertEqual(len(self.github.writes), 1)
        self.github.issues[0]['assignee']['login'] = 'foreign'
        with self.assertRaises(ValueError):
            self.invoke('completion', key='alias-drift')
        self.assertEqual(len(self.github.writes), 1)

    def test_assignee_alias_clear_retains_actual_images_and_original_completion(self):
        actor = {'id': 41, 'login': 'alice'}
        self.world(update=True, metadata={'assignees': []},
                   existing={'assignee': actor, 'assignees': [actor]})
        _, prepared, report = self.prepared_publication()
        self.github.after_effect = lambda value: value.update(assignee=None)
        image = self.publish(prepared, report)['result']['output']['receipt']['result']['repository_issue']
        self.assertEqual(image['before']['assignee'], actor)
        self.assertIsNone(image['after']['assignee'])
        self.assertEqual(image['after']['assignees'], [])
        self.assertTrue(self.invoke('completion')['result']['output']['complete'])
        self.assertEqual(len(self.github.writes), 1)

    def test_assignee_alias_must_match_written_array_and_cannot_mask_unrelated_drift(self):
        from prfix.publication import Publication, UncertainEffect
        self.world(update=True, metadata={'assignees': ['alice']}, existing={'assignee': None})
        _, prepared, report = self.prepared_publication()
        self.github.after_effect = lambda value: value.update(assignee={'id': 99, 'login': 'foreign'})
        with self.assertRaises(UncertainEffect):
            self.publish(prepared, report)
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            publication = Publication(ledger, self.github, self.root, self.plan)
            for alias in ({'id': 99, 'login': 'foreign'}, None):
                self.github.issues[0]['assignee'] = alias
                with self.subTest(alias=alias):
                    observed = publication.reconcile(prepared['id'])
                    self.assertEqual(observed['outcome'], 'unknown')
                    self.assertIn('singular assignee', observed['proof']['reason'])
            self.github.issues[0]['assignee'] = copy.deepcopy(self.github.issues[0]['assignees'][0])
            self.github.issues[0]['milestone'] = {'id': 99, 'title': 'External change'}
            self.assertEqual(publication.reconcile(prepared['id'])['outcome'], 'unknown')
        self.assertEqual(len(self.github.writes), 1)


    def test_assignee_alias_change_without_assignees_authority_remains_unknown(self):
        from prfix.publication import Publication, UncertainEffect
        self.world(update=True, existing={'assignee': None})
        _, prepared, report = self.prepared_publication()
        self.github.after_effect = lambda value: value.update(assignee={'id': 41, 'login': 'alice'})
        with self.assertRaises(UncertainEffect):
            self.publish(prepared, report)
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            observed = Publication(ledger, self.github, self.root, self.plan).reconcile(prepared['id'])
            self.assertEqual(observed['outcome'], 'unknown')
            self.assertIn('untouched', observed['proof']['reason'])
        self.assertEqual(len(self.github.writes), 1)
