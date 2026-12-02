"""Deterministic already-produced dispatcher state recovery; no provider access."""
from collections import Counter
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import (admission, derived_package, dk_pr_fix, installed_recovery,
                          recovery, semantic, package)
from cf_workflows.installed_semantics import SemanticTransport
from cf_workflows.validator_binding import BindingError


class Engine:
    """Fail-closed original-session port with durable runs and invocation counts."""
    def __init__(self):
        self.calls = Counter()
        self.runs = {}
        self.lose = set()
        self.hidden = set()
        self.identity = 'b' * 64
        self.answer = None

    def package_identity(self, *, root):
        self.calls['package_identity'] += 1
        root = Path(root)
        files, directories = derived_package._files(root)
        raw = (root / 'plugin.yaml').read_bytes()
        descriptor = admission.load_json(raw) if raw.startswith(b'{') else package.parse_descriptor(raw)
        return {'digest': admission.digest({'files': {name: [mode, hashlib.sha256(data).hexdigest()]
            for name, (mode, data) in files.items()}, 'directories': directories}),
            'host_digest': '2' * 64, 'name': 'cf-workflows', 'version': '1.0.0',
            'engine_version': '0.2.5', 'skill': 'dk-config',
            'workflow': descriptor['skills'][0]['workflow']}

    def inspect_plan(self, *, session):
        self.calls['configured'] += 1
        return {'bound': True, 'selection_binding': 'actual-configured-runner',
                'selected_role': 'reader', 'selected_runtime': 'claude-sdk',
                'admitted': True, 'pending': False, 'identity': self.identity}

    def start_session(self, *, session):
        self.calls['start'] += 1
        key = session['correlation_key']
        self.runs[key] = {'run_id': 'run-' + key, 'session': copy.deepcopy(session)}
        if key in self.lose:
            raise OSError('original acknowledgement lost')
        return {'run_id': self.runs[key]['run_id']}

    def lookup_session(self, *, session):
        self.calls['lookup'] += 1
        key = session['correlation_key']
        found = key in self.runs and key not in self.hidden
        if found:
            assert self.runs[key]['session'] == session
        return {'found': found, 'retained': {'run_id': self.runs[key]['run_id']} if found else None}

    def read_gates(self, *, session, run_id):
        self.calls['gates'] += 1
        inputs = session['intent']['inputs']
        return {'version': 1, 'plan_identity': session['expected_identity'],
                'session': {'run_id': run_id, 'status': 'waiting'}, 'gates': [{
                    'gate_id': 'original-gate', 'origin_run_id': run_id, 'job_id': 'clarify',
                    'step_id': 'question', 'evidence_id': inputs['evidence_id'],
                    'prompt': inputs['prompt'], 'payload': inputs['payload'],
                    'state': 'accepted' if self.answer else 'pending', 'answer': self.answer}]}

    def __getattr__(self, name):
        raise AssertionError('unconfigured engine operation: ' + name)


class InstalledRecovery(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.home, self.backup = self.base / 'state-home', self.base / 'backup'
        self.source, self.workspace = self.base / 'installed', self.base / 'workspace'
        self.workspace.mkdir()
        self.source.mkdir()
        for name in ('host', 'skills/dk-config', 'workflows', 'empty'):
            (self.source / name).mkdir(parents=True, exist_ok=True)
        (self.source / 'plugin.yaml').write_text('schema-version: 1\nname: cf-workflows\nversion: 1.0.0\n'
            'engine-version: 0.2.5\nhosts: [codex, claude]\nskills:\n  - name: dk-config\n'
            '    path: skills/dk-config/SKILL.md\n    workflow: workflows/config.yml\n'
            '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
            'resources: [closure.json]\n')
        for name in (derived_package.TARGET, 'workflows/assess-validate.yml', 'workflows/assess-clarify.yml',
                     'workflows/config.yml', 'host/main.py', 'skills/dk-config/SKILL.md'):
            (self.source / name).write_text('original ' + name + '\n')
        (self.source / 'host/main.py').chmod(0o755)
        (self.source / 'host').chmod(0o750)
        (self.source / 'empty').chmod(0o711)
        dk_pr_fix.write_closure(self.source)
        self.engine = Engine()
        identity = self.engine.package_identity(root=str(self.source))
        self.context = {'version': 1, 'skill': 'dk-config', 'scope': {'version': 1, 'skill': 'dk-config',
            'request_id': 'original-request', 'workspace': str(self.workspace), 'original_root': str(self.source),
            'original_digest': identity['digest'], 'host_digest': '2' * 64, 'request_digest': '3' * 64}}
        self.key = installed_recovery.request_key(self.context['scope'])
        self.retained = self.home / 'cf-workflows/installed-sessions' / self.key
        self.pure = {'identity': 'a' * 64, 'selected_role': 'reader', 'selected_runtime': 'claude-sdk',
                     'admitted': True, 'pending': False}

    def port(self):
        return SemanticTransport(self.context, self.engine, roots={}, install=self.source, retained_root=self.retained)

    def send(self, correlation, purpose='validation', inputs=None):
        port = self.port()
        session, _ = port._semantic_session(inputs or {'assignment': {'original': True}}, correlation, purpose)
        return port._send(session, self.pure, 'application-1')

    def save(self):
        return recovery.backup(self.home, self.backup)

    def lose_restore(self):
        shutil.rmtree(self.home)
        return recovery.restore(self.backup, self.home)

    def contents(self, root):
        return {path.relative_to(root).as_posix(): (stat.S_IMODE(path.stat().st_mode),
                self.file_content(path) if path.is_file() else None)
                for path in root.rglob('*') if not path.name.endswith('.lock')}

    def file_content(self, path):
        if path.name == 'sessions.sqlite3':
            with sqlite3.connect(path) as database:
                return tuple(database.iterdump())
        return path.read_bytes()

    def test_partial_siblings_unknown_attempt_and_questions_reopen_without_effects(self):
        self.send('successful-sibling')
        self.engine.lose.add('uncertain-sibling')
        with self.assertRaises(semantic.SessionPending):
            self.send('uncertain-sibling')
        question = {'prompt': 'Choose exact proposal?', 'evidence_id': 'evidence-original',
                    'payload': {'request_id': 'application-1', 'assessment': {'unchanged': True}}}
        self.send('retained-question', 'clarification', question)
        before = self.contents(self.retained)
        manifest = self.save()
        self.assertEqual(manifest['format'], recovery.FORMAT)
        self.assertTrue(manifest['directories'])
        self.assertFalse(any(name.endswith('.lock') for name in manifest['files']))
        self.lose_restore()
        self.assertEqual(self.contents(self.retained), before)
        starts, configured = self.engine.calls['start'], self.engine.calls['configured']
        self.engine.hidden.add('uncertain-sibling')
        with self.assertRaises(semantic.SessionPending) as pending:
            self.send('uncertain-sibling')
        self.assertTrue(pending.exception.evidence['uncertain'])
        successful, run = self.send('successful-sibling')
        self.assertEqual(run['run_id'], 'run-successful-sibling')
        self.assertEqual(successful['expected_identity'], 'b' * 64)
        # Retained waiting question is read through the original immutable slot.
        gates = self.port().input_gates('application-1')
        self.assertEqual(gates[0]['gate_id'], 'original-gate')
        self.assertEqual(gates[0]['request']['payload'], question['payload']['assessment'])
        self.engine.answer = {'evidence_id': question['evidence_id'],
                              'answer_id': 'original-answer', 'value': {'selected': True}}
        answered = self.port().input_gates('application-1')
        self.assertEqual(answered[0]['answer']['answer_id'], 'original-answer')
        self.assertEqual((self.engine.calls['start'], self.engine.calls['configured']), (starts, configured))
        self.engine.hidden.clear()
        _, run = self.send('uncertain-sibling')
        self.assertEqual(run['run_id'], 'run-uncertain-sibling')
        self.assertEqual(self.engine.calls['start'], starts)

    def test_target_original_claim_reopens_after_lost_start(self):
        port = self.port()
        # Native target uses the same inherited reservation/start path; bypass
        # only definition/pure-evidence fixtures, keeping real target journaling.
        package_root, identity = derived_package.stage(self.context, self.engine, self.retained)
        port._derived = (package_root, identity)
        port._binding = {'fixed': True}
        task = {'skill': 'cf-workflows:dk-config', 'mode': 'explain', 'provider': admission.CLAUDE_PROVIDER,
                'claim': 'target-claim'}
        report = {**self.pure}
        self.engine.lose.add('target-claim')
        with patch.object(SemanticTransport, '_pure', return_value=(report, {'fixed': True})), \
             patch('cf_workflows.installed_sessions.configuration_binding.check_definition'), \
             patch('cf_workflows.installed_sessions.configuration_binding.session_inputs', return_value={'exact': True}), \
             patch.object(SemanticTransport, '_result', return_value={'original': True}):
            with self.assertRaises(semantic.SessionPending):
                port.native_session(task)
            self.save()
            self.lose_restore()
            reopened = self.port()
            reopened._binding = {'fixed': True}
            self.assertEqual(reopened.native_session(task), {'original': True})
        self.assertEqual(self.engine.calls['start'], 1)
        self.assertEqual(self.engine.calls['configured'], 1)
        self.assertEqual(self.engine.calls['lookup'], 1)

    def test_receipt_before_rename_and_missing_tree_survive_as_holds(self):
        for interrupted in (False, True):
            with self.subTest(interrupted=interrupted):
                if self.home.exists():
                    shutil.rmtree(self.home)
                if self.backup.exists():
                    shutil.rmtree(self.backup)
                if interrupted:
                    with patch('cf_workflows.derived_package.os.rename', side_effect=OSError('interrupted rename')):
                        with self.assertRaises(OSError):
                            derived_package.stage(self.context, self.engine, self.retained)
                else:
                    derived_package.stage(self.context, self.engine, self.retained)
                    for path in (self.retained / 'packages').iterdir():
                        if path.is_dir():
                            shutil.rmtree(path)
                self.save()
                restored = self.lose_restore()
                self.assertEqual(set(restored['installed_packages'].values()), {'missing'})
                before = self.engine.calls.copy()
                with self.assertRaisesRegex(ValueError, 'original derived package is missing'):
                    derived_package.stage(self.context, self.engine, self.retained)
                self.assertEqual(self.engine.calls, before)
                self.assertTrue(list((self.retained / 'packages').glob('*.json')))
                self.assertFalse(any(path.is_dir() for path in (self.retained / 'packages').iterdir()))

    def test_changed_scope_controls_and_source_never_replace_original(self):
        self.send('one')
        self.save()
        self.lose_restore()
        before = self.engine.calls.copy()
        context = copy.deepcopy(self.context)
        context['scope']['request_digest'] = 'e' * 64
        port = SemanticTransport(context, self.engine, roots={}, install=self.source, retained_root=self.retained)
        with self.assertRaises(BindingError):
            port.check_enclosing_scope(reserve=True)
        with self.assertRaises(BindingError):
            self.send('one', inputs={'assignment': {'changed_model_or_resource': True}})
        changed = {**self.pure, 'identity': 'e' * 64}
        port = self.port()
        session, _ = port._semantic_session({'assignment': {'original': True}}, 'one', 'validation')
        with self.assertRaises(BindingError):
            port._send(session, changed, 'application-1')
        (self.source / 'host/main.py').write_text('replacement source')
        # Original retained bytes are used even after source resources change.
        self.send('one')
        self.assertEqual(self.engine.calls['start'], before['start'])
        self.assertEqual(self.engine.calls['configured'], before['configured'])

    def test_changed_package_mode_restores_exactly_and_engine_keeps_original_identity_hold(self):
        self.send('one')
        package_root = next(path for path in (self.retained / 'packages').iterdir() if path.is_dir())
        (package_root / 'host/main.py').chmod(0o644)
        self.save()
        self.lose_restore()
        self.assertEqual(stat.S_IMODE((package_root / 'host/main.py').stat().st_mode), 0o644)
        before = self.engine.calls.copy()
        with self.assertRaisesRegex(ValueError, 'differs from its retained identity'):
            self.send('one')
        self.assertEqual(self.engine.calls['start'], before['start'])
        self.assertEqual(self.engine.calls['configured'], before['configured'])

    def test_active_lock_and_explicit_staging_boundaries(self):
        self.send('one')
        lock = self.retained / 'semantic/index.lock'
        with lock.open('rb') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(recovery.RecoveryError, 'stop installed dispatcher'):
                self.save()
        staging = self.retained / 'packages/.package-abandoned/nested'
        staging.mkdir(parents=True)
        (staging / 'foreign.sqlite3').write_bytes(b'incomplete package')
        (self.retained / '.pending-abandoned').write_bytes(b'incomplete guard')
        manifest = self.save()
        self.assertFalse(any('.package-' in name or '.pending-' in name for name in manifest['files']))
        self.lose_restore()
        self.assertFalse((self.retained / 'packages/.package-abandoned').exists())
        self.assertFalse((self.retained / '.pending-abandoned').exists())

    def test_foreign_records_schema_paths_links_and_modes_refuse_before_backup(self):
        self.send('one')
        pristine = self.base / 'pristine'
        shutil.copytree(self.home, pristine)
        database = self.retained / 'semantic/sessions.sqlite3'
        receipt = next((self.retained / 'packages').glob('*.json'))
        package_root = self.retained / 'packages' / receipt.stem
        def sql(statement):
            with sqlite3.connect(database) as connection:
                connection.execute(statement)
        def script(statement):
            with sqlite3.connect(database) as connection:
                connection.executescript(statement)
        def edit(path, change):
            value = json.loads(path.read_bytes())
            change(value)
            path.write_text(json.dumps(value))
        mutations = {
            'unsupported_version': lambda: sql('PRAGMA user_version=2'),
            'weaker_schema': lambda: script('ALTER TABLE session_slots RENAME TO old_slots; '
                'CREATE TABLE session_slots (sequence INTEGER PRIMARY KEY, correlation TEXT NOT NULL, content TEXT NOT NULL); '
                'INSERT INTO session_slots SELECT * FROM old_slots; DROP TABLE old_slots;'),
            'foreign_table': lambda: sql('CREATE TABLE foreign_state(value TEXT)'),
            'foreign_trigger': lambda: sql('CREATE TRIGGER bad AFTER INSERT ON session_slots BEGIN SELECT 1; END'),
            'invalid_slot': lambda: sql("UPDATE session_slots SET content='{}'"),
            'wrong_sequence': lambda: sql('UPDATE session_slots SET sequence=4'),
            'wrong_scope': lambda: edit(self.retained / 'outer-request.json', lambda v: v['scope'].update(request_digest='f'*64)),
            'unsupported_receipt': lambda: edit(receipt, lambda v: v.update(schema_version=True)),
            'foreign_package': lambda: edit(receipt, lambda v: v['identity'].update(name='foreign')),
            'malicious_package_path': lambda: ((package_root / '..\\escape').write_text('malicious'),
                                                dk_pr_fix.write_closure(package_root)),
            'foreign_closure': lambda: edit(package_root / 'closure.json', lambda v: v.update(suite='foreign')),
            'foreign_derived_location': lambda: sql("UPDATE session_slots SET content=replace(content, '" + str(self.home) + "', '/foreign')"),
            'malicious_workflow': lambda: edit(receipt, lambda v: v['identity'].update(workflow='../../foreign')),
            'foreign_package_file': lambda: (package_root / 'foreign').write_text('foreign'),
            'changed_package_bytes': lambda: (package_root / 'host/main.py').write_text('changed'),
            'unsafe_file_mode': lambda: (package_root / 'host/main.py').chmod(0o4755),
            'unsafe_directory_mode': lambda: (package_root / 'host').chmod(0o2750),
            'linked_package': lambda: (package_root / 'linked').symlink_to(self.source),
            'hardlink': lambda: os.link(package_root / 'host/main.py', package_root / 'alias'),
            'linked_lock': lambda: ((self.retained / 'outer-request.lock').unlink(),
                                   (self.retained / 'outer-request.lock').symlink_to(self.source / 'host/main.py')),
            'foreign_lock': lambda: (self.retained / 'outer-request.lock').write_text('foreign'),
            'wal': lambda: Path(str(database) + '-wal').write_bytes(b'foreign'),
            'unknown_directory': lambda: (self.retained / 'foreign').mkdir(),
        }
        before = self.engine.calls.copy()
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                shutil.rmtree(self.home)
                shutil.copytree(pristine, self.home)
                mutate()
                with self.assertRaises(recovery.RecoveryError):
                    self.save()
                self.assertFalse(self.backup.exists())
                self.assertEqual(self.engine.calls, before)

    def test_readonly_package_modes_do_not_prevent_staging_or_publication_rollback(self):
        (self.source / 'host').chmod(0o555)
        self.context['scope']['original_digest'] = self.engine.package_identity(root=str(self.source))['digest']
        self.send('one')
        class Maintenance:
            def status(self):
                return {'controller': 'stopped', 'version': 'fixture'}
            def backup(self, path):
                Path(path).write_bytes(b'original database')
            def bundle(self, path):
                Path(path).write_bytes(b'original bundle')
            def retained(self, bundle):
                return set()
            def restore(self, database, bundle):
                raise OSError('engine restore interrupted')
        maintenance = Maintenance()
        recovery.backup(self.home, self.backup, engine=maintenance)
        recovery._discard_tree(self.home)
        before = self.engine.calls.copy()
        with patch('cf_workflows.recovery.os.rename', side_effect=OSError('publication interrupted')):
            with self.assertRaisesRegex(OSError, 'publication interrupted'):
                recovery.restore(self.backup, self.home, engine=maintenance)
        self.assertFalse((self.home / 'cf-workflows').exists())
        self.assertFalse(list(self.home.glob('.cf-workflows-restore-*')))
        with self.assertRaisesRegex(OSError, 'engine restore interrupted'):
            recovery.restore(self.backup, self.home, engine=maintenance)
        self.assertFalse((self.home / 'cf-workflows').exists())
        self.assertFalse(list(self.home.glob('.cf-workflows-restore-*')))
        self.assertEqual(self.engine.calls, before)

    def test_v2_library_backups_remain_readable_but_cannot_admit_installed_state(self):
        manifest = self.save()
        manifest['format'] = recovery.PREVIOUS_FORMAT
        del manifest['directories']
        (self.backup / 'manifest.json').write_text(json.dumps(manifest))
        self.assertEqual(recovery.verify(self.backup)['format'], recovery.PREVIOUS_FORMAT)
        recovery.restore(self.backup, self.base / 'old-format-target')
        shutil.rmtree(self.backup)
        self.send('one')
        manifest = self.save()
        manifest['format'] = recovery.PREVIOUS_FORMAT
        del manifest['directories']
        (self.backup / 'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaisesRegex(recovery.RecoveryError, 'older backup format'):
            recovery.verify(self.backup)

    def test_archive_tampering_refuses_before_any_restore_publication(self):
        self.send('one')
        self.save()
        package_name = next(name for name, value in json.loads((self.backup / 'manifest.json').read_bytes())['files'].items()
                            if value['file'] == 'installed_package' and name.endswith('host/main.py'))
        original = (self.backup / 'state' / package_name).read_bytes()
        (self.backup / 'state' / package_name).write_text('tampered')
        target = self.base / 'restore-target'
        before = self.engine.calls.copy()
        with self.assertRaises(recovery.RecoveryError):
            recovery.restore(self.backup, target)
        self.assertFalse(target.exists())
        (self.backup / 'state' / package_name).write_bytes(original)
        manifest_path = self.backup / 'manifest.json'
        manifest = json.loads(manifest_path.read_bytes())
        for modes in ({'../../escape': 0o700}, {next(iter(manifest['directories'])): 0o4700}):
            with self.subTest(modes=modes):
                changed = {**manifest, 'directories': modes}
                manifest_path.write_text(json.dumps(changed))
                with self.assertRaises(recovery.RecoveryError):
                    recovery.restore(self.backup, target)
                self.assertFalse(target.exists())
        self.assertEqual(self.engine.calls, before)


if __name__ == '__main__':
    unittest.main()
