"""Installed request rejection and reproducible runtime staging, without effects."""
from pathlib import Path
import tempfile
import unittest

from cf_workflows import admission, installed_dispatch, package, runtime_package


class ClosedEngine:
    def __getattr__(self, name):
        raise AssertionError('unexpected engine operation: ' + name)


class RejectedRequest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name) / 'workspace'
        self.workspace.mkdir()

    def context(self):
        return {'version': 1, 'skill': 'dk-config', 'scope': {
                    'version': 1, 'skill': 'dk-config', 'request_id': 'request-1',
                    'original_root': str(package.ROOT), 'workspace': str(self.workspace),
                    'original_digest': '1' * 64, 'host_digest': '2' * 64, 'request_digest': '3' * 64},
                'request': {'inputs': {'mode': 'explain', 'prompt': 'Explain.',
                                       'input': {'schema_version': 1, 'request': {'instructions': 'Explain.',
                                                  'repository': 'github.com/owner/repo'},
                                                 'deployment': {
                                                     'controller': {'run-timeout': '2h'},
                                                     'execution': {'mode': 'container', 'image':
                                                         'ghcr.io/fixture/helper@sha256:' + 'a' * 64},
                                                     'agents': {'native': {'provider': admission.CLAUDE_PROVIDER,
                                                                           'sandbox': 'read-only'}}},
                                                 'configuration': None}}}}


    def test_repository_only_change_without_codex_role_is_held_before_engine_calls(self):
        context = self.context()
        context['request']['inputs']['mode'] = 'change'
        before = list(self.workspace.iterdir())
        result = installed_dispatch.dispatch(context, ClosedEngine())
        self.assertEqual((result['status'], result['error']['path']), ('blocked', 'configuration_state'), result)
        self.assertEqual(result['error']['message'],
                         'saved configuration requires exactly one declared role for codex-app-server')
        self.assertEqual(list(self.workspace.iterdir()), before)

    def test_valid_envelope_reaches_installation_verification(self):
        with self.assertRaisesRegex(AssertionError, 'unexpected engine operation: read_asset'):
            installed_dispatch.dispatch(self.context(), ClosedEngine())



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
            self.assertEqual({s['name'] for s in bindings if 'host-dispatcher' in s},
                             {s['name'] for s in source['descriptor']['skills']})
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
