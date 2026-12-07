"""Closed completed-native recovery component; source checks execute no engine.

This is distinct from the still-unqualified pending manual-gate recovery. It
retains an actual completed native report and its unknown provider usage.
"""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time

from cf_workflows import recovery

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'tests/fixtures/onboard_native_loss/manifest.json'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def closed_source():
    value = json.loads(MANIFEST.read_bytes())
    assert value['format'] == 'cf-completed-onboard-native-total-loss-current-source-v1'
    assert value['runtime_qualified'] is value['runtime_approved'] is value['release_qualified'] is False
    assert all(value[key] is None for key in ('cli', 'engine', 'tuple', 'receipt'))
    for name, expected in {str(ROOT / p): h for p, h in value['sources'].items()}.items():
        path = Path(name)
        assert path.is_absolute() and path == path.resolve() and path.is_file(), name
        assert digest(path) == expected, 'closed input changed: ' + name
    return value


def qualify(environment):
    """Source preparation cannot authorize a stock engine or create fixture state."""
    closed_source()
    raise RuntimeError('HOLD: completed-native total-loss requires the new settled stock build')


def remaining(end, now, maximum=30):
    assert type(end) in (int, float) and type(now) in (int, float)
    assert 0 < maximum <= 30 and now < end, 'original local recovery end expired'
    return min(maximum, end - now)


def retained(database):
    """Read the actual completed engine state without reconstructing records."""
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        schema = db.execute('PRAGMA user_version').fetchone()[0]
        names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        assert all('"' not in name for name in names)
        tables = {name: sorted(db.execute('SELECT * FROM "' + name + '"').fetchall(), key=repr) for name in names}
        rows = db.execute('SELECT id,status,origin_id,generation,owner,record,snapshot FROM runs').fetchall()
        runs = [(json.loads(r[-2]), json.loads(r[-1])) for r in rows]
        workers = [json.loads(r[0]) for r in db.execute('SELECT record FROM workers')]
        attempts = [json.loads(r[0]) for r in db.execute('SELECT record FROM attempts')]
        invocations = [json.loads(r[0]) for r in db.execute('SELECT record FROM usage_invocations')]
        observations = [json.loads(r[0]) for r in db.execute('SELECT record FROM usage_observations')]
    assert schema == 15 and len(runs) == len(workers) == len(attempts) == len(invocations) == len(observations) == 1
    run, capture = runs[0]
    worker, attempt, invocation, observation = workers[0], attempts[0], invocations[0], observations[0]
    assert run['status'] == 'succeeded' and run['execution_generation'] == 1
    assert run['id'] == run['origin_run_id'] == worker['run_id'] == attempt['run_id'] == invocation['origin_run_id']
    assert run['native_plan_sha'] == capture['native_plan']['sha256']
    assert (run['id'], run['status'], run['origin_run_id'], run['execution_generation'], run['native_plan_owner']) == rows[0][:5], \
        'record differs from original scalar owner/generation/status'
    assert capture['native_plan']['source'] and capture['native_plan']['record'] and capture['native_plan']['occurrence']
    assert worker['status'] == 'closed' and (worker['task_turns'], worker['remaining_turns']) == (8, 7)
    assert attempt['status'] == 'succeeded' and attempt['number'] == 1
    assert invocation['worker_id'] == worker['id'] and invocation['task_attempt_id'] == attempt['id']
    assert invocation['session_id'] == worker['session_id'] and invocation['finished'] is True
    assert observation['final'] is True and observation['complete'] is False
    assert all(observation[k] is None for k in ('input_tokens', 'cached_input_tokens', 'output_tokens', 'cost_usd'))
    usage = run['normalized_usage']
    assert usage['complete'] is False and usage['cost_complete'] is False
    assert usage['invocations'] == usage['incomplete_invocations'] == 1
    assert all(usage[k] is None for k in ('input_tokens', 'cached_input_tokens', 'output_tokens', 'cost_usd'))
    return {'schema': schema, 'tables': tables, 'root': run['id'], 'native_sha256': run['native_plan_sha'],
            'worker': worker['id'], 'session': worker['session_id'], 'attempt': attempt['id'],
            'consumed_turns': 1, 'remaining_turns': 7, 'unknown_usage': observation}


def total_loss(state, home):
    assert not os.path.lexists(state), 'whole engine subtree remains'
    assert not os.path.lexists(home), 'whole suite home remains'
    return {'engine_subtree_absent': True, 'suite_home_absent': True,
            'engine_state': str(state), 'state_home': str(home)}


def ordinary_record(record, native_sha):
    """Require the actual captured ordinary public entry, not the owner witness."""
    assert record['engine']['plan_sha256'] == native_sha
    assert record['engine']['source_sha256'] == record['identity']
    envelope = record['selection']['envelope']
    assert not envelope.get('boundary_identity'), 'custom boundary cannot use ordinary maintenance'
    binding = envelope['package']['binding']
    assert binding['skill'] == 'dk-repo-onboard'
    assert binding['workflow'] == 'workflows/configure-onboard.yml'
    assert record['entry'] == binding['workflow']
    assert record['selection']['native_role'] == 'native'
    return {'identity': record['identity'], 'native_plan_sha256': native_sha,
            'engine_build': record['engine']['build'], 'workspace': record['selection']['workspace'],
            'request_id': envelope['request_id'], 'binding': binding}


def ordinary_capture(state):
    state = Path(state)
    with closing(sqlite3.connect((state/'state.db').resolve().as_uri()+'?mode=ro', uri=True)) as db:
        [row] = db.execute('SELECT id,snapshot FROM runs').fetchall()
    root, snapshot = row; native = json.loads(snapshot)['native_plan']; reference = native['record']
    assert all(native[key]['origin_run_id'] == root for key in ('source', 'record', 'occurrence'))
    assert re.fullmatch('[0-9a-f]{32}', reference['origin_run_id'])
    assert re.fullmatch('[0-9a-f]{64}', reference['id'])
    [entry] = reference['entries']
    assert entry['path'] == 'native-plan.json' and entry['kind'] == 'file'
    path = state/'assets'/reference['origin_run_id']/reference['id']/'files/native-plan.json'
    raw = path.read_bytes()
    assert len(raw) == entry['size'] and digest(path) == entry['sha256']
    return {**ordinary_record(json.loads(raw), native['sha256']), 'record_sha256': digest(path), 'root': root}


def public_association(capture, request_id, outer, session):
    """Use the standard captured dispatch provenance and original session intent.

    envelope.request_id is the engine admission ID. The public ID lives in the
    package dispatch binding and must match the original outer/session scope.
    """
    assert outer['kind'] == 'installed_outer_request' and outer['schema_version'] == 1
    assert session['kind'] == 'installed_session_request' and session['schema_version'] == 1
    assert session['attempted'] is True
    scope, original = outer['scope'], session['session']
    assert original['intent']['scope'] == scope
    assert scope['request_id'] == request_id and scope['skill'] == 'dk-repo-onboard'
    assert scope['workspace'] == capture['workspace']
    dispatch = capture['binding']['dispatch']
    assert dispatch['version'] == 1 and dispatch['skill'] == scope['skill']
    assert dispatch['request_id'] == request_id
    assert re.fullmatch('dispatch-session-[0-9a-f]{64}', dispatch['admission_id'])
    assert capture['request_id'] == dispatch['admission_id']
    # These authored IDs are ASCII; this is DispatchSessionRequestID's exact
    # compact JSON array codec, not a consumer-selected substitute identity.
    assert request_id.isascii() and dispatch['correlation_key'].isascii()
    identity_bytes = json.dumps([request_id, dispatch['correlation_key']], separators=(',', ':')).encode()
    assert dispatch['admission_id'] == 'dispatch-session-' + hashlib.sha256(identity_bytes).hexdigest()
    assert dispatch['request_digest'] == scope['request_digest']
    assert dispatch['workspace_digest'] == hashlib.sha256(scope['workspace'].encode()).hexdigest()
    assert dispatch['source_digest'] == scope['original_digest'] and dispatch['host_digest'] == scope['host_digest']
    assert original['expected_identity'] == original['expected_pure_identity'] == capture['native_plan_sha256']
    assert original['intent']['derived_digest'] == capture['binding']['digest']
    for key in ('correlation_key', 'native_role', 'purpose', 'result_workflow', 'result_job', 'result_step'):
        assert original[key] == dispatch[key], 'original session association changed: ' + key
    return {'root': capture['root'], 'public_request_id': request_id, 'admission_id': dispatch['admission_id'],
            'original_scope': scope, 'original_dispatch_binding': dispatch}


def retained_public_association(home, capture, request_id):
    from cf_workflows import admission
    key = admission.digest({'workspace': capture['workspace'], 'request_id': request_id, 'skill': 'dk-repo-onboard'})
    original = Path(home)/'cf-workflows/installed-sessions'/key
    return public_association(capture, request_id, json.loads((original/'outer-request.json').read_bytes()),
        json.loads((original/'sessions'/(key+'.json')).read_bytes()))


class StockRecoveryEngine(recovery.Engine):
    """The unchanged stock maintenance verbs, bounded by the original alarm end."""
    def __init__(self, case, workspace):
        super().__init__(case.cli, workspace, environment=case.environment)
        self.case = case
        self.end = case.alarm_started + 300
        self.commands = []

    def command(self, verb, *args, workspace=True):
        assert verb in ('version', 'backup', 'bundle', 'restore'), 'no resume or execution command'
        timeout = remaining(self.end, time.monotonic())
        argv = [self.cli, verb, *(('--workspace', str(self.workspace)) if workspace else ()), *map(str, args)]
        def text(value):
            return value.decode(errors='replace') if isinstance(value, bytes) else value or ''
        started = time.monotonic()
        try:
            actual = subprocess.run(argv, capture_output=True, timeout=timeout, env=self.environment,
                                    cwd=self.workspace, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as error:
            self.retain({'argv': argv, 'returncode': None, 'stdout': text(error.stdout),
                'stderr': text(error.stderr), 'original_local_end': self.end, 'timeout': timeout,
                'timed_out': True, 'started_monotonic': started, 'finished_monotonic': time.monotonic()})
            raise
        record = {'argv': actual.args, 'returncode': actual.returncode, 'stdout': text(actual.stdout),
                  'stderr': text(actual.stderr), 'original_local_end': self.end, 'timeout': timeout,
                  'timed_out': False, 'started_monotonic': started, 'finished_monotonic': time.monotonic()}
        self.retain(record)
        assert actual.returncode == 0, record
        return json.loads(actual.stdout)

    def retain(self, record):
        self.commands.append(record)
        path = self.case.base / 'original maintenance responses.json'
        with path.open('w') as stream:
            json.dump(self.commands, stream, sort_keys=True, indent=2)
            stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
