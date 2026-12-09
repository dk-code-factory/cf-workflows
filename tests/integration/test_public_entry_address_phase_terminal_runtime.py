"""Tests that require the real agent-workflow engine."""
from test_public_entry_address_phase_terminal import *
import ast
import copy
import fcntl
import inspect
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import tempfile
import time
import unittest
from unittest.mock import patch
from cf_workflows import admission
from tests import public_entry_address_phase_certificate as cert
from tests import public_entry_address_phase_fixture as fixture
from tests import public_entry_address_phase_component as phase
from tests import public_entry_address_component as address
from tests import installed_feedback_component as feedback
from tests.ci_grant_witness import WitnessBoundary, identity as witness_identity
from tests.public_entry_address_phase_component import (PhaseEvidence, AuthenticatedAddressCodex,
    AuthenticatedAddressClaude)
from tests.public_entry_address_image_component import AddressImageCodexTerminal, commands as original_commands
from tests.public_entry_address_image_claude_terminal_component import AddressImageClaudeTerminal
from tests.public_entry_read_component import ReadCodexTerminal
from tests.address_phase_evidence_collector import FixedAddressClosure
import test_public_entry_address_phase_terminal as _offline




def contract():
    value = cert.strict((cert.FIXTURE / 'manifest.json').read_bytes())
    for name, digest in value['consumed_files'].items():
        path = Path(__file__).parents[2] / name
        cert.require(not path.is_symlink() and cert.sha(path.read_bytes()) == digest, 'terminal source closure differs')
    cert.require(value['hooks'] == 500 and value['GH'] == 237 and value['helpers'] == 16 and value['native'] == 3
        and value['work_seconds'] == 45 and value['cleanup_seconds'] == 15 and value['cap_seconds'] == 60)
    return value


def scripted_files():
    """Original helper replay, with visibly SCRIPTED authentication placeholders."""
    value = cert.replay(); files = {'lock': b'', 'budget.json': admission.canonical(cert.BUDGET)}
    rows = []
    def body(item):
        raw = admission.canonical(item); name = cert.sha(raw); files['cells/' + name] = raw; return name
    def append(hook, kind, data):
        rows.append(admission.canonical({'version': 1, 'hook': hook, 'kind': kind, 'data': data}) + b'\n')
    identity = body({'qualification': 'SCRIPTED parser placeholder; no engine identity'})
    for number, hook in enumerate(value['hooks'], 1):
        request = cert.strict(value['cells'][hook['request']].encode())
        operation = request['input']['operation']
        if operation == 'native_accept':
            request['input'] = request['input']['payload']
        request_ref = body({'operation': 'native_accept' if operation == 'native_accept' else 'invoke', 'request': request})
        append(number, 'pending', {'request': request_ref})
        append(number, 'authenticated', {'request': request_ref, 'identity': identity})
        for index in range(hook['GH_start'], hook['GH_end']):
            gh = value['gh'][index]; ordinal = index + 1
            append(number, 'gh_request', {'ordinal': ordinal,
                'request': body(cert.strict(value['cells'][gh['request']].encode()))})
            if 'stdout' in gh:
                raw = gh['stdout'].encode(); name = cert.sha(raw); files['cells/' + name] = raw
                append(number, 'gh_response', {'ordinal': ordinal, 'stdout': name})
            else:
                name = cert.sha(b''); files['cells/' + name] = b''
                append(number, 'gh_response', {'ordinal': ordinal, 'error': {'type': 'CommandFailed',
                    'code': 73, 'stdout': name, 'stderr': 'not retained by original capture.run'}})
        append(number, 'returned', {'response': body(cert.strict(value['cells'][hook['response']].encode()))})
    files['journal.jsonl'] = b''.join(rows)
    return files


def scripted_join(phase='execute'):
    """Only in-memory engine/authentication schema dictionaries, never engine SQL."""
    root, run_id, attempt_id = 'a' * 32, 'b' * 32, 'c' * 32
    context = {'run_id': run_id, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
        'attempt_id': attempt_id, 'attempt': 1, 'generation': 1,
        'operation_key': cert.engine_hash([run_id, 'action', 'action', 0]), 'execution_fingerprint': 'd' * 64}
    inputs = {'operation': 'alignment_gate', 'payload': {'plan': 'artifacts/' + 'e' * 64 + '.json'}}
    bindings = {'format': 'SCRIPTED-schema-only'}; result = {'output': {'SCRIPTED': True}, 'evidence': {'SCRIPTED': True}}
    attempt = {'id': attempt_id, 'run_id': run_id, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
        'number': 1, 'status': 'succeeded', 'result': {'outputs': result['output']}}
    name = 'container_' + cert.engine_hash(['workflows/helper.yml', 'action', 'action'])
    contract = {'name': name, 'implementation': 'SCRIPTED-not-an-admitted-engine-policy', 'effect': 'external_mutation',
        'input_schema': {'type': 'object'}, 'output_schema': {'type': 'object'}, 'fingerprint': 'f' * 64}
    action = {'context': {**context, 'credential_refs': {'GH_TOKEN': 'github_token'}}, 'input': inputs,
        'bindings': bindings, 'result': result, 'attempt': attempt, 'state': 'completed', 'revision': 2,
        'input_fingerprint': cert.engine_hash(inputs), 'bindings_fingerprint': cert.engine_hash(bindings), 'contract': contract}
    expected = {'root': root, 'native_plan': '1' * 64, 'owner': {'run_id': root, 'generation': 1},
        'package': {'SCRIPTED': 'package'}, 'provenance': {'SCRIPTED': 'provenance'}}
    identity = {'version': 1, 'phase': phase, 'original_action': {'workflow': 'workflows/helper.yml',
        **{k: context[k] for k in ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation')}},
        'runtime_owner': expected['owner'], 'root_run_id': root, 'native_plan_identity': expected['native_plan'],
        'package': expected['package'], 'provenance': expected['provenance']}
    request = {'protocol': 'action-v1', 'phase': phase, 'context': context,
        'runtime_owner': expected['owner'], 'input': inputs}
    response = {'protocol': 'action-v1', 'phase': phase}
    if phase == 'bindings':
        response.update(capabilities=['bindings', 'execute', 'validate_checkpoint', 'reconcile'],
            read_only_phases=['bindings', 'validate_checkpoint', 'reconcile'], bindings=bindings)
    elif phase == 'validate_checkpoint':
        request['checkpoint'] = {'bindings': bindings, 'result': result}; response['valid'] = True
    else:
        response['result'] = result
    hook = {'request': {'operation': 'invoke', 'request': request}, 'identity': identity, 'response': response}
    return hook, action, attempt, {'id': run_id, 'workflow_ref': 'workflows/helper.yml'}, {'application_actions': {name: copy.deepcopy(contract)}}, expected


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_ADDRESS_PHASE_TERMINAL_RUNTIME') == '1',
                     'separate reviewed full generated-Codex phase runtime proposal required')
class AuthenticatedCodexRuntime(unittest.TestCase):
    def test_full_original_three_role_terminal_and_reentry(self):
        phase.runtime_binding()
        component = AuthenticatedAddressCodex(self); component.prepare(); component.execute()


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_ADDRESS_PHASE_TERMINAL_RUNTIME') == '1',
                     'separate reviewed full generated-Claude phase runtime proposal required')
class AuthenticatedClaudeRuntime(unittest.TestCase):
    def test_full_original_three_role_terminal_and_reentry(self):
        phase.runtime_binding()
        component = AuthenticatedAddressClaude(self); component.prepare(); component.execute()
