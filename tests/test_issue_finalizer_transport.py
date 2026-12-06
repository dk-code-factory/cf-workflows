"""Transport-only controls. The upstream here is scripted, never engine proof."""
from contextlib import contextmanager
import hashlib
import http.client
import importlib.util
import json
from pathlib import Path
import socket
import socketserver
import tempfile
import threading
import time
import unittest

_PATH=Path(__file__).parent/'fixtures/issue_alternatives/lost_finalizer.py'
_LOADER=importlib.util.spec_from_file_location('closed_finalizer_response_fault',_PATH)
fault=importlib.util.module_from_spec(_LOADER);_LOADER.loader.exec_module(fault)


class FinalizerTransport(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory(prefix='cf-finalizer-transport-',dir='/tmp');self.addCleanup(self.temporary.cleanup)
        self.base=Path(self.temporary.name);self.actual=self.base/'actual.sock';self.proxy=self.base/'proxy.sock'
        self.log=self.base/'observations.jsonl';self.marker=self.base/'lost.json';self.requests=[]
        self.response={'version':1,'kind':'helper-native-handles-v1','finalized':True,'opaque':'original-byte-shape'}
        outer=self
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                first=self.rfile.readline();headers=[]
                while True:
                    line=self.rfile.readline()
                    if line==b'\r\n':break
                    headers.append(line)
                length=int(next(line for line in headers if line.lower().startswith(b'content-length:')).split(b':',1)[1])
                body=self.rfile.read(length);outer.requests.append((first,headers,body))
                raw=json.dumps(outer.response,separators=(',',':')).encode()
                self.wfile.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nX-Original: retained\r\nContent-Length: '+str(len(raw)).encode()+b'\r\n\r\n'+raw)
        self.server=socketserver.ThreadingUnixStreamServer(str(self.actual),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01});self.thread.start()
        def close():self.server.shutdown();self.server.server_close();self.thread.join(1)
        self.addCleanup(close)

    def request(self,operation):
        body=json.dumps({'operation':operation},separators=(',',':')).encode()
        raw=b'POST /v1 HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer PRIVATE_TEST_TOKEN\r\nContent-Type: application/json\r\nContent-Length: '+str(len(body)).encode()+b'\r\nConnection: close\r\n\r\n'+body
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
            connection.settimeout(1);connection.connect(str(self.proxy));connection.sendall(raw)
            with http.client.HTTPResponse(connection) as response:
                response.begin();value=response.read()
                return response.status,response.getheader('X-Original'),value

    def proxy_context(self):
        return fault.lose_finalizer_response(self.actual,self.proxy,self.log,self.marker,caller_end_ns=time.monotonic_ns()+2_000_000_000)

    def test_forwards_exact_original_request_and_actual_response_without_credentials_in_evidence(self):
        with self.proxy_context() as dropped:
            status,header,raw=self.request('get_current_native_handles_v1');self.assertFalse(dropped.is_set())
        self.assertEqual((status,header),(200,'retained'));self.assertEqual(json.loads(raw),self.response)
        [(first,headers,body)]=self.requests
        self.assertEqual(first,b'POST /v1 HTTP/1.1\r\n')
        self.assertIn(b'Authorization: Bearer PRIVATE_TEST_TOKEN\r\n',headers)
        self.assertEqual(body,b'{"operation":"get_current_native_handles_v1"}')
        [record]=[json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(record['response_sha256'],hashlib.sha256(raw).hexdigest())
        self.assertNotIn('PRIVATE_TEST_TOKEN',self.log.read_text());self.assertNotIn('opaque',self.log.read_text())
        self.assertFalse(self.marker.exists());self.assertFalse(self.proxy.exists())

    def test_loses_only_first_successful_actual_finalizer_response_and_retains_marker_across_proxy_restart(self):
        with self.proxy_context() as dropped:
            with self.assertRaises(http.client.RemoteDisconnected):self.request('finalize_current_native_handles_v1')
            self.assertTrue(dropped.is_set());self.assertTrue(self.marker.exists())
            self.assertEqual(self.request('get_current_native_handles_v1')[0],200)
        original=self.marker.read_bytes()
        with self.proxy_context() as dropped:
            self.assertEqual(self.request('finalize_current_native_handles_v1')[0],200)
            self.assertFalse(dropped.is_set())
        self.assertEqual(len(self.requests),3);self.assertEqual(self.marker.read_bytes(),original)
        self.assertEqual(sum(json.loads(line).get('dropped',False) for line in self.log.read_text().splitlines()),1)
        self.assertNotIn('PRIVATE_TEST_TOKEN',self.log.read_text()+self.marker.read_text())

    def test_unfinalized_success_is_forwarded_and_expired_or_noninteger_end_refuses_before_socket(self):
        self.response['finalized']=False
        with self.proxy_context() as dropped:
            self.assertEqual(self.request('finalize_current_native_handles_v1')[0],200);self.assertFalse(dropped.is_set())
        self.assertFalse(self.marker.exists())
        for end in (True,time.monotonic_ns()-1):
            with self.assertRaises(ValueError),fault.lose_finalizer_response(self.actual,self.proxy,self.log,self.marker,caller_end_ns=end):pass
        self.assertFalse(self.proxy.exists())
