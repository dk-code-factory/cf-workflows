"""Capture pin, canonical error and pagination policies with memory-only ports.

The integration suite owns real overlap, serial chains within concurrent
branches, joins/cancellation, and owned subprocess group cleanup.
"""
from concurrent.futures import Future
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import tests.dk_pr_fix
from prfix import capture

PR = capture.identity('https://github.com/owner/repo/pull/17')
ROUTE = 'repos/owner/repo/pulls/17'
METADATA = {'html_url': PR['url'], 'number': 17, 'state': 'open', 'merged': False,
    'draft': False, 'updated_at': 'fixed',
    'head': {'sha': 'a' * 40, 'ref': 'head', 'repo': {'id': 1, 'full_name': 'owner/repo'}},
    'base': {'sha': 'b' * 40, 'ref': 'main', 'repo': {'id': 1, 'full_name': 'owner/repo'}}}


def thread_result(nodes=(), total=0, next_page=False, cursor=None):
    return {'data': {'repository': {'pullRequest': {'reviewThreads': {'nodes': list(nodes), 'totalCount': total,
        'pageInfo': {'hasNextPage': next_page, 'endCursor': cursor}}}}}}


class InlinePool:
    """Explicit synchronous submission port; makes no concurrency assertion."""
    def __init__(self, pools, *, max_workers):
        self.workers, self.futures, self.shutdowns = max_workers, [], []
        pools.append(self)

    def __enter__(self): return self

    def __exit__(self, *args): self.shutdown(wait=True)

    def submit(self, function, *args):
        future = Future(); self.futures.append(future)
        try: future.set_result(function(*args))
        except BaseException as error: future.set_exception(error)
        return future

    def shutdown(self, wait=True, *, cancel_futures=False):
        self.shutdowns.append((wait, cancel_futures))


class ParallelCaptureRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('parallel capture rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.pools = []
        pool = patch.object(capture, 'ThreadPoolExecutor', side_effect=lambda **kwargs: InlinePool(self.pools, **kwargs))
        pool.start(); self.addCleanup(pool.stop)

    def provider(self, after=None, failures=()):
        port = capture.GitHub(Path('/unit/repository')); calls = []; done = []
        branches = ['repos/owner/repo/issues/17/comments', ROUTE + '/reviews', ROUTE + '/comments', 'graphql']
        def request(method, path, payload=None):
            calls.append((method, path, deepcopy(payload)))
            if path == ROUTE:
                return deepcopy(METADATA if sum(p == ROUTE for _, p, _ in calls) == 1 or after is None else after)
            if path == 'user': return {'id': 1, 'login': 'owner'}
            branch = branches.index(path.split('?')[0]); done.append(branch)
            if branch in failures: raise ValueError('branch-' + str(branch))
            return thread_result() if path == 'graphql' else []
        port.request = request
        return port, calls, done

    def test_final_pin_refusal_occurs_after_branches_without_changing_previous_capture(self):
        port, calls, done = self.provider()
        result = port.capture(PR)
        self.assertIs(port.last_capture, result); self.assertEqual(len(calls), 7); self.assertEqual(done, [0, 1, 2, 3])
        changes = [(field,) for field in ('updated_at', 'state', 'draft', 'merged')]
        changes += [(side, field) for side in ('head', 'base') for field in ('sha', 'ref')]
        changes += [(side, 'repo', field) for side in ('head', 'base') for field in ('id', 'full_name')]
        for path in changes:
            changed = deepcopy(METADATA); parent = changed
            for key in path[:-1]: parent = parent[key]
            parent[path[-1]] = True if path[-1] in ('draft', 'merged') else 'foreign'
            port, calls, done = self.provider(changed); old = object(); port.last_capture = old
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'PR changed during capture'):
                port.capture(PR)
            self.assertIs(port.last_capture, old); self.assertEqual(done, [0, 1, 2, 3]); self.assertEqual(len(calls), 7)
        # These repository changes are outside the PR's original pin.
        changed = deepcopy(METADATA)
        changed['head']['repo']['pushed_at'] = 'later'; changed['base']['repo']['open_issues_count'] = 999
        port, _, _ = self.provider(changed)
        self.assertEqual(port.capture(PR)['metadata'], METADATA)

    def test_capture_uses_canonical_failure_order_and_keeps_previous_result(self):
        for failures in ((0, 1), (1, 2), (2, 3), (3,)):
            port, calls, done = self.provider(failures=failures); old = object(); port.last_capture = old
            with self.subTest(failures=failures), self.assertRaisesRegex(ValueError, '^branch-' + str(min(failures)) + '$'):
                port.capture(PR)
            self.assertEqual(done, [0, 1, 2, 3]); self.assertEqual(len(calls), 6)
            self.assertEqual(sum(path == ROUTE for _, path, _ in calls), 1)
            self.assertIs(port.last_capture, old)
            self.assertEqual(self.pools[-1].workers, 4)
            self.assertIn((True, True), self.pools[-1].shutdowns)
            self.assertEqual(len(self.pools[-1].futures), 4)

    def test_rest_page_limit_and_typed_collection_decisions(self):
        port = capture.GitHub(Path('/unit/repository')); calls = []
        def pages(method, route, payload=None):
            calls.append(route); page = int(parse_qs(urlsplit(route).query)['page'][0])
            count = 99 if page == capture.MAX_PAGES else 100
            return {'total_count': capture.MAX_PAGES * 100 - 1,
                    'items': [{'id': (page - 1) * 100 + index} for index in range(count)]}
        port.request = pages
        rows = port.pages('repos/owner/repo/items', key='items')
        self.assertEqual(len(rows), capture.MAX_PAGES * 100 - 1)
        self.assertEqual(len(calls), capture.MAX_PAGES)
        self.assertTrue(calls[-1].endswith('page=' + str(capture.MAX_PAGES)))
        calls.clear()
        def endless(method, route, payload=None):
            calls.append(route); page = int(parse_qs(urlsplit(route).query)['page'][0])
            return [{'id': (page - 1) * 100 + index} for index in range(100)]
        port.request = endless
        with self.assertRaisesRegex(ValueError, 'bounded pagination'): port.pages('repos/owner/repo/items')
        self.assertEqual(len(calls), capture.MAX_PAGES)
        for response in ({'items': None}, {'items': [1]}, {'items': [], 'total_count': True},
                         {'items': [], 'total_count': -1}, {'items': [], 'total_count': 1}):
            port.request = lambda *args: deepcopy(response)
            with self.subTest(response=response), self.assertRaises(ValueError):
                port.pages('repos/owner/repo/items', key='items')

    def test_graphql_cursor_page_limit_and_complete_typed_enumeration(self):
        port = capture.GitHub(Path('/unit/repository')); calls = []
        def pages(method, route, payload=None):
            self.assertEqual((method, route), ('POST', 'graphql')); calls.append(deepcopy(payload))
            index = len(calls)
            return thread_result([{'id': 'thread-' + str(index)}], capture.MAX_PAGES,
                                 index < capture.MAX_PAGES, 'cursor-' + str(index))
        port.request = pages
        self.assertEqual(len(port._capture_threads(PR)), capture.MAX_PAGES)
        self.assertEqual(calls[0]['variables'], {'owner': 'owner', 'name': 'repo', 'number': 17, 'cursor': None})
        self.assertEqual(calls[-1]['variables']['cursor'], 'cursor-' + str(capture.MAX_PAGES - 1))
        self.assertEqual(len({row['query'] for row in calls}), 1)
        cases = [[{'errors': ['unavailable']}], [thread_result([], True)], [thread_result([], -1)],
                 [thread_result([], 1)], [thread_result([], 0, 'true', 'cursor')],
                 [thread_result([], 1, True, '')], [{}],
                 [thread_result([{'id': 'same'}], 2, True, 'one'), thread_result([{'id': 'same'}], 2)],
                 [thread_result([], 0, True, 'one'), thread_result([], 0, True, 'one')],
                 [thread_result([], 1, True, 'one'), thread_result([], 2)]]
        for responses in cases:
            iterator = iter(deepcopy(responses)); port.request = lambda *args: next(iterator)
            with self.subTest(responses=responses), self.assertRaises(ValueError): port._capture_threads(PR)
        calls.clear()
        def endless(method, route, payload=None):
            calls.append(payload)
            return thread_result([], 1, True, 'cursor-' + str(len(calls)))
        port.request = endless
        with self.assertRaisesRegex(ValueError, 'bounded pagination'): port._capture_threads(PR)
        self.assertEqual(len(calls), capture.MAX_PAGES)
