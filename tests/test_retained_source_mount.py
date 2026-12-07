"""Mounted-source source controls: RPC/kernel positive seams are SCRIPTED.

Real disposable held-FD files/aliases and canonical staging are tested. No test
here proves a physical Podman session, guardian, mount or source authority.
"""
import base64
from contextlib import contextmanager
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import stat
import time
from unittest.mock import patch

from cf_workflows import runtime_package
from test_native_control_contract import ContractFixture
from test_controlled_runtime import ControlledReader
from test_retained_source import RetainedReader, typed_hash


class MountedReader(ContractFixture):
    fixture = ControlledReader.fixture
    port = ControlledReader.port
    proof = RetainedReader.proof

    def setup_source(self):
        self.fixture()
        self.reader = importlib.import_module(self.module.__package__ + '.retained_source_mount')
        source, old, self.mounted = self.proof(prefix='packages/unit/')
        self.full = {a['source_path']: (self.mounted[a['mount_path']][0], self.mounted[a['mount_path']][1])
                     for a in old['helper_capture']['aliases']}
        # The semantic original mode can differ from its read-only projection.
        inventory = {row['path']: row for row in old['source_manifest']['entries']}
        self.full = {name: (inventory[name]['mode'], raw) for name, (_, raw) in self.full.items()}
        self.full.update({row['path']: (inventory[row['path']]['mode'], base64.b64decode(row['data']))
                          for row in old['sources']})
        self.proof_v2 = {key: copy.deepcopy(value) for key, value in old.items() if key != 'sources'}
        self.proof_v2.update(version=2, kind='helper-source-mount-v2', source_mount={
            'version': 2, 'mount_root': '/engine-captured-source',
            'origin_run_id': old['current_run']['root_run_id'], 'bundle_id': old['source_manifest']['id'],
            'mapping': 'identity-relative-v1', 'owner_mapping': {'version': 1,
                'kind': 'local-podman-keepid-engine-owner-v1', 'uid': os.getuid(), 'gid': os.getgid()}})
        self.before = self.proof_v2['current_run']; self.port_value = self.port()
        return self.reader._metadata(self.proof_v2, self.before, self.port_value)

    def tree(self):
        root = self.base / 'captured files'; root.mkdir()
        for name, (mode, raw) in self.full.items():
            path = root / name; path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw); path.chmod(0o555 if mode & 0o111 else 0o444)
        for row in self.proof_v2['source_manifest']['entries']:
            if row['kind'] == 'directory': (root / row['path']).mkdir(parents=True, exist_ok=True)
        for path in sorted(root.rglob('*'), reverse=True):
            if path.is_dir(): path.chmod(0o555)
        root.chmod(0o555)
        def writable():
            root.chmod(0o755)
            for path in root.rglob('*'):
                if path.is_dir() and not path.is_symlink(): path.chmod(0o755)
        self.addCleanup(writable)
        return root

    @contextmanager
    def held(self, root, inventory, owner, end):
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            with self.reader._held_tree(fd, inventory, owner, end) as result: yield result
        finally: os.close(fd)

    def test_real_complete_disposable_tree_and_aliases_preserve_every_original_mode_and_byte(self):
        inventory, prefix, owner = self.setup_source(); root = self.tree()
        with self.held(root, inventory, owner, time.monotonic() + 2) as (full, check):
            package = self.reader._decode(self.proof_v2, self.before, self.mounted, full, prefix)
            self.assertEqual(full, self.full)
            self.assertEqual(package, self.module.native_controls._files(self.source))
            self.assertIn('workspace-agents.yml', full); self.assertNotIn('workspace-agents.yml', package)
            check()

    def test_actual_canonical_staged_host_descriptor_and_source_installation_bytes_are_not_omitted(self):
        inventory, prefix, owner = self.setup_source()
        stage = runtime_package.stage(self.base / 'canonical staged host')
        host = self.module.native_controls._files(stage)
        # Independent host/module bytes stay in the complete engine capture;
        # they do not replace the original helper package or its semantic modes.
        for name, row in host.items():
            self.full['captured-original-host/' + name] = row
        entries = self.proof_v2['source_manifest']['entries']
        entries += [{'path': 'captured-original-host/' + name, 'kind': 'file', 'mode': mode,
                     'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
                    for name, (mode, raw) in host.items()]
        entries.sort(key=lambda row: row['path'])
        self.proof_v2['source_manifest']['id'] = typed_hash({'version': 1, 'entries': entries})
        self.proof_v2['source_mount']['bundle_id'] = self.proof_v2['source_manifest']['id']
        inventory, prefix, owner = self.reader._metadata(self.proof_v2, self.before, self.port_value)
        root = self.tree()
        with self.held(root, inventory, owner, time.monotonic() + 2) as (full, check):
            self.reader._decode(self.proof_v2, self.before, self.mounted, full, prefix)
            for name in ('plugin.yaml', 'host/main.py', 'host/cf_workflows/runtime_package.py',
                         'host/cf_workflows/source-installation.json'):
                self.assertEqual(full['captured-original-host/' + name], host[name])
            self.assertEqual(len(full), len(self.full)); check()

    def test_strict_v2_missing_foreign_unmapped_and_noninteger_owner_evidence_refuses(self):
        self.setup_source()
        for injury in ('v1', 'kind', 'authority', 'current', 'capture', 'mount-version', 'mount-root', 'origin',
                       'bundle', 'mapping', 'missing-owner', 'owner-kind', 'owner-version', 'uid-bool',
                       'uid-zero', 'uid-overflow', 'foreign-uid', 'foreign-gid', 'extra-owner', 'extra-top'):
            proof = copy.deepcopy(self.proof_v2); mount = proof['source_mount']; owner = mount['owner_mapping']
            if injury == 'v1': proof['version'] = 1
            elif injury == 'kind': proof['kind'] = 'helper-source-mount-v1'
            elif injury == 'authority': proof['execution_authority'] = 'execute'
            elif injury == 'current': proof['current_run']['runtime_owner']['generation'] += 1
            elif injury == 'capture': proof['capture_identity'] = 'foreign'
            elif injury == 'mount-version': mount['version'] = True
            elif injury == 'mount-root': mount['mount_root'] = '/foreign'
            elif injury == 'origin': mount['origin_run_id'] = 'f' * 32
            elif injury == 'bundle': mount['bundle_id'] = '0' * 64
            elif injury == 'mapping': mount['mapping'] = 'relocated'
            elif injury == 'missing-owner': mount.pop('owner_mapping')
            elif injury == 'owner-kind': owner['kind'] = 'any-owner'
            elif injury == 'owner-version': owner['version'] = True
            elif injury == 'uid-bool': owner['uid'] = True
            elif injury == 'uid-zero': owner['uid'] = 0
            elif injury == 'uid-overflow': owner['uid'] = (1 << 32) - 1
            elif injury == 'foreign-uid': owner['uid'] += 1
            elif injury == 'foreign-gid': owner['gid'] += 1
            elif injury == 'extra-owner': owner['transport'] = 'podman'
            else: proof['sources'] = []
            with self.subTest(injury=injury), self.assertRaises((ValueError, KeyError)):
                self.reader._metadata(proof, self.before, self.port_value)

    def test_actual_real_effective_owner_mismatch_and_foreign_held_gid_refuse(self):
        inventory, prefix, owner = self.setup_source(); root = self.tree()
        for function in ('geteuid', 'getegid'):
            with self.subTest(function=function), patch.object(self.reader.os, function, return_value=owner[0] + 999), \
                 self.assertRaises(ValueError):
                self.reader._metadata(self.proof_v2, self.before, self.port_value)
        with self.assertRaises(ValueError):
            with self.held(root, inventory, (owner[0], owner[1] + 1), time.monotonic() + 2):
                self.fail('foreign held GID must refuse before yield')

    def test_real_missing_extra_wrongmode_symlink_hardlink_and_nonempty_directory_injuries_refuse(self):
        inventory, prefix, owner = self.setup_source(); root = self.tree()
        path = root / 'external-captured/empty'; directory = path.parent
        for injury in ('missing', 'extra', 'mode', 'symlink', 'hardlink', 'directory'):
            directory.chmod(0o755)
            if injury == 'missing': path.unlink()
            elif injury == 'extra': (directory / 'unexpected').write_bytes(b'extra')
            elif injury == 'mode': path.chmod(0o644)
            elif injury == 'symlink': path.unlink(); path.symlink_to(self.source / 'closure.json')
            elif injury == 'hardlink': path.unlink(); outside = self.base / 'outside-empty'; outside.write_bytes(b''); os.link(outside, path)
            else: path.unlink(); path.mkdir(); (path / 'unexpected').write_bytes(b'extra')
            directory.chmod(0o555)
            try:
                with self.subTest(injury=injury), self.assertRaises((ValueError, KeyError)):
                    with self.held(root, inventory, owner, time.monotonic() + 2): pass
            finally:
                directory.chmod(0o755)
                if path.is_dir() and not path.is_symlink(): (path / 'unexpected').unlink(); path.rmdir()
                elif path.exists() or path.is_symlink(): path.unlink()
                extra = directory / 'unexpected'
                if extra.exists(): extra.unlink()
                path.write_bytes(b''); path.chmod(0o444); directory.chmod(0o555)

    def test_real_held_file_and_directory_replacement_refuse_and_close_every_descriptor(self):
        inventory, prefix, owner = self.setup_source(); root = self.tree()
        before = set(os.listdir('/proc/self/fd'))
        path = root / 'external-captured/empty'; parent = path.parent
        with self.assertRaises(ValueError):
            with self.held(root, inventory, owner, time.monotonic() + 2) as (files, check):
                parent.chmod(0o755); path.unlink(); path.write_bytes(b''); path.chmod(0o444); parent.chmod(0o555)
                check()
        self.assertEqual(set(os.listdir('/proc/self/fd')), before)

    def test_alias_bytes_order_source_identity_and_complete_capture_omission_refuse(self):
        inventory, prefix, owner = self.setup_source()
        for injury in ('alias-source', 'alias-order', 'bundle', 'mount-bytes', 'full-missing', 'closure'):
            proof, mounted, full = copy.deepcopy((self.proof_v2, self.mounted, self.full))
            if injury == 'alias-source': proof['helper_capture']['aliases'][0]['source_path'] = 'foreign'
            elif injury == 'alias-order': proof['helper_capture']['aliases'].reverse()
            elif injury == 'bundle': proof['helper_capture']['bundle']['id'] = '0' * 64
            elif injury == 'mount-bytes': mounted[next(iter(mounted))] = (0o444, b'foreign')
            elif injury == 'full-missing': full.pop('workspace-agents.yml')
            else: full[prefix + 'closure.json'] = (0o644, b'{}')
            with self.subTest(injury=injury), self.assertRaises((ValueError, KeyError)):
                self.reader._decode(proof, self.before, mounted, full, prefix)

    def test_scripted_capability_handoff_uses_same_end_and_fresh_source_twice_without_v1(self):
        inventory, prefix, owner = self.setup_source(); root = self.tree(); queries = []
        @contextmanager
        def capture(entries, actual_owner, end):
            self.assertEqual(actual_owner, owner)
            with self.held(root, entries, owner, end) as pair: yield pair
        def rpc(descriptor, query, end):
            queries.append((query['operation'], end))
            return copy.deepcopy(self.before if query['operation'] == 'get_current_run' else self.proof_v2)
        with patch.object(self.rc, '_rpc', side_effect=rpc), patch.object(self.reader, '_capture', capture):
            result = self.reader.read(self.port_value, _actions_root=self.actions)
        self.assertIs(type(result), self.reader.MountedSource)
        self.assertEqual({p: (m, b) for p, m, b in result.files}, self.full)
        self.assertEqual([q for q, _ in queries], ['get_current_run', 'get_current_source_mount_v2',
                         'get_current_source_mount_v2', 'get_current_run'])
        self.assertEqual(len({end for _, end in queries}), 1)
        self.assertLessEqual(queries[0][1], self.port_value._caller_end_ns / 1e9)
        self.assertEqual(self.rc.strict_json(result.association_json)['execution_authority'], 'none')
        with self.assertRaises(ValueError): self.reader.MountedSource({}, {}, {}, 1)

    def test_scripted_final_owner_source_and_helper_mutation_never_return_sealed_evidence(self):
        inventory, prefix, owner = self.setup_source(); root = self.tree()
        for injury in ('owner', 'source', 'helper', 'expired'):
            count = [0]
            @contextmanager
            def capture(entries, actual_owner, end):
                with self.held(root, entries, actual_owner, end) as pair: yield pair
            def rpc(descriptor, query, end):
                count[0] += 1
                result = copy.deepcopy(self.before if query['operation'] == 'get_current_run' else self.proof_v2)
                if count[0] == 3:
                    if injury == 'owner': result['current_run']['runtime_owner']['generation'] += 1
                    elif injury == 'source': result['capture_identity'] = '8' * 64
                    elif injury == 'helper': (self.actions / 'native.yml').chmod(0o644)
                    else: self.port_value._caller_end_ns = 1; raise TimeoutError('actual original end expired')
                return result
            try:
                with self.subTest(injury=injury), patch.object(self.rc, '_rpc', side_effect=rpc), \
                     patch.object(self.reader, '_capture', capture), self.assertRaises(self.rc.RuntimeUnavailable):
                    self.reader.read(self.port_value, _actions_root=self.actions)
            finally: (self.actions / 'native.yml').chmod(0o444)

    def test_missing_original_end_refuses_before_rpc_or_physical_read(self):
        self.setup_source()
        with patch.object(self.rc, '_rpc', side_effect=AssertionError('RPC before carried end')), \
             self.assertRaises(self.rc.RuntimeUnavailable):
            self.reader.read(self.port(carried=False), _actions_root=self.actions)

    def test_kernel_mountinfo_shape_limits_overmount_rw_and_changed_device_refuse(self):
        self.setup_source(); info = self.source.stat(); device = str(os.major(info.st_dev)) + ':' + str(os.minor(info.st_dev))
        good = ('1 0 ' + device + ' / /engine-captured-source ro - tmpfs tmpfs ro\n').encode()
        # Parsing only: this is not a kernel read-only positive.
        from io import BytesIO
        with patch('builtins.open', side_effect=lambda *a, **k: BytesIO(good)):
            self.assertEqual(self.reader._mountinfo(info, time.monotonic() + 2), good)
        for raw in (good.replace(b' ro -', b' rw -'), good + good, good.replace(b' /engine-', b' /engine-captured-source/child/engine-'),
                    good.replace(device.encode(), b'999:999'), good[:-1], b'x' * ((64 << 10) + 1)):
            with self.subTest(raw=raw[:80]), patch('builtins.open', side_effect=lambda *a, **k: BytesIO(raw)), \
                 self.assertRaises(ValueError): self.reader._mountinfo(info, time.monotonic() + 2)

    def test_actual_writable_filesystem_refuses_even_with_readonly_file_permissions(self):
        inventory, prefix, owner = self.setup_source(); root = self.tree()
        self.assertFalse(os.statvfs(root).f_flag & os.ST_RDONLY)
        real_open, real_stat = os.open, os.stat; before = set(os.listdir('/proc/self/fd'))
        def fixed_name(name, flags, *args, **kwargs):
            if name == 'engine-captured-source': return real_open(root, flags)
            return real_open(name, flags, *args, **kwargs)
        def fixed_stat(name, *args, **kwargs):
            if name == 'engine-captured-source': return real_stat(root, follow_symlinks=False)
            return real_stat(name, *args, **kwargs)
        # Only fixed-name lookup is redirected to a real disposable writable
        # filesystem; no kernel flag, metadata owner, FD or positive is forged.
        with patch.object(self.reader.os, 'open', side_effect=fixed_name), \
             patch.object(self.reader.os, 'stat', side_effect=fixed_stat), self.assertRaises(ValueError):
            with self.reader._capture(inventory, owner, time.monotonic() + 2): pass
        self.assertEqual(set(os.listdir('/proc/self/fd')), before)

    def test_real_tree_expired_end_refuses_and_closes_all_owned_descriptors(self):
        inventory, prefix, owner = self.setup_source(); root = self.tree(); before = set(os.listdir('/proc/self/fd'))
        with self.assertRaises(ValueError):
            with self.held(root, inventory, owner, 1): pass
        self.assertEqual(set(os.listdir('/proc/self/fd')), before)
