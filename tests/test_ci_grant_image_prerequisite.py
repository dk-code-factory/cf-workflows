"""Portable original P1 receipt contracts; scripted ports, no image/runtime probe."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import installed_feedback_component as component
from tests import installed_feedback_fixture as original

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'tests/fixtures/ci_grant_image_prerequisite'


PreparedFacts = type('PreparedFacts', (Exception,), {})


class ImagePrerequisite(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        self.evidence = self.base / 'evidence'; self.evidence.mkdir(mode=0o700)
        for source in DATA.iterdir():
            target = self.evidence / source.name
            target.write_bytes(source.read_bytes()); target.chmod(0o600)
        # An explicit historical data view, never a current runtime source root.
        self.historical_source = self.base / 'historical-source'
        self.historical_source.mkdir(mode=0o700)
        old_stub = ROOT / 'tests/fixtures/ci_grant_image_historical_source/fake_gh.py.txt'
        module = self.validator()
        names = [*module.SOURCE_FILES, 'tests/installed_feedback_fixture.py',
                 'tests/fixtures/f03f_feedback_read/image-context.json']
        self.assertEqual(len(names), 6)
        for name in names:
            raw = old_stub.read_bytes() if name == 'tests/fixtures/ci_grant/fake_gh.py' else (ROOT / name).read_bytes()
            if name in module.SOURCE_FILES:
                self.assertEqual(hashlib.sha256(raw).hexdigest(), module.SOURCE_FILES[name])
            target = self.historical_source / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw); target.chmod(0o600)

    def validator(self):
        from tests import ci_grant_image_prerequisite
        return ci_grant_image_prerequisite

    def boundary(self):
        """Minimal SCRIPTED preparation port; no engine or accepted runtime rows."""
        boundary = object.__new__(component.FeedbackBoundary)
        boundary.base = self.base
        boundary.receipt = {}
        fixture = SimpleNamespace(__file__=original.__file__, FIXTURE=original.FIXTURE,
            ENGINE_FINGERPRINT=original.ENGINE_FINGERPRINT,
            IMAGE_ID='sha256:bad5d4c4cbff3ef5d4f470d213b133e7f65ab4e40a987e2d02b94dde0821b1f9',
            IMAGE='localhost/cf-ci-grant-fixture@sha256:ac2ce4f88736593cfa38e5f544d4545e17a28efbc41038fa9c16f1b8617d8f11')
        boundary.public_fixture = lambda: fixture
        provider = self.base / 'provider.py'; provider.write_text('# unused unit port\n')
        boundary.provider_fixture = lambda: provider
        boundary.case = self
        boundary.command = lambda *args, **kwargs: {'commit':component.build_check.TOOLCHAIN_COMMIT,
            'version':'0.2.15', 'dirty':'false', 'source_fingerprint':fixture.ENGINE_FINGERPRINT}
        engine = self.base / 'engine'; engine.mkdir()
        (engine / 'bundle.json').write_text('{}')
        cli = engine / 'cli'; cli.write_bytes(b'unit-only CLI bytes, never executed')
        self.enterContext(patch.dict(os.environ, {'CF_F03F_BUNDLE':str(engine),
            'CF_PLAN_ENGINE':str(cli), 'CF_F03F_IMAGE_RECEIPT':str(self.evidence / 'phase-B-receipt.json')}))
        self.enterContext(patch('scripts.container_component_artifacts.stage_bundle', return_value=cli))
        self.enterContext(patch.object(component.runner, 'source_identity', return_value={'unit_port':True}))
        return boundary

    def test_actual_content_receipt_reaches_checked_hook_in_original_prepare(self):
        boundary = self.boundary()
        def finite_hook():
            boundary.checked = self.validator().content_prerequisite(self.evidence, self.historical_source)
            raise PreparedFacts
        boundary.image_prerequisite = finite_hook
        # OLD prepare ignores the hook and raises KeyError('passed') on the
        # genuine content-only receipt. NEW reaches the same consumer seam.
        with self.assertRaises(PreparedFacts):
            boundary.prepare()
        self.assertEqual(boundary.checked['qualification'], 'seven-files-content-only')
        self.assertIs(boundary.checked['application_runtime_qualified'], False)
        self.assertNotIn('passed', boundary.checked)
        self.assertEqual(boundary.checked['commits'], json.loads(
            (original.FIXTURE / 'image-context.json').read_bytes())['commits'])

    def test_exact_original_evidence_and_source_yield_only_content_facts(self):
        facts = self.validator().content_prerequisite(self.evidence, self.historical_source)
        image, = json.loads((DATA / 'image-inspect.json').read_bytes())
        info = json.loads((DATA / 'podman-info.json').read_bytes())
        self.assertEqual(facts['image'], image)
        self.assertEqual(facts['podman_info'], info)
        self.assertEqual(facts['producer_source']['commit'], 'e38de204dfc797b37c0ee7cbe94ab6877dfedd81')
        self.assertEqual(facts['provenance']['files']['phase-B-receipt.json']['sha256'],
            'a85c2272d6b5273771f7e8147c2a824fd7b08c0ffdac2bb07a5fe00d57b8ed50')
        self.assertEqual(len(facts['content_files']), 7)
        self.assertNotIn('passed', facts)
        self.assertNotIn('context', facts)
        module = self.validator()
        self.assertEqual((facts['image_id'], facts['reference']), ('sha256:' + module.IMAGE_ID, module.REFERENCE))
        self.assertEqual(facts['commits'], module.COMMITS)
        self.assertEqual(facts['qualification'], 'seven-files-content-only')
        self.assertIs(facts['application_runtime_qualified'], False)
        self.assertEqual(facts['provenance']['files'], {name: {'sha256': digest,
            'bytes': (self.evidence / name).stat().st_size} for name, digest in module.EVIDENCE.items()})
        # The unmodified validator must NOT relabel the current J1 fixture as P1.
        with self.assertRaisesRegex(ValueError, '^consumer source equivalence differs$'):
            self.validator().content_prerequisite(self.evidence, ROOT)

    def test_all_evidence_hashes_and_owned_file_shapes_are_required(self):
        module = self.validator()
        for name in module.EVIDENCE:
            with self.subTest(name=name):
                path = self.evidence / name; raw = path.read_bytes()
                path.write_bytes(raw + b' ')
                with self.assertRaisesRegex(ValueError, 'evidence hash'):
                    module.content_prerequisite(self.evidence, self.historical_source)
                path.write_bytes(raw)
        path = self.evidence / 'phase-B-receipt.json'; raw = path.read_bytes()
        for shape in ('symlink', 'hardlink', 'fifo', 'mode'):
            with self.subTest(shape=shape):
                path.unlink()
                if shape == 'symlink': path.symlink_to(DATA / path.name)
                elif shape == 'hardlink':
                    other = self.base / 'same-filesystem-original.json'; other.write_bytes(raw)
                    os.link(other, path)
                elif shape == 'fifo': os.mkfifo(path, 0o600)
                else: path.write_bytes(raw); path.chmod(0o644)
                with self.assertRaises((ValueError, OSError)):
                    module.content_prerequisite(self.evidence, self.historical_source)
                path.unlink(); path.write_bytes(raw); path.chmod(0o600)

    def test_checked_original_fields_reject_schema_cleanup_config_and_qualification_drift(self):
        module = self.validator()
        docs = {name: json.loads((DATA / name).read_bytes()) for name in module.EVIDENCE}
        # Exercise the SAME semantic guard called after authentic-hash loading;
        # no changed dictionary is installed as a trusted receipt or result.
        changes = (
            ('status', lambda x: x['phase-B-receipt.json'].__setitem__('status', 'PASS')),
            ('schema', lambda x: x['phase-B-receipt.json'].__delitem__('content')),
            ('cleanup', lambda x: x['phase-B-receipt.json']['cleanup'].__setitem__('fixed_name_absent', False)),
            ('child', lambda x: x['phase-B-receipt.json'].__setitem__('all_children_reaped_groups_empty', False)),
            ('runtime', lambda x: x['phase-B-receipt.json'].__setitem__('application_runtime_qualification', True)),
            ('producer', lambda x: x['phase-A-receipt.json']['source'].__setitem__('commit', '0' * 40)),
            ('config', lambda x: x['image-inspect.json'][0]['Config'].__setitem__('Cmd', ['foreign'])),
            ('store', lambda x: x['podman-info.json']['store'].__setitem__('graphRoot', '/foreign')),
            ('file', lambda x: x['phase-B-receipt.json']['content']['files']['/bin/gh'].__setitem__('mode', 0o777)),
            ('root', lambda x: x['root-phase-B-acceptance.json'].__setitem__('receipt_sha256', '0' * 64)),
        )
        for name, change in changes:
            with self.subTest(name=name):
                changed = deepcopy(docs); change(changed)
                with self.assertRaises(ValueError):
                    module._checked_facts(changed, self.historical_source)

    def test_source_equivalence_and_independent_seed_contract_are_required(self):
        module = self.validator()
        source = self.base / 'source'
        shutil.copytree(self.historical_source, source)
        module.content_prerequisite(self.evidence, source)
        for name in [*module.SOURCE_FILES, 'tests/fixtures/f03f_feedback_read/image-context.json',
                     'tests/installed_feedback_fixture.py']:
            with self.subTest(name=name):
                target = source / name; raw = target.read_bytes()
                target.write_bytes(raw.replace(b'baseline', b'foreign!') if name.endswith('_fixture.py') else raw + b'changed')
                with self.assertRaises(ValueError): module.content_prerequisite(self.evidence, source)
                target.write_bytes(raw)

    def test_default_hook_preserves_legacy_checks_and_original_receipt_objects(self):
        boundary = self.boundary()
        context = json.loads((original.FIXTURE / 'image-context.json').read_bytes())
        # Explicit legacy-schema UNIT input; never a projected producer receipt.
        receipt = {'passed':True, 'context':context, 'leftover_containers':[],
            'image_id':boundary.public_fixture().IMAGE_ID,
            'image':{'RepoDigests':[boundary.public_fixture().IMAGE]},
            'podman_info':{'unit_port':True}}
        path = self.evidence / 'legacy-unit.json'; path.write_bytes(original.canonical(receipt))
        with patch.dict(os.environ, {'CF_F03F_IMAGE_RECEIPT':str(path)}):
            actual, expected = component.FeedbackBoundary.image_prerequisite(boundary)
            self.assertEqual(actual, receipt); self.assertEqual(expected, context)
            self.assertEqual(boundary.image, boundary.public_fixture().IMAGE)
            self.assertEqual(boundary.receipt['image_prerequisite']['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
            for key, bad in [('passed',False), ('context',{}), ('leftover_containers',['foreign']),
                             ('image_id','foreign'), ('image',{'RepoDigests':[]})]:
                with self.subTest(key=key):
                    changed = {**receipt, key:bad}; path.write_bytes(original.canonical(changed))
                    with self.assertRaises(AssertionError):
                        component.FeedbackBoundary.image_prerequisite(boundary)

    def test_prepare_keeps_current_image_config_check_after_finite_hook(self):
        boundary = self.boundary()
        facts = self.validator().content_prerequisite(self.evidence, self.historical_source)
        # SCRIPTED host-runtime port, independently private coordinates; these
        # mutations are not supplied to the finite producer-evidence validator.
        runtime = self.base / 'runtime'; runtime.mkdir()
        facts['podman_info']['store']['runRoot'] = str(runtime / 'containers')
        boundary.environment = {'XDG_CONFIG_HOME':str(self.base / 'config')}
        boundary.tools = self.base / 'tools'; boundary.tools.mkdir()
        boundary.workspace = self.base / 'workspace'; boundary.workspace.mkdir()
        boundary.image = facts['reference']
        boundary.image_prerequisite = lambda: (facts, {'commits':facts['commits']})
        image = deepcopy(facts['image']); image['Config']['Cmd'] = ['changed-current-image']
        calls = []
        def scripted_runtime(*args):
            calls.append(args)
            return facts['podman_info'] if args[0] == 'info' else [image]
        boundary.runtime = scripted_runtime
        with patch.dict(os.environ, {'CF_F03F_RUNTIME_DIR':str(runtime)}), \
                patch.object(component.shutil, 'which', return_value='/usr/bin/true'):
            with self.assertRaises(AssertionError): boundary.prepare()
        self.assertEqual(calls, [('info', '--format=json'), ('image', 'inspect', facts['reference'])])
        self.assertFalse(getattr(boundary, 'runtime_ready', False))


if __name__ == '__main__':
    unittest.main()
