"""Private bounded stopped-fixture evidence; no engine operation or state writer."""
import dk_pr_fix as _policy_helpers
from prfix import decisions as decisions_policy
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time

from cf_workflows import admission

MAX_BODY = 1 << 20
MAX_BYTES = 8 << 20
MAX_ROWS = 512
MAX_NODES = 50000
MAX_DEPTH = 32
MAX_FILES = 128
DIRECTORY_ENTRIES = 32
REFERENCE = re.compile(r'(artifacts|requests)/([0-9a-f]{64})\.json')
# preparation.validate_request: only this whole request body can precede Ledger.
REQUEST_KEYS = {'pr', 'logical_run', 'instructions', 'authorizations', 'maintain_other', 'continuations'}
LEDGER_TABLES = ('groups', 'reservations', 'deadlines', 'extensions', 'claims', 'submissions',
    'report_rejections', 'accepted_reports', 'operations', 'publication_intents',
    'publication_aliases', 'publication_events', 'publication_effects', 'publication_lock',
    'local_commits', 'native_failures', 'review_rounds', 'ci_observations')


def owned_descriptor(path, base):
    path, base = Path(path), Path(base)
    if not path.is_relative_to(base) or path != path.resolve() or base != base.resolve():
        raise ValueError('evidence path is not canonical and owned')
    directory = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    descriptor = None
    try:
        if os.fstat(directory).st_uid != os.getuid():
            raise ValueError('evidence base owner differs')
        for part in path.relative_to(base).parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory); directory = child
            if os.fstat(directory).st_uid != os.getuid():
                raise ValueError('evidence directory owner differs')
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError('evidence requires one owned regular file')
        result, descriptor = descriptor, None
        return result
    finally:
        os.close(directory)
        if descriptor is not None: os.close(descriptor)


def owned_file(path, base):
    descriptor = owned_descriptor(path, base)
    os.close(descriptor)
    return Path(path)


class Closure:
    """Finite JSON/reference graph rooted only in captured owned runtime records."""
    def __init__(self, base, namespace, target, deadline):
        self.base, self.namespace, self.target = Path(base), Path(namespace), Path(target)
        self.deadline = deadline
        self.bytes = self.nodes = self.rows = 0
        self.files, self.pending, self.references = {}, [], set()
        self.preparations, self.logical_runs = set(), set()
        self.snapshot_requests, self.request_coordinates = set(), {}
        self.ledger_producer_seen = False
        self.target.mkdir(mode=0o700)

    def check(self):
        if time.monotonic() >= self.deadline:
            raise TimeoutError('evidence closure deadline')
        if self.bytes > MAX_BYTES or self.nodes > MAX_NODES or self.rows > MAX_ROWS:
            raise ValueError('evidence closure byte/node/row limit')

    def decode(self, raw):
        self.bytes += len(raw); self.check()
        if len(raw) > MAX_BODY:
            raise ValueError('evidence record exceeds 1MiB')
        return admission.load_json(raw)

    def _depth_limit(self):
        return MAX_DEPTH

    def _scan_record(self, table, value):
        self.scan(value)

    def scan(self, value, *, request_coordinate=False):
        limit = self._depth_limit()
        stack = [(value, 0)]
        while stack:
            item, depth = stack.pop(); self.nodes += 1; self.check()
            if depth > limit:
                raise ValueError('evidence closure depth limit')
            if isinstance(item, str):
                if REFERENCE.fullmatch(item):
                    if item not in self.references:
                        self.references.add(item); self.pending.append(item)
                        if len(self.references) > MAX_FILES:
                            raise ValueError('evidence reference limit')
                elif item.startswith(('artifacts/', 'requests/')):
                    raise ValueError('malformed evidence reference')
                elif item.startswith(('{', '[')):
                    # Ledger assignment/report fields and message.response are JSON text.
                    try:
                        decoded = self.decode(item.encode())
                    except ValueError:
                        continue
                    stack.append((decoded, depth + 1))
            elif isinstance(item, dict):
                if isinstance(item.get('preparation'), str) and re.fullmatch(r'[0-9a-f]{64}', item['preparation']):
                    self.preparations.add(item['preparation'] + '.json')
                if 'logical_run' in item:
                    logical = item['logical_run']
                    if not isinstance(logical, str) or not re.fullmatch('[A-Za-z0-9_-]{1,100}', logical):
                        raise ValueError('application logical run coordinate')
                    ledger = hashlib.sha256(logical.encode()).hexdigest() + '.sqlite'
                    if request_coordinate and depth == 0:
                        self.request_coordinates[ledger] = logical
                    else:
                        self.logical_runs.add(ledger)
                stack.extend((child, depth + 1) for child in item.values())
            elif isinstance(item, list):
                stack.extend((child, depth + 1) for child in item)

    def copy_json(self, path, name, *, reference=None):
        self.check()
        if len(self.files) >= MAX_FILES:
            raise ValueError('evidence file limit')
        descriptor = owned_descriptor(path, self.base)
        with os.fdopen(descriptor, 'rb') as stream:
            raw = stream.read(MAX_BODY + 1)
        value = self.decode(raw)
        if reference and (hashlib.sha256(raw).hexdigest() != Path(reference).stem or
                          admission.canonical(value) != raw):
            raise ValueError('content-addressed evidence body differs')
        destination = self.target / name
        destination.write_bytes(raw); destination.chmod(0o600)
        self.files[name] = {'source': str(path), 'bytes': len(raw),
                            'sha256': hashlib.sha256(raw).hexdigest()}
        # Only an owned snapshot_request's literal input names this digest.
        # Its identical immutable snapshot is a request too, not a plan. Nested
        # coordinates and all other bodies keep their existing ledger promise.
        request_coordinate = (reference is not None and Path(reference).stem in self.snapshot_requests
            and isinstance(value, dict) and {'pr', 'instructions'} <= value.keys()
            and set(value) <= REQUEST_KEYS and isinstance(value['pr'], str)
            and isinstance(value['instructions'], str))
        self.scan(value, request_coordinate=request_coordinate)
        return value

    def action_producers(self, actions):
        for action in actions:
            if not isinstance(action, dict) or not isinstance(action.get('input'), dict):
                raise ValueError('action evidence input must be an object')
            inputs = action.get('input', {})
            operation = inputs.get('operation')
            if operation == 'snapshot_request':
                payload = inputs.get('payload')
                # main.yml includes entry; direct snapshot callers may omit it.
                # Match preparation.snapshot's exact shapes without admitting
                # extra fields or weakening the owned content-addressed path.
                valid_payload = (isinstance(payload, dict)
                    and set(payload) in ({'request'}, {'request', 'entry'})
                    and ('entry' not in payload or isinstance(payload['entry'], str)))
                reference = payload.get('request') if valid_payload else None
                if not isinstance(reference, str) or not re.fullmatch(r'requests/[0-9a-f]{64}\.json', reference):
                    raise ValueError('snapshot request requires its literal owned request reference')
                self.snapshot_requests.add(Path(reference).stem)
                if len(self.snapshot_requests) > MAX_FILES:
                    raise ValueError('evidence snapshot request limit')
            elif operation == 'prepare':
                # An admitted/running prepare is not a creation promise. The
                # source writes Ledger before publishing this completed output.
                if action.get('state') == 'completed':
                    result = action.get('result')
                    output = result.get('output') if isinstance(result, dict) else None
                    if not isinstance(output, dict):
                        raise ValueError('completed prepare lacks its ledger/plan evidence')
                    logical, plan = output.get('logical_run'), output.get('plan')
                    if (not isinstance(logical, str) or not re.fullmatch('[A-Za-z0-9_-]{1,100}', logical)
                            or not isinstance(plan, str) or not re.fullmatch(r'artifacts/[0-9a-f]{64}\.json', plan)):
                        raise ValueError('completed prepare lacks its ledger/plan evidence')
                    self.logical_runs.add(hashlib.sha256(logical.encode()).hexdigest() + '.sqlite')
                    self.ledger_producer_seen = True
            else:
                self.ledger_producer_seen = True  # claim/native_accept/report or other later action

    def backup(self, source, name, *, immutable=False, registry_directory=None):
        if registry_directory is None:
            source = owned_file(source, self.base)
            uri = source.as_uri()
        else:
            if Path(source) != self.namespace / 'registry/ci-tests.sqlite':
                raise ValueError('fixed CI registry source required')
            # Keep SQLite and its WAL siblings under the held no-follow directory.
            uri = Path('/proc/self/fd/' + str(registry_directory) + '/ci-tests.sqlite').as_uri()
        target = self.target / name
        until = min(self.deadline, time.monotonic() + .4)
        def progress(*_):
            if time.monotonic() >= until:
                raise TimeoutError('read-only SQLite backup deadline')
        database = sqlite3.connect(uri + '?mode=ro' + ('&immutable=1' if immutable else ''), uri=True, timeout=0)
        try:
            destination = sqlite3.connect(target, timeout=0)
            try:
                database.backup(destination, pages=64, progress=progress, sleep=.01)
            finally:
                destination.close()
        finally:
            database.close()
        self.check(); target.chmod(0o600)
        return target

    def query(self, database, sql, args=()):
        database.set_progress_handler(lambda: 0 if time.monotonic() < self.deadline else 1, 100)
        cursor = database.execute(sql, args)
        try:
            for row in cursor:
                self.rows += 1; self.check()
                yield row
        finally:
            cursor.close()

    def records(self, database, table, where='', args=()):
        # CASE prevents SQLite from returning an adversarial oversized BLOB.
        for (raw,) in self.query(database, 'SELECT CASE WHEN length(CAST(record AS BLOB))<=1048576 THEN record END FROM ' +
                                 table + where, args):
            if raw is None:
                raise ValueError('oversized SQLite evidence record')
            if isinstance(raw, str): raw = raw.encode()
            value = self.decode(raw); self._scan_record(table, value)
            yield value

    def known_directory(self, path, limit=DIRECTORY_ENTRIES):
        self.check()
        if not os.path.lexists(path):
            return []
        if not path.is_relative_to(self.base) or path != path.resolve() or path.stat().st_uid != os.getuid():
            raise ValueError('owned evidence directory required')
        entries = []
        with os.scandir(path) as items:
            for item in items:
                self.check(); entries.append(Path(item.path))
                if len(entries) > limit:
                    raise ValueError('known evidence directory entry limit')
        return sorted(entries)

    def reconciliation_sidecar(self, path):
        descriptor = owned_descriptor(path, self.base)
        try:
            if stat.S_IMODE(os.fstat(descriptor).st_mode) != 0o600:
                raise ValueError('reconciliation sidecar requires private mode')
        finally:
            os.close(descriptor)

    def reconciliation(self, path, known_ledgers):
        """Only the original decisions Record, bound to its genuine claim ledger."""
        from tests import dk_pr_fix as _helpers  # noqa: F401
        from prfix import decisions
        match = re.fullmatch(r'([0-9a-f]{64})\.reconciliation\.sqlite', path.name)
        if not match or match[1] + '.sqlite' not in known_ledgers:
            raise ValueError('unbound reconciliation coordinate')
        # SQLite can consult these names while opening the main file. Inspect
        # every present sidecar first, including ignored DELETE-mode orphans.
        for suffix in ('-wal', '-shm', '-journal'):
            sidecar = path.with_name(path.name + suffix)
            try:
                sidecar.lstat()
            except FileNotFoundError:
                continue
            self.reconciliation_sidecar(sidecar)
        target = self.backup(path, 'reconciliation-' + path.name)
        with closing(sqlite3.connect(':memory:')) as expected:
            for statement in decisions_policy.SCHEMA.split(';'):
                expected.execute(statement)
            schema = expected.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall()
        with closing(sqlite3.connect(target.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
            actual = list(self.query(db, "SELECT type,name,tbl_name,CASE WHEN length(CAST(sql AS BLOB))<=1048576 THEN sql END FROM sqlite_master ORDER BY type,name"))
            if actual != schema or next(self.query(db, 'PRAGMA user_version'))[0] != decisions_policy.SCHEMA_VERSION:
                raise ValueError('reconciliation schema differs from original Record')
            values = {}
            for table in ('meta', 'results', 'answers'):
                columns = [row[1] for row in self.query(db, 'PRAGMA table_info(' + table + ')')]
                projection = ','.join('CASE WHEN length(CAST("' + name + '" AS BLOB))<=1048576 THEN "' + name + '" END' for name in columns)
                records = []
                for row in self.query(db, 'SELECT ' + projection + ' FROM ' + table):
                    if any(v is None for v in row):
                        raise ValueError('oversized reconciliation cell')
                    value = dict(zip(columns, row)); self.scan(self.decode(admission.canonical(value)))
                    records.append(value)
                values[table] = records
            meta = {row['key']: row['value'] for row in values['meta']}
            meta.pop('request_baseline', None)  # Original helper-managed discussion baseline.
            logical = meta.get('logical_run', '')
            if (set(meta) != {'suite','kind','logical_run','pr'} or meta['suite'] != decisions.SUITE
                    or meta['kind'] != decisions.LEDGER_KIND or not isinstance(logical, str)
                    or hashlib.sha256(logical.encode()).hexdigest() != match[1]):
                raise ValueError('reconciliation metadata differs')
        ledger = owned_file(path.with_name(match[1] + '.sqlite'), self.base)
        with closing(sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
            if list(self.query(db, 'SELECT id,pr FROM groups')) != [(logical, meta['pr'])]:
                raise ValueError('reconciliation belongs to another original claim ledger')
        return target

    @contextmanager
    def registry_directory(self, path):
        """Hold the owned ancestry and reject even restored directory replacement."""
        descriptors, retained = [], []
        def identity(info):
            return (info.st_dev,info.st_ino,info.st_uid,info.st_gid,info.st_mode,
                    info.st_mtime_ns,info.st_ctime_ns)
        try:
            if path != path.resolve() or self.base != self.base.resolve() or not path.is_relative_to(self.base):
                raise ValueError('CI registry directory is not canonical')
            descriptor = os.open(self.base,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            descriptors.append(descriptor);retained.append(identity(os.fstat(descriptor)))
            for part in path.relative_to(self.base).parts:
                descriptor = os.open(part,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=descriptor)
                descriptors.append(descriptor);retained.append(identity(os.fstat(descriptor)))
            if any(info[2] != os.getuid() for info in retained):
                raise ValueError('CI registry directory owner differs')
            yield descriptor
            if retained != [identity(os.fstat(fd)) for fd in descriptors]:
                raise ValueError('CI registry directory identity or change metadata changed')
        finally:
            for descriptor in reversed(descriptors):os.close(descriptor)

    def ci_registry(self):
        """One original cross-PR store; capture state, never current-check authority."""
        from tests import dk_pr_fix as _helpers  # noqa: F401
        from prfix import registry
        directory = self.namespace / 'registry'
        entries = self.known_directory(directory, limit=4)
        if not entries:
            return None
        main = directory / 'ci-tests.sqlite'
        if any(path.name not in ('ci-tests.sqlite', 'ci-tests.sqlite-wal',
                'ci-tests.sqlite-shm', 'ci-tests.sqlite-journal') for path in entries):
            raise ValueError('unexpected CI registry coordinate')
        if main not in entries:
            raise ValueError('CI registry main missing')
        def coordinate(path):
            descriptor = owned_descriptor(path, self.base)
            try:
                info = os.fstat(descriptor)
                if stat.S_IMODE(info.st_mode) != 0o600:
                    raise ValueError('CI registry requires private mode')
                return {'device':info.st_dev,'inode':info.st_ino,'uid':info.st_uid,
                        'gid':info.st_gid,'mode':stat.S_IMODE(info.st_mode),'links':info.st_nlink}
            finally:
                os.close(descriptor)
        with self.registry_directory(directory) as directory_descriptor:
            # Inspect every recognized sidecar before SQLite, including ignored orphans.
            coordinates = {path.name:coordinate(path) for path in entries}
            def main_bytes():
                descriptor = owned_descriptor(main, self.base)
                with os.fdopen(descriptor, 'rb') as stream:
                    info = os.fstat(stream.fileno())
                    if info.st_size > MAX_BYTES:
                        raise ValueError('CI registry main byte limit')
                    raw = stream.read(MAX_BYTES + 1)
                    after = os.fstat(stream.fileno())
                    metadata = lambda value:(value.st_size,value.st_mtime_ns,value.st_ctime_ns)
                    if len(raw) != info.st_size or metadata(info) != metadata(after):
                        raise ValueError('CI registry main changed during read')
                    return hashlib.sha256(raw).hexdigest(),metadata(info),raw[18:20]
            before_main = main_bytes()
            if (before_main[2] == b'\x02\x02' and len(entries) > 1 and
                    not {'ci-tests.sqlite-wal','ci-tests.sqlite-shm'} <= coordinates.keys()):
                raise ValueError('CI registry incomplete WAL companions')
            # A closed checkpointed WAL-mode main has no sidecars. mode=ro would
            # itself create empty WAL/SHM files. Immutable avoids that only for the
            # verified no-sidecar window; live WAL keeps the legacy mode=ro path.
            target = self.backup(main, 'registry-ci-tests.sqlite', immutable=len(entries) == 1,
                    registry_directory=directory_descriptor)
            if (entries != self.known_directory(directory, limit=4) or
                    coordinates != {path.name:coordinate(path) for path in entries} or before_main != main_bytes()):
                raise ValueError('CI registry source coordinate or main changed')
        with closing(sqlite3.connect(':memory:')) as expected:
            expected.executescript(registry.SCHEMA)
            schema = expected.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name').fetchall()
            columns = {table:[row[1] for row in expected.execute('PRAGMA table_info(' + table + ')')]
                       for table in ('observations','reads')}
            keys = {table:(expected.execute('PRAGMA index_list(' + table + ')').fetchall(),
                expected.execute('PRAGMA index_info(sqlite_autoindex_' + table + '_1)').fetchall()) for table in columns}
        values = {}
        with closing(sqlite3.connect(target.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
            actual = list(self.query(db,'SELECT type,name,tbl_name,CASE WHEN length(CAST(sql AS BLOB))<=1048576 THEN sql END FROM sqlite_master ORDER BY type,name'))
            if actual != schema or next(self.query(db,'PRAGMA user_version'))[0] != 0:
                raise ValueError('CI registry schema differs from original Registry')
            for table, names in columns.items():
                if (len(names) > 32 or any(not re.fullmatch('[a-z_][a-z0-9_]*',name) for name in names) or
                        (list(self.query(db,'PRAGMA index_list(' + table + ')')),
                         list(self.query(db,'PRAGMA index_info(sqlite_autoindex_' + table + '_1)'))) != keys[table]):
                    raise ValueError('CI registry schema primary-key index differs')
                projection = ','.join('CASE WHEN length(CAST("' + name + '" AS BLOB))<=1048576 THEN "' + name + '" END' for name in names)
                records = []
                for row in self.query(db,'SELECT ' + projection + ' FROM ' + table + ' ORDER BY rowid'):
                    if any(value is None for value in row):
                        raise ValueError('oversized CI registry cell')
                    value = self.decode(admission.canonical(dict(zip(names,row)))); self.scan(value)
                    records.append(value)
                values[table] = records
        size = target.stat().st_size
        self.bytes += size; self.check()
        with target.open('rb') as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) != size or len(raw) > MAX_BYTES:
            raise ValueError('CI registry snapshot byte limit')
        return {'source':registry.NAME,'source_coordinate':coordinates[main.name],
            'sidecars':{name:value for name,value in coordinates.items() if name != main.name},
            'snapshot':str(target),'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),
            'schema_version':0,'counts':{name:len(rows) for name,rows in values.items()},**values}

    def capture(self, engine_source, root_id=None):
        engine = self.backup(engine_source, 'engine.sqlite')
        with closing(sqlite3.connect(engine.as_uri() + '?mode=ro', uri=True, timeout=0)) as database:
            admissions = [row[0] for row in self.query(database, 'SELECT run_id FROM admission_requests')]
            if root_id is None and len(admissions) == 1:
                root_id = admissions[0]
            if root_id is None:
                if admissions or next(self.query(database, 'SELECT id FROM runs LIMIT 1'), None):
                    raise ValueError('cannot bind existing engine records to one known root')
                roots, actions = [], []
            else:
                if not re.fullmatch('[0-9a-f]{32}', root_id) or admissions != [root_id]:
                    raise ValueError('evidence admission root differs')
                roots = list(self.records(database, 'runs', ' WHERE id=? OR origin_id=?', (root_id, root_id)))
                if not roots or not any(row['id'] == root_id for row in roots):
                    raise ValueError('original root missing from evidence')
                if next(self.query(database, 'SELECT id FROM runs WHERE origin_id!=? OR origin_id IS NULL LIMIT 1', (root_id,)), None):
                    raise ValueError('engine evidence contains another origin')
                owned = ' IN (SELECT id FROM runs WHERE id=? OR origin_id=?)'
                actions = list(self.records(database, 'action_attempts',
                    ' WHERE attempt_id IN (SELECT id FROM attempts WHERE run_id' + owned + ')', (root_id, root_id)))
                for table, where in (('attempts', ' WHERE run_id' + owned),
                    ('workers', ' WHERE run_id' + owned), ('invocations', ' WHERE run_id' + owned),
                    ('messages', ' WHERE worker_id IN (SELECT id FROM workers WHERE run_id' + owned + ')')):
                    records = list(self.records(database, table, where, (root_id, root_id)))
                    if records and table in ('workers', 'messages'):
                        self.ledger_producer_seen = True
        self.action_producers(actions)
        preparations = []
        for path in self.known_directory(self.namespace / 'preparations'):
            if not re.fullmatch(r'[0-9a-f]{64}(?:\.request)?\.json', path.name):
                raise ValueError('unexpected preparation receipt coordinate')
            self.copy_json(path, 'preparation-' + path.name); preparations.append(path.name)
        ledgers, reconciliations = [], []
        for path in self.known_directory(self.namespace / 'runs'):
            if re.fullmatch(r'[0-9a-f]{64}\.reconciliation\.sqlite', path.name):
                self.reconciliation(path, self.logical_runs | set(self.request_coordinates))
                reconciliations.append(path.name)
                continue
            if re.fullmatch(r'[0-9a-f]{64}\.reconciliation\.sqlite-(?:wal|shm|journal)', path.name):
                main = path.with_name(path.name.rsplit('-', 1)[0])
                if main.name[:64] + '.sqlite' not in self.logical_runs | set(self.request_coordinates):
                    raise ValueError('unbound reconciliation sidecar')
                owned_file(main, self.base)
                self.reconciliation_sidecar(path)
                continue  # Consistent SQLite backup above owns committed WAL content.
            if re.fullmatch(r'[0-9a-f]{64}\.sqlite-(?:wal|shm|journal)', path.name):
                continue  # Captured consistently through SQLite backup, never copied raw.
            if not re.fullmatch(r'[0-9a-f]{64}\.sqlite', path.name):
                if re.fullmatch(r'[0-9a-f]{64}\.(?:alignment|feedback|split-operations)\.sqlite(?:-(?:wal|shm|journal))?', path.name):
                    continue  # Separate source-defined ancillary databases, not claim ledgers.
                raise ValueError('unexpected application ledger coordinate')
            target = self.backup(path, 'ledger-' + path.name); ledgers.append(path.name)
            with closing(sqlite3.connect(target.as_uri() + '?mode=ro', uri=True, timeout=0)) as database:
                tables = {row[0] for row in self.query(database,
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
                if not {'claims', 'operations'} <= tables:
                    raise ValueError('application claim ledger schema missing')
                for table in LEDGER_TABLES:
                    if table not in tables: continue
                    columns = [row[1] for row in self.query(database, 'PRAGMA table_info(' + table + ')')]
                    if len(columns) > 32 or any(not re.fullmatch('[a-z_]+', name) for name in columns):
                        raise ValueError('application ledger column limit/schema')
                    projection = ','.join('CASE WHEN length(CAST("' + name + '" AS BLOB))<=1048576 THEN "' +
                                          name + '" ELSE NULL END' for name in columns)
                    oversized = ' OR '.join('length(CAST("' + name + '" AS BLOB))>1048576' for name in columns)
                    for row in self.query(database, 'SELECT CASE WHEN ' + oversized + ' THEN 1 ELSE 0 END,' + projection + ' FROM ' + table):
                        if row[0]:
                            raise ValueError('application ledger oversized record')
                        self.scan(self.decode(admission.canonical(dict(zip(columns, row[1:])))))
        registry = self.ci_registry()
        enumerated_artifacts = []
        for path in self.known_directory(self.namespace / 'artifacts', limit=128):
            if not re.fullmatch(r'[0-9a-f]{64}\.json', path.name):
                raise ValueError('unexpected immutable artifact coordinate')
            # A helper can publish this body before its receipt/checkpoint.
            # Use its actual observed filename; never reconstruct content.
            reference = 'artifacts/' + path.name
            enumerated_artifacts.append(reference); self.scan(reference)
        while self.pending:
            self.check(); reference = self.pending.pop()
            self.copy_json(self.namespace / reference, reference.replace('/', '-'), reference=reference)
        if self.ledger_producer_seen:
            self.logical_runs.update(self.request_coordinates)
        if not self.preparations <= set(preparations) or not self.logical_runs <= set(ledgers):
            raise ValueError('referenced preparation receipt or application ledger missing')
        if not self.references and (actions or preparations or ledgers or enumerated_artifacts):
            raise ValueError('cannot prove an empty known-reference closure')
        result = {'root_id': root_id, 'root_records': roots, 'action_records': actions,
            'preparation_receipts': preparations, 'ledgers': ledgers,
            'ledger_not_created_yet': [{'logical_run': logical, 'ledger': ledger,
                'proof': 'owned snapshot_request input; no completed prepare/plan/downstream creation promise'}
                for ledger, logical in sorted(self.request_coordinates.items()) if ledger not in ledgers],
            'enumerated_artifacts': enumerated_artifacts,
            'references': sorted(self.references), 'files': self.files,
            'bytes': self.bytes, 'nodes': self.nodes, 'rows': self.rows,
            'directory': str(self.target), 'status': 'captured', 'engine_database': str(engine)}
        if reconciliations:
            result['reconciliations'] = reconciliations
        if registry is not None:
            result['registry'] = registry
        (self.target / 'closure.json').write_bytes(admission.canonical(result)); self.check()
        return result
