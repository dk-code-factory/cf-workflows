"""Actual local SQLite/Git checks; these do not qualify WAL internal retry bounds.

The separate retained WAL-lock prototype proves busy_timeout/progress/interrupt
can reject late. No test here promotes that refusal to an all-SQL time bound.
"""
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import dk_pr_fix
from prfix import app, capture, core

PR='https://github.com/owner/repo/pull/7'


class ScopedOriginalLedgerDeadline(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='ordinary-sql-end-');self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.root=self.base/'repo';self.root.mkdir()
        self.state=self.base/'state';self.state.mkdir(mode=0o700)
        self.env=patch.dict(os.environ,CF_WORKFLOWS_STATE=str(self.state));self.env.start();self.addCleanup(self.env.stop)
        core.state_directory(self.root,create=True)

    def ledger(self,name='run'):
        ledger=core.Ledger(self.root,name,PR);self.addCleanup(ledger.close);return ledger

    def path(self,name='run'):
        return core.ledger_path(self.state,name)

    def test_fixed_schema_split_complete_and_exact_original_schema(self):
        statements=[statement+';' for statement in core.SCHEMA.split(';') if statement.strip()]
        self.assertTrue(statements)
        self.assertTrue(all(sqlite3.complete_statement(statement) for statement in statements))
        # Independent SQLite statement boundary scanner, including every newline.
        complete=[];pending=''
        for char in core.SCHEMA:
            pending+=char
            if sqlite3.complete_statement(pending):complete.append(pending.strip());pending=''
        self.assertFalse(pending.strip())
        self.assertEqual([x.strip() for x in statements],complete)
        old=self.ledger('old')
        with capture._read_deadline(time.monotonic()+1):new=self.ledger('new')
        query="SELECT type,name,tbl_name,sql FROM sqlite_schema ORDER BY type,name"
        self.assertEqual([tuple(r) for r in old.db.execute(query)],[tuple(r) for r in new.db.execute(query)])
        self.assertEqual(old.db.execute('PRAGMA user_version').fetchone()[0],new.db.execute('PRAGMA user_version').fetchone()[0])
        self.assertEqual(new.db.execute('PRAGMA busy_timeout').fetchone()[0],15000)
        self.assertIsNone(new._progress_end)

    def test_readonly_reuses_original_binding_schema_and_symlink_validators(self):
        self.ledger()
        with capture._read_deadline(time.monotonic()+1),core.Ledger(self.root,'run',PR,read_only=True) as ro:
            self.assertEqual(ro.db.execute('SELECT id,pr FROM groups').fetchone()['pr'],PR)
            self.assertEqual(ro.db.execute('PRAGMA busy_timeout').fetchone()[0],0)
            with self.assertRaisesRegex(ValueError,'read-only'):
                with ro.transaction():pass
        for scoped in (False,True):
            with self.subTest(scoped=scoped):
                def wrong():core.Ledger(self.root,'run','https://github.com/other/repo/pull/7',read_only=True)
                if scoped:
                    with capture._read_deadline(time.monotonic()+1),self.assertRaisesRegex(ValueError,'binding differs'):wrong()
                else:
                    with self.assertRaisesRegex(ValueError,'binding differs'):wrong()
        linked=core.ledger_path(self.state,'linked');linked.symlink_to(self.path())
        with capture._read_deadline(time.monotonic()+1),self.assertRaisesRegex(ValueError,'symlink'):
            core.Ledger(self.root,'linked',read_only=True)

    def test_preopened_transaction_busy_uses_remaining_end_and_restores_actual_setting(self):
        ledger=self.ledger();ledger.db.execute('PRAGMA busy_timeout=731')
        other=sqlite3.connect(self.path(),isolation_level=None);self.addCleanup(other.close)
        other.execute('BEGIN IMMEDIATE')
        began=time.monotonic();end=began+.09
        with self.assertRaises((TimeoutError,sqlite3.OperationalError)),capture._read_deadline(end):
            with ledger.transaction():self.fail('contended transaction body entered')
        elapsed=time.monotonic()-began
        self.assertGreater(elapsed,.04);self.assertLess(elapsed,.4)
        self.assertFalse(ledger.db.in_transaction);self.assertEqual(ledger.db.execute('PRAGMA busy_timeout').fetchone()[0],731)
        self.assertIsNone(ledger._progress_end);other.rollback()
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM reservations').fetchone()[0],0)

    def test_second_transaction_does_not_renew_original_end(self):
        ledger=self.ledger();end=time.monotonic()+.16
        with self.assertRaises((TimeoutError,sqlite3.OperationalError)),capture._read_deadline(end):
            with ledger.transaction() as db:db.execute("INSERT INTO reservations VALUES('name','first',1,8)")
            time.sleep(.08)
            other=sqlite3.connect(self.path(),isolation_level=None);self.addCleanup(other.close);other.execute('BEGIN IMMEDIATE')
            began=time.monotonic()
            with ledger.transaction():self.fail('second contended body entered')
        self.assertLess(time.monotonic()-began,.16);other.rollback()
        self.assertEqual(ledger.db.execute('SELECT operation FROM reservations').fetchall()[0][0],'first')

    def test_expired_body_rolls_back_owned_transaction_and_restores_nested_read_frame(self):
        ledger=self.ledger();ledger.db.execute('PRAGMA busy_timeout=809')
        outer=time.monotonic()+1
        with capture._read_deadline(outer),ledger._read_before_end():
            self.assertEqual(ledger._progress_end,outer);self.assertEqual(ledger.db.execute('PRAGMA busy_timeout').fetchone()[0],0)
            with self.assertRaises((TimeoutError,sqlite3.OperationalError)),capture._read_deadline(time.monotonic()+.04):
                with ledger.transaction() as db:
                    db.execute("INSERT INTO reservations VALUES('name','expired',1,8)");time.sleep(.06)
            self.assertEqual(ledger._progress_end,outer);self.assertEqual(ledger.db.execute('PRAGMA busy_timeout').fetchone()[0],0)
            self.assertFalse(ledger.db.in_transaction)
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM reservations').fetchone()[0],0)
        self.assertIsNone(ledger._progress_end);self.assertEqual(ledger.db.execute('PRAGMA busy_timeout').fetchone()[0],809)
        with ledger.transaction() as db:db.execute("INSERT INTO reservations VALUES('name','later',1,8)")

    def test_nested_transaction_refusal_does_not_rollback_original_owner(self):
        ledger=self.ledger()
        with ledger.transaction() as db:
            db.execute("INSERT INTO reservations VALUES('name','outer',1,8)")
            with capture._read_deadline(time.monotonic()+.3),self.assertRaisesRegex(sqlite3.OperationalError,'within a transaction'):
                with ledger.transaction():pass
            self.assertTrue(db.in_transaction)
            self.assertEqual(db.execute('SELECT operation FROM reservations').fetchone()[0],'outer')
        self.assertEqual(ledger.db.execute('SELECT count(*) FROM reservations').fetchone()[0],1)

    def test_foreign_attachment_refuses_before_begin_and_restores_settings(self):
        ledger=self.ledger();ledger.db.execute('PRAGMA busy_timeout=431')
        ledger.db.execute('ATTACH DATABASE ? AS foreign_db',(str(self.base/'foreign.sqlite'),))
        with capture._read_deadline(time.monotonic()+.3),self.assertRaisesRegex(ValueError,'foreign attached'):
            with ledger.transaction():self.fail('foreign body entered')
        self.assertFalse(ledger.db.in_transaction);self.assertEqual(ledger.db.execute('PRAGMA busy_timeout').fetchone()[0],431)
        ledger.db.execute('DETACH DATABASE foreign_db')

    def test_after_commit_error_preserves_durable_row_and_uncertainty(self):
        from types import SimpleNamespace
        committed=[]
        class CommittedThenFailed(sqlite3.Connection):
            fail_after_commit=False
            def commit(self):
                super().commit()
                if self.fail_after_commit:
                    committed.append(True)
                    raise RuntimeError('response lost after actual commit')
        connect=sqlite3.connect
        with patch.object(core.sqlite3,'connect',side_effect=lambda *a,**kw:connect(*a,**kw,factory=CommittedThenFailed)):
            ledger=self.ledger()
        ledger.db.execute('PRAGMA busy_timeout=619');ledger.db.fail_after_commit=True
        observed=time.monotonic();end=observed+.3
        # This positive isolates response loss AFTER a successful real COMMIT.
        # Its private clock is scripted; the other tests retain real expiry.
        # Do not mutate the shared time module or the real piece deadline.
        with self.assertRaisesRegex(RuntimeError,'after actual commit'), \
                patch.object(core,'time',SimpleNamespace(monotonic=lambda:observed)),capture._read_deadline(end):
            with ledger.transaction() as db:db.execute("INSERT INTO reservations VALUES('name','durable',1,8)")
        self.assertEqual(committed,[True])
        self.assertFalse(ledger.db.in_transaction);self.assertIsNone(ledger._progress_end)
        self.assertEqual(ledger.db.execute('PRAGMA busy_timeout').fetchone()[0],619)
        with sqlite3.connect(self.path()) as fresh:
            self.assertEqual(fresh.execute('SELECT operation FROM reservations').fetchone()[0],'durable')

    def test_scoped_writer_partial_acquire_reentry_foreign_refusal_and_release(self):
        with capture._read_deadline(time.monotonic()+1):
            # Acquisition precedes original claim insertion; retain exactly this
            # original lease across response loss instead of erasing history.
            core.writer_lease(self.root,'run','original',acquire=True)
            core.writer_lease(self.root,'run','original',acquire=True)
            core.verify_writer_lease(self.root,'run','original')
            with self.assertRaises((ValueError,sqlite3.OperationalError)):
                core.writer_lease(self.root,'foreign','other',acquire=True)
            core.verify_writer_lease(self.root,'run','original')
            with self.assertRaises((ValueError,sqlite3.OperationalError)):
                core.writer_lease(self.root,'run','foreign',release=True)
            core.verify_writer_lease(self.root,'run','original')
            core.writer_lease(self.root,'run','original',release=True)
            with self.assertRaisesRegex(ValueError,'ownership changed'):core.verify_writer_lease(self.root,'run','original')
        with sqlite3.connect(self.state/'workspace-writer.sqlite') as db:self.assertEqual(db.execute('SELECT count(*) FROM writer').fetchone()[0],0)

    def test_scoped_writer_real_lock_expiry_preserves_original_owner(self):
        core.writer_lease(self.root,'run','original',acquire=True)
        path=self.state/'workspace-writer.sqlite';other=sqlite3.connect(path,isolation_level=None);self.addCleanup(other.close)
        other.execute('BEGIN IMMEDIATE');began=time.monotonic()
        with self.assertRaises((TimeoutError,sqlite3.OperationalError)),capture._read_deadline(began+.08):
            core.writer_lease(self.root,'run','original',release=True)
        self.assertLess(time.monotonic()-began,.4);other.rollback()
        core.verify_writer_lease(self.root,'run','original')

    def test_scoped_constructor_contended_schema_does_not_create_foreign_group(self):
        ledger=self.ledger();other=sqlite3.connect(self.path(),isolation_level=None);self.addCleanup(other.close)
        other.execute('BEGIN IMMEDIATE');began=time.monotonic()
        with self.assertRaises((TimeoutError,sqlite3.OperationalError)),capture._read_deadline(began+.08):
            core.Ledger(self.root,'run','https://github.com/foreign/repo/pull/1')
        self.assertLess(time.monotonic()-began,.4);other.rollback()
        self.assertEqual(ledger.db.execute('SELECT pr FROM groups').fetchone()[0],PR)

    def test_read_frame_cancelled_vm_restores_connection_and_prior_frame(self):
        ledger=self.ledger();ledger.db.execute('PRAGMA busy_timeout=927')
        with self.assertRaises((TimeoutError,sqlite3.OperationalError)),capture._read_deadline(time.monotonic()+.04),ledger._read_before_end():
            ledger.db.execute('WITH RECURSIVE counter(n) AS (VALUES(0) UNION ALL SELECT n+1 FROM counter WHERE n<100000000) SELECT sum(n) FROM counter').fetchone()
        self.assertEqual(ledger.db.execute('PRAGMA busy_timeout').fetchone()[0],927)
        self.assertIsNone(ledger._progress_end);self.assertEqual(ledger.db.execute('SELECT 1').fetchone()[0],1)
        outer=time.monotonic()+1
        with capture._read_deadline(outer),ledger._read_before_end():
            with self.assertRaisesRegex(RuntimeError,'inner'),capture._read_deadline(outer+.5),ledger._read_before_end():
                self.assertEqual(ledger._progress_end,outer);raise RuntimeError('inner')
            self.assertEqual(ledger._progress_end,outer)
        self.assertIsNone(ledger._progress_end);self.assertEqual(ledger.db.execute('PRAGMA busy_timeout').fetchone()[0],927)

    def test_scoped_terminal_writer_reclaim_uses_exact_original_ledger(self):
        ledger=self.ledger()
        with ledger.transaction() as db:
            db.execute("INSERT INTO claims VALUES('old','task','fp','running','','assignment','','')")
        core.writer_lease(self.root,'run','old',acquire=True)
        with capture._read_deadline(time.monotonic()+.5),self.assertRaisesRegex(ValueError,'unfinished original'):
            core.writer_lease(self.root,'next','new',acquire=True)
        with ledger.transaction() as db:db.execute("UPDATE claims SET state='complete' WHERE id='old'")
        with capture._read_deadline(time.monotonic()+.5):
            core.writer_lease(self.root,'next','new',acquire=True)
            core.verify_writer_lease(self.root,'next','new')
            core.writer_lease(self.root,'next','new',release=True)

    def test_scoped_readonly_newer_schema_still_refuses_original_guard(self):
        ledger=self.ledger();ledger.db.execute('PRAGMA user_version=99999')
        for scoped in (False,True):
            with self.subTest(scoped=scoped):
                if scoped:
                    with capture._read_deadline(time.monotonic()+.5),self.assertRaisesRegex(ValueError,'newer'):
                        core.Ledger(self.root,'run',read_only=True)
                else:
                    with self.assertRaisesRegex(ValueError,'newer'):core.Ledger(self.root,'run',read_only=True)


class ScopedOriginalGitDeadline(unittest.TestCase):
    def test_scoped_git_preserves_nonzero_stdout_and_checked_refusal(self):
        with tempfile.TemporaryDirectory(prefix='ordinary-git-end-') as temp:
            root=Path(temp);binary=root/'git';binary.write_text('#!'+sys.executable+'\nimport os,sys\nos.write(1,b"exact\\x00stdout")\nos.write(2,b"bounded diagnostic")\nsys.exit(7)\n');binary.chmod(0o700)
            with patch.dict(os.environ,PATH=str(root)),capture._read_deadline(time.monotonic()+1):
                self.assertEqual(app.git(root,'ignored',check=False),b'exact\x00stdout')
                with self.assertRaisesRegex(ValueError,'Git command failed'):app.git(root,'ignored')
            # No scope follows the unchanged historical subprocess path.
            with patch.dict(os.environ,PATH=str(root)):
                self.assertEqual(app.git(root,'ignored',check=False),b'exact\x00stdout')

    def test_scoped_git_slow_descendant_killed_and_expired_never_spawns(self):
        with tempfile.TemporaryDirectory(prefix='ordinary-git-kill-') as temp:
            root=Path(temp);record=root/'child';late=root/'late';binary=root/'git'
            descendant='import time;from pathlib import Path;time.sleep(2);Path('+repr(str(late))+').touch()'
            binary.write_text('#!'+sys.executable+'\nimport os,subprocess,sys,time\nfrom pathlib import Path\nchild=subprocess.Popen([sys.executable,"-c",'+repr(descendant)+'])\nPath('+repr(str(record))+').write_text(str(child.pid))\ntime.sleep(10)\n');binary.chmod(0o700)
            began=time.monotonic()
            with self.assertRaises(TimeoutError),patch.dict(os.environ,PATH=str(root)),capture._read_deadline(began+.25):app.git(root,'ignored')
            self.assertLess(time.monotonic()-began,1.5);self.assertTrue(record.exists());self.assertFalse(late.exists())
            status=Path('/proc')/record.read_text()/'stat'
            if status.exists():self.assertEqual(status.read_text().split(') ',1)[1][0],'Z')
            with patch.dict(os.environ,PATH=str(root)),patch.object(capture.subprocess,'Popen',side_effect=AssertionError('expired Git spawned')),self.assertRaises(TimeoutError):
                with capture._read_deadline(time.monotonic()-1):app.git(root,'ignored')
