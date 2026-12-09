"""Private, read-only installed-helper component inspection (stdlib only).

This module does not establish task success, freshness, reuse eligibility or any
execution authority. Only the private engine action envelope supplies transport.
No application route calls this port yet. Do not put its capability in payloads.
"""
from dataclasses import dataclass
import hashlib
import http.client
import io
import json
import math
import os
from pathlib import Path
import re
import socket
import stat
import time

MAX_BYTES = 1 << 20
MAX_DEPTH = 64
_COORDINATE = 'workflows/native.yml/jobs/initial/steps/1'
_STRUCT_DOMAIN = b'native-plan-structural-v2\0'
_QUERY_DOMAIN = b'helper-component-controls-v1\0'
_HEX = re.compile(r'[0-9a-f]{64}\Z')
_RUN = re.compile(r'[0-9a-f]{32}\Z')
_JSON_ESCAPES = re.compile(r'[\x00-\x1f"\\<>&\u2028\u2029]')
_CREDENTIAL = re.compile(r'(sk-(?:ant-)?[a-z0-9_-]{16,}|gh[pousr]_[a-z0-9]{16,}|'
                         r'github_pat_[a-z0-9_]{16,}|-----BEGIN (?:RSA |EC |OPENSSH )?'
                         r'PRIVATE KEY-----|bearer[ \t]+[a-z0-9._~-]{12,})', re.I | re.A)
_VALIDATED = object()
_INPUT_DECLARATIONS = {
    'plan': {'type': 'string', 'required': True}, 'claim': {'type': 'string', 'required': True},
    'mode': {'type': 'string', 'default': 'initial'}, 'definition': {'type': 'string', 'default': ''},
    'agent': {'type': 'string', 'default': ''}, 'prompt': {'type': 'string', 'default': ''},
    'task_input': {'type': 'object', 'default': {}}, 'round': {'type': 'number', 'default': 0},
    'publication': {'type': 'string', 'default': ''}, 'turns': {'type': 'number', 'default': 8},
}


def _credential_material(value):
    if type(value) is str:
        return bool(_CREDENTIAL.search(value))
    if type(value) is dict:
        return any(_credential_material(key) or _credential_material(item) for key, item in value.items())
    if type(value) is list:
        return any(_credential_material(item) for item in value)
    return False


class RuntimeUnavailable(ValueError):
    """Unsupported/unavailable evidence: never permission to reuse or dispatch."""


def _require(condition):
    if not condition:
        raise RuntimeUnavailable('runtime component evidence unavailable')


def _keys(value, required, optional=()):
    _require(type(value) is dict and set(required) <= value.keys()
             and value.keys() <= set(required) | set(optional))


def _text(value, limit=4096):
    _require(type(value) is str and 0 < len(value.encode('utf-8')) <= limit
             and not any(c in value for c in '\0\r\n'))


def _integer(value, minimum=0):
    _require(type(value) is int and minimum <= value <= (1 << 63) - 1)


def _sha(value):
    _require(type(value) is str and _HEX.fullmatch(value))


def _caller_deadline_end(envelope, *, required=False):
    """Validate only the engine-authored carrier; no task-state capability needed."""
    _require(type(envelope) is dict)
    if 'caller_deadline' not in envelope:
        _require(not required)
        return None
    _require(envelope.get('protocol') == 'action-v1' and envelope.get('phase') in
             ('bindings', 'execute', 'validate_checkpoint', 'reconcile'))
    context, owner, caller = envelope.get('context'), envelope.get('runtime_owner'), envelope['caller_deadline']
    _keys(context, ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation', 'operation_key'),
          ('execution_fingerprint', 'credential_refs'))
    _require(type(context['run_id']) is str and _RUN.fullmatch(context['run_id']))
    for key in ('job_id', 'step_id', 'attempt_id', 'operation_key'):
        _text(context[key])
    for key in ('iteration', 'attempt', 'generation'):
        _integer(context[key])
    if 'execution_fingerprint' in context: _sha(context['execution_fingerprint'])
    if 'credential_refs' in context: _text(context['credential_refs'])
    _keys(owner, ('run_id', 'generation'))
    _require(type(owner['run_id']) is str and _RUN.fullmatch(owner['run_id']))
    _integer(owner['generation'], 1)
    _keys(caller, ('version', 'clock', 'end_ns', 'scope'))
    _require(type(caller['version']) is int and caller['version'] == 1 and
             caller['clock'] == 'linux-clock-monotonic-v1')
    _integer(caller['end_ns'], 1)
    _keys(caller['scope'], ('phase', 'context', 'runtime_owner'))
    expected = {'phase': envelope['phase'], 'context': {key: item for key, item in context.items()
                if key not in ('execution_fingerprint', 'credential_refs')}, 'runtime_owner': owner}
    _require(go_json(caller['scope']) == go_json(expected) and caller['end_ns'] > time.monotonic_ns())
    return caller['end_ns']


def _read_deadline(end_ns, timeout, *, required=False):
    _require(type(timeout) in (int, float) and 0 < timeout <= 5)
    deadline = time.monotonic() + timeout
    # A fixed supervised capsule worker carries one already-sampled end.
    # Its nested readers must never create a later two-second window.
    from . import capture
    active_end = capture._READ_END.get()
    if active_end is not None:
        deadline = min(deadline, active_end)
    if end_ns is None:
        _require(not required)
    else:
        _require(end_ns > time.monotonic_ns())
        # Conversion can round up; the preceding float never adds original time.
        deadline = min(deadline, math.nextafter(end_ns / 1_000_000_000, -math.inf))
    return deadline


def caller_deadline(envelope, timeout=2.0, *, required=True):
    """One bounded original read end for helpers without a component capability.

    Input/payload durations or deadline-like fields never supply this carrier.
    Historical callers can explicitly retain absence behavior with required=False.
    """
    try:
        return _read_deadline(_caller_deadline_end(envelope, required=required), timeout, required=required)
    except (KeyError, TypeError, UnicodeError):
        raise RuntimeUnavailable('invalid original caller deadline') from None


class _Number(str):
    """A decoded JSON number token, never an application string."""


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        _require(key not in value)
        value[key] = item
    return value


def strict_json(raw):
    _require(type(raw) is bytes and len(raw) <= MAX_BYTES)
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs,
                           parse_float=_Number,
                           parse_int=lambda token: _Number(token) if token == '-0' else int(token),
                           parse_constant=lambda _: _require(False))
        _go_json(value, validate_only=True)
        return value
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise RuntimeUnavailable('invalid bounded runtime JSON') from None


def go_json(value):
    """Go encoding/json map encoding, retaining frozen JSON number lexemes.

    Typed Go structs must use their declaration order separately. This encoder
    never normalizes Unicode, float tokens, definition bytes or schema arrays.
    """
    return _go_json(value, validate_only=False)


def _go_json(value, *, validate_only):
    """Share exact scalar encoding and bounds; validation retains only lengths."""
    budget = [MAX_BYTES]
    # Pure escaping only; all per-occurrence validation and budgets stay fresh.
    escaped_strings = {}
    string_encoder = json.JSONEncoder(ensure_ascii=False).encode

    def encode(item, depth):
        _require(depth <= MAX_DEPTH)
        budget[0] -= 1
        _require(budget[0] >= 0)
        if type(item) is _Number:
            _require(re.fullmatch(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?', item))
            result = str(item)
        elif item is None:
            result = 'null'
        elif type(item) is bool:
            result = 'true' if item else 'false'
        elif type(item) in (int, float):
            _require(type(item) is int or math.isfinite(item))
            result = str(item) if validate_only and type(item) is int else json.dumps(item, allow_nan=False)
        elif type(item) is str:
            raw_size = len(item.encode('utf-8'))  # Also rejects lone surrogates.
            if validate_only:
                result = raw_size + 2  # Quotes plus exact Go JSON escape growth.
                for char in _JSON_ESCAPES.findall(item):
                    result += 1 if char in '"\\\b\f\n\r\t' else 3 if char in '\u2028\u2029' else 5
            else:
                result = escaped_strings.get(item)
                if result is None:
                    result = string_encoder(item).replace('<', '\\u003c').replace(
                        '>', '\\u003e').replace('&', '\\u0026').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
                    if len(escaped_strings) < 1024 and len(item) <= 256:
                        escaped_strings[item] = result
        elif type(item) is list:
            if validate_only:
                result = 2 + max(0, len(item) - 1) + sum(encode(child, depth + 1) for child in item)
            else:
                result = '[' + ','.join(encode(child, depth + 1) for child in item) + ']'
        elif type(item) is dict:
            _require(all(type(key) is str for key in item))
            if validate_only:
                result = 2 + max(0, len(item) - 1) + len(item) + sum(
                    encode(key, depth + 1) + encode(child, depth + 1) for key, child in item.items())
            else:
                result = '{' + ','.join(encode(key, depth + 1) + ':' + encode(item[key], depth + 1)
                                        for key in sorted(item)) + '}'
        else:
            raise RuntimeUnavailable('unsupported runtime JSON type')
        # Count every node and scalar byte exactly as the canonical encoder.
        # Container punctuation counts toward encoded size, not scalar budget.
        if type(item) not in (dict, list):
            size = result if validate_only and type(item) is str else len(result.encode('utf-8'))
            budget[0] -= size
            if validate_only:
                result = size
        size = result if validate_only else len(result.encode('utf-8'))
        _require(budget[0] >= 0 and size <= MAX_BYTES)
        return result

    try:
        result = encode(value, 0)
        return result if validate_only else result.encode('utf-8')
    except (ValueError, UnicodeError, RecursionError, OverflowError):
        raise RuntimeUnavailable('invalid bounded runtime JSON') from None


def _digest(domain, raw):
    return hashlib.sha256(domain + raw).hexdigest()


def definition_digest(raw):
    _require(type(raw) is bytes and len(raw) <= MAX_BYTES)
    try:
        text = raw.decode('utf-8')
    except UnicodeError:
        raise RuntimeUnavailable('invalid definition UTF-8') from None
    # AW AgentDefinition.Bytes is the original YAML string, not a byte slice.
    return _digest(_STRUCT_DOMAIN, go_json(text))


def output_digest(contract):
    _keys(contract, ('format', 'schema'))
    _require(contract['format'] == 'json' and type(contract['schema']) is dict and contract['schema'])
    # AgentOutputContract declaration order; repair_attempts=0 is omitempty.
    raw = b'{"format":"json","schema":' + go_json(contract['schema']) + b'}'
    return _digest(_STRUCT_DOMAIN, raw)


def _read_file(root, relative):
    """Open each absolute directory and leaf with O_NOFOLLOW, without resolve()."""
    root = Path(root)
    _require(root.is_absolute() and '..' not in root.parts)
    parts = (*root.parts[1:], *Path(relative).parts)
    _require(parts and all(part not in ('', '.', '..', '/') for part in parts))
    descriptor = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
        try:
            info = os.fstat(leaf)
            _require(stat.S_ISREG(info.st_mode) and info.st_size <= MAX_BYTES)
            with os.fdopen(leaf, 'rb', closefd=False) as stream:
                raw = stream.read(MAX_BYTES + 1)
            _require(len(raw) <= MAX_BYTES)
            return raw
        finally:
            os.close(leaf)
    finally:
        os.close(descriptor)


def _contract(root, definition, bindings):
    contract = strict_json(_read_file(root, 'helpers/prfix/native_contract.json'))
    _keys(contract, ('version', 'coordinate', 'native_sha256', 'inputs', 'definitions', 'output_contract'))
    _require(type(contract['version']) is int and contract['version'] == 1 and contract['coordinate'] == _COORDINATE)
    _sha(contract['native_sha256'])
    _require(go_json(contract['inputs']) == go_json(_INPUT_DECLARATIONS))
    _require(hashlib.sha256(_read_file(root, 'native.yml')).hexdigest() == contract['native_sha256'])
    _keys(contract['definitions'], ('leaf', 'reviewer', 'verifier', 'fixer', 'audience'))
    _require(definition in ('leaf', 'reviewer'))
    for name, entry in contract['definitions'].items():
        _keys(entry, ('path', 'sha256'))
        _sha(entry['sha256'])
        _require(entry['path'] == 'agents/' + name + '.yaml')
    selected = contract['definitions'][definition]
    raw = _read_file(root, selected['path'])
    digest = hashlib.sha256(raw).hexdigest()
    _require(type(bindings) is DefinitionBindings)
    for value in (selected['sha256'], bindings.task, bindings.plan, bindings.snapshot):
        _sha(value)
        _require(value == digest)
    output_digest(contract['output_contract'])
    return contract, raw


@dataclass(frozen=True)
class DefinitionBindings:
    """Raw hashes from the already checked task, plan and snapshot, respectively."""
    task: str
    plan: str
    snapshot: str


@dataclass(frozen=True, init=False)
class VerifiedInitialRuntime:
    """Immutable read evidence only; deliberately has no reuse/authority flag."""
    inputs_json: bytes
    evidence_json: bytes

    def __init__(self, inputs_json, evidence_json, *, _seal=None):
        _require(_seal is _VALIDATED)
        object.__setattr__(self, 'inputs_json', inputs_json)
        object.__setattr__(self, 'evidence_json', evidence_json)


class _DeadlineReader(io.RawIOBase):
    def __init__(self, sock, deadline):
        self.sock, self.deadline, self.remaining_bytes = sock, deadline, MAX_BYTES + 16384

    def readable(self):
        return True

    def readinto(self, buffer):
        remaining = self.deadline - time.monotonic()
        _require(remaining > 0 and self.remaining_bytes > 0)
        self.sock.settimeout(remaining)
        count = self.sock.recv_into(buffer, min(len(buffer), self.remaining_bytes))
        self.remaining_bytes -= count
        return count


class _ResponseSocket:
    def __init__(self, sock, deadline):
        self.sock, self.deadline = sock, deadline

    def makefile(self, mode):
        return io.BufferedReader(_DeadlineReader(self.sock, self.deadline))


def _rpc(descriptor, request, deadline):
    body = go_json(request)
    remaining = deadline - time.monotonic()
    _require(remaining > 0)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(remaining)  # Must precede connect, including on stalled endpoints.
        sock.connect(descriptor['socket'])
        remaining = deadline - time.monotonic()
        _require(remaining > 0)
        sock.settimeout(remaining)
        headers = ('POST /v1 HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer ' + descriptor['token']
                   + '\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: '
                   + str(len(body)) + '\r\n\r\n').encode('ascii')
        sock.sendall(headers + body)
        with http.client.HTTPResponse(_ResponseSocket(sock, deadline)) as response:
            response.begin()
            _require(response.status == 200 and response.getheader('Content-Type') == 'application/json')
            raw = response.read(MAX_BYTES + 1)
            _require(time.monotonic() < deadline)
            return strict_json(raw)


def _current(value, context, owner, phase):
    _keys(value, ('version', 'phase', 'original_action', 'runtime_owner', 'root_run_id',
                  'native_plan_identity', 'package', 'provenance'))
    _require(type(value['version']) is int and value['version'] == 1 and value['phase'] == phase)
    original = value['original_action']
    fields = ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation')
    _keys(original, ('workflow', *fields))
    _require(original['workflow'] == 'workflows/helper.yml')
    _require(all(type(original[key]) is type(context[key]) and original[key] == context[key] for key in fields))
    _keys(value['runtime_owner'], ('run_id', 'generation'))
    _require(value['runtime_owner'] == owner and type(value['runtime_owner']['generation']) is int)
    _require(type(value['root_run_id']) is str and _RUN.fullmatch(value['root_run_id']))
    _sha(value['native_plan_identity'])
    package, provenance = value['package'], value['provenance']
    _keys(package, ('name', 'version', 'engine_version', 'skill', 'workflow', 'digest', 'host_digest'))
    for key in ('name', 'version', 'engine_version', 'skill', 'workflow'):
        _text(package[key])
    _require(package['name'] == 'cf-workflows' and _local_ref(package['workflow']))
    _sha(package['digest'])
    _sha(package['host_digest'])
    _keys(provenance, ('version', 'request_id', 'request_digest', 'workspace_digest', 'source_digest',
                       'host_digest', 'skill'), ('native_role', 'purpose', 'correlation_key', 'admission_id',
                                               'result_workflow', 'result_job', 'result_step'))
    _require(type(provenance['version']) is int and provenance['version'] == 1)
    _text(provenance['request_id'], 128)
    _require(provenance['skill'] == package['skill'] and provenance['host_digest'] == package['host_digest'])
    for key in ('request_digest', 'workspace_digest', 'source_digest', 'host_digest'):
        _sha(provenance[key])
    role = provenance.get('native_role', '')
    _require(type(role) is str and (not role or len(role) <= 128 and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', role)))
    correlation = provenance.get('correlation_key', '')
    if correlation:
        _text(correlation, 128)
        _require(correlation.strip() and provenance.get('purpose') in ('validation', 'configuration', 'clarification'))
        admission = 'dispatch-session-' + hashlib.sha256(go_json([provenance['request_id'], correlation])).hexdigest()
        _require(provenance.get('admission_id') == admission and _local_ref(provenance.get('result_workflow')))
        _text(provenance.get('result_job'))
        _text(provenance.get('result_step'))
    else:
        _require(type(correlation) is str and provenance.get('purpose', '') in ('', 'workflow'))
        _require(provenance.get('purpose') == 'workflow' or not role)
        _require(all(provenance.get(key, '') == '' for key in ('admission_id', 'result_workflow', 'result_job', 'result_step')))


def _local_ref(value):
    return type(value) is str and bool(value) and not value.startswith('/') and all(
        part not in ('', '.', '..') for part in value.split('/')) and not any(c in value for c in '\\:\0\r\n')


def _controls(controls, raw_definition, contract, inputs, provenance):
    _keys(controls, ('status',), ('reason', 'definition_sha256', 'definition_digest', 'output_digest',
                                'selected_role', 'selected_runtime', 'effective_controls', 'scoped'))
    _common_controls(controls, raw_definition, contract, inputs, provenance)
    scoped = controls['scoped']
    _require(scoped['skill_status'] == 'none' and scoped.get('skill_identity', '') == '')


def _common_controls(controls, raw_definition, contract, inputs, provenance):
    """Shared value checks after each typed consumer closes its own schema."""
    _require(controls['status'] == 'controls_admitted' and controls.get('reason', '') == '')
    _require(controls.get('definition_sha256') == hashlib.sha256(raw_definition).hexdigest()
             and controls.get('definition_digest') == definition_digest(raw_definition)
             and controls.get('output_digest') == output_digest(contract['output_contract']))
    _text(controls.get('selected_role'), 128)
    _require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', controls['selected_role']))
    _text(controls.get('selected_runtime'))
    _require(not provenance.get('native_role') or controls['selected_role'] == provenance['native_role'])
    effective = controls.get('effective_controls')
    _keys(effective, ('model', 'effort', 'native_tools', 'broker_grants', 'turns', 'turn_ceiling', 'formatting_tool'))
    _text(effective['model'])
    _require(type(effective['effort']) is str and len(effective['effort']) <= 128)
    _integer(effective['turns'], 1)
    _integer(effective['turn_ceiling'], 1)
    _require(inputs['turns'] == effective['turns'] <= effective['turn_ceiling']
             and type(effective['formatting_tool']) is bool and effective['formatting_tool'])
    _require(type(effective['native_tools']) is list and type(effective['broker_grants']) is list)
    for tool in effective['native_tools']:
        _text(tool)
    _require(len(set(effective['native_tools'])) == len(effective['native_tools']))
    for grant in effective['broker_grants']:
        _keys(grant, ('server', 'tool'))
        _text(grant['server'])
        _text(grant['tool'])
    scoped = controls.get('scoped')
    _keys(scoped, ('version', 'status', 'skill_status'), ('reason', 'identity', 'runtime_identity', 'workspace_identity', 'skill_identity'))
    _require(type(scoped['version']) is int and scoped['version'] == 1 and scoped['status'] == 'admitted'
             and scoped.get('reason', '') == '')
    for key in ('identity', 'runtime_identity', 'workspace_identity'):
        _sha(scoped.get(key))


class RuntimeComponentPort:
    """Private transport from one original engine action-v1 envelope only."""
    def __init__(self, descriptor, context, owner, phase, *, _caller_end_ns=None, _operation=None, _seal=None):
        _require(_seal is _VALIDATED)
        self._descriptor, self._context, self._owner, self._phase = descriptor, context, owner, phase
        self._caller_end_ns = _caller_end_ns
        self._operation = _operation

    @classmethod
    def from_engine_envelope(cls, envelope):
        try:
            _keys(envelope, ('protocol', 'phase', 'context', 'runtime_owner', 'input', 'task_state'), ('checkpoint', 'caller_deadline'))
            _require(envelope['protocol'] == 'action-v1')
            context, owner, descriptor = envelope['context'], envelope['runtime_owner'], envelope['task_state']
            _keys(envelope['input'], ('operation', 'payload'))
            _require((envelope['phase'] == 'execute' and envelope['input']['operation'] in
                      ('prepare', 'claim', 'task_status', 'coverage', 'completion')
                      or envelope['phase'] == 'validate_checkpoint' and envelope['input']['operation'] == 'completion')
                     and type(envelope['input']['payload']) is dict)
            _keys(context, ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation', 'operation_key'),
                  ('execution_fingerprint', 'credential_refs'))
            _require(type(context['run_id']) is str and _RUN.fullmatch(context['run_id']))
            for key in ('job_id', 'step_id', 'attempt_id', 'operation_key'):
                _text(context[key])
            _require(context['job_id'] == 'action' and context['step_id'] == 'action')
            for key in ('iteration', 'attempt', 'generation'):
                _integer(context[key])
            if 'execution_fingerprint' in context:
                _sha(context['execution_fingerprint'])
            if 'credential_refs' in context:
                _text(context['credential_refs'])
            _keys(owner, ('run_id', 'generation'))
            _require(type(owner['run_id']) is str and _RUN.fullmatch(owner['run_id']))
            _integer(owner['generation'], 1)
            _keys(descriptor, ('socket', 'token'), ('group',))
            _require(descriptor['socket'] == '/engine-task-state/rpc.sock')
            _require(type(descriptor['token']) is str and re.fullmatch(r'[0-9a-f]{64}', descriptor['token']))
            if 'group' in descriptor:
                _text(descriptor['group'])
            caller_end = _caller_deadline_end(envelope)
            # Retain only the original private absolute end, never input or a duration.
            return cls(dict(descriptor), dict(context), dict(owner), envelope['phase'],
                       _caller_end_ns=caller_end, _operation=envelope['input']['operation'], _seal=_VALIDATED)
        except (KeyError, TypeError, UnicodeError):
            raise RuntimeUnavailable('invalid private runtime envelope') from None

    def _inspection_deadline(self, timeout=2.0, *, require_caller=False):
        return _read_deadline(self._caller_end_ns, timeout, required=require_caller)

    def inspect_initial(self, native_inputs, bindings, *, _actions_root=Path('/actions'), _timeout=2.0):
        """Read evidence for a complete frozen call; no default/semantic elision.

        Underscored root/deadline parameters are local fixture seams, never read
        from request input, plan settings, environment or native payload.
        """
        try:
            deadline = self._inspection_deadline(_timeout)
            inputs_raw = go_json(native_inputs)
            inputs = strict_json(inputs_raw)
            _keys(inputs, ('plan', 'claim', 'mode', 'definition', 'agent', 'prompt', 'task_input', 'round', 'publication', 'turns'))
            _require(inputs['mode'] == 'initial' and inputs['agent'] == '' and inputs['publication'] == '')
            for key in ('plan', 'claim', 'prompt', 'definition'):
                _require(type(inputs[key]) is str and bool(inputs[key]))
            _require(type(inputs['task_input']) is dict and type(inputs['round']) is int and inputs['round'] == 0)
            _integer(inputs['turns'], 1)
            _require(not _credential_material(inputs))
            contract, definition = _contract(_actions_root, inputs['definition'], bindings)
            before = _rpc(self._descriptor, {'operation': 'get_current_run'}, deadline)
            _current(before, self._context, self._owner, self._phase)
            evidence = _rpc(self._descriptor, {'operation': 'inspect_component_controls_v1', 'component': {
                'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1,
                'inputs_classification': 'nonsecret', 'inputs': inputs}}, deadline)
            _keys(evidence, ('version', 'kind', 'execution_authority', 'task_payload', 'current_run', 'coordinate',
                             'component_file_sha256', 'inputs_digest', 'controls'))
            _require(type(evidence['version']) is int and evidence['version'] == 1
                     and evidence['kind'] == 'helper-component-controls-v1' and evidence['execution_authority'] == 'none'
                     and evidence['task_payload'] == 'not_validated' and evidence['coordinate'] == _COORDINATE
                     and go_json(evidence['current_run']) == go_json(before)
                     and evidence['component_file_sha256'] == contract['native_sha256']
                     and evidence['inputs_digest'] == _digest(_QUERY_DOMAIN, inputs_raw))
            _controls(evidence['controls'], definition, contract, inputs, before['provenance'])
            after = _rpc(self._descriptor, {'operation': 'get_current_run'}, deadline)
            _current(after, self._context, self._owner, self._phase)
            _require(go_json(after) == go_json(before) and time.monotonic() < deadline)
            return VerifiedInitialRuntime(inputs_raw, go_json(evidence), _seal=_VALIDATED)
        except (OSError, ValueError, TypeError, KeyError, http.client.HTTPException):
            # Neither capability strings nor untrusted peer errors escape here.
            raise RuntimeUnavailable('runtime component evidence unavailable') from None
