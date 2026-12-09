"""Occurrence-scoped supplied skills and engine-observed evidence (#16).

Admission uses disposable repositories and the fail-closed fake engine
transport from test_admission. Sessions are represented by a fake provider
gateway per provider that records loaded skills and emits the provider-native
events Agent Workflow #139 retains: Claude's `Skill` call and its successful
tool result, `Agent` calls and task messages; Codex's native skill-consumption
fragment. Nothing here loads a skill, starts a session or reaches a provider.
"""
from collections import Counter
import copy
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cf_workflows import admission, skills  # noqa: E402
from test_admission import FakeTransport, Fixture, skill_offering
from test_skill_rules import CHILD, CODEX_ROOT, Gateway, SKILL_MD, session_binding  # noqa: E402

TASKS = [['read-feedback', 'assess-scope'],
         {'stage': 'reviews', 'reviewers': [[{'task': 'review', 'skill': 'lint-skill'}, 'review']]}]
CLAUDE = (admission.CLAUDE_SKILL_PROFILE, admission.CLAUDE_CHILD_PROFILE)


def offering(*profiles, provider='claude-sdk'):
    return skill_offering(provider, *profiles)


class Bindings(Fixture):
    def admit_skill(self, tasks=TASKS, children=None, offered=None, provider='claude-sdk', **skill):
        record = self.skill(**skill)
        if children is not None:
            record['children'] = children
        invocation = {'options': {'tasks': tasks, 'finalizers': []}, 'skills': [record]}
        if offered is None:
            offered = offering(*CLAUDE) if provider == 'claude-sdk' else offering(provider=provider)
        with patch.object(admission, 'SUPPLIED_SKILL_EXECUTION', True):  # As if the workflow were wired.
            return self.admit(invocation=invocation, transport=FakeTransport(offered),
                              deployment=self.skill_deployment(provider))

    def by_adapter(self, plan):
        return [(item['adapter'], item['skills'] != []) for item in plan['occurrences']]


    def test_admitted_bindings_connect_to_provider_session_observations(self):
        baseline = self.admit()
        self.assertNotIn('skill_profiles', baseline['snapshot']['capabilities'])
        self.assertEqual(skills.session_plan(baseline)['with_skills'], [])
        self.assertEqual(self.transport.calls, Counter(capabilities=1))
        for provider, child in (('claude-sdk', False), ('claude-sdk', True), ('codex-app-server', False)):
            with self.subTest(provider=provider, child=child):
                admitted = self.admit_skill(provider=provider, children=[CHILD] if child else [])
                binding = skills.session_plan(admitted)['occurrences'][2]
                expected_profile = (admission.CODEX_SKILL_PROFILE if provider == 'codex-app-server' else
                                    admission.CLAUDE_CHILD_PROFILE if child else admission.CLAUDE_SKILL_PROFILE)
                self.assertEqual(admitted['snapshot']['capabilities']['skill_profiles'],
                                 {'task': [expected_profile]})
                if child:
                    self.assertEqual(admitted['admission_input']['custom']['skills']['lint-skill']['children'],
                        [{**CHILD, 'type': 'aw-child-review', 'tools': ['Read'], 'model': 'inherit',
                          'max_turns': 2, 'max_calls': 1, 'background': False}])
                native_provider = 'claude' if provider == 'claude-sdk' else 'codex'
                record = Gateway(native_provider, binding).session(
                    children=[('aw-child-review', 'completed')] if child else [])
                self.assertEqual(skills.coverage(binding, [record])['status'], 'covered')

    def test_upstream_profiles_are_required_per_runtime_before_any_claim(self):
        # A runtime outside the two #139 providers rejects locally, before the engine is queried.
        invocation = {'options': {'tasks': TASKS, 'finalizers': []}, 'skills': [self.skill()]}
        self.assertRejected(self.admit(invocation=invocation, transport=FakeTransport(offering(*CLAUDE))),
                            'unsupported supplied-skill provider; use claude-sdk or codex-app-server')
        for name, provider, children, offered, missing in [
                ('claude skill', 'claude-sdk', None, offering(), admission.CLAUDE_SKILL_PROFILE),
                ('old Claude skill', 'claude-sdk', None,
                 offering('claude-sdk@0.3.322/local-skill-v1'), admission.CLAUDE_SKILL_PROFILE),
                ('old Codex skill', 'codex-app-server', None,
                 offering('codex-app-server@0.167.1/local-skill-no-delegation-v1', provider='codex-app-server'),
                 admission.CODEX_SKILL_PROFILE),
                ('old Claude child', 'claude-sdk', [CHILD],
                 offering(admission.CLAUDE_SKILL_PROFILE, 'claude-sdk@0.3.322/sonnet46-one-read-child-v1'),
                 admission.CLAUDE_CHILD_PROFILE),
                ('claude child', 'claude-sdk', [CHILD], offering(admission.CLAUDE_SKILL_PROFILE),
                 admission.CLAUDE_CHILD_PROFILE),
                ('codex skill', 'codex-app-server', None, offering(admission.CLAUDE_SKILL_PROFILE,
                                                                   provider='codex-app-server'),
                 admission.CODEX_SKILL_PROFILE)]:
            with self.subTest(name):
                offered['providers'][provider] = [item for item in offered['providers'][provider] if item != missing]
                result = self.admit_skill(children=children, offered=offered, provider=provider)
                self.assertRejected(result, 'unsupported capability: ' + missing, probed=True)
        result = self.admit_skill(children=[CHILD])
        self.assertEqual(result['snapshot']['capabilities']['skill_profiles'], {'task': [admission.CLAUDE_CHILD_PROFILE]})
        result = self.admit_skill(provider='codex-app-server')
        self.assertEqual(result['snapshot']['capabilities']['skill_profiles'], {'task': [admission.CODEX_SKILL_PROFILE]})
        # Any deployed runtime may run the occurrence, so every runtime needs its own profile.
        offered = offering(*CLAUDE)
        offered['providers']['codex-app-server'].append(admission.CODEX_SKILL_PROFILE)
        mixed = {**self.deployment, 'agents': {'claude': {'provider': 'claude-sdk', 'execution': {'mode': 'local'}},
                                               'codex': {'provider': 'codex-app-server', 'execution': {'mode': 'local'}}}}
        with patch.object(admission, 'SUPPLIED_SKILL_EXECUTION', True):
            result = self.admit(invocation=invocation, transport=FakeTransport(offered), deployment=mixed)
            self.assertEqual(result['snapshot']['capabilities']['skill_profiles'],
                             {'claude': [admission.CLAUDE_SKILL_PROFILE], 'codex': [admission.CODEX_SKILL_PROFILE]})
            # Codex has no child profile: a skill with a child cannot run on a mixed deployment.
            self.assertRejected(self.admit(invocation={**invocation, 'skills': [{**self.skill(), 'children': [CHILD]}]},
                                           transport=FakeTransport(offered), deployment=mixed),
                                'Codex native children are not supported')


    def test_skill_directory_has_one_entry_and_no_symlinks(self):
        self.write(self.skills_root, 'lint/refs/SKILL.md', '---\nname: refs\ndescription: d\n---\n')
        files = {rel: admission.hashlib.sha256((self.skills_root / 'lint' / rel).read_bytes()).hexdigest()
                 for rel in ('SKILL.md', 'refs/rules.md', 'refs/SKILL.md')}
        record = {'sha256': admission.skill_digest(files),
                  'files': [{'path': rel, 'sha256': value} for rel, value in sorted(files.items())]}
        self.assertRejected(self.admit_skill(**record), 'exactly one skill entry: refs/SKILL.md')
        os.unlink(self.skills_root / 'lint/refs/SKILL.md')
        os.symlink(self.skills_root / 'lint/refs/rules.md', self.skills_root / 'lint/refs/link.md')
        self.assertRejected(self.admit_skill(), 'symlink')
        os.unlink(self.skills_root / 'lint/refs/link.md')
        self.assertRejected(self.admit_skill(name='Lint'), 'portable skill name')
        self.assertRejected(self.admit_skill(name='l' * 65), 'portable skill name')
        self.assertEqual(self.admit_skill()['structural'], 'accepted')


    def test_supplied_skills_stay_rejected_until_the_workflow_is_wired(self):
        invocation = {'options': {'tasks': TASKS, 'finalizers': []}, 'skills': [self.skill()]}
        with patch.object(admission, 'SUPPLIED_SKILL_EXECUTION', False):
            result = self.admit(invocation=invocation, transport=FakeTransport(offering(*CLAUDE)),
                            deployment=self.skill_deployment())
        self.assertEqual((result['preflight'], result['structural']), ('rejected', 'accepted'))
        self.assertIn('session-scoped execution', result['error']['message'])
        self.assertEqual(self.transport.calls, Counter(capabilities=1))

    def test_admitted_digest_survives_source_change_and_removal(self):
        result = self.admit_skill()
        before = skills.session_plan(result)
        selected = before['occurrences'][2]
        shutil.rmtree(self.skills_root / 'lint')
        self.assertEqual(skills.session_plan(result), before)
        gateway = Gateway('codex', selected)
        self.assertEqual(skills.coverage(selected, [gateway.session()])['status'], 'covered')
        # A changed source cannot reuse the earlier admission: the stale record rejects.
        changed = SKILL_MD.replace('Use', 'Now use')
        self.write(self.skills_root, 'lint/SKILL.md', changed)
        self.write(self.skills_root, 'lint/refs/rules.md', 'Rule one.\n')
        stale = {**self.skill(), 'sha256': selected['skills'][0]['sha256'],
                 'files': [{'path': 'SKILL.md', 'sha256': selected['skills'][0]['files']['SKILL.md']},
                           {'path': 'refs/rules.md', 'sha256': selected['skills'][0]['files']['refs/rules.md']}]}
        self.assertEqual(self.admit(invocation={'options': {'tasks': TASKS, 'finalizers': []}, 'skills': [stale]},
                                    deployment=self.skill_deployment())['error']['message'],
                         'skill file digest mismatch: SKILL.md')
        # Re-admitted new bytes keep every occurrence ID; only the selected binding changes.
        after = skills.session_plan(self.admit_skill())
        self.assertEqual([item['occurrence'] for item in after['occurrences']],
                         [item['occurrence'] for item in before['occurrences']])
        self.assertEqual([a['binding'] == b['binding'] for a, b in zip(after['occurrences'], before['occurrences'])],
                         [True, True, False, True])
        # Evidence for the old bytes does not cover the new binding.
        result = skills.coverage(after['occurrences'][2], [Gateway('codex', selected).session()])
        self.assertEqual(result['status'], 'incomplete')
        self.assertIn('another occurrence or binding', result['reasons'][0])
        # Old bytes consumed under the new binding are not the admitted instructions.
        current = after['occurrences'][2]
        result = skills.coverage(current, [Gateway('codex', current).session()])
        self.assertEqual(result['status'], 'failed')
        self.assertIn('differ from the admitted bytes', result['reasons'][0])
        self.assertEqual(skills.coverage(current, [Gateway('codex', current, changed).session()])['status'],
                         'covered')


class IncomingReviewCoordinator(unittest.TestCase):
    """dk-workflows#254: observed child completion is required for coordinator coverage."""

    def test_report_only_and_partial_children_never_cover_the_coordinator(self):
        """dk-workflows#254: reported success cannot replace observed child completion."""
        coordinator = session_binding(children=True)
        gateway = Gateway('claude', coordinator)
        full = [('aw-child-review', 'completed')]
        observed = gateway.session(children=full)
        self.assertEqual(skills.coverage(coordinator, [observed])['status'], 'covered')
        # The coordinator's own successful report, claiming the pass, is not evidence.
        report = {**observed, 'source': 'report', 'claims': {'children': ['review']}}
        result = skills.coverage(coordinator, [report])
        self.assertEqual(result['status'], 'incomplete')
        self.assertIn('report-only evidence is ignored', result['reasons'])
        # Aggregate session success with a missing or unfinished pass is incomplete.
        for children in ([], [('aw-child-review', 'running')]):
            result = skills.coverage(coordinator, [gateway.session(children=children)])
            self.assertEqual(result['status'], 'incomplete', children)
        self.assertEqual(gateway.calls['session'], 3)


class IncomingReviewCoordinatorWiring(Fixture):
    """dk-workflows#254 on incoming review: a supplied coordinator skill and its required child pass.

    Agent Workflow #139 admits one required custom child on the Claude profile
    only, so the coordinator declares exactly one pass.
    """

    def setUp(self):
        super().setUp()
        from cf_workflows import dk_pr_review
        record = {**self.skill(), 'children': [CHILD]}
        invocation = {'options': {'reviewers': [[{'task': 'review', 'skill': 'lint-skill'}, 'simplify']]},
                      'skills': [record]}
        with patch.object(admission, 'SUPPLIED_SKILL_EXECUTION', True):  # As if the workflow were wired.
            self.result = self.admit(invocation=invocation, defaults=dk_pr_review.DEFAULTS,
                                     transport=FakeTransport(offering(*CLAUDE)), deployment=self.skill_deployment())
        self.plan = skills.session_plan(self.result)

    def test_only_the_coordinator_occurrence_loads_the_skill_and_its_findings_are_verified_separately(self):
        self.assertEqual([(item['adapter'], bool(item['skills'])) for item in self.plan['occurrences']],
                         [('read-feedback', False), ('review', True), ('simplify', False)])
        self.assertEqual(self.plan['verification']['skills'], [])
        self.assertEqual(self.plan['verification']['sources'], [self.plan['occurrences'][1]['occurrence']])


class InstalledOccurrences(Fixture):
    """Bindings name the installed workflow's own stable occurrence IDs."""

    def test_occurrence_ids_match_the_installed_prepare_helper(self):
        import test_dk_pr_fix_continuation as installed
        tasks = [['read-feedback', 'assess-scope', {'task': 'describe-pr', 'instructions': 'Short.'}],
                 {'stage': 'responses'}, 'describe-pr', {'stage': 'reviews', 'reviewers': [['review', 'review']]}]
        finalizers = ['inspect-commits', {'stage': 'responses'}]
        harness = installed.Continuation('run')
        harness.setUp()
        try:
            prepared = installed.Continuation.prepare(harness, tasks=tasks, finalizers=finalizers)
        finally:
            harness.doCleanups()
        fixed = {'finding_verification', 'finding_fix', 'ci_repair'}
        expected = [task['id'] for task in prepared['tasks'] if task['id'] not in fixed]
        result = self.admit(invocation={'options': {'tasks': tasks, 'finalizers': finalizers}})
        self.assertEqual([item['occurrence'] for item in skills.session_plan(result)['occurrences']], expected)


if __name__ == '__main__':
    unittest.main()
