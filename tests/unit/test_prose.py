"""Prose cleanup entries: cf-workflows:dk-plain-english and cf-workflows:dk-asd-ste100.

Disposable repositories, the real acceptance and prose SQLite ledgers, and a
fail-closed fake engine whose native sessions edit the checkout once per claim
and reconcile a known claim to its original result. Unconfigured operations fail
with no live fallback. These results do not certify any engine, provider or host.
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
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True  # Never add caches to the installed closure.
from cf_workflows import acceptance, admission, configuration, dk_pr_fix, prose, semantic  # noqa: E402
from test_admission import CAPABILITIES, FakeTransport  # noqa: E402
from test_semantic import verdict  # noqa: E402

REPOSITORY = 'github.com/owner/repo'
PR = 'https://github.com/owner/repo/pull/7'
INVENTORY = {row['name']: row for row in json.loads((ROOT / 'baselines/inventory.json').read_text())['skills']}

GUIDE_BASE = ('# Guide\n\nIntro paragraph that stays.\n\nBackground paragraph that stays.\n\n'
              'Tail paragraph that stays.\n')
SETUP = ('## Setup\n\n'
         'In order to make use of the tool, it is necessary that `make setup` is run by the user before builds.\n'
         'See [install](install.md) for details; it takes 5 minutes. The parser MUST be configured.\n\n'
         '```sh\nmake setup --fast\n```\n\n')
GUIDE_HEAD = GUIDE_BASE.replace('Tail paragraph', SETUP + 'Tail paragraph')
MODULE_BASE = 'def add(a, b):\n    return a + b\n'
MODULE_HEAD = ('def add(a, b):\n'
               '    """Add the two numbers that are given and return the result of the addition."""\n'
               '    # It is the case that we return the sum here.\n'
               '    return a + b\n')
LONG = 'In order to make use of the tool, it is necessary that `make setup` is run by the user before builds.'
SHORT = 'Before builds, the user runs `make setup` to use the tool.'


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class Engine:
    """Durable engine state: one session per new claim; its edits happen once."""

    def __init__(self):
        self.claims, self.sessions = {}, Counter()


class Transport(FakeTransport):
    def __init__(self, engine, repo, sessions=(), validators=(), lose=0):
        super().__init__(CAPABILITIES)
        self.tasks, script, checks, lost = [], list(sessions), list(validators), {'remaining': lose}

        def native(task):
            self.tasks.append(copy.deepcopy(task))
            if task['claim'] not in engine.claims:
                if not script:
                    raise AssertionError('unscripted native session')
                engine.claims[task['claim']] = script.pop(0)(task, repo)
                engine.sessions[task['adapter']] += 1
            if lost['remaining']:  # The session ran and edited, but its response is lost.
                lost['remaining'] -= 1
                raise ConnectionError('response lost')
            return copy.deepcopy(engine.claims[task['claim']])

        def validator(task):
            if not checks:
                raise AssertionError('unscripted validator session')
            return checks.pop(0)(task)
        self.configured.update(native_session=native, validator_session=validator,
                               input_gates=lambda request_id: [])


def locations(repo, path, needles):
    lines = (repo / path).read_text().splitlines()
    return [{'path': path, 'start': n, 'end': n, 'reason': 'clearer'}
            for n, line in enumerate(lines, 1) if any(needle in line for needle in needles)]


def edit(*replacements, report=None, operations=None, **observed):
    """A scripted native session: apply (path, old, new) edits, then report them."""
    def respond(task, repo):
        for path, old, new in replacements:
            target = repo / path
            body = target.read_text()
            assert old in body, (path, old)
            target.write_text(body.replace(old, new, 1))
        found = [item for path, _, new in replacements for item in locations(repo, path, [new.splitlines()[0]])]
        body = {'complete': True, 'changed_locations': found,
                'validation': ['Meaning and protected syntax checked against the source.'],
                'unresolved_ambiguities': [], 'reference_verification_limits': []}
        if replacements:
            body['commit_message'] = 'Clarify changed prose'
        else:
            body['no_op'] = {'reason': 'The changed prose is already clear.', 'sources': [
                unit['path'] for unit in task['context']['units']]}
        if task['adapter'] == 'asd-ste100':
            body['compliance'] = 'not_claimed'
        if report:
            body = report(body, task)
        ops = ([{'kind': 'read', 'target': key} for key in task['readable']]
               + [{'kind': 'write', 'target': 'repository:' + path} for path in {p for p, _, _ in replacements}])
        return {'result_ref': 'result-' + task['claim'], 'output': body,
                'observation': {'session_id': 'session-' + task['claim'][-8:], 'agent': task['agent'],
                                'role': task['role'], 'definition_sha256': task['definition_sha256'],
                                'skills_loaded': [], 'operations': ops if operations is None else operations,
                                'claim': task['claim'], **observed}}
    return respond


GOOD = ('docs/guide.md', LONG, SHORT)
DOCSTRING = ('src/mod.py', 'Add the two numbers that are given and return the result of the addition.',
             'Return the sum of the two numbers.')


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='cfw prose ')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / 'target repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q', '-b', 'main')
        git(self.repo, 'config', 'user.name', 'Fixture')
        git(self.repo, 'config', 'user.email', 'fixture@example.invalid')
        self.write('README.md', 'Unchanged readme with long words that stay as they are.\n')
        self.write('docs/guide.md', GUIDE_BASE)
        self.write('src/mod.py', MODULE_BASE)
        self.write('assets/logo.bin', b'\x00\x01')
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'base')
        self.pr_base = git(self.repo, 'rev-parse', 'HEAD')
        self.write('docs/guide.md', GUIDE_HEAD)
        self.write('src/mod.py', MODULE_HEAD)
        self.write('assets/logo.bin', b'\x00\xff\xfe')
        git(self.repo, 'commit', '-q', '-am', 'PR change')
        self.pr_head = git(self.repo, 'rev-parse', 'HEAD')
        dk_pr_fix.verify_installation()
        self.engine = Engine()
        self.deployment = {'controller': {'run-timeout': '2h'},
                           'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                           'agents': {'codex': {'provider': 'fixture-provider', 'sandbox': 'workspace-write'}}}
        self.acceptance = acceptance.Ledger(self.base / 'state' / 'configuration.sqlite3')
        self.addCleanup(self.acceptance.close)

    def write(self, rel, body):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body if isinstance(body, bytes) else body.encode())

    def transport(self, *sessions, validators=(), lose=0):
        self.fake = Transport(self.engine, self.repo, sessions, validators, lose)
        return self.fake

    def calls(self, **expected):
        self.assertEqual(self.fake.calls, +Counter(expected))

    def clean(self):
        self.assertEqual(git(self.repo, 'status', '--porcelain', '--untracked-files=all'), '')

# -- Presets ---------------------------------------------------------------------------------------

# -- Direct passes ---------------------------------------------------------------------------------

# -- ASD-STE100 ------------------------------------------------------------------------------------

# -- Selective refresh -----------------------------------------------------------------------------

# -- Composition -----------------------------------------------------------------------------------

class Installed(Fixture):
    """The plugin entries: presets over the installed workflow (workflows/<adapter>.yml)."""

    def installed(self, name, **changes):
        arguments = {'request': {'pr': PR, 'instructions': 'Clean up the changed prose.'}, 'configuration': None,
                     'deployment': self.deployment, 'repository': self.repo, 'home': self.base / 'state home'}
        arguments.update(changes)
        result = prose.installed_preflight(name, transport=self.transport(), **arguments)
        self.assertFalse((self.base / 'state home').exists(), 'preflight writes nothing')
        return result

    def test_entries_map_onto_their_installed_workflows(self):
        descriptor = (dk_pr_fix.INSTALL / 'plugin.yaml').read_text()
        for name, entry in prose.ENTRIES.items():
            with self.subTest(name):
                result = self.installed(name)
                self.assertEqual(result['preflight'], 'admitted', result.get('error'))
                self.calls(capabilities=1)
                self.assertEqual((result['workflow'], result['installation']['entry']),
                                 (entry['skill'], prose.WORKFLOWS[name]))
                inputs = result['inputs']
                self.assertEqual((inputs['tasks'], inputs['finalizers'], inputs['reviewers']),
                                 ([], [entry['adapter']], []))
                self.assertEqual(set(inputs['adapters']), {entry['adapter']})
                self.assertFalse(any(inputs['permissions'].values()))
                self.assertEqual(result['state']['request_document']['authorizations'], {})
                self.assertIn(f'  - name: {name}\n    path: skills/{name}/SKILL.md\n'
                              f'    workflow: {prose.WORKFLOWS[name]}\n', descriptor)
                # The entry runs main.yml in fix mode with every declared input and the bundled adapter text.
                body = (dk_pr_fix.INSTALL / prose.WORKFLOWS[name]).read_text()
                self.assertIn('uses: workflows/main.yml', body)
                self.assertIn('mode: fix', body)
                for key in inputs:
                    self.assertRegex(body, rf'\n      {key}:\n')
                    self.assertIn(f'{key}: ${{{{ inputs.{key} }}}}', body)
                adapter = admission.ENTRY_ADAPTERS[entry['adapter']]
                self.assertIn(json.dumps(adapter['assignment']), body)
                for item in adapter['checklist']:
                    self.assertIn(f'- id: {item["id"]}\n              text: {json.dumps(item["text"])}\n', body)

    def test_saved_scopes_cannot_replace_the_entry_finalizer(self):
        scope = {'id': 'repo', 'selector': {'kind': 'repository', 'id': REPOSITORY},
                 'options': {'finalizers': ['inspect-commits'], 'tasks': ['read-feedback']},
                 'permissions': {}, 'prompts': [], 'skills': [], 'preferences': []}
        document = {**configuration.empty_configuration(), 'scopes': [scope]}
        result = self.installed('dk-plain-english', configuration=document)
        self.assertEqual(result['preflight'], 'admitted', result.get('error'))
        self.assertEqual((result['inputs']['tasks'], result['inputs']['finalizers']), ([], ['plain-english']))

    def test_installed_entries_reject_authority_expansion_and_custom_inputs(self):
        prompt = [{'id': 'tone', 'slot': 'additional', 'text': 'Prefer short words.'}]
        for label, changes, path in [
                ('repository target', {'request': {'repository': REPOSITORY, 'instructions': 'Clean.'}}, None),
                ('prompts', {'invocation': {'prompts': prompt}}, 'custom')]:
            with self.subTest(label):
                result = self.installed('dk-asd-ste100', **changes)
                self.assertEqual(result['preflight'], 'rejected', result)
                self.assertNotIn('inputs', result)
                if path:
                    self.assertEqual(result['error']['path'], path)
                self.assertEqual(self.engine.sessions, Counter())

if __name__ == '__main__':
    unittest.main()
