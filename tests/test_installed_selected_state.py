"""Closed E2 storage attacks; no engine, acceptance, session or fake filesystem."""
import os
from pathlib import Path
import tempfile
import unittest

from cf_workflows import admission, derived_package, installed_recovery
from cf_workflows import installed_selected_state as state


class ClosedRecords(unittest.TestCase):
    def test_read_rejects_duplicate_json_modes_links_and_path_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'record.json'
            path.write_bytes(b'{"key":1,"key":2}');path.chmod(0o600)
            with self.assertRaises(admission.AdmissionError):state.read(root,'record.json')
            path.write_bytes(b'{}');path.chmod(0o644)
            with self.assertRaises(admission.AdmissionError):state.read(root,'record.json')
            path.chmod(0o600);link=root/'link';link.hardlink_to(path)
            with self.assertRaises(admission.AdmissionError):state.read(root,'record.json')
            link.unlink()
            with self.assertRaises(admission.AdmissionError):state.read(root,'../record.json')
            path.write_bytes(b' '*(1<<20)+b'{}')
            with self.assertRaises(admission.AdmissionError):state.read(root,'record.json')

    def test_atomic_record_is_immutable_and_bound_before_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);relative='selected-proposals/'+('a'*64)+'.json'
            state.publish(root,relative,{'capture':'original'})
            self.assertEqual(state.read(root,relative),{'capture':'original'})
            state.publish(root,relative,{'capture':'original'})
            with self.assertRaises(admission.AdmissionError):state.publish(root,relative,{'capture':'changed'})
            with self.assertRaises(admission.AdmissionError):state.publish(root,relative,{'bytes':'x'*(1<<20)})
            self.assertEqual(state.read(root,relative),{'capture':'original'})


class OwnedLocks(unittest.TestCase):
    def test_new_pool_lock_is_real_private_and_backup_cannot_cross_active_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            home=Path(directory);root=home/'cf-workflows/installed-sessions'/('a'*64)
            path=root/'selected-preparation-blobs/pool.lock'
            with state.lock(path):
                with self.assertRaisesRegex(ValueError,'stop installed dispatcher writers'):
                    with installed_recovery.locks(home):self.fail('active writer admitted')
            link=home/'linked-lock';link.hardlink_to(path)
            with self.assertRaises(admission.AdmissionError):
                with state.lock(path):self.fail('hardlinked lock admitted')
            link.unlink();path.unlink();os.mkfifo(path)
            with self.assertRaises(admission.AdmissionError):
                with state.lock(path):self.fail('special lock admitted')
