"""O2 uses genuine O1 journal/prepare/Ledgers and SCRIPTED authenticated engine metadata.

No manually inserted positive owner row, native provider, or public activation.
"""
import copy
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

import test_issue_original_journal as journal_fixture
from test_issue_original_journal import JournalFixture
from cf_workflows import admission, dk_pr_fix, package, recovery
import dk_pr_fix as helper_setup  # noqa: F401
import action
from prfix import issue_alternatives as issue, runtime_controls
from prfix.core import Ledger, digest, ledger_path, read_artifact

EXECUTION = 'e' * 64
OPERATION = 'issue_alternatives_bind_owner'


class OwnerFixture(JournalFixture):
    def setUp(self):
        super().setUp()
        for key, value in (('user.name', 'Issue fixture'), ('user.email', 'issue@example.invalid'),
                           ('commit.gpgsign', 'false')):
            subprocess.run(['git', '-C', str(self.repo), 'config', key, value], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-qm', 'Retain issue fixture'], check=True)
        entry = getattr(self, 'entry', 'dk-issue-alternatives')
        defaults = {'tasks': ['issue-alternatives'], 'finalizers': [], 'reviewers': [],
            'settings': {'alternatives': {'requirements': [{'source': 'issue:27', 'text': 'Preserve the whole issue.'}]}}}
        if entry == 'dk-alternatives-review':
            defaults['settings']['alternatives']['route'] = 'whole-problem'
        self.prepared = admission.prepare(request=self.request, configuration=None, invocation=None,
            deployment=self.deployment, roles=self.roles, roots=self.roots, defaults=defaults)
        self.assertEqual(self.prepared['preflight'], 'prepared', self.prepared)
        self.projection = dk_pr_fix.prepared_projection(self.prepared['prepared'], repository_only=True)
        if entry == 'dk-alternatives-review':
            self.projection['inputs']['entry'] = entry
        self.bind_scripted_metadata()
        self.engine.lost_ack = True
        self.assertTrue(self.port.execute(self.prepared)['uncertain'])
        _, self.original = self.journal._read(self.port)
        environment = patch.dict(os.environ, {'CF_WORKFLOWS_STATE': self.original['issue']['namespace']})
        environment.start(); self.addCleanup(environment.stop)
        inputs = self.original['workflow']['intent']['inputs']
        controls = {name: copy.deepcopy(inputs[name]) for name in ('tasks', 'finalizers', 'reviewers',
            'adapters', 'limits', 'ci', 'merge_method', 'accounts', 'settings', 'resources', 'turns')}
        controls.update(entry=entry, mode='review', permissions={}, assignment_contract='legacy')
        prepared = issue.prepare_issue(self.repo, self.projection['request_document'], controls, EXECUTION)
        self.reference = prepared['plan']; self.plan = read_artifact(self.repo, self.reference)
        projection = self.engine.projection(self.port.workflow)
        self.context = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
            'attempt_id': 'owner-attempt', 'attempt': 1, 'generation': 1,
            'operation_key': 'owner-bind', 'execution_fingerprint': EXECUTION}
        self.current = {'version': 1, 'phase': 'execute',
            'original_action': {'workflow': 'workflows/helper.yml',
                **{name: self.context[name] for name in ('run_id', 'job_id', 'step_id', 'iteration',
                                                      'attempt_id', 'attempt', 'generation')}},
            'runtime_owner': {'run_id': 'b' * 32, 'generation': 2}, 'root_run_id': projection['run_id'],
            'native_plan_identity': self.original['workflow']['expected_identity'],
            'package': projection['package'], 'provenance': projection['provenance']}
        self.rpc_calls = 0

    def invoke_owner(self, *, phase='execute', nonce=None, checkpoint=None, rpc=None):
        envelope = {'protocol': 'action-v1', 'phase': phase, 'context': self.context,
            'runtime_owner': self.current['runtime_owner'],
            'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'f' * 64},
            'input': {'operation': OPERATION, 'payload': {'plan': self.reference,
                'owner_nonce': nonce or self.original['issue']['nonce']}}}
        if checkpoint is not None:
            envelope['checkpoint'] = {'result': checkpoint}
        def current(descriptor, query, deadline):
            self.rpc_calls += 1
            self.assertEqual(query, {'operation': 'get_current_run'})
            self.assertEqual(descriptor, envelope['task_state'])
            return {**copy.deepcopy(self.current), 'phase': phase} if rpc is None else rpc(self.rpc_calls, phase)
        with patch.object(action, 'GitHub', side_effect=AssertionError('PR provider forbidden')), \
                patch.object(runtime_controls, '_rpc', side_effect=current):
            return action.handle('invoke', envelope, self.repo)

    def owner_rows(self):
        with Ledger(self.repo, self.plan['logical_run'], None, read_only=True) as ledger:
            return [dict(row) for row in ledger.db.execute("SELECT * FROM operations WHERE kind='issue_original_owner'")]


class OriginalOwner(OwnerFixture):
    def test_original_before_send_binds_once_and_readonly_reentry_revalidates(self):
        before = self.bytes()
        self.assertEqual(self.owner_rows(), [])
        self.assertIn('bindings', self.invoke_owner(phase='bindings'))
        self.assertEqual(self.invoke_owner(phase='reconcile')['outcome'], 'no_effect')
        self.assertFalse(self.invoke_owner(phase='validate_checkpoint')['valid'])
        self.assertEqual(self.owner_rows(), [])
        result = self.invoke_owner()['result']
        owner = read_artifact(self.repo, result['output']['owner'])
        self.assertTrue(result['output']['bound'])
        self.assertFalse(result['output']['complete'])
        self.assertFalse(result['output']['ready'])
        self.assertEqual(owner['root_run_id'], self.current['root_run_id'])
        self.assertEqual(owner['native_plan_identity'], self.original['workflow']['expected_identity'])
        self.assertEqual(owner['package'], self.port.identity)
        self.assertEqual(self.owner_rows(), [{'id': digest(['issue_original_owner', self.plan['fingerprint']]),
            'kind': 'issue_original_owner', 'input': digest(owner), 'state': 'complete',
            'result': result['output']['owner']}])
        self.assertEqual(recovery.check_store(ledger_path(Path(self.original['issue']['namespace']),
            self.plan['logical_run']), 'run'), 3)
        self.assertEqual(self.invoke_owner()['result'], result)
        self.assertEqual(self.invoke_owner(phase='reconcile')['result'], result)
        self.assertTrue(self.invoke_owner(phase='validate_checkpoint', checkpoint=result)['valid'])
        self.assertEqual(self.bytes(), before)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_current_capture_and_stale_runtime_refuse_without_owner_write(self):
        current = copy.deepcopy(self.current)
        injuries = [('native_plan_identity', '9' * 64), ('package.digest', '9' * 64),
                    ('provenance.request_id', 'foreign-request'), ('provenance.source_digest', '9' * 64),
                    ('provenance.workspace_digest', '9' * 64), ('package.workflow', 'workflows/main.yml'),
                    ('original_action.generation', 2)]
        for coordinate, value in injuries:
            with self.subTest(coordinate=coordinate):
                self.current = copy.deepcopy(current)
                target = self.current
                names = coordinate.split('.')
                for name in names[:-1]: target = target[name]
                target[names[-1]] = value
                with self.assertRaises(ValueError): self.invoke_owner()
                self.assertEqual(self.owner_rows(), [])
        self.current = current

    def test_capture_drift_during_binding_cannot_commit_an_owner(self):
        def drift(number, phase):
            value = {**copy.deepcopy(self.current), 'phase': phase}
            if number > 1: value['root_run_id'] = '9' * 32
            return value
        with self.assertRaises(ValueError): self.invoke_owner(rpc=drift)
        self.assertEqual(self.owner_rows(), [])

    def test_missing_unsafe_or_unattempted_journal_cannot_become_an_owner(self):
        path = Path(self.original['issue']['namespace']) / ('issue-original-attempts/' + self.original['issue']['nonce'] + '.json')
        raw = path.read_bytes()
        path.unlink()
        with self.assertRaises((ValueError, OSError)): self.invoke_owner()
        path.write_bytes(raw); path.chmod(0o644)
        with self.assertRaises((ValueError, OSError)): self.invoke_owner()
        path.chmod(0o600)
        original = self.original
        reserved = {'schema_version': 1, 'kind': 'installed_issue_workflow_request',
            'scope': original['binding']['scope'], 'request_inputs_digest': original['binding']['request_inputs_digest'],
            'issue': original['issue'], 'attempted': False}
        path.write_bytes(self.journal._H.canonical(reserved))
        with self.assertRaises(ValueError): self.invoke_owner()
        path.write_bytes(raw)
        self.assertEqual(self.owner_rows(), [])
        with self.assertRaises((ValueError, OSError)): self.invoke_owner(nonce='9' * 64)
        self.assertEqual(self.owner_rows(), [])

    def test_original_controls_request_and_configured_identity_are_not_replaceable(self):
        path = Path(self.original['issue']['namespace']) / ('issue-original-attempts/' + self.original['issue']['nonce'] + '.json')
        raw = path.read_bytes()
        injuries = [('workflow.expected_identity', '9' * 64), ('configured.identity', '9' * 64),
            ('workflow.intent.inputs.turns', 9), ('workflow.intent.inputs.permissions.push_commits', True),
            ('binding.scope.request_digest', '9' * 64), ('issue.logical_run', 'foreign_issue')]
        for coordinate, value in injuries:
            with self.subTest(coordinate=coordinate):
                changed = copy.deepcopy(self.original); target = changed
                names = coordinate.split('.')
                for name in names[:-1]: target = target[name]
                target[names[-1]] = value
                path.write_bytes(self.journal._H.canonical(changed))
                with self.assertRaises(ValueError): self.invoke_owner()
                self.assertEqual(self.owner_rows(), [])
        path.write_bytes(raw)

    def test_replay_cannot_rebind_another_root_or_uncertain_owner(self):
        bound = self.invoke_owner()['result']
        reference = bound['output']['owner']
        original = read_artifact(self.repo, reference)
        self.current['root_run_id'] = '9' * 32
        with self.assertRaises(ValueError): self.invoke_owner()
        self.assertEqual(read_artifact(self.repo, reference), original)
        self.current['root_run_id'] = original['root_run_id']
        with Ledger(self.repo, self.plan['logical_run'], None) as ledger:
            with ledger.transaction():
                ledger.db.execute("UPDATE operations SET state='uncertain' WHERE kind='issue_original_owner'")
        for phase in ('bindings', 'execute', 'reconcile', 'validate_checkpoint'):
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                self.invoke_owner(phase=phase, checkpoint=bound)
        self.assertEqual(len(self.owner_rows()), 1)
        self.assertEqual(self.owner_rows()[0]['state'], 'uncertain')

    def test_request_drift_before_commit_rolls_back_the_owner(self):
        path = Path(self.original['issue']['namespace']) / self.original['issue']['request_reference']
        raw = path.read_bytes()
        def drift(number, phase):
            if number == 3: path.write_bytes(raw + b' ')
            return {**copy.deepcopy(self.current), 'phase': phase}
        try:
            with self.assertRaises(ValueError): self.invoke_owner(rpc=drift)
            self.assertEqual(self.rpc_calls, 3)
            self.assertEqual(self.owner_rows(), [])
        finally:
            path.write_bytes(raw)
        self.assertEqual(self.engine.calls['start'], 1)

    def test_changed_original_journal_cannot_replace_retained_binding_evidence(self):
        bound = self.invoke_owner()['result']
        path = Path(self.original['issue']['namespace']) / ('issue-original-attempts/' + self.original['issue']['nonce'] + '.json')
        raw = path.read_bytes(); changed = copy.deepcopy(self.original)
        changed['binding']['prepared_digest'] = '9' * 64
        path.write_bytes(self.journal._H.canonical(changed))
        try:
            with self.assertRaisesRegex(ValueError, 'capture'):
                self.invoke_owner()
            self.assertEqual(len(self.owner_rows()), 1)
        finally:
            path.write_bytes(raw)
        self.assertEqual(self.invoke_owner()['result'], bound)
        self.assertEqual(read_artifact(self.repo, bound['output']['original_capture']), self.original)

    def test_fixed_owner_precedes_the_original_walk_without_disposal(self):
        import yaml
        root = package.ROOT / 'workflows/issue-alternatives-repository.yml'
        document = yaml.safe_load(root.read_bytes())
        self.assertEqual(set(document['jobs']), {'request', 'prepare', 'owner', 'analysis', 'finalize_assessments'})
        finalizer=document['jobs']['finalize_assessments']
        self.assertEqual(finalizer['if'], '${{ false }}')
        self.assertEqual(finalizer['needs'], ['analysis'])
        self.assertEqual(document['jobs']['owner']['with']['operation'], OPERATION)
        self.assertEqual(document['jobs']['prepare']['with']['operation'], 'prepare_issue')
        self.assertEqual(document['jobs']['request']['with']['operation'], 'issue_alternatives_snapshot_request')
        self.assertEqual(document['jobs']['owner']['needs'], ['prepare'])
        descriptor = package.parse_descriptor((package.ROOT / 'plugin.yaml').read_bytes())
        for entry in descriptor['skills']:
            if entry['name'] in ('dk-issue-alternatives', 'dk-alternatives-review'):
                self.assertNotEqual(entry['workflow'], 'workflows/issue-alternatives-repository.yml')
        self.assertEqual(document['jobs']['analysis']['uses'], 'workflows/alternatives.yml')
        self.assertEqual(document['jobs']['analysis']['needs'], ['prepare', 'owner'])
        self.assertNotIn('dispose', document['jobs'])


class CompatibilityOwner(OwnerFixture):
    entry = 'dk-alternatives-review'

    def setUp(self):
        # Exercise the original O1 fixture's second declared entry rather than
        # rewrite any positively retained journal or manufacture owner rows.
        with patch.object(journal_fixture, 'ENTRY', self.entry):
            super().setUp()

    def test_compatibility_owner_preserves_original_entry_and_whole_problem_route(self):
        result = self.invoke_owner()['result']
        owner = read_artifact(self.repo, result['output']['owner'])
        self.assertEqual(owner['package']['skill'], self.entry)
        self.assertEqual(owner['provenance']['skill'], self.entry)
        self.assertEqual(self.plan['issue_subject']['controls']['entry'], self.entry)
        self.assertEqual(self.plan['tasks'][0]['alternatives']['entry'], self.entry)
        self.assertEqual(self.plan['tasks'][0]['alternatives']['delegate'], 'dk-issue-alternatives')
        self.assertEqual(self.engine.calls['start'], 1)

    def test_canonical_entry_cannot_replace_the_original_compatibility_capture(self):
        path = Path(self.original['issue']['namespace']) / ('issue-original-attempts/' + self.original['issue']['nonce'] + '.json')
        raw = path.read_bytes(); changed = copy.deepcopy(self.original)
        for workflow in (changed['workflow'], changed['binding']['workflow']):
            workflow['intent']['inputs']['entry'] = 'dk-issue-alternatives'
        path.write_bytes(self.journal._H.canonical(changed))
        try:
            with self.assertRaises(ValueError): self.invoke_owner()
            self.assertEqual(self.owner_rows(), [])
        finally:
            path.write_bytes(raw)
