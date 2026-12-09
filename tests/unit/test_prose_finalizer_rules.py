"""Prose edit/report policies over captured blobs and memory workspace ports."""
import dk_pr_fix as _policy_helpers
from prfix import prose as prose_policy
import copy
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
from prfix import prose

ROOT = Path('/unit/prose')
PATH = 'docs/guide.md'
LONG = 'In order to make use of the tool, it is necessary that `make setup` is run by the user before builds.'
SHORT = 'Before builds, the user runs `make setup` to use the tool.'
BEFORE = ('# Guide\n\nIntro paragraph stays.\n\n' + LONG + '\nVisit [install](install.md); it takes 5 minutes.\n\n'
    '```sh\nmake setup --fast\n```\n\nTail stays.\n').encode()


class WorkspacePath:
    def __init__(self, path, case): self.path = PurePosixPath(str(path)); self.case = case
    def __truediv__(self, name): return WorkspacePath(self.path / name, self.case)
    def is_file(self): return str(self.path) == str(ROOT / PATH)
    def is_symlink(self): return False
    def read_bytes(self):
        if str(self.path) != str(ROOT / PATH): raise AssertionError(str(self.path))
        return self.case.after


class ProseFinalizerRules(unittest.TestCase):
    def setUp(self):
        self.after = BEFORE.replace(LONG.encode(), SHORT.encode()); self.changed = [PATH]
        self.record = {'adapter': 'plain-english', 'head': 'a' * 40,
            'units': {PATH: {'mode': 'full', 'changed': [4, 5]}}, 'wording': []}
        self.report = {'complete': True, 'commit_message': 'Clarify setup prose', 'findings': [], 'changes': [{'path': PATH}],
            'deliverables': {'prose': {'changed_locations': [{'path': PATH, 'start': 5, 'end': 5}],
                'validation': ['Meaning and syntax checked.'], 'unresolved_ambiguities': [], 'reference_verification_limits': []}}}
        def run(argv, **kwargs):
            self.assertEqual(argv[:3], ['git', '-C', str(ROOT)])
            self.assertEqual(kwargs, {'capture_output': True, 'timeout': 60, 'check': False})
            args = argv[3:]
            if args == ['diff', '--name-only', '--no-renames', '-z', self.record['head'], '--']:
                output = ('\0'.join(self.changed) + '\0').encode()
            elif args == ['ls-files', '--others', '--exclude-standard', '-z']: output = b''
            elif args == ['rev-parse', '--verify', '--quiet', self.record['head'] + ':' + PATH]: output = b'b' * 40 + b'\n'
            else:
                self.assertEqual(args, ['cat-file', 'blob', 'b' * 40]); output = BEFORE
            return SimpleNamespace(returncode=0, stdout=output, stderr=b'')
        port = patch.object(prose.subprocess, 'run', side_effect=run); port.start(); self.addCleanup(port.stop)
        port = patch.object(prose, 'Path', side_effect=lambda path: WorkspacePath(path, self)); port.start(); self.addCleanup(port.stop)

    def check(self): return prose.check(ROOT, self.record, self.report)

    def test_edits_and_report_manifest_stay_inside_captured_prose_bounds(self):
        self.assertEqual(self.check(), {PATH: [[5, 5]]}); report = copy.deepcopy(self.report)
        cases = [(BEFORE.replace(b'# Guide', b'# Overview'), [PATH], 'outside the changed prose'),
            (BEFORE.replace(b'make setup --fast', b'make setup'), [PATH], 'outside the changed prose'),
            (BEFORE.replace(b'[install](install.md)', b'[install](setup.md)'), [PATH], 'changed: install.md, setup.md'),
            (BEFORE.replace(b'5 minutes', b'five minutes'), [PATH], 'changed: 5'),
            (BEFORE, ['code.py'], 'outside its prose candidates')]
        for after, paths, message in cases:
            self.after = after; self.changed = paths; self.report = copy.deepcopy(report)
            with self.subTest(message=message), self.assertRaisesRegex(prose_policy.Blocked, message): self.check()
        self.after = BEFORE.replace(LONG.encode(), SHORT.encode()); self.changed = [PATH]
        self.report['deliverables']['prose']['changed_locations'] = []
        with self.assertRaisesRegex(prose_policy.Blocked, 'every edited file must be reported'): self.check()

    def test_sourced_noop_is_required_for_a_complete_report_without_edits(self):
        self.after = BEFORE; self.changed = []; self.report.update(changes=[], commit_message=None)
        body = self.report['deliverables']['prose']; body['changed_locations'] = []
        body['no_op'] = {'reason': 'Already clear.', 'sources': [PATH]}
        self.assertEqual(self.check(), {PATH: []}); body.pop('no_op')
        with self.assertRaisesRegex(prose_policy.Blocked, 'sourced no-op'): self.check()

    def test_quoted_request_wording_is_preserved_by_the_actual_edit_validator(self):
        self.record['wording'] = prose_policy.constraints(['Keep "it is necessary that" as written.'])
        self.assertEqual(self.record['wording'], ['it is necessary that'])
        with self.assertRaisesRegex(prose_policy.Blocked, 'exact wording'): self.check()
        self.after = BEFORE; self.changed = []; self.report.update(changes=[], commit_message=None)
        body = self.report['deliverables']['prose']; body.update(changed_locations=[], no_op={'reason': 'Exact wording retained.', 'sources': [PATH]})
        self.assertEqual(self.check(), {PATH: []})

    def test_ste_compliance_rule_references_and_other_free_text_are_not_authority(self):
        self.record['adapter'] = 'asd-ste100'; self.report['deliverables']['prose']['compliance'] = 'not_claimed'
        self.assertEqual(self.check(), {PATH: [[5, 5]]}); baseline = copy.deepcopy(self.report)
        cases = [('claim', lambda r: r['deliverables']['prose'].update(validation=['The text is now STE compliant.']), 'compliance'),
            ('negation elsewhere', lambda r: r['deliverables']['prose'].update(validation=['Not reviewed; it is certified.']), 'compliance'),
            ('compliance field', lambda r: r['deliverables']['prose'].update(compliance='claimed'), 'never claimed'),
            ('rule number', lambda r: r['deliverables']['prose'].update(validation=['Applied rule 1.2.']), 'rule number'),
            ('reference', lambda r: r['deliverables']['prose'].update(reference_checks=[{'reference': 'spec', 'subject': 'Wording'}]), 'not supplied'),
            ('commit message', lambda r: r.update(commit_message='Make the guide ASD-STE100 conformant'), 'compliance'),
            ('finding', lambda r: r.update(findings=[{'text': 'The guide is certified STE text.'}]), 'compliance'),
            ('other deliverable', lambda r: r['deliverables'].update(summary='Rule 2.1 applied.'), 'only its prose report')]
        for label, mutate, message in cases:
            self.report = copy.deepcopy(baseline); mutate(self.report)
            with self.subTest(label=label), self.assertRaisesRegex(prose_policy.Blocked, message): self.check()
        self.report = baseline; self.report['findings'] = [{'text': 'Compliance is not claimed.'}]
        self.assertEqual(self.check(), {PATH: [[5, 5]]})

    def test_task_header_and_exact_changed_file_manifest_are_required(self):
        self.assertEqual(self.check(), {PATH: [[5, 5]]}); baseline = copy.deepcopy(self.report)
        for mutate in (lambda r: r['deliverables']['prose'].update(complete=True),
                lambda r: r['deliverables']['prose'].update(commit_message='nested'),
                lambda r: r.update(deliverables={}), lambda r: r.update(changes=[]),
                lambda r: r['changes'].append({'path': 'unlisted.md'})):
            self.report = copy.deepcopy(baseline); mutate(self.report)
            with self.subTest(report=self.report), self.assertRaises(prose_policy.Blocked): self.check()

    def test_contract_identity_binds_instructions_guidance_and_task_definition(self):
        plan = {'instructions': 'Clean the changed prose.'}
        task = {'skill': 'plain-english', 'assignment': 'Edit the prose.', 'checklist': [{'id': 'clarity'}], 'definition_digest': 'c' * 64}
        snapshot = {'instructions': ['Use repository terminology.'], 'local_head': 'a' * 40}
        baseline = prose_policy.contract(plan, task, snapshot)
        for selected_plan, selected_task, selected_snapshot in (({**plan, 'instructions': 'Clean it for new readers.'}, task, snapshot),
                (plan, {**task, 'definition_digest': 'd' * 64}, snapshot),
                (plan, task, {**snapshot, 'instructions': ['Use the new terminology.']})):
            self.assertNotEqual(prose_policy.contract(selected_plan, selected_task, selected_snapshot), baseline)
        self.assertEqual(prose_policy.contract(plan, task, {**snapshot, 'local_head': 'e' * 40}), baseline)
