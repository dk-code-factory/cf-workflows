"""Typed retention of original issue assessment scratch; no engine execution."""
from . import persistence
from contextlib import closing, contextmanager
from pathlib import Path
import re
import hashlib
import sqlite3
import os
import stat
import tempfile

from . import admission, alignment, installed_issue_journal, helper_sources


def binding(namespace, key, read_artifact, issue_identity):
    """Join one physical scratch coordinate to the original compiler and owner evidence."""
    return _binding(namespace,key,read_artifact,issue_identity)[0]


def _binding(namespace,key,read_artifact,issue_identity):
    """Private owner observation plus its exact canonical journal and DB/WAL cut."""
    namespace = Path(namespace)
    matches = []
    for path in sorted((namespace / 'runs').glob('*.sqlite')):
        with _read_store(path) as (db,cut):
            row = db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',
                             (admission.digest(['issue_assessment_owner', key]),)).fetchone()
            if row is None:
                continue
            admission.require(row[1:4] == ('issue_assessment_owner', key, 'complete'),
                              'issue_assessment', 'assessment owner operation differs')
            marker = read_artifact(namespace, row[4])
            admission.fields(marker, 'issue assessment marker', ('version', 'kind', 'owner', 'key', 'path', 'parent', 'directory'))
            admission.require(type(marker['version']) is int and marker['version'] == 1 and
                marker['kind'] == 'issue-assessment-owner-v1' and marker['key'] == key and
                marker['path'] == 'issue-assessments/' + key and all(isinstance(marker[k], list) and len(marker[k]) == 4
                and all(type(v) is int and v >= 0 for v in marker[k]) and marker[k][-1] == 0o700
                for k in ('parent', 'directory')), 'issue_assessment', 'assessment marker association differs')
            owner = read_artifact(namespace, marker['owner'])
            admission.fields(owner, 'issue original owner', ('version', 'kind', 'plan', 'repository', 'request',
                'logical_run', 'occurrence', 'execution_fingerprint', 'root_run_id', 'native_plan_identity', 'package', 'provenance'))
            admission.require(admission.digest(owner) == key, 'issue_assessment', 'assessment owner key differs')
            prepared = db.execute("SELECT id,kind,input,state,result FROM operations WHERE kind='issue_prepare_binding'").fetchall()
            admission.require(len(prepared) == 1, 'issue_assessment', 'assessment compiler owner missing')
            plan = read_artifact(namespace, prepared[0][4])
            run = issue_identity(plan)
            admission.require(prepared[0][:4] == (admission.digest(['issue_prepare_binding', run]), 'issue_prepare_binding',
                plan['fingerprint'], 'complete') and path.stem == hashlib.sha256(run.encode()).hexdigest(),
                'issue_assessment', 'assessment compiler operation differs')
            original_owner = db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',
                (admission.digest(['issue_original_owner', plan['fingerprint']]),)).fetchone()
            source = db.execute('SELECT id,kind,input,state,result FROM operations WHERE id=?',
                (admission.digest(['issue_original_capture', plan['fingerprint']]),)).fetchone()
            admission.require(original_owner is not None and original_owner[1:] == ('issue_original_owner',
                admission.digest(owner), 'complete', marker['owner']) and source is not None,
                'issue_assessment', 'original authenticated owner/capture missing')
            original = read_artifact(namespace, source[4])
            scope = installed_issue_journal._H.journal(original)
            admission.require(source[1:4] == ('issue_original_capture', admission.digest([owner, original]), 'complete')
                and original['attempted'] and owner['version'] == 1 and owner['kind'] == 'issue-alternatives-original-owner'
                and owner['plan'] == plan['fingerprint'] and owner['logical_run'] == run
                and owner['repository'] == plan['repository'] and owner['request'] == admission.digest(plan['issue_request'])
                and owner['occurrence'] == plan['tasks'][0]['id'] and owner['execution_fingerprint'] == plan['execution_fingerprint']
                and re.fullmatch('[0-9a-f]{32}', owner['root_run_id'])
                and owner['native_plan_identity'] == original['workflow']['expected_identity']
                and owner['package'] == original['binding']['identity']
                and owner['provenance'] == {'version': 1, 'request_id': scope['request_id'], 'request_digest': scope['request_digest'],
                    'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
                    'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'], 'skill': scope['skill'],
                    'purpose': 'workflow'} and original['issue']['logical_run'] == run
                and original['issue']['request_document_sha256'] == owner['request'],
                'issue_assessment', 'assessment original capture association differs')
            journal = installed_issue_journal._H.read(namespace, 'issue-original-attempts/' + original['issue']['nonce'] + '.json')
            admission.require(journal == original, 'issue_assessment', 'original assessment journal changed')
            restore_rows = [dict(zip(('id', 'kind', 'input', 'state', 'result'), values)) for values in db.execute(
                'SELECT id,kind,input,state,result FROM operations WHERE kind=? ORDER BY rowid', (_CODEC.KIND,))]
            _CODEC.chain(restore_rows, owner=owner, marker=marker, marker_reference=row[4],
                namespace=original['issue']['namespace'], read=lambda reference: read_artifact(namespace, reference))
            journal=[dict(zip(('id','kind','input','state','result'),values)) for values in db.execute(
                'SELECT id,kind,input,state,result FROM operations ORDER BY rowid')]
            matches.append(({'plan': plan, 'owner': owner, 'marker': marker, 'marker_reference': row[4],
                'run_path': path, 'original': original},journal,cut))
    admission.require(len(matches) == 1, 'issue_assessment', 'assessment requires exactly one original owner')
    return matches[0]


def check(db, key, namespace, read_artifact, issue_identity):
    bound = binding(namespace, key, read_artifact, issue_identity)
    expected = {'suite': admission.SUITE, 'kind': 'alignment_state', 'logical_run': 'issue',
                'subject': 'repository:' + bound['plan']['repository'], 'scope': 'whole-problem'}
    admission.require(dict(db.execute('SELECT key,value FROM meta')) == expected,
                      'issue_assessment', 'assessment metadata differs from its original owner')
    def objects(connection):
        return {(kind, name, table): re.sub(r'\s+', ' ', sql.replace('IF NOT EXISTS ', '')).strip() if sql else None
            for kind, name, table, sql in connection.execute('SELECT type,name,tbl_name,sql FROM sqlite_master')}
    with closing(persistence.connect(':memory:')) as expected_db:
        expected_db.executescript(alignment.SCHEMA + ';' + alignment.ANSWERS)
        admission.require(objects(db) == objects(expected_db), 'issue_assessment', 'assessment schema differs')
    return bound


def _codec():
    import types
    source = installed_issue_journal._ROOT / 'workflows/helpers/prfix/issue_restore.py'
    module = types.ModuleType('_issue_assessment_restore_codec')
    module._PERSISTENCE = persistence
    exec(compile(helper_sources.read('issue_restore', installed_issue_journal._ROOT), str(source), 'exec'), module.__dict__)
    return module


_CODEC = _codec()


def disposition_binding(namespace, key, read_artifact, issue_identity):
    """Historical association only; no engine or helper mutation authority."""
    bound,original_rows,original_cut=_binding(namespace,key,read_artifact,issue_identity)
    with _read_store(bound['run_path']) as (db,cut):
        rows=[dict(zip(('id','kind','input','state','result'),row)) for row in db.execute(
            'SELECT id,kind,input,state,result FROM operations ORDER BY rowid')]
    admission.require(rows==original_rows and cut==original_cut,'issue_assessment',
        'original assessment owner and disposition cuts differ')
    owner,marker=bound['owner'],bound['marker']
    read=lambda reference:read_artifact(Path(namespace),reference)
    detail=_CODEC.disposition(rows,owner=owner,marker=marker,marker_reference=bound['marker_reference'],
        plan=bound['plan'],read=read)
    tip=_CODEC.absence_chain([row for row in rows if row['kind']==_CODEC.ABSENCE_KIND],owner=owner,
        marker=marker,marker_reference=bound['marker_reference'],namespace=bound['original']['issue']['namespace'],
        binding=detail,read=read)
    scratch=_CODEC.chain([row for row in rows if row['kind']==_CODEC.KIND],owner=owner,marker=marker,
        marker_reference=bound['marker_reference'],namespace=bound['original']['issue']['namespace'],read=read)
    return {**bound,'disposition':detail,'absence_tip':tip,'scratch_tip':scratch,'journal':rows}


def physical_absence(namespace,key,read_artifact,issue_identity,*,historical_copy=False):
    """Observe already-owned disposition geometry without completing uncertainty."""
    import os
    import stat
    namespace=Path(namespace);bound=disposition_binding(namespace,key,read_artifact,issue_identity)
    parent=namespace/'issue-assessments';directory=parent/key
    def identity(path):
        value=os.stat(path,follow_symlinks=False)
        admission.require(stat.S_ISDIR(value.st_mode) and value.st_uid==os.getuid() and
            stat.S_IMODE(value.st_mode)==0o700,'issue_assessment','absence directory must be owned and private')
        return [value.st_dev,value.st_ino,value.st_uid,stat.S_IMODE(value.st_mode)]
    actual_parent=identity(parent);actual_directory=None
    if bound['disposition']['state']=='uncertain' and os.path.lexists(directory):
        actual_directory=identity(directory)
        admission.require(not list(directory.iterdir()),'issue_assessment','pending disposition directory is not empty')
    else:
        admission.require(not os.path.lexists(directory),'issue_assessment','disposed directory still exists')
    tip=bound['absence_tip']
    expected=tip[1] if tip else (bound['scratch_tip'][1] if bound['scratch_tip'] else bound['disposition']['physical_marker'])
    admission.require(historical_copy or actual_parent==expected['parent'] and
        (actual_directory is None or actual_directory==expected['directory']),
        'issue_assessment','physical absence lacks original or suite-restore ownership')
    admission.require(identity(parent)==actual_parent and
        (identity(directory)==actual_directory and not list(directory.iterdir()) if actual_directory is not None
         else not os.path.lexists(directory)), 'issue_assessment','physical absence changed during read')
    return bound,actual_parent,actual_directory


@contextmanager
def _absence_copy(path):
    """Observe one stable DB/WAL cut without SQLite touching the source tree.

    mode=ro can create source WAL/SHM files. SQLite sees only private copies;
    committed WAL frames remain visible. This observation grants no ownership.
    """
    def version(info):
        return (info.st_dev,info.st_ino,info.st_mode,info.st_uid,info.st_gid,
                info.st_nlink,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
    held=[]
    directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    parent=os.fstat(directory)
    names=(path.name,path.name+'-wal',path.name+'-shm',path.name+'-journal')
    def observed(name):
        try:
            value=os.stat(name,dir_fd=directory,follow_symlinks=False)
        except FileNotFoundError:return None
        admission.require(stat.S_ISREG(value.st_mode) and value.st_nlink==1,
            'issue_assessment','disposition discovery requires regular unlinked source files')
        return version(value)
    def unchanged():
        current=os.stat(path.parent,follow_symlinks=False)
        admission.require((current.st_dev,current.st_ino,current.st_mode,current.st_uid,current.st_gid)==
            (parent.st_dev,parent.st_ino,parent.st_mode,parent.st_uid,parent.st_gid) and
            {name:observed(name) for name in names}==before,
            'issue_assessment','disposition discovery source changed')
    def read(fd,size,output=None):
        digest=hashlib.sha256();remaining=size
        while remaining:
            chunk=os.read(fd,min(65536,remaining))
            admission.require(bool(chunk),'issue_assessment','disposition discovery source shortened')
            remaining-=len(chunk);digest.update(chunk)
            if output is not None:output.write(chunk)
        admission.require(not os.read(fd,1),'issue_assessment','disposition discovery source grew')
        return digest.digest()
    try:
        before={name:observed(name) for name in names}
        admission.require(before[path.name] is not None,'issue_assessment','disposition discovery database missing')
        admission.require(before[names[3]] is None or before[names[3]][6]==0,
            'issue_assessment','disposition discovery requires rollback journal recovery')
        with tempfile.TemporaryDirectory(prefix='cf-issue-discovery-') as temporary:
            copied=Path(temporary)/path.name
            digests={}
            for name in names[:2]:
                if before[name] is None:continue
                fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory);held.append(fd)
                admission.require(version(os.fstat(fd))==before[name],
                    'issue_assessment','disposition discovery source changed before copy')
                with (Path(temporary)/name).open('xb') as output:
                    os.fchmod(output.fileno(),0o600)
                    digests[fd]=(read(fd,before[name][6],output),before[name][6])
                admission.require(version(os.fstat(fd))==before[name],
                    'issue_assessment','disposition discovery source changed during copy')
            unchanged()
            yield copied
            # A successful query cannot publish keys from a torn or replaced cut.
            unchanged()
            for fd,(digest,size) in digests.items():
                os.lseek(fd,0,os.SEEK_SET)
                admission.require(read(fd,size)==digest,
                    'issue_assessment','disposition discovery source bytes changed')
            unchanged()
    finally:
        for fd in reversed(held):os.close(fd)
        os.close(directory)


@contextmanager
def _read_store(path):
    """Historical rows from a stable private cut; never open source SQLite."""
    with _absence_copy(path) as copied:
        def version(item):
            try:value=os.stat(item,follow_symlinks=False)
            except FileNotFoundError:return None
            return (value.st_dev,value.st_ino,value.st_mode,value.st_uid,value.st_gid,
                value.st_nlink,value.st_size,value.st_mtime_ns,value.st_ctime_ns)
        source_versions=tuple(version(item) for item in (path.parent,path,
            Path(str(path)+'-wal'),Path(str(path)+'-shm'),Path(str(path)+'-journal')))
        cut=[]
        for item in (copied,Path(str(copied)+'-wal')):
            if item.exists():
                with item.open('rb') as stream:
                    cut.append((item.stat().st_size,hashlib.file_digest(stream,'sha256').hexdigest()))
            else:cut.append(None)
        with closing(persistence.connect(copied.as_uri()+'?mode=ro',uri=True)) as db:
            db.execute('PRAGMA query_only=ON')
            yield db,(source_versions,tuple(cut))


def _absence_keys(namespace):
    keys=set()
    for path in sorted((Path(namespace)/'runs').glob('*.sqlite')):
        if not re.fullmatch(r'[0-9a-f]{64}\.sqlite',path.name):continue
        with _absence_copy(path) as copied:
            with closing(persistence.connect(copied.as_uri()+'?mode=ro',uri=True)) as db:
                db.execute('PRAGMA query_only=ON')
                # Historical PR stores without operations cannot contain a
                # disposition; ordinary schema/identity validation still runs.
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'").fetchone() is None:
                    continue
                keys.update(row[0] for row in db.execute(
                    "SELECT input FROM operations WHERE kind='issue_assessment_disposition'"))
    admission.require(all(type(key) is str and re.fullmatch('[0-9a-f]{64}',key) for key in keys),
        'issue_assessment','invalid disposition owner key')
    return keys


def audit_absences(namespace,read_artifact,issue_identity,*,historical_copy=False):
    """Validate copied history or original live physical absence; never issue it."""
    pending=set()
    for key in sorted(_absence_keys(namespace)):
        if (Path(namespace)/'issue-assessments'/key/'issue.alignment.sqlite').exists():continue
        bound,_,_=physical_absence(namespace,key,read_artifact,issue_identity,historical_copy=historical_copy)
        if bound['disposition']['state']=='uncertain':pending.add(key)
    return pending


def _restore_absences(namespace,manifest,read_artifact,issue_identity,write_artifact):
    """Append physical bindings only inside the verified unpublished restore root."""
    import os
    import stat
    namespace=Path(namespace)
    for key in sorted(_absence_keys(namespace)):
        if (namespace/'issue-assessments'/key/'issue.alignment.sqlite').exists():continue
        bound=disposition_binding(namespace,key,read_artifact,issue_identity)
        owner,marker,detail=bound['owner'],bound['marker'],bound['disposition']
        prefix='mounted/'+owner['provenance']['workspace_digest']+'/'
        run='runs/'+bound['run_path'].name
        admission.require(manifest['stores'][prefix+run]=={'store':'run','schema_version':3,
            'sha256':hashlib.sha256(bound['run_path'].read_bytes()).hexdigest()},
            'issue_assessment','absence canonical store differs from verified backup')
        def identity(path):
            value=os.stat(path,follow_symlinks=False)
            admission.require(stat.S_ISDIR(value.st_mode) and value.st_uid==os.getuid() and
                stat.S_IMODE(value.st_mode)==0o700,'issue_assessment','restored absence must be private and owned')
            return [value.st_dev,value.st_ino,value.st_uid,stat.S_IMODE(value.st_mode)]
        parent=namespace/'issue-assessments';directory=parent/key
        parent_identity=identity(parent);directory_identity=None
        if detail['state']=='uncertain' and os.path.lexists(directory):
            directory_identity=identity(directory)
            admission.require(not list(directory.iterdir()),'issue_assessment','restored pending directory is not empty')
        else:admission.require(not os.path.lexists(directory),'issue_assessment','restored completed directory exists')
        proof={'version':1,'kind':_CODEC.ABSENCE_PROOF,'key':key,'owner':marker['owner'],
            'marker':bound['marker_reference'],'namespace':bound['original']['issue']['namespace'],
            'backup':write_artifact(namespace,manifest),'previous':bound['absence_tip'][0] if bound['absence_tip'] else None,
            'run_sha256':manifest['stores'][prefix+run]['sha256'],'disposition_intent':detail['intent'],
            'disposition_state':detail['state'],'disposition_result':detail['result'],
            'parent':parent_identity,'directory':directory_identity}
        if detail['state']=='uncertain' and directory_identity is None:
            proof.update(version=2,kind=_CODEC.UNKNOWN_ABSENCE_PROOF,geometry='uncertain-absent')
        reference=write_artifact(namespace,proof)
        with closing(persistence.connect(bound['run_path'].as_uri()+'?mode=rw',uri=True,isolation_level=None)) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                current=[dict(zip(('id','kind','input','state','result'),row)) for row in db.execute(
                    'SELECT id,kind,input,state,result FROM operations ORDER BY rowid')]
                admission.require(current==bound['journal'],'issue_assessment','copied disposition journal changed before authority commit')
                rows=[dict(zip(('id','kind','input','state','result'),row)) for row in db.execute(
                    'SELECT id,kind,input,state,result FROM operations WHERE kind=? ORDER BY rowid',(_CODEC.ABSENCE_KIND,))]
                row={'id':_CODEC.absence_operation(key,proof),'kind':_CODEC.ABSENCE_KIND,'input':admission.digest(proof),
                     'state':'complete','result':reference}
                _CODEC.absence_chain([*rows,row],owner=owner,marker=marker,marker_reference=bound['marker_reference'],
                    namespace=bound['original']['issue']['namespace'],binding=detail,
                    read=lambda ref:read_artifact(namespace,ref))
                admission.require(identity(parent)==parent_identity and
                    (identity(directory)==directory_identity and not list(directory.iterdir()) if directory_identity is not None
                     else not os.path.lexists(directory)), 'issue_assessment','restored absence changed before commit')
                db.execute('INSERT INTO operations VALUES(?,?,?,?,?)',tuple(row.values()));db.commit()
            except BaseException:db.rollback();raise


def restore_stage(namespace, manifest, read_artifact, issue_identity, write_artifact):
    """Issue authority only inside the verified, empty-target restore staging tree.

    Caller has verified every source and copied-store hash before this function;
    these directories are still unpublished and cannot have active helper writers.
    Original markers/owner/journal stay untouched. New authority is appended to the
    existing protocol journal, atomically with its ordinary proof artifacts.
    """
    import os
    import stat
    namespace = Path(namespace)
    _restore_absences(namespace,manifest,read_artifact,issue_identity,write_artifact)
    for directory in sorted((namespace / 'issue-assessments').glob('*')):
        if not (directory/'issue.alignment.sqlite').exists():continue
        key = directory.name
        bound = binding(namespace, key, read_artifact, issue_identity)
        owner, marker = bound['owner'], bound['marker']
        original_namespace = bound['original']['issue']['namespace']
        prefix = 'mounted/' + owner['provenance']['workspace_digest'] + '/'
        run = 'runs/' + bound['run_path'].name
        assessment = marker['path'] + '/issue.alignment.sqlite'
        # Hash the actual unpublished copies before the first authority write.
        # A manifest-shaped claim cannot authorize a different database pair.
        for local, kind in ((run, 'run'), (assessment, 'issue_assessment')):
            record = manifest['stores'][prefix + local]
            admission.require(record['store'] == kind and
                hashlib.sha256((namespace / local).read_bytes()).hexdigest() == record['sha256'],
                'issue_assessment', 'copied store differs from verified restore authority')
        with closing(persistence.connect(bound['run_path'].as_uri() + '?mode=rw', uri=True, isolation_level=None)) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                rows = [dict(zip(('id', 'kind', 'input', 'state', 'result'), row)) for row in db.execute(
                    'SELECT id,kind,input,state,result FROM operations WHERE kind=? ORDER BY rowid', (_CODEC.KIND,))]
                previous = _CODEC.chain(rows, owner=owner, marker=marker,
                    marker_reference=bound['marker_reference'], namespace=original_namespace,
                    read=lambda reference: read_artifact(namespace, reference))
                def identity(path):
                    value = os.stat(path, follow_symlinks=False)
                    admission.require(stat.S_ISDIR(value.st_mode) and value.st_uid == os.getuid()
                        and stat.S_IMODE(value.st_mode) == 0o700, 'issue_assessment', 'restored directory must be private and owned')
                    return [value.st_dev, value.st_ino, value.st_uid, stat.S_IMODE(value.st_mode)]
                proof = {'version': 1, 'kind': _CODEC.PROOF, 'key': key, 'owner': marker['owner'],
                    'marker': bound['marker_reference'], 'namespace': original_namespace,
                    'backup': write_artifact(namespace, manifest), 'previous': previous[0] if previous else None,
                    'parent': identity(directory.parent), 'directory': identity(directory),
                    'run_sha256': manifest['stores'][prefix + run]['sha256'],
                    'assessment_sha256': manifest['stores'][prefix + assessment]['sha256']}
                reference = write_artifact(namespace, proof)
                row = {'id': _CODEC.operation(key, proof), 'kind': _CODEC.KIND,
                       'input': admission.digest(proof), 'state': 'complete', 'result': reference}
                # Decode before granting authority; no unchecked caller object becomes a receipt.
                _CODEC.current([*rows, row], owner=owner, marker=marker,
                    marker_reference=bound['marker_reference'], namespace=original_namespace,
                    parent=proof['parent'], directory=proof['directory'],
                    read=lambda reference: read_artifact(namespace, reference))
                db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)', tuple(row.values()))
                db.commit()
            except BaseException:
                db.rollback()
                raise
