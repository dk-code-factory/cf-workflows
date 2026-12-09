"""Opt-in full no-custom structural preflight; no whole-main readiness claim.

The finite TEST host calls original MainTransport/dk_pr_fix.preflight. Engine
ports are actual cold APIs; no configured inspection, session or target runs.
Both host selectors remain unrun until their exact artifact proposal is accepted.
"""
import base64
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
import unittest

from cf_workflows import admission, dk_pr_fix, package, runtime_package
from scripts import check_package_build as build_check
from tests.selected_cold_fixture import cold_fixture, digest, snapshot
from tests.test_plan_admission_engine_runtime import SOURCE_FINGERPRINT

HOST = r'''import base64
import copy
import json
import os
from pathlib import Path
from cf_workflows import dk_pr_fix, installed_plans
from cf_workflows.installed_workflows import MainTransport

def dispatch(context, engine):
    # Exclusive fixed journal belongs to this owned cold fixture, never protocol stdout.
    path = Path(context['scope']['original_root']).parent/'default-cold-operations.jsonl'
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try: os.fsync(directory)
        finally: os.close(directory)
        def encode(value):
            if isinstance(value, bytes):
                return {'kind':'bytes','base64':base64.b64encode(value).decode('ascii')}
            raise TypeError('unsupported cold observation type')
        def capture(event):
            stream.write((json.dumps(event,ensure_ascii=False,allow_nan=False,default=encode)+'\n').encode())
            stream.flush();os.fsync(stream.fileno())
        try: return _dispatch(context, engine, capture)
        except BaseException as error:
            try: capture({'phase':'host_error','error':{'type':type(error).__name__,'message':str(error)}})
            except BaseException: pass  # Keep primary failure and earlier durable observations.
            raise


def _dispatch(context, engine, capture):
    calls, pures = [], []
    class ColdOnly:
        def observed(self, operation, request, invoke):
            number = len(calls)-1
            capture({'sequence':number,'phase':'request','operation':operation,'request':copy.deepcopy(request)})
            try: response = invoke()
            except BaseException as error:
                try: capture({'sequence':number,'phase':'error','operation':operation,
                              'error':{'type':type(error).__name__,'message':str(error)}})
                except BaseException: pass
                raise
            capture({'sequence':number,'phase':'response','operation':operation,'response':response})
            return response
        def read_asset(self, name):
            assert name == 'host/cf_workflows/source-installation.json', name
            calls.append({'operation': 'read_asset', 'name': name})
            return self.observed('read_asset', {'name':name}, lambda: engine.read_asset(name))
        def package_identity(self, **arguments):
            calls.append({'operation': 'package_identity', 'request': copy.deepcopy(arguments)})
            return self.observed('package_identity', arguments, lambda: engine.package_identity(**arguments))
        def inspect_workflow_pure_v1(self, *, workflow):
            assert workflow['intent']['scope']['skill'] == 'dk-pr-fix'
            calls.append({'operation': 'inspect_workflow_pure_v1'})
            captured = copy.deepcopy(workflow)
            result = self.observed('inspect_workflow_pure_v1', captured,
                lambda: engine.inspect_workflow_pure_v1(workflow=copy.deepcopy(workflow)))
            pures.append({'request': captured, 'response': copy.deepcopy(result)})
            return result
        def __getattr__(self, name):
            raise AssertionError('forbidden default cold engine operation: ' + name)

    scope = context['scope']
    install, repository = Path(scope['original_root']), Path(scope['workspace'])
    inputs = context['request']['inputs']
    assert set(inputs) == {'schema_version', 'kind', 'phase', 'request', 'configuration', 'invocation', 'deployment'}
    assert inputs['kind'] == 'cf-workflows-admission' and inputs['phase'] == 'inspect'
    assert inputs['configuration'] is inputs['invocation'] is None
    transport = MainTransport(context, ColdOnly(),
        roots={'repository': repository, dk_pr_fix.INSTALL_ROOT: install}, install=install)
    ledger = transport.deferred_ledger()
    try:
        result = dk_pr_fix.preflight(request=copy.deepcopy(inputs['request']), configuration=None,
            invocation=None, deployment=copy.deepcopy(inputs['deployment']), repository=repository,
            transport=transport, install=install, ledger=ledger)
        assert result['preflight'] == 'admitted', result
        assert result['structural'] == 'accepted' and result['semantic'] is None
        assert not any(result['snapshot']['custom'].values())
        assert ledger.ledger is None, 'default structural admission opened canonical Ledger'
        assert transport._validator_binding is transport._question_binding is None
        assert transport._packages == {}
        assert len(pures) == 2 and pures[0]['response'] == pures[1]['response']
        assert {k:v for k,v in pures[1]['request'].items() if k != 'expected_pure_identity'} == pures[0]['request']
        assert pures[1]['request']['expected_pure_identity'] == pures[0]['response']['identity']
        pure = transport.pure
        assert pure == pures[0]['response']
        assert pure['bound'] is True and pure['pending'] is True and pure['admitted'] is False
        assert pure['execution_authority'] == 'none'
        assert pure['boundaries'] and all(item['status'] == 'pending_execution_admission'
            for item in pure['boundaries'])
        assert transport.workflow['intent']['inputs'] == result['inputs']
        assert pure['inputs_digest'] == installed_plans.inputs_digest(result['inputs'])
        retained = transport.retained_root
        assert all(not (retained / name).exists() for name in
            ('semantic', 'sessions', 'workflows', 'outer-request.json', 'selected-proposals'))
        assert not (retained.parents[1] / 'configuration.sqlite3').exists()
        assert not (repository / '.agent-workflow').exists()
        return {'result': result, 'calls': calls, 'pures': pures,
            'workflow': transport.workflow, 'identity': transport.identity,
            'retained_root': str(retained), 'deferred_ledger_opened': False,
            'target_execution': 'not_requested', 'whole_main_readiness': 'not_checked'}
    finally:
        ledger.close()
'''


def request():
    return {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission', 'phase': 'inspect',
        'request': {'pr': 'https://github.com/fixture/one-leaf/pull/17',
            'instructions': 'Inspect the complete default fix graph without executing it.',
            'authorizations': {}}, 'configuration': None, 'invocation': None,
        'deployment': {'execution': {'mode': 'container',
            'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
            'agents': {'task': {'provider': admission.CODEX_PROVIDER,
                'sandbox': 'read-only', 'execution': {'mode': 'local'}}}}}}




def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
