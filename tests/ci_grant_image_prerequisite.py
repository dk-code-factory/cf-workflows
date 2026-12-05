"""One historical P1 content prerequisite; never application/runtime qualification.

The seven JSON files are verbatim producer evidence. The same fixed loader reads
private copies for portable tests and separately retained external evidence.
"""
import ast
import hashlib
import os
from pathlib import Path
import stat

from cf_workflows import admission
from tests.installed_feedback_evidence import owned_descriptor

EVIDENCE = {
    'phase-A-receipt.json':'1247c591ca0ee0148fcfde478ef8a36d0d8e6badbe356c594af9190e8d14a0c8',
    'phase-B-receipt.json':'a85c2272d6b5273771f7e8147c2a824fd7b08c0ffdac2bb07a5fe00d57b8ed50',
    'podman-info.json':'68fb5724eee3142c422ce6b04b1bede1df3ac54b3ce3955b84100f0dda5fb440',
    'image-inspect.json':'ea017e95228c6816d8a5f745868609b41270bce2a58cfaa2b2b083065bf371e1',
    'root-phase-A-acceptance.json':'c15de3c74df80670c94cd98e9bca6d354f83fdd6d0b3b91d23e4b8c26ec6d48f',
    'root-phase-B-acceptance.json':'0c173293b176ad6508b039873d70ff8a8226f0741ff815be0f2de1b12397450f',
    'producer-binding.json':'bbd5d2d01436f40b518e223a7fcebea2f31a115bbf40ef45e7b10e6cb26104d3',
}
SOURCE_FILES = {
    'tests/fixtures/ci_grant/fake_gh.py':'2fa3c3f1bfcc3a249e52c559e7b288e260951e61590471ac9eaea07cee492e32',
    'tests/fixtures/ci_grant/ci-success-v1.json':'d81563db1980cb4f2ba43594ddac4891405201134e077c0c51ac1603a0d3b106',
    'tests/fixtures/ci_grant/ci-failure-v1.json':'081d74ef00aae1993ffd2d3e8306da25ab089d7cae2f2ab1c18bd5e3fe81137d',
    'tests/fixtures/ci_grant/reply-held-v1.json':'7c9ac1fb8b237a29c645c3d6f805a3cb910cc9391925562d8dd198a4b515de25',
}
IMAGE_ID = 'bad5d4c4cbff3ef5d4f470d213b133e7f65ab4e40a987e2d02b94dde0821b1f9'
REFERENCE = 'localhost/cf-ci-grant-fixture@sha256:ac2ce4f88736593cfa38e5f544d4545e17a28efbc41038fa9c16f1b8617d8f11'
PRODUCER = {'commit':'e38de204dfc797b37c0ee7cbe94ab6877dfedd81',
    'fingerprint':'4daa17ad22db20ec55a4830a7034a5488933803311c1ad8c6c41d20f098b2210',
    'runtime_qualification':False, 'mechanical_ROOT_verification_pending':True}
SEED_CONTEXT_SHA256 = '4ef8d49df4e6154cf4d9d1361fa9db116d20a51147d12999868b39b7846163bf'
SEED_FUNCTION_SHA256 = '2163c5c9c4830d2e6e3da431620a481ad636acae3934ecf0496c654621dcafdb'
COMMITS = {'base':'7396bf9bb2fdb73753dd7464bee6b9b7d02bf5b0',
    'head':'a22d2a7aa9bf18290c4acb61f601eee6c950c355',
    'source_sha256':'c67cfc9f43ebe40627e35e50fe64fd9ab39e3450ec1edd2edc36d3e3b2cf7bff'}


def _require(value, message):
    if not value:
        raise ValueError(message)


def _read(path, base, *, private=False):
    with os.fdopen(owned_descriptor(path, base), 'rb') as handle:
        descriptor = handle.fileno()
        before = os.fstat(descriptor)
        _require(not private or stat.S_IMODE(before.st_mode) == 0o600, 'private evidence mode differs')
        _require(before.st_size <= 131072, 'prerequisite file byte bound')
        raw = handle.read(131073)
        after = os.fstat(descriptor)
        coordinate = lambda s: (s.st_dev, s.st_ino, s.st_uid, s.st_mode, s.st_nlink,
                                s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        current = Path(path).lstat()
        _require(coordinate(before) == coordinate(after) == coordinate(current) and
                 len(raw) == before.st_size, 'prerequisite file changed')
        return raw


def _checked_facts(documents, source_root):
    """Shared finite semantic checks; only content_prerequisite admits evidence."""
    try:
        _require(set(documents) == set(EVIDENCE), 'fixed prerequisite documents required')
        a, b = documents['phase-A-receipt.json'], documents['phase-B-receipt.json']
        ra, rb = documents['root-phase-A-acceptance.json'], documents['root-phase-B-acceptance.json']
        producer, info = documents['producer-binding.json'], documents['podman-info.json']
        image, = documents['image-inspect.json']
        _require(a['status'] == 'PASS_PHASE_A_CONFIG_ONLY_CONTENT_PROBE_PENDING' and
                 b['status'] == 'PASS_SEVEN_FILES_CONTENT_ONLY', 'content-only status differs')
        _require(a['source'] == b['source'] == producer['source'] == PRODUCER, 'producer source differs')
        _require(a['application_runtime_qualification'] is False and
                 b['application_runtime_qualification'] is False and
                 b['fixture_or_helpers_executed'] is False and b['content']['fixture_executed'] is False and
                 b['content']['content_only'] is True, 'content qualification differs')
        for receipt in (a, b):
            _require(receipt['primary_failure_type'] is None and receipt['cleanup_failure_type'] is None and
                     receipt['automatic_retries'] == 0, 'producer failed or retried')
        _require(a['cleanup_evidence']['parent_both_refs_content_config_unchanged'] is True and
                 a['cleanup_evidence']['new_or_unproven_build_containers'] == [] and
                 a['cleanup_evidence']['external_before'] == a['cleanup_evidence']['external_after'] and
                 b['cleanup']['fixed_name_absent'] is True and
                 b['cleanup']['original_parent_both_refs_config_layers_history_unchanged'] is True and
                 b['all_children_reaped_groups_empty'] is True and b['owned_CID'] is None and
                 b['images_deleted'] is False, 'producer cleanup differs')
        _require(ra['phase_A_accepted'] is True and ra['all_owned_children_reaped_groups_empty'] is True and
                 ra['parent_both_refs_config_history_layers_unchanged'] is True and
                 rb['status'] == 'ACCEPTED_SEVEN_FILES_CONTENT_ONLY' and rb['seven_literal_files_verified'] is True and
                 rb['all_owned_children_reaped_and_groups_empty'] is True and
                 rb['original_parent_both_refs_Config_history_layers_unchanged'] is True and
                 rb['application_runtime_qualified'] is False and rb['automatic_retries'] == 0 and
                 ra['receipt_sha256'] == EVIDENCE['phase-A-receipt.json'] and
                 rb['receipt_sha256'] == EVIDENCE['phase-B-receipt.json'], 'ROOT acceptance differs')
        _require(all(x['image_id'].removeprefix('sha256:') == IMAGE_ID and
                     x['RepoDigests'] == [REFERENCE] for x in (a,b,ra,rb)) and
                 image['Id'].removeprefix('sha256:') == IMAGE_ID and image['RepoDigests'] == [REFERENCE],
                 'content image identity differs')
        _require(admission.digest(image['Config']) == a['config_sha256'] ==
                 '641120b06f43e150547dea7c3f2b31c79ec10b07a26327b4c8a1dc75252a252c', 'image Config differs')
        _require(info['host']['security']['rootless'] is True and
                 {k:info['store'][k] for k in producer['expected_store']} == producer['expected_store'],
                 'producer store differs')
        source_root = Path(source_root)
        expected = {}
        for name, wanted in SOURCE_FILES.items():
            raw = _read(source_root / name, source_root)
            _require(hashlib.sha256(raw).hexdigest() == wanted, 'consumer source equivalence differs')
            context = producer['context_files'][Path(name).name]
            _require(context['sha256'] == wanted and context['bytes'] == len(raw), 'producer context differs')
            destinations = ['/fixture/bin/gh','/usr/local/bin/gh','/usr/bin/gh','/bin/gh'] if name.endswith('.py') else ['/fixture/ci-grant/' + Path(name).name]
            for destination in destinations:
                expected[destination] = {'bytes':len(raw), 'gid':0, 'mode':0o555 if name.endswith('.py') else 0o444,
                                         'sha256':wanted, 'uid':0}
        _require(b['content']['files'] == expected, 'seven literal content files differ')
        seed = _read(source_root / 'tests/fixtures/f03f_feedback_read/image-context.json', source_root)
        _require(hashlib.sha256(seed).hexdigest() == SEED_CONTEXT_SHA256 and
                 admission.load_json(seed)['commits'] == COMMITS, 'independent seed context differs')
        text = _read(source_root / 'tests/installed_feedback_fixture.py', source_root).decode()
        function, = [n for n in ast.parse(text).body if isinstance(n,ast.FunctionDef) and n.name == 'seed']
        _require(hashlib.sha256(ast.get_source_segment(text,function).encode()).hexdigest() == SEED_FUNCTION_SHA256,
                 'original seed implementation differs')
        return {'image_id':'sha256:' + IMAGE_ID, 'reference':REFERENCE, 'image':image, 'podman_info':info,
            'commits':dict(COMMITS), 'content_files':expected, 'producer_source':dict(PRODUCER),
            'qualification':'seven-files-content-only', 'application_runtime_qualified':False}
    except (KeyError, TypeError, IndexError, SyntaxError, UnicodeError) as error:
        raise ValueError('fixed prerequisite schema differs') from error


def content_prerequisite(evidence_directory, source_root):
    """Read only the seven literal private receipts, with exact historical hashes."""
    directory = Path(evidence_directory)
    _require(directory == directory.resolve() and not directory.is_symlink(), 'canonical evidence directory required')
    info = directory.stat()
    _require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700, 'private evidence directory required')
    documents, files, total = {}, {}, 0
    for name, expected in EVIDENCE.items():
        raw = _read(directory / name, directory, private=True); total += len(raw)
        _require(total <= 262144, 'prerequisite evidence byte bound')
        _require(hashlib.sha256(raw).hexdigest() == expected, 'prerequisite evidence hash differs')
        documents[name] = admission.load_json(raw)
        files[name] = {'sha256':expected, 'bytes':len(raw)}
    facts = _checked_facts(documents, source_root)
    facts['provenance'] = {'directory':str(directory), 'files':files, 'bytes':total,
        'qualification':'historical-seven-files-content-only', 'application_runtime_qualified':False}
    return facts
