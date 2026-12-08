"""CI image receipt decisions use literal values and exact memory read ports."""
from copy import deepcopy
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import admission
from tests import ci_grant_image_prerequisite as prerequisite
from tests import installed_feedback_component as component
from tests.test_address_image_rules import documents as address_documents


IMAGE = 'sha256:bad5d4c4cbff3ef5d4f470d213b133e7f65ab4e40a987e2d02b94dde0821b1f9'
REFERENCE = 'localhost/cf-ci-grant-fixture@sha256:ac2ce4f88736593cfa38e5f544d4545e17a28efbc41038fa9c16f1b8617d8f11'
SOURCE = {'commit': 'e38de204dfc797b37c0ee7cbe94ab6877dfedd81',
    'fingerprint': '4daa17ad22db20ec55a4830a7034a5488933803311c1ad8c6c41d20f098b2210',
    'runtime_qualification': False, 'mechanical_ROOT_verification_pending': True}


def documents():
    # Reuse only the independent literal common image Config/receipt constructor.
    # No historical evidence or source files are loaded to construct these values.
    value = address_documents()
    a, b = value['phase-A-receipt.json'], value['phase-B-receipt.json']
    ra, rb = value['root-phase-A-acceptance.json'], value['root-phase-B-acceptance.json']
    for receipt in (a, b, value['producer-binding.json']):
        receipt['source'] = deepcopy(SOURCE)
    for receipt in (a, b, ra, rb):
        receipt.update(image_id=IMAGE, RepoDigests=[REFERENCE])
    value['image-inspect.json'][0].update(Id=IMAGE, RepoDigests=[REFERENCE])
    b['status'] = 'PASS_SEVEN_FILES_CONTENT_ONLY'
    b['content']['files'].pop('/fixture/address/address-empty-v1.json')
    for name in ('/bin/gh', '/fixture/bin/gh', '/usr/bin/gh', '/usr/local/bin/gh'):
        b['content']['files'][name].update(bytes=10067,
            sha256='2fa3c3f1bfcc3a249e52c559e7b288e260951e61590471ac9eaea07cee492e32')
    value['producer-binding.json']['context_files'] = {
        'fake_gh.py': {'bytes': 10067, 'sha256': '2fa3c3f1bfcc3a249e52c559e7b288e260951e61590471ac9eaea07cee492e32'},
        **{Path(name).name: {'bytes': row['bytes'], 'sha256': row['sha256']}
           for name, row in b['content']['files'].items() if name.endswith('.json')}}
    ra.update(phase_A_accepted=True, all_owned_children_reaped_groups_empty=True,
        parent_both_refs_config_history_layers_unchanged=True,
        receipt_sha256='1247c591ca0ee0148fcfde478ef8a36d0d8e6badbe356c594af9190e8d14a0c8')
    rb.update(status='ACCEPTED_SEVEN_FILES_CONTENT_ONLY', seven_literal_files_verified=True,
        all_owned_children_reaped_and_groups_empty=True,
        original_parent_both_refs_Config_history_layers_unchanged=True,
        application_runtime_qualified=False, automatic_retries=0,
        receipt_sha256='a85c2272d6b5273771f7e8147c2a824fd7b08c0ffdac2bb07a5fe00d57b8ed50')
    return value


class SourceReadReached(BaseException):
    """Pure receipt checks reached the separately tested exact source pin."""


class CIImagePrerequisiteRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('CI image prerequisite rule attempted I/O: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.root = Path('/unit/historical-source')

    def test_valid_content_receipt_semantics_reach_the_original_source_pin(self):
        value = documents(); before = deepcopy(value)
        with patch.object(prerequisite, '_read', side_effect=SourceReadReached) as reader:
            with self.assertRaises(SourceReadReached): prerequisite._checked_facts(value, self.root)
        reader.assert_called_once_with(self.root / 'tests/fixtures/ci_grant/fake_gh.py', self.root)
        self.assertEqual(value, before)

    def test_checked_original_fields_reject_schema_cleanup_config_and_qualification_drift(self):
        changes = (
            ('status', lambda x: x['phase-B-receipt.json'].__setitem__('status', 'PASS')),
            ('schema', lambda x: x['phase-B-receipt.json'].__delitem__('content')),
            ('cleanup', lambda x: x['phase-B-receipt.json']['cleanup'].__setitem__('fixed_name_absent', False)),
            ('child', lambda x: x['phase-B-receipt.json'].__setitem__('all_children_reaped_groups_empty', False)),
            ('runtime', lambda x: x['phase-B-receipt.json'].__setitem__('application_runtime_qualification', True)),
            ('producer', lambda x: x['phase-A-receipt.json']['source'].__setitem__('commit', '0' * 40)),
            ('config', lambda x: x['image-inspect.json'][0]['Config'].__setitem__('Cmd', ['foreign'])),
            ('store', lambda x: x['podman-info.json']['store'].__setitem__('graphRoot', '/foreign')),
            ('root', lambda x: x['root-phase-B-acceptance.json'].__setitem__('receipt_sha256', '0' * 64)))
        for name, change in changes:
            changed = documents(); change(changed)
            with self.subTest(name=name), patch.object(prerequisite, '_read', side_effect=SourceReadReached) as reader:
                with self.assertRaises(ValueError): prerequisite._checked_facts(changed, self.root)
                reader.assert_not_called()

    def legacy_receipt(self):
        context = {'commits': {'base': 'a' * 40, 'head': 'b' * 40, 'source_sha256': 'c' * 64}}
        return {'passed': True, 'context': context, 'leftover_containers': [], 'image_id': IMAGE,
            'image': {'RepoDigests': [REFERENCE]}, 'podman_info': {'unit_port': True}}, context

    def legacy_hook(self, value, context):
        receipt_path = Path('/unit/evidence/legacy.json')
        context_path = Path('/unit/fixture/image-context.json')
        fixture = SimpleNamespace(FIXTURE=context_path.parent, IMAGE_ID=IMAGE, IMAGE=REFERENCE)
        boundary = SimpleNamespace(case=self, receipt={}, public_fixture=lambda: fixture)
        raw = admission.canonical(value)
        reads = []
        def read(path):
            reads.append(path)
            if path == receipt_path: return raw
            if path == context_path: return admission.canonical(context)
            raise AssertionError('unexpected legacy image read: ' + str(path))
        with patch.dict(os.environ, {'CF_F03F_IMAGE_RECEIPT': str(receipt_path)}), \
                patch.object(Path, 'resolve', return_value=receipt_path), patch.object(Path, 'read_bytes', read):
            result = component.FeedbackBoundary.image_prerequisite(boundary)
        return result, boundary, reads

    def test_default_hook_returns_exact_legacy_objects_and_readback_digest(self):
        receipt, context = self.legacy_receipt()
        result, boundary, reads = self.legacy_hook(receipt, context)
        self.assertEqual(result, (receipt, context))
        self.assertEqual(boundary.image, REFERENCE)
        self.assertEqual(boundary.receipt, {'image_prerequisite': {'path': '/unit/evidence/legacy.json',
            'sha256': hashlib.sha256(admission.canonical(receipt)).hexdigest(),
            'image_id': IMAGE, 'image_reference': REFERENCE}})
        self.assertEqual(reads, [Path('/unit/evidence/legacy.json'), Path('/unit/fixture/image-context.json'),
                                 Path('/unit/evidence/legacy.json')])

    def test_default_hook_rejects_changed_legacy_fields(self):
        receipt, context = self.legacy_receipt()
        for key, bad in [('passed', False), ('context', {}), ('leftover_containers', ['foreign']),
                         ('image_id', 'foreign'), ('image', {'RepoDigests': []})]:
            with self.subTest(key=key), self.assertRaises(AssertionError):
                self.legacy_hook({**receipt, key: bad}, context)
