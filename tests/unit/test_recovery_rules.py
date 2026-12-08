"""Recovery classification, manifest, archive and value rules over literal records and narrow readers."""
import copy
import hashlib
import io
import json
from pathlib import Path
import tarfile
import unittest
from unittest.mock import Mock, patch

from cf_workflows import admission, dk_pr_fix, recovery

NAMESPACE = 'repositories/' + '0' * 32 + '/'
MOUNTED = 'mounted/' + '1' * 64 + '/'
ORIGIN = '2' * 32
ASSET = '3' * 64


def member(name, data=None, *, directory=False, link=None, mode=0o444):
    item = tarfile.TarInfo(name)
    item.mode = mode
    if directory:
        item.type = tarfile.DIRTYPE
    elif link is not None:
        item.type, item.linkname = tarfile.SYMTYPE, link
    else:
        item.size = len(data or b'')
    return item, data


class Archive:
    """The archive-member read port; no extraction or filesystem access."""
    def __init__(self, entries):
        self.entries = entries

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def __iter__(self):
        return (item for item, data in self.entries)

    def extractfile(self, item):
        return io.BytesIO(next(data for known, data in self.entries if known is item))


def asset_entries(*, versioned=False, owner=True):
    data = b'print("helper")\n'
    record = {'path': 'helpers/action.py', 'mode': 0o644 if versioned else 0o444,
              'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
    manifest = {'origin_run_id': ORIGIN, 'id': ASSET,
                'entries' if versioned else 'files': [{**record, **({'kind': 'file'} if versioned else {})}]}
    if versioned:
        manifest['version'] = 1
    prefix = f'assets/{ORIGIN}/{ASSET}/'
    entries = [member(prefix + 'bundle.json', json.dumps(manifest).encode()),
               member(prefix + 'files/helpers/action.py', data)]
    if owner:
        entries.append(member(prefix + 'owner.json', b'{}', mode=0o600))
    return entries, manifest


def backup_manifest():
    return {'format': recovery.FORMAT, 'suite': admission.SUITE, 'installation': {},
            'engine': None, 'configuration': None, 'stores': {}, 'files': {}, 'directories': {}}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('recovery rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)


class ClassificationRules(RuleCase):
    def test_paths_classify_exact_suite_namespaces_and_ignore_only_transient_state(self):
        for path, expected in (
            ('configuration.sqlite3', ('store', 'configuration')),
            ('prose/' + 'a' * 32 + '.sqlite3', ('store', 'prose')),
            (NAMESPACE + 'runs/' + 'a' * 64 + '.sqlite', ('store', 'run')),
            (MOUNTED + 'runs/' + 'a' * 64 + '.split-operations.sqlite', ('store', 'split_operations')),
            (NAMESPACE + dk_pr_fix.STATE_MARKER, ('file', 'marker')),
            (NAMESPACE + 'artifacts/' + 'a' * 64 + '.json', ('file', 'artifact')),
            (NAMESPACE + 'requests/' + 'a' * 64 + '.json', ('file', 'request')),
            (NAMESPACE + 'specializations/.specializing-1/a.sqlite-wal', ('skipped', None)),
            (NAMESPACE + '.staged-write', ('skipped', None)),
            ('configuration.sqlite3-wal', ('skipped', None)),
            ('upgrades/old/manifest.json', ('skipped', None)),
        ):
            with self.subTest(path=path):
                self.assertEqual(recovery.classify(path), expected)
        for path in (NAMESPACE + '.pr-fix-state/state.json', NAMESPACE + 'dk-workflows/settings.json',
                     NAMESPACE + 'transcript.md', '../configuration.sqlite3',
                     'repositories/invalid/artifacts/' + 'a' * 64 + '.json'):
            with self.subTest(path=path), self.assertRaisesRegex(recovery.RecoveryError, 'not retained cf-workflows state'):
                recovery.classify(path)

    def test_saved_configuration_requires_exact_suite_kind_and_schema(self):
        document = {'suite': 'cf-workflows', 'kind': 'configuration', 'schema_version': 1,
                    'scopes': [], 'resources': [], 'revision': 'rev-1'}
        self.assertEqual(recovery._check_configuration(admission.canonical(document)), document)
        for data, message in (
            (b'invalid json', 'unreadable saved configuration'),
            (b'[]', 'settings are never imported'),
            (admission.canonical({'version': '5.17.0', 'settings': {}}), 'settings are never imported'),
            (admission.canonical({**document, 'suite': 'dk-workflows'}), 'settings are never imported'),
            (admission.canonical({**document, 'schema_version': 2}), 'unsupported configuration schema'),
        ):
            with self.subTest(data=data), self.assertRaisesRegex(recovery.RecoveryError, message):
                recovery._check_configuration(data)

    def test_content_addressed_files_markers_and_receipts_match_their_literal_bytes(self):
        body = b'{"accepted":true}'
        digest = hashlib.sha256(body).hexdigest()
        # The streaming hash reader supplies bytes, while check_file compares the actual name.
        with patch.object(recovery, '_sha256', return_value=digest):
            recovery.check_file(Path('/unit/artifacts') / (digest + '.json'), 'artifact')
            with self.assertRaisesRegex(recovery.RecoveryError, 'differs from its name'):
                recovery.check_file(Path('/unit/artifacts') / ('0' * 64 + '.json'), 'artifact')
        marker = Path('/unit') / dk_pr_fix.STATE_MARKER
        with patch.object(Path, 'read_bytes', return_value=admission.canonical({'format': dk_pr_fix.STATE_FORMAT})):
            recovery.check_file(marker, 'marker')
        with patch.object(Path, 'read_bytes', return_value=b'wrong owner'), \
                self.assertRaisesRegex(recovery.RecoveryError, 'ownership marker differs'):
            recovery.check_file(marker, 'marker')
        receipt = Path('/unit/specializations') / (digest + '.retained')
        with patch.object(Path, 'read_text', return_value=digest):
            recovery.check_file(receipt, 'specialization_receipt')
        with patch.object(Path, 'read_text', return_value='different'), \
                self.assertRaisesRegex(recovery.RecoveryError, 'receipt differs'):
            recovery.check_file(receipt, 'specialization_receipt')


class ArchiveRules(RuleCase):
    def test_only_safe_engine_members_and_workspace_links_are_accepted(self):
        allowed = [member('manifest.json', b'{}'), member('state.db', b'database'),
                   member('assets', directory=True), member('workspaces/w/tree', directory=True),
                   member('workspaces/w/current', link='tree')]
        self.assertEqual(list(recovery._members([item for item, _ in allowed])), [item for item, _ in allowed])
        for item, message in (
            (member('secrets/token', b'private')[0], 'not an engine recovery bundle entry'),
            (member('invocations/../../escape', b'x')[0], 'not an engine recovery bundle entry'),
            (member('/assets/file', b'x')[0], 'not an engine recovery bundle entry'),
            (member('assets//file', b'x')[0], 'not an engine recovery bundle entry'),
            (member('assets\\file', b'x')[0], 'not an engine recovery bundle entry'),
            (member('state.db', directory=True)[0], 'not an engine recovery bundle entry'),
            (member('providers/auth', link='/etc/passwd')[0], 'not a file or directory'),
            (member('workspaces/w/escape', link='../../assets')[0], 'leaves its workspaces tree'),
            (member('workspaces/w/escape', link='/old/workspaces/w/tree')[0], 'leaves its workspaces tree'),
        ):
            with self.subTest(name=item.name), self.assertRaisesRegex(recovery.RecoveryError, message):
                list(recovery._members([item]))
        with self.assertRaisesRegex(recovery.RecoveryError, 'duplicate engine bundle entry'):
            list(recovery._members([allowed[0][0], allowed[0][0]]))

    def test_implied_parents_are_ordered_and_an_existing_file_cannot_be_a_parent(self):
        item = member('workspaces/w/tree/file.py', b'x')[0]
        self.assertEqual(recovery._bundle_parents([item]), ['workspaces', 'workspaces/w', 'workspaces/w/tree'])
        with self.assertRaisesRegex(recovery.RecoveryError, 'parent is not a directory'):
            recovery._bundle_parents([member('workspaces/w', b'file')[0], item])

    def assets(self, entries):
        with patch.object(recovery.tarfile, 'open', return_value=Archive(entries)) as reader:
            result = recovery.bundle_assets('/unit/bundle.tar.gz')
        reader.assert_called_once_with('/unit/bundle.tar.gz', 'r:gz')
        return result

    def test_historical_and_versioned_asset_entries_preserve_exact_helper_identity(self):
        for versioned in (False, True):
            entries, manifest = asset_entries(versioned=versioned)
            with self.subTest(versioned=versioned):
                result = self.assets(entries)
                expected = {f'{ORIGIN}/{ASSET}': {'helpers/action.py': hashlib.sha256(b'print("helper")\n').hexdigest()}}
                self.assertEqual(result, expected)
                engine = object.__new__(recovery.Engine)
                with patch.object(recovery.tarfile, 'open', return_value=Archive(entries)):
                    self.assertEqual(engine.retained('/unit/bundle.tar.gz'),
                                     {admission.digest({'action.py': expected[f'{ORIGIN}/{ASSET}']['helpers/action.py']})})
        self.assertEqual(self.assets([]), {})
        self.assertIsNone(recovery.helper_digest({'agents/leaf.yaml': 'a' * 64}))
        self.assertEqual(recovery.helper_digest({'helpers/a.py': 'a' * 64,
                                                 'helpers/__pycache__/a.pyc': 'b' * 64, 'agents/leaf.yaml': 'c' * 64}),
                         admission.digest({'a.py': 'a' * 64}))

    def test_tampered_missing_foreign_mode_and_unowned_asset_entries_reject(self):
        entries, manifest = asset_entries()
        cases = []
        changed = copy.deepcopy(entries)
        changed[1] = member(entries[1][0].name, b'evil')
        cases.append((changed, 'differ from their manifest'))
        cases.append((entries + [member(f'assets/{ORIGIN}/{ASSET}/files/helpers/extra.py', b'x')], 'differ from their manifest'))
        cases.append(([entries[1]], 'no bundle.json'))
        cases.append(([member('assets/loose.py', b'x')], 'outside a retained tree'))
        changed = copy.deepcopy(entries)
        changed[1][0].mode = 0o644
        cases.append((changed, 'differ from their manifest'))
        cases.append((asset_entries(versioned=True, owner=False)[0], 'no owner.json'))
        for supplied, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(recovery.RecoveryError, message):
                self.assets(supplied)
        for changed, message in (
            ({**manifest, 'origin_run_id': '9' * 32}, 'names another tree'),
            ({**manifest, 'files': None}, 'lists no files'),
            ({**manifest, 'files': [{'kind': 'socket'}]}, 'unsupported retained asset entry'),
            ({**manifest, 'files': [{**manifest['files'][0], 'sha256': 'bad'}]}, 'invalid retained asset file entry'),
        ):
            supplied = [member(entries[0][0].name, admission.canonical(changed)), *entries[1:]]
            with self.subTest(message=message), self.assertRaisesRegex(recovery.RecoveryError, message):
                self.assets(supplied)
        with self.assertRaisesRegex(recovery.RecoveryError, 'unreadable retained asset manifest'):
            self.assets([member(entries[0][0].name, b'invalid'), *entries[1:]])
        with patch.object(recovery.tarfile, 'open', side_effect=tarfile.ReadError('bad gzip')), \
                self.assertRaisesRegex(recovery.RecoveryError, 'unreadable engine bundle'):
            recovery.bundle_assets('/unit/bundle.tar.gz')


class StoreSchemaRules(RuleCase):
    def database(self, *, version=1, suite='cf-workflows', tables=None, integrity=None, foreign_keys=()):
        tables = list(recovery.STORES['configuration']['tables']) if tables is None else tables
        db = Mock(spec=['execute', 'close'])
        def execute(query):
            if query == 'PRAGMA integrity_check':
                return Mock(fetchall=lambda: [('ok',)] if integrity is None else integrity)
            if query == 'PRAGMA foreign_key_check':
                return Mock(fetchall=lambda: list(foreign_keys))
            if query == 'PRAGMA user_version':
                return Mock(fetchone=lambda: (version,))
            if query.startswith('SELECT name FROM sqlite_master'):
                return [(table,) for table in tables]
            if query == 'SELECT key, value FROM meta':
                return Mock(fetchall=lambda: [('suite', suite), ('kind', 'configuration_state')])
            raise AssertionError('unexpected schema read: ' + query)
        db.execute.side_effect = execute
        return db

    def test_integrity_identity_table_purpose_and_version_fail_closed(self):
        for changes, message in (
            ({'integrity': [('corrupt',)]}, 'fails its integrity check'),
            ({'foreign_keys': [('broken',)]}, 'fails its foreign key check'),
            ({'tables': [*recovery.STORES['configuration']['tables'], 'transcripts']}, 'unjustified retained table'),
            ({'suite': 'dk-workflows'}, 'not a cf-workflows configuration_state store'),
            ({'version': 2}, 'newer than this release'),
            ({'version': 0}, 'unsupported schema version'),
        ):
            db = self.database(**changes)
            with self.subTest(changes=changes), patch.object(recovery, '_connect', return_value=db), \
                    self.assertRaisesRegex(recovery.RecoveryError, message):
                recovery.check_store(Path('/unit/configuration.sqlite3'), 'configuration')
            db.close.assert_called_once_with()
        db = self.database()
        with patch.object(recovery, '_connect', return_value=db):
            self.assertEqual(recovery.check_store(Path('/unit/configuration.sqlite3'), 'configuration'), 1)
        db.close.assert_called_once_with()


class ManifestRules(RuleCase):
    def verify(self, manifest, found=None):
        found = {'stores': {}, 'files': {}, 'directories': {}, 'skipped': []} if found is None else found
        with patch.object(Path, 'is_file', return_value=True), \
                patch.object(recovery, '_json', return_value=manifest), \
                patch.object(recovery, 'audit', return_value=found):
            return recovery.verify('/unit/backup')

    def test_manifest_schema_foreign_format_and_legacy_boundaries_reject(self):
        valid = backup_manifest()
        self.assertEqual(self.verify(valid), valid)
        for value, message in (
            ({**valid, 'suite': 'dk-workflows'}, 'never imported'),
            ({**valid, 'format': 'unknown'}, 'never imported'),
            ({**valid, 'stores': []}, 'invalid backup manifest'),
            ({**valid, 'files': {'file': {'file': 'artifact', 'sha256': 'bad'}}}, 'invalid backup manifest'),
            ({**valid, 'stores': {'db': {'store': 'configuration', 'sha256': 'a' * 64, 'schema_version': True}}},
             'invalid backup manifest'),
            ({**valid, 'directories': {'installed': 0o4700}}, 'unsafe modes'),
            ({**valid, 'format': recovery.LEGACY_FORMAT, 'files': {MOUNTED + 'file': {}}}, 'legacy backup format'),
            ({**valid, 'format': recovery.PREVIOUS_FORMAT, 'files': {'installed-sessions/file': {}}}, 'older backup format'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(recovery.RecoveryError, message):
                self.verify(value)
        with patch.object(Path, 'is_file', return_value=False), self.assertRaisesRegex(recovery.RecoveryError, 'incomplete backup'):
            recovery.verify('/unit/backup')

    def test_derived_files_need_safe_recorded_modes_and_a_mount_needs_ownership(self):
        relative = NAMESPACE + 'specializations/' + 'a' * 64 + '/SKILL.md'
        found = {'stores': {}, 'files': {relative: 'specialization'}, 'directories': {}, 'skipped': []}
        manifest = backup_manifest()
        manifest['files'] = {relative: {'file': 'specialization', 'sha256': 'b' * 64, 'mode': 0o400}}
        with patch.object(recovery, '_sha256', return_value='b' * 64):
            self.assertEqual(self.verify(manifest, found), manifest)
            for mode in (0o4700, -1, True, None):
                manifest['files'][relative]['mode'] = mode
                with self.subTest(mode=mode), self.assertRaisesRegex(recovery.RecoveryError, 'safe original permission'):
                    self.verify(manifest, found)
            relative = MOUNTED + 'artifacts/' + 'b' * 64 + '.json'
            manifest['files'] = {relative: {'file': 'artifact', 'sha256': 'b' * 64}}
            found['files'] = {relative: 'artifact'}
            with self.assertRaisesRegex(recovery.RecoveryError, 'no suite ownership marker'):
                self.verify(manifest, found)


class EngineCommandRules(RuleCase):
    def engine(self):
        engine = object.__new__(recovery.Engine)
        engine.cli, engine.workspace, engine.timeout, engine.environment = '/unit/agent-workflow', Path('/unit/workspace'), 3, {'ENV': 'unit'}
        return engine

    def test_cli_command_constructs_exact_inputs_and_rejects_errors_and_non_json(self):
        engine = self.engine()
        for response, message in ((Mock(returncode=1, stdout=b'', stderr=b'failure'), 'agent-workflow restore failed'),
                                  (Mock(returncode=0, stdout=b'no json'), 'printed no JSON result')):
            with self.subTest(message=message), patch.object(recovery.subprocess, 'run', return_value=response), \
                    self.assertRaisesRegex(recovery.RecoveryError, message):
                engine.command('restore', '/unit/database')
        with patch.object(recovery.subprocess, 'run', return_value=Mock(returncode=0, stdout=b'{"version":"fixture"}')) as port:
            self.assertEqual(engine.command('version', workspace=False), {'version': 'fixture'})
        self.assertEqual(port.call_args.args[0], ['/unit/agent-workflow', 'version'])
        self.assertEqual(port.call_args.kwargs['cwd'], Path('/unit/workspace'))
        self.assertEqual(port.call_args.kwargs['env'], {'ENV': 'unit'})
        self.assertEqual(port.call_args.kwargs['timeout'], 3)
        with patch.object(recovery.subprocess, 'run', return_value=Mock(returncode=0, stdout=b'{"status":"queued"}')) as port:
            self.assertEqual(engine.resume('run-1', retry_uncertain=True), {'status': 'queued'})
        self.assertEqual(port.call_args.args[0], ['/unit/agent-workflow', 'resume', '--workspace', '/unit/workspace',
                                                '--detach', '--retry-uncertain', 'run-1'])


class CostRules(RuleCase):
    def test_proxies_stay_apart_from_provider_reported_cost(self):
        proxies = {'native_sessions': 3, 'helper_processes': 2}
        self.assertEqual(recovery.cost(proxies), {'proxies': proxies, 'measured': {
            'runs': [], 'cost_usd': None, 'known_cost_usd': 0, 'complete': False}})
        original = {'run_id': 'r1', 'cost_usd': 0.25, 'known_cost_usd': 0.25, 'complete': True}
        later = {'run_id': 'r2', 'cost_usd': 0.5, 'known_cost_usd': 0.5, 'complete': True}
        self.assertEqual(recovery.cost(proxies, [original, later, original])['measured'],
                         {'runs': ['r1', 'r2'], 'cost_usd': 0.75, 'known_cost_usd': 0.75, 'complete': True})
        unknown = {'run_id': 'r3', 'cost_usd': None, 'known_cost_usd': 0.1, 'complete': False}
        measured = recovery.cost(proxies, [original, later, unknown])['measured']
        self.assertEqual((measured['cost_usd'], measured['known_cost_usd'], measured['complete']), (None, 0.85, False))
        with self.assertRaisesRegex(recovery.RecoveryError, 'conflicting usage'):
            recovery.cost(proxies, [original, {**original, 'cost_usd': 1.0}])
