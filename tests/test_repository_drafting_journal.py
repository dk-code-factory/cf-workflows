"""Canonical rollback-reader controls; genuine helpers, SQLite and Landlock."""
import os
from pathlib import Path
from unittest.mock import patch

import test_repository_drafting_original_proof as proof_fixture
from prfix.core import Ledger, ledger_path, state_directory


class CanonicalDraftJournal(proof_fixture.OriginalCase):
    def closed(self):
        self.finish()
        self.writer.close()
        # Use the actual original completion writer; no external keepalive.
        result=self.invoke('completion')['result']['output']
        self.proof=result['repository_drafting']
        self.database=ledger_path(state_directory(self.root),self.plan['logical_run'])

    def test_closed_original_rollback_store_is_read_without_auxiliaries_or_writes(self):
        self.closed()
        self.assertEqual(self.database.read_bytes()[18:20],b'\x01\x01')
        self.assertFalse(any(os.path.lexists(str(self.database)+suffix) for suffix in ('-wal','-shm','-journal')))
        before=self.pins()
        self.assertTrue(self.read()['complete'])
        self.assertEqual(self.pins(),before)

    def test_mixed_journal_hot_journal_and_format_injuries_refuse_before_connect(self):
        import repository_drafting_read as reader
        self.closed()
        original=self.database.read_bytes()
        for injury in ('wal','shm','journal','mixed','unknown'):
            path=None
            try:
                if injury in ('wal','shm','journal'):
                    path=Path(str(self.database)+'-'+injury);path.write_bytes(b'foreign');path.chmod(0o600)
                else:
                    value=bytearray(original);value[18:20]=b'\x01\x02' if injury=='mixed' else b'\x03\x03'
                    self.database.write_bytes(value)
                with self.subTest(injury=injury),patch.object(reader.core,'Ledger',side_effect=AssertionError('unsafe journal reached SQLite')):
                    with self.assertRaisesRegex(ValueError,'journal state'):
                        reader.read(self.root,self.request_ref,self.proof)
            finally:
                if path:path.unlink()
                self.database.write_bytes(original)

    def test_new_journal_during_read_refuses_without_deleting_original_evidence(self):
        import repository_drafting_read as reader
        self.closed();journal=Path(str(self.database)+'-journal')
        original=reader.local.completion
        def changed(*a,**k):
            value=original(*a,**k);journal.write_bytes(b'foreign');journal.chmod(0o600);return value
        with patch.object(reader.local,'completion',changed),self.assertRaisesRegex(ValueError,'journal appeared'):
            reader.read(self.root,self.request_ref,self.proof)
        self.assertEqual(journal.read_bytes(),b'foreign')

    def test_required_writer_uses_no_new_python_sqlite_configuration_api(self):
        # The normal original compiler/action writes use only the long-supported
        # journal PRAGMA. setconfig absence in Python3.11 does not change behavior.
        self.closed()
        with Ledger(self.root,self.plan['logical_run'],None,journal_mode='DELETE') as writer:
            self.assertEqual(writer.db.execute('PRAGMA journal_mode').fetchone()[0],'delete')
        self.assertTrue(self.read()['complete'])
