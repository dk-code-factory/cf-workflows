"""Fixed reply chronological schedule prerequisite; no runtime/image execution."""
from copy import deepcopy
import itertools
import json
import unittest
from unittest.mock import patch
import dk_pr_fix
from prfix.core import STATE_ENV, state_directory
from cf_workflows import admission
from tests import public_entry_reply_fixture as fixture
from tests.ci_grant_witness import WitnessBoundary, closed_schedule
from tests.public_entry_reply_component import ReplyCodexAudienceHeld
from tests.test_ci_grant_witness import Fixture, FIXTURE, stub

SCHEDULE = json.loads(r'''[{"capture":{"prefix":[0,1],"branches":[[2],[3],[4],[5]],"suffix":[6]}},{"capture":{"prefix":[7,8],"branches":[[9],[10],[11],[12]],"suffix":[13]}},{"capture":{"prefix":[14,15],"branches":[[16],[17],[18],[19]],"suffix":[20]}},{"capture":{"prefix":[21,22],"branches":[[23],[24],[25],[26]],"suffix":[27]}},{"capture":{"prefix":[28,29],"branches":[[30],[31],[32],[33]],"suffix":[34]}},{"capture":{"prefix":[35,36],"branches":[[37],[38],[39],[40]],"suffix":[41]}},{"capture":{"prefix":[42,43],"branches":[[44],[45],[46],[47]],"suffix":[48]}},{"capture":{"prefix":[49,50],"branches":[[51],[52],[53],[54]],"suffix":[55]}},{"capture":{"prefix":[56,57],"branches":[[58],[59],[60],[61]],"suffix":[62]}},{"capture":{"prefix":[63,64],"branches":[[65],[66],[67],[68]],"suffix":[69]}},{"capture":{"prefix":[70,71],"branches":[[72],[73],[74],[75]],"suffix":[76]}},{"capture":{"prefix":[77,78],"branches":[[79],[80],[81],[82]],"suffix":[83]}},{"capture":{"prefix":[84,85],"branches":[[86],[87],[88],[89]],"suffix":[90]}},{"capture":{"prefix":[91,92],"branches":[[93],[94],[95],[96]],"suffix":[97]}}]''')


class ReplySchedule(Fixture):
    def make_reply(self, boundary=ReplyCodexAudienceHeld):
        c=boundary(unittest.TestCase());self.components.append(c);c.completed=True
        c.namespace.mkdir(parents=True,mode=0o700)
        with patch.dict('os.environ',{STATE_ENV:str(c.namespace)}):state_directory(c.workspace,create=True)
        path=c.workspace/'.fixture-observations/scenario.json';path.parent.mkdir(mode=0o700)
        path.write_bytes((FIXTURE/'reply-held-v1.descriptor.json').read_bytes());path.chmod(0o444)
        c.reserve_fixture_witness('reply-held-v1',fixture.expected_commands())
        return c

    def emit_reply(self,c,order):
        commands=fixture.expected_commands();manifest=stub.load(c.reservation['descriptor'],FIXTURE)[1]
        for i in order:
            argv=commands[i]
            body=admission.canonical(manifest['graphql']['input']) if argv[4:6]==('POST','graphql') else b''
            stub.execute(list(argv),body,descriptor=c.reservation['descriptor'],manifests=FIXTURE,log=c.reservation['log'])
        raw=c.reservation['log'].read_bytes();self.assertEqual(len(raw.splitlines()),98)
        return raw

    def test_same_authentic_reply_rows_accept_fixed_interleaving_without_raw_rewrite(self):
        c=self.make_reply()
        raw=self.emit_reply(c,[0,1,5,4,3,2,6,*range(7,98)])
        record=c.snapshot_witness('live')
        self.assertEqual(c.verdict(record),raw)
        self.assertEqual(c.reservation['log'].read_bytes(),raw)
        self.assertEqual(c.witness_schedule(),SCHEDULE)
        self.assertEqual(c.reservation['schedule'],SCHEDULE)
        self.assertEqual(c.receipt['fixture_witness_reservation']['schedule_sha256'],
                         __import__('hashlib').sha256(admission.canonical(SCHEDULE)).hexdigest())

    def test_all_original_reply_helper_spans_and_fixed_brackets_are_preserved(self):
        schedule=fixture.witness_schedule();commands=fixture.expected_commands()
        self.assertEqual(schedule,SCHEDULE);self.assertEqual(len(commands),98)
        self.assertEqual(len(schedule),14);closed_schedule(commands,commands,schedule)
        for epoch in schedule:
            start=epoch['capture']['prefix'][0]
            for permutation in itertools.permutations(range(start+2,start+6)):
                order=list(range(98));order[start+2:start+6]=permutation
                closed_schedule([commands[i] for i in order],list(commands),schedule)
            changed=list(commands);changed[start],changed[start+1]=changed[start+1],changed[start]
            with self.assertRaises(ValueError):closed_schedule(changed,list(commands),schedule)
            changed=list(commands);changed[start+5],changed[start+6]=changed[start+6],changed[start+5]
            with self.assertRaises(ValueError):closed_schedule(changed,list(commands),schedule)
        data=json.loads((fixture.ROOT/'expected-gh.json').read_bytes())
        self.assertEqual([row['operation'] for row in data['phases']],fixture.OPERATIONS)
        self.assertEqual([row['captures'] for row in data['phases']],[0,1,1,2,2,0,2,4,2])

    def test_reply_schemas_reject_every_bad_index_and_default_witness_stays_serial(self):
        commands=list(fixture.expected_commands())
        for e in range(14):
            for field,branch in [('prefix',None),('suffix',None),* [('branches',b) for b in range(4)]]:
                for bad in [False,True,-1,98,99,'0',0.0,None]:
                    changed=deepcopy(SCHEDULE);target=changed[e]['capture'][field]
                    if branch is not None:target=target[branch]
                    target[0]=bad
                    with self.subTest(epoch=e,field=field,branch=branch,bad=bad),self.assertRaises(ValueError):
                        closed_schedule(commands,commands,changed)
        c=self.make_reply(WitnessBoundary);self.assertNotIn('schedule',c.reservation)
        self.emit_reply(c,[0,1,5,4,3,2,6,*range(7,98)])
        with self.assertRaisesRegex(ValueError,'^closed witness transcript differs$'):
            c.verdict(c.snapshot_witness('live'))

    def test_full_argv_and_graphql_body_recorder_rows_remain_closed(self):
        data=json.loads((fixture.ROOT/'expected-gh.json').read_bytes())
        expected=[(row['argv'],None if row['body'] is None else fixture.canonical(row['body']))
            for phase in data['phases'] for _ in range(phase['captures']) for row in data['capture']]
        order=[0,1,5,4,3,2,6,*range(7,98)];rows=[expected[i] for i in order]
        closed_schedule(rows,expected,fixture.witness_schedule())
        for index in [0,1,2,3,4,5,6,97]:
            changed=deepcopy(rows);argv,body=changed[index]
            changed[index]=(argv,b'foreign body')
            with self.assertRaises(ValueError):closed_schedule(changed,expected,SCHEDULE)
        with self.assertRaises(ValueError):closed_schedule(rows[:-1],expected,SCHEDULE)
        with self.assertRaises(ValueError):closed_schedule(rows+[rows[-1]],expected,SCHEDULE)


if __name__=='__main__':unittest.main()
