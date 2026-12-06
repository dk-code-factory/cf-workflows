"""Real DB/WAL discovery stays outside the original SQLite namespace."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import issue_assessment_recovery as host


class AbsenceReadOnly(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name);self.namespace=self.root/'original';self.namespace.mkdir(mode=0o700)
        self.runs=self.namespace/'runs';self.runs.mkdir(mode=0o700)
        self.path=self.runs/('a'*64+'.sqlite')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE operations(kind TEXT,input TEXT)')
        self.path.chmod(0o600)

    def snapshot(self):
        return {p.name:(stat.S_IMODE(p.stat().st_mode),p.read_bytes()) for p in self.runs.iterdir()}

    def test_closed_wal_database_creates_no_original_auxiliaries(self):
        self.assertEqual(set(self.snapshot()),{self.path.name});before=self.snapshot();connect=sqlite3.connect;seen=[]
        def copied(database,*args,**kwargs):
            self.assertNotIn(str(self.namespace),str(database))
            self.assertTrue(str(database).endswith('?mode=ro'));self.assertNotIn('immutable',str(database))
            seen.append(database);return connect(database,*args,**kwargs)
        with patch.object(host.sqlite3,'connect',side_effect=copied):
            self.assertEqual(host._absence_keys(self.namespace),set())
        self.assertEqual(len(seen),1);self.assertEqual(self.snapshot(),before)
        self.assertFalse(Path(str(seen[0]).removeprefix('file:').removesuffix('?mode=ro')).parent.exists())

    def test_committed_wal_only_disposition_is_observed_without_touching_original(self):
        db=sqlite3.connect(self.path);self.addCleanup(db.close);db.execute('PRAGMA wal_autocheckpoint=0')
        before_main=self.path.read_bytes();key='b'*64
        db.execute('INSERT INTO operations VALUES(?,?)',('issue_assessment_disposition',key));db.commit()
        self.assertEqual(self.path.read_bytes(),before_main);self.assertGreater(Path(str(self.path)+'-wal').stat().st_size,0)
        before=self.snapshot();self.assertEqual(host._absence_keys(self.namespace),{key});self.assertEqual(self.snapshot(),before)

    def test_changed_db_wal_cut_and_replaced_file_refuse(self):
        for injury in ('db','wal-arrival','replace'):
            with self.subTest(injury=injury):
                raw=self.path.read_bytes()
                with self.assertRaisesRegex(ValueError,'source changed'):
                    with host._absence_copy(self.path):
                        if injury=='db':
                            with closing(sqlite3.connect(self.path)) as db, db:
                                db.execute('INSERT INTO operations VALUES(?,?)',('other','c'*64))
                        elif injury=='wal-arrival':Path(str(self.path)+'-wal').write_bytes(b'new actual WAL coordinate')
                        else:
                            self.path.rename(self.root/'earlier.sqlite');self.path.write_bytes(raw);self.path.chmod(0o600)
                for suffix in ('-wal','-shm','-journal'):
                    Path(str(self.path)+suffix).unlink(missing_ok=True)
                self.path.write_bytes(raw)
        db=sqlite3.connect(self.path);self.addCleanup(db.close);db.execute('PRAGMA wal_autocheckpoint=0')
        db.execute('INSERT INTO operations VALUES(?,?)',('other','d'*64));db.commit()
        with self.assertRaisesRegex(ValueError,'source changed'):
            with host._absence_copy(self.path):
                db.execute('INSERT INTO operations VALUES(?,?)',('issue_assessment_disposition','e'*64));db.commit()

    def test_independent_byte_read_refuses_a_change_hidden_by_version_observer(self):
        # SCRIPTED metadata observation; the payload mutation and second byte
        # read are real. This is not an OS timestamp-granularity race claim.
        raw=self.path.read_bytes();before=self.path.stat();real_stat=os.stat;real_fstat=os.fstat
        def observed(info):return before if (info.st_dev,info.st_ino)==(before.st_dev,before.st_ino) else info
        with patch.object(host.os,'stat',side_effect=lambda *a,**k:observed(real_stat(*a,**k))), \
             patch.object(host.os,'fstat',side_effect=lambda *a,**k:observed(real_fstat(*a,**k))):
            with self.assertRaisesRegex(ValueError,'source bytes changed'):
                with host._absence_copy(self.path):
                    changed=bytearray(raw);changed[-1]^=1;self.path.write_bytes(changed)
        self.path.write_bytes(raw)

    def test_linked_or_hot_journal_sources_refuse_before_sqlite(self):
        journal=Path(str(self.path)+'-journal');journal.write_bytes(b'pending rollback')
        with patch.object(host.sqlite3,'connect',side_effect=AssertionError('no source SQL')):
            with self.assertRaisesRegex(ValueError,'rollback journal'):host._absence_keys(self.namespace)
        journal.unlink();outside=self.root/'foreign';outside.write_bytes(b'foreign bytes')
        for injury in ('db','wal','shm'):
            with self.subTest(injury=injury):
                target=self.path if injury=='db' else Path(str(self.path)+'-'+injury)
                saved=self.root/'saved.sqlite'
                if injury=='db':target.rename(saved)
                target.symlink_to(outside)
                with patch.object(host.sqlite3,'connect',side_effect=AssertionError('no source SQL')):
                    with self.assertRaisesRegex(ValueError,'regular unlinked'):host._absence_keys(self.namespace)
                self.assertEqual(outside.read_bytes(),b'foreign bytes');target.unlink()
                if injury=='db':saved.rename(target)
        link=self.root/'hardlink';os.link(self.path,link)
        with self.assertRaisesRegex(ValueError,'regular unlinked'):host._absence_keys(self.namespace)

    def test_legacy_no_operations_and_invalid_key_keep_exact_source_bytes(self):
        self.path.unlink()
        with closing(sqlite3.connect(self.path)) as db, db:db.execute('CREATE TABLE old_supported_table(value TEXT)')
        before=self.snapshot();self.assertEqual(host._absence_keys(self.namespace),set());self.assertEqual(self.snapshot(),before)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE operations(kind TEXT,input TEXT)')
            db.execute('INSERT INTO operations VALUES(?,?)',('issue_assessment_disposition','wrong'))
        before=self.snapshot()
        with self.assertRaisesRegex(ValueError,'invalid disposition owner key'):host._absence_keys(self.namespace)
        self.assertEqual(self.snapshot(),before)
