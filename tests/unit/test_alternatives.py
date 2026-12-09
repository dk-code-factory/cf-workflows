"""Alternatives entries: dk-issue-alternatives, dk-pr-alternatives, dk-alternatives-review and
dk-pr-review-alternatives.

Disposable Git repositories for real pins, a disposable state namespace per test and a
fail-closed fake engine with durable gates and claim-reconciled native sessions scripted per
stage. Any unscripted session, gate or other unconfigured operation fails with no live
fallback. These results do not certify any engine, provider or host.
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
from cf_workflows import admission, alignment, alternatives, configuration, dk_pr_fix, entries  # noqa: E402
from test_admission import CAPABILITIES, FakeTransport  # noqa: E402
from test_configuration_skills import Engine  # noqa: E402
from test_semantic import verdict  # noqa: E402

REPOSITORY = 'github.com/owner/repo'
PR = 'https://github.com/Owner/Repo/pull/7'
INVENTORY = {row['name']: row for row in json.loads((ROOT / 'baselines/inventory.json').read_text())['skills']}
ISSUE = [{'source': 'issue:27', 'text': 'Retries must be bounded and observable.'}]
CHANGES = 'Route retries through the shared scheduler.'


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout


def key(task):
    return task['mode'] + (':' + task['decision'] if task['decision'] else '')


class Transport(FakeTransport):
    """Native sessions scripted per stage key; a known claim is reconciled to its original result."""

    def __init__(self, engine, script, validators=(), lose=()):
        super().__init__(CAPABILITIES)
        self.tasks, lost, checks = [], Counter(lose), list(validators)

        def native(task):
            self.tasks.append(copy.deepcopy(task))
            name = key(task)
            if task['claim'] not in engine.claims:
                if name not in script:
                    raise AssertionError('unscripted native session: ' + name)
                output = script[name]
                if isinstance(output, list):
                    if not output:
                        raise AssertionError('unscripted native session: ' + name)
                    output = output.pop(0)
                engine.claims[task['claim']] = respond(task, output)
                engine.sessions[name] += 1
            if lost[name]:  # The session ran, but its response is lost.
                lost[name] -= 1
                raise ConnectionError('response lost')
            return copy.deepcopy(engine.claims[task['claim']])

        def validator(task):
            if not checks:
                raise AssertionError('unscripted validator session')
            return checks.pop(0)(task)
        self.configured.update(
            native_session=native, validator_session=validator, open_input_gate=engine.open,
            input_gates=lambda request_id: copy.deepcopy([g for g in engine.gates if g['request_id'] == request_id]))


def respond(task, output):
    observed = {'session_id': 'session-' + task['claim'], 'agent': task['agent'], 'role': task['role'],
                'definition_sha256': task['definition_sha256'], 'skills_loaded': [],
                'operations': [{'kind': 'read', 'target': name} for name in sorted(task['readable'])[:3]],
                'claim': task['claim']}
    if isinstance(output, tuple):  # (output, observation overrides)
        output, extra = output
        observed.update(extra(task) if callable(extra) else extra)
    return {'result_ref': 'result-' + task['claim'],
            'output': output(task) if callable(output) else copy.deepcopy(output), 'observation': observed}


# -- Stage outputs ----------------------------------------------------------------------------------

RUBRIC = {'id': 'fix', 'scope': 'Retry handling', 'work_type': 'small_fix', 'rationale': 'A focused fix.',
          'evidence': ['issue:27'], 'weights': {'correctness': 70, 'low_loc': 30},
          'anchors': {name: {'0': 'Fails.', '50': 'Partial.', '100': 'Complete.'} for name in ('correctness', 'low_loc')}}


def assessment(**extra):
    return {'purpose': 'Bound retries.', 'scope': 'Retry path', 'work_type': 'small_fix', 'rationale': 'Small fix.',
            'mandatory_constraints': ['Keep the public API.'], 'evidence': ['issue:27', 'git:AGENTS.md:1'],
            'rubrics': [RUBRIC], **extra}


DECISIONS = {
    'retry': {'id': 'retry', 'origin': 'introduced', 'scope': 'src/retry.py', 'rubric': 'fix',
              'decision': 'Unbounded retry loop.', 'questionable': True, 'reason': 'No ceiling.',
              'evidence': ['git:src/retry.py:1']},
    'scheduler': {'id': 'scheduler', 'origin': 'inherited', 'scope': 'src/scheduler.py', 'rubric': 'fix',
                  'decision': 'Ad hoc scheduler inherited from the target.', 'questionable': True,
                  'reason': 'Duplicates the retry timer.', 'evidence': ['git:src/scheduler.py']},
    'timer': {'id': 'timer', 'origin': 'materially_changed', 'scope': 'src/queue.py', 'rubric': 'fix',
              'decision': 'Retry timer kept beside the queue.', 'questionable': True, 'reason': 'Found on review.',
              'evidence': ['git:src/queue.py']},
    'queue': {'id': 'queue', 'origin': 'introduced', 'scope': 'src/queue.py', 'rubric': 'fix',
              'decision': 'In-memory queue.', 'questionable': False, 'reason': 'Adequate.',
              'evidence': ['git:src/queue.py']},
}


def branch_inventory(*names, **changes):
    decisions = [{**DECISIONS[name], **changes.get(name, {})} for name in names or ('retry', 'scheduler', 'queue')]
    return {'coverage': {'introduced': 'Every changed file.', 'inherited': 'The scheduler the branch builds on.'},
            'evidence': ['git:src/retry.py'], 'decisions': decisions}


def whole_inventory(**changes):
    return {'coverage': 'The whole problem stated by issue 27.', 'evidence': ['issue:27'],
            'decisions': [{'id': 'whole', 'origin': 'whole_problem', 'scope': 'Retry handling', 'rubric': 'fix',
                           'decision': 'How to bound retries.', 'questionable': True, 'reason': 'Open problem.',
                           'evidence': ['issue:27'], **changes}]}


def comparison(kinds=('pr', 'smallest', 'alternative'), ratings=None, **extra):
    ratings = ratings or {'pr': 50, 'smallest': 90, 'alternative': 60}

    def build(task):
        solutions = [{'id': kind, 'kind': kind, 'approach': f'The {kind} approach.', 'pros': ['Clear.'], 'cons': [],
                      'handled_edges': ['zero retries'], 'unhandled_edges': [], 'evidence': ['git:src/retry.py'],
                      'complexity': 20, 'intrusiveness': 10, 'feasible': True, 'feasibility_reason': 'Fits.',
                      'material_doubts': [], 'recommended': kind == 'smallest', 'recommendation_reason': 'Lead.',
                      'production_loc': {'min': 1, 'expected': 4, 'max': 9, 'reason': 'Estimate.'},
                      'ratings': {'correctness': ratings[kind], 'low_loc': ratings[kind]},
                      'rating_evidence': {'correctness': 'Tested.', 'low_loc': 'Counted.'}} for kind in kinds]
        return {'rubric': task['context']['rubric']['id'], 'target_revision': task['context']['pins']['target'],
                'alternative_coverage': 'Materially distinct approaches.', 'evidence': ['git:src/retry.py'],
                'solutions': solutions, **extra}
    return build


def auto(choice='smallest', **extra):
    def build(task):
        ids = [item['id'] for item in task['context']['comparison']['solutions']]
        result = {'mode': 'auto', 'choice': choice, 'confident': True, 'sensitivity': 'Low.',
                  'evidence': ['git:src/retry.py']}
        if choice is not None:
            result.update(reason='Clear lead.', rejection_reasons={i: 'Lower total.' for i in ids if i != choice})
        return {**result, **extra}
    return build


def manual(**extra):
    def build(task):
        answer = task['context']['user_choice']
        ids = [item['id'] for item in task['context']['comparison']['solutions']]
        return {'mode': 'manual', 'choice': answer['value'], 'user_source': answer['answer_id'],
                'reason': 'The user chose it.', 'evidence': [answer['answer_id']],
                'rejection_reasons': {i: 'Not chosen.' for i in ids if i != answer['value']}, **extra}
    return build


COMPATIBLE = {'compatible': True, 'reason': 'Selections combine.', 'evidence': ['git:src/retry.py']}


def current(value='aligned'):
    result = {'alignment': value, 'reason': 'Judged against current sources.', 'evidence': ['git:src/retry.py']}
    if value == 'mismatch':
        result['required_changes'] = CHANGES
    return result


def verified(disposition='confirmed'):
    result = {'disposition': disposition, 'reason': 'Independently checked.', 'evidence': ['git:src/retry.py']}
    if disposition == 'confirmed':
        result['required_changes'] = CHANGES
    return result


def branch_script(**overrides):
    script = {'assessment': assessment(), 'inventory': branch_inventory(),
              'comparison:retry': comparison(), 'comparison:scheduler': comparison(),
              'selection:retry': auto(), 'selection:scheduler': auto(), 'interactions': COMPATIBLE}
    script.update(overrides)
    return script


def whole_script(kinds=('pr', 'smallest', 'alternative'), **overrides):
    return {'assessment': assessment(), 'inventory': whole_inventory(), 'comparison:whole': comparison(kinds),
            'selection:whole': auto(), 'interactions': COMPATIBLE, **overrides}


def reconciled(**changes):
    """A cf_workflows.decisions.handoff() value: one settled user commitment."""
    value = {'result_ref': 'decisions-1', 'commitments': [
        {'id': 'bounded-retries', 'subject': 'Retries', 'text': 'Retries stop after five attempts.',
         'status': 'settled', 'scope': 'src/retry.py', 'sources': ['comment-1']}],
        'exceptions': [], 'unresolved': [], 'questions': [], 'dependent_work': 'released'}
    return {**value, **changes}


ANALYSIS = ('assessment', 'inventory', 'comparison:retry', 'comparison:scheduler', 'selection:retry',
            'selection:scheduler', 'interactions')


def direct(ident, instruction='Compare the retry design again.', **extra):
    return {'id': ident, 'source': 'chat:' + ident, 'instruction': instruction,
            'skill': 'cf-workflows:dk-pr-review-alternatives', 'origin': 'user', **extra}


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='cfw alternatives ')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / 'target repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q')
        git(self.repo, 'config', 'user.email', 'fixture@example.invalid')
        git(self.repo, 'config', 'user.name', 'Fixture')
        self.write('AGENTS.md', 'Run unittest before every change.\n')
        self.write('src/scheduler.py', 'def schedule(job):\n    return job\n')
        self.write('src/retry.py', 'def retry(job):\n    return job\n')
        self.target = self.commit('target')
        self.write('src/retry.py', 'def retry(job):\n    while True:\n        job()\n')
        self.write('src/queue.py', 'QUEUE = []\n')
        self.head = self.commit('head')
        self.write('src/queue.py', 'QUEUE = [None]\n')
        self.later = self.commit('later')
        dk_pr_fix.verify_installation()
        self.state = self.base / 'state'
        self.engine = Engine()
        self.deployment = {'controller': {'run-timeout': '2h'},
                           'execution': {'mode': 'container', 'image': 'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                           'agents': {'codex': {'provider': 'fixture-provider', 'sandbox': 'workspace-write'}}}

    def write(self, rel, body):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)

    def commit(self, message):
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', message)
        return git(self.repo, 'rev-parse', 'HEAD').strip()

    def transport(self, script, **extra):
        self.fake = Transport(self.engine, script, **extra)
        return self.fake

    def calls(self, **expected):
        self.assertEqual(self.fake.calls, +Counter(expected))

    def new_sessions(self, before):
        return +(self.engine.sessions - before)

    def record(self, key):
        [path] = [p for p in (self.state / 'runs').iterdir() if '.whole-problem.' not in p.name]
        ledger = alignment.Ledger(path, logical_run='alternatives_' + admission.digest(
            admission.pr_identity(PR, 'pr')['url'])[:32], pr=admission.pr_identity(PR, 'pr'))
        try:
            return ledger.latest(key)
        finally:
            ledger.close()

    def pr_run(self, name, script, *, head=None, caller=None, instructions='Compare the retry design.', run=None,
               **extra):
        transport = self.transport(script, **{k: extra.pop(k) for k in ('lose', 'validators') if k in extra})
        extra.setdefault('requirements', ISSUE)
        request = {'pr': PR, 'instructions': instructions, **({'logical_run': run} if run else {})}
        return alternatives.run(name, request=request, deployment=self.deployment,
                                repository=self.repo, transport=transport, target=self.target,
                                head=head or self.head, state=self.state, caller=caller, **extra)

# -- Presets ------------------------------------------------------------------------------------------

# -- Whole problem versus branch ------------------------------------------------------------------------

# -- Selection ------------------------------------------------------------------------------------------

# -- Settled analysis, current alignment and explicit fresh comparison -------------------------------------

# -- Composition ------------------------------------------------------------------------------------------

# -- Saved entry options ----------------------------------------------------------------------------------

def scope(ident, kind, target, **saved):
    return {'id': ident, 'selector': {'kind': kind, 'id': target}, 'options': {}, 'permissions': {}, 'prompts': [],
            'skills': [], 'preferences': [], 'entries': saved}


def document(*scopes):
    return {**configuration.empty_configuration(), 'revision': 'rev-1', 'scopes': list(scopes)}


PR_URL = admission.pr_identity(PR, 'pr')['url']


# -- Compatibility entry ----------------------------------------------------------------------------------

if __name__ == '__main__':
    unittest.main()
