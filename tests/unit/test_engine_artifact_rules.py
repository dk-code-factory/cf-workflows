"""Engine artifact identity, cache record and lock rules over literal memory ports."""
import contextlib
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts import engine_artifacts as artifacts
from scripts.engine_artifacts import ArtifactError

COMMIT = 'a' * 40
FINGERPRINT = 'b' * 64
BINARY = b'literal immutable executable bytes'


def identity():
    return {'toolchain': {'name': 'literal compiler', 'sha256': 'c' * 64},
            'flags': ['-literal'], 'environment': {'CGO_ENABLED': '0'}}


def expected(value=None):
    return {'commit': COMMIT, 'source_fingerprint': FINGERPRINT,
            'identity': identity() if value is None else value}


def record(build=None):
    return {'schema_version': 1, 'build': expected() if build is None else build,
            'sha256': hashlib.sha256(BINARY).hexdigest()}


class MemoryNode:
    """Only the path metadata/read ports consumed by cache reuse are available."""
    def __init__(self, path, entries, events=None):
        self.path = PurePosixPath(path)
        self.entries = entries
        self.events = events if events is not None else []

    def __str__(self): return str(self.path)
    def __truediv__(self, name): return MemoryNode(self.path / name, self.entries, self.events)
    @property
    def name(self): return self.path.name

    def exists(self): return str(self.path) in self.entries
    def is_symlink(self): return self.entries.get(str(self.path), {}).get('symlink', False)
    def is_dir(self): return stat.S_ISDIR(self.entries.get(str(self.path), {}).get('mode', 0))
    def stat(self): return self.lstat()
    def lstat(self): return SimpleNamespace(st_mode=self.entries[str(self.path)]['mode'])
    def iterdir(self):
        return iter(MemoryNode(name, self.entries, self.events) for name in self.entries
                    if PurePosixPath(name).parent == self.path)
    def read_bytes(self):
        value = self.entries[str(self.path)]['bytes']
        if isinstance(value, OSError): raise value
        return value
    def mkdir(self, **options):
        self.events.append(('mkdir', str(self.path), options))
        self.entries.setdefault(str(self.path), {'mode': stat.S_IFDIR | 0o700})


def entry(value=None):
    values = {'/literal/entry': {'mode': stat.S_IFDIR | 0o555},
              '/literal/entry/agent-workflow': {'mode': stat.S_IFREG | 0o555, 'bytes': BINARY},
              '/literal/entry/build.json': {'mode': stat.S_IFREG | 0o444,
                                          'bytes': json.dumps(record() if value is None else value).encode()}}
    return MemoryNode('/literal/entry', values)


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('artifact rule attempted I/O: ' + target)))


class IdentityRules(RuleCase):
    def test_invalid_identity_and_commit_are_rejected(self):
        good = identity()
        self.assertEqual(artifacts._identity(good), good)
        for value in ({}, None, [], {'toolchain': {}, 'flags': [], 'environment': {}},
                      {**good, 'flags': '-string'}, {**good, 'environment': {'x': None}}):
            with self.subTest(value=value), self.assertRaises(ArtifactError):
                artifacts._identity(value)
        for commit in ('main', '', None, 1, 'a' * 39, 'a' * 41, 'A' * 40, 'g' * 40):
            with self.subTest(commit=commit), self.assertRaisesRegex(ArtifactError, 'full Git object ID'):
                with artifacts._archive(Path('/literal/repository'), commit):
                    self.fail('invalid commit reached archive acquisition')

    def test_identity_has_closed_string_fields_and_detaches_all_mutable_inputs(self):
        good = identity()
        frozen = artifacts._identity(good)
        good['toolchain']['name'] = 'changed'
        good['flags'].append('-changed')
        good['environment']['CGO_ENABLED'] = '1'
        self.assertEqual(frozen, identity())
        for field, value in (('toolchain', []), ('toolchain', {'': 'compiler'}),
                             ('toolchain', {'name': ''}), ('toolchain', {1: 'compiler'}),
                             ('toolchain', {'name': None}), ('flags', ()), ('flags', [None]),
                             ('flags', [1]), ('environment', []), ('environment', {'': 'value'}),
                             ('environment', {1: 'value'}), ('environment', {'name': 1})):
            with self.subTest(field=field, value=value), self.assertRaises(ArtifactError):
                artifacts._identity({**identity(), field: value})
        for value in ({**identity(), 'extra': True}, {key: value for key, value in identity().items() if key != 'flags'}):
            with self.subTest(value=value), self.assertRaises(ArtifactError): artifacts._identity(value)
        self.assertEqual(artifacts._identity({'toolchain': {'name': 'compiler'}, 'flags': [], 'environment': {'OPTIONAL': ''}}),
                         {'toolchain': {'name': 'compiler'}, 'flags': [], 'environment': {'OPTIONAL': ''}})

    def test_declared_flags_environment_and_toolchain_each_select_distinct_cache_keys(self):
        declarations = [identity(), {**identity(), 'flags': ['-other']},
                        {**identity(), 'environment': {'CGO_ENABLED': '1'}},
                        {**identity(), 'toolchain': {'name': 'different compiler', 'sha256': 'd' * 64}}]
        entries = {'/literal/cache': {'mode': stat.S_IFDIR | 0o700}}
        keys = []
        for declaration in declarations:
            build = expected(declaration)
            key = hashlib.sha256(json.dumps(build, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
            keys.append(key)
            entries.update({
                '/literal/cache/' + key: {'mode': stat.S_IFDIR | 0o555},
                '/literal/cache/' + key + '/agent-workflow': {'mode': stat.S_IFREG | 0o555, 'bytes': BINARY},
                '/literal/cache/' + key + '/build.json': {'mode': stat.S_IFREG | 0o444, 'bytes': json.dumps(record(build)).encode()}})
        cache = MemoryNode('/literal/cache', entries)
        builder = Mock(side_effect=AssertionError('preexisting exact artifacts must be reused'))
        with patch.object(artifacts, 'Path', return_value=cache), \
                patch.object(artifacts, '_archive', side_effect=lambda repository, commit: contextlib.nullcontext(('literal source', FINGERPRINT))) as archive, \
                patch.object(artifacts, '_lock', side_effect=lambda path, timeout: contextlib.nullcontext()) as lock:
            paths = [artifacts.build_once('/literal/repository', COMMIT, '/literal/cache', declaration, builder)
                     for declaration in declarations]
            self.assertEqual([str(path) for path in paths], ['/literal/cache/' + key + '/agent-workflow' for key in keys])
            self.assertEqual(len({str(path) for path in paths}), 4)
            same = artifacts.build_once('/literal/repository', COMMIT, '/literal/cache', copy.deepcopy(declarations[0]), builder)
            self.assertEqual(str(same), str(paths[0]))
            archive.assert_called_with('/literal/repository', COMMIT)
            self.assertEqual([str(call.args[0]) for call in lock.call_args_list],
                             ['/literal/cache/' + key + '.lock' for key in [*keys, keys[0]]])
            self.assertTrue(all(call.args[1] == 30 for call in lock.call_args_list))
        builder.assert_not_called()
        self.assertEqual(cache.events, [('mkdir', '/literal/cache', {'parents': True, 'exist_ok': True})] * 5)

    def test_json_identity_serialization_is_canonical_and_refuses_nonfinite_values(self):
        self.assertEqual(artifacts._json({'b': ['literal'], 'a': 1}), b'{"a":1,"b":["literal"]}')
        self.assertEqual(artifacts._json({'a': 1, 'b': ['literal']}), artifacts._json({'b': ['literal'], 'a': 1}))
        for value in (float('nan'), float('inf'), float('-inf')):
            with self.subTest(value=value), self.assertRaises(ValueError): artifacts._json({'number': value})


class RecordRules(RuleCase):
    def test_schema_version_requires_the_exact_integer(self):
        self.assertEqual(str(artifacts._load(entry(), expected())), '/literal/entry/agent-workflow')
        for version in (True, 1.0, '1', None, 0, 2):
            with self.subTest(version=version), self.assertRaises(ArtifactError):
                artifacts._load(entry({**record(), 'schema_version': version}), expected())

    def test_record_has_exact_fields_and_original_build_identity_and_binary_bytes(self):
        good = record()
        variants = [[], {}, {**good, 'extra': True}, {**good, 'build': {}},
                    {**good, 'sha256': 'f' * 64}, {**good, 'sha256': None}]
        for field in ('schema_version', 'build', 'sha256'):
            variants.append({key: value for key, value in good.items() if key != field})
        for field, value in (('commit', 'd' * 40), ('source_fingerprint', 'e' * 64),
                             ('identity', {**identity(), 'flags': ['-undeclared']})):
            variants.append({**good, 'build': {**expected(), field: value}})
        for value in variants:
            with self.subTest(value=value), self.assertRaises(ArtifactError):
                artifacts._load(entry(value), expected())
        node = entry()
        node.entries['/literal/entry/agent-workflow']['bytes'] = b'mutated executable'
        with self.assertRaisesRegex(ArtifactError, 'bytes or build identity'):
            artifacts._load(node, expected())
        self.assertEqual(str(artifacts._load(entry(), expected())), '/literal/entry/agent-workflow')

    def test_invalid_or_unreadable_record_is_classified_as_artifact_error(self):
        for value in (b'invalid JSON', b'', b'\xff', PermissionError('record unreadable'), FileNotFoundError('record missing')):
            node = entry()
            node.entries['/literal/entry/build.json']['bytes'] = value
            with self.subTest(value=value), self.assertRaisesRegex(ArtifactError, 'record is invalid'):
                artifacts._load(node, expected())

    def test_artifact_directory_has_exact_files_and_read_only_regular_metadata(self):
        for fault in ('link', 'regular', 'writable', 'extra', 'missing'):
            node = entry()
            if fault == 'link': node.entries['/literal/entry']['symlink'] = True
            elif fault == 'regular': node.entries['/literal/entry']['mode'] = stat.S_IFREG | 0o555
            elif fault == 'writable': node.entries['/literal/entry']['mode'] = stat.S_IFDIR | 0o755
            elif fault == 'extra': node.entries['/literal/entry/extra'] = {'mode': stat.S_IFREG | 0o444}
            else: del node.entries['/literal/entry/build.json']
            with self.subTest(fault=fault), self.assertRaisesRegex(ArtifactError, 'directory differs'):
                artifacts._load(node, expected())
        for filename, required in (('agent-workflow', 0o555), ('build.json', 0o444)):
            for mode in (stat.S_IFREG | 0o777, stat.S_IFREG | 0o600, stat.S_IFDIR | required,
                         stat.S_IFLNK | required, stat.S_IFIFO | required):
                node = entry()
                node.entries['/literal/entry/' + filename]['mode'] = mode
                with self.subTest(filename=filename, mode=mode), self.assertRaisesRegex(ArtifactError, 'type or mode'):
                    artifacts._load(node, expected())


class LockRules(RuleCase):
    def test_lock_timeout_must_be_positive_and_finite(self):
        for timeout in (0, -1, True, False, float('nan'), float('inf'), float('-inf'), None, '1'):
            with self.subTest(timeout=timeout), self.assertRaisesRegex(ArtifactError, 'finite and positive'):
                with artifacts._lock('/literal/lock', timeout):
                    self.fail('invalid deadline entered the lock')

    def lock_ports(self, times, outcomes):
        events = []
        handle = SimpleNamespace(name='literal descriptor')
        def lock(value, operation):
            self.assertIs(value, handle)
            events.append(('flock', operation))
            if operation != artifacts.fcntl.LOCK_UN:
                result = outcomes.pop(0)
                if result is not None: raise result
        adapter = SimpleNamespace(O_CREAT=os.O_CREAT, O_RDWR=os.O_RDWR, O_NOFOLLOW=os.O_NOFOLLOW,
            open=lambda path, flags, mode: events.append(('open', path, flags, mode)) or 17,
            fdopen=lambda descriptor, mode: contextlib.nullcontext(handle))
        self.enterContext(patch.object(artifacts, 'os', adapter))
        self.enterContext(patch.object(artifacts.fcntl, 'flock', side_effect=lock))
        self.enterContext(patch.object(artifacts.time, 'monotonic', side_effect=times))
        self.enterContext(patch.object(artifacts.time, 'sleep', side_effect=lambda seconds: events.append(('sleep', seconds))))
        return events

    def test_valid_lock_uses_exclusive_nonblocking_owned_file_and_unlocks_after_body(self):
        events = self.lock_ports([10], [None])
        with artifacts._lock('/literal/lock', 0.5):
            events.append(('body',))
        self.assertEqual(events, [
            ('open', '/literal/lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600),
            ('flock', artifacts.fcntl.LOCK_EX | artifacts.fcntl.LOCK_NB),
            ('body',), ('flock', artifacts.fcntl.LOCK_UN)])

    def test_contention_retries_with_bounded_delay_then_unlocks_even_if_body_fails(self):
        events = self.lock_ports([10, 10.1, 10.1], [BlockingIOError(), None])
        with self.assertRaisesRegex(RuntimeError, 'literal builder failed'):
            with artifacts._lock('/literal/lock', 0.5):
                raise RuntimeError('literal builder failed')
        self.assertEqual(events[-1], ('flock', artifacts.fcntl.LOCK_UN))
        self.assertEqual([event for event in events if event[0] == 'sleep'], [('sleep', 0.01)])

    def test_expired_contention_fails_without_entering_or_unlocking_an_unowned_lock(self):
        events = self.lock_ports([10, 10.5], [BlockingIOError()])
        with self.assertRaisesRegex(ArtifactError, 'timed out'):
            with artifacts._lock('/literal/lock', 0.5):
                self.fail('expired lock entered')
        self.assertEqual(len([event for event in events if event[0] == 'flock']), 1)
        self.assertFalse(any(event[0] == 'sleep' for event in events))
