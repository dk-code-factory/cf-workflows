"""Fixture stubs restore their own names without splitting ordinary imports."""
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

from tests.module_overrides import module_overrides


ROOT = Path(__file__).resolve().parents[2]
PROBE = r'''
import importlib, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path
sys.path[:0] = json.loads(sys.argv[2])
root = Path(sys.argv[1])
sys.path[:0] = [str(root/'tests/unit'), str(root/'tests/integration'), str(root/'tests'), str(root)]
os.environ['GIT_ALLOW_PROTOCOL'] = 'file'
original_popen = subprocess.Popen
def local_process(argv, *args, **kwargs):
    if isinstance(argv, (list, tuple)) and argv and Path(str(argv[0])).name == 'gh':
        raise AssertionError('unmocked GitHub command')
    return original_popen(argv, *args, **kwargs)
subprocess.Popen = local_process
mode = sys.argv[3]
def progress(message):
    print('probe ' + mode + ': ' + message, flush=True)
progress('fixture setup')
if mode in ('address', 'image'):
    module = importlib.import_module('test_public_entry_address_runtime' if mode == 'address'
        else 'test_public_entry_address_image_binding')
    previous = {name: sys.modules.get(name) for name in ('hold_protocol', 'read_terminal')}
    endpoints = []
    for index in range(2):
        progress('fixture ' + str(index + 1))
        with tempfile.TemporaryDirectory() as directory:
            fixture = (module.HelperFixture(directory) if mode == 'address'
                else module.OwnedHelper(directory, unittest.TestCase()))
            try:
                assert sys.modules['hold_protocol'] is fixture.hold
                assert sys.modules['read_terminal'] is fixture.read_protocol
                endpoints.append((fixture.hold, fixture.read_protocol))
            finally:
                fixture.close()
            assert all(sys.modules.get(name) is value for name, value in previous.items())
    assert all(left is not right for left, right in zip(*endpoints))
else:
    module = importlib.import_module('test_splitting_remote_rules' if mode == 'split-rules'
        else 'test_splitting_remote_boundary')
    if mode == 'split-rules':
        world = module.boundary
    else:
        fixture = module.ClosedRemote()
        fixture.setUp()
        world = fixture.boundary
    try:
        publication = importlib.import_module('prfix.publication')
        assert world.Publication is publication.Publication
    finally:
        if mode == 'split-case': fixture.doCleanups()
progress('fixtures closed; running 17 helper controls')
suite = unittest.TestLoader().loadTestsFromNames(['test_installed_component_rpc',
    'test_audience_operation_current', 'test_installed_manual_split_restore'])
result = unittest.TextTestRunner(verbosity=2).run(suite)
assert result.testsRun == 17 and result.wasSuccessful()
progress('17 helper controls complete; checking module identities')
package = importlib.import_module('prfix')
assert all(sys.modules.get('prfix.' + name) is value for name, value in vars(package).items()
    if isinstance(value, type(sys)) and value.__name__ == 'prfix.' + name)
'''


class ModuleOverrides(unittest.TestCase):
    def test_named_entries_restore_after_nested_contexts_and_exception(self):
        original, first, second = (ModuleType(name) for name in ('original', 'first', 'second'))
        name = '_fixture_module_override'
        empty = '_fixture_empty_module'
        with patch.dict(sys.modules, {name: original, empty: None}):
            with module_overrides({name: first, empty: first}):
                self.assertIs(sys.modules[name], first)
                with self.assertRaisesRegex(ValueError, 'fixture failure'):
                    with module_overrides({name: second}):
                        self.assertIs(sys.modules[name], second)
                        raise ValueError('fixture failure')
                self.assertIs(sys.modules[name], first)
            self.assertIs(sys.modules[name], original)
            self.assertIn(empty, sys.modules)
            self.assertIsNone(sys.modules[empty])

    def test_missing_stub_is_removed_and_new_package_import_stays_registered(self):
        stub = '_fixture_missing_stub'
        package_name = '_fixture_late_package'
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / package_name
            package.mkdir()
            (package / '__init__.py').write_text('')
            (package / 'child.py').write_text('value = 7\n')
            self.addCleanup(sys.modules.pop, package_name, None)
            self.addCleanup(sys.modules.pop, package_name + '.child', None)
            with patch.object(sys, 'path', [directory, *sys.path]):
                with module_overrides({stub: ModuleType(stub)}):
                    child = importlib.import_module(package_name + '.child')
                self.assertNotIn(stub, sys.modules)
                self.assertIs(sys.modules[package_name + '.child'], child)
                self.assertIs(sys.modules[package_name].child, child)

    def probe(self, mode):
        try:
            result = subprocess.run([sys.executable, '-c', PROBE, str(ROOT), json.dumps(sys.path), mode],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired as error:
            def output(value):
                return value.decode(errors='replace') if isinstance(value, bytes) else value or ''
            self.fail('fixture probe ' + mode + ' exceeded 60s\n'
                + output(error.stdout) + output(error.stderr))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_successive_address_fixtures_preserve_later_helper_operations(self):
        self.probe('address')

    def test_successive_image_fixtures_preserve_later_helper_operations(self):
        self.probe('image')

    def test_split_world_loader_preserves_later_helper_operations(self):
        self.probe('split-rules')

    def test_split_world_case_preserves_later_helper_operations(self):
        self.probe('split-case')
