"""Finite transport probe; not a cf-workflows entry or acceptance result."""
import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

from cf_workflows.installed_workflows import CIObservationTransport


class ObservedPorts:
    def __init__(self, engine):
        self.engine, self.calls = engine, []

    def workflow_status(self, **args):
        self.calls.append('status')
        return self.engine.workflow_status(**args)

    def wait_workflow_status(self, **args):
        self.calls.append('wait')
        return self.engine.wait_workflow_status(**args)

    def read_workflow_result(self, **args):
        self.calls.append('result')
        return self.engine.read_workflow_result(**args)

    def read_workflow_gates(self, **args):
        self.calls.append('gates')
        return self.engine.read_workflow_gates(**args)


def dispatch(context, engine):
    scope = context['scope']
    root = Path(scope['original_root'])
    path = Path(scope['workspace']) / 'probe-original.json'
    identity = engine.package_identity(root=str(root))
    initial = not path.exists()
    if initial:
        workflow = {'intent': {'scope': scope, 'derived_root': str(root),
            'derived_digest': identity['digest'], 'inputs': {}}}
        pure = engine.inspect_workflow_pure_v1(workflow=copy.deepcopy(workflow))
        workflow['expected_pure_identity'] = pure['identity']
        configured = engine.inspect_workflow(workflow=copy.deepcopy(workflow))
        workflow['expected_identity'] = configured['identity']
        if context['request'] == {'inputs': {}, 'operation': 'preflight'}:
            return {'preflight': True, 'pure_bound': pure['bound'],
                    'configured_bound': configured['bound'], 'attempted': False}
        assert context['request'] == {'inputs': {}}
        saved = {'workflow': workflow, 'attempted': True,
                 'original_end_ns': context['caller_deadline']['end_ns']}
        # Persist the fixed intent before exactly one actual start. Production
        # journal uncertainty is separately qualified by the public adapter tests.
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, 'w') as output:
            json.dump(saved, output, sort_keys=True)
        run = engine.start_workflow(workflow=copy.deepcopy(workflow))
    else:
        saved = json.loads(path.read_bytes())
        assert saved['attempted'] is True
        assert saved['original_end_ns'] > 0
        workflow = saved['workflow']
        found = engine.lookup_workflow(workflow=copy.deepcopy(workflow))
        assert found['found'] is True
        run = found['retained']
    port = CIObservationTransport.__new__(CIObservationTransport)
    port.engine = ObservedPorts(engine)
    port.context, port._caller_deadline = context, context['caller_deadline']
    port.identity = identity
    port.contract = SimpleNamespace(entry='probe', outputs=('complete', 'ready', 'provisional'))
    result = port.observe(workflow, run, _initial=initial)
    return {'observed': result, 'calls': port.engine.calls,
            'original_end_ns': saved['original_end_ns']}
