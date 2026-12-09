"""Finite no-skill requested-effort component contracts; public execution holds.

Packet validation binds source and original calls. Runtime validation consumes
actual worker/message/provider evidence; neither function admits a workflow or
creates application claims, acceptance, reuse or recovery authority.
"""
from . import persistence
import base64
import copy
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import sys

from . import admission, dk_pr_fix, package

KIND = 'cf-ordinary-effort-applied-packet-v1'
LABELS = ('high', 'low', 'sibling', 'verifier')
EXPECTED = {'high': ('gpt-5.4', 'high'), 'low': ('gpt-5.4-mini', 'low'),
            'sibling': ('gpt-5.4', 'high'), 'verifier': ('gpt-5.4', 'high')}


def require(value, message='ordinary effort component differs'):
    if not value:
        raise ValueError(message)


def _helpers():
    # Only the installed fixed decoder is imported, never packet-provided code.
    name = '_cf_ordinary_effort_component'
    if name not in sys.modules:
        source = dk_pr_fix.INSTALL / 'workflows/helpers/prfix'
        spec = importlib.util.spec_from_file_location(name, source / '__init__.py',
            submodule_search_locations=[str(source)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return tuple(importlib.import_module(name + '.' + n) for n in
                 ('native_controls', 'native_control_contract', 'prepare'))


def validate_packet(value):
    """Reconstruct original graph and control derivation without executing it."""
    value = copy.deepcopy(value)
    require(type(value) is dict and set(value) == {'version', 'kind', 'execution_authority', 'request',
        'source_native_sha256', 'source_manifest_key', 'prepared_digest', 'plan', 'plan_reference', 'calls',
        'repository_bundle', 'local_head', 'local_tree', 'claims', 'accepted_reports', 'cf_source_commit',
        'cf_source_dirty', 'semantic_assessment', 'remote_observation'})
    require(type(value['version']) is int and value['version'] == 1 and value['kind'] == KIND and
            value['execution_authority'] == 'none' and type(value['claims']) is int and value['claims'] == 0 and
            type(value['accepted_reports']) is int and value['accepted_reports'] == 0 and
            type(value['cf_source_dirty']) is bool and
            value['semantic_assessment'] == 'scripted-fixture-only' and
            value['remote_observation'] == 'scripted-original-compiler-snapshot')
    request = value['request']
    require('skills' not in request and request['native_role'] == 'coder' and
            request['workflow'] == 'workflows/main.yml')
    controls, contract, compiler = _helpers()
    files = {}
    for row in request['sources']:
        require(row['classification'] == 'nonsecret')
        source = row['input']; path = package.local_path(source['Path'], 'source.Path')
        require(path not in files and type(source['Mode']) is int)
        files[path] = (source['Mode'], base64.b64decode(source['Data'], validate=True))
    # The configured source is the sole separately declared workspace asset.
    config = files.pop('workspace-agents.yml')
    require(request['config'] == 'workspace-agents.yml' and config[0] == 0o644)
    manifest = controls._validate_v2(files)
    original = controls._files(dk_pr_fix.INSTALL)
    require(manifest['source_files'] == controls.records(original), 'component base differs from installed source')
    require(manifest['key'] == value['source_manifest_key'] and
            manifest['prepared_digest'] == value['prepared_digest'] and
            hashlib.sha256(files['workflows/native.yml'][1]).hexdigest() == value['source_native_sha256'])
    plan, calls = value['plan'], value['calls']
    require(set(calls) == set(LABELS) and plan['turns'] == 8 and
            value['plan_reference'] == 'artifacts/' + admission.digest(plan) + '.json')
    reviews = [task for task in plan['tasks'] if task['kind'] == 'review']
    require([calls[label]['task'] for label in LABELS[:3]] == reviews and len(reviews) == 3)
    require(calls['verifier']['task']['id'] == 'finding_verification')
    definitions = {role: original['workflows/agents/' + role + '.yaml'][1]
                   for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
    require(plan['definitions'] == {role: hashlib.sha256(raw).hexdigest() for role, raw in definitions.items()})
    for label in LABELS:
        row = calls[label]; task = row['task']
        require(set(row) == {'task', 'assignment', 'inputs', 'call', 'delivery_call', 'component',
                             'call_sha256', 'assignment_sha256'})
        require(task in plan['tasks'] and task['writes'] is False and 'supplied_skill' not in task and
                row['call_sha256'] == admission.digest(row['call']) and
                row['assignment_sha256'] == admission.digest(row['assignment']))
        controls._associate_call(plan, task, row['assignment'], row['call'], row['inputs'])
        if label in ('high', 'low'):
            expected = {'reasoning_effort': 'high'} if label == 'high' else {
                'model': 'gpt-5.4-mini', 'reasoning_effort': 'low'}
            require(task.get('agent') == expected)
            projection = controls._project_call_manifest(plan, task, row['assignment'], row['call'],
                                                         row['inputs'], manifest)
            contract._parse_files(files, task, projection)
            require(row['delivery_call'] == projection['delivery_call'] and
                    row['component'] == projection['prospective_component'])
            parsed = compiler.agent_definition(files[projection['definition_path']][1])
            require(parsed['reasoning-effort'] == EXPECTED[label][1])
            if label == 'high':
                require(projection['definition_path'] == 'workflows/agents/reviewer.yaml' and
                        files[projection['definition_path']] == original[projection['definition_path']])
            else:
                require(projection['definition_path'] != 'workflows/agents/reviewer.yaml')
        else:
            require('agent' not in task and 'native_control' not in task and row['delivery_call'] == row['call'] and
                    row['component'] == {'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1})
    require(request['inputs'] == calls['high']['delivery_call'])
    return {'manifest': manifest['key'], 'expected_controls': copy.deepcopy(EXPECTED),
            'execution_authority': 'none'}



def read_frozen_packet(reference, cf_commit):
    """Read the exact separately qualified component packet before dispatch."""
    require(type(reference) is dict and set(reference) == {'path', 'sha256'})
    path = Path(reference['path'])
    require(path.is_absolute() and path.resolve(strict=True) == path and not path.is_symlink())
    with path.open('rb') as stream:
        raw = stream.read((16 << 20) + 1)
    require(len(raw) <= 16 << 20 and hashlib.sha256(raw).hexdigest() == reference['sha256'])
    # This full source packet has its own existing16MiB bound. The ordinary
    # admission document decoder retains its stricter1MiB public boundary.
    def pairs(rows):
        result = {}
        for key, value in rows:
            require(key not in result, 'duplicate ordinary packet JSON key')
            result[key] = value
        return result
    def constant(_):
        raise ValueError('nonfinite ordinary packet JSON number')
    try:
        packet = persistence.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
        persistence.dumps(packet, allow_nan=False)
    except (RecursionError, UnicodeError) as error:
        raise ValueError('invalid ordinary packet JSON') from error
    validate_packet(packet)
    require(packet['cf_source_dirty'] is False and packet['cf_source_commit'] == cf_commit)
    return raw, packet


def validate_runtime(packet, report, *, engine_commit, engine_fingerprint, asset_sha256):
    """Check actual no-skill invocation, continuation and retained recovery.

    A matching caller dictionary is not authority: the component must receive
    this report from its separately hash-qualified actual engine test artifact.
    """
    validate_packet(packet)
    require(report['engine']['commit'] == engine_commit and
            report['engine']['source_fingerprint'] == engine_fingerprint and
            report['engine']['dirty'] == 'false' and
            report['asset_manifest_sha256'] == asset_sha256)
    require(report['kind'] == 'cf-ordinary-effort-applied-result-v1' and
            report['packet_sha256'] == admission.digest(packet) and
            report['execution_authority'] == 'none' and report['application_acceptance'] == 'not_executed' and
            report['actual_container'] is False and type(report['live_provider_calls']) is int and
            report['live_provider_calls'] == 0 and report['native_component_limit_seconds'] == 45)
    observations = report['gateway']['requests']
    require([row['label'] for row in observations] == ['high', 'continuation', 'low', 'sibling', 'verifier'])
    for row in observations:
        label = 'high' if row['label'] == 'continuation' else row['label']
        require((row['model'], row['effort']) == EXPECTED[label] and row['ordinal'] == 1)
    require(report['gateway']['verifier_saw_original_finding'] is True)
    before, after = report['workers_before'], report['workers_after']
    require(len(before) == 1 and len(after) == 4)
    first = before[0]
    require(first['remaining_turns'] == 7 and first['task_turns'] == 8 and first['session_id'])
    require(len({row['session_id'] for row in after}) == 4 and all(row['session_id'] for row in after))
    original = [row for row in after if row['id'] == first['id']]
    require(len(original) == 1 and original[0]['session_id'] == first['session_id'] and
            original[0]['remaining_turns'] == 6 and original[0]['task_turns'] == 8)
    require(all(not row.get('skill') and not row.get('skill_evidence') and
                not row.get('skill_child_permits') and row['status'] == 'closed' for row in after))
    messages = report['all_native_messages']
    require(set(messages) == {row['id'] for row in after})
    for worker in after:
        rows = messages[worker['id']]
        require(len(rows) == (2 if worker['id'] == first['id'] else 1) and
                all(row['status'] == 'succeeded' and row['worker_id'] == worker['id'] and
                    row['task_attempt_id'] for row in rows))
        expected_generations = [1, 2] if worker['id'] == first['id'] else [2]
        require([row['execution_generation'] for row in rows] == expected_generations)
        source_task = rows[0]['input']['task']['id']
        labels = [label for label in LABELS if packet['calls'][label]['task']['id'] == source_task]
        require(len(labels) == 1 and worker['agent_definition']['model_reasoning_effort'] == EXPECTED[labels[0]][1])
        if worker['id'] != first['id']:
            require(worker['remaining_turns'] == 7 and worker['task_turns'] == 8)
    recovery = report['recovery']
    require(recovery['generation_before'] == 1 and recovery['generation_after'] == 2 and
            recovery['removed_mutable_sources'] is True and recovery['fresh_store_verified'] is True and
            recovery['original_message_id'] == messages[first['id']][0]['id'] and
            recovery['fresh_message_id'] == recovery['original_message_id'] and
            recovery['capture_identity_before'] == recovery['capture_identity_after'] and
            recovery['native_plan_identity_before'] == recovery['native_plan_identity_after'] and
            recovery['held_slots_after'] == 0 and recovery['suspended_after'] == 0 and
            report['usage']['summary']['complete'] is True)
    return {'status': 'component_passed', 'execution_authority': 'none'}
