"""Portable phase contracts. Engine/authentication dictionaries are SCRIPTED only."""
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
import struct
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


def contract():
    value = cert.strict((cert.FIXTURE / 'manifest.json').read_bytes())
    for name, digest in value['consumed_files'].items():
        path = Path(__file__).parents[1] / name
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


class PhaseCertificate(unittest.TestCase):
    def blob_barrier(self):
        """Real SQLite BLOB writer/readback; SCRIPTED schema fixture, no engine acceptance."""
        import sqlite3
        from tests.address_phase_evidence_collector import ENGINE_COLUMNS
        database = sqlite3.connect(':memory:')
        self.addCleanup(database.close); database.row_factory = sqlite3.Row
        database.execute('CREATE TABLE runs(id TEXT PRIMARY KEY,status TEXT NOT NULL,record BLOB NOT NULL,'
            'snapshot BLOB NOT NULL,updated TEXT NOT NULL,origin_id TEXT NOT NULL,generation INTEGER NOT NULL,'
            'owner TEXT NOT NULL,admitted INTEGER NOT NULL)')
        record = '{ "id": "SCRIPTED", "text":"é" }'.encode('utf-8')
        snapshot = b'{"package":{"qualification":"SCRIPTED-codec-only"}}'
        database.execute('INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?)',
            ('a' * 32, 'succeeded', sqlite3.Binary(record), sqlite3.Binary(snapshot),
             'SCRIPTED-timestamp-é', 'a' * 32, 1, 'SCRIPTED-owner-é', 1))
        actual = dict(database.execute('SELECT * FROM runs').fetchone())
        self.assertIs(type(actual['record']), bytes); self.assertIs(type(actual['snapshot']), bytes)
        self.assertEqual(actual['record'], record); self.assertEqual(actual['snapshot'], snapshot)
        engine = {name: [] for name in ENGINE_COLUMNS}; engine['runs'] = [actual]
        barrier = {'repository': ['SCRIPTED-head', 'SCRIPTED-tree'], 'engine': engine,
            'ledger': {name: [] for name in ('claims','submissions','accepted_reports','operations')},
            'decisions': {'seq': 1, 'claim': 'SCRIPTED', 'report': 'SCRIPTED', 'context': 'SCRIPTED',
                          'sources': '[]', 'value': '{}'},
            'artifacts': {}, 'provider_sha256': 'f' * 64}
        return database, barrier

    def test_actual_sqlite_BLOB_rows_reach_lossless_original_barrier_hash(self):
        import base64
        database, barrier = self.blob_barrier()
        # SAME positive reaches original extracted canonical(barrier) on OLD:
        # genuine sqlite BLOB bytes then raise TypeError; no setup failure.
        raw = cert.barrier_bytes(barrier)
        value = cert.strict(raw)
        self.assertEqual((value['version'], value['kind']), (1, 'address-phase-sqlite-barrier-v1'))
        row = value['barrier']['engine']['runs'][0]
        for name in ('record', 'snapshot'):
            original = barrier['engine']['runs'][0][name]
            self.assertEqual(row[name], {'type': 'blob', 'bytes': len(original), 'sha256': cert.sha(original),
                'base64': base64.b64encode(original).decode('ascii')})
        self.assertEqual(row['generation'], {'type': 'integer', 'value': 1})
        self.assertEqual(row['status'], {'type': 'text', 'value': 'succeeded'})
        self.assertIn('é'.encode('utf-8'), raw)
        self.assertNotIn(b'\\u00e9', raw)
        original = barrier['engine']['runs'][0]['record']
        database.execute('UPDATE runs SET record=CAST(record AS TEXT)')
        changed = copy.deepcopy(barrier); changed['engine']['runs'] = [dict(database.execute('SELECT * FROM runs').fetchone())]
        self.assertIs(type(changed['engine']['runs'][0]['record']), str)
        self.assertEqual(cert.strict(cert.json_body(changed['engine']['runs'][0]['record'])), cert.strict(original))
        self.assertNotEqual(cert.sha(cert.barrier_bytes(changed)), cert.sha(raw))
        self.assertEqual(cert.strict(cert.barrier_bytes(changed))['barrier']['engine']['runs'][0]['record'],
            {'type': 'text', 'value': original.decode()})

    def test_barrier_codec_retains_raw_JSON_bytes_and_SQL_scalar_types(self):
        import sqlite3
        database, barrier = self.blob_barrier()
        first = cert.barrier_bytes(barrier)
        original = barrier['engine']['runs'][0]['record']
        equivalent = admission.canonical(cert.strict(original))
        self.assertNotEqual(original, equivalent)
        database.execute('UPDATE runs SET record=?', (sqlite3.Binary(equivalent),))
        changed = copy.deepcopy(barrier); changed['engine']['runs'] = [dict(database.execute('SELECT * FROM runs').fetchone())]
        self.assertEqual(cert.strict(original), cert.strict(changed['engine']['runs'][0]['record']))
        self.assertNotEqual(cert.barrier_bytes(changed), first)
        # Read actual SQL values before placing them at the codec-only cell seam.
        values = database.execute('SELECT CAST(1 AS INTEGER),CAST(1 AS REAL),NULL,CAST(? AS BLOB)', (b'\xff\x00',)).fetchone()
        encodings = []
        for value in values:
            changed = copy.deepcopy(barrier); changed['engine']['runs'][0]['generation'] = value
            encodings.append(cert.strict(cert.barrier_bytes(changed))['barrier']['engine']['runs'][0]['generation'])
        self.assertEqual([row['type'] for row in encodings], ['integer','real','null','blob'])
        self.assertEqual(encodings[-1], {'type':'blob','bytes':2,'sha256':cert.sha(b'\xff\x00'),'base64':'/wA='})
        with self.assertRaises((ValueError, UnicodeError)): cert.strict(cert.json_body(b'\xff\x00'))

    def test_barrier_codec_closed_schema_types_and_original_byte_row_bounds(self):
        _, barrier = self.blob_barrier()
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
        source = inspect.getsource(cert.validate)
        self.assertIn("sha(barrier_bytes(barrier))", source)
        self.assertNotIn("sha(canonical(barrier))", source)

    def test_complete_GH_pair_cannot_move_to_another_authenticated_phase(self):
        # SCRIPTED authentication dictionaries; original helper/GH data and
        # owner spans remain genuine frozen8c6f, with no new runtime claim.
        frozen = cert.replay(); files = scripted_files()
        genuine_hooks, gh = cert.parse(files)
        action_ids = ['SCRIPTED-physical-action-' + str(i) for i in range(1, 17)]
        source_contexts = {}
        for source in frozen['hooks']:
            if source['phase'] == 'execute':
                request = cert.strict(frozen['cells'][source['request']].encode())
                source_contexts[request['context']['operation_key']] = (source['action'], request['context'])
        self.assertEqual(len(source_contexts), 16)
        def physical_projection(original_hooks):
            # Separate schema-only coordinates, never rewrite genuine contexts,
            # operation keys, raw journal cells or any accepted proof record.
            projected = []
            for hook in original_hooks:
                request = hook['request']['request']
                action, context = source_contexts[request['context']['operation_key']]
                self.assertEqual(request['context'], context)
                projected.append({'request': {'request': {'phase': request['phase'],
                    'context': {'attempt_id': action_ids[action - 1]}}},
                    'GH_start': hook['GH_start'], 'GH_end': hook['GH_end']})
            return projected
        hooks = physical_projection(genuine_hooks)
        self.assertEqual((len(hooks), len(gh), len(action_ids)), (500, 237, 16))
        self.assertEqual(len(frozen['ledger']['claims']), 3)
        self.assertEqual((hooks[6]['GH_start'], hooks[6]['GH_end']), (0, 0))
        self.assertEqual((hooks[7]['GH_start'], hooks[7]['GH_end']), (0, 7))
        self.assertEqual((hooks[6]['request']['request']['phase'],
            hooks[7]['request']['request']['phase']), ('bindings', 'execute'))
        self.assertEqual(hooks[6]['request']['request']['context']['attempt_id'], action_ids[1])
        self.assertEqual(hooks[7]['request']['request']['context']['attempt_id'], action_ids[1])
        # The unchanged finite transport's accepted proof is reused, not run
        #237 times again; this narrow port asserts the entire original transcript.
        with patch.object(cert, 'finite_gh', side_effect=lambda rows: self.assertEqual(rows, gh)):
            cert.schedule(hooks, action_ids, frozen['schedule_blocks'])
            cert.gh_evidence(hooks, gh, action_ids, frozen)
            position = 0
            for block in frozen['schedule_blocks']:
                if block['kind'] == 'preparation_cohort': break
                position += len(block['hooks'])
            allowed = copy.deepcopy(hooks)
            allowed[position:position + 4] = [hooks[position], hooks[position + 2], hooks[position + 1], hooks[position + 3]]
            cert.schedule(allowed, action_ids, frozen['schedule_blocks'])
            cert.gh_evidence(allowed, gh, action_ids, frozen)
            rows = [json.loads(line) for line in files['journal.jsonl'].splitlines()]
            pair = [row for row in rows if row['hook'] == 8 and row['kind'] in ('gh_request', 'gh_response')
                and row['data']['ordinal'] == 1]
            self.assertEqual([row['kind'] for row in pair], ['gh_request', 'gh_response'])
            rows = [row for row in rows if row not in pair]
            target = next(i for i, row in enumerate(rows) if row['hook'] == 7 and row['kind'] == 'returned')
            for row in pair: row['hook'] = 7
            rows[target:target] = pair
            moved = {**files, 'journal.jsonl': b''.join(admission.canonical(row) + b'\n' for row in rows)}
            self.assertEqual(len(rows), 1974)
            self.assertEqual({k: v for k, v in moved.items() if k != 'journal.jsonl'},
                {k: v for k, v in files.items() if k != 'journal.jsonl'})
            changed_genuine, changed_gh = cert.parse(moved)
            self.assertEqual(changed_gh, gh)
            for before, after in zip(genuine_hooks, changed_genuine):
                self.assertEqual({k: v for k, v in before.items() if k not in ('GH_start', 'GH_end')},
                    {k: v for k, v in after.items() if k not in ('GH_start', 'GH_end')})
            changed = physical_projection(changed_genuine)
            self.assertEqual((changed[6]['GH_start'], changed[6]['GH_end']), (0, 1))
            self.assertEqual((changed[7]['GH_start'], changed[7]['GH_end']), (1, 7))
            cert.schedule(changed, action_ids, frozen['schedule_blocks'])
            with self.assertRaisesRegex(ValueError, 'GH span differs from authenticated source hook'):
                cert.gh_evidence(changed, changed_gh, action_ids, frozen)

    def test_preserved_genuine_500_hook_237_GH_helper_replay_and_no_runtime_claim(self):
        contract(); value = cert.replay()
        result = cert.genuine_helper_replay(value)
        self.assertEqual((result['hooks'], result['GH'], result['operations'], result['claims']), (500, 237, 16, 3))
        self.assertIn('no authenticated engine', result['qualification'])
        self.assertEqual(len(cert.commands()), 237)
        self.assertEqual(len(original_commands()), 156)

    def test_genuine_operation_claim_artifact_fingerprint_and_GH_injuries_refuse(self):
        source = cert.replay()
        injuries = {
            'missing_operation': lambda v: v['ledger']['operations'].pop(),
            'duplicate_operation': lambda v: v['ledger']['operations'].append(copy.deepcopy(v['ledger']['operations'][0])),
            'incomplete_operation': lambda v: v['ledger']['operations'][0].update(state='uncertain'),
            'wrong_operation_fingerprint': lambda v: v['ledger']['operations'][0].update(input='0' * 64),
            'claim_fingerprint': lambda v: v['ledger']['claims'][0].update(fingerprint='0' * 64),
            'claim_assignment': lambda v: v['ledger']['claims'][0].update(assignment=v['ledger']['claims'][1]['assignment']),
            'accepted_agent': lambda v: v['ledger']['accepted_reports'][0].update(agent='foreign'),
            'coverage': lambda v: v['ledger']['claims'][2].update(coverage='0' * 64),
            'submissions': lambda v: v['ledger']['submissions'].pop(),
            'unknown_suffix': lambda v: v['hooks'].append(copy.deepcopy(v['hooks'][-1])),
        }
        for name, injure in injuries.items():
            with self.subTest(injury=name):
                value = copy.deepcopy(source); injure(value)
                with self.assertRaises((ValueError, KeyError, IndexError)):
                    cert.genuine_helper_replay(value)
        for injury in ('checkpoint_result', 'GH_body', 'GH_stdout', 'cohort_order'):
            value = copy.deepcopy(source)
            if injury == 'checkpoint_result':
                h = next(h for h in value['hooks'] if h['phase'] == 'validate_checkpoint')
                body = json.loads(value['cells'][h['request']]); body['checkpoint']['result']['output'] = {}
                raw = admission.canonical(body); key = cert.sha(raw); value['cells'][key] = raw.decode(); h['request'] = key
            elif injury == 'GH_body':
                gh = next(g for g in value['gh'] if json.loads(value['cells'][g['request']])['stdin'] is not None)
                body = json.loads(value['cells'][gh['request']]); body['stdin'] = '{}'
                raw = admission.canonical(body); key = cert.sha(raw); value['cells'][key] = raw.decode(); gh['request'] = key
            elif injury == 'GH_stdout':
                value['gh'][0]['stdout'] += 'changed'
            else:
                first, execute = value['hooks'][0], value['hooks'][2]
                self.assertEqual((first['phase'], first['action']), ('bindings', 1))
                self.assertEqual((execute['phase'], execute['action']), ('execute', 1))
                self.assertNotEqual(first, execute)
                value['hooks'][0], value['hooks'][2] = execute, first
            with self.subTest(injury=injury), self.assertRaises((ValueError, KeyError)):
                cert.genuine_helper_replay(value)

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

    def test_closed_parser_refuses_partial_failed_unknown_duplicate_or_cross_hook_GH(self):
        files = scripted_files(); hooks, gh = cert.parse(files)
        self.assertEqual((len(hooks), len(gh)), (500, 237))
        rows = files['journal.jsonl'].splitlines()
        for injury in ('partial', 'failed', 'unknown', 'duplicate', 'cross_hook', 'missing_response'):
            changed = copy.deepcopy(files); lines = list(rows)
            if injury == 'partial':
                changed['journal.jsonl'] = b'\n'.join(lines)[:-1]
            else:
                index = next(i for i, r in enumerate(lines) if json.loads(r)['kind'] == 'gh_response')
                row = json.loads(lines[index])
                if injury == 'failed': row['kind'] = 'failed'; row['data'] = {'error': 'ValueError'}
                elif injury == 'unknown': row['kind'] = 'invented'
                elif injury == 'duplicate': row['hook'] = 1
                elif injury == 'cross_hook': row['hook'] += 1
                elif injury == 'missing_response': row['kind'] = 'returned'; row['data'] = {'response': next(iter(changed))[0]}
                lines[index] = admission.canonical(row); changed['journal.jsonl'] = b'\n'.join(lines) + b'\n'
            with self.subTest(injury=injury), self.assertRaises((ValueError, KeyError)):
                cert.parse(changed)

    def test_partial_order_allows_only_two_preparation_stream_interleavings(self):
        frozen = cert.replay(); hooks = []
        action_ids = [format(i, '032x') for i in range(1, 17)]
        for h in frozen['hooks']:
            hooks.append({'request': {'request': {'phase': h['phase'], 'context': {'attempt_id': action_ids[h['action'] - 1]}}}})
        cert.schedule(hooks, action_ids, frozen['schedule_blocks'])
        position = 0
        block = next(b for b in frozen['schedule_blocks'] if b['kind'] == 'preparation_cohort')
        for b in frozen['schedule_blocks']:
            if b is block: break
            position += len(b['hooks'])
        allowed = copy.deepcopy(hooks)
        allowed[position:position + 4] = [hooks[position], hooks[position + 2], hooks[position + 1], hooks[position + 3]]
        cert.schedule(allowed, action_ids, frozen['schedule_blocks'])
        wrong = copy.deepcopy(hooks); wrong[position], wrong[position + 1] = wrong[position + 1], wrong[position]
        with self.assertRaisesRegex(ValueError, 'stream order'):
            cert.schedule(wrong, action_ids, frozen['schedule_blocks'])


class PhaseRetention(unittest.TestCase):
    def test_original_canonical_body_is_durable_before_any_phase_unlink(self):
        # Only the file/lifecycle seam receives SCRIPTED canonical bytes here;
        # no engine/native/acceptance rows or237 helper calls are constructed.
        value = self.component(); files = scripted_files(); self.populate(value, files)
        with patch.object(value, 'phase_end', return_value=value.deadline):
            record = value.capture_phase('stopped-canonical-body-control')
        proof = admission.canonical({'qualification': 'SCRIPTED lifecycle contract only', 'original_bytes': 'preserve exactly'})
        closure = {'bytes': 0, 'directory': str(value.base)}
        with patch.object(value, 'phase_end', return_value=value.deadline):
            value._record_certificate(proof, closure, record)
        path = value.evidence / 'phase-certificate.json'
        self.assertTrue(path.is_file(), 'original canonical body must be durable before any phase unlink')
        self.assertEqual(path.read_bytes(), proof)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o400)
        self.assertEqual(value.receipt['phase_certificate']['sha256'], cert.sha(proof))
        first = path.stat()
        with patch.object(value, 'phase_end', return_value=value.deadline):
            value._record_certificate(proof, closure, record)
        self.assertEqual((path.stat().st_dev, path.stat().st_ino), (first.st_dev, first.st_ino))
        value._stopped_phase_record = record; value._stopped_phase_ready = True
        # This lifecycle seam uses the already captured ten-second caller end.
        # The runtime's quarter-second observation guard is tested separately;
        # fsync scheduling must not turn its refusal into an ordering verdict.
        events = []; original_unlink = os.unlink
        phase_directories = {(p.stat().st_dev, p.stat().st_ino)
            for p in (value.phase_root, value.phase_root / 'cells')}
        unrelated = self.storage / 'unrelated-cleanup'; unrelated.write_bytes(b'unrelated')
        def unlink(name, *args, **kwargs):
            directory = kwargs.get('dir_fd')
            info = os.fstat(directory) if directory is not None else None
            if info is not None and (info.st_dev, info.st_ino) in phase_directories:
                self.assertEqual(value._read_certificate(proof), proof)
                events.append('phase-unlink')
            return original_unlink(name, *args, **kwargs)
        def finalizer(component):
            self.assertFalse(component.phase_root.exists())
            self.assertEqual(component._read_certificate(proof), proof)
            intent = json.loads((component.evidence / 'phase-disposition-intent.json').read_bytes())
            self.assertEqual(intent['certificate']['sha256'], cert.sha(proof))
            self.assertEqual(intent['certificate']['path'], str(path))
            events.append('original-GH-finalizer')
            unrelated.unlink()
        with patch.object(value, 'phase_end', return_value=value.deadline), \
                patch('os.unlink', side_effect=unlink), patch.object(WitnessBoundary, 'finalize_witness', finalizer):
            value.finalize_witness()
        self.assertIsNone(value.preserve_reason, value.receipt)
        self.assertEqual(events.count('phase-unlink'), len(files))
        self.assertEqual(events[-1], 'original-GH-finalizer')
        self.assertFalse(unrelated.exists())
        self.assertEqual(path.read_bytes(), proof)
        self.assertTrue(value.base.exists(), 'portable parent callout cannot release the actual base')

    def test_expired_disposition_preserves_certificate_and_phase_without_finalizing(self):
        value = self.component(); files = scripted_files(); self.populate(value, files)
        with patch.object(value, 'phase_end', return_value=value.deadline):
            record = value.capture_phase('stopped-before-disposition-deadline')
        proof = admission.canonical({'qualification': 'SCRIPTED expired lifecycle seam'})
        with patch.object(value, 'phase_end', return_value=value.deadline):
            value._record_certificate(proof, {'bytes': 0, 'directory': str(value.base)}, record)
        value._stopped_phase_record = record; value._stopped_phase_ready = True
        value.deadline = time.monotonic() - 1
        with patch.object(WitnessBoundary, 'finalize_witness') as original, \
                patch('os.unlink') as unlink:
            value.finalize_witness()
        original.assert_not_called(); unlink.assert_not_called()
        self.assertEqual(value.preserve_reason, 'deadline-exhausted')
        self.assertEqual(value._read_certificate(proof), proof)
        self.assertTrue(value.phase_root.exists()); self.assertTrue(value.base.exists())
        self.assertFalse(value.eligible)

    def test_certificate_body_mutations_and_storage_failure_preserve_base(self):
        proof = admission.canonical({'qualification': 'SCRIPTED file contract only'})
        for injury in ('missing', 'bytes', 'inode', 'symlink', 'hardlink', 'mode', 'parent'):
            with self.subTest(injury=injury):
                value = self.component(); self.populate(value, scripted_files())
                # Positive raw/certificate setup precedes the deliberate injury.
                # The expiry/storage controls below keep the production phase cap.
                with patch.object(value, 'phase_end', return_value=value.deadline):
                    record = value.capture_phase('stopped-before-certificate-injury')
                    value._record_certificate(proof, {'bytes': 0, 'directory': str(value.base)}, record)
                value._stopped_phase_record = record; value._stopped_phase_ready = True
                path = value.evidence / 'phase-certificate.json'
                if injury == 'missing': path.unlink()
                elif injury == 'bytes': path.chmod(0o600); path.write_bytes(proof.replace(b'SCRIPTED', b'ALTERED!')); path.chmod(0o400)
                elif injury in ('inode', 'symlink', 'hardlink'):
                    other = value.evidence / 'other-body'; other.write_bytes(proof); other.chmod(0o400)
                    path.unlink()
                    if injury == 'inode': other.replace(path)
                    elif injury == 'symlink': path.symlink_to(other)
                    else: os.link(other, path)
                elif injury == 'mode': path.chmod(0o600)
                else:
                    parent = value.evidence; moved = parent.with_name(parent.name + '-moved')
                    parent.rename(moved); parent.symlink_to(moved)
                with patch.object(WitnessBoundary, 'finalize_witness') as original:
                    value.finalize_witness(); original.assert_not_called()
                self.assertTrue(value.phase_root.exists()); self.assertTrue(value.base.exists()); self.assertFalse(value.eligible)
        for injury in ('fsync', 'readback', 'deadline'):
            value = self.component(); primary = RuntimeError('original primary')
            closure = {'bytes': 0, 'directory': str(value.base)}; record = {'bytes': 1}
            if injury == 'fsync': context = patch('os.fsync', side_effect=OSError('certificate fsync failure'))
            elif injury == 'readback': context = patch.object(value, '_evidence_read', side_effect=OSError('certificate readback failure'))
            else:
                value.deadline = time.monotonic() - 1
                context = patch.object(value, 'immutable', wraps=value.immutable)
            try:
                raise primary
            except RuntimeError as observed:
                with context, self.assertRaises((OSError, TimeoutError, ValueError)):
                    value._record_certificate(proof, closure, record)
                self.assertIs(observed, primary)
            self.assertTrue(value.base.exists()); self.assertFalse(value.eligible)
        value = self.component()
        with patch.object(value, 'phase_end', return_value=value.deadline):
            value._record_certificate(proof, {'bytes': 0, 'directory': str(value.base)}, {'bytes': 1})
        with self.assertRaises(ValueError):
            value._record_certificate(admission.canonical({'different': 'reentry'}),
                {'bytes': 0, 'directory': str(value.base)}, {'bytes': 1})
        self.assertTrue(value.base.exists()); self.assertFalse(value.eligible)

    def test_actual_stopped_hook_rechecks_full_canonical_body(self):
        value = self.component(); self.populate(value, scripted_files())
        with patch.object(value, 'phase_end', return_value=value.deadline):
            record = value.capture_phase('earlier-complete-schema-proof')
        proof = admission.canonical({'qualification': 'SCRIPTED stopped storage seam only'})
        closure = {'bytes': 0, 'directory': str(value.base)}
        with patch.object(value, 'phase_end', return_value=value.deadline):
            value._record_certificate(proof, closure, record)
        value._phase_barrier = {'qualification': 'SCRIPTED stopped barrier callout'}
        value._phase_expected = {'qualification': 'SCRIPTED verifier callout only'}
        value.cleanup_end = value.stopped_end = time.monotonic() + 5
        path = value.evidence / 'phase-certificate.json'
        path.chmod(0o600); path.write_bytes(proof.replace(b'SCRIPTED', b'ALTERED!')); path.chmod(0o400)
        # Exercise the actual stopped hook and body readback, isolating only
        # unchanged original parent/engine semantic ports. No accepted SQL.
        # Retain both original caller and stopped-capture ends while reaching
        # the intended altered-body refusal, rather than timing out its raw setup.
        with patch.object(value, 'phase_end', return_value=min(value.deadline, value.stopped_end, value.cleanup_end)), \
                patch.object(WitnessBoundary, 'capture_stable', return_value=closure), \
                patch.object(value, '_stopped_barrier', return_value=value._phase_barrier), \
                patch.object(value, '_captured_files', return_value={}), \
                patch.object(cert, 'validate', return_value=proof), self.assertRaises(ValueError):
            value.capture_stable('body-changed-after-terminal')
        self.assertFalse(value._stopped_phase_ready); self.assertFalse(value.eligible)
        self.assertTrue(value.base.exists()); self.assertTrue(value.phase_root.exists())
        self.assertIn('stopped-phase-certificate-unproven', value.preserve_reason)

    def test_actual_certificate_bytes_and_metadata_consume_original_budget(self):
        value = self.component(); proof = admission.canonical({'qualification': 'SCRIPTED budget contract'})
        closure = {'bytes': 0, 'directory': str(value.base)}
        with patch.object(value, 'phase_end', return_value=value.deadline):
            value._record_certificate(proof, closure, {'bytes': 1})
        retained = value._phase_certificate_record
        cost = len(proof) + len(admission.canonical(retained))
        self.assertEqual(retained['bytes'], len(proof))
        value._aggregate(closure, {'bytes': cert.PHASE_BYTES - cost})
        with self.assertRaises(ValueError): value._aggregate(closure, {'bytes': cert.PHASE_BYTES - cost + 1})
        # Both exact4MiB sides reach exact8MiB. One extra real metadata byte
        # cannot be hidden in an uncharged certificate field.
        legacy = {'bytes': 0, 'directory': str(value.base)}
        for _ in range(4): legacy['bytes'] = cert.PHASE_BYTES - len(admission.canonical(legacy))
        self.assertEqual(legacy['bytes'] + len(admission.canonical(legacy)), cert.PHASE_BYTES)
        value._aggregate(legacy, {'bytes': cert.PHASE_BYTES - cost})
        with self.assertRaises(ValueError): value._aggregate(legacy, {'bytes': cert.PHASE_BYTES - cost + 1})
        self.assertEqual((cert.MAX_CELLS, cert.MAX_ROWS, cert.PHASE_BYTES, cert.TOTAL_BYTES),
            (128, 2048, 4 << 20, 8 << 20))

    def test_static_binding_and_actual_original_stager_bytes_are_closed(self):
        binding = phase.runtime_contract()
        # Invert only the JSON validator and session construction changes and
        # their derived closure before applying the historical oracle below.
        prior = copy.deepcopy(binding)
        updates = {
            'host/cf_workflows/installed_selected_state.py': (
                ('2d2dd0958488be08698172000d5829602d7cdec3d9373d3c673af57f64e8507e', 47149),
                ('b857b34f9e0ad15b81b3cb12d4c8a7a8fcd414d209471ee36de138c7ca317af4', 46322)),
            'workflows/helpers/prfix/runtime_controls.py': (
                ('39d52faa0ac0a9b98396d9ad2f03eef6fd909b7bf7799b626f283884570aeb53', 28025),
                ('9fd1581cc2f910e46d335b2adc29a156ada9c8872038b846f797b62a5c866717', 26741)),
            'host/cf_workflows/source-installation.json': (
                ('2cfbfee6fce049f8762ba136e76478a66b7b05a086fa8836d59c77ecd19f3a85', 74442),
                ('4335a01b97fd104071dce1b5dbfa0ef89d58c34bfa203fd37274f7c8b2f70340', 74442)),
        }
        for name, (current, previous) in updates.items():
            self.assertEqual(binding['staged_source']['files'][name],
                {'sha256': current[0], 'bytes': current[1], 'executable': False})
            prior['staged_source']['files'][name] = {
                'sha256': previous[0], 'bytes': previous[1], 'executable': False}
        self.assertEqual((binding['staged_source']['closure_bytes'], binding['staged_source']['closure_sha256']),
            (29631, 'a6dcb1cd6a562c90cecc4749f539bcc5fcc4321689b555e0bc12eb3d8785ed31'))
        prior['staged_source']['closure_sha256'] = '58fcd92ade83044a8f801c0e2dbf3d9536e030fb6cafe159635c21853dad4050'
        self.assertEqual(cert.sha(admission.canonical(prior)),
            '821526f824970294bfbed7e2ee66889cd5309c599967976e3099f5751328bc32')
        # This current-source projection is expected DATA, never an engine
        # execution result. Its exact inverse preserves the whole original
        # 259-file binding, including unchanged engine/image identities.
        projection = prior['staged_source']
        changes = {
            'host/cf_workflows/source-installation.json': (
                ('4335a01b97fd104071dce1b5dbfa0ef89d58c34bfa203fd37274f7c8b2f70340', 74442),
                ('d82166ed6b41ed96838e7f80fd357127608fa7ff7e9d53526a661d1232e7ec45', 73680)),
            'workflows/helpers/prfix/app.py': (
                ('1a3af4fdf33ea028cd6f8d32cb5c30720e51dbc7351f06f458547cd7817eccb2', 93044),
                ('5ed5cfdf0652ddf147a4a0dd2f61e49f9e7b73fabaff23c786f158396037649b', 92819)),
            'workflows/helpers/prfix/selected_applied.py': (
                ('6d11bf89ef596018d74e4a43862f51c2eeec0e7b0e7b79de0f96db6ccd198478', 23816),
                None),
            'workflows/helpers/prfix/selected_applied_data.py': (
                ('566e5fab4aa34c16a6abeb015f61911bacba9a99c282547bf3daf467c5117e8a', 13990),
                None),
            'workflows/helpers/prfix/selected_applied_evidence.py': (
                ('60d9c3d652360b70adfc5b7ce61930f00963c22a9c1a67ef7e6ca9a422f509f8', 7844),
                None),
            'workflows/helpers/prfix/selected_claim.py': (
                ('451e3753c9620d5b6244cc4f4220051c4f7312b2fe1a476849641fac09e05e32', 18124),
                ('d0ba0604fdb802c22b6f6b6fccb920be5efd513bd14ba75b44fb1ff54b8c1afa', 16157)),
            'workflows/helpers/prfix/selected_current_claim.py': (
                ('1d1bd7232cb534473dd0a9accba0990d51d49fac6fbe9d8c8d6d01bee890420b', 1945),
                None),
            'workflows/helpers/prfix/selected_current_mounted_inputs.py': (
                ('b16be63fe3f1f76c1a5b32f1999e7b744fda7e20152667236fc7c95302a2f1dc', 1719),
                None),
            'workflows/helpers/prfix/selected_mounted_inputs.py': (
                ('f79c854adbcd95f5b3a36b1ba5d72b9cc3481cc0dcf62c21f66df251ce7611a8', 8881),
                ('aaf33b2b6bad9907eeb67efbab2d32654af9775a3eb6e8840ad9eb5b1c1182a2', 7824)),
            'workflows/helpers/prfix/selected_native_accept_source.py': (
                ('6be35d78f302ed487eb7ebadf2ed58b050de22f321951ec4d5dce6a7aa0e8e0b', 6939),
                None),
            'workflows/helpers/prfix/selected_runtime.py': (
                ('f52e315d9764c1fc78346eedc708cda90edd1a8a832b04fb3cfd045574e2e19d', 16712),
                ('79b15443d1ab1074fa6cb51d20406e39c57f57bf92add32a7eca715767cbcbc6', 15164)),
        }
        historical = copy.deepcopy(prior)
        for name, (current, previous) in changes.items():
            self.assertEqual(projection['files'][name], {'sha256': current[0],
                'bytes': current[1], 'executable': False})
            if previous is None:
                del historical['staged_source']['files'][name]
            else:
                historical['staged_source']['files'][name] = {'sha256': previous[0],
                    'bytes': previous[1], 'executable': False}
        self.assertEqual((projection['closure_bytes'], projection['closure_sha256']), (29631,
            '58fcd92ade83044a8f801c0e2dbf3d9536e030fb6cafe159635c21853dad4050'))
        historical['staged_source']['closure_bytes'] = 28869
        historical['staged_source']['closure_sha256'] = '84f627d883ae09ac12c218f6002e9d9993de460692308c86be2130fdf8cff12e'
        self.assertEqual(len(historical['staged_source']['files']), 259)
        self.assertEqual(cert.sha(admission.canonical(historical)),
            '030b930860be929cb4a7256ea84347f3ccf0328ff4f6013b4f3fa2a350073a20')
        self.assertEqual(len(binding['staged_source']['files']), 265)
        self.assertIsNone(contract()['native_plan_identity']); self.assertIsNone(contract()['distribution_identity'])
        for value in (True, {}, {**binding, 'unknown': True}):
            with self.subTest(shape=value), self.assertRaises(ValueError): phase.runtime_contract(value)
        for domain in ('engine', 'image', 'staged_source'):
            changed = copy.deepcopy(binding); changed[domain] = {'SCRIPTED-injury': True}
            with self.subTest(domain=domain), self.assertRaises(ValueError): phase.runtime_contract(changed)
        staged = fixture.stage(self.storage / 'actual-original-staged')
        self.assertEqual(phase.checked_staged_source(staged), staged)
        selected = ['workflows/helpers/action.py', 'workflows/helpers/fixture_phase_capture.py',
            'host/cf_workflows/package.py', 'closure.json']
        for ordinal, name in enumerate(selected):
            destination = self.storage / ('staged-byte-injury-' + str(ordinal)); shutil.copytree(staged, destination)
            path = destination / name; path.write_bytes(path.read_bytes() + b'changed')
            with self.subTest(name=name), self.assertRaises(ValueError): phase.checked_staged_source(destination)
        for injury in ('extra', 'directory', 'missing', 'mode', 'symlink', 'hardlink'):
            destination = self.storage / ('staged-' + injury); shutil.copytree(staged, destination)
            path = destination / 'workflows/helpers/action.py'
            if injury == 'extra': (destination / 'unknown').write_bytes(b'x')
            elif injury == 'directory': (destination / 'unknown-directory').mkdir()
            elif injury == 'missing': path.unlink()
            elif injury == 'mode': path.chmod(0o755)
            else:
                original = destination / 'other'; original.write_bytes(path.read_bytes()); path.unlink()
                if injury == 'symlink': path.symlink_to(original)
                else: os.link(original, path)
            with self.subTest(injury=injury), self.assertRaises(ValueError): phase.checked_staged_source(destination)
        expected = {'CF_PLAN_ENGINE': binding['engine']['CLI'], 'CF_F03F_BUNDLE': binding['engine']['bundle']}
        # The genuine artifact-positive read has its own mandatory component selector.
        with patch.dict(os.environ, {**expected, 'CF_PLAN_ENGINE': '/SCRIPTED-wrong-cli'}), self.assertRaises(ValueError):
            phase.runtime_binding()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='phase-retention-portable-')
        self.addCleanup(temporary.cleanup)
        self.storage = Path(temporary.name).resolve(); self.storage.chmod(0o700)

    def component(self):
        value = AuthenticatedAddressCodex.__new__(AuthenticatedAddressCodex)
        value.base = self.storage / ('base-' + str(len(list(self.storage.iterdir())))); value.base.mkdir(mode=0o700)
        value.evidence = self.storage / ('evidence-' + str(len(list(self.storage.iterdir())))); value.evidence.mkdir(mode=0o700)
        value.base_identity = witness_identity(value.base.stat()); value.evidence_identity = witness_identity(value.evidence.stat())
        value.namespace = value.base / 'namespace'; value.namespace.mkdir(mode=0o700)
        value.phase_root = fixture.reserve(value.namespace)
        value.phase_reserved = value._phase_inventory(reserve=True); value.phase_captures = []
        value.deadline = time.monotonic() + 10; value.cleanup_end = value.stopped_end = None
        value.receipt = {}; value.preserve_reason = None; value.eligible = False; value.case = self
        value._phase_barrier = value._phase_expected = value._phase_certificate = None
        value._stopped_phase_ready = False
        return value

    def populate(self, component, files):
        for name, raw in files.items():
            path = component.phase_root / name
            if path.exists(): path.write_bytes(raw)
            else: path.write_bytes(raw); path.chmod(0o600)

    def test_malformed_partial_and_changed_cell_raw_retained_before_refusal(self):
        for injury in ('partial', 'cell_hash'):
            value = self.component(); files = scripted_files()
            if injury == 'partial': files['journal.jsonl'] = b'actual incomplete raw\n'
            else:
                key = next(k for k in files if k.startswith('cells/')); files[key] = b'changed raw'
            self.populate(value, files)
            # Raw retention is positive; semantic rejection happens after capture.
            with patch.object(value, 'phase_end', return_value=value.deadline):
                record = value.capture_phase('live-malformed')
            self.assertEqual(record['status'], 'captured', record)
            retained = value._phase_files(record); self.assertEqual(retained, files)
            with self.assertRaises((ValueError, json.JSONDecodeError, KeyError)):
                cert.parse(retained)
            self.assertTrue(value.base.exists())

    def test_same_size_swap_links_mode_unknown_entries_and_parent_replacement_refuse(self):
        for injury in ('journal_inode', 'cell_symlink', 'cell_hardlink', 'mode', 'unknown', 'parent_symlink'):
            with self.subTest(injury=injury):
                value = self.component(); files = scripted_files(); self.populate(value, files)
                if injury == 'journal_inode':
                    path = value.phase_root / 'journal.jsonl'; other = value.base / 'replacement'
                    other.write_bytes(path.read_bytes()); other.chmod(0o600); other.replace(path)
                elif injury.startswith('cell_'):
                    path = value.phase_root / next(k for k in files if k.startswith('cells/'))
                    other = value.base / 'cell'; other.write_bytes(path.read_bytes()); other.chmod(0o600)
                    path.unlink()
                    if injury == 'cell_symlink': path.symlink_to(other)
                    else: os.link(other, path)
                elif injury == 'mode': (value.phase_root / 'journal.jsonl').chmod(0o644)
                elif injury == 'unknown': (value.phase_root / 'unknown').write_bytes(b'raw')
                else:
                    parent = value.phase_root.parent; moved = parent.with_name('moved')
                    parent.rename(moved); parent.symlink_to(moved)
                record = value.capture_phase(injury)
                self.assertEqual(record['status'], 'error'); self.assertTrue(value.base.exists()); self.assertFalse(value.eligible)

    def test_pack_roundtrip_corruption_offset_duplicate_trailing_and_byte_caps(self):
        files = scripted_files(); packed = cert.pack(files)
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
        value = self.component()
        for legacy, phase in ((4 << 20, 1), (1, (4 << 20) + 1), (8 << 20, 1)):
            with self.subTest(legacy=legacy, phase=phase), self.assertRaises(ValueError):
                value._aggregate({'bytes': legacy, 'directory': str(value.base)}, {'bytes': phase})

    def test_lock_deadline_snapshot16_and_storage_failures_preserve_primary_and_base(self):
        value = self.component(); lock = (value.phase_root / 'lock').open('rb')
        self.addCleanup(lock.close); fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        value.deadline = time.monotonic() + .02
        record = value.capture_phase('locked'); self.assertEqual(record['status'], 'error'); self.assertTrue(value.base.exists())
        value = self.component(); value.phase_captures = [{}] * 16
        self.assertEqual(value.capture_phase('overflow')['status'], 'error')
        for failure in ('receipt', 'fsync'):
            value = self.component(); primary = RuntimeError('original primary')
            if failure == 'receipt':
                original = value.immutable
                def immutable(name, raw):
                    if name.endswith('.json'): raise OSError('receipt storage failure')
                    return original(name, raw)
                context = patch.object(value, 'immutable', immutable)
            else: context = patch('os.fsync', side_effect=OSError('fsync failure'))
            with context:
                try:
                    raise primary
                except RuntimeError as observed:
                    value.capture_phase('failure')
                    self.assertIs(observed, primary)
            self.assertTrue(value.base.exists()); self.assertFalse(value.eligible)

    def test_actual_mixin_hooks_delegate_and_collector_patch_restores_on_primary(self):
        value = self.component(); calls = []
        # This positive delegation check retains the captured ten-second end;
        # short observation expiry has its own refusal tests, not this hook test.
        with patch.object(value, 'phase_end', return_value=value.deadline), \
                patch.object(WitnessBoundary, 'capture_materials', lambda self, label: calls.append(label) or 'original'):
            self.assertEqual(value.capture_materials('live'), 'original')
        self.assertEqual(calls, ['live']); self.assertEqual(value.phase_captures[0]['status'], 'captured')
        prior_address, prior_feedback = address.Closure, feedback.Closure
        primary = RuntimeError('original terminal assertion')
        with patch.object(address.AddressCodexTerminal, 'terminal_evidence', side_effect=primary) as original:
            with self.assertRaises(RuntimeError) as result: value.terminal_evidence('terminal', 'SCRIPTED')
            self.assertIs(result.exception, primary); original.assert_called_once_with(value, 'terminal', 'SCRIPTED')
        self.assertIs(address.Closure, prior_address); self.assertIs(feedback.Closure, prior_feedback)
        self.assertNotEqual(address.Closure, FixedAddressClosure)

    def test_stopped_changed_raw_refuses_disposition_and_keeps_durable_prior_pack(self):
        value = self.component(); self.populate(value, scripted_files())
        with patch.object(value, 'phase_end', return_value=value.deadline):
            record = value.capture_phase('accepted-earlier-raw')
        proof = admission.canonical({'qualification': 'SCRIPTED earlier stopped raw'})
        with patch.object(value, 'phase_end', return_value=value.deadline):
            value._record_certificate(proof, {'bytes': 0, 'directory': str(value.base)}, record)
        value._stopped_phase_record = record; value._stopped_phase_ready = True
        path = value.phase_root / 'journal.jsonl'; raw = path.read_bytes(); path.write_bytes(raw.replace(b'pending', b'changed', 1))
        value.finalize_witness()
        self.assertTrue(value.base.exists()); self.assertTrue(value.phase_root.exists()); self.assertFalse(value.eligible)
        self.assertTrue(Path(record['pack']).exists()); self.assertIn('phase-disposition', value.preserve_reason)

    def test_valid_owned_disposition_happens_before_original_GH_finalizer(self):
        value = self.component(); self.populate(value, scripted_files())
        with patch.object(value, 'phase_end', return_value=value.deadline):
            record = value.capture_phase('stopped-raw')
        proof = admission.canonical({'qualification': 'SCRIPTED valid original parent callout'})
        with patch.object(value, 'phase_end', return_value=value.deadline):
            value._record_certificate(proof, {'bytes': 0, 'directory': str(value.base)}, record)
        value._stopped_phase_record = record; value._stopped_phase_ready = True
        events = []
        def finalizer(component):
            self.assertFalse(component.phase_root.exists()); events.append('original-GH-finalizer')
        with patch.object(value, 'phase_end', return_value=value.deadline), \
                patch.object(WitnessBoundary, 'finalize_witness', finalizer):
            value.finalize_witness()
        self.assertIsNone(value.preserve_reason, value.receipt)
        self.assertEqual(events, ['original-GH-finalizer']); self.assertTrue((value.evidence / 'phase-disposition.json').exists())
        self.assertTrue(value.base.exists(), 'portable callout never grants actual base deletion')

    def test_original_method_origins_alarm_assertions_default156_and_source_caps(self):
        value = contract()
        # This is the only coupled source check: its consumed RuntimeFixture
        # hash changed. No generated package, engine or helper is executed.
        fixture.checked()
        derived = fixture.derive(self.storage / 'derived-source')
        self.assertTrue((derived / fixture.OBSERVER).is_file())
        self.assertEqual((derived / fixture.HELPER).read_bytes().count(fixture.INSERT), 1)
        for kind, parent in ((AuthenticatedAddressCodex, AddressImageCodexTerminal),
                             (AuthenticatedAddressClaude, AddressImageClaudeTerminal)):
            self.assertTrue(issubclass(kind, parent))
            for name in ('prepare', 'execute', 'finish', 'start_original', 'terminal_result', 'prepare_provider', 'image_prerequisite'):
                self.assertIs(getattr(kind, name), getattr(parent, name))
            self.assertIs(kind.start_original, ReadCodexTerminal.start_original)
            self.assertIs(kind.repository_state, address.AddressCodexTerminal.repository_state)
        self.assertEqual(AuthenticatedAddressClaude.host_target, 'claude')
        self.assertEqual(AuthenticatedAddressCodex.host_target, 'codex')
        self.assertNotIn('execute', PhaseEvidence.__dict__); self.assertNotIn('finish', PhaseEvidence.__dict__)
        original = inspect.getsource(ReadCodexTerminal.execute)
        for text in ("dispatch_public('lookup-only-terminal-reentry')", "self.terminal_evidence('reentry-proof', run_id), before"):
            self.assertIn(text, original)
        self.assertEqual((cert.PHASE_BYTES, cert.TOTAL_BYTES, cert.MAX_CELLS, cert.MAX_ROWS), (4 << 20, 8 << 20, 128, 2048))
        self.assertEqual(phase.runtime_contract(), value['runtime_binding'])
        self.assertIsNone(value['native_plan_identity']); self.assertIsNone(value['distribution_identity'])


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
