"""Original public CI boundary; pure engine ports never count as runtime proof."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import time
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix
from tests import public_entry_ci_fixture as fixture
from tests.ci_grant_image_prerequisite import content_prerequisite
from tests.ci_grant_witness import WitnessBoundary
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_feedback_evidence import Closure
from tests.public_entry_read_component import ReadCodexTerminal
from tests.test_installed_dispatch_engine import snapshot

EMPTY_TABLES = ('claims', 'submissions', 'accepted_reports', 'report_rejections', 'native_failures',
    'local_commits', 'publication_intents', 'publication_events', 'publication_effects', 'extensions', 'reservations')
LEDGER_TABLES = (*EMPTY_TABLES, 'groups', 'operations', 'ci_observations', 'deadlines')
INCOMPLETE = 'selected task/finalizer plan remains incomplete'


def verify_result(case, name, value, run_id, plan):
    case.assertEqual(value['run_id'], run_id)
    case.assertEqual(value['target_execution'], 'requested')
    for key in ('engine_status', 'workflow_result'):
        observed = value[key]
        case.assertEqual(observed['plan_identity'], plan)
        case.assertEqual(observed['workflow']['run_id'], run_id)
    result = value['workflow_result']
    if name != 'failure':
        case.assertEqual(value['status'], 'complete')
        for observed in (value['engine_status'], result):
            case.assertIs(observed['terminal'], True); case.assertIs(observed['succeeded'], True)
        case.assertIs(result['ready'], True)
        case.assertEqual(set(result['outputs']), {'complete', 'ready', 'provisional'})
        for key, expected in (('complete', True), ('ready', False), ('provisional', False)):
            case.assertIs(value[key], expected); case.assertIs(result['outputs'][key], expected)
    else:
        case.assertIs(result['ready'], False); case.assertIs(result['succeeded'], False)
        case.assertIs(value['engine_status']['succeeded'], False)
        case.assertNotIn('outputs', result)
        for key in ('complete', 'ready', 'provisional'): case.assertNotIn(key, value)
        status = value['engine_status']['workflow']['status']
        case.assertEqual(result['workflow']['status'], status)
        if status == 'needs_attention':
            case.assertEqual(value['status'], 'waiting')
            case.assertIs(result['terminal'], False); case.assertIs(value['engine_status']['terminal'], False)
            case.assertEqual(value['gates']['plan_identity'], plan)
            case.assertEqual(value['gates']['session']['run_id'], run_id)
        else:
            case.assertEqual(status, 'failed'); case.assertEqual(value['status'], 'blocked')
            case.assertIs(result['terminal'], True); case.assertIs(value['engine_status']['terminal'], True)
            case.assertEqual(value['error']['path'], 'workflow_result')


def action_input(case, action):
    """Read the two original helper call shapes without rewriting evidence."""
    value = action['input']
    case.assertIs(type(value), dict)
    if set(value) == {'operation', 'payload'}:
        case.assertIs(type(value['operation']), str)
        case.assertIs(type(value['payload']), dict)
        return value['operation'], value['payload']
    case.assertEqual(set(value), {'plan'})
    case.assertIs(type(value['plan']), str)
    case.assertEqual((action['context']['job_id'], action['context']['step_id']), ('observe', 'ci'))
    return 'ci', value


def verify_engine_records(case, engine):
    """Join actual action, task attempt and run identities, with no native role."""
    case.assertEqual(engine['workers'], []); case.assertEqual(engine['messages'], [])
    records = lambda table: [admission.load_json(r['record']) for r in engine[table]]
    runs = {r['id']:r for r in records('runs')}
    attempts = {r['id']:r for r in records('attempts')}
    case.assertEqual(len(attempts), len(engine['attempts']))
    case.assertFalse(any(a.get('agent_task') for a in attempts.values()))
    case.assertFalse(any(r['workflow_ref'] == 'workflows/native.yml' for r in runs.values()))
    actions = sorted(records('action_attempts'), key=lambda a:a['attempt']['started_at'])
    seen = set()
    for action in actions:
        embedded = action['attempt']; context = action['context']; ident = embedded['id']
        case.assertNotIn(ident, seen); seen.add(ident)
        actual = attempts[ident]
        for key in ('id','run_id','job_id','step_id','iteration','number'):
            case.assertEqual(embedded[key], actual[key])
        case.assertEqual(context['attempt_id'], ident)
        for key in ('run_id','job_id','step_id','iteration'): case.assertEqual(context[key], actual[key])
        case.assertEqual(context['attempt'], actual['number']); case.assertIn(actual['run_id'], runs)
        action_input(case, action)
        if set(action['input']) == {'plan'}:
            case.assertEqual(runs[actual['run_id']]['workflow_ref'], 'workflows/ci-poll.yml')
            case.assertEqual(action['contract']['effect'], 'external_mutation')
    return actions


def verify_helper_state(case, name, plan, ledger, registry, actions, artifacts, preparations):
    """Shared actual/pure join: helper results must belong to these action keys."""
    from tests import dk_pr_fix as _helpers  # noqa: F401
    from prfix.core import digest
    for reference, raw in artifacts.items():
        case.assertEqual(Path(reference).stem, fixture.digest(raw), reference)
    literal = fixture.contract()['inputs']
    # Public admission retains its original default in the staged request;
    # the helper's richer identity fallback is not used by this public route.
    case.assertEqual(plan['logical_run'], admission.resolve_request(literal['request'])['logical_run'])
    case.assertEqual(plan['instructions'], literal['request']['instructions'])
    case.assertEqual(plan['authorizations'], {}); case.assertEqual(plan['tasks'], [])
    case.assertFalse(any(plan['options'].get('permissions', {}).values()))
    case.assertEqual(plan['limits'], literal['limits']); case.assertEqual(plan['mode'], 'fix')
    case.assertEqual([(s['kind'], s['phase']) for s in plan['stages']], [('ci', 'tasks')])
    for key, expected in literal['default_ci'].items(): case.assertEqual(plan['options']['ci'][key], expected)
    configured = literal['configuration_for_exception']['scopes'][0]['options']['ci']
    for key in ('classifications', 'exceptions'):
        case.assertEqual(plan['options']['ci'].get(key, []), configured[key] if name == 'configured-exception' else [])
    for table in EMPTY_TABLES: case.assertEqual(ledger[table], [], table)
    case.assertEqual([(r['id'], r['pr']) for r in ledger['groups']], [(plan['logical_run'], plan['pr']['url'])])
    expected = fixture.transcript(name)
    case.assertEqual([action_input(case, a)[0] for a in actions], expected['operations'])
    keys = [a['context']['operation_key'] for a in actions]
    case.assertEqual(len(keys), len(set(keys)))
    completed = {}
    ci_results = []
    for action in actions:
        operation, payload = action_input(case, action); context = action['context']
        case.assertEqual(context['execution_fingerprint'], plan['execution_fingerprint'])
        if operation == 'completion' and name == 'failure':
            case.assertNotEqual(action['state'], 'completed'); case.assertIn(INCOMPLETE, action['error'])
            continue
        case.assertEqual(action['state'], 'completed')
        result = action['result']; proof = result['evidence']
        if operation in ('snapshot_request', 'prepare'):
            case.assertEqual(proof['preparation'], digest([operation, context['operation_key']]))
            case.assertEqual(proof['input'], digest([operation, payload, plan['execution_fingerprint']]))
            receipt = preparations[proof['preparation'] + '.json']
            case.assertEqual(receipt['input'], proof['input']); reference = receipt['artifact']
            retained = json.loads(artifacts[reference])
        else:
            reference = proof['artifact']
            retained = json.loads(artifacts[reference]); retained['result']['evidence']['artifact'] = reference
            case.assertEqual(payload['plan'], next(a['result']['output']['plan'] for a in actions if action_input(case, a)[0] == 'prepare'))
            ident = digest([plan['logical_run'], operation, context['operation_key']])
            case.assertEqual(proof['operation'], ident); case.assertEqual(proof['input'], digest([plan['fingerprint'], payload]))
            completed[ident] = (operation, proof['input'], reference)
        case.assertEqual(retained['result'], result)
        case.assertEqual(retained['input'], proof['input'])
        case.assertEqual(Path(reference).stem, fixture.digest(artifacts[reference]))
        if operation == 'ci':
            output = result['output']; ci_results.append(output)
            case.assertEqual(output['head'], 'a22d2a7aa9bf18290c4acb61f601eee6c950c355')
            case.assertIs(output['repair'], False); case.assertIs(output['pending'], False)
            case.assertIs(output['extended'], False)
            case.assertEqual(output['deadline'], output['original_deadline'])
            case.assertEqual(output['operation'], proof['operation'])
            case.assertIs(output['ready'], name != 'failure'); case.assertIs(output['failed'], name == 'failure')
            case.assertEqual(output['outcome'], {'success':'success', 'failure':'failure', 'configured-exception':'accepted_exceptions'}[name])
            check, = output['checks']
            case.assertEqual((str(check['run_id']), str(check['job_id']), check['attempt'], check['conclusion']),
                ('701','801',1,'success') if name == 'success' else ('702','802',1,'failure'))
            if name == 'configured-exception':
                proof, = output['classifications']
                case.assertIs(proof['verified'], True); case.assertIs(proof['exempt'], True)
                case.assertEqual((proof['run_id'], proof['job_id'], proof['attempt']), ('702','802',1))
            else: case.assertEqual(output['classifications'], [])
        if operation == 'coverage' and name == 'failure': case.assertIn('current_head_ci', result['output']['missing'])
        if operation == 'publication_list': case.assertEqual(result['output']['items'], [])
        if operation == 'completion':
            case.assertIs(result['output']['complete'], True); case.assertIs(result['output']['ready'], False)
    case.assertEqual({r['id']:(r['kind'],r['input'],r['result']) for r in ledger['operations']}, completed)
    case.assertTrue(all(r['state'] == 'complete' for r in ledger['operations']))
    case.assertEqual(len(ci_results), expected['cycle_count'])
    case.assertEqual({r['operation']:json.loads(r['result']) for r in ledger['ci_observations']},
                     {r['operation']:r for r in ci_results})
    case.assertEqual(len({r['deadline'] for r in ci_results}), 1)
    case.assertEqual(len(ledger['deadlines']), 1 if name == 'success' else 2)
    case.assertTrue(all(r['name'].startswith(('ci:', 'ci-classification:')) for r in ledger['deadlines']))
    case.assertEqual(registry['schema_version'], 0); case.assertEqual(registry['source'], 'registry/ci-tests.sqlite')
    case.assertEqual(registry['reads'], [])
    case.assertEqual(registry['counts'], {'observations':int(name == 'failure'), 'reads':0})
    if name == 'failure':
        row, = registry['observations']
        case.assertEqual(tuple(row[k] for k in ('repository','source','head','workflow','job','run_id','job_id','attempt','test')),
            ('github.com/fixture/one-leaf', literal['request']['pr'], ci_results[0]['head'],
             '.github/workflows/fixture-ci.yml','fixture-tests','702','802',1,'TestFixture'))
        logs = 'fixture-tests\ttest\t--- FAIL: TestFixture (0.00s)\nfixture-tests\ttest\tfixture assertion failed\n'
        case.assertEqual(row['logs_sha256'], digest(logs))
    else: case.assertEqual(registry['observations'], [])


class CIRuntimeBoundary(WitnessBoundary):
    def __init__(self, case, name='success', host='codex'):
        if host not in ('codex', 'claude') or host == 'claude' and name != 'success':
            raise ValueError('only the four fixed generated-host cases are admitted')
        self.ci_case = name; self.facade = fixture.Case(name); self.host_target = host
        super().__init__(case)
        self.receipt.update(ci_runtime_contract=fixture.check_contract(), ci_case=name,
            qualification='UNQUALIFIED original public CI; no native provider expected')

    def public_fixture(self):
        return self.facade

    def witness_schedule(self):
        return fixture.witness_schedule(self.ci_case)

    def image_prerequisite(self):
        path = Path(os.environ['CF_F03F_IMAGE_RECEIPT'])
        if path.name != 'phase-B-receipt.json': raise ValueError('original P1 phase-B receipt required')
        facts = content_prerequisite(path.parent, Path(__file__).parents[1])
        self.case.assertEqual((facts['image_id'], facts['reference']), (fixture.IMAGE_ID, fixture.IMAGE))
        self.image = facts['reference']
        self.receipt['image_prerequisite'] = facts
        return facts, {'commits': facts['commits']}

    def prepare_provider(self):
        bridge = FeedbackBoundary.prepare_provider(self)
        directory = self.workspace / '.fixture-observations'
        fd = self.directory(directory)
        try:
            if os.fstat(fd).st_uid != os.getuid(): raise ValueError('owned fixture directory required')
            os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
        path = directory / 'scenario.json'
        path.write_bytes((fixture.SERVICES / (fixture.descriptor(self.ci_case) + '.descriptor.json')).read_bytes())
        path.chmod(0o444)
        return bridge

    def prepare(self):
        try:
            FeedbackBoundary.prepare(self)
            from tests import dk_pr_fix as _helpers  # noqa: F401
            from prfix.core import STATE_ENV, state_directory
            self.case.assertEqual(dk_pr_fix.state_namespace(Path(self.environment['XDG_STATE_HOME']), self.workspace), self.namespace)
            self.namespace.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.case.assertEqual(dk_pr_fix.state_namespace(Path(self.environment['XDG_STATE_HOME']), self.workspace), self.namespace)
            with patch.dict(os.environ, {STATE_ENV:str(self.namespace)}):
                self.case.assertEqual(state_directory(self.workspace, create=True), self.namespace)
            self.reserve_fixture_witness(fixture.descriptor(self.ci_case), fixture.commands(self.ci_case))
        except BaseException:
            self.work_failed = True
            raise

    def terminal_evidence(self, label, run_id):
        raw = self.snapshot_witness('live'); self.verdict(raw)
        capture = Closure(self.base, self.namespace, self.evidence / label, time.monotonic() + self.budget(1.5))
        preserved = capture.capture(self.workspace / '.agent-workflow/state.db', run_id)
        self.receipt.setdefault('terminal_closures', []).append(preserved); root = Path(preserved['directory'])
        def rows(path, table):
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
                db.row_factory = sqlite3.Row
                return [dict(row) for row in capture.query(db, 'SELECT * FROM ' + table)]
        engine = {t:rows(root / 'engine.sqlite', t) for t in
            ('runs','attempts','action_attempts','workers','messages','invocations','admission_requests')}
        actions = verify_engine_records(self.case, engine)
        self.case.assertEqual(len(preserved['ledgers']), 1)
        ledger = {t:rows(root / ('ledger-' + preserved['ledgers'][0]), t) for t in LEDGER_TABLES}
        prepared, = [a for a in actions if action_input(self.case, a)[0] == 'prepare']
        plan_ref = prepared['result']['output']['plan']
        artifacts = {r:(root / r.replace('/','-')).read_bytes() for r in preserved['references']}
        preparations = {n:admission.load_json((root / ('preparation-' + n)).read_bytes())
                        for n in preserved['preparation_receipts'] if not n.endswith('.request.json')}
        plan = admission.load_json(artifacts[plan_ref])
        verify_helper_state(self.case, self.ci_case, plan, ledger, preserved['registry'], actions, artifacts, preparations)
        return {'engine':engine, 'ledger':ledger, 'registry':{k:preserved['registry'][k] for k in
            ('source','schema_version','counts','observations','reads')},
            'artifacts':{r:fixture.digest(v) for r,v in artifacts.items()}, 'gh_sha256':raw['sha256']}

    def _root_until_settled(self, first):
        root = self.observe_root(first)
        while root['status'] in ('queued','running','waiting'):
            time.sleep(self.budget(.05)); root = self.observe_root(first)
        return root

    def execute(self):
        try:
            first, saved = ReadCodexTerminal.start_original(self)
            inputs = saved['workflow']['intent']['inputs']
            self.case.assertEqual(set(inputs), {'request','tasks','finalizers','reviewers','adapters','limits',
                'permissions','ci','merge_method','accounts','settings','resources','turns'})
            self.case.assertEqual((inputs['tasks'], inputs['finalizers'], inputs['reviewers'], inputs['adapters']),
                                  ([{'stage':'ci'}], [], [], {}))
            self.case.assertFalse(any(inputs['permissions'].values()))
            self.case.assertEqual(inputs['limits'], fixture.contract()['inputs']['limits'])
            run_id = first['run_id']; plan = saved['workflow']['expected_identity']
            root = self._root_until_settled(first)
            self.case.assertIn(root['status'], ('failed','needs_attention') if self.ci_case == 'failure' else ('succeeded',))
            result = self.dispatch_public('original-ci-result')
            verify_result(self.case, self.ci_case, result, run_id, plan)
            self.case.assertEqual(self.require_materials(), saved)
            self.require_one_root(self.runtime_snapshot('ci-before-reentry'), run_id)
            before = self.terminal_evidence('ci-terminal-proof', run_id)
            second = self.dispatch_public('lookup-only-ci-reentry')
            verify_result(self.case, self.ci_case, second, run_id, plan)
            self.case.assertEqual(second, result); self.case.assertEqual(self.require_materials(), saved)
            self.require_one_root(self.runtime_snapshot('ci-after-reentry'), run_id)
            self.case.assertEqual(self.terminal_evidence('ci-reentry-proof', run_id), before)
            self.case.assertEqual(snapshot(self.installed), self.original); self.case.assertFalse(self.forbidden.exists())
            self.receipt.update(result=second, original_root=run_id,
                qualification='original zero-native CI result, exact helper/Registry/transcript and lookup reentry',
                caller_response_loss='first response drained and retained privately; original lookup only')
            self.completed = True
        except BaseException:
            self.work_failed = True
            raise
