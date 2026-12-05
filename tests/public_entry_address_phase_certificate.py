"""Closed fresh address evidence parser. Input data never grants execution authority."""
from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
import re
import struct
from types import MappingProxyType

from cf_workflows import admission
from tests import dk_pr_fix as _helpers  # noqa: F401
from prfix.core import canonical, digest
from tests.public_entry_address_image_component import commands as original_commands

FIXTURE = Path(__file__).parent / 'fixtures/public_entry_address_phase_terminal'
WORD = 'CCIICIICCIICIICIICCIICIICCIICIICIICIICIICIICIICCIICIICIICCIICIICCIICR'
OPERATIONS = ('snapshot_request', 'prepare', 'alignment_gate', 'claim', 'native_accept', 'task_status',
              'claim', 'native_accept', 'task_status', 'decisions_gate', 'decisions_status',
              'claim', 'native_accept', 'task_status', 'coverage', 'completion')
MAGIC = b'CFADDRESSPHASE\x00\x01'
BODY, PHASE_BYTES, TOTAL_BYTES, MAX_ROWS, MAX_CELLS = 1 << 20, 4 << 20, 8 << 20, 2048, 128
BUDGET = {'version': 1, 'phase_bytes': PHASE_BYTES, 'legacy_bytes': PHASE_BYTES,
          'aggregate_bytes': TOTAL_BYTES, 'rows': MAX_ROWS, 'cells': MAX_CELLS}
_HEX = re.compile('[0-9a-f]{64}')


def require(value, message='closed phase certificate differs'):
    if not value:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def strict(raw, maximum=BODY):
    require(type(raw) is bytes and len(raw) <= maximum, 'bounded phase body required')
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, 'duplicate phase key')
            result[key] = value
        return result
    result = json.loads(raw, object_pairs_hook=pairs,
        parse_constant=lambda _: require(False, 'nonfinite phase value'))
    stack = [(result, 0)]; nodes = 0
    while stack:
        value, depth = stack.pop(); nodes += 1
        require(depth <= 32 and nodes <= 50000, 'phase body depth/node limit')
        if isinstance(value, dict):
            stack.extend((v, depth + 1) for v in value.values())
        elif isinstance(value, list):
            stack.extend((v, depth + 1) for v in value)
    return result


def commands():
    old = original_commands()
    return tuple(argv for letter in WORD for argv in {'C': old[:7], 'I': (old[5],), 'R': (old[-1],)}[letter])


def witness_schedule():
    """Fixed original WORD only; no caller schedule or new grammar."""
    from tests.ci_grant_witness import closed_schedule
    segments = []; position = 0
    for letter in WORD:
        if letter == 'C':
            segments.append({'capture': {'prefix': [position, position + 1],
                'branches': [[position + 2], [position + 3], [position + 4], [position + 5]],
                'suffix': [position + 6]}})
            position += 7
        else:
            require(letter in ('I', 'R'))
            segments.append({'serial': [position]}); position += 1
    expected = commands()
    require(position == len(expected) == 237 and WORD.count('C') == 28
        and WORD.count('I') == 40 and WORD[-1] == 'R' and WORD.count('R') == 1)
    closed_schedule(expected, expected, segments)
    return segments


def replay():
    manifest = strict((FIXTURE / 'manifest.json').read_bytes())
    raw = (FIXTURE / 'replay-v1.json').read_bytes()
    require(sha(raw) == manifest['replay_sha256'], 'source-frozen replay differs')
    value = strict(raw)
    require(value['source_commit'] == '8c6f5bb6b913dacbb0e06dccb2d1d470d75890eb'
        and value['journal_sha256'] == '75fbe0443182a4d2e0e7a3e8299924e8b4bf5cbb4d3f75d94cbf5a28de0ea8fb'
        and value['source_schedule_sha256'] == '899d902fc2890ef2365b8414c8cde07c83a8698081d527d0c740625aa456d0d6'
        and value['source_word'] == WORD, 'accepted helper replay source differs')
    return value


def pack(files):
    """One exact binary pack; raw bodies occur once and overhead is charged."""
    require(set(files) >= {'budget.json', 'journal.jsonl', 'lock'}, 'phase raw files missing')
    require(len(files) <= MAX_CELLS + 3 and len([n for n in files if n.startswith('cells/')]) <= MAX_CELLS)
    entries = []; payload = bytearray()
    for name, raw in sorted(files.items()):
        require(name in ('budget.json', 'journal.jsonl', 'lock') or re.fullmatch(r'cells/[0-9a-f]{64}', name))
        require(type(raw) is bytes and len(raw) <= (PHASE_BYTES if name == 'journal.jsonl' else BODY))
        entries.append({'name': name, 'offset': len(payload), 'length': len(raw), 'sha256': sha(raw)})
        payload.extend(raw)
    index = canonical({'version': 1, 'entries': entries})
    raw = MAGIC + struct.pack('>I', len(index)) + index + bytes(payload)
    require(len(index) <= 65536 and len(raw) <= PHASE_BYTES, 'phase pack byte limit')
    return raw


def unpack(raw):
    require(type(raw) is bytes and len(MAGIC) + 4 <= len(raw) <= PHASE_BYTES and raw.startswith(MAGIC))
    count = struct.unpack('>I', raw[len(MAGIC):len(MAGIC) + 4])[0]
    require(count <= 65536 and len(MAGIC) + 4 + count <= len(raw), 'phase pack index bound')
    offset = len(MAGIC) + 4
    index_raw = raw[offset:offset + count]; index = strict(index_raw)
    require(set(index) == {'version', 'entries'} and index['version'] == 1 and canonical(index) == index_raw)
    require(type(index['entries']) is list and len(index['entries']) <= MAX_CELLS + 3)
    payload = raw[offset + count:]; files = {}; consumed = 0
    for row in index['entries']:
        require(type(row) is dict and set(row) == {'name', 'offset', 'length', 'sha256'})
        require(type(row['name']) is str and row['name'] not in files
            and type(row['offset']) is int and row['offset'] == consumed
            and type(row['length']) is int and 0 <= row['length'] <= PHASE_BYTES)
        end = consumed + row['length']; require(end <= len(payload))
        value = payload[consumed:end]; require(sha(value) == row['sha256'])
        files[row['name']] = value; consumed = end
    require(consumed == len(payload) and pack(files) == raw, 'phase pack has trailing or noncanonical data')
    return files


def parse(files):
    """Preserve raw chronology; associate complete same-hook bounded GH pairs."""
    require(strict(files['budget.json']) == BUDGET and files['lock'] == b'')
    journal = files['journal.jsonl']
    require(journal.endswith(b'\n') and len(journal) <= PHASE_BYTES)
    lines = journal.splitlines(); require(len(lines) == 1974 and len(lines) <= MAX_ROWS, 'complete1974 rows required')
    cells = {name[6:]: raw for name, raw in files.items() if name.startswith('cells/')}
    require(len(cells) <= MAX_CELLS)
    used = set(); hooks = []; current = None; gh = []; pending_gh = {}
    branch_slots = [set(i for branch in segment['capture']['branches'] for i in branch)
                    for segment in witness_schedule() if 'capture' in segment]
    def body(key):
        require(type(key) is str and _HEX.fullmatch(key) and key in cells)
        require(sha(cells[key]) == key and len(cells[key]) <= BODY)
        used.add(key); return cells[key]
    for line in lines:
        row = strict(line)
        require(type(row) is dict and set(row) == {'version', 'hook', 'kind', 'data'}
            and type(row['version']) is int and row['version'] == 1 and type(row['hook']) is int
            and type(row['data']) is dict)
        data, kind = row['data'], row['kind']
        if kind == 'pending':
            require(current is None and not pending_gh and row['hook'] == len(hooks) + 1
                and set(data) == {'request'})
            current = {'request': strict(body(data['request'])), 'request_ref': data['request'], 'GH_start': len(gh)}
        else:
            require(current is not None and row['hook'] == len(hooks) + 1)
            if kind == 'authenticated':
                require('identity' not in current and set(data) == {'request', 'identity'}
                    and data['request'] == current['request_ref'])
                current['identity'] = strict(body(data['identity']))
            elif kind == 'gh_request':
                require('identity' in current and set(data) == {'ordinal', 'request'}
                    and type(data['ordinal']) is int and data['ordinal'] == len(gh) + 1
                    and data['ordinal'] <= 237 and len(pending_gh) < 4)
                if pending_gh:
                    slots = [part for part in branch_slots if data['ordinal'] - 1 in part]
                    require(len(slots) == 1 and all(ordinal - 1 in slots[0] for ordinal in pending_gh),
                        'overlap outside one fixed capture branch epoch')
                item = {'ordinal': data['ordinal'], 'request': strict(body(data['request']))}
                gh.append(item); pending_gh[data['ordinal']] = item
            elif kind == 'gh_response':
                require(type(data.get('ordinal')) is int and data['ordinal'] in pending_gh)
                item = pending_gh[data['ordinal']]
                if set(data) == {'ordinal', 'stdout'}:
                    item['stdout'] = body(data['stdout'])
                else:
                    require(set(data) == {'ordinal', 'error'} and type(data['error']) is dict)
                    error = data['error']
                    require(set(error) == {'type', 'code', 'stdout', 'stderr'} and error['type'] == 'CommandFailed'
                        and error['code'] == 73 and error['stderr'] == 'not retained by original capture.run'
                        and body(error['stdout']) == b'')
                    item['error'] = copy.deepcopy(error)
                del pending_gh[data['ordinal']]
            elif kind == 'returned':
                require('identity' in current and not pending_gh and set(data) == {'response'})
                current['response'] = strict(body(data['response'])); current['GH_end'] = len(gh)
                hooks.append(current); current = None
            else:
                require(False, 'failed/unknown phase row cannot certify terminal')
    require(current is None and not pending_gh and len(hooks) == 500 and len(gh) == 237 and used == set(cells))
    return hooks, gh


def schedule(hooks, action_ids, blocks):
    require(len(hooks) == 500 and len(action_ids) == 16 and len(set(action_ids)) == 16)
    actual = [(h['request']['request']['phase'], action_ids.index(h['request']['request']['context']['attempt_id']) + 1)
              for h in hooks]
    position = 0
    for block in blocks:
        expected = [tuple(item) for item in block['hooks']]; part = actual[position:position + len(expected)]
        if block['kind'] == 'ordered':
            require(part == expected, 'source family/order differs')
        else:
            require(block['kind'] == 'preparation_cohort' and Counter(part) == Counter(expected))
            for action in (1, 2):
                require([phase for phase, number in part if number == action] == ['bindings', 'validate_checkpoint'],
                    'preparation stream order differs')
        position += len(expected)
    require(position == len(actual) and Counter(phase for phase, _ in actual) ==
        {'bindings': 258, 'validate_checkpoint': 226, 'execute': 16})


def helper_operation(operation, request, result, ledger, files):
    """Use the original helper hash domains without creating or changing a ledger."""
    def artifact(reference):
        require(type(reference) is str and re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', reference) and reference in files)
        raw = files[reference]; raw = raw.encode() if isinstance(raw, str) else raw
        require(sha(raw) == Path(reference).stem)
        return strict(raw)
    context = request['context']
    payload = (request['input']['payload'] if set(request['input']) == {'operation', 'payload'} else request['input'])
    require(operation == 'native_accept' or request['input']['operation'] == operation)
    if operation in ('snapshot_request', 'prepare'):
        ident = digest([operation, context['operation_key']])
        fingerprint = digest([operation, payload, context['execution_fingerprint']])
        name = 'preparations/' + ident + '.json'; require(name in files, 'original preparation receipt missing')
        raw = files[name]; saved = strict(raw.encode() if isinstance(raw, str) else raw)
        require(set(saved) == {'input', 'artifact'} and saved['input'] == fingerprint)
        retained = artifact(saved['artifact'])
        require(retained == {'input': fingerprint, 'result': result}
            and result['evidence'] == {'preparation': ident, 'input': fingerprint})
    else:
        plan = artifact(payload['plan'])
        ident = digest([plan['logical_run'], operation, context['operation_key']])
        fingerprint = digest([plan['fingerprint'], payload])
        found = [row for row in ledger['operations'] if row['id'] == ident]
        require(len(found) == 1, 'unique original operation missing')
        saved = found[0]
        require(saved == {'id': ident, 'kind': operation, 'input': fingerprint, 'state': 'complete',
            'result': result['evidence']['artifact']}, 'original operation not complete or differs')
        retained = artifact(saved['result'])
        require(retained['operation'] == ident and retained['input'] == fingerprint)
        retained = copy.deepcopy(retained)
        require(set(retained['result']['evidence']) == {'operation', 'input'})
        retained['result']['evidence']['artifact'] = saved['result']
        require(retained['result'] == result, 'original result artifact differs')
    return artifact


def genuine_helper_replay(value):
    """Preserved8c6f helper evidence only; this never emits a runtime certificate."""
    require(value['source_word'] == WORD and len(value['hooks']) == 500 and len(value['gh']) == 237)
    cells = value['cells']
    def get(ref):
        raw = cells[ref].encode(); require(sha(raw) == ref); return strict(raw)
    requests = [get(h['request']) for h in value['hooks']]
    executes = [(q, get(h['response'])['result']) for q, h in zip(requests, value['hooks']) if q['phase'] == 'execute']
    require(tuple(q['input']['operation'] for q, _ in executes) == OPERATIONS)
    for request, result in executes:
        helper_operation(request['input']['operation'], request, result, value['ledger'], value['files'])
    helper_claims(value['ledger'], value['files'],
        [{'input': q['input'], 'result': result} for q, result in executes])
    actual = [(q['phase'], h['action']) for q, h in zip(requests, value['hooks'])]
    position = 0
    for block in value['schedule_blocks']:
        expected = [tuple(x) for x in block['hooks']]
        require(actual[position:position + len(expected)] == expected)
        position += len(expected)
    require(position == 500)
    by_action = {index + 1: (q, result) for index, (q, result) in enumerate(executes)}
    bindings = {}
    for hook, request in zip(value['hooks'], requests):
        response = get(hook['response']); initial, result = by_action[hook['action']]
        require(request['context'] == initial['context'] and request['input'] == initial['input']
            and response['protocol'] == request['protocol'] == 'action-v1' and response['phase'] == request['phase'])
        if request['phase'] == 'bindings':
            if hook['action'] in bindings:
                require(bindings[hook['action']] == response['bindings'])
            bindings[hook['action']] = response['bindings']
        elif request['phase'] == 'validate_checkpoint':
            require(request['checkpoint'] == {'bindings': bindings[hook['action']], 'result': result}
                and response == {'protocol': 'action-v1', 'phase': 'validate_checkpoint', 'valid': True})
    gh_requests = [get(row['request']) for row in value['gh']]
    require(tuple(tuple(x['argv'][1:]) for x in gh_requests) == commands())
    finite_gh([{'request': q, **({'stdout': row['stdout'].encode()} if 'stdout' in row else
        {'error': {'type': 'CommandFailed', 'code': 73}})} for q, row in zip(gh_requests, value['gh'])])
    require(sha(value['gh_witness'].encode()) == value['gh_witness_sha256'])
    return {'qualification': 'preserved genuine helper replay; no authenticated engine evidence',
            'hooks': 500, 'GH': 237, 'operations': 16, 'claims': len(value['ledger']['claims'])}


def finite_gh(rows):
    from tests.test_public_entry_address_image import stub, WORLD
    from tests.ci_grant_witness import closed_schedule
    require(len(rows) == 237)
    closed_schedule([tuple(row['request']['argv'][1:]) for row in rows], list(commands()), witness_schedule())
    for index, row in enumerate(rows):
        request = row['request']
        require(set(request) == {'argv', 'stdin'} and type(request['argv']) is list
            and request['argv'][0] == 'gh'
            and all(type(value) is str for value in request['argv'])
            and (request['stdin'] is None or type(request['stdin']) is str))
        data = b'' if request['stdin'] is None else request['stdin'].encode()
        try:
            expected = stub.reply(request['argv'][1:], data, WORLD)
        except stub.Refused:
            require(index == 236 and 'error' in row and row['error']['type'] == 'CommandFailed'
                and row['error']['code'] == 73)
        else:
            require(index < 236 and row.get('stdout') == expected and 'error' not in row,
                'finite GH stdin/response differs')


def engine_hash(value):
    """encoding/json's canonical map ordering and HTML escaping for actionHash."""
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    for old, new in (('&', r'\u0026'), ('<', r'\u003c'), ('>', r'\u003e'), ('\u2028', r'\u2028'), ('\u2029', r'\u2029')):
        raw = raw.replace(old, new)
    return sha(raw.encode())


SQL_LEDGER_COLUMNS = {
    'claims': ('id', 'task', 'fingerprint', 'state', 'agent', 'assignment', 'report', 'coverage'),
    'submissions': ('claim_id', 'round', 'agent', 'report'),
    'accepted_reports': ('reference', 'task', 'kind', 'fingerprint', 'agent', 'report'),
    'operations': ('id', 'kind', 'input', 'state', 'result'),
}
SQL_DECISION_COLUMNS = ('seq', 'claim', 'report', 'context', 'sources', 'value')


def sqlite_raw(value):
    """Original decoded-cell accounting, with exact SQLite types and no coercion."""
    import math
    kind = type(value)
    if kind is bytes:
        raw = value
    elif kind is str:
        try: raw = value.encode('utf-8', 'strict')
        except UnicodeError as error: raise ValueError('SQLite TEXT encoding differs') from error
    elif kind is int:
        require(-(1 << 63) <= value < (1 << 63), 'SQLite INTEGER range')
        raw = canonical(value)
    elif kind is float:
        require(math.isfinite(value), 'SQLite REAL must be finite')
        raw = canonical(value)
    elif value is None:
        raw = b'null'
    else:
        raise ValueError('unknown SQLite cell type')
    require(len(raw) <= BODY, 'SQLite cell1MiB bound')
    return raw


def json_body(value):
    """JSON meaning is parsed separately from its original SQLite storage type."""
    require(type(value) in (str, bytes), 'SQLite JSON body must be TEXT or BLOB')
    try:
        raw = value.encode('utf-8', 'strict') if type(value) is str else value
    except UnicodeError as error:
        raise ValueError('SQLite TEXT JSON encoding differs') from error
    require(len(raw) <= BODY, 'SQLite JSON body bound')
    return raw


def barrier_bytes(barrier):
    """Versioned canonical hash domain; original SQLite values never get coerced.

    Only this fixed barrier is encoded. Every original row/column/order survives;
    semantic validators keep consuming the unchanged raw dictionaries and BLOBs.
    """
    import base64
    from tests.address_phase_evidence_collector import ENGINE_COLUMNS
    require(type(barrier) is dict and set(barrier) ==
        {'repository', 'engine', 'ledger', 'decisions', 'artifacts', 'provider_sha256'},
        'fixed original barrier fields required')
    total = rows = 0
    def cell(value):
        nonlocal total
        kind = type(value)
        raw = sqlite_raw(value)
        if kind is bytes:
            result = {'type': 'blob', 'bytes': len(raw), 'sha256': sha(raw)}
        elif kind is str:
            result = {'type': 'text', 'value': value}
        elif kind is int:
            result = {'type': 'integer', 'value': value}
        elif kind is float:
            result = {'type': 'real', 'value': value}
        elif value is None:
            result = {'type': 'null'}
        # Original decoded bytes checked before base64 allocation; no new capacity.
        require(len(raw) <= BODY, 'SQLite cell1MiB bound')
        total += len(raw)
        require(total <= PHASE_BYTES, 'original decoded legacy4MiB bound')
        if kind is bytes: result['base64'] = base64.b64encode(raw).decode('ascii')
        return result
    def row(value, columns):
        nonlocal rows
        require(type(value) is dict and set(value) == set(columns), 'fixed SQLite barrier columns required')
        rows += 1; require(rows <= 1024, 'original SQLite cumulative1024 rows bound')
        return {name: cell(value[name]) for name in columns}
    def tables(value, schema):
        require(type(value) is dict and set(value) == set(schema), 'fixed SQLite barrier tables required')
        result = {}
        for name, columns in schema.items():
            require(type(value[name]) is list, 'SQLite ordered rows required')
            result[name] = [row(value, columns) for value in value[name]]
        return result
    encoded = {**barrier, 'engine': tables(barrier['engine'], ENGINE_COLUMNS),
        'ledger': tables(barrier['ledger'], SQL_LEDGER_COLUMNS),
        'decisions': row(barrier['decisions'], SQL_DECISION_COLUMNS)}
    return canonical({'version': 1, 'kind': 'address-phase-sqlite-barrier-v1', 'barrier': encoded})


def engine_records(rows, table):
    return [strict(json_body(row['record'])) for row in rows[table]]


def helper_claims(ledger, files, actions):
    """Original immutable assignment/claim/coverage domains at their own epoch."""
    from prfix import capture, decisions
    from prfix.initial_candidate import CONTRACT, version
    def artifact(reference):
        raw = files[reference]; raw = raw.encode() if isinstance(raw, str) else raw
        require(sha(raw) == Path(reference).stem)
        return strict(raw)
    claims = ledger['claims']; require(len(claims) == 3 and len({c['id'] for c in claims}) == 3)
    tasks = [artifact(claim['assignment'])['task'] for claim in claims]
    require([task['kind'] for task in tasks] == ['inspection', 'decisions', 'fix']
        and all(not json.loads(row['report']).get('findings') for row in ledger['submissions'])
        and not any(task['kind'] == 'verification' for task in tasks),
        'fixed three-role empty original finding domain differs')
    assignments = []
    for claim in claims:
        assignment = artifact(claim['assignment']); assignments.append(assignment)
        matches = [a for a in actions if a['input'].get('operation') == 'claim'
            and a['result']['output'].get('claim') == claim['id']]
        require(len(matches) == 1 and matches[0]['result']['output']['task_input'] == assignment)
        task = assignment['task']; snapshot = assignment['snapshot']; payload = assignment['payload']
        plan = artifact(matches[0]['input']['payload']['plan'])
        require(task in plan['tasks'] and assignment['claim'] == claim['id'] and task['id'] == claim['task']
            and claim['state'] == 'complete' and not task.get('alternatives_handoff')
            and not any(json.loads(r['report']).get('findings') for r in ledger['accepted_reports']))
        if decisions.role(task):
            require(not assignment['decisions']['answers'])
            fingerprint = decisions.binding(snapshot, task)
        else:
            fingerprint = capture.fingerprint(snapshot, task)
            if task['kind'] == 'fix':
                # Original app._fingerprint binds even empty candidates and
                # verification before its handed decisions reference.
                fingerprint = digest([fingerprint, [], []])
            if task['kind'] in decisions.DEPENDENT:
                require(assignment['decisions']['dependent_work'] == 'released')
                fingerprint = digest([fingerprint, {'decisions': assignment['decisions']['result']}])
            if version(task.get('assignment_contract', 'legacy')) == CONTRACT:
                fingerprint = digest([CONTRACT, fingerprint])
        require(payload == {}, 'closed default claim payload differs')
        if payload:
            fingerprint = digest([fingerprint, payload])
        require(claim['fingerprint'] == digest([fingerprint, assignment['invocation']])
            and claim['id'] == 'claim_' + digest([plan['logical_run'], task['id'], claim['fingerprint'], assignment['invocation']]))
        reports = [r for r in ledger['accepted_reports'] if r['reference'] == claim['report']]
        submissions = [r for r in ledger['submissions'] if r['claim_id'] == claim['id']]
        require(len(reports) == len(submissions) == 1)
        report, submission = reports[0], submissions[0]; wrapper = artifact(claim['report'])
        require(report['fingerprint'] == claim['coverage'] and report['task'] == task['id']
            and report['agent'] == submission['agent'] == wrapper['agent'] == claim['agent']
            and wrapper['claim'] == claim['id'] and wrapper['report'] == json.loads(report['report']) == json.loads(submission['report']))
        # Coverage uses the original capture at acceptance. This closed branch
        # has unchanged source and no answers; retain handed decision epoch.
        require(claim['coverage'] == fingerprint)
    require([a['task']['skill'] for a in assignments] == ['read-feedback', 'reconcile-decisions', 'address-feedback'])
    require(assignments[2]['decisions']['result'] == claims[1]['report'])
    return assignments


def associate_hook(hook, action, attempt, run_row, snapshot, expected):
    """One exact physical/authentication join; completion comes from retained rows."""
    wrapper = hook['request']; require(set(wrapper) == {'operation', 'request'})
    request = wrapper['request']; identity = hook['identity']; response = hook['response']
    require(set(request) in ({'protocol', 'phase', 'context', 'runtime_owner', 'input'},
        {'protocol', 'phase', 'context', 'runtime_owner', 'input', 'checkpoint'}))
    context = request['context']; original = identity['original_action']
    fields = ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation')
    require(set(context) == {*fields, 'operation_key', 'execution_fingerprint'}
        and all(context[k] == action['context'][k] and type(context[k]) is type(action['context'][k]) for k in context)
        and _HEX.fullmatch(context['operation_key']) and _HEX.fullmatch(context['execution_fingerprint']))
    require(set(identity) == {'version', 'phase', 'original_action', 'runtime_owner', 'root_run_id',
        'native_plan_identity', 'package', 'provenance'} and type(identity['version']) is int and identity['version'] == 1)
    require(identity['phase'] == request['phase'] and identity['runtime_owner'] == request['runtime_owner'] == expected['owner']
        and identity['root_run_id'] == expected['root'] and identity['native_plan_identity'] == expected['native_plan']
        and identity['package'] == expected['package'] and identity['provenance'] == expected['provenance'])
    workflow = run_row['workflow_ref']
    require(original == {'workflow': workflow, **{k: context[k] for k in fields}})
    require(request['protocol'] == response['protocol'] == 'action-v1' and response['phase'] == request['phase'])
    require(action['state'] == 'completed' and not action.get('error') and action['attempt'] == attempt
        and attempt['status'] == 'succeeded' and attempt['id'] == context['attempt_id']
        and all(attempt[a] == context[b] for a, b in (('run_id', 'run_id'), ('job_id', 'job_id'),
            ('step_id', 'step_id'), ('iteration', 'iteration'), ('number', 'attempt')))
        and attempt['result']['outputs'] == action['result']['output'])
    logical = snapshot.get('metadata', {}).get('iteration_logical_run_id') or run_row['id']
    require(context['operation_key'] == engine_hash([logical, context['job_id'], context['step_id'], context['iteration']]))
    require(type(request['input']) is dict, 'phase request input must be an object')
    operation = request['input'].get('operation') if wrapper['operation'] == 'invoke' else 'native_accept'
    require(operation in OPERATIONS and wrapper['operation'] == ('native_accept' if operation == 'native_accept' else 'invoke'))
    require((workflow, context['job_id'], context['step_id']) ==
        (('workflows/native.yml', 'accept', 'accepted') if operation == 'native_accept' else ('workflows/helper.yml', 'action', 'action')))
    require(request['input'] == action['input'] and engine_hash(action['input']) == action['input_fingerprint']
        and engine_hash(action['bindings']) == action['bindings_fingerprint'])
    name = 'container_' + engine_hash([workflow, context['job_id'], context['step_id']])
    require(action['contract'] == snapshot['application_actions'][name] and action['contract']['name'] == name
        and action['contract']['effect'] == 'external_mutation'
        and type(action['contract']['implementation']) is str and action['contract']['implementation']
        and action['contract']['input_schema']['type'] == 'object' and action['contract']['output_schema']['type'] == 'object')
    if request['phase'] == 'bindings':
        require(set(response) == {'protocol', 'phase', 'capabilities', 'read_only_phases', 'bindings'}
            and response['capabilities'] == ['bindings', 'execute', 'validate_checkpoint', 'reconcile']
            and response['read_only_phases'] == ['bindings', 'validate_checkpoint', 'reconcile']
            and response['bindings'] == action['bindings'])
    elif request['phase'] == 'validate_checkpoint':
        require(request['checkpoint'] == {'bindings': action['bindings'], 'result': action['result']}
            and response == {'protocol': 'action-v1', 'phase': 'validate_checkpoint', 'valid': True})
    else:
        require(request['phase'] == 'execute' and response ==
            {'protocol': 'action-v1', 'phase': 'execute', 'result': action['result']})
    return operation


def claim_associations(ledger, files, actions, attempts, workers, messages):
    """Complement the actual original terminal's report/worker/Record assertions."""
    def artifact(reference):
        raw = files[reference]; raw = raw.encode() if isinstance(raw, str) else raw
        require(re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', reference) and sha(raw) == Path(reference).stem)
        return strict(raw)
    claims = ledger['claims']; reports = ledger['accepted_reports']; submissions = ledger['submissions']
    require(len(claims) == len(reports) == len(submissions) == len(workers) == len(messages) == 3)
    native = [a for a in attempts if a.get('agent_task')]; require(len(native) == 3)
    accepted = [a for a in actions if a['input'].get('operation', 'native_accept') == 'native_accept']
    require(len(accepted) == 3)
    helper_claims(ledger, files, actions)
    assignments = []
    for claim in claims:
        assignment = artifact(claim['assignment']); assignments.append(assignment)
        require(claim['state'] == 'complete' and assignment['claim'] == claim['id']
            and assignment['task']['id'] == claim['task'] and type(assignment['invocation']) is int)
        report = [r for r in reports if r['reference'] == claim['report']]
        submit = [r for r in submissions if r['claim_id'] == claim['id']]
        require(len(report) == len(submit) == 1)
        report, submit = report[0], submit[0]; wrapper = artifact(claim['report'])
        require(report['fingerprint'] == claim['coverage'] and report['task'] == claim['task']
            and report['agent'] == submit['agent'] == wrapper['agent'] == claim['agent']
            and wrapper['claim'] == claim['id'] and wrapper['round'] == submit['round'] == 0
            and wrapper['report'] == json.loads(report['report']) == json.loads(submit['report']))
        linked = [a for a in native if a['agent_task']['input']['input']['claim'] == claim['id']]
        require(len(linked) == 1 and linked[0]['agent_task']['input']['input'] == assignment)
        worker = [w for w in workers if w['id'] == claim['agent']]
        message = [m for m in messages if m['worker_id'] == claim['agent']]
        require(len(worker) == len(message) == 1 and linked[0]['result']['outputs']['agent'] == worker[0]['id'])
        accepts = [a for a in accepted if a['result']['output']['claim'] == claim['id']]
        require(len(accepts) == 1 and accepts[0]['result']['output']['agent'] == claim['agent']
            and accepts[0]['result']['output']['report'] == claim['report'])
        claim_action = [a for a in actions if a['input'].get('operation') == 'claim'
            and a['result']['output'].get('claim') == claim['id']]
        require(len(claim_action) == 1 and claim_action[0]['result']['output']['task_input'] == assignment)
        plan = artifact(claim_action[0]['input']['payload']['plan'])
        require(claim['id'] == 'claim_' + digest([plan['logical_run'], claim['task'],
            claim['fingerprint'], assignment['invocation']]))
    require([a['task']['skill'] for a in assignments] == ['read-feedback', 'reconcile-decisions', 'address-feedback'])
    require(assignments[2]['decisions']['result'] == claims[1]['report'])


def family_tree(runs, snapshots, root):
    expected = Counter({'workflows/feedback-address.yml': 1, 'workflows/main.yml': 1,
        'workflows/cycle.yml': 1, 'workflows/stage.yml': 3, 'workflows/batch.yml': 3,
        'workflows/group.yml': 3, 'workflows/task.yml': 3, 'workflows/native.yml': 3,
        'workflows/helper.yml': 13, 'workflows/reconciliation.yml': 1})
    require(Counter(r['workflow_ref'] for r in runs.values()) == expected, 'full original32 run family differs')
    edges = {}; visited = {root}; pending = [root]
    while pending:
        parent = pending.pop(); run = runs[parent]; snap = snapshots[parent]
        for job_id, job in run['jobs'].items():
            children = []
            if job.get('child_run_id'):
                children.append((job['child_run_id'], None))
            for item in job.get('items', []):
                require(item['attempt'] == 1 and item['status'] == 'succeeded')
                children.append((item['child_id'], item['key']))
            for child, item_key in children:
                require(child in runs and child not in visited and child not in edges, 'foreign/duplicate family child')
                child_snap = snapshots[child]
                if item_key is None:
                    invocation = child_snap['reusable_invocation']
                    require(invocation['parent_run_id'] == parent and invocation['job_id'] == job_id
                        and type(invocation['iteration']) is int and invocation['iteration'] <= 1)
                    if snap.get('metadata', {}).get('iteration_logical_run_id'):
                        require(child_snap['metadata']['iteration_logical_run_id'] == engine_hash([
                            snap['metadata']['iteration_logical_run_id'], job_id, invocation['iteration']]))
                else:
                    require(child_snap['metadata']['iteration_logical_run_id'] == engine_hash([
                        snap.get('metadata', {}).get('iteration_logical_run_id') or parent, job_id, item_key]))
                edges[child] = parent; visited.add(child); pending.append(child)
    require(visited == set(runs), 'unreachable original family row')



def gh_evidence(hooks, gh, action_ids, frozen):
    """Exact global GH proof, called after authenticated physical hook joins."""
    from tests.ci_grant_witness import closed_schedule
    closed_schedule([tuple(row['request']['argv'][1:]) for row in gh], list(commands()), witness_schedule())
    finite_gh(gh)
    # Original observer emits each serialized GH pair inside one authenticated
    # action phase. The frozen proof owns spans by physical action ordinal and
    # phase; per-action order permits only the existing preparation commutation.
    require(len(action_ids) == 16 and len(set(action_ids)) == 16 and len(hooks) == 500)
    spans = {}
    for source in frozen['hooks']:
        spans.setdefault((source['action'], source['phase']), []).append(
            (source['GH_start'], source['GH_end']))
    for hook in hooks:
        request = hook['request']['request']
        key = (action_ids.index(request['context']['attempt_id']) + 1, request['phase'])
        require(key in spans and spans[key] and
            (hook['GH_start'], hook['GH_end']) == spans[key].pop(0),
            'GH span differs from authenticated source hook')
    require(all(not values for values in spans.values()), 'source GH hook span missing')
    replay_gh = frozen['gh']; cells = frozen['cells']
    expected = []
    for index, source in enumerate(replay_gh):
        request = strict(cells[source['request']].encode())
        expected.append((request, ('stdout', source['stdout'].encode()) if index < 236 else
                         ('error', 'CommandFailed', 73)))
    actual = []
    for index, row in enumerate(gh):
        require(row['ordinal'] == index + 1)
        if 'stdout' in row:
            require(set(row) == {'ordinal', 'request', 'stdout'})
            actual.append((row['request'], ('stdout', row['stdout'])))
        else:
            require(set(row) == {'ordinal', 'request', 'error'})
            actual.append((row['request'], ('error', row['error']['type'], row['error']['code'])))
    closed_schedule(actual, expected, witness_schedule())


def validate(hooks, gh, barrier, files, expected, frozen, *, stopped=False):
    """Validate actual captured rows; no SCRIPTED replay mode is accepted here."""
    engine = barrier['engine']; actions = engine_records(engine, 'action_attempts')
    attempts = engine_records(engine, 'attempts'); runs = engine_records(engine, 'runs')
    require(len(actions) == 16 and len(runs) == 32 and len(attempts) == 19
        and len(engine['invocations']) == 519 and len(engine['admission_requests']) == 1)
    require(engine['admission_requests'][0]['run_id'] == expected['root'])
    by_attempt = {a['id']: a for a in attempts}; require(len(by_attempt) == 19)
    by_run = {r['id']: r for r in runs}; require(len(by_run) == 32 and expected['root'] in by_run)
    snapshots = {row['id']: strict(json_body(row['snapshot']))
        for row in engine['runs']}
    for row in engine['runs']:
        run = by_run[row['id']]
        require(run['status'] == row['status'] == 'succeeded' and row['origin_id'] == expected['root']
            and snapshots[row['id']].get('metadata', {}).get('origin_run_id') == expected['root'])
    family_tree(by_run, snapshots, expected['root'])
    action_ids = [a['context']['attempt_id'] for a in actions]
    require(tuple(a['input'].get('operation', 'native_accept') for a in actions) == OPERATIONS)
    schedule(hooks, action_ids, frozen['schedule_blocks'])
    for hook in hooks:
        context = hook['request']['request']['context']; matches = [a for a in actions if a['context']['attempt_id'] == context['attempt_id']]
        require(len(matches) == 1); action = matches[0]
        operation = associate_hook(hook, action, by_attempt[context['attempt_id']], by_run[context['run_id']],
            snapshots[context['run_id']], expected)
        helper_operation(operation, hook['request']['request'], action['result'], barrier['ledger'], files)
    gh_evidence(hooks, gh, action_ids, frozen)
    workers = engine_records(engine, 'workers'); messages = engine_records(engine, 'messages')
    claim_associations(barrier['ledger'], files, actions, attempts, workers, messages)
    if stopped:
        require(all(r['cleanup_state'] == 'cleaned' for r in engine_records(engine, 'invocations')),
            'stopped invocation cleanup incomplete')
    # Return immutable bytes, avoiding mutable cached PASS state.
    return canonical({'version': 1, 'root': expected['root'], 'native_plan': expected['native_plan'],
        'package': expected['package'], 'hooks': 500, 'GH': 237, 'helpers': 16, 'native': 3,
        'barrier_sha256': sha(barrier_bytes(barrier)), 'source_word': WORD})
