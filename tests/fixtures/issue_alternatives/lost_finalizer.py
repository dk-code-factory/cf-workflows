"""Owned transport injury only: lose one *real* committed finalizer response.

This implements no engine operation or authority. The private capability header
and exact request are forwarded unchanged, and neither is retained. The fixture
is not connected to any runtime selector until recovery is independently ready.
"""
from contextlib import contextmanager
import hashlib
import http.client
import io
import json
import math
import os
from pathlib import Path
import socket
import socketserver
import threading
import time

_LIMIT=4<<20
_FINALIZE='finalize_current_native_handles_v1'


def _remaining(end):
    remaining=end-time.monotonic()
    if remaining<=0:raise TimeoutError('original fixture transport deadline')
    return remaining


def _exact(connection,count,end):
    value=bytearray()
    while len(value)<count:
        connection.settimeout(_remaining(end))
        part=connection.recv(count-len(value))
        if not part:raise EOFError('fixture request truncated')
        value.extend(part)
    return bytes(value)


def _line(connection,end):
    value=bytearray()
    while not value.endswith(b'\r\n'):
        if len(value)>=8192:raise ValueError('fixture request header bound')
        value.extend(_exact(connection,1,end))
    return bytes(value)


class _Reader(io.RawIOBase):
    def __init__(self,connection,end):self.connection,self.end,self.left=connection,end,_LIMIT+65536
    def readable(self):return True
    def readinto(self,buffer):
        if self.left<=0:raise ValueError('fixture response bound')
        self.connection.settimeout(_remaining(self.end))
        count=self.connection.recv_into(buffer,min(len(buffer),self.left));self.left-=count
        return count


class _ResponseSocket:
    def __init__(self,connection,end):self.connection,self.end=connection,end
    def makefile(self,mode):return io.BufferedReader(_Reader(self.connection,self.end))


def _record(path,value,*,exclusive=False):
    flags=os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW|(os.O_EXCL if exclusive else os.O_APPEND)
    fd=os.open(path,flags,0o600)
    try:
        raw=(json.dumps(value,sort_keys=True,separators=(',',':'))+'\n').encode()
        with os.fdopen(fd,'wb',closefd=False) as stream:stream.write(raw);stream.flush();os.fsync(fd)
    finally:os.close(fd)
    if exclusive:
        parent=os.open(Path(path).parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:os.fsync(parent)
        finally:os.close(parent)


@contextmanager
def lose_finalizer_response(actual_socket,proxy_path,evidence,marker,*,caller_end_ns):
    """Forward actual HTTP; persist one success observation before dropping ACK.

    All paths are fixture-owned, supplied privately by its consumer, and never
    enter an engine query. The existing original end is clipped by a two-second
    transport cap for every request. A durable exclusive marker prevents another
    dropped response after fixture process restart; it never requests a resend.
    """
    if type(caller_end_ns) is not int or not time.monotonic_ns()<caller_end_ns<=2**63-1:
        raise ValueError('fixture requires the existing original caller end')
    actual_socket,proxy_path,evidence,marker=map(Path,(actual_socket,proxy_path,evidence,marker))
    caller_end=math.nextafter(caller_end_ns/1e9,-math.inf)
    lock=threading.Lock();connections=set();failures=[];dropped=threading.Event()
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            with lock:connections.add(self.request)
            try:
                end=min(caller_end,time.monotonic()+2)
                first=_line(self.request,end)
                if first!=b'POST /v1 HTTP/1.1\r\n':raise ValueError('fixture accepts only original RPC route')
                headers=[];length=None;total=0
                while True:
                    line=_line(self.request,end);total+=len(line)
                    if total>65536:raise ValueError('fixture headers exceed bound')
                    if line==b'\r\n':break
                    headers.append(line)
                    if line.lower().startswith(b'content-length:'):
                        if length is not None:raise ValueError('duplicate fixture request length')
                        length=int(line.split(b':',1)[1])
                if length is None or not 0<length<=_LIMIT:raise ValueError('fixture request body bound')
                body=_exact(self.request,length,end);query=json.loads(body)
                if type(query) is not dict or set(query)!={'operation'} or type(query['operation']) is not str:
                    raise ValueError('fixture accepts operation-only original queries')
                with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as upstream:
                    with lock:connections.add(upstream)
                    try:
                        upstream.settimeout(_remaining(end));upstream.connect(str(actual_socket))
                        upstream.settimeout(_remaining(end));upstream.sendall(first+b''.join(headers)+b'\r\n'+body)
                        with http.client.HTTPResponse(_ResponseSocket(upstream,end)) as response:
                            response.begin();raw=response.read(_LIMIT+1)
                            if len(raw)>_LIMIT:raise ValueError('fixture response body bound')
                            _remaining(end)
                            observation={'operation':query['operation'],'upstream_status':response.status,
                                'response_bytes':len(raw),'response_sha256':hashlib.sha256(raw).hexdigest(),'dropped':False}
                            if query['operation']==_FINALIZE and response.status==200:
                                value=json.loads(raw)
                                if type(value) is dict and value.get('kind')=='helper-native-handles-v1' and value.get('finalized') is True:
                                    observation['dropped']=True
                                    try:_record(marker,observation,exclusive=True)
                                    except FileExistsError:observation['dropped']=False
                                    else:dropped.set()
                            _record(evidence,observation)
                            if observation['dropped']:return
                            # Preserve the actual response headers/status/body.
                            status=f'HTTP/1.1 {response.status} {response.reason}\r\n'.encode('ascii')
                            output=[(key,val) for key,val in response.getheaders()
                                    if key.lower() not in ('connection','transfer-encoding','content-length')]
                            encoded=b''.join((key+': '+val+'\r\n').encode('latin-1') for key,val in output)
                            self.request.settimeout(_remaining(end))
                            self.request.sendall(status+encoded+f'Content-Length: {len(raw)}\r\nConnection: close\r\n\r\n'.encode()+raw)
                    finally:
                        with lock:connections.discard(upstream)
            except (OSError,ValueError,EOFError,http.client.HTTPException) as error:
                # Retain bounded classification only. Error strings could include
                # endpoint credentials or original payload bytes.
                with lock:failures.append(type(error).__name__)
            finally:
                with lock:connections.discard(self.request)
    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads=False
        block_on_close=True
    server=Server(str(proxy_path),Handler);os.chmod(proxy_path,0o600)
    thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.01});thread.start()
    try:yield dropped
    finally:
        server.shutdown()
        with lock:
            for connection in connections:
                try:connection.shutdown(socket.SHUT_RDWR)
                except OSError:pass
        server.server_close();thread.join(timeout=2)
        proxy_path.unlink()
        if thread.is_alive():raise ValueError('fixture proxy thread did not join')
        if failures:_record(evidence,{'transport_errors':failures})
