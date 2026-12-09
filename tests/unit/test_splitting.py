"""cf-workflows:dk-commit-split and dk-pr-split: commit organization and PR splitting (#34).

Disposable histories with mixed authors, a moved target, unrelated dirty files
and a disposable bare remote; a disposable splitting and run ledger per logical
run; the fail-closed fake engine of the configuration tests (claim-reconciled
native sessions) and the fail-closed fake GitHub of the publication tests.
Every unscripted session and unconfigured operation fails with no live
fallback. Each case asserts sessions, writes or pushes. These results do not
certify any engine, provider, host or GitHub conformance.
"""
from collections import Counter
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True  # Never add caches to the installed closure.
import dk_pr_fix as _helpers  # noqa: E402,F401  (puts the installed helpers and ported fixtures on sys.path)
import git_fixture  # noqa: E402
from prfix.core import Ledger as RunLedger  # noqa: E402
from cf_workflows import admission, dk_pr_fix, drafting, splitting  # noqa: E402
from test_configuration_skills import Engine, Transport, session  # noqa: E402
from test_dk_pr_fix_publication import LocalPublication, Transport as PublicationTransport  # noqa: E402
from test_drafting import message as commit_message  # noqa: E402
from test_semantic import verdict  # noqa: E402

PR = 'https://github.com/o/r/pull/7'
INVENTORY = {row['name']: row for row in json.loads((ROOT / 'baselines/inventory.json').read_text())['skills']}
GRANTS = {action: {'request_id': 'user-1', 'instruction': f'Allow {action}.', 'source': 'chat:1'}
          for action in ('push', 'create_pr', 'edit_pr')}
LOCAL = {'request_id': 'user-2', 'instruction': 'Reorganize my commits locally.', 'source': 'chat:2'}
ADA = ('Ada Lovelace', 'ada@example.invalid')
BOB = ('Bob Builder', 'bob@example.invalid')


def git(root, *args, author=ADA, date='1700000000 +0000'):
    env = {**git_fixture.environment(), 'GIT_AUTHOR_NAME': author[0], 'GIT_AUTHOR_EMAIL': author[1],
           'GIT_AUTHOR_DATE': date, 'GIT_COMMITTER_DATE': date}
    return subprocess.run(git_fixture.command('-c', 'commit.gpgsign=false', *args), cwd=root, check=True,
                          capture_output=True, env=env).stdout.decode().strip()


class GitHub(PublicationTransport):
    """Counted fake GitHub; created split PRs get their own numbers and the head of their pushed branch."""

    def __init__(self, remote):
        super().__init__()
        self.remote = remote

    def request(self, method, path, payload=None):
        if method == 'POST' and path == 'repos/o/r/pulls' and self.fault is None:
            self.counts['write'] += 1
            self.calls.append((method, path, copy.deepcopy(payload)))
            owner, branch = payload['head'].split(':', 1)
            head = git(self.remote, 'rev-parse', 'refs/heads/' + branch)
            result = {'number': 8 + len(self.split_pulls), 'state': 'open', 'draft': True, 'title': payload['title'],
                      'body': payload['body'], 'user': copy.deepcopy(self.ev['viewer']),
                      'head': {'sha': head, 'ref': branch, 'repo': {'full_name': 'o/r'}},
                      'base': copy.deepcopy(self.ev['metadata']['base'])}
            self.split_pulls.append(copy.deepcopy(result))
            return result
        return super().request(method, path, payload)


def assessed(task, reason='One logical change.'):
    return [{'commit': item['sha'], 'reason': reason} for item in task['context']['commits']]


def unchanged(task):
    return {'outcome': 'no_change', 'assessments': assessed(task), 'series': [], 'summary': 'Boundaries hold.',
            'questions': []}


class Fixture(unittest.TestCase):
    def setUp(self):
        git_fixture.isolate(self)
        temp = tempfile.TemporaryDirectory(prefix='cfw splitting ')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / 'target repo'
        self.remote = self.base / 'remote.git'
        self.repo.mkdir()
        git(self.base, 'init', '-q', '--bare', str(self.remote))
        git(self.repo, 'init', '-q', '-b', 'main')
        git(self.repo, 'config', 'user.name', ADA[0])
        git(self.repo, 'config', 'user.email', ADA[1])
        self.write('README.md', 'Project\n')
        self.write('docs/notes.md', 'Teh notes\n')
        self.write('other.txt', 'other\n')
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'Initial')
        git(self.repo, 'checkout', '-q', '-b', 'feature')
        self.write('lib/helper.py', 'def helper():\n    return 1\n')
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'Add helper\n\nSigned-off-by: Bob Builder <bob@example.invalid>',
            author=BOB, date='1700000100 +0000')
        self.foreign = git(self.repo, 'rev-parse', 'HEAD')
        self.write('src/feature.py', 'def feature():\n    return helper()\n')
        self.write('docs/notes.md', 'The notes\n')
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'Add feature and fix a typo', date='1700000200 +0000')
        self.write('src/feature.py', 'def feature():\n    return helper() + 1\n')
        git(self.repo, 'commit', '-q', '-am', 'fixup! Add feature', date='1700000300 +0000')
        self.head = git(self.repo, 'rev-parse', 'HEAD')
        self.tree = git(self.repo, 'rev-parse', 'HEAD^{tree}')
        git(self.repo, 'checkout', '-q', 'main')
        self.write('other.txt', 'other, moved on\n')
        git(self.repo, 'commit', '-q', '-am', 'Target moves on', date='1700000400 +0000')
        self.target = git(self.repo, 'rev-parse', 'HEAD')
        git(self.repo, 'checkout', '-q', 'feature')
        git(self.repo, 'push', '-q', str(self.remote), 'feature', 'main')
        self.engine = Engine()
        self.github = GitHub(self.remote)
        meta = self.github.ev['metadata']
        meta['head']['sha'], meta['base']['sha'] = self.head, self.target
        self.deployment = {'controller': {'run-timeout': '2h'},
                           'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                           'agents': {'codex': {'provider': 'fixture-provider', 'sandbox': 'workspace-write'}}}

    def write(self, rel, body):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        return path

    def dirty(self):
        """Unrelated staged, unstaged and untracked work that every local operation must keep."""
        self.write('README.md', 'Project, staged\n')
        git(self.repo, 'add', 'README.md')
        self.write('README.md', 'Project, staged and edited\n')
        self.write('scratch.txt', 'untracked\n')
        return self.status()

    def status(self):
        return (git(self.repo, 'status', '--porcelain=v1', '--untracked-files=all', '--', 'README.md', 'scratch.txt'),
                (self.repo / 'README.md').read_text(), git(self.repo, 'diff', '--cached', '--', 'README.md'))

    def configuration(self, *permissions):
        scope = {'id': 'me', 'selector': {'kind': 'personal', 'id': 'me'}, 'options': {},
                 'permissions': {action: True for action in permissions}, 'prompts': [], 'skills': [],
                 'preferences': []}
        return {'schema_version': 1, 'kind': 'configuration', 'suite': 'cf-workflows', 'revision': 'rev-1',
                'scopes': [scope], 'resources': [],
                'admission': {'structural': 'pending', 'semantic': None, 'request_id': None, 'context_digest': None,
                              'resource_digest': None, 'capability_digest': None, 'evidence_refs': []}}

    def transport(self, *sessions, validators=(), lose=0):
        self.fake = Transport(self.engine, sessions, validators=validators, lose=lose)
        return self.fake

    def calls(self, **expected):
        self.assertEqual(self.fake.calls, +Counter(expected))

    @staticmethod
    def audience(intent):
        return {'suitable': True, 'fingerprint': intent['fingerprint'], 'audience': 'Repository reviewers',
                'evidence': list(intent['intent']['sources'])}

    def remote_head(self, branch):
        return subprocess.run(git_fixture.command('--git-dir', str(self.remote), 'rev-parse', '--verify', '-q',
                                                  'refs/heads/' + branch), capture_output=True,
                              env=git_fixture.environment()).stdout.decode().strip() or None

    def authors(self, base, head):
        return git(self.repo, 'log', '--reverse', '--format=%an <%ae> %ad', '--date=raw', f'{base}..{head}').split('\n')


def reorganize(task):
    """Fix the typo first, then the feature with its fixup folded in: a tree-preserving reorder."""
    commits = [item['sha'] for item in task['context']['commits']]
    _, mixed, fixup = commits
    return {'outcome': 'reorganize', 'assessments': assessed(task, 'Mixed commit and a fixup.'), 'series': [
        {'message': 'Fix a typo in the notes\n', 'units': [{'commit': mixed, 'paths': ['docs/notes.md']}],
         'reason': 'An unrelated typo fix.'},
        {'message': 'Add the feature\n', 'units': [{'commit': mixed, 'paths': ['src/feature.py']},
                                                   {'commit': fixup, 'paths': ['src/feature.py']}],
         'reason': 'The feature with its fixup folded in.'}],
        'summary': 'Split the mixed commit and fold the fixup.', 'questions': []}


# -- Presets ---------------------------------------------------------------------------------------

class PresetAssets(unittest.TestCase):
    def test_baseline_bytes_options_and_presets(self):
        for name, entry in splitting.ENTRIES.items():
            digests = {item['path']: item['sha256'] for item in INVENTORY[name]['baseline_resources']}
            for host in ('claude', 'codex'):
                self.assertEqual(hashlib.sha256(entry['config'].encode()).hexdigest(),
                                 digests[f'{host}/skills/{name}/config.json'], name)
                self.assertEqual(hashlib.sha256(entry['role_prompt'].encode()).hexdigest(),
                                 digests[f'{host}/skills/{name}/prompts/default.md'], name)
            self.assertEqual(splitting.preset(name), {'tasks': [entry['adapter'], {'stage': 'publication'}],
                                                      'finalizers': [], 'reviewers': []})
            self.assertFalse(admission.BASELINE_ADAPTERS[entry['adapter']]['writes'])
            self.assertEqual(INVENTORY[name]['parity_status'], 'not_implemented')


# -- dk-commit-split -------------------------------------------------------------------------------

# -- dk-pr-split -----------------------------------------------------------------------------------

def scope(task, outcome='split', **split):
    paths = task['context']['changes']
    scopes = {path: 'unrelated' if path == 'docs/notes.md' else 'core' for path in paths}
    body = {'outcome': outcome, 'assessments': [{'path': path, 'scope': scopes[path], 'reason': 'r'} for path in paths],
            'splits': [], 'source_message': None, 'summary': 'Assessed.', 'questions': []}
    if outcome == 'split':
        body['splits'] = [{'id': 'notes', 'kind': 'unrelated', 'paths': ['docs/notes.md'], 'branch': 'split/notes',
                           'title': 'Fix a typo in the notes', 'body': 'Split from ' + PR + ' to keep it focused.',
                           'message': 'Fix a typo in the notes', 'reason': 'Unrelated to the feature.', **split}]
        body['source_message'] = 'Move the notes fix to its own pull request'
    return body


# -- Commit on request -----------------------------------------------------------------------------

if __name__ == '__main__':
    unittest.main()
