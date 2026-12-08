"""Mounted-source metadata, alias and mount grammar rules with literal values.

Real owner, held-FD identities, kernel flags and mutation boundaries remain
integrations. Literal mountinfo bytes here establish parser behavior only.
"""
import base64
import copy
import hashlib
import io
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.test_retained_source_rules import proof_values, typed_hash
from prfix import retained_source_mount as reader

rc = reader.rc


def mount_values():
    old, _, port, package = proof_values()
    prefix = 'packages/unit/'
    package[reader._ANCHOR] = (0o644, b'explicit captured runtime source')
    closure = rc.strict_json(package['closure.json'][1])
    closure['files'][reader._ANCHOR] = hashlib.sha256(package[reader._ANCHOR][1]).hexdigest()
    package['closure.json'] = (0o644, rc.go_json(closure))
    full = {prefix + path: row for path, row in package.items()}
    full.update({'workspace-agents.yml': (0o640, b'unrelated workspace'), 'external-captured/empty': (0o600, b'')})
    entries = [{'path': 'external-captured', 'kind': 'directory', 'mode': 0o700, 'size': 0}]
    entries.extend({'path': path, 'kind': 'file', 'mode': mode, 'size': len(raw),
        'sha256': hashlib.sha256(raw).hexdigest()} for path, (mode, raw) in full.items())
    entries.sort(key=lambda row: row['path'])
    mounted = {path.removeprefix('workflows/'): (0o555 if mode & 0o111 else 0o444, raw)
        for path, (mode, raw) in package.items() if path.startswith('workflows/')}
    rows = [{'path': path, 'mode': mode, 'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
            for path, (mode, raw) in sorted(mounted.items())]
    manifest = {'version': 1, 'origin_run_id': '', 'entries': entries,
                'id': typed_hash({'version': 1, 'entries': entries})}
    before = old['current_run']
    proof = {'version': 2, 'kind': 'helper-source-mount-v2', 'execution_authority': 'none',
        'current_run': before, 'capture_identity': '9' * 64, 'source_manifest': manifest,
        'helper_capture': {'workflow': before['original_action']['workflow'],
            'bundle': {'origin_run_id': before['root_run_id'], 'id': typed_hash(rows), 'files': rows},
            'aliases': [{'source_path': prefix + 'workflows/' + row['path'], 'mount_path': row['path']} for row in rows]},
        'source_mount': {'version': 2, 'mount_root': '/engine-captured-source',
            'origin_run_id': before['root_run_id'], 'bundle_id': manifest['id'], 'mapping': 'identity-relative-v1',
            'owner_mapping': {'version': 1, 'kind': 'local-podman-keepid-engine-owner-v1', 'uid': 1000, 'gid': 1000}}}
    return proof, before, port, mounted, full, package


class SourceMountRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('source mount rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        for name, value in (('monotonic', 100.0), ('monotonic_ns', 100_000_000_000)):
            clock = patch.object(rc.time, name, return_value=value)
            clock.start(); self.addCleanup(clock.stop)
        # Metadata's current process-identity observations are explicit ports.
        # Actual effective-owner and held-file ownership remain integrations.
        for name in ('getuid', 'geteuid', 'getgid', 'getegid'):
            owner = patch.object(reader.os, name, return_value=1000)
            owner.start(); self.addCleanup(owner.stop)
        self.proof, self.before, self.port, self.mounted, self.full, self.package = mount_values()

    def test_missing_original_end_refuses_before_rpc_or_physical_read(self):
        self.assertEqual(self.port._inspection_deadline(2.0, require_caller=True), 102.0)
        self.port._caller_end_ns = None
        with patch.object(rc, '_rpc', side_effect=AssertionError('RPC before carried end')), \
                patch.object(reader, '_capture', side_effect=AssertionError('capture before carried end')):
            with self.assertRaises(rc.RuntimeUnavailable):
                reader.read(self.port, _actions_root=Path('/unit/actions'))

    def mountinfo(self, raw):
        info = SimpleNamespace(st_dev=os.makedev(8, 1))
        # Shadow only this module's open lookup. Never replace global open,
        # Path.open, or the runner's report-writing APIs.
        with patch.object(reader, 'open', create=True, side_effect=lambda *args: io.BytesIO(raw)) as opened:
            result = reader._mountinfo(info, 102.0)
        opened.assert_called_once_with('/proc/self/mountinfo', 'rb')
        return result

    def test_mountinfo_shape_limits_overmount_rw_and_changed_device_refuse(self):
        good = b'1 0 8:1 / /engine-captured-source ro - tmpfs tmpfs ro\n'
        self.assertEqual(self.mountinfo(good), good)
        for raw in (good.replace(b' ro -', b' rw -'), good + good,
                    good.replace(b' /engine-', b' /engine-captured-source/child/engine-'),
                    good.replace(b'8:1', b'999:999'), good[:-1], b'x' * ((64 << 10) + 1)):
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError): self.mountinfo(raw)

    def test_mount_path_accepts_only_four_linux_escapes(self):
        self.assertEqual(reader._mount_path('/space\\040tab\\011line\\012slash\\134'), '/space tab\tline\nslash\\')
        for value in ('/unknown\\041', '/incomplete\\04', '/trailing\\', '/nul\\000'):
            with self.subTest(value=value), self.assertRaises(ValueError): reader._mount_path(value)

    def test_mountinfo_optional_fields_have_closed_propagation_grammar(self):
        base = b'1 0 8:1 / /engine-captured-source ro%s - tmpfs tmpfs ro\n'
        for fields in (b'', b' shared:2', b' master:4 propagate_from:5 unbindable'):
            raw = base % fields
            self.assertEqual(self.mountinfo(raw), raw)
        for fields in (b' shared:0', b' foreign:1', b' unbindable:1', b' master:abc', b' shared:1:2'):
            with self.subTest(fields=fields), self.assertRaises(ValueError): self.mountinfo(base % fields)

    def test_mounted_source_constructor_is_closed_and_detaches_data(self):
        with self.assertRaises(ValueError): reader.MountedSource({}, {}, {}, 102.0)
        association = {'execution_authority': 'none', 'current_run': self.before}
        saved = copy.deepcopy(association)
        result = reader.MountedSource(self.full, self.package, association, 102.0, _seal=reader._SEAL)
        association['current_run']['runtime_owner']['generation'] += 1
        self.assertEqual(rc.strict_json(result.association_json), saved)
        self.assertEqual({path: (mode, raw) for path, mode, raw in result.files}, self.full)
        self.assertFalse(hasattr(result, 'before_reserve'))

    def test_strict_v2_missing_foreign_unmapped_and_noninteger_owner_evidence_refuses(self):
        self.assertTrue(reader._metadata(self.proof, self.before, self.port)[0])
        for injury in ('v1', 'kind', 'authority', 'current', 'capture', 'mount-version', 'mount-root', 'origin',
                       'bundle', 'mapping', 'missing-owner', 'owner-kind', 'owner-version', 'uid-bool',
                       'uid-zero', 'uid-overflow', 'foreign-uid', 'foreign-gid', 'extra-owner', 'extra-top'):
            proof = copy.deepcopy(self.proof); mount = proof['source_mount']; owner = mount['owner_mapping']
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
                reader._metadata(proof, self.before, self.port)

    def test_alias_bytes_order_source_identity_and_complete_capture_omission_refuse(self):
        inventory, prefix, owner = reader._metadata(self.proof, self.before, self.port)
        self.assertEqual(reader._decode(self.proof, self.before, self.mounted, self.full, prefix), self.package)
        for injury in ('alias-source', 'alias-order', 'bundle', 'mount-bytes', 'full-missing', 'closure'):
            proof, mounted, full = copy.deepcopy((self.proof, self.mounted, self.full))
            if injury == 'alias-source': proof['helper_capture']['aliases'][0]['source_path'] = 'foreign'
            elif injury == 'alias-order': proof['helper_capture']['aliases'].reverse()
            elif injury == 'bundle': proof['helper_capture']['bundle']['id'] = '0' * 64
            elif injury == 'mount-bytes': mounted[next(iter(mounted))] = (0o444, b'foreign')
            elif injury == 'full-missing': full.pop('workspace-agents.yml')
            else: full[prefix + 'closure.json'] = (0o644, b'{}')
            with self.subTest(injury=injury), self.assertRaises((ValueError, KeyError)):
                reader._decode(proof, self.before, mounted, full, prefix)
