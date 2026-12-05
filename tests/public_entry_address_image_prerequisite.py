"""One fixed eight-file address image; content evidence is never runtime proof."""
import ast
import hashlib
import os
from pathlib import Path
import stat

from cf_workflows import admission
from tests.ci_grant_image_prerequisite import _read, _require

EVIDENCE = {'phase-A-receipt.json': 'e46f25c4c32f41c63adbb7d60c0a67bdf4a2229fc2826028755b3189afccf28f', 'phase-B-receipt.json': '62b4f2ac2cec28fd753a91e62b7ea367b9fa51fa4131e6ab20820a2443501952', 'podman-info.json': 'f1a0e6f213f039228b7c80b03bd1bf4bd0d45981afc187a94d142d6cf97f97aa', 'image-inspect.json': '8dd910fa74ca9ee2b2d827bb9ac13f5c673950a16b97a84bc2b6007d00c547f6', 'root-phase-A-acceptance.json': 'adc27b84f05c7f89e68374e4688267eb1f6751e6280a2fb2102db6fab4f98008', 'root-phase-B-acceptance.json': '872b300fb994d280455f0100c7c69db9aa7d70bec455311dbc0092eaeb60d4a6', 'producer-binding.json': 'fd5e0e4048e2aeb6cde00de8ee641c16bdd9f495ac603cc5cd9689d974d04047'}
IMAGE_ID = 'sha256:a2b0af4c774be9035e481f4d047fd936d043466e5dabbc29fa6fe5537f94501a'
REFERENCE = 'localhost/cf-address-linked-fixture@sha256:aba06402e6018197ff21d8845c3548ffaa7371a810f6014c1f029f8c0059e659'
CONFIG_SHA256 = '641120b06f43e150547dea7c3f2b31c79ec10b07a26327b4c8a1dc75252a252c'
PRODUCER = {'commit': '19791265f6fa024b87668089fe669f8c5683dbf9', 'fingerprint': 'a0cc4b916a4541cb116b59f2c58eb569cc4a4c3734ebcb389fbd76c04d3496a7', 'runtime_qualification': False, 'mechanical_ROOT_verification_pending': True}
PATHS = {'/bin/gh': {'bytes': 9846, 'gid': 0, 'mode': 365, 'sha256': 'b0182748f7b12177ef28ffe407b1c5f3c6a149943f61aac1ca3b4f02f58cd3f9', 'uid': 0}, '/fixture/address/address-empty-v1.json': {'bytes': 3810, 'gid': 0, 'mode': 292, 'sha256': '09872d801ed4225a448cc7546adfaeec264018043a2bd3876281cb174d233d0e', 'uid': 0}, '/fixture/bin/gh': {'bytes': 9846, 'gid': 0, 'mode': 365, 'sha256': 'b0182748f7b12177ef28ffe407b1c5f3c6a149943f61aac1ca3b4f02f58cd3f9', 'uid': 0}, '/fixture/ci-grant/ci-failure-v1.json': {'bytes': 3808, 'gid': 0, 'mode': 292, 'sha256': '081d74ef00aae1993ffd2d3e8306da25ab089d7cae2f2ab1c18bd5e3fe81137d', 'uid': 0}, '/fixture/ci-grant/ci-success-v1.json': {'bytes': 3582, 'gid': 0, 'mode': 292, 'sha256': 'd81563db1980cb4f2ba43594ddac4891405201134e077c0c51ac1603a0d3b106', 'uid': 0}, '/fixture/ci-grant/reply-held-v1.json': {'bytes': 1993, 'gid': 0, 'mode': 292, 'sha256': '7c9ac1fb8b237a29c645c3d6f805a3cb910cc9391925562d8dd198a4b515de25', 'uid': 0}, '/usr/bin/gh': {'bytes': 9846, 'gid': 0, 'mode': 365, 'sha256': 'b0182748f7b12177ef28ffe407b1c5f3c6a149943f61aac1ca3b4f02f58cd3f9', 'uid': 0}, '/usr/local/bin/gh': {'bytes': 9846, 'gid': 0, 'mode': 365, 'sha256': 'b0182748f7b12177ef28ffe407b1c5f3c6a149943f61aac1ca3b4f02f58cd3f9', 'uid': 0}}
NEW_SOURCE = {'tests/fixtures/public_entry_address_image/fake_gh.py': '/fixture/bin/gh',
              'tests/fixtures/public_entry_address_image/address-empty-v1.json': '/fixture/address/address-empty-v1.json'}
INHERITED = ('ci-success-v1.json', 'ci-failure-v1.json', 'reply-held-v1.json')
SEED_CONTEXT_SHA256 = '4ef8d49df4e6154cf4d9d1361fa9db116d20a51147d12999868b39b7846163bf'
SEED_FUNCTION_SHA256 = '2163c5c9c4830d2e6e3da431620a481ad636acae3934ecf0496c654621dcafdb'
COMMITS = {'base':'7396bf9bb2fdb73753dd7464bee6b9b7d02bf5b0',
    'head':'a22d2a7aa9bf18290c4acb61f601eee6c950c355',
    'source_sha256':'c67cfc9f43ebe40627e35e50fe64fd9ab39e3450ec1edd2edc36d3e3b2cf7bff'}



def _checked_facts(documents, source_root):
    """Closed semantic checks shared by actual private reads and finite injuries."""
    try:
        _require(set(documents) == set(EVIDENCE), 'seven exact evidence documents required')
        a, b = documents['phase-A-receipt.json'], documents['phase-B-receipt.json']
        ra, rb = documents['root-phase-A-acceptance.json'], documents['root-phase-B-acceptance.json']
        producer, info = documents['producer-binding.json'], documents['podman-info.json']
        image, = documents['image-inspect.json']
        _require(a['status'] == 'PASS_PHASE_A_CONFIG_ONLY_CONTENT_PROBE_PENDING' and
                 b['status'] == 'PASS_EIGHT_FILES_CONTENT_ONLY', 'eight-file content status differs')
        _require(a['source'] == b['source'] == producer['source'] == PRODUCER, 'producer source differs')
        for receipt in (a, b):
            _require(receipt['primary_failure_type'] is None and receipt['cleanup_failure_type'] is None and
                     receipt['automatic_retries'] == 0 and receipt['application_runtime_qualification'] is False,
                     'producer outcome differs')
        before, after = a['cleanup_evidence']['external_before']['ids'], a['cleanup_evidence']['external_after']['ids']
        _require(before == after and len(before) == len(set(before)) == 19 and
                 a['cleanup_evidence']['parent_both_refs_content_config_unchanged'] is True and
                 a['cleanup_evidence']['new_or_unproven_build_containers'] == [] and
                 a['phaseB_probe_performed'] is False and a['result_file_content_qualification'] is False and
                 a['parent_and_prior_images_deleted'] is False and a['new_containers_automatically_removed'] is False,
                 'phase-A cleanup/content scope differs')
        _require(b['owned_CID'] is None and b['cleanup'] == {'fixed_name_absent': True,
                 'original_parent_both_refs_config_layers_history_unchanged': True} and
                 b['all_children_reaped_groups_empty'] is True and b['images_deleted'] is False and
                 b['fixture_or_helpers_executed'] is False and b['content'] == {'files': PATHS,
                 'PATH': '/fixture/bin:/usr/local/bin:/usr/bin:/bin', 'content_only': True, 'fixture_executed': False},
                 'eight literal content or cleanup differs')
        _require(ra['status'] == 'ROOT_ACCEPTED_PHASE_A_CONFIG_ONLY_CONTENT_PENDING' and
                 ra['freeze_sha256'] == '6084b61bf4b03e541d89d3e89b08fe1d26a40e790a0a507233893635e3f9b737' and
                 ra['receipt_sha256'] == EVIDENCE['phase-A-receipt.json'] and
                 ra['verified_evidence_files'] == 56 and ra['verified_launch_files'] == 5 and
                 ra['commands_all_reaped_groups_empty'] == 10 and ra['parent_both_refs_preserved'] is True and
                 ra['external_IDs_unchanged'] == 19 and ra['COPY_history_entries'] == 5 and
                 ra['phaseB_proposal_may_be_bound'] is True and ra['phaseB_execution_authorized'] is False and
                 ra['runtime_authorized'] is False, 'actual ROOT phase-A acceptance differs')
        _require(rb['status'] == 'ROOT_ACCEPTED_PHASE_B_EIGHT_FILES_CONTENT_ONLY' and
                 rb['freeze_sha256'] == '523e30696520240eb4d7b8348346c7576d03027aa2e3ca06e08e4ff8d35ce087' and
                 rb['receipt_sha256'] == EVIDENCE['phase-B-receipt.json'] and rb['artifact_files_verified'] == 55 and
                 rb['launch_files_verified'] == 5 and rb['owned_command_children_reaped_groups_empty'] == 10 and
                 rb['exact_content_paths'] == 8 and rb['parent_both_refs_preserved'] is True and
                 rb['known_name_absent'] is True and rb['actual_CID_absent_after_rm'] is True and
                 rb['fixture_executed'] is False and rb['application_runtime_qualified'] is False and
                 rb['consumer_source_binding_may_now_be_prepared'] is True and
                 rb['consumer_implementation_runtime_authorized'] is False, 'actual ROOT phase-B acceptance differs')
        _require(all(v['image_id'] == IMAGE_ID and v['RepoDigests'] == [REFERENCE] for v in (a, b, ra, rb)) and
                 image['Id'].removeprefix('sha256:') == IMAGE_ID.removeprefix('sha256:') and
                 image['RepoDigests'] == [REFERENCE], 'fixed address image identity differs')
        _require(admission.digest(image['Config']) == a['config_sha256'] == ra['config_sha256'] == CONFIG_SHA256,
                 'image Config differs')
        _require(info['host']['security']['rootless'] is True and info['host']['serviceIsRemote'] is False and
                 info['host']['idMappings'] == producer['expected_id_mappings'] and
                 {k: info['store'][k] for k in producer['expected_store']} == producer['expected_store'] and
                 info['store']['configFile'] == '/extra/dkropachev/tmp/cf-pieces-20261204/f12-address-linked-image-197912-phaseA-execution/configuration/containers/storage.conf',
                 'producer store differs')
        _require(set(producer['context_files']) == {'Containerfile.proposed', 'fake_gh.py', 'address-empty-v1.json'} and
                 producer['actual_image_id'] is None and producer['actual_RepoDigest'] is None,
                 'original producer context differs')
        source_root = Path(source_root)
        for name, destination in NEW_SOURCE.items():
            raw = _read(source_root / name, source_root); expected = PATHS[destination]
            _require(hashlib.sha256(raw).hexdigest() == expected['sha256'] and len(raw) == expected['bytes'],
                     'address consumer source differs')
            context = producer['context_files'][Path(name).name]
            _require(context['sha256'] == expected['sha256'] and context['bytes'] == len(raw), 'COPY context differs')
        for name in INHERITED:
            raw = _read(source_root / 'tests/fixtures/ci_grant' / name, source_root)
            expected = PATHS['/fixture/ci-grant/' + name]
            _require(hashlib.sha256(raw).hexdigest() == expected['sha256'] and len(raw) == expected['bytes'],
                     'inherited consumer source differs')
        seed = _read(source_root / 'tests/fixtures/f03f_feedback_read/image-context.json', source_root)
        _require(hashlib.sha256(seed).hexdigest() == SEED_CONTEXT_SHA256 and admission.load_json(seed)['commits'] == COMMITS,
                 'independent seed context differs')
        text = _read(source_root / 'tests/installed_feedback_fixture.py', source_root).decode()
        function, = [n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == 'seed']
        _require(hashlib.sha256(ast.get_source_segment(text, function).encode()).hexdigest() == SEED_FUNCTION_SHA256,
                 'original seed implementation differs')
        return {'image_id': IMAGE_ID, 'reference': REFERENCE, 'image': image, 'podman_info': info,
            'commits': dict(COMMITS), 'content_files': PATHS, 'producer_source': dict(PRODUCER),
            'qualification': 'eight-files-content-only', 'application_runtime_qualified': False}
    except (KeyError, TypeError, IndexError, SyntaxError, UnicodeError) as error:
        raise ValueError('fixed address prerequisite schema differs') from error


def content_prerequisite(evidence_directory, source_root):
    directory = Path(evidence_directory)
    _require(directory == directory.resolve() and not directory.is_symlink(), 'canonical evidence directory required')
    info = directory.stat()
    _require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700, 'private evidence directory required')
    _require({p.name for p in directory.iterdir()} == set(EVIDENCE), 'seven exact evidence files required')
    documents, files, total = {}, {}, 0
    for name, expected in EVIDENCE.items():
        raw = _read(directory / name, directory, private=True); total += len(raw)
        _require(total <= 262144, 'prerequisite evidence byte bound')
        _require(hashlib.sha256(raw).hexdigest() == expected, 'prerequisite evidence hash differs')
        documents[name] = admission.load_json(raw); files[name] = {'sha256': expected, 'bytes': len(raw)}
    facts = _checked_facts(documents, source_root)
    facts['provenance'] = {'directory': str(directory), 'files': files, 'bytes': total,
        'qualification': 'historical-eight-files-content-only', 'application_runtime_qualified': False}
    return facts
