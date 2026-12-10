"""Read one original public disposal; no engine effect or qualification authority."""
import hashlib
import re
from pathlib import Path

from . import admission, installed_issue_journal, issue_assessment_recovery, recovery

_HISTORICAL = frozenset(('a149223f9a8a4cb2d04d30cfe89c81e9bda1e737148bf66eb743d91ba4114456',
                       'f84074c7860c5c66d92a8d8f790e6b17da3241bb70eee4bd135693c19e7d6876'))
_PUBLIC = 'ecaa12f01ef89006e824ad9b4ad3a56c45a2f229d740797fd7b00412ed761d86'


def _closed_handles(bound, namespace):
    """Join the retained finalizer's closed sessions to every accepted Walk stage."""
    read = lambda ref: recovery._issue_plan(namespace, ref)
    detail = bound['disposition']
    intent = read(detail['intent'])
    receipt = read(intent['receipt'])['result']['output']
    native = admission.fields(receipt['native_handles'], 'disposal.native_handles',
        ('root_run_id', 'native_plan_identity', 'scope_digest', 'capture_identity', 'finalized', 'handles'))
    admission.require(native['finalized'] is True and native['root_run_id'] == bound['owner']['root_run_id']
        and native['native_plan_identity'] == bound['owner']['native_plan_identity'] and
        all(type(native[k]) is str and re.fullmatch('[0-9a-f]{64}', native[k])
            for k in ('native_plan_identity', 'scope_digest', 'capture_identity')),
        'disposal', 'original finalized native scope differs')
    handles = native['handles']
    admission.require(type(handles) is list and 0 < len(handles) <= 8192, 'disposal', 'native handles are unbounded')
    attempts, messages, successful, previous = {}, set(), set(), None
    for handle in handles:
        admission.fields(handle, 'disposal.handle', ('run_id', 'workflow', 'job', 'step', 'iteration',
            'attempt_id', 'attempt', 'agent', 'attempt_status', 'message_owner_attempt_id', 'worker_present', 'closed', 'messages'))
        coordinate = tuple(handle[k] for k in ('run_id', 'job', 'step', 'iteration', 'attempt'))
        admission.require(all(type(handle[k]) is str and re.fullmatch('[0-9a-f]{32}', handle[k])
            for k in ('run_id', 'attempt_id', 'message_owner_attempt_id')) and
            handle['workflow'] == 'workflows/alternatives-stage.yml' and handle['job'] == 'native' and
            handle['step'] == 'stage' and all(type(handle[k]) is int and handle[k] >= 1 for k in ('iteration', 'attempt')) and
            type(handle['agent']) is str and re.fullmatch('agent_[0-9a-f]{32}', handle['agent']) and
            handle['attempt_status'] in ('succeeded', 'failed', 'canceled', 'skipped', 'running', 'needs_attention') and
            type(handle['worker_present']) is bool and handle['closed'] is True and
            type(handle['messages']) is list and len(handle['messages']) <= 8192 and
            (handle['worker_present'] or handle['attempt_status'] != 'succeeded' and not handle['messages']) and
            handle['attempt_id'] not in attempts and (previous is None or previous < coordinate),
            'disposal', 'original closed handle differs')
        attempts[handle['attempt_id']] = handle
        previous, sequence = coordinate, 0
        for message in handle['messages']:
            admission.fields(message, 'disposal.message', ('message_id', 'sequence', 'generation', 'status',
                'session_fingerprint', 'result_sha256', 'terminal', 'cleanup_confirmed'))
            admission.require(type(message['message_id']) is str and re.fullmatch('[0-9a-f]{32}', message['message_id']) and
                message['message_id'] not in messages and len(messages) < 8192 and
                type(message['sequence']) is int and message['sequence'] > sequence and
                type(message['generation']) is int and message['generation'] >= 0 and
                message['status'] in ('succeeded', 'failed', 'canceled', 'skipped') and
                message['terminal'] is True and message['cleanup_confirmed'] is True and
                type(message['result_sha256']) is str and re.fullmatch('[0-9a-f]{64}', message['result_sha256']) and
                type(message['session_fingerprint']) is str and (not message['session_fingerprint'] or
                    re.fullmatch('[0-9a-f]{64}', message['session_fingerprint'])) and
                (message['status'] != 'succeeded' or message['generation'] > 0),
                'disposal', 'native message is not closed with confirmed cleanup')
            messages.add(message['message_id']); sequence = message['sequence']
            if handle['worker_present'] and message['status'] == 'succeeded' and message['session_fingerprint']:
                successful.add(handle['agent'])
    for handle in handles:
        owner = attempts.get(handle['message_owner_attempt_id'])
        admission.require(owner is not None and owner['message_owner_attempt_id'] == owner['attempt_id'] and
            all(handle[k] == owner[k] for k in ('workflow', 'job', 'step', 'iteration', 'agent', 'worker_present', 'closed')) and
            (handle['attempt_id'] == owner['attempt_id'] or not handle['messages']) and
            (handle['run_id'] != owner['run_id'] or handle['attempt_id'] == owner['attempt_id'] or owner['attempt'] < handle['attempt']),
            'disposal', 'native message attempt ownership differs')
        if handle['attempt_status'] in ('running', 'needs_attention'):
            admission.require(handle['attempt_id'] == owner['attempt_id'] and bool(handle['messages']) and
                any(alias['message_owner_attempt_id'] == handle['attempt_id'] and
                    alias['attempt_id'] != handle['attempt_id'] and alias['attempt_status'] == 'succeeded'
                    for alias in handles), 'disposal', 'unfinished native attempt has no successful recovery alias')
    terminal = read(detail['inputs']['terminal'])
    accepted, claims, operations, terminal_claims = set(), set(), set(), set()
    attempts_by_claim = {}
    for reference in terminal['attempts']:
        attempt = admission.fields(read(reference), 'disposal.terminal_attempt',
            ('seq', 'key', 'stage', 'operation', 'binding', 'head', 'dependencies', 'request',
             'state', 'session', 'result', 'reference'))
        admission.require(type(attempt['operation']) is str and type(attempt['key']) is str and
            attempt['operation'] not in attempts_by_claim and
            attempt['reference'] == attempt['key'] + '@' + attempt['operation'], 'disposal', 'duplicate terminal attempt')
        admission.require(attempt['state'] in ('complete', 'superseded') and
            (attempt['state'] == 'superseded' and attempt['session'] is None and attempt['result'] is None or
             type(attempt['session']) is str and re.fullmatch('agent_[0-9a-f]{32}', attempt['session']) and
                attempt['result'] is not None), 'disposal', 'terminal attempt state or session differs')
        attempts_by_claim[attempt['operation']] = attempt
    rows = {row['id']: row for row in bound['journal']}
    for reference in terminal['operations']:
        value = read(reference)
        admission.fields(value, 'disposal.terminal_operation', ('operation', 'input', 'request', 'result'))
        row = rows.get(value.get('operation'))
        request = admission.fields(read(value['request']), 'disposal.terminal_request', ('plan', 'owner', 'inputs'))
        admission.fields(value['result'], 'disposal.terminal_result', ('output', 'evidence'))
        admission.require(row is not None and row['id'] not in operations and row['state'] == 'complete' and row['result'] == reference and
            value['input'] == row['input'] and value['result']['evidence'] == {'operation': row['id'], 'input': row['input']} and
            request['plan'] == bound['plan']['fingerprint'] and request['owner'] == bound['marker']['owner'] and
            request['inputs'].get('task') == detail['inputs']['task'] and
            row['input'] == admission.digest([request['plan'], request['owner'], request['inputs']]),
                          'disposal', 'terminal operation is not committed')
        operations.add(row['id'])
        if row['kind'] == 'alternatives_accept':
            claim = request['inputs']['claim']
            admission.require(type(claim) is str and claim in attempts_by_claim,
                'disposal', 'committed claim has no terminal attempt')
            terminal_claims.add(claim)
        if row['kind'] == 'alternatives_accept' and value['result']['output'].get('accepted') is True:
            admission.require(request['inputs']['status'] == 'succeeded', 'disposal', 'accepted stage is not successful')
            agent, claim = request['inputs']['agent'], request['inputs']['claim']
            attempt = attempts_by_claim.get(claim)
            admission.require(type(agent) is str and re.fullmatch('agent_[0-9a-f]{32}', agent) and
                agent not in accepted and claim not in claims and attempt is not None and
                (attempt['session'] == agent or attempt['state'] == 'superseded' and
                    attempt['session'] is None and attempt['result'] is None),
                'disposal', 'accepted session differs from its terminal attempt')
            accepted.add(agent); claims.add(claim)
    committed = set()
    for row in rows.values():
        if row['kind'] != 'alternatives_accept' or row['state'] != 'complete':
            continue
        value = read(row['result'])
        request = read(value['request'])
        if (request['plan'] == bound['plan']['fingerprint'] and request['owner'] == bound['marker']['owner'] and
                request['inputs'].get('task') == detail['inputs']['task'] and
                value['result']['output'].get('accepted') is True):
            committed.add(row['id'])
    admission.require(committed <= operations, 'disposal', 'accepted terminal operation is missing')
    admission.require(set(attempts_by_claim) <= terminal_claims, 'disposal', 'terminal attempt has no committed claim')
    required = {claim for claim, attempt in attempts_by_claim.items() if attempt['session'] is not None}
    admission.require(bool(accepted) and required <= claims and accepted <= successful, 'disposal', 'original accepted sessions are not closed')


def observe(transport, workflow, result):
    """Accept only closed current output or an exact historical four-output root."""
    end = transport.caller_end_ns() if transport._caller_deadline is not None else None
    def current():
        if end is not None:
            admission.require(transport.caller_end_ns() == end, 'caller_deadline', 'original disposal observation end changed')
    _, original = installed_issue_journal._read(transport)
    admission.require(original['attempted'] and original['workflow'] == workflow and
        transport.engine.package_identity(root=workflow['intent']['derived_root']) == original['binding']['identity'],
        'disposal', 'original attempted workflow or captured source changed')
    raw = (Path(workflow['intent']['derived_root']) / transport.contract.workflow).read_bytes()
    source = hashlib.sha256(raw).hexdigest()
    outputs = result['workflow_result']['outputs']
    if source in _HISTORICAL:
        admission.fields(outputs, 'workflow_result.outputs', transport.contract.outputs)
        current()
        return {'status': 'held', 'reason': 'original native assessment handle closure is not qualified'}
    admission.require(source == _PUBLIC, 'disposal', 'unrecognized original disposal workflow source')
    admission.fields(outputs, 'workflow_result.outputs', transport.contract.outputs + ('assessment_disposition',))
    output = admission.fields(outputs['assessment_disposition'], 'assessment_disposition', ('disposed', 'tombstone'))
    admission.require(output['disposed'] is True and type(output['tombstone']) is str and
        re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', output['tombstone']), 'disposal', 'expected a committed disposal tombstone')
    namespace = Path(original['issue']['namespace'])
    terminal = recovery._issue_plan(namespace, outputs['analysis'])
    admission.require(type(terminal) is dict, 'disposal', 'analysis must be an original terminal artifact')
    key = terminal.get('key')
    admission.require(type(key) is str and re.fullmatch('[0-9a-f]{64}', key), 'disposal', 'analysis owner is missing')
    bound, _, directory = issue_assessment_recovery.physical_absence(namespace, key, recovery._issue_plan, recovery._issue_identity)
    current()
    admission.require(directory is None and bound['original'] == original and bound['owner']['root_run_id'] == result['run_id'] and
        bound['owner']['native_plan_identity'] == workflow['expected_identity'] and
        bound['disposition']['state'] == 'complete' and bound['disposition']['result'] == output['tombstone'] and
        bound['disposition']['inputs']['terminal'] == outputs['analysis'] and
        all(row['state'] == 'complete' for row in bound['journal']),
        'disposal', 'disposal belongs to another analysis, root or original attempt')
    _closed_handles(bound, namespace)
    current()
    after, _, directory = issue_assessment_recovery.physical_absence(namespace, key, recovery._issue_plan, recovery._issue_identity)
    admission.require(after == bound and directory is None and installed_issue_journal._read(transport)[1] == original and
        transport.engine.package_identity(root=workflow['intent']['derived_root']) == original['binding']['identity'],
        'disposal', 'original attempt or captured source changed during disposal observation')
    current()
    return {'status': 'disposed', 'tombstone': output['tombstone']}
