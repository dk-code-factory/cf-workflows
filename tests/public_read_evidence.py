"""Fixed original normal Read geometry; no execution or general depth option."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat

from tests import installed_feedback_evidence as evidence

PROFILE = {'version': 1, 'profile': 'original-public-read-terminal-v1', 'depth': 36,
           'default_depth': 32}
_DECLARATION = 'workflows/feedback-read.yml'
_WORKFLOWS = (_DECLARATION, *('workflows/' + name + '.yml' for name in
    ('main', 'cycle', 'stage', 'batch', 'group', 'task', 'helper', 'native')))


def _geometry():
    from cf_workflows import package
    from tests.public_read_codex_settled import COUNTS, derived_workflow
    result = {}
    for name in _WORKFLOWS:
        raw = (package.ROOT / name).read_bytes()
        if name in COUNTS:
            raw = derived_workflow(name, raw)
        result[name] = (len(raw), hashlib.sha256(raw).hexdigest())
    return result


def _require(value):
    if not value:
        raise ValueError('closed original Read evidence profile binding differs')


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode,
            info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _source_bound():
    from tests.public_read_codex_settled import source_binding
    value = source_binding()
    _require(value.get('evidence_profile') == PROFILE)
    root = Path(__file__).resolve().parents[1]
    for name in value['source_files']:
        path = root / name; info = path.lstat()
        _require(path == path.resolve() and stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid() and info.st_nlink == 1)
    return value


class _CaptureSourceProof:
    """Held coordinates for one already byte-validated fixed source closure.

    This is never authority to accept changed bytes. Unsupported coordinates or
    any drift discard the proof; the original validator then decides normally.
    """
    def __init__(self, check):
        self.check = check
        self.directories, self.files = {}, {}

    def close(self):
        descriptors = [row[0] for row in self.files.values()]
        descriptors += [row[0] for row in reversed(list(self.directories.values()))]
        self.files.clear(); self.directories.clear()
        failure = None
        for descriptor in descriptors:
            try:
                os.close(descriptor)
            except OSError as error:
                if failure is None:
                    failure = error
        if failure is not None:
            raise failure

    def _directory(self, path):
        if path in self.directories:
            return self.directories[path][0]
        self.check()
        if path == path.parent:
            descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        else:
            parent = self._directory(path.parent)
            descriptor = os.open(path.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                 dir_fd=parent)
        try:
            info = os.fstat(descriptor)
            _require(stat.S_ISDIR(info.st_mode))
            self.directories[path] = (descriptor, _identity(info))
        except BaseException:
            os.close(descriptor); raise
        return descriptor

    def _file(self, path):
        self.check()
        _require(path not in self.files)
        parent = self._directory(path.parent)
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=parent)
        try:
            info = os.fstat(descriptor)
            _require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                     and info.st_nlink == 1)
            self.files[path] = (descriptor, _identity(info))
        except BaseException:
            os.close(descriptor); raise
        return descriptor

    def open(self):
        from cf_workflows import admission
        from tests.public_read_codex_settled import MANIFEST
        root = Path(__file__).resolve().parents[1]
        # The manifest is an independent 260th input, not self-hashed in its
        # source_files. Parsing here chooses no authority: the complete original
        # validator MUST pass between the guarded before/after coordinates.
        manifest = root / 'tests/fixtures/public_read_codex_settled/manifest.json'
        _require(MANIFEST == manifest)
        descriptor = self._file(manifest)
        raw = os.read(descriptor, evidence.MAX_BODY + 1)
        _require(len(raw) <= evidence.MAX_BODY)
        value = admission.load_json(raw)
        sources = value['source_files']
        _require(type(sources) is dict and len(sources) == 259)
        for name in sources:
            _require(type(name) is str and str(Path(name)) == name
                     and not Path(name).is_absolute() and '..' not in Path(name).parts
                     and root / name != manifest)
            self._file(root / name)
        _require(len(self.files) == 260)

    def stable(self):
        for path, (descriptor, expected) in self.directories.items():
            self.check()
            if _identity(os.fstat(descriptor)) != expected:
                return False
            if path == path.parent:
                current = path.lstat()
            else:
                current = os.stat(path.name, dir_fd=self.directories[path.parent][0],
                                  follow_symlinks=False)
            if _identity(current) != expected:
                return False
        for path, (descriptor, expected) in self.files.items():
            self.check()
            if (_identity(os.fstat(descriptor)) != expected
                    or _identity(os.stat(path.name, dir_fd=self.directories[path.parent][0],
                                         follow_symlinks=False)) != expected):
                return False
        return True


class _OriginalReadClosure(evidence.Closure):
    """Only the fixed source-bound Read consumer chooses this private type."""
    def __init__(self, base, namespace, target, deadline):
        _source_bound()
        self._read_binding = None
        self._source_proof = None
        self._capture_active = False
        super().__init__(base, namespace, target, deadline)

    def _discard_source_proof(self):
        proof, self._source_proof = self._source_proof, None
        if proof is not None:
            proof.close()

    def _verify_source(self):
        self.check()
        if self._source_proof is not None:
            try:
                if self._source_proof.stable():
                    self.check(); return
            except TimeoutError:
                raise
            except (OSError, ValueError, AttributeError, TypeError):
                pass  # Original validation, never changed metadata, decides.
            self._discard_source_proof()
        _source_bound(); self.check()

    def _owned_identity(self, path):
        descriptor = evidence.owned_descriptor(path, self.base if Path(path).is_relative_to(self.base)
                                               else self.target)
        try:
            return _identity(os.fstat(descriptor))
        finally:
            os.close(descriptor)

    def _declaration(self, path, expected):
        parents = (path.parent, path.parent.parent)
        before_parents = [_identity(parent.lstat()) for parent in parents]
        descriptor = evidence.owned_descriptor(path, self.base)
        try:
            before = os.fstat(descriptor)
            _require(stat.S_IMODE(before.st_mode) == 0o444 and before.st_size <= evidence.MAX_BODY)
            with os.fdopen(os.dup(descriptor), 'rb') as stream:
                raw = stream.read(evidence.MAX_BODY + 1)
            after = os.fstat(descriptor)
            _require(_identity(before) == _identity(after) and len(raw) == before.st_size
                and hashlib.sha256(raw).hexdigest() == expected)
            # The captured immutable files tree retains the original read-only
            # directories. Generic descriptor/ancestry/owner guards still apply.
            after_parents = [_identity(parent.lstat()) for parent in parents]
            _require(before_parents == after_parents
                and all(stat.S_ISDIR(item[4]) and stat.S_IMODE(item[4]) == 0o555
                        and item[2] == os.getuid() for item in after_parents))
            return raw, (_identity(after), tuple(after_parents))
        finally:
            os.close(descriptor)

    def backup(self, source, name, **kwargs):
        result = super().backup(source, name, **kwargs)
        if name != 'engine.sqlite':
            return result
        _require(self._read_binding is None)
        _source_bound()
        with closing(sqlite3.connect(result.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
            roots = list(self.query(db, 'SELECT run_id FROM admission_requests LIMIT 2'))
            if not roots:
                _require(next(self.query(db, 'SELECT id FROM runs LIMIT 1'), None) is None)
                return result  # No admitted declaration: default32 remains.
            _require(len(roots) == 1 and type(roots[0][0]) is str
                     and re.fullmatch('[0-9a-f]{32}', roots[0][0]))
            root_id = roots[0][0]
            rows = list(self.query(db, "SELECT CASE WHEN length(CAST(record AS BLOB))<=1048576 THEN record END, "
                "CASE WHEN length(CAST(snapshot AS BLOB))<=1048576 THEN "
                "json_extract(snapshot,'$.native_plan') END FROM runs WHERE id=? LIMIT 2", (root_id,)))
            _require(len(rows) == 1)
            row = rows[0]
            _require(row is not None and all(type(x) in (str, bytes) for x in row))
            root, native = (self.decode(x.encode() if isinstance(x, str) else x) for x in row)
            # Fixed metadata is scanned at the original32 until binding closes.
            self.scan(native)
            _require(type(root) is dict and type(native) is dict
                and root.get('id') == root.get('origin_run_id') == root_id
                and root.get('workflow_ref') == _DECLARATION
                and type(root.get('native_plan_sha')) is str
                and re.fullmatch('[0-9a-f]{64}', root['native_plan_sha'])
                and native.get('version') == 1 and native.get('sha256') == root['native_plan_sha'])
            source_manifest = native.get('source')
            _require(type(source_manifest) is dict and source_manifest.get('version') == 1
                and source_manifest.get('origin_run_id') == root_id
                and type(source_manifest.get('id')) is str
                and re.fullmatch('[0-9a-f]{64}', source_manifest['id']))
            entries = source_manifest.get('entries')
            _require(type(entries) is list and len(entries) <= evidence.MAX_ROWS)
            geometry = _geometry()
            for name, (size, digest) in geometry.items():
                selected = [x for x in entries if type(x) is dict and x.get('path') == name]
                _require(len(selected) == 1 and selected[0] == {'path': name, 'kind': 'file',
                    'mode': 0o644, 'size': size, 'sha256': digest})
        declarations = []
        for name, (size, expected) in geometry.items():
            self.check()
            path = Path(source).parent / 'assets' / root_id / source_manifest['id'] / 'files' / name
            raw, coordinate = self._declaration(path, expected)
            _require(len(raw) == size)
            self.bytes += len(raw); self.check()
            if len(self.files) >= evidence.MAX_FILES:
                raise ValueError('evidence file limit')
            destination = self.target / ('read-profile-' + Path(name).name)
            descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, 'wb') as stream:
                os.fchmod(stream.fileno(), 0o600); stream.write(raw)
            self.files[destination.name] = {'source': str(path), 'bytes': len(raw), 'sha256': expected}
            declarations.append((path, expected, coordinate))
        self._read_binding = {'root': root_id, 'native_sha': root['native_plan_sha'],
            'root_record_sha256': hashlib.sha256(row[0].encode() if isinstance(row[0], str) else row[0]).hexdigest(),
            'native_plan_sha256': hashlib.sha256(row[1].encode() if isinstance(row[1], str) else row[1]).hexdigest(),
            'declarations': declarations, 'engine': result,
            'engine_identity': self._owned_identity(result)}
        return result

    def _depth_limit(self):
        if self._read_binding is None:
            return evidence.MAX_DEPTH
        return 36

    def _verify_binding(self):
        self._verify_source()
        bound = self._read_binding
        if bound is not None:
            _require(self._owned_identity(bound['engine']) == bound['engine_identity'])
            # Delegate the original readonly SQLite/WAL cut. Recheck root and
            # native-source bytes from ONE bounded row in the same current cut;
            # do not invent a sidecar protocol or trust a main-file stat alone.
            with closing(sqlite3.connect(bound['engine'].as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
                rows = list(self.query(db, "SELECT CASE WHEN length(CAST(record AS BLOB))<=1048576 THEN record END, "
                    "CASE WHEN length(CAST(snapshot AS BLOB))<=1048576 THEN "
                    "json_extract(snapshot,'$.native_plan') END FROM runs WHERE id=? LIMIT 2", (bound['root'],)))
            _require(len(rows) == 1 and all(type(x) in (str, bytes) for x in rows[0]))
            _require([hashlib.sha256(x.encode() if isinstance(x, str) else x).hexdigest() for x in rows[0]]
                == [bound['root_record_sha256'], bound['native_plan_sha256']])
            for path, digest, coordinate in bound['declarations']:
                self.check(); _, current = self._declaration(path, digest)
                _require(current == coordinate)
            _require(self._owned_identity(bound['engine']) == bound['engine_identity'])
        self.check()

    def scan(self, value, *, request_coordinate=False):
        self._verify_binding()
        return super().scan(value, request_coordinate=request_coordinate)

    def capture(self, engine_source, root_id=None):
        _require(not self._capture_active)
        self._capture_active = True
        candidate = _CaptureSourceProof(self.check)
        try:
            try:
                candidate.open()
            except TimeoutError:
                raise
            except (OSError, ValueError, AttributeError, TypeError, KeyError):
                candidate.close(); candidate = None
            # Exceptions from the original validator never become fallback or
            # successful evidence. Reuse starts only after this full byte proof
            # AND the retained before/after coordinates agree.
            self.check(); _source_bound(); self.check()
            if candidate is not None:
                try:
                    stable = candidate.stable()
                except TimeoutError:
                    raise
                except (OSError, ValueError, AttributeError, TypeError):
                    stable = False
                if stable:
                    self._source_proof, candidate = candidate, None
                else:
                    candidate.close(); candidate = None
            result = super().capture(engine_source, root_id)
            self._discard_source_proof()
            self._verify_binding()  # Fresh full source + final same-cut proof.
            return result
        finally:
            try:
                self._discard_source_proof()
            finally:
                try:
                    if candidate is not None:
                        candidate.close()
                finally:
                    self._capture_active = False

    def _scan_record(self, table, value):
        if table == 'runs':
            bound = self._read_binding
            _require(bound is not None and type(value) is dict
                and value.get('origin_run_id') == bound['root']
                and type(value.get('id')) is str
                and re.fullmatch('[0-9a-f]{32}', value['id'])
                and value.get('workflow_ref') in _WORKFLOWS
                and value.get('native_plan_sha') == bound['native_sha'])
        super()._scan_record(table, value)
