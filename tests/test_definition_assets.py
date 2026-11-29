"""The existing definition checks over filesystem and explicit immutable asset bytes.

Captured readers model the exact-name read_asset API, not an engine admission or
execution port. No dispatcher, provider, engine or target operation runs here.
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

    def test_captured_conversion_never_reloads_the_validated_bootstrap(self):
        def reader(name):
            value = self.read_asset(name)
            if name == BOOTSTRAP:
                self.assets[name] = b'changed after capture read'
            return value

        expected = hashlib.sha256(self.assets[validator_binding.DEFINITION]).hexdigest()
        self.assertEqual(validator_binding.check_definition(read_asset=reader), expected)
        self.assertEqual(self.calls, Counter({BOOTSTRAP: 1, validator_binding.DEFINITION: 1}))

    def test_bootstrap_pin_failure_precedes_conversion_and_installed_read(self):
        self.assets[BOOTSTRAP] += b'# modified\n'
        with mock.patch.object(validator_binding, 'converted_definition') as convert:
            with self.assertRaisesRegex(admission.AdmissionError, 'differs from its pin'):
                validator_binding.check_definition(read_asset=self.read_asset)
        convert.assert_not_called()
        self.assertEqual(self.calls, Counter({BOOTSTRAP: 1}))

    def test_captured_reader_failure_never_uses_existing_filesystem_assets(self):
        for failed_name in self.assets:
            with self.subTest(asset=failed_name):
                self.calls.clear()

                def missing(name):
                    self.calls[name] += 1
                    if name == failed_name:
                        raise ValueError('asset is not a declared dispatcher file')
                    return self.assets[name]

                with mock.patch.object(admission, 'read_file', side_effect=AssertionError('disk fallback')):
                    if failed_name == BOOTSTRAP:
                        with self.assertRaisesRegex(admission.AdmissionError, 'cannot read declared asset'):
                            validator_binding.check_definition(read_asset=missing)
                    elif failed_name == validator_binding.DEFINITION:
                        with self.assertRaisesRegex(validator_binding.BindingError, 'pinned bootstrap'):
                            validator_binding.check_definition(read_asset=missing)
                    else:
                        with self.assertRaises(configuration_binding.BindingError):
                            configuration_binding.check_definition(self.task, read_asset=missing)
                self.assertEqual(self.calls[failed_name], 1)

    def test_captured_assets_must_be_bounded_immutable_bytes(self):
        for value in ('text', bytearray(self.assets[BOOTSTRAP]), memoryview(self.assets[BOOTSTRAP]), None, 42):
            with self.subTest(type=type(value).__name__):
                with self.assertRaisesRegex(admission.AdmissionError, 'declared asset must contain immutable bytes'):
                    admission.definition_bytes(None, BOOTSTRAP, 'bootstrap', read_asset=lambda name: value)
        # These bytes pass the pin: rejecting this mutable representation must
        # depend on the type guard rather than an unrelated digest mismatch.
        with self.assertRaisesRegex(admission.AdmissionError, 'declared asset must contain immutable bytes'):
            admission.bootstrap(read_asset=lambda name: bytearray(self.assets[BOOTSTRAP]))
        # Exercise the byte reader itself so bootstrap's digest cannot mask a
        # missing size guard. The inclusive limit remains accepted unchanged.
        boundary = b'x' * admission.MAX_FILE
        self.assertIs(admission.definition_bytes(None, BOOTSTRAP, 'bootstrap',
                                                read_asset=lambda name: boundary), boundary)
        with self.assertRaisesRegex(admission.AdmissionError, 'resource exceeds byte bound'):
            admission.definition_bytes(None, BOOTSTRAP, 'bootstrap', read_asset=lambda name: boundary + b'x')
        with self.assertRaisesRegex(admission.AdmissionError, 'must be callable'):
            admission.bootstrap(read_asset={})

    def test_bootstrap_still_checks_utf8_toml_and_definition_shape(self):
        for content in (b'\xff', b'not toml at all', b'name = "incomplete"\n',
                        b'name="x"\ndescription="x"\ndeveloper_instructions="x"\nunknown="x"\n'):
            with self.subTest(content=content):
                # Exercise shape validation after the digest boundary explicitly.
                with mock.patch.object(admission, 'BOOTSTRAP_SHA256', hashlib.sha256(content).hexdigest()):
                    with self.assertRaises(admission.AdmissionError):
                        admission.bootstrap(read_asset=lambda name: content)

    def test_validator_and_policy_bytes_keep_the_exact_logical_definitions(self):
        for name, message in ((validator_binding.DEFINITION, 'pinned bootstrap'),
                              (configuration_binding.ADMITTED_DEFINITION, 'admitted definition'),
                              (configuration_binding.DEFINITION, 'leaf plus policy')):
            with self.subTest(asset=name):
                original = self.assets[name]
                for changed in (original + b'# changed\n', b'\xff', b''):
                    self.assets[name] = changed
                    if name == validator_binding.DEFINITION:
                        with self.assertRaisesRegex(validator_binding.BindingError, message):
                            validator_binding.check_definition(read_asset=self.read_asset)
                    else:
                        with self.assertRaisesRegex(configuration_binding.BindingError, message):
                            configuration_binding.check_definition(self.task, read_asset=self.read_asset)
                self.assets[name] = original
        with self.assertRaisesRegex(configuration_binding.BindingError, 'leaf role only'):
            configuration_binding.check_definition({**self.task, 'role': 'reviewer'}, read_asset=self.read_asset)

    def test_canonical_asset_names_reject_before_calling_the_reader(self):
        reader = mock.Mock(return_value=b'unused')
        for name in ('../bootstrap.toml', '/absolute.toml', 'a//b', './a', 'a/../b'):
            with self.subTest(name=name):
                with self.assertRaisesRegex(admission.AdmissionError, 'normalized relative path'):
                    admission.definition_bytes(None, name, 'definition', read_asset=reader)
        reader.assert_not_called()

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


if __name__ == '__main__':
    unittest.main()
