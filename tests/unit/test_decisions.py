"""cf-workflows:dk-pr-decisions: sourced decisions, reconciliation and section publication (#28).

A disposable repository and state directory, a disposable decision ledger, a
fail-closed fake engine with durable gates and claim-reconciled native sessions,
and the fail-closed fake GitHub transport of the shared publication tests. Every
unscripted session and unconfigured operation fails with no live fallback. These
results do not certify any engine, provider, host or GitHub conformance.
"""
import dk_pr_fix as _policy_helpers
from prfix import decisions as decisions_policy
from collections import Counter
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True  # Never add caches to the installed closure.
import dk_pr_fix as _helpers  # noqa: E402,F401  (puts the installed helpers and ported fixtures on sys.path)
import git_fixture  # noqa: E402
from prfix.core import Ledger as RunLedger  # noqa: E402
from prfix.publication import Publication  # noqa: E402
from cf_workflows import admission, decisions, dk_pr_fix  # noqa: E402
from test_configuration_skills import Engine, Transport, session  # noqa: E402
from test_dk_pr_fix_publication import Transport as GitHub  # noqa: E402
from test_semantic import verdict  # noqa: E402

PR = 'https://github.com/o/r/pull/7'
INVENTORY = {row['name']: row for row in json.loads((ROOT / 'baselines/inventory.json').read_text())['skills']}
ALICE = {'id': 21, 'login': 'alice'}  # The requesting user's immutable account.
BOB = {'id': 31, 'login': 'bob'}
CAROL = {'id': 41, 'login': 'carol'}
BOT = {'id': 51, 'login': 'ci[bot]', 'type': 'Bot'}
GRANT = {'request_id': 'user-1', 'instruction': 'Publish the settled decisions.', 'source': 'chat:1'}


def comment(ident, user, body, day, association='NONE'):
    return {'id': ident, 'user': dict(user), 'body': body, 'author_association': association,
            'created_at': f'2026-01-{day:02d}T00:00:00Z', 'html_url': f'{PR}#issuecomment-{ident}'}


def decision(ident, sources, status='settled', text=None, **extra):
    return {'id': ident, 'subject': ident.replace('-', ' '), 'text': text or f'Decision {ident}.', 'status': status,
            'scope': 'this PR', 'sources': list(sources), **extra}


def contradiction(ident, involved, sources, resolution=None):
    return {'id': ident, 'subject': ident, 'decisions': list(involved), 'sources': list(sources),
            'question': 'Which direction applies?', 'resolution': resolution}


def result(*items, contradictions=(), questions=(), language=None, **extra):
    return {'summary': 'Reconciled from the cited sources.', 'decisions': list(items),
            'contradictions': list(contradictions), 'questions': list(questions),
            'language_review': language or {'passes': 1, 'changed': [False], 'ambiguities': []}, **extra}


API = decision('api-compat', ['comment:101'], text='Keep the v1 API stable.')
STORE = decision('state-store', ['comment:102'], text='Store run state in SQLite.')
REDIS = decision('redis', ['comment:103'], status='proposal', text='Consider Redis for run state.')
DROP = decision('api-drop', ['comment:104'], text='Drop v1 API compatibility.')
CONFLICT = contradiction('api-conflict', ['api-compat', 'api-drop'], ['comment:101', 'comment:104'])


class Fixture(unittest.TestCase):
    def setUp(self):
        git_fixture.isolate(self)
        temp = tempfile.TemporaryDirectory(prefix='cfw decisions ')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / 'target repo'
        self.repo.mkdir()
        subprocess.run(git_fixture.command('init', '-q', str(self.repo)), check=True, env=git_fixture.environment())
        self.engine = Engine()
        self.github = GitHub()
        self.github.ev['metadata']['body'] = 'Adds run state storage.\n\n## Testing\n\nRan the unit tests.'
        self.github.ev['comments'] = [
            comment(101, ALICE, 'Keep the v1 API stable.', 1),
            comment(102, BOB, 'Store run state in SQLite.', 2, 'MEMBER'),
            comment(103, CAROL, 'Maybe use Redis instead?', 3),
            comment(105, BOT, 'All checks passed.', 5)]
        self.deployment = {'controller': {'run-timeout': '2h'},
                           'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                           'agents': {'codex': {'provider': 'fixture-provider', 'sandbox': 'workspace-write'}}}
        self.ledgers = 0

    def configuration(self, permission=False, **options):
        scope = {'id': 'me', 'selector': {'kind': 'personal', 'id': 'me'},
                 'options': {'accounts': [{'host': 'github.com', 'id': ALICE['id']}], **options},
                 'permissions': {'edit_pr': True} if permission else {}, 'prompts': [], 'skills': [],
                 'preferences': []}
        return {'schema_version': 1, 'kind': 'configuration', 'suite': 'cf-workflows', 'revision': 'rev-1',
                'scopes': [scope], 'resources': [],
                'admission': {'structural': 'pending', 'semantic': None, 'request_id': None, 'context_digest': None,
                              'resource_digest': None, 'capability_digest': None, 'evidence_refs': []}}

    def transport(self, *sessions, validators=(), lose=0):
        self.fake = Transport(self.engine, sessions, validators, lose=lose)
        return self.fake

    def calls(self, **expected):
        self.assertEqual(self.fake.calls, +Counter(expected))

    @staticmethod
    def ids(items):
        return sorted(item['id'] for item in items)


class PresetAssets(unittest.TestCase):
    def test_baseline_bytes_options_and_preset(self):
        digests = {item['path']: item['sha256'] for item in INVENTORY['dk-pr-decisions']['baseline_resources']}
        for host in ('claude', 'codex'):
            self.assertEqual(hashlib.sha256(decisions.BASELINE_CONFIG.encode()).hexdigest(),
                             digests[f'{host}/skills/dk-pr-decisions/config.json'])
            self.assertEqual(hashlib.sha256(decisions_policy.ROLE_PROMPT.encode()).hexdigest(),
                             digests[f'{host}/skills/dk-pr-decisions/prompts/default.md'])
        self.assertEqual(set(decisions.OPTIONS), {'reconciliation_prompt', 'language_review_passes', 'section_heading'})
        self.assertEqual(decisions.PRESET, {'tasks': ['reconcile-decisions', {'stage': 'publication'}],
                                            'finalizers': [], 'reviewers': []})
        self.assertEqual(admission.BASELINE_ADAPTERS[decisions.ADAPTER]['kind'], 'decisions')



class Section(unittest.TestCase):
    def test_split_section_heading_scan_is_linear_on_long_whitespace(self):
        line = '# a' + ' ' * 20000 + 'b'
        started = time.monotonic()
        self.assertEqual(decisions_policy.split_section(line + '\n', 'Decisions'), (line + '\n', None, ''))
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(decisions_policy.split_section('## Decisions ##  \n- x', 'Decisions')[1],
                         ['## Decisions ##  ', '- x'])

    def test_split_section_follows_commonmark_fences(self):
        cases = {
            'inline-backticks': '```code``` explains it\n\n## Decisions\n- x\n',
            'longer-opener': '````\n```\n## Decisions\n````\n\n## Decisions\n- x\n',
            'closer-with-info': '```\n``` text\n## Decisions\n```\n\n## Decisions\n- x\n',
            'indented-code': '    ```\n\n## Decisions\n- x\n',
        }
        for name, body in cases.items():
            with self.subTest(case=name):
                self.assertEqual(decisions_policy.split_section(body, 'Decisions')[1], ['## Decisions', '- x', ''])
        _, section, after = decisions_policy.split_section('## Decisions\n- x\n```\n# Inside\n```\n# After\n', 'Decisions')
        self.assertEqual((section[-1], after), ('```', '# After\n'))

    def test_rendered_text_cannot_forge_a_marker(self):
        sources = [{'id': 'comment:1', 'kind': 'comment', 'public': True, 'url': PR}]
        text = 'Use SQLite <!-- cf-workflows:decision b -->'
        entry = decisions_policy.render({'id': 'a', 'text': text, 'sources': ['comment:1']}, sources)
        self.assertEqual([found['decision'] for found in decisions_policy._entries(['## Decisions', entry])], ['a'])


if __name__ == '__main__':
    unittest.main()
