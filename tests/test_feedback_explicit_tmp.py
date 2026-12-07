"""Real local scratch placement; no engine, container, or provider authority."""
from contextlib import closing
import os
from pathlib import Path
import socket
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from tests.installed_feedback_component import FeedbackBoundary


class ExplicitScratch(unittest.TestCase):
    def test_explicit_tmp_keeps_socket_sqlite_and_owned_cleanup(self):
        # This exact short private directory is separate from the retained
        # failed attempt. The actual AF_UNIX limit and disk write are exercised.
        with tempfile.TemporaryDirectory(prefix='cf-tmp-', dir=Path(__file__).resolve().parents[2]) as parent:
            component = FeedbackBoundary.__new__(FeedbackBoundary)
            component.case = self
            component.environment = {}
            component.receipt = {}
            component.deadline = time.monotonic() + 2
            component.short_tmp_fd = None
            with patch.dict(os.environ, {'TMPDIR': parent}):
                component.configure_short_tmp()
            scratch = component.short_tmp
            try:
                self.assertEqual(scratch.parent, Path(parent))
                self.assertEqual(component.environment['TMPDIR'], str(scratch))
                held = os.fstat(component.short_tmp_fd)
                named = scratch.lstat()
                self.assertEqual((held.st_dev, held.st_ino), (named.st_dev, named.st_ino))
                self.assertEqual((held.st_uid, held.st_mode & 0o777), (os.getuid(), 0o700))
                address = scratch / 'aw-task-state-4294967295/rpc.sock'
                address.parent.mkdir()
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                    listener.bind(str(address))
                    self.assertLessEqual(len(os.fsencode(address)), 107)
                address.unlink()
                address.parent.rmdir()
                database = scratch / 'scratch.db'
                with closing(sqlite3.connect(database)) as connection:
                    connection.execute('CREATE TABLE proof(value BLOB NOT NULL)')
                    connection.execute('INSERT INTO proof VALUES(?)', (b'x' * 1048576,))
                    connection.commit()
                    self.assertEqual(connection.execute('SELECT length(value) FROM proof').fetchone(), (1048576,))
                database.unlink()
                # Existing lifecycle proof remains required even for an empty
                # genuinely owned directory: placement is no disposal authority.
                component.cleanup_short_tmp()
                self.assertTrue(scratch.exists())
                self.assertIs(component.receipt['short_tmp']['removed'], False)
                component.short_tmp_fd = os.open(scratch, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                component.receipt['cleanup'] = {'address_removed': True, 'leftover_pids': []}
                component.cleanup_short_tmp()
                self.assertFalse(scratch.exists())
                self.assertIs(component.receipt['short_tmp']['removed'], True)
            finally:
                if component.short_tmp_fd is not None:
                    os.close(component.short_tmp_fd)
                    component.short_tmp_fd = None

