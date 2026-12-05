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


class CIEntryContract(Fixture):
    def test_original_graph_inputs_defaults_and_closed_case_literals(self):
        frozen = fixture.check_contract()
        graph = yaml.safe_load((package.ROOT / fixture.WORKFLOW).read_bytes())
        self.assertEqual(set(graph['on']['workflow_call']['inputs']), set(INPUTS))
        self.assertEqual(graph['jobs']['observe']['uses'], 'workflows/main.yml')
        self.assertEqual((graph['jobs']['observe']['with']['mode'], graph['jobs']['observe']['with']['entry']), ('fix','dk-ci'))
        self.assertEqual(frozen['runtime_qualified'], False)
        for name in fixture.CASES:
            value = admitted(self, name)
            self.assertEqual(value['preflight'], 'admitted', value)
            self.assertEqual(set(value['inputs']), set(INPUTS))
            for key, expected in (('tasks',[{'stage':'ci'}]),('finalizers',[]),('reviewers',[]),('adapters',{})):
                self.assertEqual(value['inputs'][key], expected)
            self.assertEqual(value['inputs']['limits'], fixture.contract()['inputs']['limits'])
            self.assertEqual(value['snapshot']['plan']['tasks'], [])
            self.assertTrue(all(v['source'] == 'default' for v in value['entry']['options'].values()))
            self.assertFalse(any(value['inputs']['permissions'].values()))
        for name, counts in (('success',(8,64)),('failure',(24,216)),('configured-exception',(8,70))):
            self.assertEqual((fixture.transcript(name)['execute_helper_count'],len(fixture.commands(name))), counts)
        with self.assertRaises(ValueError): fixture.Case('external')
        with self.assertRaises(ValueError): CIRuntimeBoundary(self, 'failure', 'claude')

    def test_typed_configuration_projects_unchanged_through_installed_public_entry(self):
        port = CICase(); port.setUp(); self.addCleanup(port.doCleanups)
        literal = fixture.Case('configured-exception').public_request()['inputs']
        port.context['request']['inputs'].update(request=literal['request'], configuration=literal['configuration'])
        with patch.object(dk_pr_fix, 'stage_request', wraps=dk_pr_fix.stage_request) as stage:
            first = port.dispatch()
        self.assertEqual(first['status'], 'complete', first)
        captured = stage.call_args.args[0]['inputs']; projected = port.engine.started[0]['intent']['inputs']
        self.assertEqual(captured, projected); self.assertEqual(set(projected), set(INPUTS))
        configured = literal['configuration']['scopes'][0]['options']['ci']
        for key, expected in configured.items(): self.assertEqual(projected['ci'][key], expected)
        self.assertEqual(port.private_request()['authorizations'], {})
        self.assertEqual(port.dispatch(), first)
        self.assertEqual((port.engine.calls['start'], port.engine.calls['lookup']), (1,1))

    def test_grants_permissions_custom_tasks_and_entry_options_refuse(self):
        request = fixture.Case('success').public_request()['inputs']['request']
        changes = [{'invocation':{'tasks':[]}}, {'invocation':{'permissions':{'merge':True}}},
            {'invocation':{'skills':['read-feedback']}}, {'options':{'arbitrary':1}},
            {'request':{**request, 'authorizations':{'merge':{'request_id':'forbidden','instruction':'Do not merge','source':'fixture'}}}}]
        for change in changes:
            with self.subTest(change=change): self.assertEqual(admitted(self, 'success', **change)['preflight'], 'rejected')
        self.assertEqual(self.calls, [])

    def test_finite_image_hook_checks_original_evidence_without_passed_or_runtime_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); root.chmod(0o700)
            for source in (Path(__file__).parent / 'fixtures/ci_grant_image_prerequisite').iterdir():
                target = root / source.name; target.write_bytes(source.read_bytes()); target.chmod(0o600)
            component = CIRuntimeBoundary.__new__(CIRuntimeBoundary); component.case = self; component.receipt = {}
            with patch.dict(os.environ, {'CF_F03F_IMAGE_RECEIPT':str(root / 'phase-B-receipt.json')}):
                with self.assertRaisesRegex(ValueError, '^consumer source equivalence differs$'):
                    component.image_prerequisite()
            self.assertNotIn('image_prerequisite', component.receipt)
            self.assertFalse(hasattr(component, 'image'))
            # Historical P1 positives remain in ImagePrerequisite's exact six-file view.
            with patch.dict(os.environ, {'CF_F03F_IMAGE_RECEIPT':str(root / 'other.json')}):
                with self.assertRaisesRegex(ValueError, 'phase-B'): component.image_prerequisite()


class CIHelperComposition(Fixture):
    def test_success_all_eight_helpers_and_sixty_four_commands(self):
        value = compose(self, 'success')
        self.assertEqual(value['registry']['counts'], {'observations':0,'reads':0})

    def test_default_failure_all_five_cycles_and_original_incomplete_completion(self):
        value = compose(self, 'failure')
        self.assertEqual(len(value['ledger']['ci_observations']), 5)
        self.assertEqual(value['actions'][-1]['error'], INCOMPLETE)

    def test_configured_exception_preserves_failed_inventory_and_exact_verified_attempt(self):
        value = compose(self, 'configured-exception')
        self.assertEqual(value['registry']['counts'], {'observations':0,'reads':0})


class CIEntryEvidence(Fixture):
    def ci_witness(self, name='success'):
        owner = WitnessFixture(); owner.setUp(); self.addCleanup(owner.doCleanups)
        inner = unittest.TestCase(); c = CIRuntimeBoundary(inner, name); owner.components.append(c)
        (c.workspace / '.fixture-observations').mkdir()
        c.prepare_provider()
        # Only parent image/package preparation is a SCRIPTED port. The new
        # concrete namespace, marker and D2 reservation wiring runs unchanged.
        with patch.object(FeedbackBoundary, 'prepare', return_value=None): c.prepare()
        owner.stopped(c); return c

    def test_shared_actual_engine_associations_refuse_foreign_attempt_run_and_native_ports(self):
        proof = compose(self, 'success')
        # Explicit SCRIPTED engine read dictionaries wrap genuine helper output;
        # these are never inserted as accepted engine/native SQLite records.
        root = {'id':'a'*32, 'workflow_ref':fixture.WORKFLOW}
        attempts, actions = [], []
        for i, actual in enumerate(proof['actions']):
            attempt = {'id':'SCRIPTED-attempt-' + str(i), 'run_id':root['id'], 'job_id':'helper',
                'step_id':'execute', 'iteration':i, 'number':1, 'started_at':str(i).zfill(3)}
            context = {**actual['context'], **{k:attempt[k] for k in ('run_id','job_id','step_id','iteration')},
                'attempt_id':attempt['id'], 'attempt':1}
            attempts.append(attempt); actions.append({**actual, 'attempt':attempt, 'context':context})
        encode = lambda rows:[{'record':fixture.canonical(r)} for r in rows]
        engine = {'runs':encode([root]), 'attempts':encode(attempts), 'action_attempts':encode(actions),
            'workers':[], 'messages':[]}
        self.assertEqual(len(verify_engine_records(self, engine)), 8)
        for injury in ('attempt','run','worker','native','duplicate'):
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
            with self.subTest(injury=injury), self.assertRaises((AssertionError,KeyError)):
                verify_engine_records(self, changed)

    def test_real_helper_evidence_is_unchanged_by_SCRIPTED_same_request_public_lookup(self):
        value = compose(self, 'success')
        before = (read_rows(Path(self.state_dir) / 'runs' / value['closure']['ledgers'][0], LEDGER_TABLES),
            read_rows(Path(self.state_dir) / registry.NAME, ('observations','reads')), self.log.read_bytes(), list(self.calls))
        for previous in value['actions'][:-1]:
            request = {'protocol':'action-v1', 'context':previous['context'], 'input':previous['input']['payload']}
            operation = previous['input']['operation']
            action.handle(operation, {**request, 'phase':'bindings'}, self.root, self.provider)
            valid = action.handle(operation, {**request, 'phase':'validate_checkpoint',
                'checkpoint':{'result':previous['result']}}, self.root, self.provider)
            self.assertIs(valid['valid'], True)
        port = CICase(); port.setUp(); self.addCleanup(port.doCleanups)
        literal = fixture.Case('success').public_request()['inputs']
        # Retain this existing SCRIPTED engine port's selected-role deployment;
        # the public request/configuration are our unchanged closed literals.
        port.context['request']['inputs'].update(request=literal['request'], configuration=literal['configuration'])
        first = port.dispatch(); second = port.dispatch()
        self.assertEqual(first['status'], 'complete', first)
        self.assertEqual(first, second); self.assertEqual((port.engine.calls['start'], port.engine.calls['lookup']), (1,1))
        verify_result(self, 'success', second, second['run_id'], port.engine.started[0]['expected_identity'])
        after = (read_rows(Path(self.state_dir) / 'runs' / value['closure']['ledgers'][0], LEDGER_TABLES),
            read_rows(Path(self.state_dir) / registry.NAME, ('observations','reads')), self.log.read_bytes(), list(self.calls))
        self.assertEqual(after, before)

    def test_same_inherited_verdict_refuses_partial_extra_refused_wrong_case_and_reordered_raw(self):
        compose(self, 'success'); raw = self.log.read_bytes(); lines = raw.splitlines(keepends=True)
        c = self.ci_witness()
        self.assertEqual(c.reservation['schedule'], c.witness_schedule())
        self.assertEqual(c.receipt['fixture_witness_reservation']['schedule_sha256'],
            fixture.digest(fixture.canonical(c.reservation['schedule'])))
        path = self.base / 'actual-gh-copy.jsonl'; path.write_bytes(raw)
        def record(): return {'status':'captured','complete':True,'path':str(path),'sha256':fixture.digest(path.read_bytes())}
        self.assertEqual(c.verdict(record()), raw)
        changed = json.loads(lines[0]); changed['accepted'] = False
        foreign = json.loads(lines[0]); foreign['case'] = 'ci-failure-v1'
        for injury in (b''.join(lines[:-1]), raw + lines[0], fixture.canonical(changed) + b'\n' + b''.join(lines[1:]),
                       fixture.canonical(foreign) + b'\n' + b''.join(lines[1:]), b''.join([lines[1],lines[0],*lines[2:]])):
            path.write_bytes(injury)
            with self.assertRaises(ValueError): c.verdict(record())
        path.write_bytes(raw); saved = record(); path.write_bytes(raw[:-1])
        with self.assertRaisesRegex(ValueError, 'framing'): c.verdict(saved)

    def test_shared_helper_joins_reject_foreign_keys_head_registry_grants_and_missing_cycles(self):
        value = compose(self, 'success')
        for injury in ('key','head','grant','worker','registry','missing','artifact'):
            changed = copy.deepcopy(value)
            if injury == 'key': changed['actions'][3]['context']['operation_key'] = 'foreign'
            if injury == 'head': changed['actions'][4]['result']['output']['head'] = 'b'*40
            if injury == 'grant': changed['plan']['authorizations'] = {'merge':{}}
            if injury == 'worker': changed['ledger']['claims'] = [{'id':'foreign-worker-claim'}]
            if injury == 'registry': changed['registry']['counts']['observations'] = 1
            if injury == 'missing': changed['actions'].pop(3)
            if injury == 'artifact': changed['artifacts'][next(iter(changed['artifacts']))] += b' '
            with self.subTest(injury=injury), self.assertRaises((AssertionError,KeyError)):
                verify_helper_state(self, 'success', changed['plan'], changed['ledger'], changed['registry'],
                    changed['actions'], changed['artifacts'], changed['preparations'])
        # A genuine recursively retained plan is not a direct action-result artifact.
        # Its bytes must still be checked, independently of content-hash ordering.
        reference = next(a['result']['output']['plan'] for a in value['actions']
                         if a['input']['operation'] == 'prepare')
        changed = copy.deepcopy(value['artifacts']); changed[reference] += b' '
        with self.assertRaises(AssertionError):
            verify_helper_state(self, 'success', value['plan'], value['ledger'], value['registry'],
                value['actions'], changed, value['preparations'])

    def test_actual_result_consumer_distinguishes_readiness_attention_and_terminal_failure(self):
        for name, attention in (('success',False),('configured-exception',False),('failure',True),('failure',False)):
            value = scripted_result(name, attention=attention)
            verify_result(self, name, value, 'a'*32, 'SCRIPTED-plan')
            for injury in ('root','readability','outputs','terminal','type'):
                changed = copy.deepcopy(value)
                if injury == 'root': changed['workflow_result']['workflow']['run_id'] = 'b'*32
                if injury == 'readability': changed['workflow_result']['ready'] = name == 'failure'
                if injury == 'outputs': changed['workflow_result'].setdefault('outputs', {})['foreign'] = True
                if injury == 'terminal': changed['workflow_result']['terminal'] = not value['workflow_result']['terminal']
                if injury == 'type':
                    if name == 'failure': changed['complete'] = False
                    else: changed['complete'] = 1
                with self.subTest(name=name,attention=attention,injury=injury), self.assertRaises(AssertionError):
                    verify_result(self, name, changed, 'a'*32, 'SCRIPTED-plan')

    def test_actual_execute_failure_latches_before_inherited_D2_preserves_closure_and_log(self):
        compose(self, 'success'); raw = self.log.read_bytes()
        c = self.ci_witness(); c.reservation['log'].write_bytes(raw)
        empty_engine(c.workspace)
        with patch.dict(os.environ, {'CF_WORKFLOWS_STATE':str(c.namespace)}):
            value = registry.Registry(c.workspace); value.close()
        (c.namespace / 'registry/unknown').write_bytes(b'keep original unknown')
        with patch.object(c, 'start_controller', side_effect=ValueError('primary original work error')):
            with self.assertRaisesRegex(ValueError, 'primary original work error'): CIRuntimeBoundary.execute(c)
        self.assertTrue(c.work_failed)
        with patch.object(Leaf, 'leftovers', return_value=[]), patch.object(c, 'verdict', side_effect=AssertionError('must not dispose')):
            self.assertIn('fixture-witness-preserved', c.leftovers())
        self.assertTrue(c.base.exists()); self.assertTrue(c.reservation['log'].exists()); self.assertFalse(c.temp.allowed)
        self.assertEqual(c.receipt['final_stable_capture']['status'], 'error')

    def test_stopped_registry_capture_precedes_inherited_exact_verdict_and_disposition(self):
        compose(self, 'success'); raw = self.log.read_bytes()
        c = self.ci_witness(); c.reservation['log'].write_bytes(raw); empty_engine(c.workspace)
        with patch.dict(os.environ, {'CF_WORKFLOWS_STATE':str(c.namespace)}):
            value = registry.Registry(c.workspace); value.close()
        events = []; capture = Closure.capture; verdict = c.verdict; immutable = c.immutable
        def stable(collector, *args, **kwargs):
            self.assertTrue(c.reservation['log'].exists()); result = capture(collector, *args, **kwargs)
            self.assertIn('registry', result); events.append('registry'); return result
        def exact(record): events.append('verdict'); return verdict(record)
        def retained(name, raw):
            if name == 'fixture-gh-disposition.json': events.append('disposition')
            return immutable(name, raw)
        with patch.object(Leaf, 'leftovers', return_value=[]), patch.object(Closure, 'capture', stable), \
                patch.object(c, 'verdict', side_effect=exact), patch.object(c, 'immutable', side_effect=retained):
            leftovers = c.leftovers()
            diagnostic_root = os.environ.get('CF_PR212_DIAGNOSTIC_ROOT')
            if diagnostic_root:
                errors = ('TimeoutError', 'ValueError', 'OSError', 'PermissionError',
                    'FileNotFoundError', 'AssertionError', 'RuntimeError',
                    'OperationalError', 'IntegrityError')
                def enum(value, allowed):
                    return value if type(value) is str and value in allowed else 'other'
                def error_type(value):
                    return 'absent' if value is None else enum(value, errors)
                reasons = ('deadline-exhausted', 'original-evidence-timer-missing',
                    'original-stop-or-closure-unproven', 'scratch-cleanup-budget-exhausted',
                    'work-outcome-unknown', 'pre-case-alarm-exhausted')
                reasons += tuple(prefix + error for prefix in
                    ('witness-capture-', 'witness-disposition-', 'finish-') for error in errors)
                preservation = ('absent' if c.preserve_reason is None else enum(c.preserve_reason, reasons))
                stable = c.receipt.get('final_stable_capture', {})
                witnesses = c.receipt.get('fixture_witnesses', [])
                diagnostics = {'schema_version': 1,
                    'selector': 'CIEntryEvidence.test_stopped_registry_capture_precedes_inherited_exact_verdict_and_disposition',
                    'stage': ('after-disposition' if 'disposition' in events else
                        'after-verdict' if 'verdict' in events else
                        'after-registry' if 'registry' in events else 'before-registry'),
                    'leftovers_empty': leftovers == [], 'leftovers_count': min(len(leftovers), 32),
                    'leftovers_overflow': len(leftovers) > 32,
                    'leftover_kinds': [enum(value, ('final-stable-evidence-capture-failed',
                        'fixture-witness-preserved')) for value in leftovers[:32]],
                    'preservation_reason': preservation,
                    'stable_status': enum(stable.get('status'), ('captured', 'error')),
                    'stable_error_type': error_type(stable.get('error_type')),
                    'witness_count': min(len(witnesses), 16), 'witness_overflow': len(witnesses) > 16,
                    'witnesses': [{'phase': enum(value.get('phase'), ('live', 'failure', 'stopped')),
                        'status': enum(value.get('status'), ('captured', 'error')),
                        'error_type': error_type(value.get('error_type')),
                        'complete': value.get('complete') is True,
                        'truncated': value.get('truncated') is True} for value in witnesses[:16]],
                    'events': [enum(value, ('registry', 'verdict', 'disposition')) for value in events[:8]],
                    'events_overflow': len(events) > 8,
                    'eligible': c.eligible is True, 'final_attempted': c.final_attempted is True}
                encoded = (json.dumps(diagnostics, sort_keys=True) + '\n').encode()
                if len(encoded) > 16384:
                    raise ValueError('sanitized stopped witness diagnostic bound')
                destination = Path(diagnostic_root)
                destination.mkdir(mode=0o700)
                descriptor = os.open(destination / 'stopped-witness.json',
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(descriptor, 'wb') as stream:
                    stream.write(encoded); stream.flush(); os.fsync(stream.fileno())
            self.assertEqual(leftovers, [])
        self.assertEqual(events, ['registry','verdict','disposition'])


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
