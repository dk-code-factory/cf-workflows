"""Retained source-frame rules with literal inventory/alias/complement bytes.

Canonical capture, compiler/source joins and actual mount mutation remain
integration tests. These values claim no authenticated engine execution.
"""
import base64
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from tests.test_selected_applied_data import golden
sys.path.insert(0, str(Path(__file__).resolve().parents[1] /
                       'cf_workflows/workflows/dk-pr-fix/workflows/helpers'))
from prfix import retained_source as source

rc = source.rc


def typed_hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def proof_values():
    endpoint, _ = golden()
    before = endpoint['dependency']['current_run']
    before['original_action'].update(workflow='packages/unit/workflows/helper.yml', job_id='action', step_id='action')
    prefix = 'packages/unit/'
    package = {source._CONTRACT: (0o644, b'explicit contract bytes'),
               'workflows/helpers/literal.py': (0o755, b'explicit helper bytes')}
    closure = {'schema_version': 1, 'kind': 'resource_closure', 'suite': 'cf-workflows',
               'workflow': 'cf-workflows:dk-pr-fix', 'entry': 'workflows/main.yml',
               'files': {path: hashlib.sha256(raw).hexdigest() for path, (_, raw) in package.items()}}
    package['closure.json'] = (0o644, rc.go_json(closure))
    complete = {prefix + path: row for path, row in package.items()}
    complete['workspace-agents.yml'] = (0o640, b'unrelated captured workspace')
    complete['external-captured/empty'] = (0o600, b'')
    entries = [{'path': 'external-captured', 'kind': 'directory', 'mode': 0o700, 'size': 0}]
    entries.extend({'path': path, 'kind': 'file', 'mode': mode, 'size': len(raw),
                    'sha256': hashlib.sha256(raw).hexdigest()} for path, (mode, raw) in complete.items())
    entries.sort(key=lambda row: row['path'])
    mounted = {path.removeprefix('workflows/'): (0o555 if mode & 0o111 else 0o444, raw)
               for path, (mode, raw) in package.items() if path.startswith('workflows/')}
    rows = [{'path': path, 'mode': mode, 'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
            for path, (mode, raw) in sorted(mounted.items())]
    aliases = [{'source_path': prefix + 'workflows/' + row['path'], 'mount_path': row['path']} for row in rows]
    aliased = {row['source_path'] for row in aliases}
    proof = {'version': 1, 'kind': 'helper-source-closure-v1', 'execution_authority': 'none',
        'current_run': before, 'capture_identity': '9' * 64,
        'source_manifest': {'version': 1, 'origin_run_id': '',
            'id': typed_hash({'version': 1, 'entries': entries}), 'entries': entries},
        'helper_capture': {'workflow': before['original_action']['workflow'],
            'bundle': {'origin_run_id': before['root_run_id'], 'id': typed_hash(rows), 'files': rows}, 'aliases': aliases},
        'sources': [{'path': row['path'], 'data': base64.b64encode(complete[row['path']][1]).decode()}
            for row in entries if row['kind'] == 'file' and row['path'] not in aliased]}
    port = object.__new__(rc.RuntimeComponentPort)
    port._context = copy.deepcopy(before['original_action']); port._owner = copy.deepcopy(before['runtime_owner'])
    port._phase = 'execute'; port._operation = 'prepare'; port._caller_end_ns = 200_000_000_000
    port._descriptor = {'socket': '/unit/socket', 'token': 'f' * 64}
    return proof, mounted, port, package


class SourceReadReached(BaseException):
    """The real preparation guards reached source acquisition."""


class RetainedSourceRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('retained source rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        for name, value in (('monotonic', 100.0), ('monotonic_ns', 100_000_000_000)):
            clock = patch.object(rc.time, name, return_value=value)
            clock.start(); self.addCleanup(clock.stop)

    def test_missing_or_expired_original_end_refuses_before_source_rpc(self):
        proof, _, port, _ = proof_values()
        with patch.object(rc, '_rpc', return_value=proof['current_run']) as rpc, \
                patch.object(source, 'read', side_effect=SourceReadReached) as read:
            with self.assertRaises(SourceReadReached):
                source.preparation(port, _actions_root=Path('/unit/actions'))
            self.assertEqual(read.call_args.args[2], 102.0)
            rpc.reset_mock(); read.reset_mock()
            for end in (None, 1):
                with self.subTest(end=end):
                    port._caller_end_ns = end
                    with self.assertRaises(rc.RuntimeUnavailable):
                        source.preparation(port, _actions_root=Path('/unit/actions'))
            rpc.assert_not_called(); read.assert_not_called()

    def test_inventory_count_and_total_byte_limits_include_implicit_directories(self):
        entries = [{'path': 'a/file', 'kind': 'file', 'mode': 0o644, 'size': 32 << 20, 'sha256': 'a' * 64}]
        def inventory():
            return {'version': 1, 'origin_run_id': '', 'entries': copy.deepcopy(entries),
                    'id': typed_hash({'version': 1, 'entries': entries})}
        self.assertEqual(source._MAX_FILES, 4096); self.assertEqual(source._MAX_BYTES, 32 << 20)
        self.assertEqual(list(source._inventory(inventory())), ['a/file'])
        entries.append({'path': 'b', 'kind': 'file', 'mode': 0o600, 'size': 1, 'sha256': 'b' * 64})
        with self.assertRaises(rc.RuntimeUnavailable): source._inventory(inventory())
        entries[0]['size'] = 0
        with patch.object(source, '_MAX_FILES', 3):
            self.assertEqual(len(source._inventory(inventory())), 2)
            entries[1]['path'] = 'b/c'
            with self.assertRaises(rc.RuntimeUnavailable): source._inventory(inventory())

    def test_file_cannot_also_be_a_parent_directory(self):
        proof, _, _, _ = proof_values()
        inventory = proof['source_manifest']
        self.assertTrue(source._inventory(inventory))
        entries = [{'path': 'a', 'kind': 'file', 'mode': 0o644, 'size': 0, 'sha256': 'a' * 64},
                   {'path': 'a/b', 'kind': 'file', 'mode': 0o644, 'size': 0, 'sha256': 'b' * 64}]
        inventory.update(entries=entries, id=typed_hash({'version': 1, 'entries': entries}))
        with self.assertRaises(rc.RuntimeUnavailable): source._inventory(inventory)

    def test_paths_are_relative_literal_and_bounded(self):
        source._path('packages/unit/é space/file')
        source._path('a' * 4096)
        for path in ('/absolute', '../foreign', 'a/../foreign', 'a//foreign', '${{ input.path }}', 'a' * 4097):
            with self.subTest(path=path[:30]), self.assertRaises(rc.RuntimeUnavailable): source._path(path)

    def test_closed_inventory_alias_complement_and_owner_injuries_refuse(self):
        proof, mounted, port, package = proof_values()
        self.assertEqual(source._decode_owned(proof, proof['current_run'], port, mounted, source._CONTRACT)[0], package)
        for injury in ('version', 'kind', 'authority', 'current', 'capture', 'manifest-id', 'manifest-version',
                       'manifest-owner', 'entry-mode', 'entry-bool', 'entry-kind', 'entry-size', 'entry-order',
                       'directory-sha', 'bundle-id', 'bundle-owner', 'bundle-mode', 'alias-order', 'alias-source',
                       'alias-mount', 'alias-duplicate', 'source-order', 'source-missing', 'source-bytes', 'source-null'):
            changed = copy.deepcopy(proof)
            entry = changed['source_manifest']['entries'][-1]
            bundle = changed['helper_capture']['bundle']; aliases = changed['helper_capture']['aliases']
            if injury == 'version': changed['version'] = True
            elif injury == 'kind': changed['kind'] = 'foreign'
            elif injury == 'authority': changed['execution_authority'] = 'execute'
            elif injury == 'current': changed['current_run']['runtime_owner']['generation'] += 1
            elif injury == 'capture': changed['capture_identity'] = 'foreign'
            elif injury == 'manifest-id': changed['source_manifest']['id'] = '0' * 64
            elif injury == 'manifest-version': changed['source_manifest']['version'] = True
            elif injury == 'manifest-owner': changed['source_manifest']['origin_run_id'] = 'a' * 32
            elif injury == 'entry-mode': entry['mode'] = 0o1000
            elif injury == 'entry-bool': entry['mode'] = True
            elif injury == 'entry-kind': entry['kind'] = 'symlink'
            elif injury == 'entry-size': entry['size'] = 33 << 20
            elif injury == 'entry-order': changed['source_manifest']['entries'].reverse()
            elif injury == 'directory-sha': next(row for row in changed['source_manifest']['entries']
                                                if row['kind'] == 'directory')['sha256'] = '0' * 64
            elif injury == 'bundle-id': bundle['id'] = '0' * 64
            elif injury == 'bundle-owner': bundle['origin_run_id'] = 'a' * 32
            elif injury == 'bundle-mode': bundle['files'][0]['mode'] = 0o644
            elif injury == 'alias-order': aliases.reverse()
            elif injury == 'alias-source': aliases[0]['source_path'] = 'foreign'
            elif injury == 'alias-mount': aliases[0]['mount_path'] = '../foreign'
            elif injury == 'alias-duplicate': aliases[-1] = aliases[0]
            elif injury == 'source-order': changed['sources'].reverse()
            elif injury == 'source-missing': changed['sources'].pop()
            elif injury == 'source-bytes': changed['sources'][0]['data'] = 'Zm9yZWlnbg=='
            else: changed['sources'][0]['data'] = None
            # Rehash semantic injuries so a mere stale manifest/bundle identity
            # cannot account for the refusal under test.
            if injury not in ('manifest-id', 'entry-order'):
                changed['source_manifest']['id'] = typed_hash({'version': 1,
                    'entries': changed['source_manifest']['entries']})
            if injury != 'bundle-id': bundle['id'] = typed_hash(bundle['files'])
            with self.subTest(injury=injury), self.assertRaises((ValueError, TypeError)):
                source._decode_owned(changed, proof['current_run'], port, mounted, source._CONTRACT)
