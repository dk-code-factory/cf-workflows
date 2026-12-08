"""Address terminal certificate rules over literal memory records and narrow ports."""
from contextlib import nullcontext
import copy
import encodings.utf_16_le
import itertools
import json
import os
from pathlib import Path
import stat
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission
from tests import public_entry_address_phase_certificate as cert
from tests import public_entry_address_phase_component as phase
from tests.test_linked_issue_rules import snapshot as linked_snapshot
from tests.test_parallel_compat_rules import memory_files
from prfix import capture, decisions
from prfix.core import digest


def literal_barrier():
    engine = {name: [] for name in ('runs', 'attempts', 'action_attempts', 'workers', 'messages',
                                   'invocations', 'admission_requests')}
    engine['runs'] = [{'id': 'a' * 32, 'status': 'succeeded',
        'record': '{ "id": "SCRIPTED", "text":"é" }'.encode(),
        'snapshot': b'{"package":{"qualification":"SCRIPTED-codec-only"}}',
        'updated': 'SCRIPTED-timestamp-é', 'origin_id': 'a' * 32, 'generation': 1,
        'owner': 'SCRIPTED-owner-é', 'admitted': 1}]
    return {'repository': ['SCRIPTED-head', 'SCRIPTED-tree'], 'engine': engine,
        'ledger': {name: [] for name in ('claims', 'submissions', 'accepted_reports', 'operations')},
        'decisions': {'seq': 1, 'claim': 'SCRIPTED', 'report': 'SCRIPTED', 'context': 'SCRIPTED',
                      'sources': '[]', 'value': '{}'}, 'artifacts': {}, 'provider_sha256': 'f' * 64}


def small_files():
    raw = b'literal codec cell'
    return {'lock': b'', 'budget.json': b'{}', 'journal.jsonl': b'literal raw\n', 'cells/' + cert.sha(raw): raw}


def schedule_values():
    ids = [format(number, '032x') for number in range(1, 17)]
    cohort = [('bindings', 1), ('validate_checkpoint', 1), ('bindings', 2), ('validate_checkpoint', 2)]
    ordered = [('bindings', i % 16 + 1) for i in range(256)]
    ordered += [('validate_checkpoint', i % 16 + 1) for i in range(224)]
    ordered += [('execute', i + 1) for i in range(16)]
    blocks = [{'kind': 'preparation_cohort', 'hooks': cohort}, {'kind': 'ordered', 'hooks': ordered}]
    hooks = [{'request': {'request': {'phase': mode, 'context': {'attempt_id': ids[number - 1]}}}}
             for mode, number in cohort + ordered]
    return hooks, ids, blocks


def operation_values():
    files = {}
    def artifact(value):
        raw = admission.canonical(value); reference = 'artifacts/' + cert.sha(raw) + '.json'
        files[reference] = raw
        return reference
    plan = {'logical_run': 'unit-terminal', 'fingerprint': 'a' * 64}
    payload = {'plan': artifact(plan)}
    context = {'operation_key': 'b' * 64, 'execution_fingerprint': 'c' * 64}
    ident = digest([plan['logical_run'], 'alignment_gate', context['operation_key']])
    fingerprint = digest([plan['fingerprint'], payload])
    result = {'output': {'complete': True}, 'evidence': {'operation': ident, 'input': fingerprint}}
    reference = artifact({'operation': ident, 'input': fingerprint, 'result': copy.deepcopy(result)})
    result['evidence']['artifact'] = reference
    request = {'context': context, 'input': {'operation': 'alignment_gate', 'payload': payload}}
    ledger = {'operations': [{'id': ident, 'kind': 'alignment_gate', 'input': fingerprint,
                             'state': 'complete', 'result': reference}]}
    return request, result, ledger, files


def claim_values():
    files = {}
    def artifact(value):
        raw = admission.canonical(value); reference = 'artifacts/' + cert.sha(raw) + '.json'
        files[reference] = raw
        return reference
    tasks = [{'id': 'unit-' + kind, 'kind': kind, 'skill': skill, 'definition_digest': 'e' * 64}
             for kind, skill in (('inspection', 'read-feedback'), ('decisions', 'reconcile-decisions'),
                                 ('fix', 'address-feedback'))]
    plan = {'logical_run': 'unit-terminal', 'tasks': tasks}
    reference = artifact(plan)
    snapshot = linked_snapshot()
    snapshot.update(target_tree='a' * 40, base_tree='b' * 40, local_tree='c' * 40, diff='unit diff')
    ledger = {'claims': [], 'accepted_reports': [], 'submissions': []}
    actions = []
    for number, task in enumerate(tasks):
        handed = {'answers': []}
        if decisions.role(task):
            fingerprint = decisions.binding(snapshot, task)
        else:
            fingerprint = capture.fingerprint(snapshot, task)
            if task['kind'] == 'fix':
                fingerprint = digest([fingerprint, [], []])
                handed.update(dependent_work='released', result=ledger['claims'][1]['report'])
                fingerprint = digest([fingerprint, {'decisions': handed['result']}])
        claimed = digest([fingerprint, 0])
        ident = 'claim_' + digest([plan['logical_run'], task['id'], claimed, 0])
        agent = 'agent_' + format(number + 1, '032x')
        report = {'findings': []}
        wrapper = {'agent': agent, 'claim': ident, 'report': report}
        report_reference = artifact(wrapper)
        assignment = {'claim': ident, 'task': task, 'snapshot': snapshot, 'payload': {}, 'invocation': 0,
                      'decisions': handed}
        assignment_reference = artifact(assignment)
        ledger['claims'].append({'id': ident, 'task': task['id'], 'fingerprint': claimed, 'state': 'complete',
            'agent': agent, 'assignment': assignment_reference, 'report': report_reference, 'coverage': fingerprint})
        ledger['accepted_reports'].append({'reference': report_reference, 'task': task['id'],
            'fingerprint': fingerprint, 'agent': agent, 'report': json.dumps(report)})
        ledger['submissions'].append({'claim_id': ident, 'agent': agent, 'report': json.dumps(report)})
        actions.append({'input': {'operation': 'claim', 'payload': {'plan': reference}},
                        'result': {'output': {'claim': ident, 'task_input': assignment}}})
    return ledger, files, actions


def certificate_values():
    proof = admission.canonical({'qualification': 'literal canonical body'})
    evidence = Path('/unit/evidence')
    info = SimpleNamespace(st_dev=1, st_ino=2, st_uid=os.getuid(), st_gid=os.getgid(),
        st_mode=stat.S_IFREG | 0o400, st_nlink=1, st_size=len(proof), st_mtime_ns=3, st_ctime_ns=4)
    record = {'path': str(evidence / 'phase-certificate.json'), 'bytes': len(proof), 'sha256': cert.sha(proof),
        'coordinate': (1, 2, os.getuid(), os.getgid(), stat.S_IFREG | 0o400, 1), 'mtime_ns': 3, 'ctime_ns': 4}
    holder = SimpleNamespace(evidence=evidence, _phase_certificate_record=record,
                             _evidence_read=Mock(return_value=(proof, info)), receipt={})
    return proof, holder, info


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


class AddressTerminalRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('address terminal rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def aggregate(self, holder, closure, record):
        with patch.object(Path, 'glob', return_value=[]):
            phase.PhaseEvidence._aggregate(holder, closure, record)

    def test_barrier_codec_retains_raw_JSON_bytes_and_SQL_scalar_types(self):
        barrier = literal_barrier()
        first = cert.barrier_bytes(barrier)
        original = barrier['engine']['runs'][0]['record']
        equivalent = admission.canonical(cert.strict(original))
        changed = copy.deepcopy(barrier); changed['engine']['runs'][0]['record'] = equivalent
        self.assertNotEqual(original, equivalent)
        self.assertEqual(cert.strict(original), cert.strict(equivalent))
        self.assertNotEqual(cert.barrier_bytes(changed), first)
        encodings = []
        for value in (1, 1.0, None, b'\xff\x00'):
            changed = copy.deepcopy(barrier); changed['engine']['runs'][0]['generation'] = value
            encodings.append(cert.strict(cert.barrier_bytes(changed))['barrier']['engine']['runs'][0]['generation'])
        self.assertEqual([row['type'] for row in encodings], ['integer', 'real', 'null', 'blob'])
        self.assertEqual(encodings[-1], {'type': 'blob', 'bytes': 2, 'sha256': cert.sha(b'\xff\x00'), 'base64': '/wA='})
        with self.assertRaises((ValueError, UnicodeError)): cert.strict(cert.json_body(b'\xff\x00'))

    def test_closed_parser_refuses_partial_failed_unknown_duplicate_or_cross_hook_GH(self):
        files = memory_files(); hooks, gh = cert.parse(files)
        self.assertEqual((len(hooks), len(gh)), (500, 237))
        rows = [json.loads(line) for line in files['journal.jsonl'].splitlines()]
        responses = [i for i, row in enumerate(rows) if row['kind'] == 'gh_response']
        for injury in ('partial', 'failed', 'unknown', 'duplicate', 'cross_hook', 'missing_response'):
            changed = copy.deepcopy(files); lines = copy.deepcopy(rows)
            if injury == 'partial': changed['journal.jsonl'] = files['journal.jsonl'][:-2]
            else:
                index = responses[1] if injury == 'duplicate' else responses[0]
                row = lines[index]
                if injury == 'failed': row['kind'] = 'failed'; row['data'] = {'error': 'ValueError'}
                elif injury == 'unknown': row['kind'] = 'invented'
                elif injury == 'duplicate': row['data']['ordinal'] = 1
                elif injury == 'cross_hook': row['hook'] += 1
                else: row['kind'] = 'returned'; row['data'] = copy.deepcopy(lines[-1]['data'])
                changed['journal.jsonl'] = b''.join(admission.canonical(row) + b'\n' for row in lines)
            with self.subTest(injury=injury), self.assertRaises((ValueError, KeyError)): cert.parse(changed)

    def test_partial_order_allows_only_two_preparation_stream_interleavings(self):
        hooks, ids, blocks = schedule_values()
        cert.schedule(hooks, ids, blocks)
        valid = 0
        for permutation in itertools.permutations(range(4)):
            changed = copy.deepcopy(hooks)
            changed[:4] = [hooks[index] for index in permutation]
            if permutation.index(0) < permutation.index(1) and permutation.index(2) < permutation.index(3):
                cert.schedule(changed, ids, blocks); valid += 1
            else:
                with self.assertRaisesRegex(ValueError, 'stream order'): cert.schedule(changed, ids, blocks)
        self.assertEqual(valid, 6)

    def test_pack_roundtrip_corruption_offset_duplicate_trailing_and_byte_caps(self):
        files = small_files(); packed = cert.pack(files)
        self.assertEqual(cert.unpack(packed), files)
        for injury in ('hash', 'offset', 'length', 'duplicate', 'trailing', 'oversized'):
            if injury == 'hash': damaged = packed[:-1] + bytes([packed[-1] ^ 1])
            elif injury == 'trailing': damaged = packed + b'x'
            elif injury == 'oversized': damaged = b'x' * ((4 << 20) + 1)
            else:
                offset = len(cert.MAGIC) + 4; length = struct.unpack('>I', packed[len(cert.MAGIC):offset])[0]
                index = json.loads(packed[offset:offset + length]); payload = packed[offset + length:]
                if injury == 'offset': index['entries'][0]['offset'] = 1
                elif injury == 'length': index['entries'][0]['length'] = 4 << 20
                else: index['entries'].append(copy.deepcopy(index['entries'][-1]))
                raw = admission.canonical(index); damaged = cert.MAGIC + struct.pack('>I', len(raw)) + raw + payload
            with self.subTest(injury=injury), self.assertRaises(ValueError): cert.unpack(damaged)
        with self.assertRaises(ValueError): cert.pack({**files, **{'cells/' + format(n, '064x'): b'' for n in range(129)}})
        holder = SimpleNamespace(receipt={})
        for legacy, size in ((4 << 20, 1), (1, (4 << 20) + 1), (8 << 20, 1)):
            with self.subTest(legacy=legacy, phase=size), self.assertRaises(ValueError):
                self.aggregate(holder, {'bytes': legacy, 'directory': '/unit/closure'}, {'bytes': size})

    def test_actual_certificate_bytes_and_metadata_consume_original_budget(self):
        proof, holder, _ = certificate_values()
        closure = {'bytes': 0, 'directory': '/unit/closure'}
        cost = len(proof) + len(admission.canonical(holder._phase_certificate_record))
        self.aggregate(holder, closure, {'bytes': cert.PHASE_BYTES - cost})
        with self.assertRaises(ValueError): self.aggregate(holder, closure, {'bytes': cert.PHASE_BYTES - cost + 1})
        legacy = {'bytes': 0, 'directory': '/unit/closure'}
        for _ in range(4): legacy['bytes'] = cert.PHASE_BYTES - len(admission.canonical(legacy))
        self.assertEqual(legacy['bytes'] + len(admission.canonical(legacy)), cert.PHASE_BYTES)
        self.aggregate(holder, legacy, {'bytes': cert.PHASE_BYTES - cost})
        with self.assertRaises(ValueError): self.aggregate(holder, legacy, {'bytes': cert.PHASE_BYTES - cost + 1})
        self.assertEqual((cert.MAX_CELLS, cert.MAX_ROWS, cert.PHASE_BYTES, cert.TOTAL_BYTES), (128, 2048, 4 << 20, 8 << 20))
        self.assertEqual(holder.receipt['phase_aggregate'][0]['certificate_bytes'], len(proof))
        self.assertEqual(holder.receipt['phase_aggregate'][0]['certificate_metadata_bytes'], cost - len(proof))

    def test_operation_identity_fingerprint_completeness_and_unique_row(self):
        request, result, ledger, files = operation_values()
        cert.helper_operation('alignment_gate', request, result, ledger, files)
        for injury in ('missing', 'duplicate', 'incomplete', 'fingerprint'):
            changed = copy.deepcopy(ledger)
            if injury == 'missing': changed['operations'].clear()
            elif injury == 'duplicate': changed['operations'].append(copy.deepcopy(changed['operations'][0]))
            elif injury == 'incomplete': changed['operations'][0]['state'] = 'uncertain'
            else: changed['operations'][0]['input'] = '0' * 64
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                cert.helper_operation('alignment_gate', request, result, changed, files)

    def test_claim_assignment_fingerprints_coverage_agents_and_submissions_are_exact(self):
        ledger, files, actions = claim_values()
        self.assertEqual([row['task']['skill'] for row in cert.helper_claims(ledger, files, actions)],
                         ['read-feedback', 'reconcile-decisions', 'address-feedback'])
        for injury in ('fingerprint', 'assignment', 'agent', 'coverage', 'submission'):
            changed = copy.deepcopy(ledger)
            if injury == 'fingerprint': changed['claims'][0]['fingerprint'] = '0' * 64
            elif injury == 'assignment': changed['claims'][0]['assignment'] = changed['claims'][1]['assignment']
            elif injury == 'agent': changed['accepted_reports'][0]['agent'] = 'foreign'
            elif injury == 'coverage': changed['claims'][2]['coverage'] = '0' * 64
            else: changed['submissions'].pop()
            with self.subTest(injury=injury), self.assertRaises((ValueError, KeyError, IndexError)):
                cert.helper_claims(changed, files, actions)

    def test_phase_capture_limit_refuses_before_ports_and_preserves_the_record(self):
        files = small_files(); bodies = {}
        def immutable(name, raw): bodies[name] = raw; return '/unit/evidence/' + name
        holder = SimpleNamespace(phase_captures=[{} for _ in range(15)], receipt={}, phase_root=Path('/unit/phase'),
            bounded=lambda end: nullcontext(), phase_end=lambda: 5.0, _phase_lock=lambda: nullcontext(),
            _raw_phase=Mock(return_value=(files, {'literal': True})), immutable=immutable, deny=Mock())
        record = phase.PhaseEvidence.capture_phase(holder, 'last-allowed')
        self.assertEqual(record['status'], 'captured')
        self.assertEqual(cert.unpack(bodies['phase-16.pack']), files)
        self.assertEqual(phase.PhaseEvidence.capture_phase(holder, 'overflow')['status'], 'error')
        holder._raw_phase.assert_called_once()
        holder.deny.assert_called_once_with('phase-capture-ValueError')
        self.assertEqual(len(holder.receipt['phase_captures']), 17)
        self.assertIsNone(phase.PhaseEvidence.capture_phase(SimpleNamespace(), 'unreserved'))

    def test_certificate_record_fields_and_canonical_body_are_exact(self):
        proof, holder, _ = certificate_values()
        self.assertEqual(phase.PhaseEvidence._read_certificate(holder, proof), proof)
        for injury in ('missing', 'extra', 'path', 'bytes', 'sha256', 'coordinate', 'mtime_ns', 'ctime_ns'):
            _, changed, _ = certificate_values()
            record = changed._phase_certificate_record
            if injury == 'missing': record.pop('sha256')
            elif injury == 'extra': record['extra'] = True
            elif injury == 'path': record['path'] = '/foreign/certificate.json'
            elif injury == 'coordinate': record['coordinate'] = (99,)
            elif injury == 'sha256': record['sha256'] = '0' * 64
            else: record[injury] += 1
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                phase.PhaseEvidence._read_certificate(changed, proof)
        for field in ('st_uid', 'st_gid', 'st_nlink', 'st_mode'):
            _, changed, info = certificate_values(); setattr(info, field, getattr(info, field) + 1)
            with self.subTest(field=field), self.assertRaises(ValueError):
                phase.PhaseEvidence._read_certificate(changed, proof)
        with self.assertRaises(ValueError): phase.PhaseEvidence._read_certificate(holder, proof + b' ')

    def test_barrier_codec_closed_schema_types_and_original_byte_row_bounds(self):
        barrier = literal_barrier()
        injuries = []
        for value in (True, object(), float('nan'), float('inf'), 1 << 63, -(1 << 63) - 1, '\ud800'):
            changed = copy.deepcopy(barrier); changed['engine']['runs'][0]['generation'] = value; injuries.append(changed)
        changed = copy.deepcopy(barrier); changed['engine']['runs'][0]['unknown'] = 1; injuries.append(changed)
        changed = copy.deepcopy(barrier); changed['engine']['runs'][0].pop('record'); injuries.append(changed)
        changed = copy.deepcopy(barrier); changed['engine']['unknown'] = []; injuries.append(changed)
        changed = copy.deepcopy(barrier); changed['engine']['runs'][0]['record'] = b'x' * (cert.BODY + 1); injuries.append(changed)
        changed = copy.deepcopy(barrier); changed['engine']['runs'] *= 1024; injuries.append(changed)
        changed = copy.deepcopy(barrier)
        changed['engine']['runs'][0]['record'] = changed['engine']['runs'][0]['snapshot'] = b'x' * cert.BODY
        changed['engine']['runs'] *= 2; injuries.append(changed)
        for index, changed in enumerate(injuries):
            with self.subTest(injury=index), self.assertRaises(ValueError): cert.barrier_bytes(changed)
        for value in (True, {}, memoryview(b'{}')):
            with self.subTest(JSON_cell=type(value).__name__), self.assertRaises(ValueError): cert.json_body(value)
        # Exact original raw-cell bound is allowed; one extra byte refuses.
        changed = copy.deepcopy(barrier); changed['engine']['runs'][0]['record'] = b'x' * cert.BODY
        self.assertTrue(cert.barrier_bytes(changed))
        # Exact4MiB raw-cell aggregate and +1 refusal, within original cell caps.
        changed = copy.deepcopy(barrier)
        run = changed['engine']['runs'][0]
        names = ('record', 'snapshot', 'updated', 'owner')
        overhead = sum(len(cert.sqlite_raw(v)) for k,v in run.items() if k not in names)
        overhead += sum(len(cert.sqlite_raw(v)) for v in changed['decisions'].values())
        for name in names[:3]: run[name] = b'x' * cert.BODY
        run[names[3]] = b'x' * (cert.BODY - overhead)
        self.assertTrue(cert.barrier_bytes(changed))
        run[names[3]] += b'x'
        with self.assertRaises(ValueError): cert.barrier_bytes(changed)

    def test_SCRIPTED_physical_auth_action_attempt_contract_joins_all_three_phases(self):
        for phase in ('bindings', 'validate_checkpoint', 'execute'):
            parts = scripted_join(phase)
            self.assertEqual(cert.associate_hook(*parts), 'alignment_gate')
            paths = [(0, ('identity', 'root_run_id')), (0, ('identity', 'native_plan_identity')),
                (0, ('identity', 'runtime_owner')), (0, ('identity', 'package')), (0, ('identity', 'provenance')),
                (0, ('identity', 'phase')), (0, ('identity', 'original_action', 'attempt_id')),
                (0, ('request', 'request', 'context', 'operation_key')),
                (0, ('request', 'request', 'input')), (1, ('state',)), (1, ('input_fingerprint',)),
                (1, ('bindings_fingerprint',)), (1, ('contract', 'implementation')), (2, ('status',))]
            for number, path in paths:
                injured = copy.deepcopy(parts); current = injured[number]
                for key in path[:-1]:
                    current = current[key]
                current[path[-1]] = 'SCRIPTED-injury'
                with self.subTest(phase=phase, injury=path), self.assertRaises((ValueError, KeyError, TypeError)):
                    cert.associate_hook(*injured)
