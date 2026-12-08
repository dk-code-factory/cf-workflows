"""Finite CURRENT source checks; no controller, native or artifact execution."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import yaml

from tests.fixtures.repository_current import binding


class CurrentRepositorySource(unittest.TestCase):
    def copied_source(self, destination):
        for relative in binding.source_manifest()['sources']:
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(binding.ROOT / relative, target)

    def test_real_current_source_is_closed_and_artifacts_remain_null(self):
        value = binding.check_source()
        self.assertIsNone(value['actual_artifacts'])
        self.assertIs(value['runtime_approved'], False)
        self.assertEqual(value['base'], '1098cc43a49d4fe56e8b1d1c4789f09fccf6953a')
        self.assertIn('cf_workflows/installed_drafting.py', value['sources'])
        self.assertIn('cf_workflows/installed_workflows.py', value['sources'])
        self.assertIn('cf_workflows/workflows/dk-pr-fix/workflows/helpers/repository_drafting_read.py', value['sources'])
        self.assertIn('tests/original_repository_git_fresh_engine.py', value['sources'])
        self.assertIn('tests/test_installed_main_engine.py', value['sources'])
        for unrelated in ('scripts/run_test_pieces.py', 'scripts/test_piece_catalog.py',
                          'scripts/unit_ci_shards.py', 'tests/pieces.json',
                          'tests/test_ordinary_checklist_history.py', 'tests/test_unit_ci_shards.py'):
            self.assertNotIn(unrelated, value['sources'])

    def test_inert_construction_and_setup_hold_precedes_parent_even_with_environment_optins(self):
        from tests.test_repository_drafting_current_engine import CurrentRepositoryDraft
        from tests.original_repository_git_fresh_engine import FreshRepositoryGit
        for name in ('command', 'workspace', 'start_controller', 'stop_controller',
                     'installed', 'dispatch', 'completed_git_fault'):
            self.assertIs(getattr(CurrentRepositoryDraft, name), getattr(FreshRepositoryGit, name))
        with patch.dict(os.environ, {'CF_REPOSITORY_CURRENT_COMPONENT': binding.PROFILE,
                'CF_REPOSITORY_GIT_COMPONENT': 'codex-original-reader-git-f4-v1',
                'CF_PLAN_ENGINE': '/untrusted/cli', 'CF_MAIN_CONTROLLER': '/untrusted/controller'}), \
                patch.object(FreshRepositoryGit, 'setUp', side_effect=AssertionError('setup before HOLD')) as setup:
            method = 'test_codex_current_original_root_reentry_restart_restore_and_git_end'
            with patch.object(binding, 'require_runtime', wraps=binding.require_runtime) as gate:
                case = CurrentRepositoryDraft(method)
                self.assertIsInstance(case, unittest.TestCase)
                self.assertEqual(case._testMethodName, method)
                gate.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'runtime HOLD'):
                case.setUp()
        setup.assert_not_called()

    def test_manifest_mutation_and_foreign_runtime_tuple_cannot_lift_hold(self):
        original = binding.MANIFEST.read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'manifest.json'
            value = json.loads(original)
            value['actual_artifacts'] = {'cli': '/untrusted/cli', 'controller': '/untrusted/controller'}
            value['runtime_approved'] = True
            path.write_text(json.dumps(value))
            with patch.object(binding, 'MANIFEST', path):
                with self.assertRaisesRegex(ValueError, 'manifest differs'):
                    binding.check_source()
            # Even a caller patching source-manifest parsing gains no runtime
            # switch: the intrinsic setup gate is independent of it.
            with patch.object(binding, 'source_manifest', return_value=value):
                with self.assertRaisesRegex(ValueError, 'runtime HOLD'):
                    binding.require_runtime()

    def test_actual_copied_product_drift_refuses_before_any_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.copied_source(root)
            self.assertEqual(binding.check_source(root), binding.source_manifest())
            path = root / 'cf_workflows/installed_drafting.py'
            path.write_bytes(path.read_bytes() + b'\n# changed source\n')
            with self.assertRaisesRegex(ValueError, 'consumed source differs'):
                binding.check_source(root)
            shutil.copyfile(binding.ROOT / 'cf_workflows/installed_drafting.py', path)
            for unrelated in ('scripts/run_test_pieces.py', 'tests/pieces.json'):
                target = root / unrelated
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text('unrelated test infrastructure changed\n')
            self.assertEqual(binding.check_source(root), binding.source_manifest())

    def test_missing_and_actual_symlink_source_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.copied_source(root)
            path = root / 'cf_workflows/installed_drafting.py'
            original = path.read_bytes()
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                binding.check_source(root)
            target = root / 'same-original-bytes.py'
            target.write_bytes(original)
            path.symlink_to(target)
            with self.assertRaisesRegex(ValueError, 'not regular'):
                binding.check_source(root)

    def test_original_runtime_and_owned_observer_files_are_exact(self):
        expected = {
            'tests/original_repository_commit_engine.py': '06531d0b5bfb9d37d228f8a2300787cc42fc2c6e7a7d3fad628a4691eca0cce0',
            'tests/fixtures/repository_git_chain/whole.py': 'c608bd49bf894f7549092de493d4a232132c82068d485eccb0d82955e8be6513',
            'tests/fixtures/repository_git_deadline/owned.py': '5462d3e6df8fa6d72c08b4ad6f7911a7ce097b5e3a3adcf2b4a6d237f2d50067',
        }
        for name, digest in expected.items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((binding.ROOT / name).read_bytes()).hexdigest(), digest)
        path = binding.ROOT / 'tests/original_repository_git_fresh_engine.py'
        source = path.read_bytes().replace(b'from tests import original_repository_commit_engine as original',
                                          b'from tests import test_repository_commit_engine as original')
        self.assertEqual(hashlib.sha256(source).hexdigest(),
                         'f062d59b5172a719613775b9b9cf63647a460b65d04bdd07794b9906f531b50a')

    def test_current_original_graph_and_unchanged_deadline_optin_projection(self):
        from tests.fixtures.iter.projection import helper_opt_in
        root = binding.ROOT / 'cf_workflows/workflows/dk-pr-fix/workflows'
        for source, job, target in [('commit-message.yml', 'drafting', 'main.yml'),
                ('main.yml', 'cycles', 'cycle.yml'), ('cycle.yml', 'stages', 'stage.yml'),
                ('stage.yml', 'tasks', 'batch.yml'), ('batch.yml', 'groups', 'group.yml'),
                ('group.yml', 'tasks', 'task.yml'), ('task.yml', 'native', 'native.yml')]:
            with self.subTest(source=source):
                self.assertEqual(yaml.safe_load((root / source).read_bytes())['jobs'][job]['uses'], 'workflows/' + target)
        for name in ('helper.yml', 'native.yml'):
            raw = (root / name).read_bytes()
            projected = helper_opt_in(raw)
            marker = b'      caller-deadline: original-context-v1\n'
            self.assertEqual(projected.count(marker), 1)
            self.assertEqual(projected.replace(marker, b''), raw)

    def test_all_copied_runtime_tuple_entrypoints_remain_held_and_original_limits_exact(self):
        self.assertEqual(binding.LIMITS, {'original_root': 180, 'shorter_reentry': 2,
            'piece': 240, 'ready': 30, 'dispatch': 45, 'build': 60})
        for name in ('repository_commit/manifest.json', 'repository_git_current/manifest.json',
                     'repository_git_chain/manifest.json', 'repository_git_chain/fresh-manifest.json'):
            value = json.loads((binding.ROOT / 'tests/fixtures' / name).read_bytes())
            with self.subTest(name=name):
                self.assertIsNone(value['engine_tuple'])
                self.assertIs(value['runtime_approved'], False)
        from tests.fixtures.repository_git_current import binding as inherited
        binding.check_source()
        with self.assertRaisesRegex(ValueError, '^CURRENT repository runtime HOLD: matching common artifacts are NULL$'):
            binding.require_runtime()
        with self.assertRaisesRegex(ValueError, r'^repository commit consumed source differs: cf_workflows/recovery\.py$'):
            inherited.closed_inputs({})
