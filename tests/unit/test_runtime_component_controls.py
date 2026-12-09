"""Pure installed client tests, fake authenticated socket, actual-source Go goldens.

No engine controller, container, provider, reuse or application route is run.
The local socket peer deliberately invents controls; it is not runtime evidence.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import socketserver
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / 'cf_workflows/workflows/dk-pr-fix/workflows'
sys.dont_write_bytecode = True
sys.path.insert(0, str(WORKFLOWS / 'helpers'))
sys.path.insert(0, str(ROOT / 'scripts'))
from prfix import runtime_controls as rc
import check_runtime_component_contract as generator

GOLDENS = json.loads((ROOT / 'tests/fixtures/runtime_component_go_goldens.json').read_text())


def envelope():
    return {'protocol': 'action-v1', 'phase': 'execute',
            'context': {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action', 'iteration': 0,
                        'attempt_id': 'fixture-attempt', 'attempt': 1, 'generation': 1,
                        'operation_key': 'fixture-operation', 'execution_fingerprint': 'f' * 64},
            # Legitimate recovery owner need not equal original run/generation.
            'runtime_owner': {'run_id': 'b' * 32, 'generation': 3},
            'task_state': {'socket': '/engine-task-state/rpc.sock', 'token': 'c' * 64},
            'input': {'operation': 'claim', 'payload': {}}}


def current():
    original = {key: value for key, value in envelope()['context'].items()
                if key not in ('execution_fingerprint', 'operation_key')}
    return {'version': 1, 'phase': 'execute', 'original_action': {'workflow': 'workflows/helper.yml', **original},
            'runtime_owner': envelope()['runtime_owner'], 'root_run_id': 'd' * 32, 'native_plan_identity': 'e' * 64,
            'package': {'name': 'cf-workflows', 'version': '1.0', 'engine_version': '0.2.15', 'skill': 'dk-pr-fix',
                        'workflow': 'workflows/main.yml', 'digest': '1' * 64, 'host_digest': '2' * 64},
            'provenance': {'version': 1, 'purpose': 'workflow', 'request_id': 'fixture-request',
                           'request_digest': '3' * 64, 'workspace_digest': '4' * 64,
                           'source_digest': '5' * 64, 'host_digest': '2' * 64, 'skill': 'dk-pr-fix'}}


def native_inputs():
    return {'plan': 'sha256:fixture-plan', 'claim': 'fixture-claim', 'mode': 'initial', 'definition': 'leaf',
            'agent': '', 'prompt': 'Inspect <source> & café 😀', 'task_input': {'task': {'writes': False},
                'numbers': rc.strict_json(b'[9007199254740993,-0.0,1.0,1e-07,1e+20]')},
            'round': 0, 'publication': '', 'turns': 8}


def evidence(inputs):
    contract = json.loads((WORKFLOWS / generator.RESOURCE).read_text())
    definition = (WORKFLOWS / ('agents/' + inputs['definition'] + '.yaml')).read_bytes()
    return {'version': 1, 'kind': 'helper-component-controls-v1', 'execution_authority': 'none',
            'task_payload': 'not_validated', 'current_run': current(), 'coordinate': rc._COORDINATE,
            'component_file_sha256': contract['native_sha256'],
            'inputs_digest': rc._digest(rc._QUERY_DOMAIN, rc.go_json(inputs)),
            'controls': {'status': 'controls_admitted', 'definition_sha256': hashlib.sha256(definition).hexdigest(),
                         'definition_digest': GOLDENS['definitions'][inputs['definition']]['digest'],
                         'output_digest': GOLDENS['output_digest'], 'selected_role': 'reader',
                         'selected_runtime': 'fixture-runtime@1', 'effective_controls': {
                             'model': 'fixture-model', 'effort': '', 'native_tools': ['read'],
                             'broker_grants': [{'server': 'fixture', 'tool': 'inspect'}],
                             'turns': 8, 'turn_ceiling': 16, 'formatting_tool': True},
                         'scoped': {'version': 1, 'status': 'admitted', 'skill_status': 'none',
                                    'identity': '6' * 64, 'runtime_identity': '7' * 64, 'workspace_identity': '8' * 64}}}


class Peer:
    """Locally bounded fake server; explicit shutdown and joined cleanup."""
    def __init__(self, root, transform=None, stall=False, status=200, raw=None, chunked=False, trickle=False):
        self.calls, self.errors = [], []
        self.path = str(root / 'rpc.sock')
        self.transform, self.stall, self.status, self.raw, self.chunked = transform, stall, status, raw, chunked
        self.trickle = trickle
        peer = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(.5)
                stream = None
                try:
                    stream = self.request.makefile('rb')
                    first = stream.readline(4096)
                    headers = {}
                    while True:
                        line = stream.readline(4096)
                        if line == b'\r\n':
                            break
                        if not line:
                            raise AssertionError('incomplete request')
                        key, value = line.decode('ascii').split(':', 1)
                        headers[key.lower()] = value.strip()
                    body = stream.read(int(headers['content-length']))
                    value = rc.strict_json(body)
                    peer.calls.append((first, headers, value, body))
                    if peer.trickle:
                        for byte in b'HTTP/1.1 200 Fixture\r\nContent-Type: application/json\r\n':
                            if peer.stop.wait(.02):
                                return
                            self.request.sendall(bytes([byte]))
                        return
                    if peer.stall:
                        peer.stop.wait(.4)
                        return
                    result = current() if value['operation'] == 'get_current_run' else evidence(value['component']['inputs'])
                    if peer.transform:
                        peer.transform(result, len(peer.calls))
                    raw = peer.raw if peer.raw is not None else rc.go_json(result)
                    header = ('HTTP/1.1 ' + str(peer.status) + ' Fixture\r\nContent-Type: application/json\r\n')
                    if peer.chunked:
                        self.request.sendall((header + 'Transfer-Encoding: chunked\r\n\r\n').encode()
                                             + hex(len(raw))[2:].encode() + b'\r\n' + raw + b'\r\n0\r\n\r\n')
                    else:
                        self.request.sendall((header + 'Content-Length: ' + str(len(raw)) + '\r\n\r\n').encode() + raw)
                    stream.close()
                except (BrokenPipeError, ConnectionResetError):
                    pass  # The client deliberately rejects bounded malformed responses.
                except BaseException as error:
                    peer.errors.append(error)
                finally:
                    if stream is not None:
                        stream.close()

        self.closed = False
        self.stop = threading.Event()
        self.server = socketserver.UnixStreamServer(self.path, Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01})
        self.thread.start()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(1)
        if self.thread.is_alive() or self.errors:
            raise AssertionError(('fake peer cleanup/failure', self.errors))


class RuntimeJSONTests(unittest.TestCase):
    def test_validation_matches_canonical_encoder_at_graph_and_byte_bounds(self):
        values = [None, True, 123, rc._Number('-0'), rc._Number('1e+20'), '',
                  '\"\\\b\f\n\r\t\x00<>&\u2028\u2029é😀', [], {},
                  [[], [], []], {'z': [1, False, None], 'a': {'é': '<&'}}]
        values += [[value] for value in values[:]]
        values += [chr(code) for code in range(128)]
        for limit in (8, 16, 32, 64, 128, 256):
            for value in values:
                with self.subTest(limit=limit, value=value), patch.object(rc, 'MAX_BYTES', limit):
                    try:
                        encoded = rc.go_json(value)
                    except rc.RuntimeUnavailable:
                        with self.assertRaises(rc.RuntimeUnavailable):
                            rc._go_json(value, validate_only=True)
                    else:
                        self.assertEqual(rc._go_json(value, validate_only=True), len(encoded))
        for depth in (rc.MAX_DEPTH, rc.MAX_DEPTH + 1):
            value = 0
            for _ in range(depth):
                value = [value]
            if depth == rc.MAX_DEPTH:
                self.assertEqual(rc._go_json(value, validate_only=True), len(rc.go_json(value)))
            else:
                with self.assertRaises(rc.RuntimeUnavailable):
                    rc._go_json(value, validate_only=True)

    def test_strict_json_does_not_assemble_canonical_containers(self):
        raw = '{"z":[1,-0,1.0,1e+20],"a":{"unicode":"<é>"}}'.encode()
        with patch.object(rc, 'go_json', side_effect=AssertionError('discarded serialization')):
            value = rc.strict_json(raw)
        self.assertEqual(rc.go_json(value), '{"a":{"unicode":"\\u003cé\\u003e"},"z":[1,-0,1.0,1e+20]}'.encode())

    def test_actual_go_map_number_unicode_goldens(self):
        for case in GOLDENS['cases']:
            with self.subTest(case=case['input']):
                raw = rc.go_json(rc.strict_json(case['input'].encode()))
                self.assertEqual(raw, case['json'].encode())
                self.assertEqual(rc._digest(rc._QUERY_DOMAIN, raw), case['digest'])

    def test_actual_go_definition_string_and_output_struct(self):
        for name, case in GOLDENS['definitions'].items():
            raw = (WORKFLOWS / 'agents' / (name + '.yaml')).read_bytes()
            self.assertEqual(rc.go_json(raw.decode('utf-8')), case['json'].encode())
            self.assertEqual(rc.definition_digest(raw), case['digest'])
        contract = generator.derive()['output_contract']
        self.assertEqual(rc.output_digest(contract), GOLDENS['output_digest'])
        self.assertEqual(b'{"format":"json","schema":' + rc.go_json(contract['schema']) + b'}',
                         GOLDENS['output_json'].encode())
        self.assertNotIn('repair_attempts', GOLDENS['output_json'])
        self.assertEqual(GOLDENS['provenance']['commit'], '27d643fe37fdf35b7b8107657ef93c30e6bdcb5d')
        self.assertEqual(hashlib.sha256((ROOT / 'tests/fixtures/runtime_component_goldens.go').read_bytes()).hexdigest(),
                         GOLDENS['provenance']['generator_sha256'])

    def test_definition_digest_matches_independent_go_leaf_and_unicode_goldens(self):
        raw = (WORKFLOWS / 'agents/leaf.yaml').read_bytes()
        self.assertEqual(len(raw), 2019)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         'd918f6522bcd8c3fca259bb6b90b22b790cf3cc7ecadf47ca62204569eee5312')
        self.assertEqual(rc.definition_digest(raw),
                         'c2cf580b8cbc1e0a20070187c5cdb055b88e2559eb677793def683a8215bbc40')
        self.assertNotEqual(rc.definition_digest(raw),
                            '302e15846402ec9a12b5ed86cd1e6543839ff25a10904148fe422039f3260f78')
        for case in GOLDENS['definition_strings']:
            with self.subTest(raw_sha256=case['raw_sha256']):
                raw = case['input'].encode('utf-8')
                self.assertEqual(len(raw), case['raw_bytes'])
                self.assertEqual(hashlib.sha256(raw).hexdigest(), case['raw_sha256'])
                self.assertEqual(rc.go_json(case['input']), case['json'].encode('utf-8'))
                self.assertEqual(rc.definition_digest(raw), case['digest'])

    def test_definition_digest_rejects_invalid_utf8_types_and_bounded_expansion(self):
        class BytesSubclass(bytes):
            def decode(self, *args, **kwargs):
                raise AssertionError('subclass decoder invoked')
        for value in ('text', bytearray(b'text'), BytesSubclass(b'text'), None,
                      b'\xff', b'\xc0\x80', b'\xed\xa0\x80', b'x' * (rc.MAX_BYTES + 1),
                      b'x' * rc.MAX_BYTES, b'<' * (rc.MAX_BYTES // 6 + 1)):
            with self.subTest(kind=type(value).__name__), self.assertRaises(rc.RuntimeUnavailable):
                rc.definition_digest(value)

    def test_reject_duplicate_trailing_surrogate_invalid_utf8_nonfinite_depth_size(self):
        for raw in (b'{"a":1,"a":2}', b'{} {}', b'"\\ud800"', b'"\xff"', b'NaN', b'Infinity',
                    b'[' * 66 + b'0' + b']' * 66, b'"' + b'x' * rc.MAX_BYTES + b'"'):
            with self.subTest(raw=raw[:40]), self.assertRaises(rc.RuntimeUnavailable):
                rc.strict_json(raw)
        for value in (float('inf'), float('nan'), {1: 'non-string key'}, {'x': object()}, (1, 2)):
            with self.assertRaises(rc.RuntimeUnavailable):
                rc.go_json(value)
        cycle = []
        cycle.append(cycle)
        with self.assertRaises(rc.RuntimeUnavailable):
            rc.go_json(cycle)

    def test_number_spelling_and_boolean_are_distinct(self):
        cases = [b'1', b'1.0', b'1e0', b'-0.0', b'0', b'-0', b'true']
        self.assertEqual(len({rc.go_json(rc.strict_json(raw)) for raw in cases}), len(cases))


    def test_fresh_string_escaping_matches_frozen_encoder_and_refusal_order(self):
        # Frozen original044 encoder is an independent whole-function oracle.
        original = 'def go_json(value):\n    """Go encoding/json map encoding, retaining frozen JSON number lexemes.\n\n    Typed Go structs must use their declaration order separately. This encoder\n    never normalizes Unicode, float tokens, definition bytes or schema arrays.\n    """\n    budget = [MAX_BYTES]\n\n    def encode(item, depth):\n        _require(depth <= MAX_DEPTH)\n        budget[0] -= 1\n        _require(budget[0] >= 0)\n        if type(item) is _Number:\n            _require(re.fullmatch(r\'-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\', item))\n            result = str(item)\n        elif item is None:\n            result = \'null\'\n        elif type(item) is bool:\n            result = \'true\' if item else \'false\'\n        elif type(item) in (int, float):\n            _require(type(item) is int or math.isfinite(item))\n            result = json.dumps(item, allow_nan=False)\n        elif type(item) is str:\n            item.encode(\'utf-8\')\n            result = json.dumps(item, ensure_ascii=False).replace(\'<\', \'\\\\u003c\').replace(\n                \'>\', \'\\\\u003e\').replace(\'&\', \'\\\\u0026\').replace(\'\\u2028\', \'\\\\u2028\').replace(\'\\u2029\', \'\\\\u2029\')\n        elif type(item) is list:\n            result = \'[\' + \',\'.join(encode(child, depth + 1) for child in item) + \']\'\n        elif type(item) is dict:\n            _require(all(type(key) is str for key in item))\n            result = \'{\' + \',\'.join(encode(key, depth + 1) + \':\' + encode(item[key], depth + 1)\n                                    for key in sorted(item)) + \'}\'\n        else:\n            raise RuntimeUnavailable(\'unsupported runtime JSON type\')\n        # Containers are checked after assembly; scalar budget bounds wide graphs.\n        if type(item) not in (dict, list):\n            budget[0] -= len(result.encode(\'utf-8\'))\n        _require(budget[0] >= 0 and len(result.encode(\'utf-8\')) <= MAX_BYTES)\n        return result\n\n    try:\n        return encode(value, 0).encode(\'utf-8\')\n    except (ValueError, UnicodeError, RecursionError, OverflowError):\n        raise RuntimeUnavailable(\'invalid bounded runtime JSON\') from None\n'
        self.assertEqual(hashlib.sha256(original.encode()).hexdigest(),
                         'c4752dfae1da6bb05c1d7aa9afe6fce9f999f68fd80da1089fc86891882daefa')
        namespace = dict(vars(rc)); exec(compile(original, '<original044-go-json>', 'exec'), namespace)
        reference = namespace['go_json']
        def result(encoder, value):
            events = []
            require = rc._require
            def checked(condition):
                events.append(bool(condition)); return require(condition)
            namespace['_require'] = checked
            with patch.object(rc, '_require', new=checked):
                try: outcome = ('bytes', encoder(value))
                except rc.RuntimeUnavailable as error: outcome = ('refusal', type(error), str(error))
            return outcome, events
        repeated = '<>&\u2028\u2029café😀'
        wide = ['item-' + str(i) for i in range(1500)]
        nested = 0
        for _ in range(rc.MAX_DEPTH + 1): nested = [nested]
        cycle = []; cycle.append(cycle)
        values = [None, True, False, 0, -9, 1.25, '', repeated, [repeated] * 8000,
            wide + wide, [{key: repeated} for key in wide],
            ['z' * 256] * 4080, ['z' * 256] * 4090,
            ['<' * 256] * 680, ['<' * 256] * 684,
            ['long-' * 60] * 200, 'x' * (rc.MAX_BYTES - 2), 'x' * rc.MAX_BYTES,
            rc._Number('-0'), rc._Number('1e-07'), rc._Number('00'),
            ['valid', '\ud800'], {'valid': '\udfff'}, float('inf'), float('nan'),
            {1: 'bad key'}, {'x': object()}, ('not', 'list'), nested, cycle]
        for index, value in enumerate(values):
            with self.subTest(case=index): self.assertEqual(result(rc.go_json, value), result(reference, value))

    def test_fresh_string_escaping_does_not_reuse_graph_or_cross_call_success(self):
        value = ['<same>', '<same>']
        self.assertEqual(rc.go_json(value), b'["\\u003csame\\u003e","\\u003csame\\u003e"]')
        value[1] = 'changed &'; self.assertEqual(rc.go_json(value),
            b'["\\u003csame\\u003e","changed \\u0026"]')
        value[1] = '\ud800'
        with self.assertRaises(rc.RuntimeUnavailable): rc.go_json(value)
        value[1] = value
        with self.assertRaises(rc.RuntimeUnavailable): rc.go_json(value)
        # A repeated cheap escape must still consume its full scalar-byte budget.
        with self.assertRaises(rc.RuntimeUnavailable): rc.go_json(['a'] * (rc.MAX_BYTES // 3 + 1))


class RuntimeContractTests(unittest.TestCase):
    def test_declared_claim_and_accept_assets_supply_retained_contract(self):
        for workflow, job in [('helper.yml', 'action'), ('native.yml', 'accept')]:
            with self.subTest(workflow=workflow, job=job), tempfile.TemporaryDirectory() as directory:
                destination = Path(directory) / 'actions'
                destination.mkdir()
                document = yaml.safe_load((WORKFLOWS / workflow).read_bytes())
                for relative in document['jobs'][job]['container']['files']:
                    source, target = WORKFLOWS / relative, destination / relative
                    if source.is_dir():
                        shutil.copytree(source, target, ignore=shutil.ignore_patterns('__pycache__'))
                    else:
                        shutil.copyfile(source, target)
                contract, definition = rc._contract(destination, 'leaf', self.bindings())
                self.assertEqual(contract, json.loads((WORKFLOWS / generator.RESOURCE).read_bytes()))
                self.assertEqual(definition, (WORKFLOWS / 'agents/leaf.yaml').read_bytes())

    def test_checked_resource_matches_all_actual_source_bytes(self):
        self.assertEqual(json.loads((WORKFLOWS / generator.RESOURCE).read_text()), generator.derive())
        self.assertEqual(generator.main([]), 0)
        self.assertEqual(set(generator.derive()['definitions']), {'leaf', 'reviewer', 'verifier', 'fixer', 'audience'})


    def bindings(self):
        digest = hashlib.sha256((WORKFLOWS / 'agents/leaf.yaml').read_bytes()).hexdigest()
        return rc.DefinitionBindings(digest, digest, digest)

    def test_source_definition_resource_and_mount_corruption_fail(self):
        for relative in ('native.yml', 'agents/leaf.yaml', str(generator.RESOURCE)):
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as directory:
                destination = Path(directory) / 'actions'
                shutil.copytree(WORKFLOWS, destination, ignore=shutil.ignore_patterns('__pycache__'))
                path = destination / relative
                path.write_bytes(path.read_bytes() + b' altered')
                with self.assertRaises((rc.RuntimeUnavailable, OSError)):
                    rc._contract(destination, 'leaf', self.bindings())
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'actions'
            shutil.copytree(WORKFLOWS, destination, ignore=shutil.ignore_patterns('__pycache__'))
            path = destination / 'agents/leaf.yaml'
            path.write_bytes(b'x' * (rc.MAX_BYTES + 1))
            with self.assertRaises(rc.RuntimeUnavailable):
                rc._contract(destination, 'leaf', self.bindings())
            path.unlink()
            os.mkfifo(path)
            with self.assertRaises(rc.RuntimeUnavailable):
                rc._contract(destination, 'leaf', self.bindings())

    def test_symlink_leaf_parent_and_root_rejected(self):
        for relative in ('native.yml', 'agents', 'helpers/prfix/native_contract.json', ''):
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as directory:
                destination = Path(directory) / 'actions'
                shutil.copytree(WORKFLOWS, destination, ignore=shutil.ignore_patterns('__pycache__'))
                target = destination / relative
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
                target.symlink_to(WORKFLOWS / relative, target_is_directory=(WORKFLOWS / relative).is_dir())
                with self.assertRaises((OSError, rc.RuntimeUnavailable)):
                    rc._contract(destination, 'leaf', self.bindings())


class RuntimePortTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix='cf-runtime-peer-')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.port = rc.RuntimeComponentPort.from_engine_envelope(envelope())
        digest = hashlib.sha256((WORKFLOWS / 'agents/leaf.yaml').read_bytes()).hexdigest()
        self.bindings = rc.DefinitionBindings(digest, digest, digest)

    def peer(self, **kwargs):
        peer = Peer(self.root, **kwargs)
        self.addCleanup(peer.close)
        # Explicit private fixture: this bypass proves no production socket auth.
        self.port._descriptor['socket'] = peer.path
        return peer

    def inspect(self, inputs=None, **kwargs):
        return self.port.inspect_initial(native_inputs() if inputs is None else inputs, self.bindings,
                                         _actions_root=WORKFLOWS, _timeout=.4, **kwargs)

    def test_exact_request_before_after_and_immutable_evidence(self):
        peer = self.peer()
        result = self.inspect()
        self.assertIs(type(result), rc.VerifiedInitialRuntime)
        self.assertEqual(result.inputs_json, rc.go_json(native_inputs()))
        self.assertEqual([call[2]['operation'] for call in peer.calls],
                         ['get_current_run', 'inspect_component_controls_v1', 'get_current_run'])
        self.assertEqual(peer.calls[1][2], {'operation': 'inspect_component_controls_v1', 'component': {
            'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1,
            'inputs_classification': 'nonsecret', 'inputs': native_inputs()}})
        for first, headers, _, body in peer.calls:
            self.assertEqual(first, b'POST /v1 HTTP/1.1\r\n')
            self.assertEqual(headers['authorization'], 'Bearer ' + 'c' * 64)
            self.assertEqual(int(headers['content-length']), len(body))
        self.assertNotIn(b'"token"', result.evidence_json)
        self.assertNotIn(peer.path.encode(), result.evidence_json)
        with self.assertRaises(AttributeError):
            result.inputs_json = b'changed'
        with self.assertRaises(rc.RuntimeUnavailable):
            rc.VerifiedInitialRuntime(b'{}', b'{}')
        # A dictionary copy has no validated type, even with all evidence fields.
        self.assertIsNot(type(rc.strict_json(result.evidence_json)), rc.VerifiedInitialRuntime)

    def test_invalid_component_response_refuses_at_the_socket_boundary(self):
        def change(value, call):
            if call == 2:
                value['controls']['definition_sha256'] = '0' * 64
        peer = self.peer(transform=change)
        with self.assertRaises(rc.RuntimeUnavailable):
            self.inspect()
        self.assertEqual([call[2]['operation'] for call in peer.calls],
                         ['get_current_run', 'inspect_component_controls_v1'])

    def test_production_chunked_response(self):
        peer = self.peer(chunked=True)
        self.assertIs(type(self.inspect()), rc.VerifiedInitialRuntime)
        self.assertEqual(len(peer.calls), 3)


    def test_bad_status_duplicate_oversized_trailing_and_truncated_response(self):
        cases = [dict(status=401), dict(status=409), dict(raw=b'{')]
        for kwargs in cases:
            with self.subTest(kwargs=list(kwargs)):
                peer = self.peer(**kwargs)
                with self.assertRaises(rc.RuntimeUnavailable) as caught:
                    self.inspect()
                self.assertNotIn('c' * 64, str(caught.exception))
                peer.close()
                os.unlink(peer.path)

    def test_stalled_socket_has_local_absolute_deadline_and_cleanup(self):
        self.peer(stall=True)
        started = time.monotonic()
        with self.assertRaises(rc.RuntimeUnavailable):
            self.port.inspect_initial(native_inputs(), self.bindings, _actions_root=WORKFLOWS, _timeout=.08)
        self.assertLess(time.monotonic() - started, .3)


    def test_trickling_headers_cannot_reset_absolute_deadline(self):
        self.peer(trickle=True)
        started = time.monotonic()
        with self.assertRaises(rc.RuntimeUnavailable):
            self.port.inspect_initial(native_inputs(), self.bindings, _actions_root=WORKFLOWS, _timeout=.08)
        self.assertLess(time.monotonic() - started, .3)
