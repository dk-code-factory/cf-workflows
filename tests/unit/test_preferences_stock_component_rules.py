"""Stock adapter admission and source rules with literal authenticated read ports."""
import copy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tests import preferences_update_stock_component as component
from tests.test_preferences_stock_artifact_rules import LiteralBinding
from tests.test_preferences_update_source_rules import literal_inputs, captured


@contextmanager
def adapter_inputs(source_mutation=None):
    binding = LiteralBinding()
    old_profile, old_files, _ = literal_inputs()
    name = 'tests/preferences_update_stock_component.py'
    raw_source = b'literal captured stock adapter source'
    old_files[Path(component.__file__)] = raw_source
    source_record = {'sha256': hashlib.sha256(raw_source).hexdigest(), 'size': len(raw_source),
                     'mode': 0o600, 'uid': 1000, 'gid': 1000, 'nlink': 1}
    source = {'format': 'preferences-exact-id-update-stock-source-v1', 'component': component.TOKEN,
              'runtime_qualified': False, 'release_qualified': False, 'bounds': dict(component.original.BOUNDS),
              'files': {name: source_record}}
    if source_mutation is not None:
        source_mutation(source)
    raw = json.dumps(source, sort_keys=True).encode()
    record = {**source_record, 'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw)}
    source_path = str(component.SOURCE)
    def read(value):
        if value['path'] == source_path:
            assert {key: value[key] for key in record} == record
            return raw
        if value['path'] == str(Path(component.__file__)):
            assert {key: value[key] for key in source_record} == source_record
            return raw_source
        return binding.read(value)
    with captured(old_profile, old_files), \
            patch.object(component, 'SOURCE_RECORD', record), \
            patch.object(component.stock, 'PROFILE', binding.path), \
            patch.object(component.stock, 'PROFILE_RECORD', binding.profile_record), \
            patch.object(component.stock, '_read', side_effect=read):
        yield binding, source


class ReachedAllocation(BaseException):
    pass


class StockComponentRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen',
                       'subprocess.run', 'sqlite3.connect', 'socket.socket', 'tempfile.mkdtemp'):
            guard = patch(target, side_effect=AssertionError('stock adapter rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def test_actual_current_qualified_dictionary_is_not_substituted(self):
        with adapter_inputs() as (binding, source):
            real, seen = component.stock.qualified_inputs, []
            def observe(environment):
                result = real(environment)
                seen.append(result)
                return result
            with patch.dict(os.environ, binding.environment, clear=True), \
                    patch.object(component.stock, 'qualified_inputs', side_effect=observe):
                result = component.qualified_inputs()
            self.assertIs(result, seen[0])
            self.assertEqual(result['engine'], binding.engine)
            self.assertIs(result['runtime_approved'], False)
            case = object.__new__(component.StockPreferenceUpdateFixture)
            with patch.dict(os.environ, binding.environment, clear=True), \
                    patch.object(component, 'RetainedUpdateDirectory', side_effect=ReachedAllocation) as allocation:
                with self.assertRaises(ReachedAllocation):
                    case.setUp()
                allocation.assert_called_once_with()
            self.assertEqual(case.fixed_inputs, result)

    def test_missing_foreign_component_or_cli_refuses_before_setup_effects(self):
        with adapter_inputs() as (binding, source):
            for key in ('CF_PREFERENCES_UPDATE_STOCK_COMPONENT', 'CF_PLAN_ENGINE'):
                for replacement in (None, 'foreign'):
                    environment = dict(binding.environment)
                    if replacement is None:
                        environment.pop(key)
                    else:
                        environment[key] = replacement
                    case = object.__new__(component.StockPreferenceUpdateFixture)
                    with self.subTest(key=key, value=replacement), \
                            patch.dict(os.environ, environment, clear=True), \
                            patch.object(component, 'RetainedUpdateDirectory', side_effect=ReachedAllocation) as allocation:
                        with self.assertRaises(AssertionError):
                            case.setUp()
                        allocation.assert_not_called()
                        self.assertFalse(hasattr(case, 'base'))

    def test_source_contract_schema_authority_and_relative_member_rules_are_closed(self):
        with adapter_inputs() as (binding, source):
            self.assertEqual(component.source_contract(), source)
        mutations = [lambda value: value.update(format='foreign'), lambda value: value.update(component='foreign'),
                     lambda value: value.update(extra=True), lambda value: value.update(runtime_qualified=True),
                     lambda value: value.update(release_qualified=True), lambda value: value['bounds'].update(command=31),
                     lambda value: value.update(files={})]
        for name in ('/absolute/source.py', '../foreign.py', 'tests/../foreign.py', '.git/config', './source.py'):
            mutations.append(lambda value, name=name: value.update(files={name: next(iter(value['files'].values()))}))
        for index, mutate in enumerate(mutations):
            with self.subTest(mutation=index), adapter_inputs(mutate), self.assertRaises(AssertionError):
                component.source_contract()
