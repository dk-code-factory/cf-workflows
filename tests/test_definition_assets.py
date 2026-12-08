"""The existing definition checks over filesystem and explicit immutable asset bytes.

Captured readers model the exact-name read_asset API. Active transport checks use
a fake engine port with scripted results; no dispatcher, provider, real engine or
target operation runs here.
"""
from collections import Counter
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cf_workflows import admission, configuration_binding, validator_binding  # noqa: E402

BOOTSTRAP = 'bootstrap/configuration-validator.toml'


class DefinitionAssets(unittest.TestCase):
    def setUp(self):
        self.assets = {
            BOOTSTRAP: admission.BOOTSTRAP_DEFINITION.read_bytes(),
            validator_binding.DEFINITION: (validator_binding.INSTALL / validator_binding.DEFINITION).read_bytes(),
            configuration_binding.ADMITTED_DEFINITION:
                (configuration_binding.INSTALL / configuration_binding.ADMITTED_DEFINITION).read_bytes(),
            configuration_binding.DEFINITION:
                (configuration_binding.INSTALL / configuration_binding.DEFINITION).read_bytes(),
        }
        self.calls = Counter()
        self.task = {'role': 'leaf', 'definition_sha256': hashlib.sha256(
            self.assets[configuration_binding.ADMITTED_DEFINITION]).hexdigest()}

    def read_asset(self, name):
        self.calls[name] += 1
        return self.assets[name]

    def test_filesystem_and_captured_bytes_produce_identical_verification(self):
        expected = admission.bootstrap()
        digest = validator_binding.check_definition()
        configuration_binding.check_definition(self.task)
        with mock.patch.object(admission, 'read_file', side_effect=AssertionError('unexpected filesystem read')):
            self.assertEqual(admission.bootstrap(read_asset=self.read_asset), expected)
            self.assertEqual(validator_binding.check_definition('/absent/install', read_asset=self.read_asset), digest)
            configuration_binding.check_definition(self.task, '/absent/install', read_asset=self.read_asset)
        self.assertEqual(self.calls, Counter({BOOTSTRAP: 2, validator_binding.DEFINITION: 1,
                                            configuration_binding.ADMITTED_DEFINITION: 1,
                                            configuration_binding.DEFINITION: 1}))

    def test_filesystem_conversion_uses_the_single_validated_source_snapshot(self):
        original_read = admission.read_file
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'configuration-validator.toml'
            source.write_bytes(self.assets[BOOTSTRAP])
            reads = []

            def read_then_replace(root, name, path, limit=admission.MAX_FILE):
                data = original_read(root, name, path, limit)
                if path == 'bootstrap':
                    reads.append(data)
                    source.write_bytes(b'name = "replacement after verified read"\n')
                return data

            with mock.patch.object(admission, 'BOOTSTRAP_DEFINITION', source), \
                    mock.patch.object(admission, 'read_file', side_effect=read_then_replace):
                digest = validator_binding.check_definition()
            self.assertEqual(reads, [self.assets[BOOTSTRAP]])
            self.assertEqual(digest, hashlib.sha256(self.assets[validator_binding.DEFINITION]).hexdigest())
            self.assertNotEqual(source.read_bytes(), self.assets[BOOTSTRAP])


    def test_filesystem_reader_rejects_symlink_components_and_nonregular_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'real').mkdir()
            (root / 'real' / 'definition.yaml').write_bytes(b'fixture')
            (root / 'alias').symlink_to(root / 'real', target_is_directory=True)
            (root / 'file.yaml').symlink_to(root / 'real' / 'definition.yaml')
            for name in ('alias/definition.yaml', 'file.yaml', 'real', 'missing.yaml'):
                with self.subTest(name=name):
                    with self.assertRaises(admission.AdmissionError):
                        admission.definition_bytes(root, name, 'definition')

    def transport_case(self, kind):
        """One scripted transport call with no proposal files to read from disk."""
        provider = admission.CLAUDE_PROVIDER
        task = {'provider': provider, 'agent': 'configured-agent', 'claim': 'original-claim',
                'readable': {}}
        if kind == 'configuration':
            task.update(self.task, skill='cf-workflows:dk-config', mode='explain')
            workflow = configuration_binding.SESSION_WORKFLOWS['explain']
            assets = (configuration_binding.ADMITTED_DEFINITION, configuration_binding.DEFINITION)
            outputs = {'explain': {'agent': 'original-agent', 'provider': provider,
                                   'structured': {'summary': 'Current configuration.'}}}
            transport_type = configuration_binding.EngineTransport
            method = 'native_session'
        else:
            workflow = validator_binding.VALIDATION
            assets = (BOOTSTRAP, validator_binding.DEFINITION)
            outputs = {'agent': 'original-agent', 'provider': provider,
                       'verdict': {'verdict': 'accepted', 'summary': 'Compatible.',
                                   'conflicts': [], 'uncertainties': [], 'resolved': []}}
            transport_type = (validator_binding.EngineTransport if kind == 'validator'
                              else configuration_binding.EngineTransport)
            method = 'validator_session'
        engine = mock.Mock(spec=['run'])
        engine.run.return_value = {'run_id': 'original-run', 'status': 'succeeded', 'outputs': outputs}
        return transport_type, method, task, engine, workflow, assets


    def test_active_transports_keep_the_positional_filesystem_install_default(self):
        for kind in ('validator', 'configuration', 'inherited validator'):
            with self.subTest(transport=kind):
                transport_type, method, task, engine, workflow, _ = self.transport_case(kind)
                transport = transport_type(engine, {}, validator_binding.INSTALL)
                result = getattr(transport, method)(task)
                engine.run.assert_called_once()
                self.assertEqual(engine.run.call_args.args[0], workflow)
                self.assertEqual(result['observation']['session_id'], 'original-agent')


if __name__ == '__main__':
    unittest.main()
