"""Fixed test-only captured workflow dispatcher; no public entry enablement."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time


def save(path, value):
    descriptor, name = tempfile.mkstemp(prefix='.pending-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w') as stream:
            json.dump(value, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def dispatch(context, engine):
    fixed = json.loads(engine.read_asset('host/fixed-input.json'))
    phase = context['request'].get('phase') if isinstance(context['request'], dict) else None
    scoped = fixed.get('scoped_reuse') is True
    if scoped:
        if (context['request'] != {'fixture_version': 1, 'phase': phase} or phase not in ('seed', 'reuse')
                or type(context['request'].get('fixture_version')) is not int):
            raise ValueError('fixed scoped fixture phase required')
        context = {**context, 'request': {'fixture_version': 1}}
    capture_only = context['request'] == {'fixture_version': 1, 'capture_only': True}
    if (context['skill'] != 'f03c-native-accept' or
            context['request'] not in ({'fixture_version': 1}, {'fixture_version': 1, 'capture_only': True})
            or capture_only and context['request']['capture_only'] is not True
            or type(context['request'].get('fixture_version')) is not int):
        raise ValueError('fixed internal fixture request required')
    scope = context['scope']
    identity = engine.package_identity(root=scope['original_root'])
    workflow = {'native_role': 'native', 'intent': {'scope': scope,
        'derived_root': scope['original_root'], 'derived_digest': identity['digest'],
        'inputs': {'request': fixed['request_reference']},
        'secret_refs': {'github_token': 'INSTALLED_FIXTURE_TOKEN'}}}
    home = Path(os.environ['XDG_STATE_HOME'])
    if not home.is_absolute() or home != home.resolve() or home.is_relative_to(Path(scope['workspace'])):
        raise ValueError('fixture state must be canonical and outside workspace')
    key = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    directory = home / 'f03c-dispatch' / key
    if scoped:
        directory = directory / phase
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / 'reservation.lock').open('a') as lock:
        deadline = time.monotonic() + .25
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError('fixed fixture reservation lock deadline') from None
                time.sleep(.01)
        path = directory / 'reservation.json'
        if capture_only:
            pure = engine.inspect_workflow_pure_v1(workflow=workflow)
            save(directory / 'pure.json', pure)
            if not pure.get('bound') or not pure.get('identity') or not pure.get('admitted'):
                return {'status': 'captured', 'phase': 'pure', 'bound': pure.get('bound', False)}
            workflow['expected_pure_identity'] = pure['identity']
            plan = engine.inspect_workflow(workflow=workflow)
            save(directory / 'configured.json', plan)
            return {'status': 'captured', 'phase': 'configured', 'bound': plan.get('bound', False)}
        if path.exists():
            record = json.loads(path.read_bytes())
            retained = record['workflow']
            if retained['intent'] != workflow['intent'] or retained['native_role'] != 'native':
                raise ValueError('immutable original fixture intent changed')
            workflow = retained
        else:
            pure = engine.inspect_workflow_pure_v1(workflow=workflow)
            save(directory / 'pure.json', pure)
            if not pure.get('bound') or not pure.get('identity'):
                raise ValueError('fixed fixture pure plan is not bound; private pure.json retained')
            workflow['expected_pure_identity'] = pure['identity']
            plan = engine.inspect_workflow(workflow=workflow)
            save(directory / 'configured.json', plan)
            if (not plan.get('bound') or not plan.get('identity') or
                    plan.get('selection_binding') != 'actual-configured-runner' or
                    plan.get('selected_role') != 'native' or
                    plan.get('selected_runtime') != 'codex-app-server@0.172.0'):
                raise ValueError('fixed fixture configured plan is not bound')
            workflow['expected_identity'] = plan['identity']
            record = {'workflow': workflow, 'pure': pure, 'configured': plan, 'attempted': False}
            save(path, record)
        if record['attempted']:
            found = engine.lookup_workflow(workflow=workflow)
            if not found.get('found'):
                return {'status': 'waiting', 'uncertain': True}
            root = found['retained']
        else:
            record['attempted'] = True
            save(path, record)
            # An uncertain POST stays attempted. No fresh replacement start.
            root = engine.start_workflow(workflow=workflow)
        status = engine.workflow_status(workflow=workflow, run_id=root['run_id'])
        save(directory / 'latest-status.json', status)
        return {'status': 'terminal' if status['terminal'] else 'waiting',
                'engine_status': status, 'run_id': root['run_id']}
