"""Original main preparation and helpers; native delivery envelopes are SCRIPTED.

No engine/YAML execution or public installed-entry qualification is claimed.
"""
import copy
import json
from pathlib import Path
from unittest.mock import patch

import yaml

from test_dk_pr_review_findings import Fixture
import test_repository_drafting_prepare as compiler_tests
import test_repository_drafting_lifecycle as lifecycle_tests
from test_dk_pr_review import PR_URL
import action
import git_fixture
from prfix.core import Ledger, artifact, digest, read_artifact, state_directory


PROJECT = Path(__file__).resolve().parents[1] / 'cf_workflows/workflows/dk-pr-fix'


def document(name):
    return yaml.safe_load((PROJECT / 'workflows' / name).read_bytes())


class MainCase(Fixture):
    request = compiler_tests.RepositoryCompiler.request
    changes = compiler_tests.RepositoryCompiler.changes
    invoke = lifecycle_tests.RepositoryCase.invoke
    deliver_native = lifecycle_tests.RepositoryCase.deliver_native

    def controls(self):
        main = document('main.yml')['on']['workflow_call']['inputs']
        wrapper = document('commit-message.yml')
        declared = wrapper['on']['workflow_call']['inputs']
        controls = {key: copy.deepcopy(value['default']) for key, value in main.items()
                    if key != 'request' and 'default' in value}
        for key, value in wrapper['jobs']['drafting']['with'].items():
            if key == 'request':
                continue
            controls[key] = copy.deepcopy(declared[key]['default']) if value == '${{ inputs.' + key + ' }}' else value
        return controls

    def preparation(self, operation, payload, *, key, phase='execute', checkpoint=None, provider=None):
        envelope = {'protocol': 'action-v1', 'phase': phase,
                    'input': {'operation': operation, 'payload': payload},
                    'context': {'operation_key': key, 'execution_fingerprint': 'exec-main-repository'}}
        if checkpoint is not None:
            envelope['checkpoint'] = {'result': checkpoint}
        with patch.object(action, 'GitHub', side_effect=AssertionError('repository route cannot construct PR provider')):
            return action.handle('invoke', envelope, self.root, provider=provider)

    def staged(self, request=None, *, key='main-request', entry='dk-commit-message'):
        relative = git_fixture.stage_request(self, self.request() if request is None else request)
        # The exact payload G1 adds to main; OLD must reach its snapshot guard.
        result = self.preparation('snapshot_request', {'request': relative, 'entry': entry}, key=key)['result']
        return relative, result['output']['snapshot'], result

    def prepared(self, *, key='main-prepare', run='main_drafting'):
        relative, snapshot, _ = self.staged(self.request(logical_run=run), key=key + '-request')
        payload = {'snapshot': snapshot, 'controls': self.controls()}
        result = self.preparation('prepare', payload, key=key)['result']
        self.reference = result['output']['plan']
        self.plan = read_artifact(self.root, self.reference)
        self.task_id = self.plan['tasks'][0]['id']
        return relative, payload, result

    def counts(self):
        with Ledger(self.root, self.plan['logical_run'], None, read_only=True) as ledger:
            return {table: ledger.db.execute('SELECT count(*) FROM ' + table).fetchone()[0]
                    for table in ('groups', 'claims', 'submissions', 'accepted_reports', 'reservations', 'publication_intents')}


class MainRoute(MainCase):
    def test_main_request_to_original_native_lifecycle_and_typed_completion(self):
        self.changes()
        try:
            _, _, prepared = self.prepared()
        except ValueError as error:
            print('MAIN_ROUTE_CAUSAL ' + json.dumps({'type': type(error).__name__, 'message': str(error)}), flush=True)
            raise
        self.assertIsNone(self.plan['pr'])
        self.assertEqual(self.plan['target']['entry'], 'dk-commit-message')
        self.assertEqual(self.plan['turns'], 8)
        self.assertEqual(self.plan['limits']['review_cycles'], 5)
        self.assertEqual(self.plan['stages'][0]['groups'][0]['tasks'], [{'id': self.task_id}])
        self.assertEqual([prepared['output'][key] for key in
                          ('merge_authorized', 'findings_authorized', 'approval_authorized', 'fork_ci_authorized')], [False] * 4)
        self.assertFalse(self.invoke('alignment_gate')['result']['output']['ready'])
        claimed = self.invoke('claim', {'task': self.task_id, 'turns': 8, 'cycle': 1})['result']['output']
        self.assertTrue(claimed['invoke'])
        self.assertEqual(claimed['task_input']['snapshot']['target'], self.plan['target'])
        self.assertEqual([x['id'] for x in claimed['task_input']['task']['checklist']], ['assignment', 'evidence', 'scope'])
        accepted = self.deliver_native(claimed)
        self.assertTrue(accepted['output']['complete'], accepted)
        self.assertTrue(self.invoke('task_status', {'claim': claimed['claim']})['result']['output']['complete'])
        coverage = self.invoke('coverage')['result']['output']
        self.assertTrue(coverage['settled'])
        self.assertEqual(coverage['reports'], [accepted['output']['report']])
        done = self.invoke('completion')['result']['output']
        self.assertEqual(done['kind'], 'repository_drafting_completion')
        self.assertTrue(done['complete'])
        self.assertEqual([done[x] for x in ('ready', 'verified', 'clean_review')], [False] * 3)
        self.assertEqual(self.counts(), {'groups': 0, 'claims': 1, 'submissions': 1, 'accepted_reports': 1,
                                        'reservations': 0, 'publication_intents': 0})

    def test_original_graph_and_revalidation_carry_the_unchanged_native_route(self):
        main = document('main.yml')
        self.assertEqual(main['jobs']['request']['with']['payload'],
                         {'request': '${{ inputs.request }}', 'entry': '${{ inputs.entry }}'})
        for source, job, target in [('commit-message.yml', 'drafting', 'main.yml'),
                                    ('main.yml', 'cycles', 'cycle.yml'), ('cycle.yml', 'stages', 'stage.yml'),
                                    ('stage.yml', 'tasks', 'batch.yml'), ('batch.yml', 'groups', 'group.yml'),
                                    ('group.yml', 'tasks', 'task.yml'), ('task.yml', 'native', 'native.yml')]:
            with self.subTest(source=source):
                self.assertEqual(document(source)['jobs'][job]['uses'], 'workflows/' + target)
        self.assertEqual(document('helper.yml')['jobs']['action']['steps'][0]['revalidation']['values'],
                         ['snapshot_request', 'prepare'])
        self.assertEqual(set(document('task.yml')['jobs']), {'prepare', 'native', 'checklist', 'status', 'retry'})
        self.assertEqual(main['jobs']['cycles']['repeat']['max-attempts'], '${{ needs.prepare.outputs.result.limits.review_cycles }}')
        self.assertEqual(self.controls()['limits']['review_cycles'], 5)
        self.assertEqual(self.controls()['turns'], 8)


class MainReplay(MainCase):
    def test_first_request_snapshot_replay_and_all_preparation_phase_currentness(self):
        self.changes()
        request = self.request(logical_run='main_replay')
        relative, snapshot, original = self.staged(request)
        base = state_directory(self.root)
        path = base / relative
        path.write_bytes(b'{"repository":"github.com/foreign/repo","instructions":"foreign"}')
        payload = {'request': relative, 'entry': 'dk-commit-message'}
        self.assertEqual(self.preparation('snapshot_request', payload, key='main-request')['result'], original)
        # Lose only the final operation receipt; retained first-read evidence wins.
        receipt = base / 'preparations' / (digest(['snapshot_request', 'main-request']) + '.json')
        receipt.unlink()
        self.assertEqual(self.preparation('snapshot_request', payload, key='main-request')['result'], original)
        self.assertEqual(read_artifact(self.root, snapshot), request)
        controls = self.controls(); inputs = {'snapshot': snapshot, 'controls': controls}
        result = self.preparation('prepare', inputs, key='prepare-replay')['result']
        self.reference = result['output']['plan']; self.plan = read_artifact(self.root, self.reference)
        for phase in ('bindings', 'execute', 'validate_checkpoint', 'reconcile'):
            with self.subTest(current=phase):
                value = self.preparation('prepare', inputs, key='prepare-replay', phase=phase, checkpoint=result)
                if phase == 'validate_checkpoint': self.assertTrue(value['valid'])
                elif phase != 'bindings': self.assertEqual(value['result'], result)
        for changed in ({**inputs, 'snapshot': artifact(self.root, self.request(logical_run='different'))},
                        {**inputs, 'controls': {**controls, 'entry': 'dk-issue'}}):
            with self.assertRaisesRegex(ValueError, 'identity conflict'):
                self.preparation('prepare', changed, key='prepare-replay')
        source = self.root / 'AGENTS.md'; source.write_bytes(source.read_bytes() + b'\nChanged governing source.\n')
        for phase in ('bindings', 'execute', 'validate_checkpoint', 'reconcile'):
            with self.subTest(stale=phase), self.assertRaises(ValueError):
                self.preparation('prepare', inputs, key='prepare-replay', phase=phase, checkpoint=result)
        self.assertEqual(self.counts()['claims'], 0)

    def test_saved_preparation_requires_original_request_and_existing_canonical_owner(self):
        self.changes()
        _, inputs, result = self.prepared(key='original', run='original')
        original_plan = self.plan
        _, _, foreign = self.prepared(key='foreign', run='foreign')
        self.plan = original_plan
        base = state_directory(self.root)
        receipt_path = base / 'preparations' / (digest(['prepare', 'original']) + '.json')
        receipt_bytes = receipt_path.read_bytes(); receipt = json.loads(receipt_bytes)
        evidence = read_artifact(self.root, receipt['artifact'])
        evidence['result']['output']['plan'] = foreign['output']['plan']
        receipt['artifact'] = artifact(self.root, evidence)
        receipt_path.write_text(json.dumps(receipt))
        for phase in ('bindings', 'execute', 'validate_checkpoint', 'reconcile'):
            with self.subTest(foreign=phase), self.assertRaisesRegex(ValueError, 'snapshot differs'):
                self.preparation('prepare', inputs, key='original', phase=phase, checkpoint=result)
        receipt_path.write_bytes(receipt_bytes)
        with Ledger(self.root, self.plan['logical_run'], None) as ledger:
            ident = digest(['drafting_prepare_binding', self.plan['logical_run']])
            row = tuple(ledger.db.execute('SELECT * FROM operations WHERE id=?', (ident,)).fetchone())
            for injury in ('missing', 'foreign'):
                if injury == 'missing': ledger.db.execute('DELETE FROM operations WHERE id=?', (ident,))
                else: ledger.db.execute('UPDATE operations SET input=? WHERE id=?', ('0' * 64, ident))
                try:
                    for phase in ('bindings', 'execute', 'validate_checkpoint', 'reconcile'):
                        with self.subTest(owner=injury, phase=phase), self.assertRaises(ValueError):
                            self.preparation('prepare', inputs, key='original', phase=phase, checkpoint=result)
                finally:
                    ledger.db.execute('DELETE FROM operations WHERE id=?', (ident,))
                    ledger.db.execute('INSERT INTO operations VALUES(?,?,?,?,?)', row)
        self.assertEqual(self.counts()['claims'], 0)


class MainRefusals(MainCase):
    def test_repository_variants_and_control_authority_refuse_without_native_or_provider(self):
        for index, (request, entry) in enumerate([
                (self.request(), ''), (self.request(), 'unknown'),
                ({**self.request(), 'pr': PR_URL}, 'dk-commit-message'),
                ({**self.request(), 'authorizations': {}}, 'dk-commit-message'),
                ({'issue': 'github.com/owner/repo/1', 'instructions': 'Issue'}, 'dk-commit-message')]):
            with self.subTest(entry=entry, request=request), self.assertRaises(ValueError):
                self.staged(request, key='refuse-' + str(index), entry=entry)
        # Both original repository drafting entries now admit their snapshots.
        _, issue_snapshot, _ = self.staged(self.request(), key='issue-request', entry='dk-issue')
        self.assertEqual(read_artifact(self.root, issue_snapshot)['repository'], 'github.com/owner/repo')
        self.changes()
        _, snapshot, _ = self.staged(self.request(logical_run='controls'), key='controls-request')
        for key, value in [('entry', 'dk-issue'), ('permissions', {'push_commits': True}),
                           ('prompts', [{'text': 'custom'}]), ('policy', {'requirements': 'custom'}),
                           ('assignment_contract', 'cf-initial-assignment-v1')]:
            controls = {**self.controls(), key: value}
            with self.subTest(control=key), self.assertRaises(ValueError):
                self.preparation('prepare', {'snapshot': snapshot, 'controls': controls}, key='control-' + key)
        self.assertEqual(list((state_directory(self.root) / 'runs').glob('*')), [])

    def test_original_pr_snapshot_defaults_and_compiler_use_the_genuine_pr_provider(self):
        # The base fixture models incoming review; this fix-mode regression owns its PR.
        self.github = type(self.github)(self.commit, self.target, author=1, viewer=1)
        request = {'pr': PR_URL, 'instructions': 'Draft a commit message.', 'logical_run': 'original_pr'}
        relative = git_fixture.stage_request(self, request)
        first = self.preparation('snapshot_request', {'request': relative}, key='pr-original')['result']['output']['snapshot']
        second = self.preparation('snapshot_request', {'request': relative, 'entry': ''}, key='pr-empty-entry')['result']['output']['snapshot']
        self.assertEqual(first, second)
        result = self.preparation('prepare', {'snapshot': first, 'controls': self.controls()},
                                  key='pr-prepare', provider=self.github)['result']['output']
        plan = read_artifact(self.root, result['plan'])
        self.assertNotIn('target', plan)
        self.assertEqual(plan['pr']['url'], PR_URL)
        self.assertEqual(self.github.calls['write'], 0)
