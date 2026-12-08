"""Finite capture transcript grammar through literal rows and schedules."""
from copy import deepcopy
import itertools
import unittest
from tests.ci_grant_witness import closed_schedule


class TranscriptRules(unittest.TestCase):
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

    def test_index_shapes_paths_and_ambiguous_rows_refuse(self):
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
