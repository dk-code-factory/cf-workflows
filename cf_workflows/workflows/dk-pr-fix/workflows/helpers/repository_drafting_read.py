"""Fixed ORIGINAL helper reader. No dispatcher, writer, subprocess or public run.

The eventual host caller supplies protected workspace/state/source coordinates.
Only a staged request reference and the engine-carried original proof are data.
Canonical rollback journals need no auxiliaries. WAL headers require the exact
existing WAL/SHM pair; no copied, immutable or checkpointed reader database.
"""
import hashlib
import os
from pathlib import Path
import re
import stat

from prfix import core, repository_drafting as local


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class _OriginalFiles:
    """Hold this reader's exact no-follow ancestry and original state-file leases."""
    def __init__(self, namespace):
        self.directories, self.files = [], []
        self.base = Path(namespace)
        self.root = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.handles = [self.root]
        self.parent = self.root
        try:
            for name in self.base.parts[1:]:
                self.parent = self._directory(self.parent, name)
        except BaseException:
            self.close()
            raise

    def _directory(self, parent, name):
        descriptor = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        self.handles.append(descriptor)
        info = os.fstat(descriptor)
        # Directory mtime/size can vary for unrelated immutable artifact additions;
        # its original inode, mode and ownership must remain attached to this name.
        original = (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid)
        self.directories.append((parent, name, descriptor, original))
        return descriptor

    def pin(self, relative, limit=None):
        parts = Path(relative).parts
        if not parts or Path(relative).is_absolute() or any(p in ('.','..') for p in parts):
            raise ValueError('original reader path differs')
        parent = self.parent
        for name in parts[:-1]:
            parent = self._directory(parent, name)
        before = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.geteuid()
                or before.st_nlink != 1 or stat.S_IMODE(before.st_mode) & 0o077
                or limit is not None and before.st_size > limit):
            raise ValueError('original reader requires bounded private owned regular state files')
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
        self.handles.append(descriptor)
        if _identity(os.fstat(descriptor)) != _identity(before):
            raise ValueError('original state file changed at open')
        content = self._hash(descriptor)
        self.files.append((parent,parts[-1],descriptor,_identity(before),content))
        self.check()
        return descriptor

    @staticmethod
    def _hash(descriptor):
        result, position = hashlib.sha256(), 0
        while True:
            data = os.pread(descriptor, 64 << 10, position)
            if not data:
                return result.hexdigest()
            result.update(data)
            position += len(data)

    def check(self):
        for parent,name,descriptor,before in self.directories:
            identity = lambda s: (s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid)
            if identity(os.fstat(descriptor)) != before or identity(os.stat(name,dir_fd=parent,follow_symlinks=False)) != before:
                raise ValueError('original state ancestry changed')
        for parent,name,descriptor,before,content in self.files:
            if (_identity(os.fstat(descriptor)) != before or
                    _identity(os.stat(name,dir_fd=parent,follow_symlinks=False)) != before or
                    self._hash(descriptor) != content):
                raise ValueError('original state bytes or identity changed during read: ' + name)

    def close(self):
        for descriptor in reversed(self.handles):
            os.close(descriptor)
        self.handles.clear()


def _schema(db):
    # Compare the ORIGINAL core's declared current table SQL, including all
    # constraints. SQLite alone owns implicit PK/UNIQUE indexes; no extra schema.
    normalize = lambda sql: re.sub(r'\s+', '', re.sub(r'IF\s+NOT\s+EXISTS\s+', '', sql, flags=re.I)).lower()
    expected = {}
    for statement in core.SCHEMA.split(';'):
        if statement.strip():
            name = re.search(r'CREATE TABLE IF NOT EXISTS (\w+)',statement).group(1)
            expected[name] = normalize(statement)
    tables = {}
    for kind,name,table,sql in db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master'):
        if kind == 'table':
            tables[name] = normalize(sql)
        elif not (kind == 'index' and table in expected and sql is None and
                  re.fullmatch(r'sqlite_autoindex_'+re.escape(table)+r'_\d+',name)):
            raise ValueError('original ledger schema differs')
    if tables != expected or db.execute('PRAGMA user_version').fetchone()[0] != core.SCHEMA_VERSION:
        raise ValueError('original ledger schema or version differs')


def read(root, request_reference, proof):
    """Return a draft solely from the original current accepted native chain."""
    proof = local.public_proof(proof)
    if not isinstance(request_reference,str) or not re.fullmatch(r'requests/[0-9a-f]{64}\.json',request_reference):
        raise ValueError('original staged request reference differs')
    namespace = core.state_directory(root)
    held = _OriginalFiles(namespace)
    try:
        request_fd = held.pin(request_reference, core.MAX_JSON)
        data = os.pread(request_fd,core.MAX_JSON+1,0)
        request = local.validate_request(core.bounded_json(data))
        if (data != core.canonical(request) or request_reference != 'requests/'+hashlib.sha256(data).hexdigest()+'.json'):
            raise ValueError('original staged request bytes differ')
        held.pin(proof['plan'],16 << 20)
        plan = core.read_artifact(root,proof['plan'])
        local.validate_plan(root,plan,plan.get('execution_fingerprint'))
        if (request != plan['target']['request'] or proof['logical_run'] != plan['logical_run']
                or proof['plan_fingerprint'] != plan['fingerprint'] or proof['target_digest'] != core.digest(plan['target'])):
            raise ValueError('original staged request, plan and proof association differs')
        database = core.ledger_path(namespace,plan['logical_run'])
        # Read the exact pinned canonical header before SQLite. WAL-format
        # files require their genuine pair. A clean rollback-format original
        # uses mode=ro without creating any journal; hot/mixed state refuses.
        database_fd = held.pin(database.relative_to(namespace).as_posix())
        header = os.pread(database_fd, 100, 0)
        auxiliaries = tuple(str(database)+suffix for suffix in ('-wal','-shm','-journal'))
        if len(header) != 100 or header[:16] != b'SQLite format 3\0':
            raise ValueError('original canonical database header differs')
        if header[18:20] == b'\x02\x02':
            if not all(os.path.lexists(path) for path in auxiliaries[:2]) or os.path.lexists(auxiliaries[2]):
                raise ValueError('original read-only ledger auxiliaries are unavailable')
            suffixes = ('-wal','-shm')
        elif header[18:20] == b'\x01\x01' and not any(os.path.lexists(path) for path in auxiliaries):
            suffixes = ()
        else:
            raise ValueError('original canonical database journal state differs')
        for suffix in suffixes:
            held.pin(database.relative_to(namespace).as_posix()+suffix)
        with core.Ledger(root,plan['logical_run'],None,read_only=True) as ledger:
            ledger.db.execute('BEGIN')
            try:
                _schema(ledger.db)
                if local.bound_plan(ledger) != plan or local._owner(ledger,plan,proof['plan'])[1] is None:
                    raise ValueError('original plan ownership differs')
                row = ledger.db.execute('SELECT * FROM operations WHERE id=?',(proof['completion_operation'],)).fetchone()
                fingerprint = core.digest([plan['fingerprint'],{'plan':proof['plan']}])
                if (row is None or row['kind'] != 'completion' or row['input'] != fingerprint or row['state'] != 'complete'):
                    raise ValueError('original completion operation differs')
                held.pin(row['result'],16 << 20)
                for claim in ledger.db.execute('SELECT assignment,report FROM claims WHERE task=?',(plan['tasks'][0]['id'],)):
                    held.pin(claim['assignment'],16 << 20)
                    if claim['report']:
                        held.pin(claim['report'],16 << 20)
                # Reconstruct the exact self-reference omitted from the original
                # result's content hash with the original action reader.
                from action import _retained_result
                retained = _retained_result(root,row['result'])
                output = local.completion(root,ledger,plan,plan_reference=proof['plan'],operation=proof['completion_operation'])
                expected = {'operation':proof['completion_operation'],'input':fingerprint,
                    'result':{'output':output,'evidence':{'operation':proof['completion_operation'],
                        'input':fingerprint,'artifact':row['result']}}}
                if (core.canonical(retained) != core.canonical(expected) or not output['complete']
                        or core.canonical(output['repository_drafting']) != core.canonical(proof)):
                    raise ValueError('original current completion artifact or proof differs')
                wrapper = core.read_artifact(root,proof['reports'][0])
                result = {'complete':True,'ready':False,'clean_review':False,'provisional':False,
                    'local_draft':wrapper['report']['deliverables']['draft'], 'repository':plan['target']['repository'],
                    'logical_run':plan['logical_run'],'plan':proof['plan'],'reports':proof['reports'],'proof':proof}
                if len(core.canonical(result)) > core.MAX_JSON:
                    raise ValueError('original draft response exceeds byte bound')
                local.validate_plan(root,plan,plan['execution_fingerprint'])
                held.check()
                if not suffixes and any(os.path.lexists(path) for path in auxiliaries):
                    raise ValueError('original canonical journal appeared during read')
                return result
            finally:
                ledger.db.rollback()
    finally:
        held.close()


def _kernel_readonly():
    """Actual child-only Linux Landlock, before any SQLite connection opens.

    Reuses the accepted original read-only audit's ABI3 write-denial mechanism.
    Read/execute beneath / permits original Git/source checks, never file writes.
    ABI3 does not mediate chmod/chown/timestamps; this fixed program calls none.
    """
    import ctypes
    if os.uname().machine != 'x86_64':
        raise ValueError('original reader requires the supported Linux Landlock ABI')
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    abi = libc.syscall(444, ctypes.c_void_p(), ctypes.c_size_t(0), ctypes.c_uint(1))
    if abi < 3:
        raise ValueError('original reader requires Landlock ABI3 without a weaker fallback')

    class Ruleset(ctypes.Structure):
        _fields_ = [('handled_access_fs', ctypes.c_uint64)]

    class PathBeneath(ctypes.Structure):
        _fields_ = [('allowed_access', ctypes.c_uint64), ('parent_fd', ctypes.c_int32)]

    rules = Ruleset((1 << 15) - 1)
    descriptor = libc.syscall(444, ctypes.byref(rules), ctypes.sizeof(rules), 0)
    if descriptor < 0:
        raise OSError(ctypes.get_errno(), 'original reader Landlock ruleset refused')
    directory = os.open('/', os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    sink = os.open('/dev/null', os.O_PATH | os.O_NOFOLLOW)
    try:
        device = os.fstat(sink)
        if (not stat.S_ISCHR(device.st_mode) or device.st_rdev != os.makedev(1,3)
                or _identity(device) != _identity(os.stat('/dev/null',follow_symlinks=False))):
            raise ValueError('original Git null sink is not the exact character device')
        sink_rule = PathBeneath((1 << 1) | (1 << 2), sink)
        if libc.syscall(445, descriptor, 1, ctypes.byref(sink_rule), 0) != 0:
            raise OSError(ctypes.get_errno(), 'original Git null-sink rule refused')
        rule = PathBeneath((1 << 0) | (1 << 2) | (1 << 3), directory)
        if (libc.syscall(445, descriptor, 1, ctypes.byref(rule), 0) != 0 or
                libc.prctl(38, 1, 0, 0, 0) != 0 or libc.syscall(446, descriptor, 0) != 0):
            raise OSError(ctypes.get_errno(), 'original reader kernel read-only restriction refused')
    finally:
        os.close(sink)
        os.close(directory)
        os.close(descriptor)
    return abi


def main():
    """Fixed stdin protocol only; no executable/module/operation/path selection."""
    import sys
    if len(sys.argv) != 1:
        raise ValueError('original reader takes no command selectors')
    value = core.bounded_json(sys.stdin.buffer.read(core.MAX_JSON + 1))
    if (not isinstance(value, dict) or set(value) != {'version','kind','request','proof'}
            or type(value['version']) is not int or value['version'] != 1
            or value['kind'] != 'repository-drafting-reader-v1'):
        raise ValueError('closed original reader input differs')
    local.public_proof(value['proof'])
    abi = _kernel_readonly()
    result = read(Path.cwd(), value['request'], value['proof'])
    output = core.canonical({'version':1, 'kind':'repository-drafting-reader-v1',
                             'result':result, 'landlock_abi':abi})
    if len(output) > core.MAX_JSON:
        raise ValueError('original reader response exceeds byte bound')
    sys.stdout.buffer.write(output + b'\n')


if __name__ == '__main__':
    import sys
    try:
        main()
    except Exception as error:
        sys.stderr.buffer.write(core.canonical({'type':type(error).__name__, 'error':str(error)[:1024]}) + b'\n')
        raise SystemExit(1)
