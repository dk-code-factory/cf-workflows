"""Original-owner capture joins over explicit journal, request and RPC values."""
import copy
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import core, issue_alternatives as issue, issue_deadline, issue_original as records, runtime_controls as runtime

ROOT = Path('/unit/issue-owner')
NAMESPACE = Path('/unit/state/agent-workflow/plugin-state/repositories') / hashlib.sha256(b'/unit/repo').hexdigest() / 'cf-workflows/ledger'


def owner_values(entry='dk-issue-alternatives'):
    request = {'repository': 'github.com/owner/repo', 'instructions': 'Preserve the whole issue.', 'logical_run': 'original_issue'}
    nonce = 'd' * 64; request_ref = 'requests/' + core.digest(request) + '.json'
    scope = {'version': 1, 'skill': entry, 'request_id': 'original', 'workspace': '/unit/repo',
        'original_root': '/unit/installed', 'original_digest': 'a' * 64, 'host_digest': 'b' * 64,
        'request_digest': core.digest(request)}
    captured = {'request': request_ref, 'owner_nonce': nonce, 'tasks': ['issue-alternatives'],
        'finalizers': [], 'reviewers': [], 'adapters': {}, 'limits': {}, 'permissions': {'push_commits': False},
        'ci': False, 'merge_method': 'squash', 'accounts': {}, 'settings': {}, 'resources': {}, 'turns': 8,
        'entry': entry, 'assignment_contract': 'legacy'}
    controls = {key: copy.deepcopy(value) for key, value in captured.items()
        if key not in ('request', 'owner_nonce', 'permissions', 'assignment_contract', 'entry')}
    controls.update(entry=entry, mode='review', permissions={}, assignment_contract='legacy')
    package = {'name': 'cf-workflows', 'version': '1.0', 'engine_version': 'unit-version', 'skill': entry,
        'workflow': records.TARGET, 'digest': 'c' * 64, 'host_digest': scope['host_digest']}
    package_key = core.digest({'source': scope['original_digest'], 'host': scope['host_digest'], 'skill': entry, 'target': records.TARGET})
    workflow = {'intent': {'scope': copy.deepcopy(scope), 'derived_root': str(Path('/unit/state/cf-workflows/installed-sessions') /
        records.key(scope) / 'packages' / package_key), 'derived_digest': package['digest'],
        'inputs': captured, 'secret_refs': {'github_token': 'CF_WORKFLOWS_GITHUB_TOKEN'}},
        'expected_pure_identity': 'e' * 64, 'expected_identity': 'f' * 64}
    pure = {'version': 1, 'kind': 'dispatcher-plan-pure-v1', 'bound': True,
        'selection_binding': 'captured-config-only', 'execution_authority': 'none',
        'selected_role': 'selected', 'selected_runtime': 'unit-runtime@1', 'identity': 'e' * 64,
        'original_package_digest': scope['original_digest'], 'derived_package_digest': package['digest'],
        'host_digest': scope['host_digest'], 'request_digest': scope['request_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'inputs_digest': hashlib.sha256(b'dispatcher-pure-v1\0' + runtime.go_json(captured)).hexdigest()}
    original = {'schema_version': 1, 'kind': 'installed_issue_workflow_request', 'attempted': True,
        'binding': {'scope': copy.deepcopy(scope), 'prepared_digest': '1' * 64,
            'workflow': {key: copy.deepcopy(value) for key, value in workflow.items() if key != 'expected_identity'},
            'pure': pure, 'request_inputs_digest': '2' * 64, 'identity': copy.deepcopy(package)},
        'workflow': workflow, 'configured': {'version': 1, 'bound': True, 'pending': True, 'admitted': False,
            'selection_binding': 'actual-configured-runner', 'selected_role': 'selected',
            'selected_runtime': 'unit-runtime@1', 'identity': 'f' * 64},
        'issue': {'nonce': nonce, 'namespace': str(NAMESPACE), 'request_reference': request_ref,
            'request_document_sha256': core.digest(request), 'logical_run': 'original_issue'}}
    context = {'run_id': '3' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
        'attempt_id': 'owner-attempt', 'attempt': 1, 'generation': 1,
        'operation_key': 'owner-bind', 'execution_fingerprint': '4' * 64}
    current = {'version': 1, 'phase': 'execute', 'original_action': {'workflow': 'workflows/helper.yml',
        **{key: context[key] for key in ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation')}},
        'runtime_owner': {'run_id': '5' * 32, 'generation': 2}, 'root_run_id': '6' * 32,
        'native_plan_identity': 'f' * 64, 'package': package, 'provenance': {'version': 1,
            'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
            'workspace_digest': pure['workspace_digest'], 'source_digest': scope['original_digest'],
            'host_digest': scope['host_digest'], 'skill': entry, 'purpose': 'workflow'}}
    inputs = {'plan': 'artifacts/' + '7' * 64 + '.json', 'owner_nonce': nonce}
    envelope = {'protocol': 'action-v1', 'phase': 'execute', 'context': context,
        'runtime_owner': copy.deepcopy(current['runtime_owner']),
        'input': {'operation': issue.BIND_OWNER, 'payload': inputs},
        'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': '8' * 64}}
    plan = {'fingerprint': '9' * 64, 'execution_fingerprint': context['execution_fingerprint'],
        'logical_run': 'original_issue', 'repository': {'owner': 'owner', 'name': 'repo'}, 'issue_request': request,
        'issue_subject': {'controls': controls}, 'tasks': [{'id': 'original-alternatives', 'kind': 'alternatives'}]}
    return request, original, current, inputs, envelope, plan


class IssueOwnerRules(unittest.TestCase):
    def setUp(self):
        self.request, self.original, self.current, self.inputs, self.envelope, self.plan = owner_values()
        def state_directory(root): self.assertEqual(root, ROOT); return NAMESPACE
        namespace = patch.object(core, 'state_directory', side_effect=state_directory)
        namespace.start(); self.addCleanup(namespace.stop)
        def content(root, relative):
            self.assertEqual(root, NAMESPACE)
            if relative == 'issue-original-attempts/' + self.inputs['owner_nonce'] + '.json': return records.canonical(self.original)
            self.assertEqual(relative, self.original['issue']['request_reference']); return records.canonical(self.request)
        reader = patch.object(records, 'content', side_effect=content)
        reader.start(); self.addCleanup(reader.stop)
        def rpc(descriptor, query, deadline):
            self.assertEqual((descriptor, query), (self.envelope['task_state'], {'operation': 'get_current_run'}))
            self.assertGreater(deadline, 0); return copy.deepcopy(self.current)
        reader = patch.object(runtime, '_rpc', side_effect=rpc)
        self.rpc = reader.start(); self.addCleanup(reader.stop)

    def capture(self): return issue._owner_capture(ROOT, self.plan, self.inputs, self.envelope)

    def test_current_capture_and_stale_runtime_refuse_without_owner_write(self):
        owner, original = self.capture()
        self.assertEqual((owner['root_run_id'], original), (self.current['root_run_id'], self.original))
        baseline = copy.deepcopy(self.current)
        for coordinate, value in (('native_plan_identity', '9' * 64), ('package.digest', '9' * 64),
                ('provenance.request_id', 'foreign-request'), ('provenance.source_digest', '9' * 64),
                ('provenance.workspace_digest', '9' * 64), ('package.workflow', 'workflows/main.yml'),
                ('original_action.generation', 2)):
            self.current = copy.deepcopy(baseline); target = self.current; names = coordinate.split('.')
            for name in names[:-1]: target = target[name]
            target[names[-1]] = value
            with self.subTest(coordinate=coordinate), self.assertRaises(ValueError): self.capture()

    def test_original_controls_request_and_configured_identity_are_not_replaceable(self):
        self.capture(); baseline = copy.deepcopy(self.original)
        for coordinate, value in (('workflow.expected_identity', '9' * 64), ('configured.identity', '9' * 64),
                ('workflow.intent.inputs.turns', 9), ('workflow.intent.inputs.permissions.push_commits', True),
                ('binding.scope.request_digest', '9' * 64), ('issue.logical_run', 'foreign_issue')):
            self.original = copy.deepcopy(baseline); target = self.original; names = coordinate.split('.')
            for name in names[:-1]: target = target[name]
            target[names[-1]] = value
            with self.subTest(coordinate=coordinate), self.assertRaises(ValueError): self.capture()

    def test_canonical_entry_cannot_replace_the_original_compatibility_capture(self):
        self.request, self.original, self.current, self.inputs, self.envelope, self.plan = owner_values('dk-alternatives-review')
        owner, _ = self.capture(); self.assertEqual(owner['package']['skill'], 'dk-alternatives-review')
        for workflow in (self.original['workflow'], self.original['binding']['workflow']):
            workflow['intent']['inputs']['entry'] = 'dk-issue-alternatives'
        with self.assertRaisesRegex(ValueError, 'entry identity'): self.capture()

    def test_unattempted_journal_never_supplies_original_owner_authority(self):
        self.capture(); original = self.original
        self.original = {'schema_version': 1, 'kind': 'installed_issue_workflow_request',
            'scope': original['binding']['scope'], 'request_inputs_digest': original['binding']['request_inputs_digest'],
            'issue': original['issue'], 'attempted': False}
        with self.assertRaisesRegex(ValueError, 'has not been attempted'): self.capture()

    def test_retained_owner_requires_exact_complete_row_and_original_plan_associations(self):
        owner, _ = self.capture(); reference = 'artifacts/' + 'a' * 64 + '.json'
        baseline = {'id': core.digest(['issue_original_owner', self.plan['fingerprint']]),
            'kind': 'issue_original_owner', 'input': core.digest(owner), 'state': 'complete', 'result': reference}
        row = copy.deepcopy(baseline)
        def execute(sql, parameters):
            self.assertEqual((sql, parameters), ('SELECT * FROM operations WHERE id=?', (baseline['id'],)))
            return SimpleNamespace(fetchone=lambda: copy.deepcopy(row))
        def read(root, ref): self.assertEqual((root, ref), (ROOT, reference)); return copy.deepcopy(owner)
        ledger = SimpleNamespace(db=SimpleNamespace(execute=execute))
        with patch.object(issue, 'read_artifact', side_effect=read):
            self.assertEqual(issue.retained_original_owner(ROOT, ledger, self.plan), (owner, reference))
            for field, value in (('state', 'uncertain'), ('kind', 'foreign'), ('input', '0' * 64)):
                row = {**baseline, field: value}
                with self.subTest(field=field), self.assertRaises(ValueError): issue.retained_original_owner(ROOT, ledger, self.plan)
            expected = copy.deepcopy(owner)
            for field, value in (('version', True), ('kind', 'foreign'), ('plan', '0' * 64),
                    ('repository', {'owner': 'foreign', 'name': 'repo'}), ('request', '0' * 64),
                    ('logical_run', 'foreign'), ('occurrence', 'foreign'), ('execution_fingerprint', '0' * 64)):
                owner = {**expected, field: value}
                row = {**baseline, 'input': core.digest(owner)}
                with self.subTest(association=field), self.assertRaises(ValueError):
                    issue.retained_original_owner(ROOT, ledger, self.plan)
