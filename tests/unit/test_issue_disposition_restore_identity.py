"""Real backup/restore with inode reuse modeled only at disposition admission."""
import copy
import unittest
from unittest.mock import patch

from test_issue_disposition import FinalizedDisposition
from prfix import issue_disposition as disposal, runtime_controls as runtime
from prfix.core import artifact, digest, read_artifact


class RestoredDispositionIdentity(unittest.TestCase):
    def restored_case(self, inspect):
        # Keep the original real backup/restore, _scratch authority, immutable
        # intent, removal and exact reentry assertions. Only the private
        # predicate's expected physical identity models allowed inode reuse.
        name = 'test_pending_intent_restores_under_append_only_authority_then_disposes_without_reminting'
        case = FinalizedDisposition(name)
        self.addCleanup(case.doCleanups)
        case.setUp()
        original = disposal._files_for_current
        visits = []

        def equal_identity(root, ledger, owner, owner_ref, intent_ref, intent, scope):
            tip = disposal._restored(root, ledger, owner, intent['marker_reference'], intent['marker'], scope[0].parent.parent)
            if tip is None or tip[0] == intent['restore_tip']:
                return original(root, ledger, owner, owner_ref, intent_ref, intent, scope)
            visits.append(tip[0])
            modeled = copy.deepcopy(intent)
            modeled['physical_marker'] = copy.deepcopy(scope[4])
            self.assertEqual(modeled['physical_marker'], scope[4])
            self.assertNotEqual(modeled['restore_tip'], tip[0])
            self.assertEqual(read_artifact(root, intent_ref), intent)
            result = inspect(original, root, ledger, owner, owner_ref, intent_ref, modeled, scope, tip)
            self.assertEqual(read_artifact(root, intent_ref), intent)
            self.assertEqual(read_artifact(root, intent['marker_reference']), intent['marker'])
            return result

        with patch.object(disposal, '_files_for_current', side_effect=equal_identity):
            getattr(case, name)()
        self.assertEqual(len(visits), 1)

    def test_new_tip_with_equal_identity_appends_once_without_rewriting_original_intent(self):
        def inspect(original, root, ledger, owner, owner_ref, intent_ref, intent, scope, tip):
            self.assertFalse(ledger.db.execute('SELECT 1 FROM operations WHERE kind=?', (disposal._RESTORE,)).fetchone())
            files = original(root, ledger, owner, owner_ref, intent_ref, intent, scope)
            [row] = ledger.db.execute('SELECT * FROM operations WHERE kind=?', (disposal._RESTORE,)).fetchall()
            value = read_artifact(root, row['result'])
            self.assertEqual(value, {'version': 1, 'kind': disposal._RESTORE, 'intent': intent_ref,
                'previous': intent['restore_tip'], 'restore_tip': tip[0], 'physical_marker': scope[4], 'files': files})
            self.assertEqual(row['input'], digest(value))
            self.assertEqual(row['id'], digest([disposal._RESTORE, digest(value)]))
            self.assertEqual(row['state'], 'complete')
            # Reentry consumes the append-only binding without a second row.
            self.assertEqual(original(root, ledger, owner, owner_ref, intent_ref, intent, scope), files)
            self.assertEqual(ledger.db.execute('SELECT count(*) FROM operations WHERE kind=?', (disposal._RESTORE,)).fetchone()[0], 1)
            return files
        self.restored_case(inspect)

    def test_equal_identity_still_refuses_invalid_authority_and_changed_files(self):
        def inspect(original, root, ledger, owner, owner_ref, intent_ref, intent, scope, tip):
            def replace_tip(proof):
                reference = artifact(root, proof)
                ledger.db.execute('UPDATE operations SET id=?,input=?,result=? WHERE kind=? AND result=?',
                    (disposal.restore.operation(digest(owner), proof), digest(proof), reference, disposal.restore.KIND, tip[0]))

            for bad in ('missing-tip', 'foreign-owner', 'missing-predecessor', 'rollback',
                        'missing-prepared-intent', 'changed-file', 'changed-physical-without-new-tip'):
                with self.subTest(authority=bad):
                    before = [tuple(row) for row in ledger.db.execute('SELECT * FROM operations ORDER BY rowid')]
                    ledger.db.execute('SAVEPOINT invalid_restore')
                    candidate = copy.deepcopy(intent)
                    assessment = scope[0] / 'issue.alignment.sqlite'
                    contents = assessment.read_bytes()
                    try:
                        if bad == 'missing-tip':
                            ledger.db.execute('DELETE FROM operations WHERE kind=?', (disposal.restore.KIND,))
                            # A missing latest tip must also refuse when the
                            # saved intent already names a previous authority.
                            candidate['restore_tip'] = tip[0]
                        elif bad in ('foreign-owner', 'missing-predecessor', 'missing-prepared-intent'):
                            proof = copy.deepcopy(tip[1])
                            if bad == 'foreign-owner':
                                proof['owner'] = 'artifacts/' + 'f' * 64 + '.json'
                            elif bad == 'missing-predecessor':
                                proof['previous'] = 'artifacts/' + 'f' * 64 + '.json'
                            else:
                                backup = read_artifact(root, proof['backup'])
                                del backup['files']['mounted/' + owner['provenance']['workspace_digest'] + '/' + intent_ref]
                                proof['backup'] = artifact(root, backup)
                            replace_tip(proof)
                        elif bad == 'rollback':
                            candidate['restore_tip'] = 'artifacts/' + 'f' * 64 + '.json'
                        elif bad == 'changed-file':
                            assessment.write_bytes(contents + b'changed')
                        else:
                            candidate['physical_marker']['directory'][1] += 1
                            candidate['restore_tip'] = tip[0]
                        with self.assertRaises((runtime.RuntimeUnavailable, ValueError)):
                            original(root, ledger, owner, owner_ref, intent_ref, candidate, scope)
                        self.assertFalse(ledger.db.execute('SELECT 1 FROM operations WHERE kind=?', (disposal._RESTORE,)).fetchone())
                    finally:
                        if assessment.read_bytes() != contents:
                            assessment.write_bytes(contents)
                        ledger.db.execute('ROLLBACK TO invalid_restore')
                        ledger.db.execute('RELEASE invalid_restore')
                    self.assertEqual([tuple(row) for row in ledger.db.execute('SELECT * FROM operations ORDER BY rowid')], before)
            return original(root, ledger, owner, owner_ref, intent_ref, intent, scope)
        self.restored_case(inspect)
