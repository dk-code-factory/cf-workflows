"""Address image receipt and projection rules with literal content records."""
import copy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import public_entry_address_fixture as original
from tests import public_entry_address_image_prerequisite as prerequisite
from tests.public_entry_address_image_component import AddressImageCodexTerminal, AddressImageFixture, commands


IMAGE = 'sha256:a2b0af4c774be9035e481f4d047fd936d043466e5dabbc29fa6fe5537f94501a'
REFERENCE = 'localhost/cf-address-linked-fixture@sha256:aba06402e6018197ff21d8845c3548ffaa7371a810f6014c1f029f8c0059e659'
CONFIG_DIGEST = '641120b06f43e150547dea7c3f2b31c79ec10b07a26327b4c8a1dc75252a252c'
SOURCE = {'commit': '19791265f6fa024b87668089fe669f8c5683dbf9',
    'fingerprint': 'a0cc4b916a4541cb116b59f2c58eb569cc4a4c3734ebcb389fbd76c04d3496a7',
    'runtime_qualification': False, 'mechanical_ROOT_verification_pending': True}


def documents():
    executable = {'bytes': 9846, 'gid': 0, 'mode': 365,
        'sha256': 'b0182748f7b12177ef28ffe407b1c5f3c6a149943f61aac1ca3b4f02f58cd3f9', 'uid': 0}
    files = {name: copy.deepcopy(executable) for name in ('/bin/gh', '/fixture/bin/gh', '/usr/bin/gh', '/usr/local/bin/gh')}
    for name, size, digest in (
        ('/fixture/address/address-empty-v1.json', 3810, '09872d801ed4225a448cc7546adfaeec264018043a2bd3876281cb174d233d0e'),
        ('/fixture/ci-grant/ci-failure-v1.json', 3808, '081d74ef00aae1993ffd2d3e8306da25ab089d7cae2f2ab1c18bd5e3fe81137d'),
        ('/fixture/ci-grant/ci-success-v1.json', 3582, 'd81563db1980cb4f2ba43594ddac4891405201134e077c0c51ac1603a0d3b106'),
        ('/fixture/ci-grant/reply-held-v1.json', 1993, '7c9ac1fb8b237a29c645c3d6f805a3cb910cc9391925562d8dd198a4b515de25')):
        files[name] = {'bytes': size, 'gid': 0, 'mode': 292, 'sha256': digest, 'uid': 0}
    ids = [format(number, '064x') for number in range(19)]
    a = {'status': 'PASS_PHASE_A_CONFIG_ONLY_CONTENT_PROBE_PENDING', 'source': copy.deepcopy(SOURCE),
        'primary_failure_type': None, 'cleanup_failure_type': None, 'automatic_retries': 0,
        'application_runtime_qualification': False, 'config_sha256': CONFIG_DIGEST,
        'cleanup_evidence': {'external_before': {'ids': ids}, 'external_after': {'ids': list(ids)},
            'parent_both_refs_content_config_unchanged': True, 'new_or_unproven_build_containers': []},
        'phaseB_probe_performed': False, 'result_file_content_qualification': False,
        'parent_and_prior_images_deleted': False, 'new_containers_automatically_removed': False}
    b = {'status': 'PASS_EIGHT_FILES_CONTENT_ONLY', 'source': copy.deepcopy(SOURCE),
        'primary_failure_type': None, 'cleanup_failure_type': None, 'automatic_retries': 0,
        'application_runtime_qualification': False, 'owned_CID': None,
        'cleanup': {'fixed_name_absent': True, 'original_parent_both_refs_config_layers_history_unchanged': True},
        'all_children_reaped_groups_empty': True, 'images_deleted': False, 'fixture_or_helpers_executed': False,
        'content': {'files': files, 'PATH': '/fixture/bin:/usr/local/bin:/usr/bin:/bin',
                    'content_only': True, 'fixture_executed': False}}
    ra = {'status': 'ROOT_ACCEPTED_PHASE_A_CONFIG_ONLY_CONTENT_PENDING',
        'freeze_sha256': '6084b61bf4b03e541d89d3e89b08fe1d26a40e790a0a507233893635e3f9b737',
        'receipt_sha256': 'e46f25c4c32f41c63adbb7d60c0a67bdf4a2229fc2826028755b3189afccf28f',
        'config_sha256': CONFIG_DIGEST, 'verified_evidence_files': 56, 'verified_launch_files': 5,
        'commands_all_reaped_groups_empty': 10, 'parent_both_refs_preserved': True,
        'external_IDs_unchanged': 19, 'COPY_history_entries': 5, 'phaseB_proposal_may_be_bound': True,
        'phaseB_execution_authorized': False, 'runtime_authorized': False}
    rb = {'status': 'ROOT_ACCEPTED_PHASE_B_EIGHT_FILES_CONTENT_ONLY',
        'freeze_sha256': '523e30696520240eb4d7b8348346c7576d03027aa2e3ca06e08e4ff8d35ce087',
        'receipt_sha256': '62b4f2ac2cec28fd753a91e62b7ea367b9fa51fa4131e6ab20820a2443501952',
        'artifact_files_verified': 55, 'launch_files_verified': 5,
        'owned_command_children_reaped_groups_empty': 10, 'exact_content_paths': 8,
        'parent_both_refs_preserved': True, 'known_name_absent': True, 'actual_CID_absent_after_rm': True,
        'fixture_executed': False, 'application_runtime_qualified': False,
        'consumer_source_binding_may_now_be_prepared': True, 'consumer_implementation_runtime_authorized': False}
    for receipt in (a, b, ra, rb):
        receipt.update(image_id=IMAGE, RepoDigests=[REFERENCE])
    mappings = {key: [{'container_id': 0, 'host_id': 1000, 'size': 1},
                     {'container_id': 1, 'host_id': 100000, 'size': 65536}] for key in ('gidmap', 'uidmap')}
    store = {'graphDriverName': 'overlay', 'graphOptions': {},
        'graphRoot': '/home/dkropachev/.local/share/containers/storage', 'runRoot': '/run/user/1000/containers'}
    producer = {'source': copy.deepcopy(SOURCE), 'expected_id_mappings': mappings, 'expected_store': store,
        'actual_image_id': None, 'actual_RepoDigest': None,
        'context_files': {'Containerfile.proposed': {'bytes': 356,
            'sha256': '3e4e9b491af407e80f9be733c9bf151a34a4283ce284d343b1a767b52c0fe995'},
            'fake_gh.py': {'bytes': executable['bytes'], 'sha256': executable['sha256']},
            'address-empty-v1.json': {'bytes': 3810,
                'sha256': '09872d801ed4225a448cc7546adfaeec264018043a2bd3876281cb174d233d0e'}}}
    info = {'host': {'security': {'rootless': True}, 'serviceIsRemote': False, 'idMappings': copy.deepcopy(mappings)},
        'store': {**copy.deepcopy(store), 'configFile': '/extra/dkropachev/tmp/cf-pieces-20261204/f12-address-linked-image-197912-phaseA-execution/configuration/containers/storage.conf'}}
    image = {'Id': IMAGE, 'RepoDigests': [REFERENCE], 'Config': {'Cmd': ['python3'],
        'Env': ['LANG=C.UTF-8', 'GPG_KEY=7169605F62C751356D054A26A821E680E5FA6305', 'PYTHON_VERSION=3.13.18',
            'PYTHON_SHA256=abb0102e6d4ae027509bcb82327d9dd85515b44a3ba8ad538cfc5e9847029f68',
            'PATH=/fixture/bin:/usr/local/bin:/usr/bin:/bin'],
        'Labels': {'cf-workflows.fixture': 'f03c-one-native-leaf', 'io.buildah.version': '1.42.1'}}}
    return {'phase-A-receipt.json': a, 'phase-B-receipt.json': b, 'root-phase-A-acceptance.json': ra,
        'root-phase-B-acceptance.json': rb, 'producer-binding.json': producer,
        'podman-info.json': info, 'image-inspect.json': [image]}


class SourceReadReached(BaseException):
    """The successful semantic prefix reached the separately tested source boundary."""


class AddressImageRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('address image rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.root = Path('/unit/source')

    def test_valid_receipt_semantics_reach_the_exact_pinned_source_reader(self):
        value = documents(); before = copy.deepcopy(value)
        with patch.object(prerequisite, '_read', side_effect=SourceReadReached) as reader:
            with self.assertRaises(SourceReadReached): prerequisite._checked_facts(value, self.root)
        reader.assert_called_once_with(self.root / 'tests/fixtures/public_entry_address_image/fake_gh.py', self.root)
        self.assertEqual(value, before)

    def test_receipt_fields_refuse_before_any_source_read(self):
        injuries = [
            ('phase-B-receipt.json', lambda v: v.update(status='PASS_SEVEN_FILES_CONTENT_ONLY')),
            ('phase-B-receipt.json', lambda v: v['content']['files'].pop('/fixture/address/address-empty-v1.json')),
            ('phase-B-receipt.json', lambda v: v.update(image_id='sha256:' + '0' * 64)),
            ('phase-B-receipt.json', lambda v: v.update(owned_CID='1' * 64)),
            ('phase-B-receipt.json', lambda v: v.update(application_runtime_qualification=True)),
            ('phase-A-receipt.json', lambda v: v['source'].update(commit='0' * 40)),
            ('phase-A-receipt.json', lambda v: v.update(config_sha256='0' * 64)),
            ('phase-A-receipt.json', lambda v: v.update(automatic_retries=1)),
            ('phase-A-receipt.json', lambda v: v['cleanup_evidence']['external_after']['ids'].pop()),
            ('root-phase-A-acceptance.json', lambda v: v.update(receipt_sha256='0' * 64)),
            ('root-phase-B-acceptance.json', lambda v: v.update(application_runtime_qualified=True)),
            ('root-phase-B-acceptance.json', lambda v: v.update(actual_CID_absent_after_rm=False)),
            ('podman-info.json', lambda v: v['host'].update(serviceIsRemote=True)),
            ('producer-binding.json', lambda v: v['context_files'].update(extra={}))]
        for index, (name, mutate) in enumerate(injuries):
            value = documents(); mutate(value[name])
            with self.subTest(injury=index, document=name), patch.object(
                    prerequisite, '_read', side_effect=SourceReadReached) as reader:
                with self.assertRaises(ValueError): prerequisite._checked_facts(value, self.root)
                reader.assert_not_called()

    def test_public_request_projects_the_fixed_image_and_preserves_original_request(self):
        expected = {'execution': {'mode': 'container', 'runtime': 'podman', 'image': REFERENCE,
                                 'network': 'none', 'writable': False},
            'agents': {'native': {'provider': 'codex-app-server', 'sandbox': 'read-only', 'execution': {'mode': 'local'}}}}
        before = copy.deepcopy(original.public_request())
        request = AddressImageFixture.public_request()
        self.assertEqual(request['inputs']['deployment'], expected)
        self.assertEqual(request['inputs']['request'], original.REQUEST)
        self.assertEqual(original.public_request(), before)
        self.assertEqual(AddressImageFixture.deployment(), expected)

    def test_fixture_selection_keeps_the_exact_acceptance_vector_and_closed_schedule(self):
        holder = SimpleNamespace()
        directory, digest, accepted = AddressImageCodexTerminal._fixture_binding(holder, 'address-empty-v1')
        self.assertEqual(directory.name, 'public_entry_address_image')
        self.assertEqual(digest, '5b52be1b6e929b4ff6a656378cdce539fe1a84295ce34fd69d3bed0660527b7e')
        self.assertEqual(accepted, (True,) * 155 + (False,))
        with self.assertRaisesRegex(ValueError, 'fixed fixture case'):
            AddressImageCodexTerminal._fixture_binding(holder, 'foreign-case')
        schedule = AddressImageCodexTerminal.witness_schedule(holder)
        self.assertEqual(len(commands()), 156)
        self.assertEqual(sum('capture' in part for part in schedule), 19)
        self.assertEqual(schedule[0], {'capture': {'prefix': [0, 1], 'branches': [[2], [3], [4], [5]], 'suffix': [6]}})
        self.assertEqual(schedule[-1], {'serial': [155]})
