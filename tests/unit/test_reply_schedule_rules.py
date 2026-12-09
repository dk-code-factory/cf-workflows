"""Fixed reply scheduling and exact row/body rules over literal records."""
from copy import deepcopy
import itertools
import unittest
from unittest.mock import patch

from tests.ci_grant_witness import closed_schedule

# Independent acquired capture and original positions. The integration suite
# checks these against the pinned source helper and its stored argv/body records.
SCHEDULE = [{'capture': {'prefix': [0, 1], 'branches': [[2], [3], [4], [5]], 'suffix': [6]}}, {'capture': {'prefix': [7, 8], 'branches': [[9], [10], [11], [12]], 'suffix': [13]}}, {'capture': {'prefix': [14, 15], 'branches': [[16], [17], [18], [19]], 'suffix': [20]}}, {'capture': {'prefix': [21, 22], 'branches': [[23], [24], [25], [26]], 'suffix': [27]}}, {'capture': {'prefix': [28, 29], 'branches': [[30], [31], [32], [33]], 'suffix': [34]}}, {'capture': {'prefix': [35, 36], 'branches': [[37], [38], [39], [40]], 'suffix': [41]}}, {'capture': {'prefix': [42, 43], 'branches': [[44], [45], [46], [47]], 'suffix': [48]}}, {'capture': {'prefix': [49, 50], 'branches': [[51], [52], [53], [54]], 'suffix': [55]}}, {'capture': {'prefix': [56, 57], 'branches': [[58], [59], [60], [61]], 'suffix': [62]}}, {'capture': {'prefix': [63, 64], 'branches': [[65], [66], [67], [68]], 'suffix': [69]}}, {'capture': {'prefix': [70, 71], 'branches': [[72], [73], [74], [75]], 'suffix': [76]}}, {'capture': {'prefix': [77, 78], 'branches': [[79], [80], [81], [82]], 'suffix': [83]}}, {'capture': {'prefix': [84, 85], 'branches': [[86], [87], [88], [89]], 'suffix': [90]}}, {'capture': {'prefix': [91, 92], 'branches': [[93], [94], [95], [96]], 'suffix': [97]}}]
CAPTURE = [
    (['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17'], None),
    (['api', '--hostname', 'github.com', '--method', 'GET', 'user'], None),
    (['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/issues/17/comments?per_page=100&page=1'], None),
    (['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17/reviews?per_page=100&page=1'], None),
    (['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17/comments?per_page=100&page=1'], None),
    (['api', '--hostname', 'github.com', '--method', 'POST', 'graphql', '--include', '--input', '-'], b'{"query":"query($owner:String!,$name:String!,$number:Int!,$cursor:String){repository(owner:$owner,name:$name){pullRequest(number:$number){reviewThreads(first:100,after:$cursor){totalCount nodes{id isResolved isOutdated comments(first:1){nodes{id databaseId}}} pageInfo{hasNextPage endCursor}}}}}","variables":{"cursor":null,"name":"one-leaf","number":17,"owner":"fixture"}}'),
    (['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17'], None),
]


def commands():
    return [tuple(argv) for argv,_ in CAPTURE] * 14


class ReplyScheduleRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('reply schedule rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_all_original_reply_helper_spans_and_fixed_brackets_are_preserved(self):
        expected=commands()
        self.assertEqual(len(expected),98)
        self.assertIsNone(closed_schedule(expected,expected,SCHEDULE))
        for epoch in SCHEDULE:
            start=epoch['capture']['prefix'][0]
            for permutation in itertools.permutations(range(start+2,start+6)):
                order=list(range(98));order[start+2:start+6]=permutation
                self.assertIsNone(closed_schedule([expected[i] for i in order],expected,SCHEDULE))
            changed=list(expected);changed[start],changed[start+1]=changed[start+1],changed[start]
            with self.assertRaises(ValueError):closed_schedule(changed,expected,SCHEDULE)
            changed=list(expected);changed[start+5],changed[start+6]=changed[start+6],changed[start+5]
            with self.assertRaises(ValueError):closed_schedule(changed,expected,SCHEDULE)

    def test_reply_schemas_reject_every_bad_index_and_default_witness_stays_serial(self):
        expected=commands()
        self.assertIsNone(closed_schedule(expected,expected,SCHEDULE))
        self.assertIsNone(closed_schedule(expected,expected,None))
        for e in range(14):
            for field,branch in [('prefix',None),('suffix',None),* [('branches',b) for b in range(4)]]:
                for bad in [False,True,-1,98,99,'0',0.0,None]:
                    changed=deepcopy(SCHEDULE);target=changed[e]['capture'][field]
                    if branch is not None:target=target[branch]
                    target[0]=bad
                    with self.subTest(epoch=e,field=field,branch=branch,bad=bad),self.assertRaises(ValueError):
                        closed_schedule(expected,expected,changed)
        interleaved=[expected[i] for i in [0,1,5,4,3,2,6,*range(7,98)]]
        self.assertIsNone(closed_schedule(interleaved,expected,SCHEDULE))
        with self.assertRaisesRegex(ValueError,'^closed witness transcript differs$'):
            closed_schedule(interleaved,expected,None)

    def test_full_argv_and_graphql_body_recorder_rows_remain_closed(self):
        expected=deepcopy(CAPTURE) * 14
        order=[0,1,5,4,3,2,6,*range(7,98)];rows=[expected[i] for i in order]
        self.assertIsNone(closed_schedule(rows,expected,SCHEDULE))
        for index in [0,1,2,3,4,5,6,97]:
            changed=deepcopy(rows);argv,body=changed[index]
            changed[index]=(argv,b'foreign body')
            with self.subTest(index=index),self.assertRaises(ValueError):closed_schedule(changed,expected,SCHEDULE)
            changed=deepcopy(rows);argv,body=changed[index]
            changed[index]=([*argv,'--paginate'],body)
            with self.subTest(index=index),self.assertRaises(ValueError):closed_schedule(changed,expected,SCHEDULE)
        with self.assertRaises(ValueError):closed_schedule(rows[:-1],expected,SCHEDULE)
        with self.assertRaises(ValueError):closed_schedule(rows+[rows[-1]],expected,SCHEDULE)

    def test_schedule_segment_grammar_exact_spans_and_branch_order(self):
        expected=['metadata','viewer','comments-1','comments-2','reviews','inline','threads','final-metadata']
        schedule=[{'capture':{'prefix':[0,1],'branches':[[2,3],[4],[5],[6]],'suffix':[7]}}]
        interleaved=[expected[i] for i in [0,1,5,2,6,4,3,7]]
        self.assertIsNone(closed_schedule(interleaved,expected,schedule))
        self.assertIsNone(closed_schedule(expected,expected,[{'serial':list(range(8))}]))
        for malformed in ([], {}, True, tuple(schedule), schedule * 257,
                [{'other': [0]}], [{'serial': [0], 'extra': []}],
                [{'serial': []}], [{'serial': [1]}], [{'serial': [0]}],
                [{'capture': {}}], [{'capture': {**schedule[0]['capture'], 'extra': []}}]):
            with self.subTest(schedule=malformed),self.assertRaises(ValueError):
                closed_schedule(expected,expected,malformed)
        for field, value in [('prefix',[0]), ('suffix',[6,7]), ('branches',[[2,3],[4],[5]]),
                ('branches',[[2,3],[4],[5],[]]), ('branches',tuple([[2,3],[4],[5],[6]])),
                ('prefix',[1,0]), ('suffix',[8]), ('branches',[[2,3],[5],[4],[6]])]:
            changed=deepcopy(schedule);changed[0]['capture'][field]=value
            with self.subTest(field=field,value=value),self.assertRaises(ValueError):
                closed_schedule(expected,expected,changed)
        for indexes in ([0,1,3,2,4,5,6,7], [0,1,2,2,4,5,6,7], [0,1,2,3,4,5,7,6]):
            with self.subTest(order=indexes),self.assertRaises(ValueError):
                closed_schedule([expected[i] for i in indexes],expected,schedule)
        ambiguous=list(expected);ambiguous[4]=ambiguous[2]
        with self.assertRaisesRegex(ValueError,'^ambiguous cross-branch schedule$'):
            closed_schedule(ambiguous,ambiguous,schedule)
