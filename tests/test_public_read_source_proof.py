"""Capture-local source proof controls; no engine, provider or workflow runs."""
from contextlib import ExitStack, contextmanager
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from tests import installed_feedback_evidence as evidence
from tests import public_read_codex_settled as driver
from tests import public_read_evidence as profile
from tests.test_public_read_evidence import _bound, _fixture

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / 'tests/fixtures/public_read_source_proof/original_evidence.py'
BASELINE_SHA = 'fc31dc5ba6d25e2a5546b9142f75d853128a4cc2a79af8016bdbb0e4beeabd52'


@contextmanager
def sources(directory, *, real_external_parent=False):
    """Copy the closed current inputs, never mutate the installed source."""
    root = Path(directory) / 'source'; root.mkdir()
    manifest_name = 'tests/fixtures/public_read_codex_settled/manifest.json'
    value = json.loads((ROOT / manifest_name).read_bytes())
    for name in (*value['source_files'], manifest_name):
        path = root / name; path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, path)
    with ExitStack() as stack:
        stack.enter_context(patch.object(profile, '__file__', str(root / 'tests/public_read_evidence.py')))
        stack.enter_context(patch.object(driver, '__file__', str(root / 'tests/public_read_codex_settled.py')))
        stack.enter_context(patch.object(driver, 'MANIFEST', root / manifest_name))
        # Counting the stable branch must not depend on other CI workers adding
        # entries in /tmp. Normalize ONLY this test's strict external ancestor
        # coordinates. The actual private source root, every descendant/file,
        # source bytes and original validators remain completely real. Matching
        # inode/device is required; a replacement is never normalized. A separate
        # control below leaves one owned external parent real and injures it.
        identity = profile._identity
        fixed = {identity(parent.lstat())[:2]: identity(parent.lstat())
                 for parent in root.parents
                 if not (real_external_parent and parent == root.parent)}
        def stable_external(info):
            current = identity(info)
            return fixed.get(current[:2], current)
        stack.enter_context(patch.object(profile, '_identity', stable_external))
        yield root


def lease(closure):
    candidate = profile._CaptureSourceProof(closure.check)
    try:
        candidate.open(); profile._source_bound()
        if not candidate.stable():
            raise AssertionError('private fixed source setup changed')
        closure._source_proof = candidate
        return candidate
    except BaseException:
        candidate.close(); raise


def descriptors(proof):
    return [row[0] for row in (*proof.files.values(), *proof.directories.values())]


def closed(case, fds):
    for descriptor in fds:
        with case.assertRaises(OSError) as error:
            os.fstat(descriptor)
        case.assertEqual(error.exception.errno, errno.EBADF)


class ReadCaptureSourceProof(unittest.TestCase):
    def test_fixed259_and_each_scan_keeps_sql_and_all9_declarations(self):
        with tempfile.TemporaryDirectory() as directory, sources(directory) as root:
            c, rows, path, closure = _bound(self, directory)
            proof = lease(closure); fds = descriptors(proof)
            self.assertEqual(len(proof.files), 259)
            self.assertIn(driver.MANIFEST, proof.files)
            try:
                with patch.object(profile, '_source_bound', wraps=profile._source_bound) as full, \
                        patch.object(closure, 'query', wraps=closure.query) as query, \
                        patch.object(closure, '_declaration', wraps=closure._declaration) as declarations:
                    closure.scan({'one': [0] * 1000}); closure.scan({'two': 2})
                    self.assertEqual(full.call_count, 0)
                    self.assertEqual(query.call_count, 2)
                    self.assertEqual(declarations.call_count, 18)
                    self.assertEqual(closure._depth_limit(), 36)
            finally:
                closure._discard_source_proof()
            closed(self, fds)
            with patch.object(profile, '_source_bound', wraps=profile._source_bound) as full:
                closure.scan(0); closure.scan(1)
                self.assertEqual(full.call_count, 2)  # Standalone scans never reuse.

    def test_source_inplace_changed_bytes_restored_mtime_refuses_at_same_scan(self):
        with tempfile.TemporaryDirectory() as directory, sources(directory) as root:
            c, rows, path, closure = _bound(self, directory)
            proof = lease(closure); fds = descriptors(proof)
            path = root / 'cf_workflows/admission.py'; before = path.stat()
            raw = path.read_bytes(); path.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)
            with patch.object(profile, '_source_bound', wraps=profile._source_bound) as full:
                with self.assertRaisesRegex(ValueError, 'consumed source differs'): closure.scan(0)
                self.assertEqual(full.call_count, 1)
            self.assertIsNone(closure._source_proof); closed(self, fds)

    def test_manifest_only_inplace_mutation_cannot_borrow_source_proof(self):
        with tempfile.TemporaryDirectory() as directory, sources(directory):
            c, rows, path, closure = _bound(self, directory)
            proof = lease(closure); fds = descriptors(proof)
            path = driver.MANIFEST; before = path.stat(); raw = path.read_bytes()
            self.assertIn(b'"depth": 36', raw)
            path.write_bytes(raw.replace(b'"depth": 36', b'"depth": 37'))
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            with patch.object(profile, '_source_bound', wraps=profile._source_bound) as full:
                with self.assertRaisesRegex(ValueError, 'manifest differs'): closure.scan(0)
                self.assertEqual(full.call_count, 1)
            self.assertIsNone(closure._source_proof); closed(self, fds)

    def test_transient_restored_source_and_manifest_force_full_remainder(self):
        for which in ('source', 'manifest'):
            with self.subTest(which=which), tempfile.TemporaryDirectory() as directory, sources(directory) as root:
                c, rows, path, closure = _bound(self, directory)
                proof = lease(closure); fds = descriptors(proof)
                path = driver.MANIFEST if which == 'manifest' else root / 'cf_workflows/admission.py'
                before = path.stat(); raw = path.read_bytes()
                path.write_bytes(b'x' * len(raw)); path.write_bytes(raw)
                os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
                self.assertEqual(path.read_bytes(), raw)
                self.assertNotEqual(path.stat().st_ctime_ns, before.st_ctime_ns)
                with patch.object(profile, '_source_bound', wraps=profile._source_bound) as full:
                    closure.scan(0); closure.scan(1)
                    self.assertEqual(full.call_count, 2)
                self.assertIsNone(closure._source_proof); closed(self, fds)

    def test_accepted_metadata_replacement_and_ancestor_drift_fall_back_not_refuse(self):
        for injury in ('mode', 'inode', 'manifest-inode', 'parent-mode', 'parent-inode'):
            with self.subTest(injury=injury), tempfile.TemporaryDirectory() as directory, sources(directory) as root:
                c, rows, path, closure = _bound(self, directory)
                proof = lease(closure); fds = descriptors(proof)
                path = driver.MANIFEST if injury == 'manifest-inode' else root / 'cf_workflows/admission.py'
                if injury == 'mode': path.chmod(0o600)
                if injury in ('inode', 'manifest-inode'):
                    replacement = path.with_name(path.name + '.replacement')
                    replacement.write_bytes(path.read_bytes()); replacement.replace(path)
                if injury == 'parent-mode': path.parent.chmod(0o700)
                if injury == 'parent-inode':
                    parent = path.parent; moved = parent.with_name(parent.name + '.moved')
                    parent.rename(moved); shutil.copytree(moved, parent)
                # Identical bytes remain accepted by the original validator.
                profile._source_bound()
                with patch.object(profile, '_source_bound', wraps=profile._source_bound) as full:
                    closure.scan(0); closure.scan(1)
                    self.assertEqual(full.call_count, 2)
                self.assertIsNone(closure._source_proof); closed(self, fds)

    def test_missing_symlink_hardlink_paths_get_original_refusal(self):
        for injury in ('missing', 'symlink', 'hardlink'):
            with self.subTest(injury=injury), tempfile.TemporaryDirectory() as directory, sources(directory) as root:
                c, rows, path, closure = _bound(self, directory)
                proof = lease(closure); fds = descriptors(proof)
                path = root / 'cf_workflows/admission.py'
                if injury == 'missing': path.unlink()
                if injury == 'symlink':
                    other = root / 'same-bytes'; other.write_bytes(path.read_bytes())
                    path.unlink(); path.symlink_to(other)
                if injury == 'hardlink': os.link(path, root / 'alias')
                with patch.object(profile, '_source_bound', wraps=profile._source_bound) as full:
                    with self.assertRaises((OSError, ValueError)): closure.scan(0)
                    self.assertEqual(full.call_count, 1)
                self.assertIsNone(closure._source_proof); closed(self, fds)

    def test_setup_partial_fd_failure_and_stable_error_use_exact_old_validator(self):
        with tempfile.TemporaryDirectory() as directory, sources(directory):
            c, rows, path = _fixture(self, directory)
            closure = profile._OriginalReadClosure(c.base, c.namespace, c.evidence/'complete', time.monotonic()+1.5)
            real_open = os.open; real_capture = evidence.Closure.capture; opened = []; attempted = []
            def limited(*args, **kwargs):
                if len(attempted) == 8:
                    attempted.append(None); raise OSError(errno.EMFILE, 'finite setup injury')
                attempted.append(None); fd = real_open(*args, **kwargs); opened.append(fd); return fd
            def observe(collector, *_args):
                self.assertIsNone(collector._source_proof)
                # Setup FDs have all closed BEFORE the fallback and scan.
                closed(self, opened)
                collector.scan(0); collector.scan(1)
                return {'status': 'pure-test-observed'}
            with patch.object(profile.os, 'open', limited), \
                    patch.object(evidence.Closure, 'capture', observe), \
                    patch.object(profile, '_source_bound', wraps=profile._source_bound) as full:
                result = closure.capture(rows['engine'], rows['root']['id'])
                self.assertEqual(full.call_count, 4)  # Initial, two scans, final.
                self.assertEqual(result['status'], 'pure-test-observed')
            self.assertFalse(closure._capture_active); self.assertIsNone(closure._source_proof)
            # A later metadata error disables an already established lease.
            proof = lease(closure); fds = descriptors(proof)
            with patch.object(proof, 'stable', side_effect=OSError(errno.EIO, 'metadata injury')), \
                    patch.object(profile, '_source_bound', wraps=profile._source_bound) as full:
                closure.scan(0); closure.scan(1); self.assertEqual(full.call_count, 2)
            closed(self, fds)

    def test_guarded_setup_change_does_not_adopt_after_full_validation(self):
        with tempfile.TemporaryDirectory() as directory, sources(directory) as root:
            c, rows, path = _fixture(self, directory)
            closure = profile._OriginalReadClosure(c.base, c.namespace, c.evidence/'changed', time.monotonic()+1.5)
            original = profile._source_bound; calls = []
            def validate_then_change():
                value = original(); calls.append(1)
                if len(calls) == 1:
                    path = root / 'cf_workflows/admission.py'; path.chmod(0o600)
                return value
            def observe(collector, *_args):
                self.assertIsNone(collector._source_proof)
                collector.scan(0); collector.scan(1)
                return {'status':'observed'}
            with patch.object(profile, '_source_bound', validate_then_change), patch.object(evidence.Closure, 'capture', observe):
                closure.capture(rows['engine'], rows['root']['id'])
            self.assertEqual(len(calls), 4)

    def test_capture_error_cancel_and_final_validator_failure_close_all_fds(self):
        for injury in ('body-error', 'cancel', 'final-source'):
            with self.subTest(injury=injury), tempfile.TemporaryDirectory() as directory, sources(directory) as root:
                c, rows, path = _fixture(self, directory)
                closure = profile._OriginalReadClosure(c.base, c.namespace, c.evidence/'failure', time.monotonic()+1.5)
                retained = []
                def observe(collector, *_args):
                    retained.extend(descriptors(collector._source_proof))
                    if injury == 'body-error': raise RuntimeError('original capture failure')
                    if injury == 'cancel':
                        collector.deadline = time.monotonic()-1; collector.scan(0)
                    path = driver.MANIFEST; raw = path.read_bytes(); path.write_bytes(raw.replace(b'"depth": 36', b'"depth": 37'))
                    return {'status':'untrusted-partial'}
                with patch.object(evidence.Closure, 'capture', observe), self.assertRaises((RuntimeError, TimeoutError, ValueError)):
                    closure.capture(rows['engine'], rows['root']['id'])
                self.assertTrue(retained); closed(self, retained)
                self.assertIsNone(closure._source_proof); self.assertFalse(closure._capture_active)

    def test_each_capture_new_full_proofs_and_nested_capture_refuses_without_new_end(self):
        with tempfile.TemporaryDirectory() as directory, sources(directory):
            c, rows, path = _fixture(self, directory); held = []
            closure = profile._OriginalReadClosure(c.base,c.namespace,c.evidence/'one',time.monotonic()+1.5)
            end = closure.deadline
            def observe(collector, *_args):
                self.assertIsNotNone(collector._source_proof); held.append(collector._source_proof)
                with self.assertRaises(ValueError): collector.capture(rows['engine'],rows['root']['id'])
                collector.scan(0); collector.scan(1)
                return {'status':'observed'}
            with patch.object(evidence.Closure, 'capture', observe), patch.object(profile,'_source_bound',wraps=profile._source_bound) as full:
                closure.capture(rows['engine'],rows['root']['id']); closure.capture(rows['engine'],rows['root']['id'])
                self.assertEqual(full.call_count,4)
            self.assertIsNot(held[0],held[1]); self.assertEqual(closure.deadline,end)
            self.assertTrue(all(not proof.files and not proof.directories for proof in held))

    def test_setup_timeout_closes_partial_descriptors_and_never_enters_capture(self):
        with tempfile.TemporaryDirectory() as directory, sources(directory):
            c, rows, path = _fixture(self, directory)
            closure = profile._OriginalReadClosure(c.base,c.namespace,c.evidence/'expired',time.monotonic()+1.5)
            real_file = profile._CaptureSourceProof._file; retained = []
            def expire(proof, path):
                result = real_file(proof, path)
                retained.extend(descriptors(proof))
                closure.deadline = time.monotonic()-1
                return result
            with patch.object(profile._CaptureSourceProof,'_file',expire), \
                    patch.object(evidence.Closure,'capture') as body, self.assertRaises(TimeoutError):
                closure.capture(rows['engine'],rows['root']['id'])
            body.assert_not_called(); self.assertTrue(retained); closed(self,set(retained))
            self.assertIsNone(closure._source_proof);self.assertFalse(closure._capture_active)
            original_end = closure.deadline
            with patch.object(evidence.Closure,'capture') as body, self.assertRaises(TimeoutError):
                closure.capture(rows['engine'],rows['root']['id'])
            body.assert_not_called();self.assertEqual(closure.deadline,original_end)

    def test_full_validator_failure_between_coordinates_never_enters_capture(self):
        with tempfile.TemporaryDirectory() as directory, sources(directory):
            c, rows, path = _fixture(self, directory)
            closure=profile._OriginalReadClosure(c.base,c.namespace,c.evidence/'refused',time.monotonic()+1.5)
            original=profile._CaptureSourceProof.open; retained=[]
            def opened(proof):
                original(proof);retained.extend(descriptors(proof))
            refusal=ValueError('exact original validator failure')
            with patch.object(profile._CaptureSourceProof,'open',opened), \
                    patch.object(profile,'_source_bound',side_effect=refusal), \
                    patch.object(evidence.Closure,'capture') as body, self.assertRaises(ValueError) as error:
                closure.capture(rows['engine'],rows['root']['id'])
            self.assertIs(error.exception,refusal);body.assert_not_called();closed(self,retained)
            self.assertFalse(closure._capture_active)

    def test_changed_source_owner_falls_back_to_original_owner_guard(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory, sources(directory) as root:
            c, rows, path, closure = _bound(self,directory)
            proof=lease(closure);fds=descriptors(proof)
            target=root/'cf_workflows/admission.py';fd=proof.files[target][0]
            real_fstat=os.fstat;real_lstat=Path.lstat
            def foreign(info):
                return SimpleNamespace(**{**{key:getattr(info,key) for key in dir(info) if key.startswith('st_')},'st_uid':os.getuid()+1})
            def fstat(descriptor):
                info=real_fstat(descriptor)
                return foreign(info) if descriptor==fd else info
            def lstat(path,*args,**kwargs):
                info=real_lstat(path,*args,**kwargs)
                return foreign(info) if path==target else info
            with patch.object(profile.os,'fstat',fstat),patch.object(Path,'lstat',lstat), \
                    patch.object(profile,'_source_bound',wraps=profile._source_bound) as full:
                with self.assertRaisesRegex(ValueError,'profile binding differs'):closure.scan(0)
                self.assertEqual(full.call_count,1)
            self.assertIsNone(closure._source_proof);closed(self,fds)

    def test_real_external_ancestor_drift_disables_reuse_for_remainder(self):
        with tempfile.TemporaryDirectory() as directory, sources(directory, real_external_parent=True) as root:
            c, rows, path, closure = _bound(self,directory)
            proof=lease(closure);fds=descriptors(proof)
            parent=root.parent;before=parent.stat()
            parent.chmod(0o750)
            self.assertNotEqual(profile._identity(parent.stat()),profile._identity(before))
            # Metadata-only drift remains acceptable to the original validator.
            profile._source_bound()
            with patch.object(profile,'_source_bound',wraps=profile._source_bound) as full:
                closure.scan(0);closure.scan(1)
                self.assertEqual(full.call_count,2)
            self.assertIsNone(closure._source_proof);closed(self,fds)

    def test_full_old_new_capture_equal_all_rows_references_files_and_proof_counts(self):
        # The historical algorithm is an OUTPUT oracle under this existing15s
        # piece, not the current collector capacity obligation. Its former1.5s
        # internal end prevented equivalence checks for valid slower sources.
        oracle_end = time.monotonic() + 15
        self.assertEqual(hashlib.sha256(BASELINE.read_bytes()).hexdigest(), BASELINE_SHA)
        spec=importlib.util.spec_from_file_location('read_source_proof_original',BASELINE)
        old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
        with tempfile.TemporaryDirectory() as directory, sources(directory) as root:
            c,rows,path=_fixture(self,directory)
            old.__file__=str(root/'tests/public_read_evidence.py')
            baseline=old._OriginalReadClosure(c.base,c.namespace,c.evidence/'old',oracle_end)
            with patch.object(old,'_source_bound',wraps=old._source_bound) as old_proofs:
                before=baseline.capture(rows['engine'],rows['root']['id'])
            current=profile._OriginalReadClosure(c.base,c.namespace,c.evidence/'new',time.monotonic()+1.5)
            with patch.object(profile,'_source_bound',wraps=profile._source_bound) as new_proofs, \
                    patch.object(current,'_declaration',wraps=current._declaration) as declarations:
                after=current.capture(rows['engine'],rows['root']['id'])
            def normalized(value):
                return json.loads(json.dumps(value).replace(str(baseline.target),'<CAPTURE>').replace(str(current.target),'<CAPTURE>'))
            self.assertEqual(normalized(before),normalized(after))
            self.assertEqual(set(before['references']),rows['references'])
            self.assertEqual(len(before['root_records']),2)
            self.assertEqual(len(before['preparation_receipts']),1);self.assertEqual(len(before['ledgers']),1)
            self.assertGreater(old_proofs.call_count,new_proofs.call_count)
            self.assertEqual(new_proofs.call_count,3)  # Initial, original backup, mandatory final.
            self.assertEqual(declarations.call_count,9*(old_proofs.call_count-1))
            for name in before['files']:
                self.assertEqual((baseline.target/name).read_bytes(),(current.target/name).read_bytes())
            self.assertIsNone(current._source_proof)


    def test_actual_current_capture_expires_at_original_end_after_full_body_and_closes_fds(self):
        with tempfile.TemporaryDirectory() as directory, sources(directory):
            c, rows, path = _fixture(self, directory)
            end = time.monotonic() + 1.5
            closure = profile._OriginalReadClosure(c.base, c.namespace, c.evidence/'expired-full', end)
            original_source = profile._source_bound
            original_open = profile._CaptureSourceProof.open
            original_capture = evidence.Closure.capture
            held, calls, completed = [], [], []
            def opened(proof):
                result = original_open(proof)
                held.extend(descriptors(proof))
                return result
            def full_source_work():
                started = time.monotonic_ns()
                expected = None
                for number in range(128):
                    value = original_source()
                    if number == 0:
                        expected = value
                    else:
                        self.assertEqual(value, expected)
                    if time.monotonic_ns() - started >= 550_000_000:
                        calls.append(number + 1)
                        return value
                self.fail('fixed128 original source validations did not reach fixed0.55s floor')
            def capture_body(collector, *args, **kwargs):
                result = original_capture(collector, *args, **kwargs)
                completed.append(result)
                return result
            with patch.object(profile._CaptureSourceProof, 'open', opened), \
                    patch.object(profile, '_source_bound', full_source_work), \
                    patch.object(evidence.Closure, 'capture', capture_body), \
                    self.assertRaisesRegex(TimeoutError, '^evidence closure deadline$'):
                closure.capture(rows['engine'], rows['root']['id'])
            # Actual complete body precedes the mandatory final full source proof;
            # that final proof consumes the same original1.5s end and cannot return.
            self.assertEqual(len(completed), 1)
            self.assertEqual(len(calls), 3)
            self.assertTrue(held)
            closed(self, set(held))
            self.assertIsNone(closure._source_proof)
            self.assertFalse(closure._capture_active)
            self.assertEqual(closure.deadline, end)
