"""Inspection-only target retention. Scripted identity is never engine qualification."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_admission import Fixture, FakeTransport, skill_offering
from cf_workflows import (admission, derived_package, dk_pr_fix, installed_sessions,
                          package, runtime_package, skill_installation, skills)


def local_preparation(case, **changes):
    invocation = {'skills': [case.skill(model='gpt-5.4')], 'options': {
        'tasks': [{'stage': 'reviews', 'reviewers': [[{'task': 'review', 'skill': 'lint-skill'}, 'review']]}],
        'finalizers': []}}
    invocation.update(changes)
    return admission.prepare(request=case.request, configuration=None, invocation=invocation,
        deployment=case.skill_deployment(admission.CODEX_PROVIDER), roles=case.roles, roots=case.roots)


class Preparation(Fixture):
    def test_prepared_and_independently_accepted_bindings_are_identical(self):
        prepared = local_preparation(self)
        self.assertEqual(prepared['preflight'], 'prepared', prepared)
        invocation = prepared['prepared']['invocation']
        accepted = admission.admit(request=self.request, configuration=None, invocation=invocation,
            deployment=self.skill_deployment(admission.CODEX_PROVIDER), roles=self.roles, roots=self.roots,
            transport=FakeTransport(skill_offering(admission.CODEX_PROVIDER)))
        self.assertEqual(accepted['structural'], 'accepted', accepted)
        self.assertEqual(skills.prepared_session_plan(prepared['prepared']), skills.session_plan(accepted))
        self.assertEqual(prepared['structural'], 'pending')
        plan = skills.prepared_session_plan(prepared['prepared'])
        self.assertEqual(len(plan['with_skills']), 1)
        self.assertEqual(len({item['occurrence'] for item in plan['occurrences']}), len(plan['occurrences']))
        self.assertEqual(plan['verification']['sources'], plan['with_skills'])
        self.assertEqual(plan['verification']['skills'], [])

    def test_repeated_selected_occurrences_have_distinct_bindings(self):
        prepared = local_preparation(self, options={'tasks': [{'stage': 'reviews', 'reviewers': [[
            {'task': 'review', 'skill': 'lint-skill'}, {'task': 'review', 'skill': 'lint-skill'}, 'review']]}],
            'finalizers': []})
        plan = skills.prepared_session_plan(prepared['prepared'])
        self.assertEqual(len(plan['with_skills']), 2)
        self.assertEqual(len(set(plan['with_skills'])), 2)
        self.assertEqual(plan['verification']['sources'], plan['with_skills'])
        self.assertTrue(any(not item['skills'] for item in plan['occurrences']))


class Materialization(Fixture):
    def test_shared_recipe_does_not_open_external_roots(self):
        prepared = local_preparation(self)['prepared']
        binding = next(item for item in skills.prepared_session_plan(prepared)['occurrences'] if item['skills'])
        with patch.object(admission, 'read_file', wraps=admission.read_file) as reads:
            assets, inputs, metadata, names, captured = skill_installation._materialization(
                [binding], prepared['skills'], prepared['adapters'], dk_pr_fix.INSTALL,
                dk_pr_fix.closure_digests(), dk_pr_fix.prepared_projection(prepared)['inputs'], 'workflows/main.yml')
        self.assertTrue(all(Path(call.args[0]) == dk_pr_fix.INSTALL for call in reads.call_args_list))
        self.assertEqual(len(names), 1)
        self.assertEqual(set(metadata), {binding['occurrence']})
        self.assertEqual(inputs['tasks'][0]['reviewers'][0], [{'task': 'review'}, 'review'])
        native = admission.load_json(assets['workflows/native.yml'])
        [name] = names
        self.assertEqual(native['on']['workflow_call']['inputs'][name]['type'], 'skill')
        self.assertEqual(native['jobs']['initial']['steps'][0]['with'].get('skill'), None)
        self.assertEqual(len(captured), 2)
        data = skill_installation._capture(captured, self.roots)
        self.assertEqual({path: hashlib.sha256(raw).hexdigest() for path, raw in data.items()},
                         {path: record[2] for path, record in captured.items()})
        (self.skills_root / 'lint/SKILL.md').write_text('changed')
        with self.assertRaisesRegex(ValueError, 'source changed'):
            skill_installation._capture(captured, self.roots)

    def test_stale_template_and_capture_size_reject(self):
        prepared = local_preparation(self)['prepared']
        binding = next(item for item in skills.prepared_session_plan(prepared)['occurrences'] if item['skills'])
        source = dk_pr_fix.closure_digests()
        source['workflows/native.yml'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'stale'):
            skill_installation._materialization([binding], prepared['skills'], prepared['adapters'],
                dk_pr_fix.INSTALL, source, {}, 'workflows/main.yml')
        skill = prepared['skills']['lint-skill']
        with patch.object(admission, 'read_file', return_value=b'x' * ((32 << 20) + 1)):
            with self.assertRaisesRegex(ValueError, '32 MiB'):
                skill_installation._capture({'skill-inputs/a/SKILL.md': (skill, 'SKILL.md', '0' * 64)}, self.roots)


class Boundaries(Fixture):
    def test_bad_digest_and_unsupported_preparation_stop_before_capture(self):
        install = runtime_package.stage(self.base / 'source')
        context = {'skill': 'dk-pr-fix', 'scope': {'workspace': str(self.repo), 'original_root': str(install),
            'original_digest': '1' * 64, 'host_digest': '2' * 64, 'request_id': 'original', 'request_digest': '3' * 64}}
        engine = object()
        transport = installed_sessions.EngineTransport(context, engine, roots=self.roots, install=install,
            retained_root=self.base / 'retained')
        prepared = local_preparation(self)
        changed = copy.deepcopy(prepared)
        changed['prepared_digest'] = '0' * 64
        with patch.object(transport, 'verify_installation') as verify:
            with self.assertRaisesRegex(ValueError, 'intact local preparation'):
                derived_package.stage_selected(transport, changed, self.roots)
            verify.assert_not_called()
        for alteration in ('model', 'children', 'arguments', 'custom', 'writes', 'multiple', 'ordinary'):
            changed = copy.deepcopy(prepared)
            record = changed['prepared']
            if alteration == 'model':
                record['skills']['lint-skill']['model'] = ''
            elif alteration == 'children':
                record['skills']['lint-skill']['children'] = [{'type': 'aw-child-x', 'name': 'x',
                    'prompt': 'child.md', 'description': 'Child', 'tools': [], 'resources': [],
                    'model': 'gpt-5.4', 'max_turns': 1, 'max_calls': 1, 'background': False}]
            elif alteration == 'arguments':
                record['skills']['lint-skill']['arguments'] = 'unsupported'
            elif alteration == 'custom':
                record['custom']['prompts'] = ['extra']
            elif alteration == 'writes':
                record['effective_permissions']['push']['effective'] = True
            elif alteration == 'ordinary':
                record['stages'] = [stage for stage in record['stages'] if stage['kind'] != 'reviews']
            else:
                task = next(item for item in record['tasks'] if item['skill'])
                record['tasks'].append(copy.deepcopy(task))
            changed['prepared_digest'] = admission.preparation_digest(record)
            with self.subTest(alteration=alteration), patch.object(transport, 'verify_installation') as verify:
                with self.assertRaises(ValueError):
                    derived_package.stage_selected(transport, changed, self.roots)
                verify.assert_not_called()
        self.assertFalse(transport.retained_root.exists())

    def test_filesystem_bounds_and_linked_root_reject(self):
        parent = self.base / 'retained'
        parent.mkdir()
        with patch.object(derived_package, 'MAX_FILES', 1):
            with self.assertRaisesRegex(ValueError, 'bounds'):
                with derived_package._tree({'a': (0o644, b'a'), 'b': (0o644, b'b')}, {}, parent):
                    self.fail('oversized tree was staged')
        with patch.object(derived_package, 'MAX_BYTES', 1):
            with self.assertRaisesRegex(ValueError, 'bounds'):
                with derived_package._tree({'a': (0o644, b'ab')}, {}, parent):
                    self.fail('oversized tree was staged')
        linked = self.base / 'linked'
        linked.symlink_to(parent)
        with self.assertRaisesRegex(ValueError, 'unlinked'):
            derived_package._files(linked)


class IdentityPort:
    """Hashes actual generated files for application retention tests; no admission methods."""
    def __init__(self, install):
        self.install = install
        self.calls = []
        self.mutate = None

    def read_asset(self, name):
        self.calls.append(('read_asset', name))
        return (self.install / name).read_bytes()

    def package_identity(self, *, root):
        self.calls.append(('package_identity', root))
        if self.mutate:
            self.mutate(Path(root))
        files, _ = derived_package._files(Path(root))
        raw = files['plugin.yaml'][1]
        descriptor = json.loads(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
        selected = next(item for item in descriptor['skills'] if item['name'] == 'dk-pr-fix')
        return {'digest': admission.digest({name: [mode, hashlib.sha256(data).hexdigest()]
                    for name, (mode, data) in files.items()}),
                'host_digest': '2' * 64, 'name': descriptor['name'], 'version': descriptor['version'],
                'engine_version': descriptor['engine-version'], 'skill': selected['name'], 'workflow': selected['workflow']}


class GeneratedCase(Fixture):
    host = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cli = os.environ.get('CF_PLAN_ENGINE')
        if not cli or not Path(cli).is_file():
            raise RuntimeError('select the generated-source piece with CF_PLAN_ENGINE pointing to the pinned CLI')
        cls.generated = tempfile.TemporaryDirectory(prefix='cf-selected-source-')
        cls.addClassCleanup(cls.generated.cleanup)
        base = Path(cls.generated.name)
        staged = runtime_package.stage(base / 'source')
        started = time.monotonic()
        result = subprocess.run([cli, 'plugin', 'build', '--target', cls.host, '--output', str(base / 'out'),
                                 str(staged)], capture_output=True, text=True, timeout=12)
        if result.returncode:
            raise RuntimeError('generated-source fixture failed: ' + result.stdout + result.stderr)
        cls.original = base / 'out/cf-workflows/plugins/cf-workflows'
        print(json.dumps({'kind': 'selected-target-generated-source-conformance', 'host': cls.host,
            'generator_sha256': hashlib.sha256(Path(cli).read_bytes()).hexdigest(),
            'command': [cli, 'plugin', 'build', '--target', cls.host, '--output', str(base / 'out'), str(staged)],
            'duration_seconds': time.monotonic() - started,
            'staged_files_digest': admission.digest(derived_package._records(derived_package._files(staged)[0])),
            'generated_files_digest': admission.digest(derived_package._records(derived_package._files(cls.original)[0])),
            'generator_stdout': result.stdout, 'generator_stderr': result.stderr,
            'identity_port': 'scripted-retention-only', 'engine_inspection': False}), flush=True)

    def setUp(self):
        super().setUp()
        self.install = self.base / 'generated'
        shutil.copytree(self.original, self.install)
        self.engine = IdentityPort(self.install)
        identity = self.engine.package_identity(root=str(self.install))
        scope = {'version': 1, 'skill': 'dk-pr-fix', 'workspace': str(self.repo), 'original_root': str(self.install),
            'original_digest': identity['digest'], 'host_digest': identity['host_digest'],
            'request_id': 'original', 'request_digest': '3' * 64}
        self.transport = installed_sessions.EngineTransport({'skill': 'dk-pr-fix', 'scope': scope}, self.engine,
            roots=self.roots, install=self.install, retained_root=self.base / 'retained')
        self.prepared = local_preparation(self)

    def stage(self):
        return derived_package.stage_selected(self.transport, self.prepared, self.roots)


class GeneratedChecks:
    def test_exact_capture_and_fixed_inspection_inputs(self):
        before = derived_package._files(self.install)
        result = self.stage()
        manifest = result['manifest']
        self.assertEqual(manifest['execution_authority'], 'none')
        self.assertEqual(manifest['key'], admission.digest({k: v for k, v in manifest.items() if k != 'key'}))
        self.assertEqual(manifest['source_files'], derived_package._records(before[0]))
        root = Path(result['root'])
        actual, directories = derived_package._files(root)
        self.assertEqual(directories, {**before[1], **{name: mode for name, mode in directories.items() if name not in before[1]}})
        changed = set(manifest['assets']) | {'agents.yml', 'closure.json', derived_package.SELECTED_MANIFEST}
        self.assertEqual({name: raw for name, raw in actual.items() if name not in changed},
                         {name: raw for name, raw in before[0].items() if name not in changed})
        self.assertEqual(derived_package._files(self.install), before)
        [occurrence] = manifest['bindings']
        binding = manifest['bindings'][occurrence]
        descriptor = json.loads(actual['plugin.yaml'][1])
        self.assertIn(binding['role'], descriptor['resources'])
        self.assertIn(derived_package.SELECTED_MANIFEST, descriptor['resources'])
        self.assertEqual(result['component']['job'], 'initial_' + admission.digest(occurrence)[:20])
        self.assertEqual(result['component']['inputs']['task_input'], {'task': {'id': occurrence}})
        self.assertEqual(result['component']['inputs'][binding['input_name']], result['inputs'][binding['input_name']])
        self.assertEqual(set(result['inputs']) - set(dk_pr_fix.prepared_projection(self.prepared['prepared'])['inputs']),
                         {'supplied_bindings', binding['input_name']})
        self.assertEqual(self.stage(), result)
        print(json.dumps({'kind': 'selected-target-scripted-retention-receipt', 'host': self.host,
            'prepared_digest': self.prepared['prepared_digest'], 'key': manifest['key'],
            'manifest_sha256': hashlib.sha256(admission.canonical(manifest)).hexdigest(),
            'receipt_sha256': hashlib.sha256(root.with_suffix('.json').read_bytes()).hexdigest(),
            'source_files_digest': admission.digest(manifest['source_files']), 'engine_inspection': False}), flush=True)
        self.assertTrue(all(name in ('read_asset', 'package_identity') for name, _ in self.engine.calls))
        self.assertFalse((self.transport.retained_root / 'workflows').exists())
        self.assertEqual(self.prepared['structural'], 'pending')

    def test_retention_never_recaptures_removed_sources_or_rebuilds_missing_tree(self):
        result = self.stage()
        shutil.rmtree(self.skills_root)
        with patch.object(skill_installation, '_capture', side_effect=AssertionError('recapture')):
            self.assertEqual(self.stage(), result)
            target = Path(result['root']) / 'skill-inputs' / next(iter(result['manifest']['bindings'].values()))['input_name'] / 'SKILL.md'
            target.write_text('changed')
            with self.assertRaisesRegex(ValueError, 'files or modes differ'):
                self.stage()
            shutil.rmtree(result['root'])
            with self.assertRaisesRegex(ValueError, 'missing'):
                self.stage()

    def test_receipt_precedes_rename_and_interruption_holds(self):
        with patch.object(derived_package.os, 'rename', side_effect=InterruptedError('before rename')):
            with self.assertRaises(InterruptedError):
                self.stage()
        receipts = list((self.transport.retained_root / 'selected-targets').glob('*.json'))
        self.assertEqual(len(receipts), 1)
        with patch.object(skill_installation, '_capture', side_effect=AssertionError('recapture')):
            with self.assertRaisesRegex(ValueError, 'missing'):
                self.stage()

    def test_receipt_extras_asset_modes_and_supplied_input_changes_reject(self):
        result = self.stage()
        root = Path(result['root'])
        receipt = root.with_suffix('.json')
        original = receipt.read_bytes()
        record = admission.load_json(original)
        record['inputs']['supplied_foreign'] = {'directory': '/foreign'}
        receipt.write_bytes(admission.canonical(record))
        with self.assertRaisesRegex(ValueError, 'receipt differs'):
            self.stage()
        receipt.write_bytes(original)
        (root / 'foreign').write_text('extra')
        with self.assertRaisesRegex(ValueError, 'files or modes differ'):
            self.stage()
        (root / 'foreign').unlink()
        path = root / next(iter(result['manifest']['bindings'].values()))['role']
        path.chmod(0o755)
        with self.assertRaisesRegex(ValueError, 'files or modes differ'):
            self.stage()

    def test_model_occurrence_prompt_and_skill_bytes_change_target_key(self):
        original = self.stage()
        keys = {original['manifest']['key']}
        invocation = copy.deepcopy(self.prepared['prepared']['invocation'])
        invocation['skills'][0]['model'] = 'gpt-5.4-mini'
        self.prepared = admission.prepare(request=self.request, configuration=None, invocation=invocation,
            deployment=self.skill_deployment(admission.CODEX_PROVIDER), roles=self.roles, roots=self.roots)
        keys.add(self.stage()['manifest']['key'])
        self.prepared = local_preparation(self, options={'tasks': [{'stage': 'reviews', 'reviewers': [[
            'review', {'task': 'review', 'skill': 'lint-skill'}]]}], 'finalizers': []})
        occurrence = self.stage()
        keys.add(occurrence['manifest']['key'])
        self.assertNotEqual(set(occurrence['manifest']['bindings']), set(original['manifest']['bindings']))
        self.request['instructions'] += ' Preserve this extra original constraint.'
        self.prepared = local_preparation(self)
        keys.add(self.stage()['manifest']['key'])
        (self.skills_root / 'lint/refs/rules.md').write_text('Rule two.\n')
        self.prepared = local_preparation(self)
        keys.add(self.stage()['manifest']['key'])
        self.assertEqual(len(keys), 5)

    def test_unowned_tree_and_changed_supplied_source_hold(self):
        (self.skills_root / 'lint/refs/rules.md').write_text('changed after preparation')
        with self.assertRaisesRegex(ValueError, 'source changed'):
            self.stage()
        self.assertFalse(list((self.transport.retained_root / 'selected-targets').glob('*.json')))
        (self.skills_root / 'lint/refs/rules.md').write_text('Rule one.\n')
        result = self.stage()
        Path(result['root']).with_suffix('.json').unlink()
        with patch.object(skill_installation, '_capture', side_effect=AssertionError('unowned recapture')):
            with self.assertRaisesRegex(ValueError, 'unowned'):
                self.stage()

    def test_generated_source_wrong_record_link_and_race_reject(self):
        source_record = self.install / 'host/cf_workflows/source-installation.json'
        original = source_record.read_bytes()
        record = admission.load_json(original)
        record['files']['workflows/native.yml'] = '0' * 64
        source_record.write_bytes(admission.canonical(record))
        with self.assertRaisesRegex(ValueError, 'installed source file differs'):
            self.stage()
        source_record.write_bytes(original)
        link = self.install / 'linked'
        link.symlink_to(self.skills_root)
        with self.assertRaisesRegex(ValueError, 'linked or special'):
            self.stage()
        link.unlink()
        calls = 0
        def race(root):
            nonlocal calls
            if root == self.install:
                calls += 1
                if calls == 2:
                    (self.install / 'plugin.json').write_bytes(b'changed')
        self.engine.mutate = race
        with self.assertRaisesRegex(ValueError, 'changed during staging'):
            self.stage()
        self.assertFalse(list((self.transport.retained_root / 'selected-targets').glob('*.json')))


class CodexGenerated(GeneratedChecks, GeneratedCase):
    host = 'codex'


class ClaudeGenerated(GeneratedChecks, GeneratedCase):
    host = 'claude'
