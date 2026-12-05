"""Closed CI scheduling contracts; all ports are engine-free unit fixtures."""
from copy import deepcopy
import itertools
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import dk_pr_fix  # original checked-in helper path setup, no runtime
from cf_workflows import admission
from prfix.core import STATE_ENV, state_directory
from tests import public_entry_ci_fixture as ci
from tests.ci_grant_witness import WitnessBoundary
from tests.public_entry_ci_component import CIRuntimeBoundary
from tests.test_ci_grant_witness import Fixture, FIXTURE, stub

# Independently signed into the OLD test precursor, not read from the NEW hook.
SCHEDULES = json.loads(r'''{"success":[{"capture":{"prefix":[0,1],"branches":[[2],[3],[4],[5]],"suffix":[6]}},{"capture":{"prefix":[7,8],"branches":[[9],[10],[11],[12]],"suffix":[13]}},{"capture":{"prefix":[14,15],"branches":[[16],[17],[18],[19]],"suffix":[20]}},{"capture":{"prefix":[21,22],"branches":[[23],[24],[25],[26]],"suffix":[27]}},{"serial":[28,29,30,31]},{"capture":{"prefix":[32,33],"branches":[[34],[35],[36],[37]],"suffix":[38]}},{"capture":{"prefix":[39,40],"branches":[[41],[42],[43],[44]],"suffix":[45]}},{"capture":{"prefix":[46,47],"branches":[[48],[49],[50],[51]],"suffix":[52]}},{"serial":[53,54,55,56]},{"capture":{"prefix":[57,58],"branches":[[59],[60],[61],[62]],"suffix":[63]}}],"failure":[{"capture":{"prefix":[0,1],"branches":[[2],[3],[4],[5]],"suffix":[6]}},{"capture":{"prefix":[7,8],"branches":[[9],[10],[11],[12]],"suffix":[13]}},{"capture":{"prefix":[14,15],"branches":[[16],[17],[18],[19]],"suffix":[20]}},{"capture":{"prefix":[21,22],"branches":[[23],[24],[25],[26]],"suffix":[27]}},{"serial":[28,29,30,31,32,33,34,35]},{"capture":{"prefix":[36,37],"branches":[[38],[39],[40],[41]],"suffix":[42]}},{"capture":{"prefix":[43,44],"branches":[[45],[46],[47],[48]],"suffix":[49]}},{"capture":{"prefix":[50,51],"branches":[[52],[53],[54],[55]],"suffix":[56]}},{"capture":{"prefix":[57,58],"branches":[[59],[60],[61],[62]],"suffix":[63]}},{"serial":[64,65,66,67,68,69,70,71]},{"capture":{"prefix":[72,73],"branches":[[74],[75],[76],[77]],"suffix":[78]}},{"capture":{"prefix":[79,80],"branches":[[81],[82],[83],[84]],"suffix":[85]}},{"capture":{"prefix":[86,87],"branches":[[88],[89],[90],[91]],"suffix":[92]}},{"capture":{"prefix":[93,94],"branches":[[95],[96],[97],[98]],"suffix":[99]}},{"serial":[100,101,102,103,104,105,106,107]},{"capture":{"prefix":[108,109],"branches":[[110],[111],[112],[113]],"suffix":[114]}},{"capture":{"prefix":[115,116],"branches":[[117],[118],[119],[120]],"suffix":[121]}},{"capture":{"prefix":[122,123],"branches":[[124],[125],[126],[127]],"suffix":[128]}},{"capture":{"prefix":[129,130],"branches":[[131],[132],[133],[134]],"suffix":[135]}},{"serial":[136,137,138,139,140,141,142,143]},{"capture":{"prefix":[144,145],"branches":[[146],[147],[148],[149]],"suffix":[150]}},{"capture":{"prefix":[151,152],"branches":[[153],[154],[155],[156]],"suffix":[157]}},{"capture":{"prefix":[158,159],"branches":[[160],[161],[162],[163]],"suffix":[164]}},{"capture":{"prefix":[165,166],"branches":[[167],[168],[169],[170]],"suffix":[171]}},{"serial":[172,173,174,175,176,177,178,179]},{"capture":{"prefix":[180,181],"branches":[[182],[183],[184],[185]],"suffix":[186]}},{"capture":{"prefix":[187,188],"branches":[[189],[190],[191],[192]],"suffix":[193]}},{"capture":{"prefix":[194,195],"branches":[[196],[197],[198],[199]],"suffix":[200]}},{"serial":[201,202,203,204,205,206,207,208]},{"capture":{"prefix":[209,210],"branches":[[211],[212],[213],[214]],"suffix":[215]}}],"configured-exception":[{"capture":{"prefix":[0,1],"branches":[[2],[3],[4],[5]],"suffix":[6]}},{"capture":{"prefix":[7,8],"branches":[[9],[10],[11],[12]],"suffix":[13]}},{"capture":{"prefix":[14,15],"branches":[[16],[17],[18],[19]],"suffix":[20]}},{"capture":{"prefix":[21,22],"branches":[[23],[24],[25],[26]],"suffix":[27]}},{"serial":[28,29,30,31,32,33,34]},{"capture":{"prefix":[35,36],"branches":[[37],[38],[39],[40]],"suffix":[41]}},{"capture":{"prefix":[42,43],"branches":[[44],[45],[46],[47]],"suffix":[48]}},{"capture":{"prefix":[49,50],"branches":[[51],[52],[53],[54]],"suffix":[55]}},{"serial":[56,57,58,59,60,61,62]},{"capture":{"prefix":[63,64],"branches":[[65],[66],[67],[68]],"suffix":[69]}}]}''')


class ClosedCISchedule(Fixture):
    def ci_rows(self, boundary=CIRuntimeBoundary):
        c = boundary(unittest.TestCase()); self.components.append(c)
        c.completed = True
        c.namespace.mkdir(parents=True, mode=0o700)
        with patch.dict('os.environ', {STATE_ENV: str(c.namespace)}):
            state_directory(c.workspace, create=True)
        path = c.workspace / '.fixture-observations/scenario.json'
        path.parent.mkdir(mode=0o700)
        path.write_bytes((FIXTURE / 'ci-success-v1.descriptor.json').read_bytes()); path.chmod(0o444)
        commands = ci.commands('success')
        self.assertEqual(len(commands), 64)
        c.reserve_fixture_witness('ci-success-v1', commands)
        return c, commands

    def emit_order(self, c, commands, order):
        manifest = admission.load_json((FIXTURE / 'ci-success-v1.json').read_bytes())
        for index in order:
            argv = commands[index]
            body = admission.canonical(manifest['graphql']['input']) if argv[4:6] == ('POST', 'graphql') else b''
            stub.execute(list(argv), body, descriptor=c.reservation['descriptor'],
                         manifests=FIXTURE, log=c.reservation['log'])
        raw = c.reservation['log'].read_bytes()
        self.assertEqual(len(raw.splitlines()), len(commands))
        return raw

    def test_authenticated_original_rows_accept_one_legal_order_without_rewriting_raw(self):
        c, commands = self.ci_rows()
        # OLD ignores this fixed proposal data and refuses the real reordered
        # authenticated transcript. NEW's fixed class hook supplies the same data.
        c.reservation.setdefault('schedule', deepcopy(SCHEDULES['success']))
        order = [0, 1, 5, 3, 2, 4, 6, *range(7, 64)]
        raw = self.emit_order(c, commands, order)
        record = c.snapshot_witness('live')
        self.assertEqual(c.verdict(record), raw)
        self.assertEqual(Path(record['path']).read_bytes(), raw)
        self.assertEqual(c.reservation['log'].read_bytes(), raw)
        self.assertEqual(c.reservation['schedule'], SCHEDULES['success'])

    def test_exhaustive_independent_per_branch_subsequence_oracle(self):
        from tests.ci_grant_witness import closed_schedule
        vectors = (('a0','a1'), ('b0',), ('c0',), ('d0','d1'))
        middle = tuple(x for branch in vectors for x in branch)
        expected = ['metadata', 'viewer', *middle, 'final-metadata']
        schedule = [{'capture': {'prefix':[0,1], 'branches':[[2,3],[4],[5],[6,7]], 'suffix':[8]}}]
        for permutation in itertools.permutations(middle):
            legal = all(tuple(row for row in permutation if row in branch) == branch for branch in vectors)
            rows = ['metadata','viewer',*permutation,'final-metadata']
            try: closed_schedule(rows, expected, schedule)
            except ValueError: actual = False
            else: actual = True
            self.assertIs(actual, legal, permutation)

    def test_every_index_schema_path_and_all_original_positions_are_closed(self):
        from tests.ci_grant_witness import closed_schedule
        expected = ['m', 'u', 'a0', 'a1', 'b', 'c', 'd', 'z']
        canonical = [{'capture': {'prefix':[0,1], 'branches':[[2,3],[4],[5],[6]], 'suffix':[7]}}]
        for rows in [expected[:2]+['a1','a0']+expected[4:],
                     expected[:3]+['a0']+expected[4:],
                     expected[:2]+['foreign']+expected[3:]]:
            with self.assertRaises(ValueError): closed_schedule(rows, expected, canonical)
        closed_schedule(expected, expected, None)  # unchanged serial default
        malformed = [{}, [], [None], [{'unknown':[]}], [{'serial':[]}],
                     [{'serial':list(range(8)), 'capture':{}}],
                     [{'capture':{'prefix':[0,1], 'branches':[[2,3],[4],[5],[6]], 'suffix':[7], 'extra':False}}]]
        for field, value in [('prefix',[]), ('prefix',(0,1)), ('suffix',[6,7]),
                             ('branches',[]), ('branches',[[2,3],[4],[5]]),
                             ('branches',[[2,3],[],[4,5],[6]]),
                             ('branches',[[2,3],[4],[4],[6]])]:
            bad=deepcopy(canonical);bad[0]['capture'][field]=value;malformed.append(bad)
        for bad in malformed:
            with self.assertRaises(ValueError):closed_schedule(expected,expected,bad)
        ambiguous=['m','u','same','same','c','d','z']
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            closed_schedule(ambiguous,ambiguous,[{'capture':{'prefix':[0,1],
                'branches':[[2],[3],[4],[5]],'suffix':[6]}}])
        for name, count in [('success',64),('failure',216),('configured-exception',70)]:
            vector = list(ci.commands(name)); schedule = ci.witness_schedule(name)
            self.assertEqual(len(vector), count); self.assertEqual(schedule, SCHEDULES[name])
            closed_schedule(vector, vector, schedule)
            closed_schedule(tuple(vector), tuple(vector), schedule)  # reservation tuple-of-tuples
            paths = []
            for i, segment in enumerate(schedule):
                if 'serial' in segment: paths.append((i,'serial',None))
                else:
                    paths += [(i,'prefix',None),(i,'suffix',None)]
                    paths += [(i,'branches',b) for b in range(4)]
            for index, field, branch in paths:
                for bad in [False, True, -1, count, count+1, '0', 0.0, None]:
                    changed = deepcopy(schedule)
                    target = changed[index]['serial'] if field == 'serial' else changed[index]['capture'][field]
                    if branch is not None: target = target[branch]
                    target[0] = bad
                    with self.subTest(name=name,segment=index,field=field,branch=branch,bad=bad):
                        with self.assertRaises(ValueError): closed_schedule(vector, vector, changed)
            for epoch in [segment['capture'] for segment in schedule if 'capture' in segment]:
                start=epoch['prefix'][0]
                # Every one-page legal permutation keeps the physical transcript.
                for permutation in itertools.permutations(range(start+2,start+6)):
                    indexes=list(range(count));indexes[start+2:start+6]=permutation
                    closed_schedule([vector[i] for i in indexes],vector,schedule)
                for a,b in [(start,start+1),(start+1,start+2),(start+5,start+6)]:
                    rows=list(vector);rows[a],rows[b]=rows[b],rows[a]
                    with self.assertRaises(ValueError):closed_schedule(rows,vector,schedule)
            changed=deepcopy(schedule);changed[0]['unknown']=[]
            with self.assertRaises(ValueError):closed_schedule(vector,vector,changed)
            with self.assertRaises(ValueError):closed_schedule(vector[:-1],vector,schedule)
            with self.assertRaises(ValueError):closed_schedule(vector+[vector[-1]],vector,schedule)

    def test_default_remains_serial_and_fixed_CI_hook_retains_every_row_guard(self):
        c, commands = self.ci_rows(WitnessBoundary)
        self.assertNotIn('schedule',c.reservation)
        raw=self.emit_order(c,commands,[0,1,5,3,2,4,6,*range(7,64)])
        record=c.snapshot_witness('live')
        with self.assertRaisesRegex(ValueError,'^closed witness transcript differs$'):c.verdict(record)
        self.assertEqual(Path(record['path']).read_bytes(),raw)
        c2, commands2 = self.ci_rows()
        self.assertEqual(c2.reservation['schedule'],SCHEDULES['success'])
        self.assertEqual(c2.receipt['fixture_witness_reservation']['schedule_sha256'],
                         ci.digest(ci.canonical(SCHEDULES['success'])))
        raw=self.emit_order(c2,commands2,list(range(64)));record=c2.snapshot_witness('live')
        self.assertEqual(c2.verdict(record),raw)
        original=[admission.load_json(line) for line in raw.splitlines()]
        injuries=[('accepted',False),('case','foreign'),('descriptor_sha256','0'*64),
                  ('argv_sha256','0'*64),('category','foreign'),('method','DELETE'),('route_sha256','0'*64)]
        for i,(field,bad) in enumerate(injuries):
            rows=deepcopy(original);rows[2][field]=bad
            changed=b''.join(admission.canonical(row)+b'\n' for row in rows)
            path=c2.immutable('schedule-injury-%d.jsonl'%i,changed)
            altered={**record,'path':path,'sha256':ci.digest(changed)}
            with self.subTest(field=field),self.assertRaises(ValueError):c2.verdict(altered)
        rows=deepcopy(original);rows[2]['extra']=False
        changed=b''.join(admission.canonical(row)+b'\n' for row in rows)
        altered={**record,'path':c2.immutable('schedule-extra.jsonl',changed),'sha256':ci.digest(changed)}
        with self.assertRaises(ValueError):c2.verdict(altered)
        with self.assertRaises(ValueError):ci.witness_schedule('foreign')


if __name__ == '__main__':
    unittest.main()
