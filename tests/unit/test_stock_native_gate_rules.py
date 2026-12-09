"""Stock-native component gating with literal tuples and byte/packet preparation ports."""
from contextlib import nullcontext
import copy
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import test_selected_stock_native_component_runtime as component

FILES = {
    'pkg/clirunner/cf_selected_native_component_test.go':
        'df777f7c9c464ad1159022da9444e6e0e32d5f2b93076ab4b04f150648fb14df',
    'pkg/clirunner/cf_selected_native_loopback_test.go':
        '0eceba0f5b5874fc5a2d0686603b39592b3222366405c4d0a062d9594fd22f09',
    'pkg/clirunner/cf_selected_native_gateway_test.go':
        'bc6485ff195972b96442f1692a4921a5448362c5f7c4b423bbbad342e6cd003e',
}
BOUNDS = {'native_seconds': 45, 'parent_turns': 8, 'child_turns': 2,
          'child_calls': 1, 'reader_seconds': 2, 'caller_seconds': 15}
TUPLE, PROBE, ASSETS = '/virtual/native/tuple.json', '/virtual/native/probe', '/virtual/native/assets.json'


class PacketBoundary(BaseException):
    pass


def raw(value):
    return json.dumps(value, sort_keys=True).encode()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def fixture(profile=''):
    probe = b'captured probe bytes; never execute'
    assets = {'lock_sri_verified': True, 'closure_read_only': True,
              'sdk_receipt_sha256': 'afe948c824725a79b05278603fa912cb7682603a9c7a22b01c52872ea4695196',
              'node': {'path': '/virtual/node/bin/node'}}
    value = {'version': 1, 'kind': 'cf-selected-stock-native-component-tuple-v1',
             'component_files': copy.deepcopy(FILES), 'engine': {'dirty': False},
             'bounds': copy.deepcopy(BOUNDS),
             'probe': {'path': PROBE, 'sha256': sha(probe)},
             'assets': {'path': ASSETS, 'sha256': sha(raw(assets))}}
    if profile:
        value['capacity_profile'] = profile
    return value, {Path(PROBE): probe, Path(ASSETS): raw(assets)}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('stock-native gate attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)

    def qualify(self, value, files, *, single_slot=False, tuple_digest=None, engine=PROBE):
        data = {**files, Path(TUPLE): raw(value)}
        reads = []
        def read(path):
            path = Path(path)
            if path not in data:
                raise AssertionError('unconfigured byte port: ' + str(path))
            reads.append(path)
            return data[path]
        self.engine = Path(engine)
        self.gate_reads = reads
        with patch.dict(os.environ, {'CF_SELECTED_NATIVE_TUPLE': TUPLE,
                  'CF_SELECTED_NATIVE_TUPLE_SHA256': sha(data[Path(TUPLE)]) if tuple_digest is None else tuple_digest}, clear=True), \
             patch.object(component, 'digest', side_effect=lambda path: sha(read(path))), \
             patch.object(Path, 'read_bytes', read), \
             patch.object(Path, 'resolve', lambda path, **kwargs: path), \
             patch.object(component.tempfile, 'TemporaryDirectory', return_value=nullcontext('/virtual/scratch')), \
             patch.object(component, 'freeze', side_effect=PacketBoundary) as freeze, \
             patch.object(component.subprocess, 'run', side_effect=AssertionError('unexpected native execution')):
            self.packet_port = freeze
            return component.SelectedStockNative.qualify(self, False, False, single_slot=single_slot)


class ComponentOptInRules(RuleCase):
    def test_missing_component_opt_in_skips_before_any_probe_or_tuple_access(self):
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(component, 'digest', side_effect=AssertionError('unexpected read')), \
             self.assertRaises(unittest.SkipTest):
            component.SelectedStockNative.setUp(self)

    def test_missing_single_slot_opt_in_skips_before_any_tuple_or_probe(self):
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(component, 'digest', side_effect=AssertionError('unexpected read')), \
             self.assertRaises(unittest.SkipTest):
            component.SelectedStockNativeSingleSlot.setUp(self)

    def test_missing_tuple_opt_in_skips_before_any_tuple_or_packet_access(self):
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(component, 'digest', side_effect=AssertionError('unexpected read')), \
             self.assertRaises(unittest.SkipTest):
            component.SelectedStockNative.qualify(self, False, False)


class TupleGateRules(RuleCase):
    def test_each_exact_profile_passes_to_packet_preparation_without_executing_a_probe(self):
        for profile, single_slot in (('', False), ('single-slot-v1', True)):
            value, files = fixture(profile)
            with self.subTest(profile=profile), self.assertRaises(PacketBoundary):
                self.qualify(value, files, single_slot=single_slot)
            self.packet_port.assert_called_once_with(Path('/virtual/scratch/packet'), child=False)
            self.assertIn(Path(ASSETS), self.gate_reads)

    def test_single_slot_requires_the_exact_profile_before_packet_preparation(self):
        for profile in ('', 'foreign'):
            value, files = fixture(profile)
            with self.subTest(profile=profile), self.assertRaisesRegex(AssertionError, 'exact captured capacity profile'):
                self.qualify(value, files, single_slot=True)
            self.packet_port.assert_not_called()
        value, files = fixture('single-slot-v1')
        with self.assertRaisesRegex(AssertionError, 'exact captured capacity profile'):
            self.qualify(value, files, single_slot=False)
        self.packet_port.assert_not_called()

    def test_tuple_identity_component_files_engine_cleanliness_and_bounds_are_fixed(self):
        mutations = (lambda v: v.update(version=2), lambda v: v.update(kind='foreign'),
                     lambda v: v['component_files'].update({'unreviewed.go': '0' * 64}),
                     lambda v: v['engine'].update(dirty=True), lambda v: v['engine'].update(dirty=0),
                     lambda v: v['bounds'].update(native_seconds=46))
        for number, change in enumerate(mutations):
            value, files = fixture()
            change(value)
            with self.subTest(number=number), self.assertRaises(AssertionError):
                self.qualify(value, files)
            self.packet_port.assert_not_called()

    def test_tuple_digest_and_runner_probe_identity_are_checked_before_packet_preparation(self):
        value, files = fixture()
        with self.assertRaises(AssertionError):
            self.qualify(value, files, tuple_digest='0' * 64)
        self.packet_port.assert_not_called()
        with self.assertRaisesRegex(AssertionError, 'piece runner --engine'):
            self.qualify(value, files, engine='/virtual/other-probe')
        self.packet_port.assert_not_called()
        value['probe']['sha256'] = '0' * 64
        with self.assertRaises(AssertionError):
            self.qualify(value, files)
        self.packet_port.assert_not_called()

    def test_immutable_assets_require_exact_digest_lock_closure_and_sdk_receipt(self):
        value, files = fixture()
        value['assets']['sha256'] = '0' * 64
        with self.assertRaises(AssertionError):
            self.qualify(value, files)
        self.packet_port.assert_not_called()
        for field, invalid in (('lock_sri_verified', False), ('closure_read_only', False),
                                ('sdk_receipt_sha256', '0' * 64)):
            value, files = fixture()
            assets = json.loads(files[Path(ASSETS)])
            assets[field] = invalid
            files[Path(ASSETS)] = raw(assets)
            value['assets']['sha256'] = sha(files[Path(ASSETS)])
            with self.subTest(field=field), self.assertRaises(AssertionError):
                self.qualify(value, files)
            self.packet_port.assert_not_called()


if __name__ == '__main__':
    unittest.main()
