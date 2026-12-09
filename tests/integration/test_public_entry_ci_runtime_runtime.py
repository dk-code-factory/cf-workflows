"""Tests that require the real agent-workflow engine."""
from test_public_entry_ci_runtime import *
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
from cf_workflows import admission, dk_ci, dk_pr_fix, package
from tests import public_entry_ci_fixture as fixture
from tests.ci_grant_witness import WitnessBoundary, closed_schedule
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_feedback_evidence import Closure
from tests.installed_session_component import Leaf
from tests.public_entry_ci_component import (CIRuntimeBoundary, EMPTY_TABLES, INCOMPLETE,
    LEDGER_TABLES, verify_engine_records, verify_helper_state, verify_result)
from tests.test_ci_grant_fixture import Fixture, stub
from tests.test_ci_grant_witness import Fixture as WitnessFixture
from tests.test_installed_ci import CICase, INPUTS
from tests.test_ci_runtime_registry_capture import empty_engine
from tests.test_admission import FakeTransport
import action
import git_fixture
from prfix.core import STATE_ENV, read_artifact, state_directory
from prfix import registry
import test_public_entry_ci_runtime as _offline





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


def compose(case, name):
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
    plan = read_artifact(case.root, plan_reference)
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
        preparations=preparations, admission=admission_result, phases=phases, closure=closure)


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


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'separate exact-pin public CI runtime proposal required')
class InstalledPublicCIRuntime(unittest.TestCase):
    def test_codex_exact_head_success_and_lookup_reentry(self):
        component = CIRuntimeBoundary(self, 'success'); component.prepare(); component.execute()

    def test_codex_five_cycle_failed_attempt_and_lookup_reentry(self):
        component = CIRuntimeBoundary(self, 'failure'); component.prepare(); component.execute()

    def test_codex_configured_exception_and_lookup_reentry(self):
        component = CIRuntimeBoundary(self, 'configured-exception'); component.prepare(); component.execute()

    def test_claude_exact_head_success_and_lookup_reentry(self):
        component = CIRuntimeBoundary(self, 'success', 'claude'); component.prepare(); component.execute()
