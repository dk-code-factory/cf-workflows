"""Finite pure CI contracts; installed selectors require separate runtime approval.

Only the gh low-level transport is scripted in helper composition. Engine read
ports below are explicitly SCRIPTED contract data, never runtime acceptance.
"""
from contextlib import closing
import copy
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

import yaml

from cf_workflows import admission, dk_ci, dk_pr_fix, package, runtime_package
from tests import public_entry_ci_fixture as fixture
from tests.ci_grant_witness import WitnessBoundary, closed_schedule
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_feedback_evidence import Closure
from tests.installed_session_component import Leaf
from tests.current_ci_5522_original_component import (CIRuntimeBoundary, EMPTY_TABLES, INCOMPLETE,
    LEDGER_TABLES, action_input, verify_engine_records, verify_helper_state, verify_result)
from tests.test_ci_grant_fixture import Fixture, stub
from tests.test_ci_grant_witness import Fixture as WitnessFixture
from tests.test_installed_ci import CICase, INPUTS
from tests.test_ci_runtime_registry_capture import empty_engine
from tests.test_admission import FakeTransport

import action
import git_fixture
from prfix.core import STATE_ENV, read_artifact, state_directory
from prfix import registry


def admitted(case, name, **changes):
    request = fixture.Case(name).public_request()['inputs']
    args = dict(request=request['request'], deployment=request['deployment'],
        configuration=request['configuration'], repository=case.root,
        transport=FakeTransport(), home=case.base / 'home')
    return dk_ci.preflight(**{**args, **changes})


def read_rows(path, tables):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
        db.row_factory = sqlite3.Row
        return {table:[dict(row) for row in db.execute('SELECT * FROM ' + table)] for table in tables}


def compose_actions(case, name, *, inline_ci=False):
    """All original helper executes; engine record envelopes are SCRIPTED ports.

    Expected argv are already signed04099de. No expected sequence is derived
    from the actual recording. No accepted CI/native SQL row is manufactured.
    """
    namespace = case.base / 'helper-state'; namespace.mkdir(mode=0o700)
    case.state_dir = str(namespace)
    mounted = patch.dict(os.environ, {STATE_ENV:str(namespace)})
    mounted.start(); case.addCleanup(mounted.stop)
    state_directory(case.root, create=True)
    case.log = namespace / 'fixture-observations/gh.jsonl'
    case.log.parent.mkdir(mode=0o700); case.log.write_bytes(b''); case.log.chmod(0o600)
    case.world(fixture.descriptor(name))
    admission_result = admitted(case, name)
    case.assertEqual(admission_result['preflight'], 'admitted', admission_result)
    inputs = admission_result['inputs']
    reference = git_fixture.stage_request(case, admission_result['state']['request_document'])
    controls = {**{k:v for k,v in inputs.items() if k != 'request'}, 'entry':'dk-ci', 'mode':'fix'}
    records, phases = [], []
    plan_reference = snapshot_reference = None
    expected = fixture.transcript(name)
    inline = None
    if inline_ci:
        staged = case.base / 'inline-ci-package'
        runtime_package.stage(staged)
        graph = yaml.safe_load((staged / 'workflows/ci-poll.yml').read_bytes())
        inline = graph['jobs']['observe']['steps'][0]
        case.assertEqual((inline['id'], inline['argv'], inline['input']),
            ('ci', ['python3', '-B', '/actions/helpers/action.py', 'ci'], {'plan':'${{ inputs.plan }}'}))
    for i, operation in enumerate(expected['operations']):
        payload = ({'request':reference} if operation == 'snapshot_request' else
            {'snapshot':snapshot_reference, 'controls':controls} if operation == 'prepare' else {'plan':plan_reference})
        context = {'operation_key':'SCRIPTED-engine-port-' + str(i), 'execution_fingerprint':'f' * 64}
        envelope = {'protocol':'action-v1', 'context':context, 'input':payload}
        before = len(case.calls)
        binding = action.handle(operation, {**envelope, 'phase':'bindings'}, case.root, case.provider)
        case.assertEqual(binding['phase'], 'bindings'); case.assertEqual(len(case.calls), before)
        phases.append((operation, 'bindings', 0))
        record = {'input':{'operation':operation, 'payload':copy.deepcopy(payload)}, 'context':context}
        if inline is not None and operation == 'ci':
            payload = {key:plan_reference for key in inline['input']}
            context.update(job_id='observe', step_id=inline['id'])
            envelope['input'] = payload
            record['input'] = copy.deepcopy(payload)
            record['contract'] = {'effect':inline['effect']}
        try:
            result = action.handle(operation, {**envelope, 'phase':'execute'}, case.root, case.provider)['result']
        except ValueError as error:
            case.assertEqual((name, operation, str(error)), ('failure','completion',INCOMPLETE))
            record.update(state='admitted', error=str(error))
        else:
            record.update(state='completed', result=result)
            if operation == 'snapshot_request': snapshot_reference = result['output']['snapshot']
            if operation == 'prepare': plan_reference = result['output']['plan']
            # Completed completion validation would cause additional fresh gh
            # readiness reads and is expressly outside this lookup-only proof.
            if operation != 'completion':
                count = len(case.calls)
                valid = action.handle(operation, {**envelope, 'phase':'validate_checkpoint',
                    'checkpoint':{'result':result}}, case.root, case.provider)
                case.assertIs(valid['valid'], True); case.assertEqual(len(case.calls), count)
                phases.append((operation, 'validate_checkpoint', 0))
        segment = expected['segments'][i]
        case.assertEqual(len(case.calls) - before, segment['rows'], operation)
        phases.append((operation, 'execute', len(case.calls) - before)); records.append(record)
    closed_schedule([argv[1:] for argv,_ in case.calls], [list(row) for row in fixture.commands(name)],
                    fixture.witness_schedule(name))
    for argv,data in case.calls:
        case.assertEqual(data or b'', stub.canonical(case.manifest['graphql']['input']) if argv[1:6] ==
            ['api','--hostname','github.com','--method','POST'] else b'')
    case.assertTrue(all(row['accepted'] and row['case'] == fixture.descriptor(name) for row in case.rows()))
    if name == 'failure': case.assertEqual(case.log.stat().st_size, 69798)
    return dict(plan=read_artifact(case.root, plan_reference), actions=records,
        admission=admission_result, phases=phases)


def compose(case, name, *, inline_ci=False):
    proof = compose_actions(case, name, inline_ci=inline_ci)
    plan, records = proof['plan'], proof['actions']
    namespace = Path(case.state_dir)
    # Empty engine schema is only collector linkage. There are no synthetic
    # runs, attempts or accepted action/native SQL records in this proof.
    engine = empty_engine(case.root)
    closure = Closure(case.base, namespace, case.base / 'helper-closure', time.monotonic() + 1.5).capture(engine)
    root = Path(closure['directory'])
    ledger = read_rows(root / ('ledger-' + closure['ledgers'][0]), LEDGER_TABLES)
    artifacts = {r:(root / r.replace('/','-')).read_bytes() for r in closure['references']}
    preparations = {n:admission.load_json((root / ('preparation-' + n)).read_bytes())
                    for n in closure['preparation_receipts'] if not n.endswith('.request.json')}
    verify_helper_state(case, name, plan, ledger, closure['registry'], records, artifacts, preparations)
    return dict(plan=plan, ledger=ledger, registry=closure['registry'], actions=records, artifacts=artifacts,
        preparations=preparations, admission=proof['admission'], phases=proof['phases'], closure=closure)


def scripted_result(name, *, attention=True):
    """Explicit SCRIPTED engine API port, unrelated to application acceptance."""
    failed = name == 'failure'; status = 'needs_attention' if failed and attention else 'failed' if failed else 'succeeded'
    observation = {'plan_identity':'SCRIPTED-plan', 'workflow':{'run_id':'a'*32, 'status':status},
        'terminal':not (failed and attention), 'succeeded':not failed}
    value = {'run_id':'a'*32, 'target_execution':'requested', 'engine_status':copy.deepcopy(observation),
        'workflow_result':{**copy.deepcopy(observation), 'ready':not failed},
        'status':'waiting' if failed and attention else 'blocked' if failed else 'complete'}
    if failed:
        if attention: value['gates'] = {'plan_identity':'SCRIPTED-plan', 'session':{'run_id':'a'*32}, 'gates':[]}
        else: value['error'] = {'path':'workflow_result'}
    else:
        value.update(complete=True, ready=False, provisional=False)
        value['workflow_result']['outputs'] = {'complete':True, 'ready':False, 'provisional':False}
    return value



class CIHelperComposition(Fixture):
    def test_success_all_eight_helpers_and_sixty_four_commands(self):
        value = compose(self, 'success')
        self.assertEqual(value['registry']['counts'], {'observations':0,'reads':0})

    def test_prepared_inline_ci_shape_joins_actual_helper_artifact_and_state(self):
        value = compose(self, 'success', inline_ci=True)
        ci, = [a for a in value['actions'] if set(a['input']) == {'plan'}]
        self.assertEqual(action_input(self, ci), ('ci', ci['input']))
        self.assertEqual(ci['result']['output']['outcome'], 'success')
        self.assertEqual(len(self.calls), 64)
        for injury in ('foreign-job', 'foreign-step', 'extra-input', 'wrong-plan-type', 'artifact', 'operation-key'):
            changed = copy.deepcopy(value)
            damaged, = [a for a in changed['actions'] if set(a['input']) == {'plan'}]
            if injury == 'foreign-job': damaged['context']['job_id'] = 'foreign'
            if injury == 'foreign-step': damaged['context']['step_id'] = 'foreign'
            if injury == 'extra-input': damaged['input']['operation'] = 'ci'
            if injury == 'wrong-plan-type': damaged['input']['plan'] = None
            if injury == 'artifact':
                damaged['result']['evidence']['artifact'] = next(r for r in value['artifacts']
                    if r != damaged['result']['evidence']['artifact'])
            if injury == 'operation-key': damaged['context']['operation_key'] = 'foreign'
            with self.subTest(injury=injury), self.assertRaises((AssertionError, KeyError)):
                verify_helper_state(self, 'success', changed['plan'], changed['ledger'], changed['registry'],
                    changed['actions'], changed['artifacts'], changed['preparations'])

    def test_default_failure_all_five_cycles_and_original_incomplete_completion(self):
        value = compose(self, 'failure', inline_ci=True)
        self.assertEqual(len(value['ledger']['ci_observations']), 5)
        self.assertEqual(value['actions'][-1]['error'], INCOMPLETE)

    def test_configured_exception_preserves_failed_inventory_and_exact_verified_attempt(self):
        value = compose(self, 'configured-exception', inline_ci=True)
        self.assertEqual(value['registry']['counts'], {'observations':0,'reads':0})


class CIEngineAssociations(Fixture):
    def test_shared_actual_engine_associations_refuse_foreign_attempt_run_and_native_ports(self):
        # Association validation consumes genuine helper actions only. Full
        # bounded collection and helper-state checks remain in CIHelperComposition.
        proof = compose_actions(self, 'success', inline_ci=True)
        # Explicit SCRIPTED engine read dictionaries wrap genuine helper output;
        # these are never inserted as accepted engine/native SQLite records.
        root = {'id':'a'*32, 'workflow_ref':fixture.WORKFLOW}
        attempts, actions = [], []
        for i, actual in enumerate(proof['actions']):
            attempt = {'id':'SCRIPTED-attempt-' + str(i), 'run_id':root['id'], 'job_id':'helper',
                'step_id':'execute', 'iteration':i, 'number':1, 'started_at':str(i).zfill(3)}
            context = {**actual['context'], **{k:attempt[k] for k in ('run_id','job_id','step_id','iteration')},
                'attempt_id':attempt['id'], 'attempt':1}
            if set(actual['input']) == {'plan'}:
                attempt.update(run_id='b'*32, job_id='observe', step_id='ci')
                context.update({k:attempt[k] for k in ('run_id','job_id','step_id')})
            attempts.append(attempt); actions.append({**actual, 'attempt':attempt, 'context':context})
        encode = lambda rows:[{'record':fixture.canonical(r)} for r in rows]
        inline_run = {'id':'b'*32, 'workflow_ref':'workflows/ci-poll.yml'}
        engine = {'runs':encode([root, inline_run]), 'attempts':encode(attempts), 'action_attempts':encode(actions),
            'workers':[], 'messages':[]}
        self.assertEqual(len(verify_engine_records(self, engine)), 8)
        for injury in ('attempt','run','worker','native','duplicate','inline-workflow','inline-effect'):
            changed = copy.deepcopy(engine)
            if injury == 'attempt':
                action_record = json.loads(changed['action_attempts'][0]['record'])
                action_record['context']['attempt_id'] = 'foreign'
                changed['action_attempts'][0]['record'] = fixture.canonical(action_record)
            if injury == 'run': changed['runs'] = []
            if injury == 'worker': changed['workers'] = [{'record':b'{}'}]
            if injury == 'native':
                attempt = {**attempts[0], 'agent_task':{'input':{}}}; changed['attempts'][0]['record'] = fixture.canonical(attempt)
            if injury == 'duplicate': changed['action_attempts'].append(changed['action_attempts'][0])
            if injury == 'inline-workflow':
                changed['runs'][1]['record'] = fixture.canonical({**inline_run, 'workflow_ref':'workflows/foreign.yml'})
            if injury == 'inline-effect':
                damaged = json.loads(changed['action_attempts'][4]['record'])
                damaged['contract']['effect'] = 'pure'
                changed['action_attempts'][4]['record'] = fixture.canonical(damaged)
            with self.subTest(injury=injury), self.assertRaises((AssertionError,KeyError)):
                verify_engine_records(self, changed)
