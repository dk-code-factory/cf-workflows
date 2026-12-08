"""Empty-finding fixer rules over literal assignments and observation readers."""
from contextlib import nullcontext
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tests.dk_pr_fix  # Import path only, without workflow fixture ancestry.
from prfix import capture, core, native_accept_source as source, ordinary_fixer as fixer, runtime_controls as rc

ROOT = Path('/unit/finding-fix')


def context_value():
    action = {'run_id': 'a' * 32, 'job_id': 'accept', 'step_id': 'accepted', 'iteration': 0,
        'attempt_id': 'accept-original', 'attempt': 1, 'generation': 1,
        'operation_key': 'accept-original', 'execution_fingerprint': 'b' * 64}
    owner = {'run_id': 'c' * 32, 'generation': 2}
    envelope = {'protocol': 'action-v1', 'phase': 'execute', 'context': action, 'runtime_owner': owner,
        'input': {'operation': 'native_accept', 'payload': {}},
        'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'd' * 64},
        'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 102_000_000_000,
            'scope': {'phase': 'execute', 'context': {k: v for k, v in action.items()
                if k != 'execution_fingerprint'}, 'runtime_owner': copy.deepcopy(owner)}}}
    before = {'version': 1, 'phase': 'execute',
        'original_action': {'workflow': 'workflows/native.yml', **{k: v for k, v in action.items()
            if k not in ('execution_fingerprint', 'operation_key')}},
        'runtime_owner': owner, 'root_run_id': 'e' * 32, 'native_plan_identity': 'f' * 64,
        'package': {'name': 'cf-workflows', 'version': '1.0', 'engine_version': 'unit-version',
            'skill': 'dk-pr-fix', 'workflow': 'workflows/main.yml', 'digest': '1' * 64, 'host_digest': '2' * 64},
        'provenance': {'version': 1, 'purpose': 'workflow', 'request_id': 'request-original',
            'request_digest': '3' * 64, 'workspace_digest': '4' * 64, 'source_digest': '5' * 64,
            'host_digest': '2' * 64, 'skill': 'dk-pr-fix'}}
    port = source.NativeAcceptPort.from_engine_envelope(envelope)
    return source.NativeAcceptContext({}, {}, {'key': '6'*64, 'input_identity': '7'*64}, {}, before,
        port, ROOT, 102, _seal=source._VALIDATED)


def assignment_values():
    task = {'id': 'finding_fix', 'kind': 'fix', 'definition': 'fixer', 'writes': True, 'required': True,
        'checklist': [{'id': 'no-change'}]}
    plan = {'mode': 'fix', 'logical_run': 'run-original', 'tasks': [
        {'id': 'review-original', 'kind': 'review', 'writes': False}, task]}
    value = {'task': copy.deepcopy(task), 'claim': 'claim-original', 'findings': [],
        'verified_existing_fixes': {}, 'snapshot': {'local_head': '8'*40}}
    return plan, value


class FindingFixRules(unittest.TestCase):
    def setUp(self):
        clock_value = SimpleNamespace(monotonic=lambda: 100, monotonic_ns=lambda: 100_000_000_000)
        for module in (rc, core, capture):
            clock = patch.object(module, 'time', clock_value);clock.start();self.addCleanup(clock.stop)
        self.plan, self.assignment = assignment_values()
        self.context = context_value();self.current = rc.strict_json(self.context.before_json)
        self.provider = object.__new__(capture.GitHub)
        self.db = Mock(spec=['execute'])
        self.commit = None
        def execute(sql, parameters=()):
            self.assertEqual((sql, parameters), ('SELECT 1 FROM local_commits WHERE id=?', ('claim-original',)))
            return SimpleNamespace(fetchone=lambda: self.commit)
        self.db.execute.side_effect = execute
        self.ledger = SimpleNamespace(db=self.db, read_only=False, _read_before_end=lambda: nullcontext())
        self.original = {'head': '8'*40, 'head_tree': '9'*40, 'index_sha256': 'a'*64, 'index_size': 10,
            'local_tree': 'b'*40, 'diff': 'unchanged', 'status_fingerprint': 'c'*64}
        self.witness = {'version': 1, 'kind': 'cf-ordinary-empty-fix-original-v1',
            'logical_run': self.plan['logical_run'], 'claim': self.assignment['claim'], 'task': 'finding_fix',
            'plan': 'artifacts/'+core.digest(self.plan)+'.json', 'capsule_key': '6'*64, 'input_identity': '7'*64,
            'assignment_sha256': core.digest(self.assignment), 'original': copy.deepcopy(self.original)}
        self.stored = copy.deepcopy(self.witness)
        self.owner = (self.plan['logical_run'], self.assignment['claim'])
        self.report = {'complete': True, 'changes': [], 'dispositions': [], 'findings': [], 'blockers': [],
            'checklist': [{'id': 'no-change', 'status': 'completed', 'evidence': ['source']}],
            'evidence': [{'id': 'source', 'path': 'AGENTS.md', 'sha256': 'd'*64}]}
        def snapshot(root, provider, plan):
            self.assertEqual((root, provider, plan), (ROOT, self.provider, self.plan))
            return copy.deepcopy(self.assignment['snapshot'])
        def original(root, snapshot):
            self.assertEqual((root, snapshot), (ROOT, self.assignment['snapshot']))
            return copy.deepcopy(self.original)
        def read(root, run, claim):
            self.assertEqual((root, run, claim), (ROOT, self.plan['logical_run'], self.assignment['claim']))
            return copy.deepcopy(self.stored)
        def lease(root):self.assertEqual(root, ROOT);return self.owner
        def source_file(root, path):self.assertEqual((root, path), (ROOT, 'AGENTS.md'));return 'd'*64
        def rpc(descriptor, query, end):
            self.assertEqual((descriptor, query, end), (self.context.port._descriptor, {'operation': 'get_current_run'}, 102))
            return copy.deepcopy(self.current)
        for target, name, reader in ((fixer.app, '_snapshot', snapshot), (fixer, 'original_state', original),
                (fixer, 'read', read), (fixer, 'lease', lease), (fixer.app, 'source_file', source_file), (rc, '_rpc', rpc)):
            port = patch.object(target, name, side_effect=reader);port.start();self.addCleanup(port.stop)
        mounted = patch.object(source.native_controls, '_files', return_value={})
        mounted.start();self.addCleanup(mounted.stop)

    def check(self, *, report=None, claim=None, terminal=False, witness=None):
        return fixer.check(self.context, ROOT, self.ledger, self.plan, self.assignment,
            self.witness if witness is None else witness, report=report, claim=claim,
            terminal=terminal, provider=self.provider)

    def test_original_empty_assignment_is_finite_not_a_generic_writer_grant(self):
        fixer.assignment(self.plan, self.assignment)
        for injury in ('findings','verified-fix','other-task','controlled','writes','mode'):
            changed=copy.deepcopy(self.assignment);plan=copy.deepcopy(self.plan)
            if injury=='findings':changed['findings']=[{'id':'foreign'}]
            elif injury=='verified-fix':changed['verified_existing_fixes']={'foreign':{}}
            elif injury=='other-task':changed['task']=plan['tasks'][0]
            elif injury=='controlled':changed['task']['agent']={'reasoning_effort':'high'}
            elif injury=='writes':changed['task']['writes']=False
            else:plan['mode']='review'
            with self.subTest(injury=injury),self.assertRaises(rc.RuntimeUnavailable):fixer.assignment(plan,changed)

    def test_changed_reports_refuse_before_original_git_and_sql_effects(self):
        self.check(report=copy.deepcopy(self.report))
        for field,value in (('changes',[{'path':'AGENTS.md'}]),('findings',[{'id':'new'}]),
                            ('dispositions',[{'id':'unknown'}]),('complete',False)):
            report=copy.deepcopy(self.report);report[field]=value
            with self.subTest(field=field),self.assertRaises(rc.RuntimeUnavailable):self.check(report=report)
        self.assertTrue(all(call.args[0].startswith('SELECT ') for call in self.db.execute.call_args_list))

    def test_fixer_task_requires_exact_declared_kind_definition_and_boolean_flags(self):
        fixer.task(self.plan, self.assignment['task'])
        for key, value in (('kind', 'review'), ('definition', 'reviewer'), ('required', False),
                ('writes', 1), ('required', 1), ('native_control', {}), ('supplied_skill', {})):
            plan = copy.deepcopy(self.plan);task = plan['tasks'][-1];task[key] = value
            with self.subTest(key=key, value=value),self.assertRaises(rc.RuntimeUnavailable):fixer.task(plan, task)
        plan=copy.deepcopy(self.plan);plan['tasks'].append(copy.deepcopy(plan['tasks'][-1]))
        with self.assertRaises(ValueError):fixer.task(plan,plan['tasks'][-1])

    def test_witness_binding_refuses_changed_identity_assignment_plan_or_original_state(self):
        self.check()
        for key,value in (('capsule_key','0'*64),('input_identity','0'*64),('assignment_sha256','0'*64),
                ('plan','artifacts/'+'0'*64+'.json'),('original',{'index_sha256':'0'*64})):
            witness=copy.deepcopy(self.witness);witness[key]=value
            # A self-consistent retained row still cannot change its independent inputs.
            self.stored=copy.deepcopy(witness)
            with self.subTest(key=key),self.assertRaises(rc.RuntimeUnavailable):self.check(witness=witness)
        self.stored=copy.deepcopy(self.witness)
        self.commit=(1,)
        with self.assertRaises(rc.RuntimeUnavailable):self.check()

    def test_missing_retained_witness_and_current_owner_drift_refuse_without_repair(self):
        self.check()
        self.stored=None
        with self.assertRaises(rc.RuntimeUnavailable):self.check()
        self.stored=copy.deepcopy(self.witness);self.current['runtime_owner']['generation']+=1
        with self.assertRaises(rc.RuntimeUnavailable):self.check()

    def test_terminal_claim_accepts_only_original_terminal_identity_and_unclaimed_or_owned_lease(self):
        original={'id':'claim-original','task':'finding_fix','state':'complete'}
        for state in ('complete', 'optional_failed'):
            for owner in (None, ('run-original','claim-original')):
                self.owner=owner;self.check(claim={**original,'state':state}, terminal=True)
        for changed in ({**original,'id':'foreign'}, {**original,'task':'review'}, {**original,'state':'claimed'}):
            with self.subTest(claim=changed),self.assertRaises(rc.RuntimeUnavailable):self.check(claim=changed, terminal=True)
        self.owner=('foreign','foreign')
        with self.assertRaises(rc.RuntimeUnavailable):self.check(claim=original, terminal=True)

    def test_fix_selection_is_exact(self):
        self.assertTrue(fixer.selected({'id':'finding_fix'}))
        for value in ({}, {'id':'finding_fix_other'}, {'id':'FINDING_FIX'}):self.assertFalse(fixer.selected(value))
