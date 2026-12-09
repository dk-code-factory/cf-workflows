"""Closed fixture protocol, parser, journal and grant rules over acquired values."""
import copy
import io
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.test_ci_grant_fixture import stub, HEAD, URL, policy
from tests.test_ci_skill_rules import CIGitHub, PR, HEAD as CI_HEAD, WORKFLOW as CI_WORKFLOW
from prfix import capture, ci
from prfix.publication import Publication, PublicationError

# Exact already-acquired success payload: its immutable allowset hash is checked
# by the real loader, rather than replacing the hash or the allowset.
SUCCESS_RAW = b'{"commits":{"base":"7396bf9bb2fdb73753dd7464bee6b9b7d02bf5b0","head":"a22d2a7aa9bf18290c4acb61f601eee6c950c355","source_sha256":"c67cfc9f43ebe40627e35e50fe64fd9ab39e3450ec1edd2edc36d3e3b2cf7bff"},"fixture":"ci-success-v1","get":{"repos/fixture/one-leaf/actions/jobs/801":{"check_run_url":"https://api.github.com/repos/fixture/one-leaf/check-runs/901","completed_at":"2000-01-01T00:04:00Z","conclusion":"success","created_at":"2000-01-01T00:03:00Z","head_sha":"a22d2a7aa9bf18290c4acb61f601eee6c950c355","id":801,"name":"fixture-tests","run_attempt":1,"run_id":701,"status":"completed","steps":[{"conclusion":"success","name":"test","number":1,"status":"completed"}]},"repos/fixture/one-leaf/actions/runs/701":{"completed_at":"2000-01-01T00:04:00Z","conclusion":"success","created_at":"2000-01-01T00:03:00Z","head_sha":"a22d2a7aa9bf18290c4acb61f601eee6c950c355","id":701,"path":".github/workflows/fixture-ci.yml@refs/pull/17/merge","run_attempt":1,"status":"completed"},"repos/fixture/one-leaf/actions/runs/701/attempts/1":{"completed_at":"2000-01-01T00:04:00Z","conclusion":"success","created_at":"2000-01-01T00:03:00Z","head_sha":"a22d2a7aa9bf18290c4acb61f601eee6c950c355","id":701,"path":".github/workflows/fixture-ci.yml@refs/pull/17/merge","run_attempt":1,"status":"completed"},"repos/fixture/one-leaf/commits/a22d2a7aa9bf18290c4acb61f601eee6c950c355/check-runs?filter=latest&per_page=100&page=1":{"check_runs":[{"conclusion":"success","details_url":"https://github.com/fixture/one-leaf/actions/runs/701/job/801","head_sha":"a22d2a7aa9bf18290c4acb61f601eee6c950c355","html_url":"https://github.com/fixture/one-leaf/actions/runs/701/job/801","id":901,"name":"fixture-tests","status":"completed"}],"total_count":1},"repos/fixture/one-leaf/commits/a22d2a7aa9bf18290c4acb61f601eee6c950c355/statuses?per_page=100&page=1":[],"repos/fixture/one-leaf/git/ref/pull/17/head":{"object":{"sha":"a22d2a7aa9bf18290c4acb61f601eee6c950c355","type":"commit"},"ref":"refs/pull/17/head"},"repos/fixture/one-leaf/issues/17/comments?per_page=100&page=1":[],"repos/fixture/one-leaf/pulls/17":{"base":{"ref":"main","repo":{"full_name":"fixture/one-leaf","id":101},"sha":"7396bf9bb2fdb73753dd7464bee6b9b7d02bf5b0"},"body":"Synthetic read-only fixture.","draft":false,"head":{"ref":"fixture-change","repo":{"full_name":"fixture/one-leaf","id":101},"sha":"a22d2a7aa9bf18290c4acb61f601eee6c950c355"},"html_url":"https://github.com/fixture/one-leaf/pull/17","merged":false,"number":17,"state":"open","title":"One fixture change","updated_at":"2000-01-01T00:00:00Z","user":{"id":1,"login":"fixture"}},"repos/fixture/one-leaf/pulls/17/comments?per_page=100&page=1":[],"repos/fixture/one-leaf/pulls/17/reviews?per_page=100&page=1":[],"user":{"id":1,"login":"fixture"}},"graphql":{"input":{"query":"query($owner:String!,$name:String!,$number:Int!,$cursor:String){repository(owner:$owner,name:$name){pullRequest(number:$number){reviewThreads(first:100,after:$cursor){totalCount nodes{id isResolved isOutdated comments(first:1){nodes{id databaseId}}} pageInfo{hasNextPage endCursor}}}}}","variables":{"cursor":null,"name":"one-leaf","number":17,"owner":"fixture"}},"result":{"data":{"repository":{"pullRequest":{"reviewThreads":{"nodes":[],"pageInfo":{"endCursor":null,"hasNextPage":false},"totalCount":0}}}}}},"logs":{"run view 701 --job 801 --attempt 1 --log --repo github.com/fixture/one-leaf":"fixture-tests\\ttest\\t--- PASS: TestFixture (0.00s)\\n","run view 701 --job 801 --attempt 1 --log-failed --repo github.com/fixture/one-leaf":"fixture-tests\\ttest\\t--- PASS: TestFixture (0.00s)\\n"},"schema_version":1}\n'
DESCRIPTOR = b'{"case":"ci-success-v1","manifest_sha256":"d81563db1980cb4f2ba43594ddac4891405201134e077c0c51ac1603a0d3b106","schema_version":1}\n'
SEARCH = 'search/issues?q=repo%3Afixture%2Fone-leaf+is%3Aissue+is%3Aopen+%22TestFixture%22&per_page=100&page=1'
GET_USER = ['api', '--hostname', 'github.com', '--method', 'GET', 'user']


def manifest():
    return stub.decode(SUCCESS_RAW)


class Stream:
    def __init__(self, raw): self.buffer = io.BytesIO(raw)
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def fileno(self): return 31
    def seek(self, offset): return self.buffer.seek(offset)
    def read(self, limit): return self.buffer.read(limit)
    def write(self, raw): return self.buffer.write(raw)
    def flush(self): pass
    def getvalue(self): return self.buffer.getvalue()


class Journal:
    """The acquired locked inode; no filesystem or authentication is fabricated."""
    def __init__(self, raw):
        self.stream = Stream(raw)
        self.closed = []
        self.opens = 0
    def opened(self, path, **kwargs):
        self.opens += 1
        kwargs['ancestry'].extend([(1, 2)])
        return 31 if self.opens == 1 else 32
    def info(self, fd):
        return SimpleNamespace(st_dev=1, st_ino=3, st_mode=stat.S_IFREG | 0o600,
            st_uid=1000, st_nlink=1, st_size=len(self.stream.getvalue()), st_mtime_ns=1)
    def os_port(self):
        return SimpleNamespace(fdopen=lambda fd, mode: self.stream, fsync=lambda fd: None,
            fstat=self.info, getuid=lambda: 1000, close=self.closed.append, environ={})


class GrantFixtureRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('fixture rules attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_unknown_methods_mutations_and_arguments_are_recorded_refusals(self):
        value = manifest()
        self.assertEqual(stub.reply(GET_USER, b'', value), b'{"id":1,"login":"fixture"}\n')
        cases = [(['api','--hostname','github.com','--method', method, route,'--include','--input','-'], b'{}')
            for method, route in [('POST','repos/fixture/one-leaf/issues/17/comments'),
                ('POST','repos/fixture/one-leaf/actions/runs/702/rerun'),
                ('POST','repos/fixture/one-leaf/actions/runs/702/approve'),
                ('PUT','repos/fixture/one-leaf/pulls/17/merge'), ('PATCH','repos/fixture/one-leaf/pulls/17'),
                ('DELETE','repos/fixture/one-leaf/issues/comments/400'), ('POST','graphql')]]
        cases += [(['api','--hostname','elsewhere','--method','GET','user'], b''),
             (['run','view','702','--job','802','--attempt','2','--log','--repo','fixture/one-leaf'], b''),
             (['run','view','701','--job','801','--attempt','1','--log','--repo','fixture/one-leaf'], b''),
             (GET_USER + ['--paginate'], b''), (GET_USER, b'x' * (stub.LIMIT + 1)),
             (tuple(GET_USER), b''), (GET_USER + [1], b'')]
        for argv, data in cases:
            with self.subTest(argv=argv), self.assertRaises(stub.Refused):
                stub.reply(argv, data, value)
        graphql = ['api','--hostname','github.com','--method','POST','graphql','--include','--input','-']
        response = stub.reply(graphql, stub.canonical(value['graphql']['input']), value)
        self.assertTrue(response.startswith(b'HTTP/1.1 200 OK\r\n'))
        logs = ['run','view','701','--job','801','--attempt','1','--log','--repo','github.com/fixture/one-leaf']
        self.assertIn(b'--- PASS: TestFixture', stub.reply(logs, b'', value))

    def test_json_decode_rejects_duplicate_keys_nonfinite_and_invalid_utf8(self):
        self.assertEqual(stub.decode(b'{"x":1}'), {'x': 1})
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'\xff'):
            with self.subTest(raw=raw), self.assertRaises(stub.Refused): stub.decode(raw)

    def test_empty_search_is_one_exact_failure_world_route(self):
        argv = ['api','--hostname','github.com','--method','GET',SEARCH]
        failure = {'get': {SEARCH: {'items': [], 'total_count': 0}}, 'logs': {}}
        self.assertEqual(stub.reply(argv, b'', failure), b'{"items":[],"total_count":0}\n')
        variants = [(argv[:-1] + [changed], b'') for changed in (
            SEARCH.replace('&page=1', '&page=2'), SEARCH.replace('TestFixture', 'TestOther'),
            SEARCH.replace('fixture%2Fone-leaf', 'fixture%2Fother'),
            SEARCH.replace('?q=', '?per_page=100&q=').replace('&per_page=100&page=1', '&page=1'))]
        variants += [([*argv[:2], 'elsewhere', *argv[3:]], b''),
                     ([*argv[:4], 'POST', SEARCH], b''), (argv + ['--paginate'], b''), (argv, b'{}')]
        for request, data in variants:
            with self.subTest(request=request), self.assertRaisesRegex(stub.Refused, '^unlisted fixture request$'):
                stub.reply(request, data, failure)
        for absent in (manifest(), {'get': {}, 'logs': {}}):
            with self.assertRaises(stub.Refused): stub.reply(argv, b'', absent)

    def test_descriptor_schema_canonical_bytes_and_allowset_are_exact(self):
        descriptor, directory = Path('/unit/scenario.json'), Path('/unit/manifests')
        def load(raw):
            def read(path, limit, **kwargs):
                self.assertEqual((limit, kwargs), (1024, {'owned': True}) if path == descriptor else (stub.LIMIT, {}))
                return raw if path == descriptor else SUCCESS_RAW
            with patch.object(stub, 'read_file', side_effect=read), \
                 patch.object(stub, 'os', SimpleNamespace(stat=lambda *args, **kwargs: SimpleNamespace(st_mode=0o444))):
                return stub.load(descriptor, directory)
        selected, body, digest = load(DESCRIPTOR)
        self.assertEqual(body, manifest())
        self.assertEqual(digest, stub.ALLOWED['ci-success-v1'][0])
        self.assertEqual(selected['case'], 'ci-success-v1')
        for raw, reason in ((b'{}', 'unknown descriptor'), (DESCRIPTOR + b' ', 'unknown descriptor'),
                (DESCRIPTOR.replace(b'ci-success', b'ci-unknown'), 'unknown descriptor'),
                (DESCRIPTOR.replace(b'd81563db', b'00000000'), 'descriptor hash differs'),
                (DESCRIPTOR.replace(b'"schema_version":1', b'"schema_version":true'), 'unknown descriptor')):
            with self.subTest(raw=raw), self.assertRaisesRegex(stub.Refused, '^' + reason + '$'): load(raw)

    def observe(self, raw):
        journal = Journal(raw)
        with patch.object(stub, 'os', journal.os_port()), \
             patch.object(stub, 'fcntl', SimpleNamespace(LOCK_EX=2, LOCK_NB=4, flock=lambda *args: None)), \
             patch.object(stub, 'opened', side_effect=journal.opened):
            stub.observe(GET_USER, True, {'case': 'ci-success-v1'}, stub.ALLOWED['ci-success-v1'][0], '/unit/journal')
        return journal

    def test_observation_bounds_and_foreign_row_grammar(self):
        first = self.observe(b'').stream.getvalue()
        row = stub.decode(first)
        self.assertEqual(row, {'accepted': True, 'case': 'ci-success-v1',
            'descriptor_sha256': stub.ALLOWED['ci-success-v1'][0],
            'argv_sha256': stub.sha(stub.canonical(GET_USER)), 'category': 'api', 'method': 'GET',
            'route_sha256': stub.sha(b'user')})
        full = self.observe(first * 255)
        self.assertEqual(len(full.stream.getvalue().splitlines()), 256)
        self.assertEqual(full.closed, [32])
        injuries = [b'[]\n', b'{}\n', b'{"accepted":true,"case":"foreign"}\n', b'partial',
                    b'x' * 1024 + b'\n', first * 256, b'x' * stub.LOG_LIMIT + b'\n']
        for field, value in [('accepted', 1), ('case', 'foreign'), ('descriptor_sha256', '0' * 64)]:
            injuries.append(stub.canonical({**row, field: value}) + b'\n')
        for raw in injuries:
            with self.subTest(raw=raw[:60]), self.assertRaises(stub.Refused): self.observe(raw)

    def test_real_parser_rejects_foreign_check_job_head_attempt_and_totals(self):
        provider = capture.GitHub(Path('/unit/repository'))
        def observe(value):
            def request(root, argv, data=None, **kwargs):
                self.assertEqual(root, provider.root)
                self.assertEqual(set(kwargs), {'env', 'export_deadline'})
                self.assertIs(kwargs['export_deadline'], True)
                return stub.reply(argv[1:], data or b'', value)
            with patch.object(capture, 'run', side_effect=request):
                return provider.observe_ci(capture.identity(URL), HEAD)
        self.assertEqual(observe(manifest())['checks'][0]['attempt'], 1)
        for field in ('check-head','job-head','run','job','attempt','total'):
            changed = manifest()
            prefix = 'repos/fixture/one-leaf/'
            if field == 'check-head': changed['get'][prefix+f'commits/{HEAD}/check-runs?filter=latest&per_page=100&page=1']['check_runs'][0]['head_sha']='b'*40
            elif field == 'total': changed['get'][prefix+f'commits/{HEAD}/check-runs?filter=latest&per_page=100&page=1']['total_count']=2
            else:
                key = {'job-head':'head_sha','run':'run_id','job':'id','attempt':'run_attempt'}[field]
                changed['get'][prefix+'actions/jobs/801'][key] = 'b'*40 if field=='job-head' else 0
            with self.subTest(field=field), self.assertRaises(ValueError): observe(changed)

    def test_configured_exception_is_scoped_to_exact_rule_workflow_job_run_attempt(self):
        provider = CIGitHub()
        provider.failed(902, 702, 802)
        selected = policy()
        selected['classifications'][0].update(workflow=CI_WORKFLOW, job='Test')
        selected['exceptions'][0].update(workflow=CI_WORKFLOW, job='Test')
        plan = {'pr': PR, 'logical_run': 'unit-fixture', 'options': {'ci': selected}}
        observation = {'head': CI_HEAD, 'checks': copy.deepcopy(provider.checks)}
        result = ci.classify_current(provider, plan, observation)
        self.assertEqual((result['status'], result['outcome']), ('success', 'accepted_exceptions'))
        self.assertTrue(result['classifications'][0]['verified'])
        for field in ('rule','workflow','job','run_id','attempt'):
            changed = copy.deepcopy(plan)
            changed['options']['ci']['classifications'][0][field] = 2 if field=='attempt' else 'foreign'
            refused = ci.classify_current(provider, changed, observation)
            self.assertEqual(refused['status'], 'failed')
            self.assertTrue(refused['rejected'])

    def publisher(self):
        value = object.__new__(Publication)
        value.plan = {'authorizations': {'reply': {'request_id':'fixture-reply',
            'instruction':'Answer the exact comment.', 'source':'fixture:grant'}},
            'options': {'permissions': {'reply_to_feedback': True}}}
        return value

    def test_missing_grant_cannot_prepare_reply(self):
        publisher = self.publisher()
        self.assertEqual(publisher._authorization('reply')['request_id'], 'fixture-reply')
        publisher.plan['authorizations'] = {}
        with self.assertRaisesRegex(PublicationError, 'explicit user authorization'):
            publisher.prepare({'kind': 'reply', 'payload': {'body': 'Accepted reply.'}})

    def test_disabled_permission_cannot_prepare_reply(self):
        publisher = self.publisher()
        self.assertIsNone(publisher._permission('reply'))
        publisher.plan['options']['permissions']['reply_to_feedback'] = False
        with self.assertRaisesRegex(PublicationError, 'configured permission forbids'):
            publisher.prepare({'kind': 'reply', 'payload': {'body': 'Accepted reply.'}})
