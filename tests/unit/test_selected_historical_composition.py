"""Actual issue admission guards survive historical inverse composition."""
import hashlib
import json
from pathlib import Path
import subprocess
import unittest

from repository_issue_original_inverse import BACKEND, MANIFEST, original, restore_backend
import selected_current_continuation_inverse as continuation
from tests import current_main_aggregate_inverse as inverse


ROOT=Path(__file__).resolve().parents[2]


class HistoricalComposition(unittest.TestCase):
    def test_backend_composition_preserves_main_guards_and_exact_older_targets(self):
        witness = json.loads(MANIFEST.read_bytes())
        for name in sorted(BACKEND):
            with self.subTest(source=name):
                raw = (ROOT / name).read_bytes()
                row = witness['files'][name]
                current = witness['current_backend'][name]
                baseline = subprocess.check_output(
                    ['git', 'show', current['base_commit'] + ':' + name], cwd=ROOT)
                self.assertEqual(restore_backend(name, raw), baseline)
                self.assertEqual(restore_backend(name, baseline), baseline)
                before = subprocess.check_output(
                    ['git', 'show', witness['base'] + ':' + name], cwd=ROOT)
                self.assertEqual(hashlib.sha256(before).hexdigest(), row['before_sha256'])
                after = before
                for change in reversed(row['changes']):
                    older, newer = change['old'].encode(), change['new'].encode()
                    # The issue reconciler follows the older reply reconciler.
                    # Both share this return; the fixed whole-source digest
                    # authenticates the later issue occurrence.
                    occurrences = 2 if name.endswith('/prfix/publication.py') else 1
                    self.assertEqual(after.count(older), occurrences)
                    prefix, _, suffix = after.rpartition(older)
                    after = prefix + newer + suffix
                self.assertEqual(hashlib.sha256(after).hexdigest(), row['after_sha256'])
                self.assertEqual(restore_backend(name, after), before)
                self.assertEqual(restore_backend(name, before), before)
                changed = raw.replace(b'repository_issue', b'repository_other', 1)
                self.assertNotEqual(changed, raw)
                for injury in (changed, raw + b'\npass\n'):
                    with self.assertRaises(ValueError):
                        restore_backend(name, injury)

    def test_admission_composition_refuses_changed_new_guard_and_unrelated_statement(self):
        name='cf_workflows/admission.py'
        raw=(ROOT/name).read_bytes()
        baseline=subprocess.check_output(['git','show','1bc4375eff4e6a95fbe16172f355589fc6a52f6d:'+name],cwd=ROOT)
        self.assertEqual(original(self,name,raw),baseline)
        target=subprocess.check_output(['git','show',
            'f327e8fdb6c91e37f00fa2c43703ab6665d0680a:'+name],cwd=ROOT)
        row=json.loads(MANIFEST.read_bytes())['files'][name]
        old=target
        for change in reversed(row['changes']):
            self.assertEqual(old.count(change['old'].encode()),1)
            old=old.replace(change['old'].encode(),change['new'].encode(),1)
        self.assertEqual(hashlib.sha256(old).hexdigest(),row['after_sha256'])
        restored=original(self,name,old)
        self.assertEqual(restored,target)
        self.assertEqual(hashlib.sha256(restored).hexdigest(),
                         '7f8f4745286dc04a9085106c5c44f5013aa0cb528e043459bb74d228d114d1be')
        changed=raw.replace(b"if key == 'drafting' and isinstance(item, dict):",
                            b"if key == 'drafting':",1)
        self.assertNotEqual(changed,raw)
        for injury in (changed,raw+b'\npass\n'):
            with self.assertRaises(AssertionError):original(self,name,injury)

    def test_retained_audit_composition_refuses_changed_guard_and_unrelated_statement(self):
        name = 'cf_workflows/installed_selected_state.py'
        raw = (ROOT / name).read_bytes()
        changed = raw.replace(b'archive=False', b'archive=True', 1)
        self.assertNotEqual(changed, raw)
        for injury in (changed, raw + b'\npass\n'):
            with self.assertRaises(ValueError):
                inverse.restore('component', name, injury)

    def test_installed_issue_composition_preserves_main_and_exact_repository_owner(self):
        from installed_repository_issue_inverse import (
            ACTION, CURRENT, MANIFEST as installed_manifest, historical_source, restore_current, restore_owner)
        witness = json.loads(installed_manifest.read_bytes())
        for name in sorted(CURRENT):
            with self.subTest(current=name):
                raw = (ROOT / name).read_bytes()
                row = witness['current'][name]
                baseline = subprocess.check_output(
                    ['git', 'show', row['base_commit'] + ':' + name], cwd=ROOT)
                self.assertEqual(restore_current(name, raw), baseline)
                self.assertEqual(restore_current(name, baseline), baseline)
                for injury in (raw + b'\npass\n', raw.replace(b'dk-issue', b'dk-other', 1)):
                    self.assertNotEqual(injury, raw)
                    with self.assertRaises(ValueError):
                        restore_current(name, injury)
        expected = {
            'cf_workflows/installed_admission.py': 'b8fca9c54682d86da83315f2639bc2f6b24f61932ed7e61525c8f3df2fbf6a4a',
            'cf_workflows/installed_workflows.py': '6e61a903b5d98b49f6aaa46243e3b8b12c7af838e9a4908c2d2daf91e7be4e5f',
            ACTION: 'f5c98cbae2fec0c02c1622d2104d4bfd65d0e05f0894d50f336b04cfe7018d02',
        }
        for name, digest in expected.items():
            with self.subTest(owner=name):
                raw = historical_source(name)
                target = witness['historical'][name]['owner']['source'].encode()
                self.assertEqual(hashlib.sha256(target).hexdigest(), digest)
                self.assertEqual(restore_owner('repository', name, raw), target)
                self.assertEqual(restore_owner('repository', name, target), target)
                if name == ACTION:
                    # C2 retains this exact owner before its original backend inverse.
                    self.assertEqual(witness['historical'][name]['owner']['sha256'],
                                     json.loads(MANIFEST.read_bytes())['files'][name]['after_sha256'])
                    self.assertEqual(restore_backend(name, target), subprocess.check_output(
                        ['git', 'show', 'f327e8fdb6c91e37f00fa2c43703ab6665d0680a:' + name], cwd=ROOT))
                for injury in (raw + b'\npass\n', raw.replace(b'dk-issue', b'dk-other', 1)):
                    self.assertNotEqual(injury, raw)
                    with self.assertRaises(ValueError):
                        restore_owner('repository', name, injury)
        for owner, name in (('selected', ACTION), ('repository', 'foreign.py')):
            with self.assertRaises(ValueError):
                restore_owner(owner, name, b'')


    def test_original_installed_issue_family_rows_keep_exact_historical_relations(self):
        import tempfile
        from unittest.mock import patch
        import repository_issue_installed_archive as installed_archive
        archived = installed_archive.archive()
        foundation = json.loads(MANIFEST.read_bytes())
        self.assertFalse(foundation['files'].keys() & archived['files'].keys())
        metadata = {key: archived[key] for key in ('version', 'kind', 'commit', 'base')}
        self.assertEqual(metadata, {key: foundation[key] for key in metadata})
        original = {**metadata,
            'files': dict(sorted({**foundation['files'], **archived['files']}.items()))}
        source = (json.dumps(original, indent=2) + '\n').encode()
        self.assertEqual(hashlib.sha256(source).hexdigest(), installed_archive.SOURCE_WITNESS_SHA256)
        self.assertEqual(len(original['files']), 13)
        for name, row in archived['files'].items():
            with self.subTest(source=name):
                before = subprocess.check_output(
                    ['git', 'show', archived['base'] + ':' + name], cwd=ROOT)
                self.assertEqual(hashlib.sha256(before).hexdigest(), row['before_sha256'])
                after = before
                for change in reversed(row['changes']):
                    older, newer = change['old'].encode(), change['new'].encode()
                    self.assertEqual(after.count(older), 1)
                    after = after.replace(older, newer, 1)
                self.assertEqual(hashlib.sha256(after).hexdigest(), row['after_sha256'])
                self.assertEqual(installed_archive.restore(name, after), before)
                self.assertEqual(installed_archive.restore(name, before), before)
                reconstructed = after
                for change in row['changes']:
                    newer, older = change['new'].encode(), change['old'].encode()
                    self.assertEqual(reconstructed.count(newer), 1)
                    reconstructed = reconstructed.replace(newer, older, 1)
                self.assertEqual(reconstructed, before)
                injured = after.replace(row['changes'][0]['new'].encode(), b'changed original seam', 1)
                self.assertNotEqual(injured, after)
                for foreign in (injured, after + b'\npass\n'):
                    with self.assertRaises(ValueError):
                        installed_archive.restore(name, foreign)
                live = (ROOT / name).read_bytes()
                if live in (before, after):
                    # Equal bytes authenticate as the named historical document;
                    # no separate current-source designation is admitted.
                    self.assertEqual(installed_archive.restore(name, live), before)
                else:
                    with self.assertRaises(ValueError):
                        installed_archive.restore(name, live)
        for name, raw in (('foreign.py', b''), ('cf_workflows/drafting.py', 'foreign text')):
            with self.assertRaises(ValueError):
                installed_archive.restore(name, raw)
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / 'archive.json'
            changed = json.loads(installed_archive.MANIFEST.read_bytes())
            changed['commit'] = '0' * 40
            manifest.write_text(json.dumps(changed))
            with patch.object(installed_archive, 'MANIFEST', manifest):
                with self.assertRaisesRegex(ValueError, 'witness changed'):
                    installed_archive.archive()


    def test_installed_issue_archives_refuse_unadvertised_git_and_network_dependencies(self):
        import os
        from unittest.mock import patch
        unavailable = ('86b8c5cbd10c8923af13ae11e4c7f7e54b3c15f5',
                       '21126f91181a48e509e4b69374f77e2fb2818e66',
                       '9c08c7f4d1a83156dc53371acc241268f6ced2fa',
                       '2d932810449440e9210ef695e917a1968bde9bff')
        allowed = {'c00460f0e669e9af04dd62725b8005990327b9a4',
                   'f327e8fdb6c91e37f00fa2c43703ab6665d0680a'}
        check_output = subprocess.check_output
        refused, observed = [], []
        def local_source(arguments, *args, **kwargs):
            self.assertEqual(arguments[:2], ['git', 'show'])
            self.assertEqual(len(arguments), 3)
            reference = arguments[2].split(':', 1)[0]
            if reference in unavailable:
                refused.append(reference)
                raise AssertionError('unadvertised original Git object refused')
            self.assertIn(reference, allowed)
            observed.append(reference)
            return check_output(arguments, *args, **kwargs)
        with patch.object(subprocess, 'check_output', local_source), \
             patch.dict(os.environ, {'GIT_NO_LAZY_FETCH': '1', 'GIT_TERMINAL_PROMPT': '0',
                 'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'protocol.allow',
                 'GIT_CONFIG_VALUE_0': 'never'}), \
             patch('socket.create_connection', side_effect=AssertionError('network refused')):
            for reference in unavailable:
                with self.assertRaisesRegex(AssertionError, 'unadvertised original Git object refused'):
                    subprocess.check_output(['git', 'show', reference + ':cf_workflows/drafting.py'])
            self.test_installed_issue_composition_preserves_main_and_exact_repository_owner()
            self.test_original_installed_issue_family_rows_keep_exact_historical_relations()
        self.assertEqual(refused, list(unavailable))
        self.assertEqual(set(observed), allowed)


    def test_continuation_composition_refuses_changed_shared_guard_and_unrelated_statement(self):
        name='cf_workflows/workflows/dk-pr-fix/workflows/helpers/action.py'
        raw=(ROOT/name).read_bytes()
        changed=raw.replace(b'if "target" in plan:',b'if False:',1)
        self.assertNotEqual(changed,raw)
        for injury in (changed,raw+b'\npass\n'):
            with self.assertRaises(ValueError):continuation.restore(name,injury)



    def test_selected_owner_current_and_earlier_joins_are_closed_and_idempotent(self):
        import hashlib
        import json
        document=json.loads(continuation.JOIN.read_bytes())
        path=continuation.PREFIX+'action.py'
        raw=(ROOT/path).read_bytes()
        target=continuation.restore_current(path,raw)
        self.assertEqual(hashlib.sha256(target).hexdigest(),
            'c630f69a377e497c83634098a062cb6dda6e670c4b45030b063f8ca58b542bc5')
        self.assertEqual(continuation.restore_current(path,target),target)
        earlier=target
        for change in reversed(document['earlier_action_join']['changes']):
            older,newer=change['old'].encode(),change['new'].encode()
            self.assertEqual(earlier.count(older),1)
            earlier=earlier.replace(older,newer,1)
        self.assertEqual(hashlib.sha256(earlier).hexdigest(),
            'ee56660a2329d2780d01185fd460345f42bd72004dc877457d52512db0394d5e')
        self.assertEqual(continuation.restore_current(path,earlier),target)
        for foreign in ('cf_workflows/installed_admission.py',continuation.PREFIX+'prfix/capture.py'):
            with self.assertRaises(ValueError):continuation.restore_current(foreign,raw)
        with self.assertRaises(ValueError):continuation.restore_current(path,earlier+b'\npass\n')



    def test_selected_owner_join_refuses_modified_witness(self):
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'join.json'
            path.write_bytes(continuation.JOIN.read_bytes()+b' ')
            with patch.object(continuation,'JOIN',path),self.assertRaises(ValueError):
                continuation.restore_current(continuation.PREFIX+'action.py',b'')
