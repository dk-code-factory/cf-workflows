"""Fixed derived source qualification controls; no engine evidence."""
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import yaml
from cf_workflows import package, runtime_package, dk_pr_fix
from tests.test_installed_dispatch_engine import snapshot
from tests.issue_finalizer_source import held_original
FIXTURES=Path(__file__).resolve().parent/"fixtures/issue_alternatives"

class DispositionRecipe(unittest.TestCase):
    def test_exact_same_job_prior_source_two_gates_and_held_public_original(self):
        loader=importlib.util.spec_from_file_location('fixed_disposition_recipe',FIXTURES/'disposition_recipe.py')
        recipe=importlib.util.module_from_spec(loader);loader.loader.exec_module(recipe)
        before=snapshot(package.ROOT)
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'source'
            with held_original():record=recipe.stage(source)
            graph=yaml.safe_load((source/recipe.ROOT).read_bytes());node=graph['jobs']['finalize_assessments']
            self.assertEqual([s['id'] for s in node['steps']],['finalize','commit_finalization','disposition_gate','dispose'])
            self.assertNotIn('container',node)
            self.assertEqual(node['needs'],['analysis'])
            self.assertEqual(node['steps'][1]['input']['payload']['closure'],'${{ steps.finalize.outputs }}')
            self.assertEqual(node['steps'][2]['uses'],'input/wait')
            for step in (node['steps'][0],node['steps'][1],node['steps'][3]):
                self.assertEqual(step['uses'],'docker://ghcr.io/fixture/helper@sha256:'+'a'*64)
                self.assertEqual(step['with'],{'entrypoint':'python3','args':'-B /actions/helpers/action.py invoke'})
                self.assertEqual(step['files'],['helpers/','agents/','native.yml'])
                self.assertNotIn('argv',step)
                self.assertEqual((step['protocol'],step['effect'],step['caller-deadline']),
                                 ('action-v1','external_mutation','original-context-v1'))
            dispose=node['steps'][-1]
            self.assertEqual((dispose['native-handles'],dispose['finalizer-step']),('inspect-prior-finalizer-v1','finalize'))
            self.assertEqual(dispose['input']['operation'],'issue_alternatives_dispose_finalized')
            self.assertNotIn('closure',dispose['input']['payload'])
            self.assertEqual(graph['jobs']['writer_reentry']['needs'],['analysis'])
            self.assertEqual((source/'workflows/component-writer-reentry.yml').read_bytes(),(FIXTURES/'writer_reentry.yml').read_bytes())
            staged=runtime_package.stage(root/'staged',source=source)
            self.assertEqual(hashlib.sha256((staged/recipe.ROOT).read_bytes()).hexdigest(),record['after_sha256'])
            self.assertFalse(record['public_activation']);self.assertEqual(record['runtime'],'unrun')
        self.assertEqual(snapshot(package.ROOT),before)
        original=yaml.safe_load((package.ROOT/recipe.ROOT).read_bytes())['jobs']['finalize_assessments']
        self.assertEqual(original['if'],'${{ true }}');self.assertEqual(len(original['steps']),2)


class FinalizerRecipe(unittest.TestCase):
    def test_only_original_hold_changes_and_exact_projection_is_captured_before_build(self):
        loader=importlib.util.spec_from_file_location('fixed_finalizer_recipe',FIXTURES/'finalizer_recipe.py')
        recipe=importlib.util.module_from_spec(loader);loader.loader.exec_module(recipe)
        before=snapshot(package.ROOT)
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);source=root/'source'
            with held_original():
                held=(package.ROOT/recipe.ROOT).read_bytes()
                record=recipe.source_variant(source)
            derived=(source/recipe.ROOT).read_bytes()
            self.assertEqual(derived,held.replace(b'    if: ${{ false }}\n',b'    if: ${{ true }}\n'))
            self.assertEqual(record['disposal'],'held')
            node=yaml.safe_load(derived)['jobs']['finalize_assessments']
            self.assertEqual([step['id'] for step in node['steps']],['finalize','commit_finalization'])
            self.assertEqual(node['steps'][1]['input']['payload']['closure'],'${{ steps.finalize.outputs }}')
            self.assertNotIn('native-handles',node['steps'][1])
            staged=runtime_package.stage(root/'staged',source=source)
            captured=json.loads((staged/runtime_package.MODULES/'source-installation.json').read_bytes())
            self.assertEqual(captured['files'][recipe.ROOT],record['after_sha256'])
            dk_pr_fix.verify_installation(staged)
        self.assertEqual(snapshot(package.ROOT),before)

    def test_unknown_or_multiple_original_hold_cannot_become_a_component(self):
        loader=importlib.util.spec_from_file_location('fixed_finalizer_recipe',FIXTURES/'finalizer_recipe.py')
        recipe=importlib.util.module_from_spec(loader);loader.loader.exec_module(recipe)
        from unittest.mock import patch
        for change in (lambda raw:raw.replace(b'    if: ${{ false }}\n',b'    if: ${{ true }}\n'),
                       lambda raw:raw+b'    if: ${{ false }}\n'):
            with tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary);original=root/'original'
                import shutil
                with held_original():shutil.copytree(package.ROOT,original)
                path=original/recipe.ROOT;path.write_bytes(change(path.read_bytes()))
                with patch.object(package,'ROOT',original),self.assertRaisesRegex(ValueError,'hold differs'):
                    recipe.source_variant(root/'source')
