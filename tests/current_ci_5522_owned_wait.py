"""Private original-CI observer using the existing authenticated engine wait wire."""
from contextlib import closing
import copy
from fractions import Fraction
import http.client
import json
import os
import signal
from pathlib import Path
import socket
import sqlite3
import stat
import struct
import threading
import time
from types import SimpleNamespace

from cf_workflows import admission
from cf_workflows.installed_workflows import _PublicWorkflowTransport
from tests.current_ci_5522_component import CurrentCIRuntimeBoundary
from tests.installed_feedback_component import digest

PATH = '/dispatcher/wait-workflow-status'
HEADER = 'Agent-Workflow-Original-Caller-Deadline'
RAW_WAIT_LIMIT = 67108864
MANIFEST = Path(__file__).parent / 'fixtures/current_ci_5522_owned_wait/manifest.json'
MANIFEST_SHA256 = 'e87da233d974f2f299b4d30b2e061879d2bc8947372bce96cba4c67592c45f22'


def source_binding():
    from tests.current_ci_5522_component import engine_binding
    raw=MANIFEST.read_bytes()
    if digest(raw)!=MANIFEST_SHA256:raise ValueError('closed owned wait manifest differs')
    value=admission.load_json(raw);root=Path(__file__).parents[1]
    if (value['version']!=1 or value['runtime_qualified'] is not False
            or value['bounds']!={'work_seconds':45,'foreground_seconds':30,'cleanup_seconds':15,'piece_seconds':60}
            or value['engine_tuple']!=engine_binding()
            or value['raw_wait_evidence_limit_bytes']!=RAW_WAIT_LIMIT
            or any(digest((root/name).read_bytes())!=sha for name,sha in value['source_files'].items())):
        raise ValueError('owned wait original source or contract differs')
    return value


def strict_json(raw):
    def pairs(items):
        value = {}
        for name,item in items:
            if name in value: raise ValueError('wait duplicate JSON key')
            value[name] = item
        return value
    def nonfinite(_value): raise ValueError('wait nonfinite JSON')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=nonfinite)


def validate_status(value, binding):
    validator = _PublicWorkflowTransport.__new__(_PublicWorkflowTransport)
    validator.context = {'scope':binding['workflow']['intent']['scope']}
    validator.identity = binding['identity']
    validator.contract = SimpleNamespace(entry=validator.context['scope']['skill'])
    validator._observation(value, binding['workflow'], binding['run_id'])
    if value['workflow']['status'] not in ('queued','running','waiting','needs_attention',
                                         'interrupted','succeeded','failed','canceled','skipped'):
        raise ValueError('unsupported actual wait lifecycle')
    return value


def _handoff_expired_wait(owner, deadline):
    """Consume only our expired work alarm before reporting the failed wait."""
    handler = getattr(owner, 'work_alarm_handler', None)
    if handler is None or time.monotonic() < deadline:
        return
    previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
    try:
        if signal.getsignal(signal.SIGALRM) is handler and time.monotonic() >= deadline:
            signal.setitimer(signal.ITIMER_REAL, 0)
            if signal.SIGALRM in signal.sigpending():
                signal.sigwait({signal.SIGALRM})
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)


class CompleteWaitResponse(http.client.HTTPResponse):
    """Keep stdlib decoding while refusing incomplete chunk delimiters/trailers."""
    def begin(self):
        super().begin()
        transfers=self.headers.get_all('Transfer-Encoding',[])
        if len(transfers)==1 and transfers[0].strip(' \t').lower()=='chunked':
            self.chunked=True;self.chunk_left=None;self.length=None

    def _read_next_chunk_size(self):
        line=self.fp.readline(http.client._MAXLINE+1)
        if len(line)>http.client._MAXLINE:raise http.client.LineTooLong('wait chunk size')
        size=line[:-2].split(b';',1)[0] if line.endswith(b'\r\n') else b''
        if not size or any(char not in b'0123456789abcdefABCDEF' for char in size):
            raise http.client.HTTPException('invalid wait chunk size')
        return int(size,16)

    def _get_chunk_left(self):
        if self.chunk_left==0 and self._safe_read(2)!=b'\r\n':
            raise http.client.HTTPException('invalid wait chunk delimiter')
        # The superclass consumes the delimiter for a finished chunk. It was
        # already checked above, so only its next-size/trailer handling remains.
        if self.chunk_left==0:self.chunk_left=None
        return super()._get_chunk_left()

    def _read_and_discard_trailer(self):
        for _ in range(http.client._MAXHEADERS+1):
            line=self.fp.readline(http.client._MAXLINE+1)
            if len(line)>http.client._MAXLINE:raise http.client.LineTooLong('wait trailer')
            if line==b'\r\n':return
            if not line.endswith(b'\r\n'):raise http.client.IncompleteRead(b'')
            if b':' not in line or line[:1] in (b' ',b'\t'):
                raise http.client.HTTPException('invalid wait trailer')
        raise http.client.HTTPException('too many wait trailers')


class OwnedWorkflowWait:
    """Long-wait semantics own only the original work end; ordinary GET is unchanged."""
    def stage_original_wait(self, first):
        saved = self.require_materials()
        run_id = first['run_id']; workflow = saved['workflow']
        status = first['engine_status']
        binding = {'workflow':copy.deepcopy(workflow), 'identity':copy.deepcopy(saved['binding']['identity']),
                   'run_id':run_id}
        validate_status(status, binding)
        end = time.monotonic() + self.budget(1)
        path = self.workspace / '.agent-workflow/state.db'
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
            db.set_progress_handler(lambda: int(time.monotonic() >= end), 100)
            rows = db.execute('SELECT json_extract(CAST(snapshot AS TEXT),\'$.caller_deadline\'),'
                'origin_id,generation,json_extract(CAST(record AS TEXT),\'$.native_plan_sha\'),'
                'json_extract(CAST(record AS TEXT),\'$.workflow_ref\') FROM runs WHERE id=? LIMIT 2', (run_id,)).fetchall()
        if time.monotonic() >= end: raise TimeoutError('original wait binding read deadline')
        if len(rows) != 1: raise ValueError('original wait root missing')
        raw,origin,generation,plan,reference = rows[0]
        if (origin,generation,plan,reference) != (run_id,1,workflow['expected_identity'],self.public_fixture().WORKFLOW):
            raise ValueError('original wait root binding differs')
        if type(raw) is not str or len(raw.encode()) > 4096: raise ValueError('bounded original wait end required')
        deadline = strict_json(raw)
        cli = self.receipt['caller_deadline_cli_ingresses'][0]
        if (type(deadline) is not dict or set(deadline) != {'version','clock','end_ns','boot_id'}
                or type(deadline['version']) is not int or deadline['version'] != 1
                or deadline['clock'] != 'linux-clock-monotonic-v1'
                or type(deadline['end_ns']) is not int or deadline['end_ns'] <= 0
                or deadline['end_ns'] > cli['end_ns']
                or cli['end_ns'] != int(Fraction.from_float(self.deadline)*1_000_000_000)
                or deadline['boot_id'] != cli['boot_id']):
            raise ValueError('original wait end differs from captured ingress')
        binding['deadline'] = deadline
        self._original_wait = binding
        self._original_wait_digest = admission.digest(binding)
        self.receipt['owned_wait_original_binding'] = copy.deepcopy(binding)
        # Persist original ingress bytes before waiting: an expired work alarm
        # must not make the only original-end proof depend on a final receipt.
        raw_evidence = admission.canonical({'binding':binding,
            'caller_deadline_cli_ingresses':self.receipt['caller_deadline_cli_ingresses']})
        if len(raw_evidence) > 1048576:
            raise ValueError('bounded original wait binding evidence required')
        self.immutable('owned-wait-original-binding.json', raw_evidence)
        self.receipt['owned_wait_original_binding_path'] = str(self.evidence/'owned-wait-original-binding.json')
        self.receipt['owned_wait_raw_evidence'] = {'limit_bytes':RAW_WAIT_LIMIT,
            'retained_bytes':len(raw_evidence),'overflow':False,'separate_from_base_capture':True,
            'base_capture_limit_bytes':268435456}

    def owned_wait(self):
        self.budget(0)
        binding = self._original_wait
        capture=self.receipt.setdefault('owned_wait_raw_evidence',{'limit_bytes':RAW_WAIT_LIMIT,
            'retained_bytes':0,'overflow':False,'separate_from_base_capture':True,
            'base_capture_limit_bytes':268435456})
        if (capture['limit_bytes']!=RAW_WAIT_LIMIT or type(capture['retained_bytes']) is not int
                or not 0<=capture['retained_bytes']<RAW_WAIT_LIMIT or capture['overflow'] is not False):
            raise ValueError('original wait raw evidence budget exhausted or changed')
        if admission.digest(binding) != self._original_wait_digest:
            raise ValueError('staged original wait binding changed')
        deadline = min(self.deadline, binding['deadline']['end_ns']/1_000_000_000)
        if time.monotonic() >= deadline:
            _handoff_expired_wait(self, deadline)
            raise TimeoutError('original wait end elapsed')
        body = admission.canonical({'workflow':binding['workflow'], 'run_id':binding['run_id']})
        control = admission.canonical({'scope':binding['workflow']['intent']['scope'], 'deadline':binding['deadline']})
        if len(body) > 1048576 or len(control) > 4096: raise ValueError('bounded original wait wire required')
        owner = self.observer_identity(); self.observer_owner = owner
        channel = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection = http.client.HTTPConnection('localhost'); connection.response_class=CompleteWaitResponse; connection.sock = channel
        reserved = channel.dup(); cancel = threading.Event(); fired = threading.Event()
        started = time.monotonic(); response = None; data = bytearray()
        record = {'started_monotonic':started, 'original_end_ns':binding['deadline']['end_ns'],
                  'body_sha256':digest(body), 'header_sha256':digest(control), 'owner':owner, 'outcome':'error'}
        self.receipt.setdefault('owned_wait_requests', []).append(record)
        def expire():
            if not cancel.wait(max(0,deadline-time.monotonic())):
                fired.set()
                try: reserved.shutdown(socket.SHUT_RDWR)
                except OSError: pass
        watchdog = threading.Thread(target=expire,name='original-ci-owned-wait-deadline',daemon=False)
        def remaining():
            value = deadline-time.monotonic()
            if value <= 0: raise TimeoutError('original wait absolute end')
            channel.settimeout(value)
        try:
            watchdog.start(); remaining(); channel.connect(owner['address'])
            pid,uid,_ = struct.unpack('3i',channel.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            if (pid,uid) != (owner['pid'],owner['uid']): raise ValueError('wait peer is not original owner')
            remaining();connection.request('POST',PATH,body=body,headers={'Content-Type':'application/json',HEADER:control.decode()})
            remaining();response=connection.getresponse()
            lengths=response.headers.get_all('Content-Length',[])
            transfers=response.headers.get_all('Transfer-Encoding',[])
            if transfers and (len(transfers)!=1 or transfers[0].strip(' \t').lower()!='chunked'):
                raise ValueError('original wait inconsistent HTTP framing')
            if lengths and (len(lengths)!=1 or not lengths[0].strip(' \t').isascii() or not lengths[0].strip(' \t').isdecimal()
                            or response.headers.get('Transfer-Encoding') is not None or response.length is None):
                raise ValueError('original wait inconsistent HTTP framing')
            while not response.isclosed():
                remaining();block=response.read1(min(65536,1048577-len(data)))
                if not block: break
                data.extend(block)
                if len(data)>1048576: raise ValueError('original wait response exceeds1MiB')
                if capture['retained_bytes']+len(data)>RAW_WAIT_LIMIT:
                    capture['overflow']=True
                    raise ValueError('original wait raw evidence aggregate overflow')
            if fired.is_set() or time.monotonic()>=deadline: raise TimeoutError('original wait absolute end')
            if response.length not in (None,0):
                raise http.client.IncompleteRead(bytes(data),response.length)
            if response.status != 200: raise ValueError('original wait HTTP refusal')
            if self.observer_identity()!=owner: raise ValueError('original wait owner changed')
            if admission.digest(binding)!=self._original_wait_digest: raise ValueError('staged original wait binding changed')
            value=validate_status(strict_json(data),binding)
            if fired.is_set() or time.monotonic()>=deadline: raise TimeoutError('original wait absolute end')
            record.update(outcome='observed', status=value['workflow']['status'], response=copy.deepcopy(value))
            return value
        except (OSError,http.client.HTTPException) as error:
            record['error_type']=type(error).__name__
            if fired.is_set() or time.monotonic()>=deadline:
                _handoff_expired_wait(self, deadline)
                raise TimeoutError('original wait absolute end') from error
            raise
        except BaseException as error:
            record['error_type']=type(error).__name__
            _handoff_expired_wait(self, deadline)
            raise
        finally:
            cancel.set()
            if watchdog.ident is not None: watchdog.join(.2)
            alive=watchdog.is_alive()
            record.update(finished_monotonic=time.monotonic(),bytes=len(data),response_sha256=digest(data),
                          expired=fired.is_set(),watchdog_joined=not alive)
            if alive:
                self.observer_watchdog_leaks=getattr(self,'observer_watchdog_leaks',[])+[(watchdog,reserved)]
            else: reserved.close()
            if response is not None:response.close()
            connection.close();channel.close()
            if alive:raise RuntimeError('original wait watchdog did not join')
            if len(data)>1048576:
                record['raw_capture_status']='response-overflow-metadata-only'
            if hasattr(self,'evidence') and not capture['overflow'] and len(data)<=1048576:
                name='owned-wait-'+str(len(self.receipt['owned_wait_requests']))+'.raw'
                try:
                    self.immutable(name,bytes(data))
                    record['response_raw_path']=str(self.evidence/name)
                    capture['retained_bytes']+=len(data)
                except BaseException as error:
                    record.update(raw_capture_error=type(error).__name__,error_type=type(error).__name__,
                                  outcome='error',finished_monotonic=time.monotonic(),
                                  expired=fired.is_set() or time.monotonic()>=deadline)
                    record.pop('response',None);record.pop('status',None)
                    if record['expired']:_handoff_expired_wait(self,deadline)
                    raise
            record.update(finished_monotonic=time.monotonic(),expired=fired.is_set() or time.monotonic()>=deadline)
            if record['outcome']=='observed' and (fired.is_set() or time.monotonic()>=deadline):
                record.update(outcome='error',error_type='TimeoutError',expired=True)
                record.pop('response',None);record.pop('status',None)
                _handoff_expired_wait(self,deadline)
                raise TimeoutError('original wait absolute end')

    def _root_until_settled(self, first):
        self.stage_original_wait(first)
        while True:
            observed=self.owned_wait()
            if observed['workflow']['status'] not in ('queued','running','waiting'):
                # Typed status is never rewritten as a raw engine root. Keep the
                # existing independent raw owner-pinned GET and public result.
                root=self.observe_root(first)
                if root['status'] in ('queued','running','waiting'):
                    raise ValueError('current original wait/root lifecycle differs')
                return root


class CurrentCIWaitBoundary(OwnedWorkflowWait,CurrentCIRuntimeBoundary):
    def configure_short_tmp(self):
        # The generic runner gives each piece a long private TMPDIR. Only this
        # inherited socket allocator needs the fixed checkout's short parent.
        parent=Path(__file__).resolve().parents[2]
        info=parent.lstat()
        if parent!=parent.resolve(strict=True) or not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid():
            raise ValueError('owned canonical short CI fixture parent required')
        previous=os.environ.get('TMPDIR')
        try:
            os.environ['TMPDIR']=str(parent)
            return super().configure_short_tmp()
        finally:
            if previous is None:os.environ.pop('TMPDIR',None)
            else:os.environ['TMPDIR']=previous

    def prepare(self):
        self.receipt['owned_wait_contract']=source_binding()
        return super().prepare()
