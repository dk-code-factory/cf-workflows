"""Fresh installed helper processes reuse accepted state without native dispatch.

Only GitHub capture is substituted. The supplied native report is synthetic;
this does not qualify an engine controller, native dispatch, provider or SDK.
"""
from contextlib import closing, contextmanager
import copy
import ctypes
import hashlib
import json
import os
from pathlib import Path
import shlex
import signal
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cf_workflows import dk_pr_fix
from test_dk_pr_fix_runtime import GIT_ENV, PreflightFixture, git


def child_pids():
    return [int(value) for value in Path(f'/proc/self/task/{os.getpid()}/children').read_text().split()]


def signal_owned_child(pid, signum):
    # No other reaper runs in this exclusive test scope. WNOWAIT keeps the
    # direct-child PID reserved through its last signal; never signal a PGID.
    os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    try:
        os.kill(pid, signum)
    except ProcessLookupError:
        pass


@contextmanager
def owned_children():
    """Adopt this isolated helper's separate-session children on forced exit."""
    if not sys.platform.startswith('linux') or signal.getsignal(signal.SIGCHLD) != signal.SIG_DFL:
        raise RuntimeError('helper supervision requires Linux and exclusive child reaping')
    if child_pids():
        raise RuntimeError('helper supervision refuses preexisting children')
    libc = ctypes.CDLL(None, use_errno=True)
    previous = ctypes.c_int()
    if libc.prctl(37, ctypes.byref(previous), 0, 0, 0) or libc.prctl(36, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), 'cannot establish scoped child subreaper')
    reaped = []
    try:
        yield reaped
    finally:
        try:
            deadline = time.monotonic() + 1
            while children := child_pids():
                for pid in children:
                    signal_owned_child(pid, signal.SIGKILL)
                    if os.waitpid(pid, os.WNOHANG)[0]:
                        reaped.append(pid)
                if time.monotonic() >= deadline:
                    raise RuntimeError('owned helper descendants exceeded cleanup grace')
                time.sleep(.005)
        finally:
            if libc.prctl(36, previous.value, 0, 0, 0):
                raise OSError(ctypes.get_errno(), 'cannot restore child subreaper setting')


def run_helper(argv, *, audit=None, **kwargs):
    """Three seconds of useful work, then .75s to unwind capture.run cleanup."""
    audit = {} if audit is None else audit
    with owned_children() as reaped:
        child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True,
                                 **{key: value for key, value in kwargs.items() if key != 'input'})
        audit.update(helper_pid=child.pid, forced=False, adopted_reaped=reaped)
        expired = None
        try:
            try:
                output, errors = child.communicate(kwargs.get('input'), timeout=3)
            except subprocess.TimeoutExpired as error:
                expired = error
                signal_owned_child(child.pid, signal.SIGINT)
                try:
                    output, errors = child.communicate(timeout=.75)
                except subprocess.TimeoutExpired:
                    audit['forced'] = True
                    signal_owned_child(child.pid, signal.SIGKILL)
                    child.wait(timeout=1)
                    output = errors = ''
        finally:
            if child.returncode is None:
                signal_owned_child(child.pid, signal.SIGKILL)
                child.wait(timeout=1)
            for stream in (child.stdin, child.stdout, child.stderr):
                if stream is not None:
                    stream.close()
    if expired is not None:
        raise subprocess.TimeoutExpired(argv, 3, output=output, stderr=errors)
    return subprocess.CompletedProcess(argv, child.returncode, output, errors)


PROCESS = r'''
import copy, json, os, sys
from pathlib import Path
spec = json.loads(Path(sys.argv[1]).read_text())
sys.path.insert(0, spec['helpers'])

class CaptureOnly:
    read_only = False
    last_capture = None
    calls = 0
    def capture(self, pr):
        if pr['url'] != spec['pr']:
            raise AssertionError('unexpected PR capture')
        self.calls += 1
        self.last_capture = copy.deepcopy(spec['evidence'])
        return self.last_capture
    def request(self, method, path, payload=None):
        from prfix.decisions import ISSUE_QUERY
        if not (method, path, payload) == ('POST', 'graphql', {'query': ISSUE_QUERY,
                'variables': {'owner': 'owner', 'name': 'repo', 'number': 7}}):
            raise AssertionError('unconfigured fixture request')
        repo = {'id': 'R_fixture', 'nameWithOwner': 'owner/repo', 'url': 'https://github.com/owner/repo'}
        return {'data': {'repository': {**repo, 'pullRequest': {
            'id': 'PR_fixture', 'fullDatabaseId': '117', 'number': 7, 'url': 'https://github.com/owner/repo/pull/7',
            'headRefOid': spec['evidence']['metadata']['head']['sha'], 'repository': repo,
            'closingIssuesReferences': {'totalCount': 0, 'nodes': [], 'pageInfo': {
                'hasNextPage': False, 'hasPreviousPage': False, 'startCursor': None, 'endCursor': None}}}}}}

    def __getattr__(self, name):
        raise AssertionError('unconfigured GitHub operation: ' + name)

provider = CaptureOnly()
from prfix import capture
capture.GitHub = lambda root: provider
import action
sys.argv = ['action.py', 'invoke']
try:
    action.main()
finally:
    modules = sorted({module.__file__ for name, module in sys.modules.items()
                      if name == 'action' or name.startswith('prfix')})
    with Path(spec['audit']).open('a') as stream:
        stream.write(json.dumps({'pid': os.getpid(), 'captures': provider.calls,
                                 'modules': modules}) + '\n')
'''


class InstalledHelperReuse(PreflightFixture):
    def helper(self, operation, inputs):
        number = len(self.calls) + 1
        key = f'helper-operation-{number}/synthetic-session-{number}'
        envelope = {'protocol': 'action-v1', 'phase': 'execute',
                    'input': {'operation': operation, 'payload': inputs},
                    'context': {'operation_key': key,
                                'execution_fingerprint': 'synthetic-admitted-helper-execution'}}
        environment = {'PATH': os.environ.get('PATH', ''), 'HOME': str(self.home), **GIT_ENV,
                       'CF_WORKFLOWS_STATE': str(self.namespace)}
        started = time.monotonic()
        supervision = {}
        child = run_helper([sys.executable, '-I', '-B', '-c', PROCESS, str(self.spec)],
            cwd=self.repo, env=environment, input=json.dumps(envelope), audit=supervision)
        self.assertFalse(supervision['forced'])
        self.assertEqual(supervision['adopted_reaped'], [])
        self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
        audit = json.loads(self.audit.read_text().splitlines()[-1])
        self.assertTrue(audit['modules'])
        for module in audit['modules']:
            self.assertTrue(Path(module).is_relative_to(self.clean), module)
        self.calls.append({'operation': operation, 'operation_key': key,
                           'seconds': time.monotonic() - started, **audit})
        response = json.loads(child.stdout)
        self.calls[-1]['result_evidence'] = response['result']['evidence']
        self.assertEqual((response['protocol'], response['phase']), ('action-v1', 'execute'))
        return response['result']['output']

    def journal(self):
        [path] = (self.namespace / 'runs').glob('*.sqlite')
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1)) as database:
            database.row_factory = sqlite3.Row
            return {table: [dict(row) for row in database.execute('SELECT * FROM ' + table + ' ORDER BY rowid')]
                    for table in ('claims', 'accepted_reports', 'submissions', 'reservations', 'review_rounds')}

    def test_fresh_helpers_reuse_one_accepted_claim(self):
        (self.repo / 'code.py').write_text('value = 1\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-q', '-m', 'Initial')
        target = git(self.repo, 'rev-parse', 'HEAD')
        (self.repo / 'code.py').write_text('value = 2\n')
        git(self.repo, 'commit', '-q', '-am', 'Change')
        head = git(self.repo, 'rev-parse', 'HEAD')
        before = dk_pr_fix.verify_installation(self.clean)
        prepared = self.preflight(install=self.clean)
        self.assertEqual(prepared['preflight'], 'admitted', prepared)
        dk_pr_fix.stage_request(prepared)
        self.namespace = Path(prepared['state']['namespace'])
        self.assertFalse(self.namespace.is_relative_to(self.repo))
        self.assertFalse(self.namespace.is_relative_to(self.clean))
        self.calls = []
        self.audit, self.spec = self.base / 'processes.jsonl', self.base / 'capture.json'
        metadata = {'html_url': self.request['pr'], 'number': 7, 'state': 'open',
                    'merged': False, 'draft': False, 'title': 'Fix', 'body': 'Fixture', 'updated_at': 'now',
                    'user': {'id': 1, 'login': 'owner'},
                    'head': {'sha': head, 'ref': 'fix', 'repo': {'full_name': 'owner/repo'}},
                    'base': {'sha': target, 'ref': 'main', 'repo': {'full_name': 'owner/repo'}}}
        evidence = {'metadata': metadata, 'viewer': {'id': 1, 'login': 'owner'},
                    'comments': [], 'reviews': [], 'inline': [], 'threads': []}
        self.spec.write_text(json.dumps({'helpers': str(self.clean / 'workflows/helpers'),
            'pr': prepared['state']['request_document']['pr'], 'evidence': evidence, 'audit': str(self.audit)}))
        snapshot = self.helper('snapshot_request', {'request': prepared['inputs']['request']})
        controls = {key: value for key, value in prepared['inputs'].items() if key != 'request'}
        planned = self.helper('prepare', {'snapshot': snapshot['snapshot'], 'controls': controls})
        plan = json.loads((self.namespace / planned['plan']).read_text())
        task = next(task for task in plan['tasks'] if task['kind'] == 'review')
        self.assertTrue(task['cacheable'])
        claim_inputs = {'plan': planned['plan'], 'task': task['id'], 'cycle': 1, 'publication': ''}
        first = self.helper('claim', claim_inputs)
        self.assertTrue(first['invoke'])
        self.assertFalse(first['complete'])
        report = {'complete': True, 'checklist': [
            {'id': item['id'], 'status': 'completed', 'evidence': ['source']} for item in task['checklist']],
            'findings': [], 'blockers': [], 'evidence': [{'id': 'source', 'path': 'AGENTS.md',
                'sha256': hashlib.sha256((self.repo / 'AGENTS.md').read_bytes()).hexdigest()}],
            'deliverables': {'fixture': 'synthetic native report; no controller or SDK'}}
        accepted = self.helper('accept', {'plan': planned['plan'], 'claim': first['claim'],
            'agent': 'agent_' + '1' * 32, 'report': report})
        self.assertTrue(accepted['complete'])
        retained = self.journal()
        [claim] = retained['claims']
        self.assertEqual((claim['id'], claim['state'], claim['report']),
                         (first['claim'], 'complete', accepted['report']))
        self.assertTrue(claim['coverage'])
        [accepted_row] = retained['accepted_reports']
        self.assertEqual((accepted_row['reference'], accepted_row['fingerprint']),
                         (accepted['report'], claim['coverage']))
        self.assertEqual(json.loads(accepted_row['report']), report)
        [submission] = retained['submissions']
        self.assertEqual((submission['claim_id'], submission['round']), (first['claim'], 0))
        [allowance] = retained['reservations']
        self.assertEqual((allowance['name'], allowance['amount']), ('review_cycles', 1))
        self.assertEqual(len(retained['review_rounds']), 1)
        accepted_bytes = (self.namespace / accepted['report']).read_bytes()
        reused = self.helper('claim', copy.deepcopy(claim_inputs))
        self.assertEqual((reused['invoke'], reused['complete'], reused['claim'], reused['report']),
                         (False, True, first['claim'], accepted['report']))
        self.assertEqual(self.journal(), retained)
        self.assertEqual((self.namespace / accepted['report']).read_bytes(), accepted_bytes)
        self.assertEqual([call['operation'] for call in self.calls],
                         ['snapshot_request', 'prepare', 'claim', 'accept', 'claim'])
        self.assertEqual(len({call['pid'] for call in self.calls}), 5)
        self.assertEqual(len({call['operation_key'] for call in self.calls}), 5)
        self.assertEqual(len({call['result_evidence'].get('operation',
            call['result_evidence'].get('preparation')) for call in self.calls}), 5)
        self.assertEqual([call['captures'] for call in self.calls], [0, 1, 1, 1, 1])
        self.assertEqual(dk_pr_fix.verify_installation(self.clean), before)
        self.assertEqual(git(self.repo, 'status', '--porcelain', '--ignored'), '')
        print(json.dumps({'helper_processes': self.calls, 'claim_id': claim['id'],
            'accepted_report': accepted['report'], 'coverage': claim['coverage'],
            'consumed_review_cycles': allowance['amount'], 'completed_logical_claims': 1,
            'installation_closure': before, 'native_evidence': 'explicitly synthetic; no dispatch'}))


DEADLINE_PROCESS = r'''
import json, os, signal, sys
from pathlib import Path
spec = json.loads(Path(sys.argv[1]).read_text())
sys.path.insert(0, spec['helpers'])
from prfix.capture import run
Path(spec['started']).write_text(json.dumps({'pid': os.getpid(),
    'capture_module': sys.modules[run.__module__].__file__}))
if spec['resistant']:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
try:
    run(Path.cwd(), ['git', '-c', 'alias.fixture-wait=' + spec['alias'], 'fixture-wait'])
finally:
    Path(spec['unwound']).write_text('actual capture.run finally returned')
'''

BLOCKING_GIT_ALIAS = r'''
import json, os, signal, sys, time
from pathlib import Path
def birth(pid):
    return Path('/proc', str(pid), 'stat').read_text().rsplit(') ', 1)[1].split()[19]
git = os.getsid(0)
Path(sys.argv[1]).write_text(json.dumps({'git_pid': git, 'git_birth': birth(git),
    'pid': os.getpid(), 'birth': birth(os.getpid()), 'group': os.getpgrp()}))
# Independent self-bound if the harness under test fails before cleanup.
signal.alarm(8)
time.sleep(8)
'''


class HelperDeadline(PreflightFixture):
    def test_deadline_unwinds_real_git_capture_and_reaps_forced_descendants(self):
        before = dk_pr_fix.verify_installation(self.clean)
        blocker = self.base / 'bounded git alias.py'
        blocker.write_text(BLOCKING_GIT_ALIAS)
        receipts = []
        for resistant in (False, True):
            with self.subTest(resistant=resistant), owned_children():
                identity = self.base / ('git identity ' + str(resistant))
                unwound = self.base / ('capture unwound ' + str(resistant))
                imported = self.base / ('capture imported ' + str(resistant))
                spec = self.base / ('deadline ' + str(resistant) + '.json')
                spec.write_text(json.dumps({'helpers': str(self.clean / 'workflows/helpers'),
                    'alias': '!' + shlex.join([sys.executable, '-I', '-B', str(blocker), str(identity)]),
                    'resistant': resistant, 'unwound': str(unwound), 'started': str(imported)}))
                audit = {}
                started = time.monotonic()
                with self.assertRaises(subprocess.TimeoutExpired):
                    run_helper([sys.executable, '-I', '-B', '-c', DEADLINE_PROCESS, str(spec)],
                        cwd=self.repo, env={'PATH': os.environ.get('PATH', ''), **GIT_ENV}, audit=audit)
                elapsed = time.monotonic() - started
                observed = json.loads(identity.read_text())
                source = json.loads(imported.read_text())
                self.assertEqual(source['pid'], audit['helper_pid'])
                self.assertTrue(Path(source['capture_module']).is_relative_to(self.clean))
                self.assertNotEqual(observed['git_pid'], audit['helper_pid'])
                self.assertEqual(observed['group'], observed['git_pid'])
                self.assertEqual(unwound.exists(), not resistant)
                self.assertEqual(audit['forced'], resistant)
                for pid, original in ((observed['git_pid'], observed['git_birth']),
                                      (observed['pid'], observed['birth'])):
                    path = Path('/proc', str(pid), 'stat')
                    current = path.read_text().rsplit(') ', 1)[1].split()[19] if path.exists() else None
                    self.assertNotEqual(current, original, 'original Git process must be gone and reaped')
                if resistant:
                    self.assertIn(observed['git_pid'], audit['adopted_reaped'])
                    self.assertIn(observed['pid'], audit['adopted_reaped'])
                self.assertLess(elapsed, 6)
                receipts.append({'resistant': resistant, 'seconds': elapsed, **observed,
                                 'capture_module': source['capture_module'], **audit})
        self.assertEqual(dk_pr_fix.verify_installation(self.clean), before)
        print(json.dumps({'helper_deadline_regression': receipts}))
