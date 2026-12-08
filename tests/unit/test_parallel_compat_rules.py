"""Closed address codec and branch-order rules over literal in-memory transcripts."""
from copy import deepcopy
import itertools
import json
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission
from tests import public_entry_address_phase_certificate as cert
from tests import test_public_entry_address_image as image
from tests.ci_grant_witness import closed_schedule
from tests.fixtures.public_entry_address_phase import fixture_phase_capture as observer


STARTS = [0,7,16,25,32,41,50,59,66,75,84,91,100,109,118,127,136,145,154,161,170,179,188,195,204,213,220,229]
QUERY = {'query': 'unit linked issues', 'variables': {'number': 17}}
RESULT = {'data': {'result': 'unit linked issue response'}}


def transcript():
    """Explicit finite port records, independent of the frozen replay files."""
    commands = cert.commands()
    world = {'get': {argv[5]: {'route': argv[5]} for argv in commands[:-1] if argv[4] == 'GET'},
        'decision_issues_graphql': {'input': deepcopy(QUERY), 'result': deepcopy(RESULT)},
        'graphql': {'input': {'query': 'a different query'}, 'result': {}}, 'logs': {}}
    rows = []
    for index, argv in enumerate(commands):
        request = {'argv': ['gh', *argv], 'stdin': admission.canonical(QUERY).decode() if argv[4] == 'POST' else None}
        row = {'ordinal': index + 1, 'request': request}
        if index == 236:
            row['error'] = {'type': 'CommandFailed', 'code': 73, 'stdout': 'unused-empty-cell',
                           'stderr': 'not retained by original capture.run'}
        elif argv[4] == 'POST':
            row['stdout'] = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n' + admission.canonical(RESULT) + b'\n'
        else:
            row['stdout'] = admission.canonical({'route': argv[5]}) + b'\n'
        rows.append(row)
    return world, rows


def memory_files(*, interleaved=False):
    _, gh = transcript()
    files = {'lock': b'', 'budget.json': admission.canonical({
        'version': 1, 'phase_bytes': 4 << 20, 'legacy_bytes': 4 << 20,
        'aggregate_bytes': 8 << 20, 'rows': 2048, 'cells': 128})}
    rows = []
    def body(raw):
        ident = cert.sha(raw)
        files['cells/' + ident] = raw
        return ident
    def append(hook, kind, data):
        rows.append({'version': 1, 'hook': hook, 'kind': kind, 'data': data})
    request = body(admission.canonical({'request': 'literal helper request'}))
    identity = body(admission.canonical({'identity': 'literal codec input'}))
    response = body(admission.canonical({'response': 'literal helper response'}))
    for hook in range(1, 501):
        append(hook, 'pending', {'request': request})
        append(hook, 'authenticated', {'request': request, 'identity': identity})
        if hook == 1:
            for item in gh:
                append(hook, 'gh_request', {'ordinal': item['ordinal'],
                    'request': body(admission.canonical(item['request']))})
                if 'stdout' in item:
                    append(hook, 'gh_response', {'ordinal': item['ordinal'], 'stdout': body(item['stdout'])})
                else:
                    append(hook, 'gh_response', {'ordinal': item['ordinal'],
                        'error': {**item['error'], 'stdout': body(b'')}})
        append(hook, 'returned', {'response': response})
    if interleaved:
        chosen = [row for row in rows if row['kind'] in ('gh_request', 'gh_response')
                  and row['data']['ordinal'] in (3, 4, 5, 6)]
        position = rows.index(chosen[0])
        rows = [row for row in rows if row not in chosen]
        rows[position:position] = [row for row in chosen if row['kind'] == 'gh_request'] + [
            row for row in reversed(chosen) if row['kind'] == 'gh_response']
    files['journal.jsonl'] = b''.join(admission.canonical(row) + b'\n' for row in rows)
    return files


def physical_hooks(rows):
    action_ids = ['unit-physical-action-' + str(i) for i in range(1, 17)]
    frozen = {'hooks': [], 'gh': [], 'cells': {}}
    projected = []
    for index in range(500):
        action = index % 16
        start, end = min(index, 237), min(index + 1, 237)
        phase = ('bindings', 'execute', 'validate_checkpoint')[index % 3]
        frozen['hooks'].append({'action': action + 1, 'phase': phase, 'GH_start': start, 'GH_end': end})
        projected.append({'request': {'request': {'phase': phase,
            'context': {'attempt_id': action_ids[action]}}}, 'GH_start': start, 'GH_end': end})
    for row in rows:
        raw = admission.canonical(row['request'])
        ref = cert.sha(raw)
        frozen['cells'][ref] = raw.decode()
        source = {'request': ref}
        if 'stdout' in row:
            source['stdout'] = row['stdout'].decode()
        frozen['gh'].append(source)
    return projected, action_ids, frozen


class ParallelCompatibilityRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('parallel compatibility rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        world, _ = transcript()
        port = patch.object(image, 'WORLD', world)
        port.start()
        self.addCleanup(port.stop)

    def test_same_complete_codec_pairs_out_of_order_responses_without_raw_rewrite(self):
        original = memory_files()
        files = memory_files(interleaved=True)
        before = deepcopy(files)
        hooks, gh = cert.parse(files)
        self.assertEqual((len(hooks), len(gh)), (500, 237))
        self.assertEqual((hooks, gh), cert.parse(original))
        self.assertEqual(files, before)
        self.assertNotEqual(files['journal.jsonl'], original['journal.jsonl'])
        self.assertEqual(len(files['journal.jsonl'].splitlines()), 1974)
        self.assertEqual(set(files), set(original))

    def test_fixed237language_full_responses_brackets_and_pending_injuries(self):
        commands = cert.commands()
        schedule = cert.witness_schedule()
        self.assertEqual([s['capture']['prefix'][0] for s in schedule if 'capture' in s], STARTS)
        self.assertEqual(len(commands), 237)
        _, rows = transcript()
        cert.finite_gh(rows)
        for start in STARTS:
            for permutation in itertools.permutations(range(start + 2, start + 6)):
                order = list(range(237)); order[start + 2:start + 6] = permutation
                changed = [rows[i] for i in order]
                closed_schedule([commands[i] for i in order], list(commands), schedule)
                cert.finite_gh(changed)
            for a, b in ((start, start + 1), (start + 5, start + 6)):
                changed = list(commands); changed[a], changed[b] = changed[b], changed[a]
                with self.assertRaises(ValueError):
                    closed_schedule(changed, list(commands), schedule)
        changed = deepcopy(rows); changed[2]['stdout'] = b'foreign response'
        with self.assertRaises(ValueError):
            cert.finite_gh(changed)

    def test_pending_response_ordinal_hook_and_completion_shapes_refuse(self):
        base = memory_files(interleaved=True)
        parsed = [json.loads(row) for row in base['journal.jsonl'].splitlines()]
        index = next(i for i, row in enumerate(parsed)
                     if row['kind'] == 'gh_response' and row['data']['ordinal'] == 6)
        injuries = []
        for ordinal in (False, True, 0, -1, 238, 3):
            changed = deepcopy(parsed); changed[index]['data']['ordinal'] = ordinal; injuries.append(changed)
        changed = deepcopy(parsed); changed[index]['hook'] += 1; injuries.append(changed)
        changed = deepcopy(parsed); changed[index]['kind'] = 'returned'
        changed[index]['data'] = {'response': parsed[-1]['data']['response']}; injuries.append(changed)
        for injury, changed in enumerate(injuries):
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                cert.parse({**base, 'journal.jsonl': b''.join(admission.canonical(row) + b'\n' for row in changed)})

    def test_actual_full_typed_replay_and_physical_hook_spans_accept_only_fixed_epochs(self):
        _, rows = transcript()
        projected, action_ids, frozen = physical_hooks(rows)
        order = [0, 1, 5, 4, 3, 2, 6, *range(7, 237)]
        changed = [deepcopy(rows[i]) for i in order]
        for index, row in enumerate(changed):
            row['ordinal'] = index + 1
        cert.gh_evidence(projected, changed, action_ids, frozen)
        injury = deepcopy(changed); injury[2]['stdout'] = b'foreign complete response'
        with self.assertRaises(ValueError):
            cert.gh_evidence(projected, injury, action_ids, frozen)
        injury = deepcopy(projected); injury[0]['GH_end'] -= 1
        with self.assertRaisesRegex(ValueError, 'GH span differs'):
            cert.gh_evidence(injury, changed, action_ids, frozen)

    def test_physical_identity_ordinal_and_full_typed_response_are_exact(self):
        _, rows = transcript()
        projected, action_ids, frozen = physical_hooks(rows)
        cert.gh_evidence(projected, rows, action_ids, frozen)
        for injury in ('action', 'ordinal', 'extra', 'source-response'):
            hooks, gh, source = deepcopy(projected), deepcopy(rows), deepcopy(frozen)
            if injury == 'action': hooks[0]['request']['request']['context']['attempt_id'] = action_ids[1]
            elif injury == 'ordinal': gh[0]['ordinal'] = 2
            elif injury == 'extra': gh[0]['extra'] = True
            else: source['gh'][0]['stdout'] = 'foreign frozen response'
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                cert.gh_evidence(hooks, gh, action_ids, source)

    def test_transaction_deadline_release_and_original_primary_preservation(self):
        journal = SimpleNamespace(thread_lock=threading.Lock(), deadline=time.monotonic() + 10)
        with observer.Journal.transaction(journal):
            self.assertTrue(journal.thread_lock.locked())
        self.assertFalse(journal.thread_lock.locked())
        journal.thread_lock.acquire()
        journal.deadline = time.monotonic() + .001
        try:
            with self.assertRaises(observer.Refused):
                with observer.Journal.transaction(journal):
                    self.fail('expired lock acquired')
        finally:
            journal.thread_lock.release()
        journal.deadline = time.monotonic() - 1
        with self.assertRaises(observer.Refused):
            with observer.Journal.transaction(journal):
                self.fail('expired transaction entered')
        self.assertFalse(journal.thread_lock.locked())
        journal.deadline = 2
        with patch.object(observer.time, 'monotonic', side_effect=(1, 3)), self.assertRaises(observer.Refused):
            with observer.Journal.transaction(journal):
                self.fail('lock acquired after original deadline')
        self.assertFalse(journal.thread_lock.locked())
        journal.deadline = time.monotonic() + 10
        with self.assertRaisesRegex(RuntimeError, '^primary$'):
            with observer.Journal.transaction(journal):
                raise RuntimeError('primary')
        self.assertFalse(journal.thread_lock.locked())
