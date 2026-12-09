"""Installed prose helpers retain selective reuse through real suite recovery.

Git, helper ledgers, immutable artifacts and backup/loss/restore are real.
Reports are SCRIPTED; no native, provider or authoritative STE proof is claimed.
"""
import os
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

from test_prose_finalizer import Fixture, LONG, SHORT, git
from cf_workflows import admission, dk_pr_fix, recovery
from prfix.core import Ledger, canonical


class SelectiveProseRestore(Fixture):
    def setUp(self):
        super().setUp()
        self.ledger.close()
        temporary = tempfile.TemporaryDirectory(prefix='installed prose restore ')
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name) / 'home'
        self.namespace = self.home / recovery.SUITE_DIR / 'repositories' / ('0' * 32)
        self.namespace.mkdir(parents=True, mode=0o700)
        marker = self.namespace / dk_pr_fix.STATE_MARKER
        marker.write_bytes(canonical({'format': dk_pr_fix.STATE_FORMAT})); marker.chmod(0o600)
        self.enterContext(patch.dict(os.environ, CF_WORKFLOWS_STATE=str(self.namespace)))
        self.ledger = None
        self.replan()

    def rows(self):
        names = [row[0] for row in self.ledger.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {name: [tuple(row) for row in self.ledger.db.execute('SELECT * FROM ' + name + ' ORDER BY rowid')]
                for name in names}

    def _exercise(self, adapter):
        self.adapter = adapter
        self.request['options']['finalizers'] = [adapter]
        self.request['adapters'] = {adapter: admission.ENTRY_ADAPTERS[adapter]}
        self.write('code.py', '"""Document this module clearly."""\nvalue = 2\n')
        git(self.root, 'commit', '-qam', 'Document the module')
        self.pushed(); self.replan()
        claim = self.claim()
        protected = {name: (self.root / name).read_bytes() for name in ('code.py', 'logo.bin')}
        self.edit('docs/guide.md', LONG, SHORT)
        accepted = self.accept(claim, self.report(claim, [('docs/guide.md', SHORT)]))
        self.assertTrue(accepted['complete'], accepted)
        head = git(self.root, 'rev-parse', 'HEAD')
        end = self.ledger.deadline('original-prose', 300)
        self.ledger.reserve('original-prose', 'original-claim', 1)
        original = self.rows()
        self.ledger.close()
        backup = self.home.parent / 'backup'
        recovery.backup(self.home, backup); recovery.verify(backup)
        shutil.rmtree(self.home / recovery.SUITE_DIR)
        recovery.restore(backup, self.home)
        self.ledger = Ledger(self.root, self.plan['logical_run'], self.plan['pr']['url'])
        self.addCleanup(self.ledger.close)
        self.assertEqual(self.rows(), original)
        self.assertEqual(self.ledger.deadline('original-prose', 10000), end)
        self.assertEqual(self.ledger.reserve('original-prose', 'original-claim', 100), 1)
        reused = self.claim()
        self.assertFalse(reused['invoke'])
        self.assertEqual((reused['claim'], reused['report']), (claim['claim'], accepted['report']))
        self.assertEqual(git(self.root, 'rev-parse', 'HEAD'), head)
        self.edit('docs/guide.md', 'Tail paragraph that stays.',
                  'Tail paragraph that stays.\nA newly added note here.')
        git(self.root, 'commit', '-qam', 'Review fix')
        self.pushed(); self.replan()
        delta = self.claim()
        self.assertTrue(delta['invoke'])
        self.assertEqual(delta['task_input']['prose']['units']['code.py']['mode'], 'reused')
        unit = delta['task_input']['prose']['units']['docs/guide.md']
        self.assertEqual(unit['mode'], 'delta')
        lines = (self.root / 'docs/guide.md').read_text().splitlines()
        self.assertEqual([lines[number] for number in unit['changed']], ['A newly added note here.'])
        self.assertNotIn('-' + LONG, unit['patch'])
        for name, raw in protected.items():
            self.assertEqual((self.root / name).read_bytes(), raw)
        if adapter == 'asd-ste100':
            self.assertEqual(delta['task_input']['prose']['compliance'], 'not_claimed')

    def test_plain_english_restored_units_reuse_only_unchanged_work(self):
        self._exercise('plain-english')

    def test_ste100_restored_units_reuse_only_unchanged_work(self):
        self._exercise('asd-ste100')
