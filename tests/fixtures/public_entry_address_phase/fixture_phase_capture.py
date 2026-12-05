"""Fixed test-derived legacy helper observer. Never installed in shipping source."""
import fcntl
from contextlib import contextmanager
import threading
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time

from prfix import capture
from prfix.core import canonical, state_directory
from prfix.runtime_controls import _rpc

BODY = 1 << 20
PHASE_BYTES = 4 << 20
LEGACY_BYTES = 4 << 20
TOTAL_BYTES = 8 << 20
ROWS = 2048
CELLS = 128
OPERATIONS = {'snapshot_request', 'prepare', 'alignment_gate', 'claim', 'task_status',
              'decisions_gate', 'decisions_status', 'coverage', 'completion'}
COORDINATES = {'invoke': ('workflows/helper.yml', 'action', 'action'),
               'native_accept': ('workflows/native.yml', 'accept', 'accepted')}
KINDS = {'pending', 'authenticated', 'gh_request', 'gh_response', 'returned', 'failed'}
BUDGET = {'version': 1, 'phase_bytes': PHASE_BYTES, 'legacy_bytes': LEGACY_BYTES,
          'aggregate_bytes': TOTAL_BYTES, 'rows': ROWS, 'cells': CELLS}


class Refused(ValueError):
    pass


def require(value):
    if not value:
        raise Refused('fixed phase capture refused')


def identity(info):
    return tuple(getattr(info, key) for key in ('st_dev', 'st_ino', 'st_mode', 'st_uid', 'st_nlink'))


def opened(path, directory=False):
    path = Path(path)
    require(path.is_absolute() and path == Path(os.path.abspath(path)))
    fds = [os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)]
    try:
        for part in path.parts[1:-1]:
            fds.append(os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fds[-1]))
        parent = os.fstat(fds[-1])
        require(parent.st_uid == os.getuid() and stat.S_IMODE(parent.st_mode) == 0o700)
        fd = os.open(path.name, (os.O_RDONLY | os.O_DIRECTORY if directory else os.O_RDWR | os.O_APPEND)
                     | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fds[-1])
        fds.append(fd)
        info = os.fstat(fd)
        require(info.st_uid == os.getuid() and
                (stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700 if directory else
                 stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1))
        for index, part in enumerate(path.parts[1:]):
            require(identity(os.stat(part, dir_fd=fds[index], follow_symlinks=False)) == identity(os.fstat(fds[index + 1])))
        fds.pop()
        return fd
    finally:
        for fd in reversed(fds):
            os.close(fd)


def read(path, bound=BODY):
    fd = opened(path)
    try:
        before = os.fstat(fd)
        require(before.st_size <= bound)
        raw = os.read(fd, bound + 1)
        after = os.fstat(fd)
        require(len(raw) == before.st_size and len(raw) <= bound and
                (identity(before), before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
                (identity(after), after.st_size, after.st_mtime_ns, after.st_ctime_ns))
        return raw
    finally:
        os.close(fd)


def strict(raw):
    require(len(raw) <= BODY)
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result); result[key] = value
        return result
    value = json.loads(raw, object_pairs_hook=pairs,
                       parse_constant=lambda _: (_ for _ in ()).throw(Refused('nonfinite phase data')))
    def walk(item, depth=0):
        require(depth <= 32)
        if isinstance(item, dict):
            for child in item.values(): walk(child, depth + 1)
        elif isinstance(item, list):
            for child in item: walk(child, depth + 1)
    walk(value)
    return value


class Journal:
    def __init__(self, workspace):
        self.root = state_directory(workspace) / 'fixture-observations' / 'phase'
        self.fd = opened(self.root, directory=True)
        self.coordinate = identity(os.fstat(self.fd))
        self.lock = None
        self.thread_lock = threading.Lock()
        try:
            self.lock = opened(self.root / 'lock')
            self.deadline = time.monotonic() + 2
            while True:
                try:
                    fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB); break
                except BlockingIOError:
                    require(time.monotonic() < self.deadline); time.sleep(.002)
            require(read(self.root / 'budget.json') == canonical(BUDGET))
            self.rows, self.bytes, self.cells = self.inventory()
            self.coordinates = {}
            for name in ('journal.jsonl', 'budget.json', 'lock', 'cells'):
                pinned = opened(self.root / name, directory=name == 'cells')
                try: self.coordinates[name] = identity(os.fstat(pinned))
                finally: os.close(pinned)
        except BaseException:
            self.close(); raise

    @contextmanager
    def transaction(self):
        # Same original hook deadline: never lock across prior_run/child wait.
        remaining = self.deadline - time.monotonic()
        require(remaining > 0 and self.thread_lock.acquire(timeout=remaining))
        try:
            require(time.monotonic() < self.deadline)
            yield
            require(time.monotonic() < self.deadline)
        finally:
            self.thread_lock.release()

    def close(self):
        if self.lock is not None:
            os.close(self.lock); self.lock = None
        if self.fd is not None:
            os.close(self.fd); self.fd = None

    def inventory(self):
        require(set(os.listdir(self.fd)) == {'lock', 'budget.json', 'journal.jsonl', 'cells'})
        cells_fd = opened(self.root / 'cells', directory=True)
        try:
            names = os.listdir(cells_fd); require(len(names) <= CELLS)
        finally:
            os.close(cells_fd)
        total = 0
        for name in names:
            require(re.fullmatch('[0-9a-f]{64}', name))
            raw = read(self.root / 'cells' / name)
            require(hashlib.sha256(raw).hexdigest() == name); total += len(raw)
        raw = read(self.root / 'journal.jsonl', PHASE_BYTES)
        require(not raw or raw.endswith(b'\n'))
        lines = raw.splitlines(); require(len(lines) <= ROWS)
        for line in lines:
            row = strict(line)
            require(type(row) is dict and set(row) == {'version', 'hook', 'kind', 'data'}
                    and type(row['version']) is int and row['version'] == 1 and type(row['hook']) is int and row['hook'] > 0
                    and row['kind'] in KINDS and type(row['data']) is dict)
            data, kind = row['data'], row['kind']
            keys = {'pending': {'request'}, 'authenticated': {'request', 'identity'},
                    'gh_request': {'ordinal', 'request'}, 'returned': {'response'}, 'failed': {'error'}}
            if kind == 'gh_response':
                require(set(data) in ({'ordinal', 'stdout'}, {'ordinal', 'error'}))
                if 'error' in data:
                    error = data['error']
                    require(type(error) is dict and set(error) == {'type', 'code', 'stdout', 'stderr'}
                            and error['type'] in ('CommandFailed', 'TimeoutError', 'OSError', 'ValueError', 'other')
                            and (error['code'] is None or type(error['code']) is int)
                            and error['stderr'] == 'not retained by original capture.run'
                            and (error['stdout'] is None or error['stdout'] in names))
            else:
                require(set(data) == keys[kind])
            if kind == 'failed':
                require(data['error'] in ('Refused', 'CommandFailed', 'TimeoutError', 'OSError', 'ValueError', 'other'))
            for key in ('request', 'identity', 'response', 'stdout'):
                if key in data: require(type(data[key]) is str and data[key] in names)
            if 'ordinal' in data: require(type(data['ordinal']) is int and 0 < data['ordinal'] <= ROWS)
        total += len(raw) + len(read(self.root / 'budget.json')) + len(read(self.root / 'lock'))
        require(total <= PHASE_BYTES)
        return lines, total, set(names)

    def verify(self):
        fd = opened(self.root, directory=True)
        try: require(identity(os.fstat(fd)) == self.coordinate)
        finally: os.close(fd)
        for name, coordinate in self.coordinates.items():
            pinned = opened(self.root / name, directory=name == 'cells')
            try: require(identity(os.fstat(pinned)) == coordinate)
            finally: os.close(pinned)

    def safe(self, raw, secrets):
        require(type(raw) is bytes and len(raw) <= BODY)
        require(all(not secret or secret.encode() not in raw for secret in secrets))
        return raw

    def cell(self, raw, secrets):
        raw = self.safe(raw, secrets); name = hashlib.sha256(raw).hexdigest()
        self.verify()
        if name in self.cells:
            require(read(self.root / 'cells' / name) == raw)
            return name
        require(len(self.cells) < CELLS and self.bytes + len(raw) <= PHASE_BYTES)
        cells_fd = opened(self.root / 'cells', directory=True)
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=cells_fd)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw); stream.flush(); os.fsync(stream.fileno())
            os.fsync(cells_fd)
        finally: os.close(cells_fd)
        require(read(self.root / 'cells' / name) == raw)
        self.cells.add(name); self.bytes += len(raw)
        return name

    def append(self, hook, kind, data):
        require(kind in KINDS and len(self.rows) < ROWS)
        raw = canonical({'version': 1, 'hook': hook, 'kind': kind, 'data': data}) + b'\n'
        require(len(raw) <= BODY and self.bytes + len(raw) <= PHASE_BYTES)
        self.verify()
        prefix = b''.join(line + b'\n' for line in self.rows)
        require(read(self.root / 'journal.jsonl', PHASE_BYTES) == prefix)
        fd = opened(self.root / 'journal.jsonl')
        try:
            require(identity(os.fstat(fd)) == self.coordinates['journal.jsonl']
                    and os.fstat(fd).st_size == len(prefix))
            with os.fdopen(fd, 'ab', closefd=False) as stream:
                stream.write(raw); stream.flush(); os.fsync(stream.fileno())
            expected = prefix + raw
            require(os.pread(fd, len(expected) + 1, 0) == expected)
            self.verify()
            require(read(self.root / 'journal.jsonl', PHASE_BYTES) == expected)
            self.verify()
        finally: os.close(fd)
        self.rows.append(raw.rstrip(b'\n')); self.bytes += len(raw)


def authenticated(value, envelope, operation):
    require(type(value) is dict and set(value) == {'version', 'phase', 'original_action', 'runtime_owner',
        'root_run_id', 'native_plan_identity', 'package', 'provenance'})
    require(type(value['version']) is int and value['version'] == 1 and value['phase'] == envelope['phase'])
    original, context = value['original_action'], envelope['context']
    fields = ('run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation')
    require(type(original) is dict and set(original) == {'workflow', *fields})
    require((original['workflow'], original['job_id'], original['step_id']) == COORDINATES[operation])
    require(all(type(original[k]) is type(context[k]) and original[k] == context[k] for k in fields))
    require(type(value['runtime_owner']) is dict and set(value['runtime_owner']) == {'run_id', 'generation'}
            and type(value['runtime_owner']['run_id']) is str
            and re.fullmatch('[0-9a-f]{32}', value['runtime_owner']['run_id'])
            and type(value['runtime_owner']['generation']) is int and value['runtime_owner']['generation'] >= 1
            and value['runtime_owner'] == envelope['runtime_owner'])
    for key in ('run_id', 'attempt_id'):
        require(type(context[key]) is str and re.fullmatch('[0-9a-f]{32}', context[key]))
    require(type(context['operation_key']) is str and re.fullmatch('[0-9a-f]{64}', context['operation_key']))
    for key in ('iteration', 'attempt', 'generation'):
        require(type(context[key]) is int and context[key] >= (0 if key == 'iteration' else 1))
    require(type(value['root_run_id']) is str and re.fullmatch('[0-9a-f]{32}', value['root_run_id']))
    require(type(value['native_plan_identity']) is str and re.fullmatch('[0-9a-f]{64}', value['native_plan_identity']))
    package, provenance = value['package'], value['provenance']
    require(type(package) is dict and set(package) == {'name', 'version', 'engine_version', 'skill',
        'workflow', 'digest', 'host_digest'})
    require(package['name'] == 'cf-workflows' and package['skill'] == 'dk-pr-feedback-address'
            and package['workflow'] == 'workflows/feedback-address.yml')
    require(type(provenance) is dict and set(provenance) <= {'version', 'request_id', 'request_digest',
        'workspace_digest', 'source_digest', 'host_digest', 'skill', 'native_role', 'purpose', 'correlation_key',
        'admission_id', 'result_workflow', 'result_job', 'result_step'})
    require(type(provenance.get('version')) is int and provenance['version'] == 1 and provenance.get('purpose') == 'workflow'
            and provenance.get('skill') == package['skill'] and provenance.get('host_digest') == package['host_digest'])
    for value in [package['digest'], package['host_digest'], *[provenance.get(k) for k in
            ('request_digest', 'workspace_digest', 'source_digest', 'host_digest')]]:
        require(type(value) is str and re.fullmatch('[0-9a-f]{64}', value))
    require(provenance.get('native_role') in ('codex', 'claude')
            and all(type(package[k]) is str and 0 < len(package[k]) <= 128 for k in ('version', 'engine_version')))
    require(type(provenance.get('request_id')) is str and 0 < len(provenance['request_id']) <= 128)
    require(all(provenance.get(k, '') == '' for k in ('correlation_key', 'admission_id', 'result_workflow', 'result_job', 'result_step')))


def observed(original):
    """Decorator installed only by the fixed test-derived source stager."""
    def call(operation, envelope, root=None, provider=None):
        require(operation in COORDINATES and type(envelope) is dict and set(envelope) <=
            {'protocol', 'phase', 'context', 'runtime_owner', 'input', 'checkpoint', 'task_state'})
        require(envelope.get('protocol') == 'action-v1' and envelope.get('phase') in
                ('bindings', 'execute', 'validate_checkpoint'))
        require(type(envelope.get('input')) is dict)
        if operation == 'invoke':
            require(set(envelope['input']) == {'operation', 'payload'} and
                    envelope['input']['operation'] in OPERATIONS and type(envelope['input']['payload']) is dict)
        require(type(envelope.get('context')) is dict and set(envelope['context']) ==
            {'run_id', 'job_id', 'step_id', 'iteration', 'attempt_id', 'attempt', 'generation',
             'operation_key', 'execution_fingerprint', 'credential_refs'})
        require(type(envelope.get('runtime_owner')) is dict and set(envelope['runtime_owner']) == {'run_id', 'generation'})
        descriptor = envelope.get('task_state')
        require(type(descriptor) is dict and set(descriptor) <= {'socket', 'token', 'group'}
                and descriptor.get('socket') == '/engine-task-state/rpc.sock'
                and type(descriptor.get('token')) is str and re.fullmatch('[0-9a-f]{64}', descriptor['token']))
        secrets = (descriptor['token'], os.environ.get('GH_TOKEN', ''), os.environ.get('GH_ENTERPRISE_TOKEN', ''))
        request = {k: v for k, v in envelope.items() if k != 'task_state'}
        request = {**request, 'context': {k: v for k, v in envelope['context'].items() if k != 'credential_refs'}}
        journal = Journal(Path(root or Path.cwd()))
        hook = 1 + sum(strict(line)['kind'] == 'pending' for line in journal.rows)
        prior_run = capture.run
        try:
            request_ref = journal.cell(canonical({'operation': operation, 'request': request}), secrets)
            journal.append(hook, 'pending', {'request': request_ref})
            identity_value = _rpc(descriptor, {'operation': 'get_current_run'}, journal.deadline)
            authenticated(identity_value, envelope, operation)
            identity_ref = journal.cell(canonical(identity_value), secrets)
            journal.append(hook, 'authenticated', {'request': request_ref, 'identity': identity_ref})
            def run(workspace, argv, data=None, **bounds):
                if argv[:1] != ['gh']:
                    return prior_run(workspace, argv, data, **bounds)
                require(len(argv) <= 16 and all(type(v) is str and len(v) <= 16384 for v in argv))
                with journal.transaction():
                    argv_ref = journal.cell(canonical({'argv': argv, 'stdin': None if data is None else data.decode('utf-8')}), secrets)
                    ordinal = 1 + sum(strict(line)['kind'] == 'gh_request' for line in journal.rows)
                    journal.append(hook, 'gh_request', {'ordinal': ordinal, 'request': argv_ref})
                try:
                    result = prior_run(workspace, argv, data, **bounds)
                except BaseException as error:
                    try:
                        with journal.transaction():
                            response = {'type': type(error).__name__ if type(error).__name__ in
                                    ('CommandFailed', 'TimeoutError', 'OSError', 'ValueError') else 'other',
                                        'code': error.code if type(error) is capture.CommandFailed else None,
                                        'stdout': journal.cell(error.stdout, secrets) if type(error) is capture.CommandFailed else None,
                                        'stderr': 'not retained by original capture.run'}
                            journal.append(hook, 'gh_response', {'ordinal': ordinal, 'error': response})
                    except BaseException: pass  # Pending request still refuses; preserve original error.
                    raise
                with journal.transaction():
                    response_ref = journal.cell(result, secrets)
                    journal.append(hook, 'gh_response', {'ordinal': ordinal, 'stdout': response_ref})
                return result
            capture.run = run
            result = original(operation, envelope, root, provider)
            result_ref = journal.cell(canonical(result), secrets)
            journal.append(hook, 'returned', {'response': result_ref})
            return result
        except BaseException as error:
            try: journal.append(hook, 'failed', {'error': type(error).__name__ if type(error).__name__ in
                    ('Refused', 'CommandFailed', 'TimeoutError', 'OSError', 'ValueError') else 'other'})
            except BaseException: pass
            raise
        finally:
            capture.run = prior_run
            journal.close()
    return call
