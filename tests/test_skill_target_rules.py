"""Selected target rules over explicit resolved preparation and source ports."""
import copy
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, derived_package, installed_sessions, skill_installation, skills
from tests.test_claude_input_rules import prepared_value


class MaterialBoundaryReached(BaseException):
    """Valid preparation reached the original source/material acquisition boundary."""


def target_values():
    record = prepared_value(model='gpt-5.4')
    record['runtime']['providers'] = {'task': admission.CODEX_PROVIDER}
    record['profiles'] = {'task': {admission.CODEX_SKILL_PROFILE}}
    prepared = {'preflight': 'prepared', 'structural': 'pending', 'semantic': None,
                'prepared': record, 'prepared_digest': admission.preparation_digest(record)}
    port = object.__new__(installed_sessions.EngineTransport)
    port.install = Path('/unit/install')
    port.retained_root = Path('/unit/retained')
    port.enclosing_root = port.retained_root / 'enclosing'
    port.context = {'skill': 'dk-pr-fix', 'scope': {'workspace': '/unit/workspace',
                                                 'original_root': str(port.install)}}
    return port, prepared


class SkillTargetRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('skill target rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def test_prepared_and_accepted_values_have_identical_session_bindings(self):
        _, prepared = target_values()
        record = prepared['prepared']
        admitted = {'structural': 'accepted', 'snapshot': {'plan': {'tasks': record['tasks'],
                    'stages': record['stages']}, 'resources': {'skills': record['skills']}}}
        plan = skills.prepared_session_plan(record)
        self.assertEqual(plan, skills.session_plan(admitted))
        self.assertEqual(prepared['structural'], 'pending')
        self.assertEqual(len(plan['with_skills']), 1)
        self.assertEqual(len({row['occurrence'] for row in plan['occurrences']}), len(plan['occurrences']))
        self.assertEqual(plan['verification']['sources'], plan['with_skills'])
        self.assertEqual(plan['verification']['skills'], [])

    def test_repeated_selected_occurrences_have_distinct_bindings(self):
        _, prepared = target_values(); record = prepared['prepared']
        selected, sibling = record['tasks']
        repeated = {**copy.deepcopy(selected), 'id': 'repeated-reviewer', 'path': 'invocation.options.tasks[0].reviewers[0][2]'}
        record['tasks'] = [selected, repeated, sibling]
        record['stages'][0]['groups'] = [[row['id'] for row in record['tasks']]]
        plan = skills.prepared_session_plan(record)
        self.assertEqual(len(plan['with_skills']), 2)
        self.assertEqual(len(set(plan['with_skills'])), 2)
        self.assertEqual(plan['verification']['sources'], plan['with_skills'])
        self.assertTrue(any(not row['skills'] for row in plan['occurrences']))

    def test_bad_digest_and_unsupported_preparation_stop_before_material_acquisition(self):
        port, prepared = target_values()
        with patch.object(derived_package, '_selected_material', side_effect=MaterialBoundaryReached) as material:
            with self.assertRaises(MaterialBoundaryReached): derived_package.stage_selected(port, prepared, {})
            material.assert_called_once(); material.reset_mock()
            changed = copy.deepcopy(prepared); changed['prepared_digest'] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'intact local preparation'):
                derived_package.stage_selected(port, changed, {})
            for alteration in ('model', 'children', 'arguments', 'custom', 'writes', 'multiple', 'ordinary'):
                changed = copy.deepcopy(prepared); record = changed['prepared']
                if alteration == 'model': record['skills']['lint-skill']['model'] = ''
                elif alteration == 'children':
                    record['skills']['lint-skill']['children'] = [{'type': 'aw-child-x', 'name': 'x',
                        'prompt': 'Read.', 'description': 'Child', 'tools': [], 'resources': [],
                        'model': 'gpt-5.4', 'max_turns': 1, 'max_calls': 1, 'background': False}]
                elif alteration == 'arguments': record['skills']['lint-skill']['arguments'] = 'unsupported'
                elif alteration == 'custom': record['custom']['prompts'] = ['extra']
                elif alteration == 'writes': record['effective_permissions']['push']['effective'] = True
                elif alteration == 'ordinary': record['stages'] = []
                else: record['tasks'].append(copy.deepcopy(record['tasks'][0]))
                changed['prepared_digest'] = admission.preparation_digest(record)
                with self.subTest(alteration=alteration), self.assertRaises(ValueError):
                    derived_package.stage_selected(port, changed, {})
            material.assert_not_called()

    def test_stale_materialization_template_refuses_before_expansion(self):
        port, prepared = target_values(); record = prepared['prepared']
        [binding] = [row for row in skills.prepared_session_plan(record)['occurrences'] if row['skills']]
        recipe = {'schema_version': 1, 'kind': 'supplied_skill_materialization',
                  'role': {'name': 'selected', 'model': {'$value': 'model'}},
                  'forwarding': [{'document': 'workflows/main.yml'}], 'operations': []}
        raw = admission.canonical(recipe); digest = hashlib.sha256(raw).hexdigest()
        templates = admission.canonical({skill_installation.MATERIALIZATION: {'sha256': digest, 'document': recipe}})
        with patch.object(Path, 'read_bytes', return_value=templates), \
                patch.object(admission, 'read_file', return_value=raw) as reader:
            args = ([binding], record['skills'], {'review': {'kind': 'review'}}, port.install,
                    {skill_installation.MATERIALIZATION: digest}, {}, 'workflows/main.yml')
            self.assertEqual(len(skill_installation._materialization(*args)[0]), 1)
            reader.reset_mock()
            changed = list(args); changed[4] = {skill_installation.MATERIALIZATION: '0' * 64}
            with self.assertRaisesRegex(ValueError, 'stale'):
                skill_installation._materialization(*changed)
            reader.assert_not_called()
            with patch.object(admission, 'read_file', return_value=raw + b' '):
                with self.assertRaisesRegex(ValueError, 'stale'):
                    skill_installation._materialization(*args)

    def test_capture_size_bound_is_per_skill_and_counts_all_files(self):
        raw = b'x' * (16 << 20)
        skill = {'id': 'lint-skill', 'root': 'skills', 'path': 'lint'}
        captured = {'skill-inputs/a/one': (skill, 'one', hashlib.sha256(raw).hexdigest()),
                    'skill-inputs/a/two': (skill, 'two', hashlib.sha256(raw).hexdigest())}
        with patch.object(Path, 'resolve', autospec=True, side_effect=lambda path, **kwargs: path), \
                patch.object(admission, 'read_file', return_value=raw):
            result = skill_installation._capture(captured, {'skills': '/unit/skills'})
            self.assertEqual(sum(len(value) for value in result.values()), 32 << 20)
            captured['skill-inputs/a/three'] = (skill, 'three', '0' * 64)
            with self.assertRaisesRegex(ValueError, '32 MiB'):
                skill_installation._capture(captured, {'skills': '/unit/skills'})

    def test_staging_bounds_refuse_before_creating_a_tree(self):
        for constant, files in (('MAX_FILES', {'a': (0o644, b'a'), 'b': (0o644, b'b')}),
                                ('MAX_BYTES', {'a': (0o644, b'ab')})):
            with self.subTest(constant=constant), patch.object(derived_package, constant, 1), \
                    patch.object(derived_package.tempfile, 'mkdtemp', side_effect=AssertionError('unexpected staging')):
                with self.assertRaisesRegex(ValueError, 'bounds'):
                    with derived_package._tree(files, {}, Path('/unit/retained')):
                        self.fail('oversized tree was staged')
