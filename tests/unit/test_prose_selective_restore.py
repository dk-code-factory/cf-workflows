"""Ordinary prose selective reuse after real suite backup, loss and restore.

Git, prose/acceptance SQLite and suite recovery are real. Session delivery and
engine maintenance use the existing SCRIPTED fixture ports. This does not prove
native execution, a host/provider, CF12/CF16, live cost or runtime qualification.
"""
from collections import Counter

from cf_workflows import acceptance, prose, recovery
from test_recovery import EngineAdapter, ProseRecovery, recover
import test_prose as original


class SelectiveProseRestore(ProseRecovery):
    test_accepted_pass_is_reused_after_restore = None

    def _exercise(self, entry, adapter):
        first = self.clean_up(entry, original.edit(original.GOOD, original.DOCSTRING))
        self.assertEqual(first['status'], 'complete', first)
        accepted_head = original.git(self.repo, 'rev-parse', 'HEAD')
        self.assertEqual(accepted_head, first['commit'])
        self.assertEqual(original.git(self.repo, 'rev-parse', 'HEAD^'), self.pr_head)
        guide = (self.repo / 'docs/guide.md').read_bytes()
        protected = {name: (self.repo / name).read_bytes()
                     for name in ('src/mod.py', 'README.md', 'assets/logo.bin')}
        passes = [dict(row) for row in self.prose_ledger.db.execute('SELECT * FROM passes ORDER BY seq')]
        units = [dict(row) for row in self.prose_ledger.db.execute('SELECT * FROM units ORDER BY seq')]
        self.assertEqual((len(passes), len(units)), (1, 2))
        self.assertEqual(passes[0]['state'], 'accepted')
        old_python = next(row for row in units if row['path'] == 'src/mod.py')
        original_claims = set(self.engine.claims)
        self.prose_ledger.close()
        self.acceptance.close()
        # Existing adapter really snapshots and loses its SCRIPTED engine state;
        # recover really deletes the suite tree and restores its SQLite backups.
        maintenance = EngineAdapter(self.engine)
        report = recover(self, self.base / 'state', maintenance)
        self.assertEqual(report['engine']['quarantined'], sorted(original_claims))
        self.assertEqual((maintenance.calls['backup'], maintenance.calls['bundle'],
                          maintenance.calls['restore']), (1, 1, 1))
        self.prose_ledger = prose.Ledger(prose.ledger_path(self.base / 'state', original.REPOSITORY))
        self.addCleanup(self.prose_ledger.close)
        self.acceptance = acceptance.Ledger(self.base / 'state' / recovery.SUITE_DIR / 'configuration.sqlite3')
        self.assertEqual([dict(row) for row in self.prose_ledger.db.execute('SELECT * FROM passes ORDER BY seq')], passes)
        self.assertEqual([dict(row) for row in self.prose_ledger.db.execute('SELECT * FROM units ORDER BY seq')], units)
        self.assertEqual(original.git(self.repo, 'rev-parse', 'HEAD'), accepted_head)
        reused = self.clean_up(entry)
        self.assertEqual((reused['status'], reused['units']),
                         ('reused', {'docs/guide.md': 'reused', 'src/mod.py': 'reused'}))
        self.assertEqual(self.fake.tasks, [])
        self.calls(capabilities=1)
        self.assertEqual(self.engine.sessions, Counter({adapter: 1}))

        before_note = 'It is the case that a new note was added.'
        after_note = 'A new note was added.'
        changed = guide.decode().replace('Tail paragraph', before_note + '\n\nTail paragraph')
        self.assertNotEqual(changed.encode(), guide)
        self.write('docs/guide.md', changed)
        original.git(self.repo, 'commit', '-qam', 'Add a later review note')
        changed_head = original.git(self.repo, 'rev-parse', 'HEAD')
        delta = self.clean_up(entry, original.edit(('docs/guide.md', before_note, after_note)))
        self.assertEqual((delta['status'], delta['units']),
                         ('complete', {'docs/guide.md': 'delta', 'src/mod.py': 'reused'}))
        [task] = self.fake.tasks
        [unit] = task['context']['units']
        self.assertEqual((unit['path'], unit['mode']), ('docs/guide.md', 'delta'))
        added = [line for line in unit['patch'].splitlines()
                 if line.startswith('+') and not line.startswith('+++')]
        self.assertEqual(added, ['+' + before_note, '+'])
        self.assertEqual(task['writes'], ['repository:docs/guide.md'])
        self.assertEqual(set(self.engine.claims) - original_claims, {task['claim']})
        self.assertEqual(self.engine.sessions, Counter({adapter: 2}))
        after_units = [dict(row) for row in self.prose_ledger.db.execute('SELECT * FROM units ORDER BY seq')]
        self.assertEqual(after_units[:2], units)  # Original accepted evidence is never rewritten.
        self.assertEqual(len(after_units), 3)
        self.assertEqual((after_units[-1]['path'], after_units[-1]['claim']), ('docs/guide.md', task['claim']))
        latest = self.prose_ledger.units(old_python['logical_run'], old_python['occurrence'])
        self.assertEqual(latest['src/mod.py'], old_python)
        self.assertEqual((self.repo / 'docs/guide.md').read_text(), changed.replace(before_note, after_note))
        for name, raw in protected.items():
            self.assertEqual((self.repo / name).read_bytes(), raw, name)
        final_head = original.git(self.repo, 'rev-parse', 'HEAD')
        self.assertEqual((final_head, original.git(self.repo, 'rev-parse', 'HEAD^')),
                         (delta['commit'], changed_head))
        self.assertEqual(original.git(self.repo, 'diff', '--name-only', changed_head, final_head), 'docs/guide.md')
        again = self.clean_up(entry)
        self.assertEqual((again['status'], again['units']),
                         ('reused', {'docs/guide.md': 'reused', 'src/mod.py': 'reused'}))
        self.assertEqual(self.fake.tasks, [])
        self.calls(capabilities=1)
        self.assertEqual(original.git(self.repo, 'rev-parse', 'HEAD'), final_head)
        self.assertEqual(self.engine.sessions, Counter({adapter: 2}))
        self.clean()
        if entry == 'dk-asd-ste100':
            for result in (first, reused, delta, again):
                self.assertEqual(result['compliance'], 'not_claimed')
                self.assertTrue(any('No authoritative ASD-STE100' in item
                                    for item in result['reference_verification_limits']))

    def test_plain_english_restored_units_reuse_only_unchanged_work(self):
        self._exercise('dk-plain-english', 'plain-english')

    def test_ste100_restored_units_reuse_only_unchanged_work(self):
        self._exercise('dk-asd-ste100', 'asd-ste100')
