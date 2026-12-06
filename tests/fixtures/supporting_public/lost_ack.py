"""Bounded Unix transport fault: forward the actual start, discard its response.

No engine operation/result is implemented here. Every request reaches the real
controller. Only the first successful start response is intentionally lost.
"""
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import socket
import socketserver
import threading


@contextmanager
def lose_start_ack(address, proxy_path, evidence):
    address,proxy_path=Path(address),Path(proxy_path)
    original=address.read_bytes();owner=address.stat()
    actual=original.decode().strip();events=[];dropped=threading.Event()
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.request.settimeout(10)
            while True:
                first=self.rfile.readline(8193)
                if not first:return
                if len(first)>8192:raise ValueError('fixture transport request line bound')
                headers=[];length=0
                while True:
                    line=self.rfile.readline(8193)
                    if line==b'\r\n':break
                    if not line or len(line)>8192 or len(headers)>100:raise ValueError('fixture transport header bound')
                    headers.append(line)
                    if line.lower().startswith(b'content-length:'):length=int(line.split(b':',1)[1])
                if not 0<=length<=4<<20:raise ValueError('fixture transport request body bound')
                body=self.rfile.read(length)
                if len(body)!=length:raise ValueError('fixture transport request body truncated')
                with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as upstream:
                    upstream.settimeout(20);upstream.connect(actual)
                    upstream.sendall(first+b''.join(headers)+b'\r\n'+body)
                    reply=http.client.HTTPResponse(upstream);reply.begin();raw=reply.read((1<<20)+1)
                    if len(raw)>1<<20:raise ValueError('fixture transport response bound')
                    route=first.split()[1].decode()
                    record={'route':route,'upstream_status':reply.status,'response_bytes':len(raw),'dropped':False}
                    if route=='/dispatcher/start-workflow' and reply.status==200 and not dropped.is_set():
                        # This identity was produced by real admission and retained
                        # before the acknowledgement. Never write a replacement.
                        value=json.loads(raw);record['root_run_id']=value['run_id'];record['dropped']=True
                        events.append(record);dropped.set();return
                    events.append(record)
                    response=(f'HTTP/1.1 {reply.status} {reply.reason}\r\nContent-Length: {len(raw)}\r\nContent-Type: application/json\r\n\r\n').encode()+raw
                    self.wfile.write(response);self.wfile.flush()
    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads=True
    server=Server(str(proxy_path),Handler)
    thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.05},daemon=True);thread.start()
    def replace(raw):
        current=address.stat()
        if (current.st_dev,current.st_ino,current.st_uid)!=(owner.st_dev,owner.st_ino,owner.st_uid):
            raise ValueError('fixture controller address ownership changed')
        with address.open('r+b') as stream:stream.write(raw);stream.truncate();stream.flush();os.fsync(stream.fileno())
    try:
        replace((str(proxy_path)+'\n').encode())
        yield dropped
    finally:
        replace(original)
        server.shutdown();server.server_close();thread.join(timeout=2)
        if thread.is_alive():raise ValueError('fixture transport thread did not join')
        proxy_path.unlink()
        Path(evidence).write_text(json.dumps(events,sort_keys=True,indent=2)+'\n')
