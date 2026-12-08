"""Selected state record and byte-reference rules over literal read results."""
import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, installed_selected_state as state

ROOT = Path('/unit/retained')
CONTENT = b'original complete preparation'
SHA = hashlib.sha256(CONTENT).hexdigest()


def reference():
    return {'relative': 'selected-preparation-blobs/' + SHA, 'sha256': SHA, 'size': len(CONTENT), 'mode': 0o600}


class IsolatedRules(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('selected state rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class RecordRules(IsolatedRules):
    def test_json_reader_decodes_captured_bytes_and_refuses_duplicate_nonfinite_or_oversized_values(self):
        with patch.object(state, '_content', return_value=b'{"capture":"original"}') as reader:
            self.assertEqual(state.read(ROOT, 'record.json'), {'capture': 'original'})
            reader.assert_called_once_with(ROOT, 'record.json', 0o600, 1 << 20)
        for raw in (b'{"key":1,"key":2}', b'{"value":NaN}', b' ' * (1 << 20) + b'{}'):
            with self.subTest(raw_prefix=raw[:32]), patch.object(state, '_content', return_value=raw), \
                    self.assertRaises(admission.AdmissionError):
                state.read(ROOT, 'record.json')

    def test_record_publication_counts_full_utf8_bytes_before_acquiring_a_directory(self):
        for value in ({'bytes': 'x' * (1 << 20)}, {'bytes': 'é' * (1 << 19)}):
            with self.subTest(multibyte=value['bytes'].startswith('é')), \
                    self.assertRaisesRegex(admission.AdmissionError, 'retained record exceeds bound'):
                state.publish(ROOT, 'selected-proposals/' + 'a' * 64 + '.json', value)


class ReferenceRules(IsolatedRules):
    def test_reference_path_mode_digest_size_and_manifest_membership_use_actual_owned_byte_validator(self):
        target = {'manifest': {'key': 'a' * 64, 'source_files': {
            'workflows/source.yml': {'mode': 0o644, 'sha256': SHA}}, 'assets': {
            'skill-inputs/SKILL.md': {'mode': 0o600, 'sha256': SHA}}}}
        with patch.object(Path, 'is_symlink', return_value=False), patch.object(Path, 'is_dir', return_value=True), \
                patch.object(state.os.path, 'lexists', return_value=True), \
                patch.object(state, '_content', return_value=CONTENT) as reader:
            self.assertEqual(state.owned_bytes(ROOT, reference(), target), CONTENT)
            for rel, mode in (('workflows/source.yml', 0o644), ('skill-inputs/SKILL.md', 0o600)):
                ref = {**reference(), 'relative': 'selected-targets/' + 'a' * 64 + '/' + rel, 'mode': mode}
                self.assertEqual(state.owned_bytes(ROOT, ref, target), CONTENT)
            valid_calls = reader.call_count
            mutations = [lambda r: r.update(relative='../escape'), lambda r: r.update(relative='foreign/' + SHA),
                lambda r: r.update(mode=0o644), lambda r: r.update(size=True),
                lambda r: r.update(size=admission.MAX_FILE + 1), lambda r: r.update(sha256='invalid'),
                lambda r: r.update(relative='selected-targets/' + 'a' * 64 + '/foreign-file'),
                lambda r: r.update(relative='selected-targets/' + 'a' * 64 + '/workflows/source.yml', mode=0o600)]
            for mutate in mutations:
                ref = reference()
                mutate(ref)
                with self.subTest(ref=ref), self.assertRaises(admission.AdmissionError):
                    state.owned_bytes(ROOT, ref, target)
            self.assertEqual(reader.call_count, valid_calls)
            reader.return_value = b'changed complete preparation!'
            with self.assertRaisesRegex(admission.AdmissionError, 'restore original capture'):
                state.owned_bytes(ROOT, reference(), target)
            reader.return_value = CONTENT
            ref = reference()
            ref['size'] += 1
            with self.assertRaisesRegex(admission.AdmissionError, 'restore original capture'):
                state.owned_bytes(ROOT, ref, target)

    def test_content_path_escape_refuses_before_any_original_leaf_can_be_opened(self):
        with patch.object(Path, 'is_symlink', return_value=False), patch.object(Path, 'is_dir', return_value=True), \
                patch.object(state.os.path, 'lexists', return_value=True):
            for relative in ('../record.json', '/absolute/record.json', 'records//file.json', 'records/./file.json'):
                with self.subTest(relative=relative), self.assertRaises(admission.AdmissionError) as raised:
                    state._content(ROOT, relative, 0o600, 1 << 20)
                self.assertEqual(raised.exception.path, 'selected.state')
