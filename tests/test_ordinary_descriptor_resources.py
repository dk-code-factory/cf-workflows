"""Pure closure/codec checks; authenticated current observations are scripted."""
import copy
import base64
import hashlib
import importlib
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, ordinary_inputs, ordinary_resources, package, runtime_package
import test_ordinary_input_capsule as fixture
import test_retained_source as retained_fixture


class OrdinaryDescriptorResources(unittest.TestCase):
    def setUp(self):
        self.f = fixture.OrdinaryInputCapsule('runTest'); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.consumer = self.f.module
        self.codec = importlib.import_module(self.consumer.__package__ + '.ordinary_resources')
        self.retained = self.f.base / 'resource-retained'

    def stage(self):
        return ordinary_resources.stage(self.f.staged, self.retained)

    def test_complete_validated_inventory_is_declared_and_both_inner_layers_restore_exactly(self):
        original = self.consumer.native_controls._files(self.f.source)
        # The old public collector demonstrably omitted retained originals.
        with self.assertRaisesRegex(package.PackageError, 'undeclared resource'):
            package.check(self.f.source)
        staged = self.stage(); root = Path(staged['root'])
        checked = package.check(root); files = self.consumer.native_controls._files(root)
        self.assertEqual(set(checked['files']), set(files))
        self.assertEqual(self.codec.unwrap(files), original)
        restored, capsule = self.consumer.validate(files)
        self.assertEqual((restored, capsule), self.consumer.validate(original))
        self.assertEqual(self.consumer.native_controls._validate_v2(restored)['key'], staged['base_manifest'])
        with self.assertRaises(ValueError): self.consumer.native_controls._validate_v2(files)
        self.assertEqual(staged['public_execution'], 'HOLD'); self.assertEqual(staged['execution_authority'], 'none')
        old = package.parse_descriptor(original['plugin.yaml'][1]); new = checked['descriptor']
        self.assertEqual({k:v for k,v in new.items() if k != 'resources'}, {k:v for k,v in old.items() if k != 'resources'})
        self.assertEqual(new['resources'][:len(old['resources'])], old['resources'])
        for path in original:
            if path != 'plugin.yaml': self.assertIn(path, new['resources'])
            if path not in ('plugin.yaml', 'closure.json'): self.assertEqual(files[path], original[path])
        for name in ('native-controls.json', '.native-control-originals/workflows/native.yml',
                     '.ordinary-input-originals/closure.json', self.codec.PATH, *self.codec.ORIGINALS.values()):
            self.assertIn(name, new['resources'])
        # The existing A request producer consumes the wrapper through the same
        # strict validators, preserving the original main graph and all Sources.
        from cf_workflows import ordinary_workflow
        from test_native_control_configured_component import CONFIG
        projection = dk_pr_fix.prepared_projection(self.f.prepared['prepared'])
        request, source = ordinary_workflow._request(staged, projection, self.f.scope,
            {'mode':0o640, 'data':base64.b64encode(CONFIG).decode(), 'sha256':hashlib.sha256(CONFIG).hexdigest()})
        self.assertEqual(request['workflow'], 'workflows/main.yml')
        self.assertEqual(request['inputs'], projection['inputs'])
        self.assertEqual(set(row['input']['Path'] for row in request['sources']), set(files) | {ordinary_workflow.CONFIG})
        self.assertEqual(source['capsule_key'], capsule['key'])

    def test_absent_wrapper_is_byteidentical_and_generated_four_space_descriptor_preserves_host_binding(self):
        original = self.consumer.native_controls._files(self.f.source)
        self.assertIs(self.codec.unwrap(original), original)
        # Runtime staging uses the actual source bootstrap, not a descriptor mock.
        runtime = runtime_package.stage(self.f.base / 'runtime-project', source=self.f.clean)
        raw = (runtime / 'plugin.yaml').read_bytes()
        rewritten = self.codec.descriptor(raw, ['.ordinary-input-originals/closure.json', 'native-controls.json'])
        before = package.parse_descriptor(raw); after = package.parse_descriptor(rewritten)
        self.assertTrue(all('host-dispatcher' in row for row in after['skills']))
        self.assertEqual(before['skills'], after['skills'])
        # Only the resources block is changed for the generated indentation check.
        prefix, resources = raw.split(b'resources:\n')
        four = prefix + b'resources:\n' + resources.replace(b'  - ', b'    - ')
        result = self.codec.descriptor(four, ['native-controls.json'])
        self.assertEqual(package.parse_descriptor(result)['resources'][-1], 'native-controls.json')
        self.assertEqual(result[:len(four)], four)

    def test_missing_extra_foreign_mutated_or_rehashed_wrapper_refuses(self):
        staged = self.stage(); files = self.consumer.native_controls._files(Path(staged['root']))
        for injury in ('manifest-missing', 'original-plugin-missing', 'original-closure-missing', 'extra-original',
                       'foreign-file', 'mutated-source', 'mode', 'descriptor', 'closure', 'foreign-key', 'authority',
                       'capsule-key', 'self-rehashed-foreign-files', 'nested-wrapper'):
            changed = copy.deepcopy(files)
            if injury == 'manifest-missing': changed.pop(self.codec.PATH)
            elif injury == 'original-plugin-missing': changed.pop(self.codec.ORIGINALS['plugin.yaml'])
            elif injury == 'original-closure-missing': changed.pop(self.codec.ORIGINALS['closure.json'])
            elif injury == 'extra-original': changed[self.codec.PREFIX + 'foreign'] = (0o644, b'foreign')
            elif injury == 'foreign-file': changed['foreign'] = (0o644, b'foreign')
            elif injury == 'mutated-source': changed['workflows/main.yml'] = (0o644, b'foreign')
            elif injury == 'mode': changed[self.codec.PATH] = (0o600, changed[self.codec.PATH][1])
            elif injury == 'descriptor': changed['plugin.yaml'] = (0o644, changed['plugin.yaml'][1] + b'  - foreign\n')
            elif injury == 'closure': changed['closure.json'] = (0o644, b'{}')
            else:
                value = json.loads(changed[self.codec.PATH][1])
                if injury == 'foreign-key': value['extra'] = True
                elif injury == 'authority': value['execution_authority'] = 'execute'
                elif injury == 'capsule-key': value['capsule_key'] = '0' * 64
                elif injury == 'nested-wrapper': value['files'][self.codec.PATH] = {'mode':0o644, 'sha256':'0'*64}
                else: value['files']['foreign'] = {'mode':0o644, 'sha256':'0'*64}
                value['key'] = admission.digest({k:v for k,v in value.items() if k != 'key'})
                changed[self.codec.PATH] = (0o644, admission.canonical(value))
            with self.subTest(injury=injury), self.assertRaises((ValueError, KeyError)):
                self.consumer.validate(changed)

    def test_reentry_after_source_removal_keeps_original_and_partial_loss_is_not_repaired(self):
        first = self.stage(); root = Path(first['root']); receipt = root.with_suffix('.json')
        shutil.rmtree(self.f.source)
        self.assertEqual(self.stage(), first)
        raw = receipt.read_bytes(); receipt.unlink()
        try:
            with self.assertRaises(ValueError): self.stage()
            self.assertFalse(receipt.exists())
        finally: receipt.write_bytes(raw); receipt.chmod(0o600)
        missing = root / self.codec.ORIGINALS['plugin.yaml']; raw = missing.read_bytes()
        mode = missing.stat().st_mode & 0o777; missing.unlink()
        try:
            with self.assertRaises((ValueError, KeyError)): self.stage()
            self.assertFalse(missing.exists())
        finally: missing.write_bytes(raw); missing.chmod(mode)
        self.assertEqual(self.stage(), first)

    def test_lost_response_and_concurrent_first_writers_keep_one_original_package(self):
        from concurrent.futures import ThreadPoolExecutor
        class ResponseLost(RuntimeError): pass
        original = ordinary_resources.derived_package.write
        def lost(path, value):
            original(path, value)
            if value.get('kind') == self.codec.KIND: raise ResponseLost()
        with patch.object(ordinary_resources.derived_package, 'write', side_effect=lost), self.assertRaises(ResponseLost):
            self.stage()
        first = self.stage()
        fresh = self.f.base / 'concurrent-resource-first'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: ordinary_resources.stage(self.f.staged, fresh), range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]['resources_key'], first['resources_key'])
        self.assertEqual(len(list((fresh / 'ordinary-resource-packages').glob('*.json'))), 1)
        self.assertEqual(len(list((self.retained / 'ordinary-resource-packages').glob('*.json'))), 1)

    def test_mutation_during_staging_and_linked_source_are_refused_without_receipt(self):
        producer = ordinary_inputs._consumer()
        original = producer.native_controls._files; calls = []
        def changed(root):
            value = original(root); calls.append(Path(root))
            if Path(root) == self.f.source and calls.count(self.f.source) == 2:
                value['workflows/main.yml'] = (0o644, b'changed during capture')
            return value
        with patch.object(producer.native_controls, '_files', side_effect=changed), self.assertRaises(ValueError):
            self.stage()
        self.assertEqual(list((self.retained / 'ordinary-resource-packages').glob('*.json')), [])
        source = self.f.source / 'native-controls.json'; raw = source.read_bytes(); source.unlink()
        source.symlink_to('/dev/null')
        try:
            with self.assertRaises(ValueError): self.stage()
        finally: source.unlink(); source.write_bytes(raw); source.chmod(0o644)

    def test_new_original_helper_is_derived_from_validated_full_manifest_not_a_name_list(self):
        extra = self.f.clean / 'workflows/helpers/prfix/future_original.py'
        extra.write_bytes(b'"""An original helper source added before capture."""\n')
        dk_pr_fix.write_closure(self.f.clean)
        staged = ordinary_inputs.stage(self.f.prepared, self.f.clean, self.f.base / 'new-inputs', original_scope=self.f.scope)
        result = ordinary_resources.stage(staged, self.retained)
        checked = package.check(result['root'])
        self.assertIn(extra.relative_to(self.f.clean).as_posix(), checked['descriptor']['resources'])
        files = self.consumer.native_controls._files(Path(result['root']))
        self.assertEqual(self.consumer.validate(files)[1], staged['capsule'])
        # A different valid source candidate under the same original input may
        # not adopt or overwrite the already published first retained package.
        with self.assertRaises(ValueError): self.stage()

    def test_descriptor_grammar_refuses_unsupported_or_escaping_inputs(self):
        raw = (self.f.source / 'plugin.yaml').read_bytes()
        for original in (raw.rstrip(b'\n'), raw.replace(b'resources:\n', b'resources: []\n'),
                         raw + b'resources:\n  - other\n'):
            with self.assertRaises(ValueError): self.codec.descriptor(original, ['native-controls.json'])
        for paths in (['../outside'], ['/outside'], ['${{ unsafe }}'], ['a\\b'], ['a', 'a'], ['z', 'a']):
            with self.assertRaises(ValueError): self.codec.descriptor(raw, paths)

    def test_authenticated_retained_reader_consumes_wrapper_and_original_deadline_owner_fences(self):
        staged = self.stage(); self.f.source = Path(staged['root'])
        shutil.rmtree(self.f.actions); self.f.actions.mkdir()
        for name in ('helpers', 'agents', 'native.yml'):
            source = self.f.source / 'workflows' / name
            if source.is_dir(): shutil.copytree(source, self.f.actions / name)
            else: shutil.copyfile(source, self.f.actions / name)
        for path in self.f.actions.rglob('*'):
            if path.is_file(): path.chmod(0o555 if path.stat().st_mode & 0o111 else 0o444)
        _, self.f.proof, _ = retained_fixture.RetainedReader.proof(self.f)
        self.f.proof['current_run']['provenance'].update(self.f.capsule['provenance'])
        context, calls = self.f.checked()
        self.assertEqual(context.bound_inputs(), (self.f.request, self.f.controls))
        self.assertEqual(len({end for name,end in calls}), 1)
        self.assertLessEqual(context.deadline, context.port._caller_end_ns / 1_000_000_000)
        shutil.rmtree(self.f.source)
        self.assertEqual(self.f.checked()[0].bound_inputs(), (self.f.request, self.f.controls))
        stale = copy.deepcopy(self.f.proof['current_run']); stale['runtime_owner']['generation'] += 1
        with self.assertRaises(self.f.rc.RuntimeUnavailable): self.f.checked(after=stale)
        # A local mounted wrapper cannot replace authenticated captured bytes,
        # even if its own manifest key is recomputed.
        path = self.f.actions / self.codec.PATH.removeprefix('workflows/')
        value = json.loads(path.read_bytes()); value['capsule_key'] = '0' * 64
        value['key'] = admission.digest({k:v for k,v in value.items() if k != 'key'})
        path.chmod(0o644); path.write_bytes(admission.canonical(value)); path.chmod(0o444)
        with self.assertRaises(self.f.rc.RuntimeUnavailable): self.f.checked()
