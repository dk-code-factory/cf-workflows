"""Supplied-skill materialization and capture rules over literal templates/read ports."""
import copy
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, skill_installation as installation
import tests.dk_pr_fix  # Installed helper import paths; no integration fixture initialization.
import action
from prfix.capture import fingerprint

INSTALL = Path('/literal/install')
BODY = b'literal supplied instructions\n'
DIGEST = hashlib.sha256(BODY).hexdigest()


def specialization():
    return {'manifest': {'schema_version': 1, 'kind': 'supplied_skill_specialization',
        'source_closure': 'a' * 64, 'key': 'b' * 64, 'entry': 'workflows/entry.yml',
        'bindings': {}, 'source_files': {}, 'assets': {}}}


def skill():
    return {'id': 'lint', 'name': 'lint', 'root': 'external', 'path': 'lint',
            'model': 'claude-sonnet-4-6', 'children': [], 'sha256': 'c' * 64,
            'files': {'SKILL.md': DIGEST}, 'resources': [], 'arguments': ''}


def binding(occurrence='first'):
    return {'occurrence': occurrence, 'adapter': 'review', 'definition': 'reviewer',
            'writes': False, 'skills': [{'id': 'lint'}],
            'selection': {'arguments': '', 'resources': [],
                          'evidence': {'invocation': 'required', 'children': []}, 'children': []}}


def recipe():
    return {'schema_version': 1, 'kind': 'supplied_skill_materialization',
        'role': {'model': {'$value': 'model'}, 'description': 'Inspect @@definition@@'},
        'forwarding': [{'document': 'workflows/entry.yml', 'calls': ['native']}],
        'operations': [{'for_each': 'occurrences', 'as': 'occurrence', 'operations': [
            {'document': 'workflows/native.yml', 'action': 'set',
             'path': ['jobs', {'$value': 'occurrence.job'}],
             'value': {'role': {'$value': 'occurrence.role'}, 'skill': {'$value': 'occurrence.selection'},
                       'outputs': {'skill_binding': {'$value': 'occurrence.binding'}}}}]}]}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('skill installation rule attempted I/O: ' + target)))


class ManifestRules(RuleCase):
    def test_retained_manifest_requires_exact_v1_schema(self):
        current = specialization()
        self.assertIs(installation._manifest(current), current['manifest'])
        for version in (None, 2, True, False, 1.0, '1'):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, 'schema'):
                installation._manifest({'manifest': {**current['manifest'], 'schema_version': version}})
        for value in (None, [], {}, {**current['manifest'], 'unknown': True},
                      {**current['manifest'], 'kind': 'other'}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'schema'):
                installation._manifest({'manifest': value})
        for field in current['manifest']:
            with self.subTest(missing=field), self.assertRaisesRegex(ValueError, 'schema'):
                installation._manifest({'manifest': {key: value for key, value in current['manifest'].items() if key != field}})


class LiteralRules(RuleCase):
    def test_selected_task_projection_removes_only_selected_occurrence_references(self):
        raw = [{'stage': 'reviews', 'reviewers': [[{'task': 'review', 'skill': 'lint', 'instructions': 'Inspect.'},
                                                'review']]}, {'task': 'read-feedback', 'skill': 'other'},
               {'metadata': {'skill': 'keep'}, 'skill': 'keep', 'reviewers': [{'skill': 'keep'}]}]
        original = copy.deepcopy(raw)
        self.assertEqual(installation._selected(raw), [
            {'stage': 'reviews', 'reviewers': [[{'task': 'review', 'instructions': 'Inspect.'}, 'review']]},
            {'task': 'read-feedback'}, {'metadata': {'skill': 'keep'}, 'skill': 'keep', 'reviewers': [{'skill': 'keep'}]}])
        self.assertEqual(raw, original)

    def test_value_each_join_text_and_key_placeholders_remain_literal_data(self):
        values = {'definition': {'name': 'reviewer', 'controls': {'count': 1}},
                  'items': [{'name': 'first'}, {'name': 'second'}]}
        node = {'@@definition.name@@': {'$value': 'definition.controls'},
                'each': {'$each': {'source': 'items', 'as': 'item', 'value': '@@item.name@@'}},
                'joined': {'$join': {'separator': ',', 'items': {'$each': {
                    'source': 'items', 'as': 'item', 'value': '@@item.name@@'}}}},
                'literal': ['${{ inputs.agent }}', '__import__("os")', 3, True, None]}
        actual = installation._literal(node, values)
        self.assertEqual(actual, {'reviewer': {'count': 1}, 'each': ['first', 'second'], 'joined': 'first,second',
                                 'literal': ['${{ inputs.agent }}', '__import__("os")', 3, True, None]})
        actual['reviewer']['count'] = 2
        self.assertEqual(values['definition']['controls'], {'count': 1})
        for value in (1, [], {}, None, True):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'literal string'):
                installation._literal('prefix @@value@@', {'value': value})

    def test_materialize_applies_declared_set_append_and_occurrence_iteration(self):
        documents = {'entry.yml': {'inputs': [], 'jobs': {'baseline': {'role': 'baseline'}}}}
        operations = [{'for_each': 'occurrences', 'as': 'occurrence', 'operations': [
            {'document': 'entry.yml', 'action': 'set', 'path': ['jobs', '@@occurrence.id@@'],
             'value': {'role': '@@occurrence.role@@'}},
            {'document': 'entry.yml', 'action': 'append', 'path': ['inputs'], 'value': '@@occurrence.id@@'}]}]
        values = {'occurrences': [{'id': 'first', 'role': 'reviewer'}, {'id': 'second', 'role': 'verifier'}]}
        self.assertEqual(installation._materialize(documents, operations, values), {'entry.yml'})
        self.assertEqual(documents, {'entry.yml': {'inputs': ['first', 'second'], 'jobs': {
            'baseline': {'role': 'baseline'}, 'first': {'role': 'reviewer'}, 'second': {'role': 'verifier'}}}})
        with self.assertRaisesRegex(ValueError, 'unsupported'):
            installation._materialize(documents, [{'document': 'entry.yml', 'action': 'execute',
                'path': ['jobs'], 'value': 'anything'}], {})


class MaterializationRules(RuleCase):
    def materialize(self, *, selected=None, resolved=None, adapters=None, declaration=None,
                    source_files=None, template_bytes=None, entry='workflows/entry.yml'):
        documents = {installation.MATERIALIZATION: recipe() if declaration is None else declaration,
                     'workflows/native.yml': {'jobs': {'baseline': {'role': 'unchanged'}, 'verifier': {'role': 'independent'}}}}
        bodies = {name: json.dumps(document).encode() for name, document in documents.items()}
        templates = {name: {'document': document, 'sha256': hashlib.sha256(bodies[name]).hexdigest()}
                     for name, document in documents.items()}
        source_files = {name: record['sha256'] for name, record in templates.items()} if source_files is None else source_files
        def read_template(path, *args, **options):
            self.assertEqual(path, INSTALL / installation.TEMPLATE)
            return json.dumps(templates).encode()
        def read_source(root, path, where):
            self.assertEqual((root, where), (INSTALL, 'skill template'))
            return bodies[path] if template_bytes is None else template_bytes
        with patch.object(Path, 'read_bytes', read_template), patch.object(admission, 'read_file', side_effect=read_source):
            return installation._materialization([binding()] if selected is None else selected,
                {'lint': skill()} if resolved is None else resolved,
                {'review': {'kind': 'read'}} if adapters is None else adapters,
                INSTALL, source_files, {'tasks': [{'task': 'review', 'skill': 'lint'}],
                    'finalizers': [], 'reviewers': [[{'task': 'review', 'skill': 'lint'}]], 'unrelated': {'skill': 'keep'}}, entry)

    def test_pinned_model_and_supported_child_controls(self):
        for model, children, message in ((None, [], 'pinned model'), ('', [], 'pinned model'),
                                         ('other', [{'name': 'child'}], 'claude-sonnet-4-6')):
            with self.subTest(model=model), self.assertRaisesRegex(ValueError, message):
                self.materialize(resolved={'lint': {**skill(), 'model': model, 'children': children}})
        selected = binding()
        selected['selection']['children'] = [{'name': 'child', 'max-calls': 1}]
        assets, outputs, metadata, inputs, captured = self.materialize(selected=[selected],
            resolved={'lint': {**skill(), 'children': [{'name': 'child'}]}})
        graph = json.loads(assets['workflows/native.yml'])
        branch = next(job for name, job in graph['jobs'].items() if name.startswith('initial_'))
        self.assertEqual(branch['skill']['children'], [{'name': 'child', 'max-calls': 1}])
        self.assertEqual(len(captured), 1)

    def test_writing_alternatives_and_undeclared_entry_cannot_specialize(self):
        for changes, adapters, entry, message in (({'writes': True}, None, 'workflows/entry.yml', 'read-only'),
                ({}, {'review': {'kind': admission.ALTERNATIVES_KIND}}, 'workflows/entry.yml', 'multi-session'),
                ({}, None, 'workflows/other.yml', 'no declared')):
            with self.subTest(changes=changes, entry=entry), self.assertRaisesRegex(ValueError, message):
                self.materialize(selected=[{**binding(), **changes}], adapters=adapters, entry=entry)
        self.assertTrue(self.materialize()[0])

    def test_template_digest_and_exact_recipe_schema_are_checked_before_expansion(self):
        for changes in ({'source_files': {}}, {'template_bytes': b'changed source'}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'stale'):
                self.materialize(**changes)
        for changes in ({'schema_version': True}, {'schema_version': 2}, {'kind': 'other'}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'schema'):
                self.materialize(declaration={**recipe(), **changes})
        self.assertTrue(self.materialize()[0])

    def test_occurrence_roles_are_distinct_and_metadata_is_outside_projected_task_report(self):
        first, second = binding('first'), binding('second')
        second['definition'] = 'verifier'
        assets, outputs, metadata, inputs, captured = self.materialize(selected=[first, second])
        graph = json.loads(assets['workflows/native.yml'])
        self.assertEqual(graph['jobs']['baseline'], {'role': 'unchanged'})
        self.assertEqual(graph['jobs']['verifier'], {'role': 'independent'})
        branches = [value for name, value in graph['jobs'].items() if name.startswith('initial_')]
        self.assertEqual(len(branches), 2)
        self.assertEqual(len({value['role'] for value in branches}), 2)
        self.assertEqual(len({value['outputs']['skill_binding'] for value in branches}), 2)
        self.assertEqual(outputs['tasks'], [{'task': 'review'}])
        self.assertEqual(outputs['reviewers'], [[{'task': 'review'}]])
        self.assertEqual(outputs['unrelated'], {'skill': 'keep'})
        self.assertEqual(outputs['supplied_bindings'], metadata)
        self.assertEqual(set(metadata), {'first', 'second'})
        self.assertEqual(len(inputs), 1)
        self.assertEqual(len(captured), 1)
        changed = self.materialize(resolved={'lint': {**skill(), 'model': 'other'}})[2]['first']
        self.assertNotEqual(changed['binding'], metadata['first']['binding'])
        self.assertNotEqual(changed['definition_digest'], metadata['first']['definition_digest'])


class CaptureRules(RuleCase):
    def test_capture_reads_only_declared_digest_bound_files_and_rejects_changed_bytes(self):
        selected = skill()
        captured = {'skill-inputs/lint/SKILL.md': (selected, 'SKILL.md', DIGEST)}
        with patch.object(Path, 'resolve', lambda path: path), \
                patch.object(admission, 'read_file', return_value=BODY) as read:
            self.assertEqual(installation._capture(captured, {'external': Path('/literal/skills')}),
                             {'skill-inputs/lint/SKILL.md': BODY})
            read.assert_called_once_with(Path('/literal/skills'), 'lint/SKILL.md', 'supplied skill lint')
        with patch.object(Path, 'resolve', lambda path: path), \
                patch.object(admission, 'read_file', return_value=b'changed'), self.assertRaisesRegex(ValueError, 'changed after admission'):
            installation._capture(captured, {'external': Path('/literal/skills')})

    def test_capture_size_is_accumulated_per_skill_with_exact_32_mib_boundary(self):
        data = b'x' * (16 << 20)
        digest = hashlib.sha256(data).hexdigest()
        selected = skill()
        captures = {str(index): (selected, str(index), digest) for index in range(3)}
        with patch.object(Path, 'resolve', lambda path: path), patch.object(admission, 'read_file', return_value=data):
            self.assertEqual(len(installation._capture({key: value for key, value in captures.items() if key != '2'},
                                                      {'external': '/literal/skills'})), 2)
            with self.assertRaisesRegex(ValueError, '32 MiB'):
                installation._capture(captures, {'external': '/literal/skills'})
            captures['2'] = ({**selected, 'id': 'other'}, '2', digest)
            self.assertEqual(len(installation._capture(captures, {'external': '/literal/skills'})), 3)


class InstalledHelperRules(RuleCase):
    def test_native_branch_router_rejects_ambiguous_success_and_keeps_binding_outside_report(self):
        key = 'initial_' + 'a' * 20
        results = {name: {'status': 'skipped', 'output': {}} for name in ('initial', 'retry', 'checklist')}
        results[key] = {'status': 'succeeded', 'output': {'skill_binding': 'b' * 64, 'report': {}}}
        self.assertEqual(action.native_result({'results': results})['skill_binding'], 'b' * 64)
        self.assertEqual(action.native_result({'results': results})['report'], {})
        results['initial']['status'] = 'succeeded'
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            action.native_result({'results': results})

    def test_selected_binding_changes_only_its_task_fingerprint(self):
        snapshot = {key: key for key in ('pr', 'author_id', 'actor_id', 'head_repository', 'head_branch',
            'target_branch', 'target_tree', 'base_tree', 'local_tree', 'diff', 'discussion', 'instructions', 'settings')}
        snapshot['definition_digests'] = {'reviewer': 'a' * 64}
        selected = {'id': 'first', 'definition': 'reviewer'}
        sibling = {'id': 'second', 'definition': 'reviewer'}
        binding = {'binding': 'b' * 64, 'sha256': 'c' * 64, 'name': 'lint', 'definition_digest': 'd' * 64}
        first, other = fingerprint(snapshot, selected), fingerprint(snapshot, sibling)
        bound = {**selected, 'supplied_skill': binding}
        self.assertNotEqual(first, fingerprint(snapshot, bound))
        self.assertEqual(other, fingerprint(snapshot, sibling))
        changed = {**bound, 'supplied_skill': {**binding, 'binding': 'e' * 64, 'sha256': 'f' * 64}}
        self.assertNotEqual(fingerprint(snapshot, bound), fingerprint(snapshot, changed))
        self.assertEqual(other, fingerprint(snapshot, sibling))
