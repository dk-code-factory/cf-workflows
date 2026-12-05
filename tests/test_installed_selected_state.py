"""Closed E2 storage attacks; no engine, acceptance, session or fake filesystem."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import admission, derived_package, installed_recovery
from cf_workflows import installed_selected_state as state


class ClosedRecords(unittest.TestCase):
    def test_retained_pool_directory_race_refuses_same_bytes_outside_owned_root(self):
        for phase in ('before-leaf-open','after-leaf-open'):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as directory:
                home=Path(directory);root=home/'request';root.mkdir()
                pool=root/'selected-preparation-blobs';pool.mkdir()
                content=b'Original unselected preparation bytes.\n';sha=hashlib.sha256(content).hexdigest()
                leaf=pool/sha;leaf.write_bytes(content);leaf.chmod(0o600)
                ref={'relative':'selected-preparation-blobs/'+sha,'sha256':sha,'size':len(content),'mode':0o600}
                target={'manifest':{'key':'a'*64}}
                self.assertEqual(state.owned_bytes(root,ref,target),content)
                outside=home/'outside-request';original=os.open;injured=False;returned=None
                def injure():
                    nonlocal injured
                    pool.rename(outside);pool.symlink_to(outside,target_is_directory=True);injured=True
                def raced(path,flags,*args,**kwargs):
                    leaf_open=not flags&os.O_DIRECTORY and Path(path).name==sha and not injured
                    if leaf_open and phase=='before-leaf-open':injure()
                    descriptor=original(path,flags,*args,**kwargs)
                    if leaf_open and phase=='after-leaf-open':injure()
                    return descriptor
                try:
                    with patch.object(state.os,'open',side_effect=raced):
                        with self.assertRaises((admission.AdmissionError,OSError,ValueError)):
                            returned=state.owned_bytes(root,ref,target)
                finally:
                    self.assertTrue(injured);self.assertTrue(pool.is_symlink())
                    self.assertEqual((outside/sha).read_bytes(),content)
                    self.assertEqual((outside/sha).stat().st_nlink,1)
                    print(json.dumps({'kind':'retained-reader-real-directory-race','phase':phase,
                        'injured':injured,'returned_outside_bytes':returned==content,
                        'same_digest':hashlib.sha256((outside/sha).read_bytes()).hexdigest()==sha}))

    def test_nested_directory_restore_still_refuses_and_closes_held_descriptors(self):
        with tempfile.TemporaryDirectory() as directory:
            home=Path(directory);root=home/'request';root.mkdir()
            parent=root/'selected-targets'/'capture'/'skill-inputs';parent.mkdir(parents=True)
            leaf=parent/'bytes';leaf.write_bytes(b'original');leaf.chmod(0o600)
            outside=home/'outside';original=os.open;opened=[];injured=False
            def raced(path,flags,*args,**kwargs):
                nonlocal injured
                descriptor=original(path,flags,*args,**kwargs);opened.append(descriptor)
                if not flags&os.O_DIRECTORY and Path(path).name=='bytes':
                    self.assertIsNotNone(kwargs.get('dir_fd'),'leaf open must use held parent')
                    parent.rename(outside);outside.rename(parent);injured=True
                return descriptor
            with patch.object(state.os,'open',side_effect=raced):
                with self.assertRaisesRegex(admission.AdmissionError,'retained directory changed'):
                    state._content(root,'selected-targets/capture/skill-inputs/bytes',0o600,8)
            self.assertTrue(injured);self.assertEqual(leaf.read_bytes(),b'original')
            for descriptor in opened:
                with self.assertRaises(OSError):os.fstat(descriptor)

    def test_missing_original_pool_byte_holds_until_exact_restored_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);content=b'original complete preparation'
            sha=hashlib.sha256(content).hexdigest();relative='selected-preparation-blobs/'+sha
            ref={'relative':relative,'sha256':sha,'size':len(content),'mode':0o600}
            target={'manifest':{'key':'a'*64}}
            with self.assertRaisesRegex(derived_package.SelectedCaptureMissing,'restore|missing'):
                state.owned_bytes(root,ref,target)
            self.assertFalse((root/relative).exists())
            (root/'selected-preparation-blobs').mkdir();leaf=root/relative
            leaf.write_bytes(b'changed complete preparation!');leaf.chmod(0o600)
            with self.assertRaisesRegex(admission.AdmissionError,'restore original capture'):
                state.owned_bytes(root,ref,target)
            leaf.write_bytes(content)
            self.assertEqual(state.owned_bytes(root,ref,target),content)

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
