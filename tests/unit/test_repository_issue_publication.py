"""Original app/native/audience/SQL transactions with SCRIPTED service responses.

No validator callback is replaced: native_accept produces the actual original
claim/submission/accepted rows and publishing checks them independently. This
does not establish live GitHub, model, engine or installed-host conformance.
"""
import copy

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
    def __init__(self):
        super().__init__()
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
                         html_url='https://github.com/owner/repo/issues/' + str(100 + len(self.issues)))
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
    def world(self, *, update=False, metadata=None, authorize=True, existing=None):
        compiler.RepositoryIssueCompiler.template(self)
        self.github = Service()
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
        request = compiler.RepositoryIssueCompiler.request(self, logical_run='public_issue')
        if authorize:
            request['authorizations'] = {action_name: copy.deepcopy(GRANT)}
        self.controls = controls
        prepared = issue.prepare_issue(self.root, self.github, request, controls, 'e' * 64)
        self.reference = prepared['plan']
        self.plan = read_artifact(self.root, self.reference)
        self.task_id = self.plan['tasks'][0]['id']
        self.request_reference = 'requests/' + digest(self.plan['target']['request']) + '.json'
        staged = state_directory(self.root) / self.request_reference
        staged.parent.mkdir(exist_ok=True)
        atomic_json(staged, self.plan['target']['request'])
        return self.plan

    def invoke(self, operation, payload=None, *, key=None, phase='execute', checkpoint=None):
        envelope = {'protocol': 'action-v1', 'phase': phase,
            'context': {'operation_key': key or operation, 'execution_fingerprint': self.plan['execution_fingerprint']},
            'input': {'plan': self.reference, **(payload or {})}}
        if checkpoint is not None:
            envelope['checkpoint'] = {'result': checkpoint}
        return action.handle(operation, envelope, self.root, self.github)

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
        from cf_workflows.installed_repository_issue import _publications
        result = repository_issue_read.read(self.root, self.request_reference, done['repository_drafting'])
        _publications(result, done['repository_drafting'])
        self.assertEqual(result['remote_observation'], 'retained-original-completion')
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
