"""Stock artifact binding rules over literal authenticated records and byte ports."""
import copy
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import stat
import struct
import subprocess
import tarfile
import unittest
from unittest.mock import Mock, patch

from tests import preferences_update_stock_artifacts as artifacts


class LiteralBinding:
    """Immutable artifact bytes and authentic digest relationships, without files."""
    def __init__(self):
        self.root = Path('/memory/stock')
        self.bodies, self.values = {}, {}
        self.inputs={}
        self.engine={'version':'0.2.20','commit':'a'*40,'dirty':'false','source_fingerprint':'b'*64,
                     'go':'go1.27.3','os':'linux','arch':'amd64'}
        # Deliberately SCRIPTED ELF-shaped bytes, never executed/native evidence.
        elf=bytearray(120);elf[:6]=b'\x7fELF\x02\x01'
        struct.pack_into('<H',elf,18,62);struct.pack_into('<Q',elf,32,64)
        struct.pack_into('<HH',elf,54,56,1);struct.pack_into('<I',elf,64,1)
        self.write('cli',bytes(elf),mode=0o555)
        data=b'SCRIPTED source member, not a compiler product\n'
        archive=io.BytesIO()
        with tarfile.open(fileobj=archive,mode='w:') as output:
            member=tarfile.TarInfo('scripted.go');member.size=len(data);member.mode=0o600
            output.addfile(member,io.BytesIO(data))
        self.write('source_archive',archive.getvalue())
        self.write('source_inventory',{'scripted.go':dict(size=len(data),mode=0o600,
            uid=1000,gid=1000,nlink=1,sha256=hashlib.sha256(data).hexdigest())})
        metadata='github.com/dk-code-factory/agent-workflow/internal/buildinfo.'
        self.write('receipt',{'commit':self.engine['commit'],'source_fingerprint':self.engine['source_fingerprint'],
            'compiler':{'settings':{'GOVERSION':'go1.27.3'},'tools':dict.fromkeys(('go','compile','link'),'c'*64)},
            'flags':f'-X {metadata}Commit={self.engine["commit"]} -X {metadata}Dirty=false -X {metadata}SourceFingerprint={self.engine["source_fingerprint"]}',
            'environment_sha256':'d'*64,'binary_sha256':self.inputs['cli']['sha256'],
            'producer_commit':'e'*40,'producer_sha256':'f'*64,'archive_verified_before_after':True})
        self.write('tuple',{'format':'cf-f4-common-six-artifact-tuple-v1','cli':self.inputs['cli']['path'],
            'commit':self.engine['commit'],'source_fingerprint':self.engine['source_fingerprint'],
            'same_frozen_archive_all_six':True,'runtime_authorized':False,'release_qualified':False,
            'sha256':{self.inputs[k]['path']:self.inputs[k]['sha256'] for k in ('cli','receipt')}})
        result={'returncode':0,'timed_out':False,'cleanup':[],'timeout_seconds':2460}
        self.write('common_returncode',result)
        self.write('output_verification',{'stages':[{'name':'common','receipt':copy.deepcopy(self.inputs['common_returncode']),
                                                   'value':result}]})
        self.source={'commit':self.engine['commit'],'tree':'1'*40,'fingerprint':self.engine['source_fingerprint'],
            'files':1,'archive_sha256':self.inputs['source_archive']['sha256'],
            'inventory_sha256':self.inputs['source_inventory']['sha256']}
        self.write('output_packet',{'format':'cf-current-common-six-built-output-packet-v1',
            'compile_completed':True,'runtime_authorized':False,'release_qualified':False,'consumer_qualification':False,
            'source':{**self.source,'archive':copy.deepcopy(self.inputs['source_archive']),
                      'inventory':copy.deepcopy(self.inputs['source_inventory'])},
            'tuple':copy.deepcopy(self.inputs['tuple']),
            'actual_artifact_sha256':{self.inputs['cli']['path']:self.inputs['cli']['sha256']},
            'files':{'verification.json':copy.deepcopy(self.inputs['output_verification'])}})
        self.write('completed',{'compilation_only':True,'runtime_authorized':False,'source':self.engine['commit'],
                                'six_tuple_sha256':self.inputs['tuple']['sha256']})
        self.write('independent_review',{'format':'support-current-common-six-actual-output-review-v1',
            'finding_count':0,'findings':[],'release_or_runtime_authority':False,
            'packet_sha256':self.inputs['output_packet']['sha256'],'tuple_sha256':self.inputs['tuple']['sha256'],
            'source_commit':self.engine['commit'],'source_fingerprint':self.engine['source_fingerprint'],
            'artifact_sha256':{self.inputs['cli']['path']:self.inputs['cli']['sha256']}})
        self.profile={'format':'cf-preferences-update-stock-binding-v1','engine':self.engine,'inputs':self.inputs,
            'source':self.source,'runtime_approved':False,'runtime_qualified':False,'release_qualified':False}

        self.path = self.root / 'profile.json'
        self.save()
        self.environment = {'CF_PREFERENCES_UPDATE_STOCK_COMPONENT': '1',
                            'CF_PLAN_ENGINE': self.inputs['cli']['path']}

    def write(self, role, value, mode=0o600):
        raw = value if isinstance(value, bytes) else (json.dumps(value, sort_keys=True) + '\n').encode()
        self.values[role] = copy.deepcopy(value)
        self.bodies[str(self.root / role)] = raw
        self.inputs[role] = {'path': str(self.root / role), 'sha256': hashlib.sha256(raw).hexdigest(),
            'size': len(raw), 'mode': mode, 'uid': 1000, 'gid': 1000, 'nlink': 1}

    def save(self):
        raw = (json.dumps(self.profile, sort_keys=True) + '\n').encode()
        self.bodies[str(self.path)] = raw
        self.profile_record = {'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw),
                               'mode': 0o600, 'uid': 1000, 'gid': 1000, 'nlink': 1}

    def rebind(self):
        # Recompute dependent hashes so each semantic injury reaches its real
        # consumer instead of stopping at an unrelated stale receipt digest.
        tuple_ = self.values['tuple']
        tuple_['sha256'] = {self.inputs[role]['path']: self.inputs[role]['sha256'] for role in ('cli', 'receipt')}
        self.write('tuple', tuple_)
        self.source.update(archive_sha256=self.inputs['source_archive']['sha256'],
                           inventory_sha256=self.inputs['source_inventory']['sha256'])
        proof = self.values['output_verification']
        proof['stages'][0].update(receipt=copy.deepcopy(self.inputs['common_returncode']),
                                 value=copy.deepcopy(self.values['common_returncode']))
        self.write('output_verification', proof)
        packet = self.values['output_packet']
        packet['source'].update(archive=copy.deepcopy(self.inputs['source_archive']),
                                inventory=copy.deepcopy(self.inputs['source_inventory']))
        packet['tuple'] = copy.deepcopy(self.inputs['tuple'])
        packet['actual_artifact_sha256'] = {self.inputs['cli']['path']: self.inputs['cli']['sha256']}
        packet['files']['verification.json'] = copy.deepcopy(self.inputs['output_verification'])
        self.write('output_packet', packet)
        completed = self.values['completed']
        completed['six_tuple_sha256'] = self.inputs['tuple']['sha256']
        self.write('completed', completed)
        review = self.values['independent_review']
        review.update(packet_sha256=self.inputs['output_packet']['sha256'],
                      tuple_sha256=self.inputs['tuple']['sha256'],
                      artifact_sha256={self.inputs['cli']['path']: self.inputs['cli']['sha256']})
        self.write('independent_review', review)
        self.save()

    def read(self, record):
        raw = self.bodies[record['path']]
        # This reader port supplies an already authenticated _read result.
        assert hashlib.sha256(raw).hexdigest() == record['sha256']
        assert len(raw) == record['size']
        return raw


class StockArtifactRules(unittest.TestCase):
    def setUp(self):
        self.binding = LiteralBinding()
        for owner, name in ((Path, 'read_text'), (Path, 'read_bytes'),
                            (subprocess, 'Popen'), (sqlite3, 'connect')):
            self.enterContext(patch.object(owner, name, side_effect=AssertionError('unexpected I/O')))
        self.enterContext(patch.object(artifacts, 'PROFILE', self.binding.path))
        self.enterContext(patch.object(artifacts, 'PROFILE_RECORD', self.binding.profile_record))
        self.read = self.enterContext(patch.object(artifacts, '_read', side_effect=self.binding.read))

    def qualify(self):
        with patch.object(artifacts, 'PROFILE_RECORD', self.binding.profile_record):
            return artifacts.qualified_inputs(self.binding.environment)

    def test_closed_binding_returns_complete_version_shape_without_files_or_processes(self):
        actual = self.qualify()
        self.assertEqual(actual['engine'], self.binding.engine)
        self.assertEqual(set(actual['engine']), artifacts.VERSION_FIELDS)
        self.assertIs(actual['runtime_approved'], False)
        self.assertEqual(self.read.call_count, 22)

    def test_missing_foreign_optin_and_cli_refuse_without_discovery(self):
        for environment in ({}, {**self.binding.environment, 'CF_PLAN_ENGINE': '/foreign'},
                            {**self.binding.environment, 'CF_PREFERENCES_UPDATE_STOCK_COMPONENT': 'true'}):
            with self.subTest(environment=environment):
                self.read.reset_mock()
                with self.assertRaises(AssertionError): artifacts.qualified_inputs(environment)
                self.assertEqual([call.args[0]['path'] for call in self.read.call_args_list], [str(self.binding.path)])

    def test_receipt_and_full_version_shape_are_strict_after_rebinding_scripted_hashes(self):
        original = copy.deepcopy(self.binding.values['receipt'])
        for injury in ('missing', 'extra', 'commit', 'fingerprint', 'binary', 'flags', 'compiler', 'archive', 'tools'):
            with self.subTest(injury=injury):
                changed = copy.deepcopy(original)
                if injury == 'missing': changed.pop('producer_sha256')
                elif injury == 'extra': changed['dirty'] = 'false'
                elif injury == 'commit': changed['commit'] = '0' * 40
                elif injury == 'fingerprint': changed['source_fingerprint'] = '0' * 64
                elif injury == 'binary': changed['binary_sha256'] = '0' * 64
                elif injury == 'flags': changed['flags'] += ' -X foreign=true'
                elif injury == 'compiler': changed['compiler']['settings']['GOVERSION'] = 'foreign'
                elif injury == 'tools': changed['compiler']['tools']['unexpected'] = '0' * 64
                else: changed['archive_verified_before_after'] = 1
                self.binding.write('receipt', changed); self.binding.rebind()
                with self.assertRaises(AssertionError): self.qualify()
        self.binding.write('receipt', original); self.binding.rebind()
        self.qualify()
        for field in ('arch', 'os', 'go', 'dirty', 'version', 'commit'):
            with self.subTest(field=field):
                saved = self.binding.engine.pop(field); self.binding.save()
                with self.assertRaises(AssertionError): self.qualify()
                self.binding.engine[field] = saved
        self.binding.save()
        self.qualify()

    def test_source_tuple_build_result_and_review_crossjoins_refuse_foreign_data(self):
        for role, key, bad in (('tuple', 'commit', 'foreign'), ('source', 'tree', 'foreign'),
                ('output_packet', 'compile_completed', False), ('common_returncode', 'returncode', 1),
                ('common_returncode', 'returncode', True), ('independent_review', 'finding_count', 1),
                ('independent_review', 'finding_count', False), ('completed', 'runtime_authorized', True)):
            with self.subTest(role=role, key=key, bad=bad):
                if role == 'source':
                    old = self.binding.source[key]; self.binding.source[key] = bad
                    self.binding.rebind()
                    with self.assertRaisesRegex(AssertionError, 'source provenance differs'): self.qualify()
                    self.binding.source[key] = old; self.binding.rebind()
                    continue
                original = copy.deepcopy(self.binding.values[role])
                self.binding.write(role, {**original, key: bad}); self.binding.rebind()
                with self.assertRaises(AssertionError): self.qualify()
                self.binding.write(role, original); self.binding.rebind()
        self.qualify()

    def test_static_elf_header_table_and_dynamic_interpreter_refuse_before_receipts(self):
        original = self.binding.values['cli']
        for fault in ('short', 'magic', 'class', 'machine', 'table-width', 'count', 'offset', 'dynamic'):
            changed = bytearray(original)
            if fault == 'short': changed = changed[:32]
            if fault == 'magic': changed[:4] = b'nope'
            if fault == 'class': changed[4] = 1
            if fault == 'machine': struct.pack_into('<H', changed, 18, 183)
            if fault == 'table-width': struct.pack_into('<H', changed, 54, 8)
            if fault == 'count': struct.pack_into('<H', changed, 56, 0)
            if fault == 'offset': struct.pack_into('<Q', changed, 32, 4096)
            if fault == 'dynamic': struct.pack_into('<I', changed, 64, 3)
            with self.subTest(fault=fault):
                self.binding.write('cli', bytes(changed), mode=0o555); self.binding.rebind()
                with self.assertRaises(AssertionError): self.qualify()
        self.binding.write('cli', original, mode=0o555); self.binding.rebind(); self.qualify()

    def test_archive_members_inventory_metadata_and_body_require_identical_provenance(self):
        data = b'SCRIPTED source member, not a compiler product\n'
        original = self.binding.values['source_archive']
        for fault in ('duplicate', 'owner', 'symlink', 'mode', 'body', 'outside'):
            output = io.BytesIO()
            with tarfile.open(fileobj=output, mode='w:') as archive:
                member = tarfile.TarInfo('../scripted.go' if fault == 'outside' else 'scripted.go')
                member.size, member.mode = len(data), 0o644 if fault == 'mode' else 0o600
                if fault == 'owner': member.uid = 1000
                if fault == 'symlink': member.type, member.linkname, member.size = tarfile.SYMTYPE, '/outside', 0
                archive.addfile(member, None if fault == 'symlink' else io.BytesIO(data if fault != 'body' else b'x' * len(data)))
                if fault == 'duplicate': archive.addfile(member, io.BytesIO(data))
            with self.subTest(fault=fault):
                self.binding.write('source_archive', output.getvalue()); self.binding.rebind()
                with self.assertRaises(AssertionError): self.qualify()
        self.binding.write('source_archive', original); self.binding.rebind(); self.qualify()
        original_inventory = copy.deepcopy(self.binding.values['source_inventory'])
        for field, bad in (('size', 999), ('mode', 0o777), ('nlink', 2), ('sha256', '0' * 64)):
            changed = copy.deepcopy(original_inventory); changed['scripted.go'][field] = bad
            with self.subTest(field=field):
                self.binding.write('source_inventory', changed); self.binding.rebind()
                with self.assertRaises(AssertionError): self.qualify()
        self.binding.write('source_inventory', original_inventory); self.binding.rebind(); self.qualify()

    def test_profile_and_authenticated_input_rereads_reject_changes_before_return(self):
        original_reader = self.binding.read
        profile_reads = 0
        def profile_changed(record):
            nonlocal profile_reads
            raw = original_reader(record)
            if record['path'] == str(self.binding.path):
                profile_reads += 1
                if profile_reads == 2:
                    value = artifacts._json(raw); value['runtime_approved'] = True
                    return json.dumps(value).encode()
            return raw
        self.read.side_effect = profile_changed
        with self.assertRaisesRegex(AssertionError, 'profile changed'): self.qualify()
        seen = {}
        def input_changed(record):
            raw = original_reader(record)
            path = record['path']; seen[path] = seen.get(path, 0) + 1
            if path == self.binding.inputs['receipt']['path'] and seen[path] == 2: return raw + b'\n'
            return raw
        self.read.side_effect = input_changed
        with self.assertRaisesRegex(AssertionError, 'input changed'): self.qualify()


# Capture the real reader before per-test authenticated byte-port installation.
READ = artifacts._read


class ArtifactRecordRules(unittest.TestCase):
    def test_json_decoder_requires_unique_keys_and_valid_json(self):
        self.assertEqual(artifacts._json(b'{"approved":false}'), {'approved': False})
        for raw in (b'{', b'{"approved":false,"approved":false}', b'{"nested":{"a":1,"a":2}}'):
            with self.subTest(raw=raw), self.assertRaises((ValueError, AssertionError)):
                artifacts._json(raw)

    def test_record_schema_path_size_and_numeric_metadata_before_descriptor_open(self):
        record = {'path': '/memory/stock/cli', 'sha256': 'a' * 64, 'size': 120,
                  'mode': 0o555, 'uid': 1000, 'gid': 1000, 'nlink': 1}
        faults = [{key: value for key, value in record.items() if key != 'sha256'},
                  {**record, 'extra': True}, {**record, 'path': 'relative'},
                  {**record, 'size': -1}, {**record, 'size': (128 << 20) + 1},
                  *[{**record, field: True} for field in ('size', 'mode', 'uid', 'gid', 'nlink')],
                  {**record, 'nlink': 2}]
        with patch.object(Path, 'resolve', autospec=True, side_effect=lambda path: path), \
             patch.object(artifacts.os, 'open') as opened:
            for value in faults:
                with self.subTest(record=value), self.assertRaises(AssertionError): READ(value)
                opened.assert_not_called()

    def test_descriptor_read_compares_held_coordinates_physical_identity_bytes_and_hash(self):
        import os
        from types import SimpleNamespace
        class MemoryStream(io.BytesIO):
            def fileno(self): return 17
        raw = b'authenticated literal artifact'
        record = {'path': '/memory/stock/cli', 'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw),
                  'mode': 0o555, 'uid': 1000, 'gid': 1000, 'nlink': 1}
        for fault in ('valid', 'mode', 'owner', 'gid', 'links', 'size', 'inode', 'mtime', 'digest', 'short', 'type'):
            before = dict(st_dev=1, st_ino=2, st_mode=stat.S_IFREG | 0o555, st_uid=1000, st_gid=1000,
                          st_nlink=1, st_size=len(raw), st_mtime_ns=10, st_ctime_ns=20)
            after = dict(before)
            if fault == 'mode': before['st_mode'] = stat.S_IFREG | 0o755
            if fault == 'owner': before['st_uid'] = 1001
            if fault == 'gid': before['st_gid'] = 1001
            if fault == 'links': before['st_nlink'] = 2
            if fault == 'size': before['st_size'] += 1
            if fault == 'inode': after['st_ino'] += 1
            if fault == 'mtime': after['st_mtime_ns'] += 1
            if fault == 'type': before['st_mode'] = stat.S_IFDIR | 0o555
            body = b'x' * len(raw) if fault == 'digest' else raw[:-1] if fault == 'short' else raw
            opened = Mock(return_value=17)
            platform = SimpleNamespace(O_RDONLY=os.O_RDONLY, O_NOFOLLOW=os.O_NOFOLLOW, O_NONBLOCK=os.O_NONBLOCK,
                open=opened, fdopen=lambda descriptor, mode: MemoryStream(body),
                fstat=Mock(side_effect=[SimpleNamespace(**before), SimpleNamespace(**after)]))
            with self.subTest(fault=fault), patch.object(artifacts, 'os', platform), \
                 patch.object(Path, 'resolve', autospec=True, side_effect=lambda path: path), \
                 patch.object(Path, 'lstat', return_value=SimpleNamespace(**after)):
                if fault == 'valid': self.assertEqual(READ(record), raw)
                else:
                    with self.assertRaises(AssertionError): READ(record)
                opened.assert_called_once_with(Path(record['path']), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
