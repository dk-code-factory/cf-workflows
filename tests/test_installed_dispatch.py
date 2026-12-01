"""Installed request rejection and reproducible runtime staging, without effects."""
from pathlib import Path
import tempfile
import unittest

from cf_workflows import admission, installed_dispatch, package, runtime_package


class ClosedEngine:
    def __getattr__(self, name):
        raise AssertionError('unexpected engine operation: ' + name)


class RejectedRequest(unittest.TestCase):
    def context(self):
        return {'version': 1, 'skill': 'dk-config', 'scope': {'skill': 'dk-config'},
                'request': {'inputs': {'mode': 'explain', 'prompt': 'Explain.',
                                       'input': {'schema_version': 1, 'request': {'instructions': 'Explain.',
                                                  'repository': 'github.com/owner/repo'},
                                                 'deployment': {}, 'configuration': None}}}}

    def test_unsupported_modes_and_envelopes_reject_without_engine_calls(self):
        for name, update in (
                ('other skill', lambda c: c.update(skill='dk-pr-fix')),
                ('other scope', lambda c: c['scope'].update(skill='dk-pr-fix')),
                ('write mode', lambda c: c['request']['inputs'].update(mode='change')),
                ('new turn allowance', lambda c: c['request']['inputs'].update(turns=9)),
                ('invalid model type', lambda c: c['request']['inputs'].update(model=None)),
                ('unknown input', lambda c: c['request']['inputs'].update(command='anything')),
                ('unknown payload', lambda c: c['request']['inputs']['input'].update(configuration_path='/secret')),
                ('schema boolean', lambda c: c['request']['inputs']['input'].update(schema_version=True)),
                ('changed instruction', lambda c: c['request']['inputs'].update(prompt='Other.')),
                ('invalid phase', lambda c: c['request']['inputs']['input'].update(phase='retry')),
                ('missing deployment', lambda c: c['request']['inputs']['input'].update(deployment={})),
        ):
            with self.subTest(name=name):
                context = self.context()
                update(context)
                result = installed_dispatch.dispatch(context, ClosedEngine())
                self.assertEqual(result['status'], 'rejected', result)

    def test_snapshot_store_cannot_change_original_document_or_supply_a_revision(self):
        original = {'schema_version': 1, 'revision': 'caller-value', 'scopes': []}
        store = installed_dispatch.SnapshotStore(original)
        first = store.read()
        self.assertNotEqual(first['revision'], original['revision'])
        first['scopes'].append({'modified': True})
        self.assertEqual(store.read()['scopes'], [])
        self.assertEqual(original['scopes'], [])
        self.assertFalse(hasattr(store, 'write'))


class RuntimeStaging(unittest.TestCase):
    def test_two_stages_preserve_workflow_bytes_and_bind_canonical_runtime(self):
        source = package.check()
        with tempfile.TemporaryDirectory() as temporary:
            first = runtime_package.stage(Path(temporary) / 'first install')
            second = runtime_package.stage(Path(temporary) / 'second install')
            self.assertEqual(package.check(first)['closure_digest'], package.check(second)['closure_digest'])
            for workflow in (package.ROOT / 'workflows').rglob('*.yml'):
                relative = workflow.relative_to(package.ROOT)
                self.assertEqual((first / relative).read_bytes(), workflow.read_bytes())
            for path in Path(admission.__file__).parent.glob('*.py'):
                self.assertEqual((first / runtime_package.MODULES / path.name).read_bytes(), path.read_bytes())
            bindings = package.check(first)['descriptor']['skills']
            self.assertEqual([s['name'] for s in bindings if 'host-dispatcher' in s], ['dk-config'])
            self.assertFalse((first / 'fixtures').exists())
            for path in (package.ROOT / 'fixtures').rglob('*'):
                if path.is_file():
                    shipped = first / runtime_package.WORKFLOW_FIXTURES / path.relative_to(package.ROOT / 'fixtures')
                    self.assertEqual(shipped.read_bytes(), path.read_bytes())
            with self.assertRaises(package.PackageError):
                runtime_package.stage(first)
        self.assertEqual(package.check()['closure_digest'], source['closure_digest'])

    def test_runtime_symlinks_reject_instead_of_shipping_external_code(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            modules = root / 'modules'
            modules.mkdir()
            (root / 'external.py').write_text('raise RuntimeError("external")\n')
            (modules / 'installed_dispatch.py').symlink_to(root / 'external.py')
            with self.assertRaises(package.PackageError):
                runtime_package.stage(root / 'stage', modules=modules)


if __name__ == '__main__':
    unittest.main()
