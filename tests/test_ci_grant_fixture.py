"""Pure immutable fixture/parser/helper proofs; no engine/image/provider/runtime.

Only capture.run's gh command branch is scripted. The parser, public policy,
Git seed, helper preparation/acceptance and SQLite state are genuine.
"""
import copy
import importlib.util
import inspect
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401 (installed helper imports)
import git_fixture
from prfix import app, capture, ci, feedback
from prfix.core import Ledger, read_artifact, state_directory
from prfix.prepare import CHECKLIST, prepare
import action
from cf_workflows import admission, dk_ci, dk_pr_feedback, recovery
from test_dk_pr_fix import FakeTransport
from test_feedback_skills import DEPLOYMENT, entry_controls
from installed_feedback_fixture import seed

FIXTURE = Path(__file__).parent / 'fixtures/ci_grant'
spec = importlib.util.spec_from_file_location('ci_grant_stub', FIXTURE / 'fake_gh.py')
stub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stub)
URL = 'https://github.com/fixture/one-leaf/pull/17'
HEAD = 'a22d2a7aa9bf18290c4acb61f601eee6c950c355'
BASE = '7396bf9bb2fdb73753dd7464bee6b9b7d02bf5b0'
WORKFLOW = '.github/workflows/fixture-ci.yml'
AGENT = 'agent_' + '1' * 32


def policy():
    return {'classifications': [{'check_id': '902', 'run_id': '702', 'job_id': '802', 'attempt': 1,
        'kind': 'exception', 'workflow': WORKFLOW, 'job': 'fixture-tests', 'rule': 'fixture-pipeline'}],
        'exceptions': [{'id': 'fixture-pipeline', 'kind': 'pipeline', 'workflow': WORKFLOW,
                       'job': 'fixture-tests', 'reason': 'Fixture-only scoped policy boundary'}]}


class Fixture(unittest.TestCase):
    def setUp(self):
        git_fixture.isolate(self)
        temp = tempfile.TemporaryDirectory(prefix='ci-grant-pure-')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / 'workspace'
        self.root.mkdir()
        self.commits = seed(self.root)
        self.assertEqual(self.commits, {'base': BASE, 'head': HEAD,
            'source_sha256': 'c67cfc9f43ebe40627e35e50fe64fd9ab39e3450ec1edd2edc36d3e3b2cf7bff'})
        self.descriptor = self.root / '.fixture-observations/scenario.json'
        self.descriptor.parent.mkdir(mode=0o700)
        state_directory(self.root, create=True)
        self.log = Path(self.state_dir) / 'fixture-observations/gh.jsonl'
        self.log.parent.mkdir(mode=0o700)
        self.log.write_bytes(b''); self.log.chmod(0o600)
        self.calls = []
        self.original_run = capture.run
        self.port_patch = patch.object(capture, 'run', side_effect=self.command)
        self.port_patch.start(); self.addCleanup(self.port_patch.stop)
        self.provider = capture.GitHub(self.root)
        self.world('ci-success-v1')

    def world(self, name):
        if self.descriptor.exists(): self.descriptor.chmod(0o600)
        self.descriptor.write_bytes((FIXTURE / (name + '.descriptor.json')).read_bytes())
        self.descriptor.chmod(0o444)
        self.log.write_bytes(b'')
        self.calls.clear()
        self.manifest = stub.load(self.descriptor, FIXTURE)[1]

    def command(self, root, argv, data=None, **kwargs):
        if argv[0] != 'gh':
            return self.original_run(root, argv, data, **kwargs)
        self.assertEqual(Path(root), self.root)
        self.assertEqual(set(kwargs), {'env', 'export_deadline'} if argv[:2] == ['gh', 'api'] else {'env'})
        if argv[:2] == ['gh', 'api']: self.assertIs(kwargs['export_deadline'], True)
        self.calls.append((copy.deepcopy(argv), data))
        # This direct SCRIPTED port bypasses real run's child environment export.
        # Derive its same command end once from the actual original signature.
        end = None
        if kwargs.get('export_deadline') is True:
            timeout = inspect.signature(self.original_run).parameters['timeout'].default
            end = str(int((time.monotonic() + timeout) * 1000000000))
        return stub.execute(argv[1:], data or b'', descriptor=self.descriptor, manifests=FIXTURE,
                            log=self.log, command_deadline_ns=end)

    def rows(self):
        return [stub.decode(line) for line in self.log.read_bytes().splitlines()]

    def plan(self, entry='dk-ci', selected=None, grant=True):
        request = {'pr': URL, 'instructions': 'Inspect the exact fixture without changing it.'}
        arguments = {'request': request, 'deployment': DEPLOYMENT, 'repository': self.root,
                     'transport': FakeTransport(), 'home': self.base / 'home'}
        if entry == 'dk-ci':
            configuration = None
            if selected is not None:
                configuration = {'schema_version': 1, 'kind': 'configuration', 'suite': 'cf-workflows',
                    'revision': 'fixture-policy', 'scopes': [{'id': 'fixture', 'selector': {
                        'kind': 'repository', 'id': 'github.com/fixture/one-leaf'}, 'options': {'ci': selected},
                        'permissions': {}, 'prompts': [], 'skills': [], 'preferences': []}], 'resources': [],
                    'admission': {'structural': 'pending', 'semantic': None, 'request_id': None,
                        'context_digest': None, 'resource_digest': None, 'capability_digest': None, 'evidence_refs': []}}
            admitted = dk_ci.preflight(configuration=configuration, **arguments)
            controls = {key: value for key, value in admitted.get('inputs', {}).items() if key != 'request'}
            controls['entry'] = 'dk-ci'
        else:
            if grant:
                request['authorizations'] = {'reply': {'request_id': 'fixture-reply',
                    'instruction': 'Answer the exact comment.', 'source': 'fixture:grant'}}
            admitted = dk_pr_feedback.preflight(entry, invocation={'permissions': {'reply': grant}},
                options={'resolve_answered_threads': False}, **arguments)
            controls = entry_controls(entry, admitted.get('inputs', {}))
        self.assertEqual(admitted['preflight'], 'admitted', admitted.get('error'))
        document = admitted['state']['request_document']
        prepared = prepare(self.root, document, controls, 'pure-fixture-execution', self.provider)
        plan = read_artifact(self.root, prepared['plan'])
        ledger = Ledger(self.root, plan['logical_run'], plan['pr']['url'])
        self.addCleanup(ledger.close)
        return admitted, plan, ledger


class ClosedProtocol(Fixture):
    def original_source(self, name, raw, expected):
        # Keep the frozen pre-native-accept checksum. Only the separately
        # qualified, exact dispatch addition can be removed for comparison.
        if (name == 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/app.py'
                and stub.sha(raw) != expected):
            inverse = (Path(__file__).parent / 'fixtures/selected_current_applied_inverse.json').read_bytes()
            self.assertEqual(stub.sha(inverse),
                             '69cfaff074e64a3823f5b3bcf24dd7fbe7c17db0771c856d66f7607ca6c01e28')
            witness = json.loads(inverse)
            self.assertEqual(witness['original_module_sha256'], expected)
            self.assertEqual(raw.count(witness['new_dispatch'].encode()), 1)
            raw = raw.replace(witness['new_dispatch'].encode(), witness['old_dispatch'].encode())
        self.assertEqual(stub.sha(raw), expected, name)
        return raw

    def test_exact_immutable_allowset_captures_and_log_grammar(self):
        frozen = json.loads((FIXTURE / 'manifest.json').read_bytes())
        for name, expected in frozen['files'].items():
            self.assertEqual(stub.sha((FIXTURE / name).read_bytes()), expected, name)
        for name, expected in frozen['original_sources'].items():
            raw = (Path(__file__).parents[1] / name).read_bytes()
            self.original_source(name, raw, expected)
            if name.endswith('/prfix/app.py'):
                with self.assertRaises(AssertionError):
                    self.original_source(name, raw + b'\n# unrelated source drift\n', expected)
        self.assertEqual(json.loads((FIXTURE / 'allowset.json').read_bytes()),
                         {key: list(value) for key, value in stub.ALLOWED.items()})
        for name in stub.ALLOWED:
            self.world(name)
            ev = self.provider.capture(capture.identity(URL))
            self.assertEqual(ev['metadata']['head']['sha'], HEAD)
            self.assertEqual(ev['viewer'], {'id': 1, 'login': 'fixture'})
            self.assertEqual(len(ev['comments']), int(name == 'reply-held-v1'))
            self.assertEqual(len(self.calls), 7)
            self.assertTrue(all(row['accepted'] and row['case'] == name for row in self.rows()))
            self.assertEqual(self.rows()[0]['argv_sha256'], stub.sha(stub.canonical(
                ['api', '--hostname', 'github.com', '--method', 'GET', 'repos/fixture/one-leaf/pulls/17'])))
        for name, run, job, line in [('ci-success-v1', '701', '801', '--- PASS: TestFixture'),
                                     ('ci-failure-v1', '702', '802', '--- FAIL: TestFixture')]:
            self.world(name)
            self.assertIn(line, self.provider.failure_logs(capture.identity(URL), run, job, 1))
            with self.assertRaises(stub.Refused):
                self.provider.failure_logs(capture.identity(URL), run, job, 2)
            self.assertFalse(self.rows()[-1]['accepted'])

    def test_unknown_methods_mutations_and_arguments_are_recorded_refusals(self):
        for argv, data in [
            (['api','--hostname','github.com','--method',method,route,'--include','--input','-'], b'{}')
            for method, route in [('POST','repos/fixture/one-leaf/issues/17/comments'),
                ('POST','repos/fixture/one-leaf/actions/runs/702/rerun'),
                ('POST','repos/fixture/one-leaf/actions/runs/702/approve'),
                ('PUT','repos/fixture/one-leaf/pulls/17/merge'), ('PATCH','repos/fixture/one-leaf/pulls/17'),
                ('DELETE','repos/fixture/one-leaf/issues/comments/400'), ('POST','graphql')]
        ] + [(['api','--hostname','elsewhere','--method','GET','user'], b''),
             (['run','view','702','--job','802','--attempt','2','--log','--repo','fixture/one-leaf'], b''),
             (['run','view','701','--job','801','--attempt','1','--log','--repo','fixture/one-leaf'], b''),
             (['api','--hostname','github.com','--method','GET','user','--paginate'], b'')]:
            with self.subTest(argv=argv):
                before = len(self.rows())
                with self.assertRaises(stub.Refused):
                    stub.execute(argv, data, descriptor=self.descriptor, manifests=FIXTURE, log=self.log)
                self.assertEqual(len(self.rows()), before + 1)
                self.assertFalse(self.rows()[-1]['accepted'])
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'\xff'):
            with self.assertRaises(stub.Refused): stub.decode(raw)

    def test_empty_search_is_one_exact_failure_world_route(self):
        route = 'search/issues?q=repo%3Afixture%2Fone-leaf+is%3Aissue+is%3Aopen+%22TestFixture%22&per_page=100&page=1'
        argv = ['api','--hostname','github.com','--method','GET',route]
        self.world('ci-failure-v1')
        self.assertEqual(stub.execute(argv, b'', descriptor=self.descriptor, manifests=FIXTURE, log=self.log),
                         b'{"items":[],"total_count":0}\n')
        self.assertTrue(self.rows()[-1]['accepted'])
        variants = [(argv[:-1] + [changed], b'') for changed in (
            route.replace('&page=1', '&page=2'), route.replace('TestFixture', 'TestOther'),
            route.replace('fixture%2Fone-leaf', 'fixture%2Fother'),
            route.replace('?q=', '?per_page=100&q=').replace('&per_page=100&page=1', '&page=1'))]
        variants += [([*argv[:2], 'elsewhere', *argv[3:]], b''),
                     ([*argv[:4], 'POST', route], b''), (argv + ['--paginate'], b''), (argv, b'{}')]
        for request, data in variants:
            with self.subTest(request=request, data=data):
                before = len(self.rows())
                with self.assertRaisesRegex(stub.Refused, '^unlisted fixture request$'):
                    stub.execute(request, data, descriptor=self.descriptor, manifests=FIXTURE, log=self.log)
                self.assertEqual(len(self.rows()), before + 1)
                self.assertFalse(self.rows()[-1]['accepted'])
        for world in ('ci-success-v1', 'reply-held-v1'):
            self.world(world)
            with self.assertRaisesRegex(stub.Refused, '^unlisted fixture request$'):
                stub.execute(argv, b'', descriptor=self.descriptor, manifests=FIXTURE, log=self.log)
            self.assertEqual(len(self.rows()), 1)
            self.assertFalse(self.rows()[0]['accepted'])

    def test_descriptor_and_file_boundaries_fail_closed(self):
        original = self.descriptor.read_bytes()
        for raw, reason in ((b'{}', 'unknown descriptor'),
                (original + b' ', 'unknown descriptor'),
                (b'x' * 1025, 'file changed or exceeds bound'),
                (original.replace(b'ci-success', b'ci-unknown'), 'unknown descriptor'),
                (original.replace(b'd81563db', b'00000000'), 'descriptor hash differs')):
            with self.subTest(reason=reason, raw=raw[:64]):
                self.descriptor.chmod(0o600); self.descriptor.write_bytes(raw)
                self.descriptor.chmod(0o444)
                with self.assertRaisesRegex(stub.Refused, '^' + reason + '$'):
                    stub.load(self.descriptor, FIXTURE)
        self.descriptor.chmod(0o600); self.descriptor.write_bytes(original)
        with self.assertRaisesRegex(stub.Refused, '^descriptor must be read-only$'):
            stub.load(self.descriptor, FIXTURE)
        self.descriptor.unlink(); self.descriptor.symlink_to(FIXTURE / 'ci-success-v1.descriptor.json')
        with self.assertRaises(OSError): stub.load(self.descriptor, FIXTURE)
        self.descriptor.unlink(); self.descriptor.write_bytes(original); self.descriptor.chmod(0o444)
        linked = self.base / 'linked'; os.link(self.descriptor, linked)
        with self.assertRaises(stub.Refused): stub.load(self.descriptor, FIXTURE)
        linked.unlink()
        self.descriptor.unlink(); os.mkfifo(self.descriptor)
        with self.assertRaises(stub.Refused): stub.load(self.descriptor, FIXTURE)
        self.descriptor.unlink(); self.descriptor.write_bytes(original); self.descriptor.chmod(0o444)
        manifests = self.base / 'manifests'; shutil.copytree(FIXTURE, manifests)
        (manifests / 'ci-success-v1.json').write_text('{}')
        with self.assertRaises(stub.Refused): stub.load(self.descriptor, manifests)

    def test_source_replacement_parent_links_and_foreign_observations_refuse(self):
        original = self.descriptor.read_bytes()
        real_stat = stub.os.stat
        replaced = False
        def replace(path, **kwargs):
            nonlocal replaced
            if Path(path) == self.descriptor and not replaced:
                replaced = True
                self.descriptor.unlink(); self.descriptor.write_bytes(original)
                self.descriptor.chmod(0o444)
            return real_stat(path, **kwargs)
        with patch.object(stub.os, 'stat', side_effect=replace), self.assertRaises(stub.Refused):
            stub.read_file(self.descriptor, 1024, owned=True)
        moved = self.root / 'original-observations'
        self.descriptor.parent.rename(moved)
        self.descriptor.parent.symlink_to(moved, target_is_directory=True)
        with self.assertRaises(OSError): stub.load(self.descriptor, FIXTURE)
        self.descriptor.parent.unlink(); moved.rename(self.descriptor.parent)
        for raw in (b'[]\n', b'{}\n', b'{"accepted":true,"case":"foreign"}\n'):
            self.log.write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises(stub.Refused):
                stub.execute(['api','--hostname','github.com','--method','GET','user'], b'',
                             descriptor=self.descriptor, manifests=FIXTURE, log=self.log)
        self.log.unlink()
        with self.assertRaises(FileNotFoundError):
            stub.execute(['api','--hostname','github.com','--method','GET','user'], b'',
                         descriptor=self.descriptor, manifests=FIXTURE, log=self.log)

    def test_log_bounds_private_raw_capture_and_production_recovery_rejection(self):
        for ordinal in range(1, 257):
            try:
                stub.execute(['api','--hostname','github.com','--method','GET','user'], b'',
                             descriptor=self.descriptor, manifests=FIXTURE, log=self.log)
            except stub.Refused as error:
                self.fail(f'observation {ordinal} refused with {len(self.rows())} retained rows: {error}')
        full = self.log.read_bytes()
        with self.assertRaisesRegex(stub.Refused, '^observation log bound or incomplete$'):
            stub.execute(['api','--hostname','github.com','--method','GET','user'], b'',
                         descriptor=self.descriptor, manifests=FIXTURE, log=self.log)
        self.assertEqual(self.log.read_bytes(), full, '257th response must refuse before append')
        raw = stub.read_file(self.log, stub.LOG_LIMIT, owned=True)
        evidence = self.base / 'private-evidence'; evidence.mkdir(mode=0o700)
        target = evidence / 'fixture-gh-stopped-1.jsonl'
        with target.open('xb') as stream: stream.write(raw)
        target.chmod(0o400)
        self.assertEqual(stub.sha(target.read_bytes()), stub.sha(raw))
        self.assertEqual(len(raw.splitlines()), 256)
        self.assertLess(len(raw), 131072)
        with self.assertRaisesRegex(recovery.RecoveryError, 'not retained'):
            recovery.classify('repositories/' + 'a' * 64 + '/cf-workflows/fixture-observations/gh.jsonl')
        self.log.write_bytes(b'partial')
        self.assertEqual(stub.read_file(self.log, stub.LOG_LIMIT, owned=True), b'partial')
        with self.assertRaises(stub.Refused):
            stub.execute(['api','--hostname','github.com','--method','GET','user'], b'',
                         descriptor=self.descriptor, manifests=FIXTURE, log=self.log)
        self.log.write_bytes(b'x' * (stub.LOG_LIMIT + 1))
        with self.assertRaises(stub.Refused): stub.read_file(self.log, stub.LOG_LIMIT, owned=True)
        self.log.chmod(0o666)
        with self.assertRaises(stub.Refused): stub.observe([], False, {'case':'ci-success-v1'}, 'x', self.log)
        # This is a raw-reader proof only, without runtime qualification.

    def test_postappend_log_authority_drift_refuses_before_response(self):
        argv = ['api','--hostname','github.com','--method','GET','user']
        real_fsync = stub.os.fsync
        for injury in ('mode', 'hardlink', 'parent-mode', 'ancestor-symlink', 'ancestor-replaced', 'capture-error'):
            with self.subTest(injury=injury):
                self.world('ci-success-v1')
                parent = self.log.parent
                moved = parent.with_name('moved-observations')
                linked = self.base / 'linked-log'
                called = []
                def injure(fd):
                    real_fsync(fd)
                    called.append(fd)
                    if injury == 'mode': self.log.chmod(0o666)
                    elif injury == 'hardlink': os.link(self.log, linked)
                    elif injury == 'parent-mode': parent.chmod(0o777)
                    elif injury in ('ancestor-symlink', 'ancestor-replaced'):
                        parent.rename(moved)
                        if injury == 'ancestor-symlink': parent.symlink_to(moved, target_is_directory=True)
                        else:
                            parent.mkdir(mode=0o700)
                            (moved / self.log.name).rename(self.log)
                    else: raise OSError('controlled witness capture failure')
                try:
                    with patch.object(stub.os, 'fsync', side_effect=injure):
                        with self.assertRaises((stub.Refused, OSError)):
                            stub.execute(argv, b'', descriptor=self.descriptor, manifests=FIXTURE, log=self.log)
                    self.assertEqual(len(called), 1)
                    # Refusal preserves the appended witness; it emits no service response.
                    self.assertEqual(len(self.rows()), 1)
                    self.assertTrue(self.rows()[0]['accepted'])
                finally:
                    if linked.exists(): linked.unlink()
                    if injury == 'ancestor-symlink' and parent.is_symlink(): parent.unlink(); moved.rename(parent)
                    elif injury == 'ancestor-replaced' and moved.exists():
                        self.log.rename(moved / self.log.name); parent.rmdir(); moved.rename(parent)
                    parent.chmod(0o700); self.log.chmod(0o600)
                self.assertEqual(stat.S_IMODE(self.log.stat().st_mode), 0o600)

    def test_ordinary_subprocess_cli_has_no_path_or_environment_selection(self):
        result = subprocess.run([sys.executable, '-B', str(FIXTURE / 'fake_gh.py'),
            'api','--hostname','github.com','--method','GET','user'], input=b'', capture_output=True,
            timeout=2, env={'PATH': os.defpath, 'CI_GRANT_SCENARIO': str(self.descriptor)})
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (73, b'', b'CI/grant fixture refused request\n'))
        self.assertEqual(self.log.read_bytes(), b'')


class CIHelperState(Fixture):
    def test_genuine_success_ci_action_records_original_sqlite_deadline(self):
        _, plan, ledger = self.plan()
        first = action.dispatch('ci', self.root, self.provider, ledger, plan, {'_operation':'fixture-ci-1'})
        second = action.dispatch('ci', self.root, self.provider, ledger, plan, {'_operation':'fixture-ci-2'})
        self.assertEqual((first['status'], first['ready'], first['outcome']), ('success', True, 'success'))
        self.assertEqual(first['original_deadline'], second['original_deadline'])
        rows = ledger.db.execute('SELECT operation,head,status FROM ci_observations ORDER BY operation').fetchall()
        self.assertEqual([tuple(row) for row in rows], [('fixture-ci-1',HEAD,'success'),('fixture-ci-2',HEAD,'success')])
        self.assertTrue(all(row['accepted'] for row in self.rows()))

    def test_failed_attempt_empty_search_stays_failed_with_original_deadline(self):
        self.world('ci-failure-v1')
        _, plan, ledger = self.plan()
        route = 'search/issues?q=repo%3Afixture%2Fone-leaf+is%3Aissue+is%3Aopen+%22TestFixture%22&per_page=100&page=1'
        argv = ['gh','api','--hostname','github.com','--method','GET',route]
        results = []
        for number in (1, 2):
            before = len(self.calls)
            result = action.dispatch('ci', self.root, self.provider, ledger, plan,
                                     {'_operation':'fixture-ci-failed-' + str(number)})
            results.append(result)
            self.assertEqual((result['status'],result['ready'],result['classifications'],result['outcome'],result['repair']),
                             ('failed',False,[],'failure',False))
            self.assertEqual(result['rejected'], [])
            calls = [call for call, _ in self.calls[before:]]
            self.assertEqual([call for call in calls if any(arg.startswith('search/issues?') for arg in call)], [argv])
            self.assertEqual(calls[-4:], [
                ['gh','api','--hostname','github.com','--method','GET','repos/fixture/one-leaf/actions/runs/702'],
                ['gh','api','--hostname','github.com','--method','GET','repos/fixture/one-leaf/actions/jobs/802'],
                ['gh','run','view','702','--job','802','--attempt','1','--log-failed','--repo','github.com/fixture/one-leaf'], argv])
            self.assertEqual(self.rows()[-1], {'accepted':True,'case':'ci-failure-v1',
                'descriptor_sha256':stub.ALLOWED['ci-failure-v1'][0], 'argv_sha256':stub.sha(stub.canonical(argv[1:])),
                'category':'api','method':'GET','route_sha256':stub.sha(route.encode())})
        self.assertEqual(results[0]['original_deadline'], results[1]['original_deadline'])
        self.assertEqual([tuple(row) for row in ledger.db.execute(
            'SELECT operation,head,status FROM ci_observations ORDER BY operation')],
            [('fixture-ci-failed-1',HEAD,'failed'),('fixture-ci-failed-2',HEAD,'failed')])
        before = len(self.calls)
        self.assertEqual(self.provider.pages('search/issues?q=repo%3Afixture%2Fone-leaf%20is%3Aissue%20is%3Aopen%20%22TestFixture%22', key='items'), [])
        self.assertEqual(self.calls[before:], [(argv, None)])
        from prfix.registry import Registry
        registry = Registry(self.root)
        self.addCleanup(registry.close)
        saved = registry.failed_at('github.com/fixture/one-leaf', HEAD)
        logs = 'fixture-tests\ttest\t--- FAIL: TestFixture (0.00s)\nfixture-tests\ttest\tfixture assertion failed\n'
        self.assertEqual([(row['head'],row['workflow'],row['job'],row['run_id'],row['job_id'],row['attempt'],row['test'],row['logs_sha256']) for row in saved],
                         [(HEAD,WORKFLOW,'fixture-tests','702','802',1,'TestFixture',ci.digest(logs))])
        self.assertTrue(all(row['accepted'] for row in self.rows()))

    def test_real_parser_rejects_foreign_check_job_head_attempt_and_totals(self):
        observation = self.provider.observe_ci(capture.identity(URL), HEAD)
        self.assertEqual(observation['checks'][0]['attempt'], 1)
        for field in ('check-head','job-head','run','job','attempt','total'):
            changed = copy.deepcopy(self.manifest)
            prefix = 'repos/fixture/one-leaf/'
            if field == 'check-head': changed['get'][prefix+f'commits/{HEAD}/check-runs?filter=latest&per_page=100&page=1']['check_runs'][0]['head_sha']='b'*40
            elif field == 'total': changed['get'][prefix+f'commits/{HEAD}/check-runs?filter=latest&per_page=100&page=1']['total_count']=2
            else:
                key = {'job-head':'head_sha','run':'run_id','job':'id','attempt':'run_attempt'}[field]
                changed['get'][prefix+'actions/jobs/801'][key] = 'b'*40 if field=='job-head' else 0
            def malformed(root, argv, data=None, **kwargs):
                if argv[0] != 'gh': return self.original_run(root, argv, data, **kwargs)
                self.assertEqual(set(kwargs), {'env', 'export_deadline'})
                self.assertIs(kwargs['export_deadline'], True)
                return stub.reply(argv[1:], data or b'', changed)
            with self.subTest(field=field), patch.object(capture, 'run', side_effect=malformed), self.assertRaises(ValueError):
                self.provider.observe_ci(capture.identity(URL), HEAD)

    def test_expired_original_deadline_refuses_without_refresh_or_external_read(self):
        _, plan, ledger = self.plan()
        plan['options']['ci'].update(timeout_seconds=1, max_pending_extensions=0)
        original = ledger.deadline('ci:' + plan['logical_run'], 1, start=time.time() - 2)
        before = len(self.calls)
        with self.assertRaisesRegex(TimeoutError, 'retained CI deadline exhausted'):
            ci.observe(self.provider, plan, ledger, 'expired-observation')
        self.assertEqual(len(self.calls), before)
        self.assertEqual(ledger.deadline('ci:' + plan['logical_run'], 1), original)


class ConfiguredPolicyAndReply(Fixture):
    def test_public_policy_projects_to_reachable_genuine_exception_proof(self):
        self.world('ci-failure-v1')
        selected = policy()
        admitted, plan, ledger = self.plan(selected=selected)
        self.assertEqual({key: admitted['inputs']['ci'][key] for key in selected}, selected)
        result = action.dispatch('ci', self.root, self.provider, ledger, plan, {'_operation':'fixture-policy'})
        self.assertEqual((result['status'],result['outcome']), ('success','accepted_exceptions'))
        self.assertTrue(result['classifications'][0]['verified'])
        self.assertEqual(self.provider.observe_ci(plan['pr'],HEAD)['checks'][0]['conclusion'], 'failure')
        for field in ('rule','workflow','job','run_id','attempt'):
            changed = copy.deepcopy(plan)
            changed['options']['ci']['classifications'][0][field] = 2 if field=='attempt' else 'foreign'
            refused = ci.classify_current(self.provider, changed, self.provider.observe_ci(plan['pr'],HEAD))
            self.assertEqual(refused['status'], 'failed')
            self.assertTrue(refused['rejected'])
        self.assertFalse(any(any(arg.startswith('search/issues?') for arg in argv) for argv, _ in self.calls))

    def responder(self):
        self.world('reply-held-v1')
        _, plan, ledger = self.plan('dk-pr-feedback-reply')
        [task] = plan['tasks']
        claimed = action.dispatch('claim',self.root,self.provider,ledger,plan,{'task':task['id']})
        self.assertTrue(claimed['invoke'])
        view = feedback.View(plan['pr'],self.provider.capture(plan['pr']))
        self.assertEqual(set(view.sources), {'comment:400'})
        source = view.sources['comment:400']
        report = {'complete':True,'findings':[],'blockers':[],
            'evidence':[{'id':'source','path':'source.txt','sha256':self.commits['source_sha256']}],
            'checklist':[{'id':item['id'],'status':'completed','evidence':['source']} for item in CHECKLIST],
            'deliverables':{'feedback':{'assessments':[{'source':'comment:400',
                'fingerprint':feedback.View.fingerprint(source),'requests':[{'id':'explain',
                'excerpt':'Please explain the one fixture change in source.txt.','addressee':'author',
                'implementation':'none','response':{'disposition':'reply'}}]}],
                'replies':[{'source':'comment:400','body':'source.txt records one fixture change from the baseline.'}]}}}
        accepted = action.dispatch('native_accept',self.root,self.provider,ledger,plan,
            {'claim':claimed['claim'],'round':0,'results':{
                'initial':{'status':'succeeded','output':{'agent':AGENT,'report':report,'status':'succeeded'}},
                'retry':{'status':'skipped'},'checklist':{'status':'skipped'}}})
        self.assertTrue(accepted['complete'], accepted)
        listed = action.dispatch('publication_list',self.root,self.provider,ledger,plan,{'kind':'responses'})
        self.assertEqual(len(listed['items']),1)
        return plan, ledger, claimed, listed

    def denied_reply(self, field):
        plan, ledger, _, listed = self.responder()
        from prfix.publication import PublicationError
        denied = copy.deepcopy(plan)
        proposal = copy.deepcopy(listed['items'][0])
        if field == 'grant': del denied['authorizations']['reply']
        elif field == 'permission': denied['options']['permissions']['reply_to_feedback'] = False
        else: proposal['payload']['body'] = 'An unrelated unaccepted draft.'
        with self.assertRaises(PublicationError):
            action.dispatch('publication_prepare',self.root,self.provider,ledger,denied,{'proposal':proposal})
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM publication_intents').fetchone()[0],0)
        self.assertTrue(all(row['accepted'] for row in self.rows()))

    def test_missing_grant_cannot_prepare_reply(self):
        self.denied_reply('grant')

    def test_disabled_permission_cannot_prepare_reply(self):
        self.denied_reply('permission')

    def test_unrelated_draft_cannot_prepare_reply(self):
        self.denied_reply('draft')

    def test_real_responder_acceptance_prepares_original_held_audience_claim(self):
        plan, ledger, claimed, listed = self.responder()
        prepared = action.dispatch('publication_prepare',self.root,self.provider,ledger,plan,{'proposal':listed['items'][0]})
        self.assertTrue(prepared['invoke'])
        held = action.dispatch('claim',self.root,self.provider,ledger,plan,
            {'publication':prepared['id'],'task':'publication_audience'})
        self.assertTrue(held['invoke'])
        self.assertNotEqual(held['claim'],claimed['claim'])
        audience = app._claim(ledger, held['claim'])
        assigned = read_artifact(self.root, audience['assignment'])
        self.assertEqual(assigned['task']['kind'], 'publication_audience')
        self.assertEqual(assigned['task']['publication'], {'id':prepared['id'], 'fingerprint':prepared['fingerprint']})
        self.assertNotEqual(audience['task'], app._claim(ledger, claimed['claim'])['task'])
        self.assertFalse(audience['agent'])
        self.assertEqual(ledger.db.execute("SELECT state FROM publication_intents").fetchone()[0], 'prepared')
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0],1)
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM publication_effects').fetchone()[0],0)
        self.assertEqual(ledger.db.execute("SELECT count(*) FROM claims WHERE state='claimed'").fetchone()[0],1)
        self.assertTrue(all(row['accepted'] for row in self.rows()))
        self.assertFalse(plan['options']['permissions']['resolve_threads'])
        self.assertNotIn('resolve_thread',plan['authorizations'])
        # No audience result or worker identity is invented: this is a genuine held claim, not native execution.
