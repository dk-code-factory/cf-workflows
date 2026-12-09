"""cf-workflows:dk-pr-description, dk-commit-message and dk-issue: drafting and issue creation (#32).

Disposable repositories with and without templates, a disposable drafting ledger
and run ledger per logical run, the fail-closed fake engine of the configuration
tests (claim-reconciled native sessions) and the fail-closed fake GitHub of the
publication tests, extended with issue, label and assignee routes. Every
unscripted session and unconfigured operation fails with no live fallback. Each
case asserts sessions, transport calls or writes. These results do not certify
any engine, provider, host or GitHub conformance.
"""
from collections import Counter
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True  # Never add caches to the installed closure.
import dk_pr_fix as _helpers  # noqa: E402,F401  (puts the installed helpers and ported fixtures on sys.path)
import git_fixture  # noqa: E402
from prfix.core import Ledger as RunLedger  # noqa: E402
from prfix.publication import ISSUE_KINDS, Publication, PublicationError  # noqa: E402
from cf_workflows import admission, configuration, dk_pr_fix, drafting, semantic  # noqa: E402
from test_configuration_skills import Engine, Transport, session  # noqa: E402
from test_dk_pr_fix_publication import Transport as PublicationTransport  # noqa: E402
from test_publication import FakeGitHub  # noqa: E402

PR = 'https://github.com/o/r/pull/7'
REPOSITORY = 'github.com/o/r'
INVENTORY = {row['name']: row for row in json.loads((ROOT / 'baselines/inventory.json').read_text())['skills']}
GRANTS = {action: {'request_id': 'user-1', 'instruction': f'Allow {action}.', 'source': 'chat:1'}
          for action in ('edit_pr', 'create_issue', 'edit_issue', 'push')}
ISSUE_BODY = ('## Problem\n\nUploads fail when the network drops briefly.\n\n'
              '## Expected behavior\n\nUploads retry transient failures.\n')
DESCRIPTION_BODY = ('## Issue\n\nUploads fail on transient network errors.\n\n'
                    '## Fix\n\nRetry each upload up to three times.\n')
PR_TEMPLATE = '## Summary\n\n<!-- What changed and why? -->\n\n## Testing\n\n<!-- How was this tested? -->\n'
ISSUE_FORM = ('name: Bug report\ndescription: Report a bug\nbody:\n  - type: textarea\n    attributes:\n'
              '      label: What happened?\n  - type: textarea\n    attributes:\n      label: Steps to reproduce\n')


def git(root, *args):
    return subprocess.run(git_fixture.command('-c', 'commit.gpgsign=false', *args), cwd=root, check=True,
                          capture_output=True, env=git_fixture.environment()).stdout.decode().strip()


class IssueRoutes(FakeGitHub):
    """Issue, label and assignee routes; any other issue or listing route fails closed."""

    def __init__(self):
        super().__init__()
        self.repository = {'id': 99, 'full_name': 'o/r'}
        self.labels = [{'name': 'bug'}, {'name': 'flaky-test'}]
        self.assignees = [{'login': 'maintainer'}, {'login': 'alice'}]
        self.issues = []
        self.listed = Counter()

    def issue(self, number):
        [found] = [item for item in self.issues if item['number'] == number]
        return found

    def add_issue(self, title, body, *, labels=(), assignees=(), user=None, state='open'):
        number = 100 + len(self.issues)
        self.issues.append({'number': number, 'id': 9000 + number, 'title': title, 'body': body, 'state': state,
                            'labels': [{'name': name} for name in labels],
                            'assignees': [{'login': login} for login in assignees],
                            'user': copy.deepcopy(user or self.ev['viewer']),
                            'html_url': f'https://github.com/o/r/issues/{number}'})
        return self.issues[-1]

    def pages(self, path):
        self.listed[path.split('?')[0]] += 1
        if path == 'repos/o/r/labels?per_page=100':
            return copy.deepcopy(self.labels)
        if path == 'repos/o/r/assignees?per_page=100':
            return copy.deepcopy(self.assignees)
        match = re.fullmatch(r'repos/o/r/issues\?state=all&creator=([A-Za-z0-9-]+)&per_page=100', path)
        if match:
            return copy.deepcopy([item for item in self.issues if item['user']['login'] == match[1]])
        if '/pulls?' in path:
            return super().pages(path)
        raise AssertionError(('unconfigured pages', path))

    def request(self, method, path, payload=None):
        match = re.fullmatch(r'repos/o/r/issues/([0-9]+)', path)
        if (method, path) == ('GET', 'user'):
            return copy.deepcopy(self.ev['viewer'])
        if (method, path) == ('GET', 'repos/o/r'):
            return copy.deepcopy(self.repository)
        if match and method == 'GET':
            return copy.deepcopy(self.issue(int(match[1])))
        if match and method == 'PATCH':
            self.calls.append((method, path, copy.deepcopy(payload)))
            issue = self.issue(int(match[1]))
            issue.update({key: value for key, value in payload.items() if key in ('title', 'body')})
            if 'labels' in payload:
                issue['labels'] = [{'name': name} for name in payload['labels']]
            if 'assignees' in payload:
                issue['assignees'] = [{'login': login} for login in payload['assignees']]
            return copy.deepcopy(issue)
        if (method, path) == ('POST', 'repos/o/r/issues'):
            self.calls.append((method, path, copy.deepcopy(payload)))
            return copy.deepcopy(self.add_issue(payload['title'], payload['body'], labels=payload['labels'],
                                                assignees=payload['assignees']))
        if 'issues' in path or path == 'user':
            raise AssertionError(('unconfigured route', method, path))
        return super().request(method, path, payload)


class GitHub(PublicationTransport, IssueRoutes):
    """Counted reads and writes with injected response loss before or after the effect."""


def output(title='Retry flaky uploads', body=DESCRIPTION_BODY, *, template=None, omitted=(), claims=None,
           questions=()):
    return {'title': title, 'body': body, 'template': template, 'omitted': list(omitted),
            'claims': claims or [{'text': 'Uploads are retried.', 'sources': ['diff']}],
            'questions': list(questions), 'summary': 'Drafted from the evidence.'}


def message(text='Retry transient upload failures\n\nUploads retry up to three times before failing.\n',
            included=('src/upload.py', 'tests/test_upload.py'), excluded=(('notes.txt', 'Unrelated notes.'),),
            claims=None):
    return {'message': text, 'scope': {'included': list(included),
                                       'excluded': [{'path': p, 'reason': r} for p, r in excluded]},
            'claims': claims or [{'text': 'Uploads are retried.', 'sources': ['diff:staged']}],
            'questions': [], 'summary': 'Drafted from the local changes.'}


def issue(title='Uploads fail on transient network errors', body=ISSUE_BODY, **extra):
    extra.setdefault('claims', [{'text': 'Uploads fail on short outages.', 'sources': ['fact:outage']}])
    return output(title, body, **extra)


OUTAGE = {'id': 'outage', 'kind': 'fact', 'text': 'Uploads fail when the network drops for a second.'}


class Fixture(unittest.TestCase):
    def setUp(self):
        git_fixture.isolate(self)
        temp = tempfile.TemporaryDirectory(prefix='cfw drafting ')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / 'target repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q', '-b', 'main')
        git(self.repo, 'config', 'user.name', 'Ada Lovelace')
        git(self.repo, 'config', 'user.email', 'ada@example.invalid')
        self.write('AGENTS.md', 'Write short imperative commit subjects.\n')
        self.write('src/upload.py', 'def upload(data):\n    return send(data)\n')
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'Add uploads')
        self.base_sha = git(self.repo, 'rev-parse', 'HEAD')
        self.write('src/upload.py', 'def upload(data):\n    for _ in range(3):\n        try:\n'
                                    '            return send(data)\n        except OSError:\n            pass\n')
        git(self.repo, 'commit', '-q', '-am', 'Retry uploads')
        self.head_sha = git(self.repo, 'rev-parse', 'HEAD')
        self.engine = Engine()
        self.github = GitHub()
        meta = self.github.ev['metadata']
        meta.update(title='WIP', body='Old description')
        meta['head']['sha'], meta['base']['sha'] = self.head_sha, self.base_sha
        self.deployment = {'controller': {'run-timeout': '2h'},
                           'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                           'agents': {'codex': {'provider': 'fixture-provider', 'sandbox': 'workspace-write'}}}

    def write(self, rel, body):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        return path

    def configuration(self, *permissions):
        scope = {'id': 'me', 'selector': {'kind': 'personal', 'id': 'me'}, 'options': {},
                 'permissions': {action: True for action in permissions}, 'prompts': [], 'skills': [],
                 'preferences': []}
        return {'schema_version': 1, 'kind': 'configuration', 'suite': 'cf-workflows', 'revision': 'rev-1',
                'scopes': [scope], 'resources': [],
                'admission': {'structural': 'pending', 'semantic': None, 'request_id': None, 'context_digest': None,
                              'resource_digest': None, 'capability_digest': None, 'evidence_refs': []}}

    def transport(self, *sessions, lose=0):
        self.fake = Transport(self.engine, sessions, lose=lose)
        return self.fake

    def calls(self, **expected):
        self.assertEqual(self.fake.calls, +Counter(expected))

    def admit(self, name, instructions='Draft it.', *, authorize=(), permissions=None, target=None, **extra):
        request = {'instructions': instructions, **(target or {'pr': PR})}
        if authorize:
            request['authorizations'] = {action: GRANTS[action] for action in authorize}
        permissions = authorize if permissions is None else permissions
        return drafting.preflight(name, request=request, configuration=self.configuration(*permissions),
                                  deployment=self.deployment, repository=self.repo, transport=self.transport(),
                                  **extra)

    @staticmethod
    def audience(intent):
        return {'suitable': True, 'fingerprint': intent['fingerprint'], 'audience': 'Repository readers',
                'evidence': list(intent['intent']['sources'])}

    def writes(self):
        return [call for call in self.github.writes if call[0] in ('POST', 'PATCH', 'PUT')]


# -- Presets ---------------------------------------------------------------------------------------

class Preset(Fixture):
    def test_baseline_bytes_options_and_presets(self):
        for name, entry in drafting.ENTRIES.items():
            digests = {item['path']: item['sha256'] for item in INVENTORY[name]['baseline_resources']}
            for host in ('claude', 'codex'):
                self.assertEqual(hashlib.sha256(entry['config'].encode()).hexdigest(),
                                 digests[f'{host}/skills/{name}/config.json'], name)
                self.assertEqual(hashlib.sha256(entry['role_prompt'].encode()).hexdigest(),
                                 digests[f'{host}/skills/{name}/prompts/default.md'], name)
        self.assertEqual(drafting.preset('dk-pr-description'),
                         {'tasks': ['describe-pr', {'stage': 'publication'}], 'finalizers': [], 'reviewers': []})
        self.assertEqual(drafting.preset('dk-commit-message'),
                         {'tasks': ['draft-commit-message'], 'finalizers': [], 'reviewers': []})
        self.assertEqual(drafting.preset('dk-issue'),
                         {'tasks': ['draft-issue', {'stage': 'publication'}], 'finalizers': [], 'reviewers': []})
        self.assertIn('describe-pr', admission.BASELINE_ADAPTERS)
        for adapter in ('draft-commit-message', 'draft-issue'):
            self.assertFalse(admission.ENTRY_ADAPTERS[adapter]['writes'])
        # draft-issue runs as a composed occurrence; draft-commit-message only under its own entry.
        self.assertNotIn('draft-issue', dk_pr_fix.ENTRY_ONLY)
        self.assertEqual(dk_pr_fix.ENTRY_ONLY['draft-commit-message'], 'cf-workflows:dk-commit-message')

    def test_default_runs_need_no_validator_and_load_no_skill(self):
        for name, target in (('dk-pr-description', {'pr': PR}), ('dk-commit-message', {'repository': REPOSITORY}),
                             ('dk-issue', {'repository': REPOSITORY})):
            with self.subTest(name):
                admitted = self.admit(name, target=target)
                self.assertEqual(admitted['preflight'], 'admitted', admitted)
                self.calls(capabilities=1)
                entry = admitted['entry']
                self.assertEqual((entry['adapter'], entry['task']['definition'], entry['task']['skill']),
                                 (drafting.ENTRIES[name]['adapter'], 'leaf', None))
                self.assertFalse(any(value['effective'] for value in admitted['snapshot']['permissions'].values()))

    def test_authorization_needs_the_configured_permission(self):
        rejected = self.admit('dk-issue', target={'repository': REPOSITORY}, authorize=('create_issue',),
                              permissions=())
        self.assertEqual((rejected['preflight'], rejected['error']['path']),
                         ('rejected', 'request.authorizations.create_issue'))
        self.calls(capabilities=1)
        admitted = self.admit('dk-issue', target={'repository': REPOSITORY}, authorize=('create_issue',))
        self.assertEqual(admitted['entry']['publication'], {'create_issue': True, 'edit_issue': False})

    def test_installed_dk_pr_fix_runs_draft_issue_but_never_commit_messages_or_issue_writes(self):
        # draft-issue runs through the installed drafting procedure (tests/unit/test_dk_pr_fix_drafting.py);
        # draft-commit-message runs only under its own entry.
        for tasks, admitted in ((['draft-issue'], True), (['draft-commit-message'], False)):
            result = dk_pr_fix.preflight(request={'pr': PR, 'instructions': 'Fix.'},
                                         configuration=self.configuration(), transport=self.transport(),
                                         invocation={'options': {'tasks': tasks, 'finalizers': []}},
                                         deployment=self.deployment, repository=self.repo, home=self.base / 'home')
            if admitted:
                self.assertEqual(result['preflight'], 'admitted', result.get('error'))
            else:
                self.assertEqual((result['preflight'], result['error']['path']), ('rejected', 'options.tasks'))
        result = dk_pr_fix.preflight(
            request={'pr': PR, 'instructions': 'Fix.', 'authorizations': {'create_issue': GRANTS['create_issue']}},
            configuration=self.configuration('create_issue'), transport=self.transport(), invocation=None,
            deployment=self.deployment, repository=self.repo, home=self.base / 'home')
        self.assertEqual(result['error']['path'], 'request.authorizations.create_issue')
        self.assertIn('dk-issue', result['error']['message'])


# -- dk-pr-description ------------------------------------------------------------------------------

# -- dk-commit-message -------------------------------------------------------------------------------

# -- dk-issue ----------------------------------------------------------------------------------------

if __name__ == '__main__':
    unittest.main()
