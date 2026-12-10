"""Real local sockets with SCRIPTED controller status; never engine acceptance."""
import copy
from fractions import Fraction
import hashlib
import json
import os
import signal
from pathlib import Path
from types import SimpleNamespace
import socket
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission
from tests import current_ci_5522_owned_wait as wait
from tests.installed_feedback_component import FeedbackBoundary
from tests.ci_grant_witness import WitnessBoundary,identity


def fixture(end):
    scope={'version':1,'request_id':'original','request_digest':'a'*64,'skill':'dk-ci',
           'workspace':'/original/workspace','original_root':'/original/package','original_digest':'b'*64,'host_digest':'c'*64}
    identity={'name':'cf-workflows','version':'0.1.1','engine_version':'0.2.20','skill':'dk-ci',
              'workflow':'workflows/ci.yml','digest':'d'*64,'host_digest':'c'*64}
    provenance={'version':1,'request_id':'original','request_digest':'a'*64,
        'workspace_digest':hashlib.sha256(scope['workspace'].encode()).hexdigest(),'source_digest':'b'*64,
        'host_digest':'c'*64,'skill':'dk-ci','purpose':'workflow'}
    projection={'version':1,'run_id':'a'*32,'status':'succeeded','package':identity,'provenance':provenance}
    value={'version':1,'workflow':projection,'plan_identity':'e'*64,'terminal':True,'succeeded':True}
    binding={'workflow':{'intent':{'scope':scope,'derived_root':'/original/derived','derived_digest':'d'*64,
        'inputs':{},'secret_refs':{'github_token':'CF_WORKFLOWS_GITHUB_TOKEN'}},'expected_identity':'e'*64,
        'expected_pure_identity':'f'*64},'run_id':'a'*32,'identity':identity,
        'deadline':{'version':1,'clock':'linux-clock-monotonic-v1','end_ns':int(Fraction.from_float(end)*1_000_000_000),
                    'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip()}}
    return binding,value


class Probe:
    immutable = WitnessBoundary.immutable
    directory = WitnessBoundary.directory
    owned_wait = wait.OwnedWorkflowWait.owned_wait
    stage_original_wait = wait.OwnedWorkflowWait.stage_original_wait
    def __init__(self,root,end):
        self.deadline=end;self.receipt={};self._original_wait,self.response=fixture(end)
        self._original_wait_digest=admission.digest(self._original_wait)
        self.address=str(root/'socket');self.pid=os.getpid();self.owner_changes=False;self.identities=0
        self.evidence=Path(tempfile.mkdtemp(prefix='evidence-',dir=root));self.evidence_identity=identity(self.evidence.lstat())
    def budget(self,limit):
        remaining=self.deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('original work end')
        return min(limit,remaining)
    def observer_identity(self):
        self.identities+=1
        s=Path(self.address).lstat()
        return {'address':self.address,'pid':self.pid+(int(self.owner_changes and self.identities>1)),
                'uid':os.getuid(),'socket':[s.st_dev,s.st_ino]}


class OwnedWaitSocket(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='ci-wait-pure-',dir=Path(__file__).resolve().parents[3]);self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.server.bind(str(self.root/'socket'));self.server.listen();self.server.settimeout(2)
        self.addCleanup(self.server.close);self.errors=[];self.requests=[]
    def serve(self,response,*,delay=0,status=200,partial=False,partial_delay=.25,content_length=None,transfer_encoding=None,response_headers=None,wire_body=None,drop=False):
        def handler():
            try:
                channel,_=self.server.accept()
                with channel:
                    channel.settimeout(2);stream=channel.makefile('rb')
                    with stream:
                        request=stream.readline();headers={}
                        while True:
                            line=stream.readline()
                            if line==b'\r\n':break
                            if not line:break
                            key,value=line.decode().split(':',1);headers[key.lower()]=value.strip()
                        raw=stream.read(int(headers.get('content-length','0')))
                        self.requests.append((request,headers,raw))
                        if drop:return
                        if delay:time.sleep(delay)
                        length=str(len(response)+(100 if partial else 0)) if content_length is None else content_length
                        transfer='' if transfer_encoding is None else 'Transfer-Encoding: '+transfer_encoding+'\r\n'
                        head='Content-Length: '+length+'\r\n'+transfer if response_headers is None else ''.join(key+': '+value+'\r\n' for key,value in response_headers)
                        channel.sendall(('HTTP/1.1 '+str(status)+' Fixture\r\n'+head+'Connection: close\r\n\r\n').encode()+(response if wire_body is None else wire_body))
                        if partial and partial_delay:time.sleep(partial_delay)
            except (BrokenPipeError,ConnectionResetError,OSError) as error:
                self.errors.append(type(error).__name__)
        self.thread=threading.Thread(target=handler,daemon=False);self.thread.start()
        self.addCleanup(lambda:self.thread.join(3))
    def test_actual_longwait_exceeds_get_second_and_uses_exact_original_wire(self):
        probe=Probe(self.root,time.monotonic()+3);raw=admission.canonical(probe.response)
        self.serve(raw,delay=1.1);start=time.monotonic();value=probe.owned_wait()
        self.assertGreaterEqual(time.monotonic()-start,1.1);self.assertEqual(value,probe.response)
        request,headers,body=self.requests[0]
        self.assertEqual(request,b'POST /dispatcher/wait-workflow-status HTTP/1.1\r\n')
        self.assertEqual(json.loads(body),{k:probe._original_wait[k] for k in ('workflow','run_id')})
        self.assertEqual(json.loads(headers[wait.HEADER.lower()]),{'scope':probe._original_wait['workflow']['intent']['scope'],
            'deadline':probe._original_wait['deadline']})
        self.assertTrue(probe.receipt['owned_wait_requests'][0]['watchdog_joined'])
        self.assertIs(wait.CurrentCIWaitBoundary.owned_get,FeedbackBoundary.owned_get)
    def test_raw_wait_evidence_bound_permissions_alias_and_no_second_allowance(self):
        probe=Probe(self.root,time.monotonic()+2);raw=admission.canonical(probe.response)
        probe.receipt['owned_wait_raw_evidence']={'limit_bytes':wait.RAW_WAIT_LIMIT,
            'retained_bytes':wait.RAW_WAIT_LIMIT-len(raw),'overflow':False}
        self.serve(raw);probe.owned_wait();self.thread.join(2)
        record=probe.receipt['owned_wait_requests'][0];p=Path(record['response_raw_path'])
        self.assertEqual(p.read_bytes(),raw);self.assertEqual(p.stat().st_mode&0o777,0o400)
        self.assertEqual(p.stat().st_nlink,1)
        self.assertEqual(probe.receipt['owned_wait_raw_evidence']['retained_bytes'],wait.RAW_WAIT_LIMIT)
        with self.assertRaisesRegex(ValueError,'budget exhausted'):probe.owned_wait()
        self.assertEqual(len(self.requests),1)
        # A preexisting alias cannot be followed or overwrite a foreign witness.
        probe=Probe(self.root,time.monotonic()+2);foreign=self.root/'foreign';foreign.write_bytes(b'keep')
        (probe.evidence/'owned-wait-1.raw').symlink_to(foreign)
        self.serve(raw)
        with self.assertRaises(FileExistsError):probe.owned_wait()
        self.thread.join(2);self.assertEqual(foreign.read_bytes(),b'keep')

    def test_aggregate_overflow_keeps_only_bounded_failure_metadata(self):
        probe=Probe(self.root,time.monotonic()+2);raw=admission.canonical(probe.response)
        probe.receipt['owned_wait_raw_evidence']={'limit_bytes':wait.RAW_WAIT_LIMIT,
            'retained_bytes':wait.RAW_WAIT_LIMIT-len(raw)+1,'overflow':False}
        self.serve(raw)
        with self.assertRaisesRegex(ValueError,'aggregate overflow'):probe.owned_wait()
        record=probe.receipt['owned_wait_requests'][0]
        self.assertEqual(record['outcome'],'error');self.assertNotIn('response',record)
        self.assertTrue(probe.receipt['owned_wait_raw_evidence']['overflow'])
        self.assertEqual(list(probe.evidence.iterdir()),[])
        with self.assertRaisesRegex(ValueError,'budget exhausted'):probe.owned_wait()

    def test_expired_original_end_never_connects_or_mints_another_end(self):
        probe=Probe(self.root,time.monotonic()-.01)
        with self.assertRaises(TimeoutError):probe.owned_wait()
        self.assertEqual(probe.identities,0);self.assertNotIn('owned_wait_requests',probe.receipt)
    def test_original_absolute_end_interrupts_partial_body_and_joins_watchdog(self):
        probe=Probe(self.root,time.monotonic()+.12);self.serve(b'{',partial=True);start=time.monotonic()
        with patch.object(wait,'_handoff_expired_wait',wraps=wait._handoff_expired_wait) as handoff:
            with self.assertRaises(TimeoutError):probe.owned_wait()
        self.assertTrue(handoff.called)
        self.assertTrue(all(call.args[0] is probe for call in handoff.call_args_list))
        self.assertLess(time.monotonic()-start,.4)
        record=probe.receipt['owned_wait_requests'][0];self.assertEqual(record['outcome'],'error')
        self.assertTrue(record['watchdog_joined']);self.assertEqual(record['original_end_ns'],probe._original_wait['deadline']['end_ns'])
    def test_complete_json_in_truncated_http_body_is_never_observed(self):
        import http.client
        probe=Probe(self.root,time.monotonic()+1);raw=admission.canonical(probe.response)
        self.serve(raw,partial=True,partial_delay=0)
        with self.assertRaises(http.client.IncompleteRead) as caught:probe.owned_wait()
        self.assertEqual(caught.exception.partial,raw);self.assertEqual(caught.exception.expected,100)
        record=probe.receipt['owned_wait_requests'][0]
        self.assertEqual(record['outcome'],'error');self.assertEqual(record['error_type'],'IncompleteRead')
        self.assertNotIn('response',record);self.assertNotIn('status',record)
        self.assertTrue(record['watchdog_joined']);self.assertFalse(record['expired'])
        self.assertEqual(Path(record['response_raw_path']).read_bytes(),raw)

    def test_invalid_or_ambiguous_content_length_never_becomes_status(self):
        for length,transfer in (('invalid',None),('-1',None),('1,1',None),(None,'chunked')):
            with self.subTest(length=length,transfer=transfer):
                probe=Probe(self.root,time.monotonic()+1)
                self.serve(admission.canonical(probe.response),content_length=length,transfer_encoding=transfer)
                with self.assertRaisesRegex(ValueError,'inconsistent HTTP framing'):probe.owned_wait()
                self.thread.join(2)
                record=probe.receipt['owned_wait_requests'][0]
                self.assertEqual(record['outcome'],'error');self.assertNotIn('response',record)
                self.assertTrue(record['watchdog_joined'])

    def test_complete_chunked_and_close_delimited_responses_retain_status_bytes(self):
        for headers in ([('Transfer-Encoding','chunked')],[('Transfer-Encoding','chunked ')],[('Transfer-Encoding','CHUNKED\t')],[]):
            with self.subTest(headers=headers):
                probe=Probe(self.root,time.monotonic()+1);raw=admission.canonical(probe.response)
                parts=(raw[:7],raw[7:])
                wire=(b''.join(format(len(part),'x').encode()+b'\r\n'+part+b'\r\n' for part in parts)+b'0\r\nX-Receipt: complete\r\n\r\n') if headers else raw
                self.serve(raw,response_headers=headers,wire_body=wire)
                self.assertEqual(probe.owned_wait(),probe.response);self.thread.join(2)
                record=probe.receipt['owned_wait_requests'][0]
                self.assertEqual(Path(record['response_raw_path']).read_bytes(),raw)
                self.assertTrue(record['watchdog_joined'])

    def test_transfer_coding_and_incomplete_chunk_termination_never_become_status(self):
        probe=Probe(self.root,time.monotonic()+2);raw=admission.canonical(probe.response)
        chunk=format(len(raw),'x').encode()+b'\r\n'+raw
        malformed=[([('Transfer-Encoding','gzip')],raw),
                   ([('Transfer-Encoding','chunked ')],raw),
                   ([('Transfer-Encoding','CHUNKED\t')],raw),
                   ([('Transfer-Encoding','chunked'),('Transfer-Encoding','gzip')],chunk+b'\r\n0\r\n\r\n'),
                   ([('Transfer-Encoding','chunked')],chunk+b'\r\n0\r\n'),
                   ([('Transfer-Encoding','chunked')],chunk+b'XY0\r\n\r\n')]
        for headers,wire in malformed:
            with self.subTest(headers=headers,tail=wire[-10:]):
                probe=Probe(self.root,time.monotonic()+1)
                self.serve(raw,response_headers=headers,wire_body=wire)
                with self.assertRaises((ValueError,wait.http.client.HTTPException)):probe.owned_wait()
                self.thread.join(2)
                record=probe.receipt['owned_wait_requests'][0]
                self.assertEqual(record['outcome'],'error');self.assertNotIn('response',record)
                self.assertTrue(record['watchdog_joined']);self.assertFalse(record['expired'])

    def test_decimal_length_parser_refusal_cannot_become_close_delimited(self):
        probe=Probe(self.root,time.monotonic()+1);raw=admission.canonical(probe.response)
        self.serve(raw,content_length='9'*5000)
        with self.assertRaises((ValueError,wait.http.client.HTTPException)):probe.owned_wait()
        record=probe.receipt['owned_wait_requests'][0]
        self.assertEqual(record['outcome'],'error');self.assertNotIn('response',record)
        self.assertNotIn('status',record);self.assertTrue(record['watchdog_joined'])
        self.assertEqual(len(self.requests),1)

    def test_content_length_optional_whitespace_remains_complete(self):
        probe=Probe(self.root,time.monotonic()+1);raw=admission.canonical(probe.response)
        self.serve(raw,content_length=' '+str(len(raw))+'\t')
        self.assertEqual(probe.owned_wait(),probe.response)
        self.assertEqual(Path(probe.receipt['owned_wait_requests'][0]['response_raw_path']).read_bytes(),raw)

    def test_captured_root_expiry_during_validation_or_capture_cannot_return_status(self):
        for phase in ('validation','capture','capture-error-before','capture-error-after'):
            with self.subTest(phase=phase):
                request_count=len(self.requests)
                start=time.monotonic();end=start+1;clock=[start]
                probe=Probe(self.root,end);probe.deadline=end+10
                validate=wait.validate_status;immutable=probe.immutable
                refusal=OSError('SCRIPTED immutable capture failure')
                original_deadline=copy.deepcopy(probe._original_wait['deadline'])
                def check(value,binding):
                    result=validate(value,binding)
                    if phase=='validation':clock[0]=end+.01
                    return result
                def capture(name,raw):
                    if phase.startswith('capture-error'):
                        if phase.endswith('after'):clock[0]=end+.01
                        raise refusal
                    result=immutable(name,raw)
                    if phase=='capture':clock[0]=end+.01
                    return result
                self.serve(admission.canonical(probe.response))
                with patch.object(wait,'time',SimpleNamespace(monotonic=lambda:clock[0])), \
                        patch.object(wait,'validate_status',side_effect=check) as checked, \
                        patch.object(probe,'immutable',side_effect=capture) as captured:
                    if phase.startswith('capture-error'):
                        with self.assertRaises(OSError) as caught:probe.owned_wait()
                        self.assertIs(caught.exception,refusal)
                    else:
                        with self.assertRaisesRegex(TimeoutError,'original wait absolute end'):probe.owned_wait()
                self.thread.join(2);self.assertEqual(checked.call_count,1);self.assertEqual(captured.call_count,1)
                record=probe.receipt['owned_wait_requests'][0]
                self.assertEqual(record['outcome'],'error');self.assertNotIn('response',record)
                self.assertNotIn('status',record)
                if phase.startswith('capture-error'):
                    self.assertEqual(record['error_type'],'OSError');self.assertEqual(record['raw_capture_error'],'OSError')
                    self.assertNotIn('response_raw_path',record);self.assertEqual(list(probe.evidence.iterdir()),[])
                    self.assertEqual(record['expired'],phase.endswith('after'))
                else:
                    self.assertEqual(record['error_type'],'TimeoutError')
                    self.assertEqual(Path(record['response_raw_path']).read_bytes(),admission.canonical(probe.response))
                self.assertEqual(probe._original_wait['deadline'],original_deadline);self.assertEqual(len(self.requests),request_count+1)
                self.assertTrue(record['watchdog_joined']);self.assertEqual(probe.deadline,end+10)

    def test_early_failure_capture_before_or_after_end_keeps_error_and_handoff(self):
        for status,raw,cross in ((400,b'{"error":"refused"}',False),(400,b'{"error":"refused"}',True),
                                 (200,b'{',False),(200,b'{',True)):
            with self.subTest(status=status,cross=cross):
                request_count=len(self.requests);start=time.monotonic();end=start+1;clock=[start]
                probe=Probe(self.root,end);probe.deadline=end+10;immutable=probe.immutable
                original_deadline=copy.deepcopy(probe._original_wait['deadline']);calls=[]
                handoff=wait._handoff_expired_wait
                def capture(name,data):
                    result=immutable(name,data)
                    if cross:clock[0]=end+.01
                    return result
                def observed(owner,deadline):
                    calls.append((clock[0],owner,deadline,sys.exception()))
                    return handoff(owner,deadline)
                self.serve(raw,status=status)
                with patch.object(wait,'time',SimpleNamespace(monotonic=lambda:clock[0])), \
                        patch.object(probe,'immutable',side_effect=capture), \
                        patch.object(wait,'_handoff_expired_wait',side_effect=observed):
                    with self.assertRaises(ValueError) as caught:probe.owned_wait()
                self.thread.join(2)
                self.assertTrue(any(now<end for now,_,_,_ in calls))
                self.assertEqual(any(now>=end for now,_,_,_ in calls),cross)
                self.assertTrue(all(owner is probe and deadline==original_deadline['end_ns']/1_000_000_000
                                    and error is caught.exception for _,owner,deadline,error in calls))
                record=probe.receipt['owned_wait_requests'][0]
                self.assertEqual(record['outcome'],'error');self.assertEqual(record['expired'],cross)
                self.assertNotIn('status',record);self.assertNotIn('response',record)
                self.assertEqual(record['error_type'],type(caught.exception).__name__)
                self.assertEqual(Path(record['response_raw_path']).read_bytes(),raw)
                self.assertEqual(probe._original_wait['deadline'],original_deadline)
                self.assertEqual(probe.deadline,end+10);self.assertEqual(len(self.requests),request_count+1)

    def test_actual_peer_and_changed_owner_are_rejected(self):
        for injury in ('peer','changed'):
            with self.subTest(injury=injury):
                # One listener remains, each accepted connection gets a fresh server thread.
                probe=Probe(self.root,time.monotonic()+1)
                if injury=='peer':probe.pid+=1
                else:probe.owner_changes=True
                self.serve(admission.canonical(probe.response))
                with self.assertRaisesRegex(ValueError,'peer|owner changed'):probe.owned_wait()
                self.thread.join(2)
    def test_refusal_and_cancel_are_never_returned_as_pending(self):
        probe=Probe(self.root,time.monotonic()+1);self.serve(b'{"error":"context canceled"}',status=400)
        with self.assertRaisesRegex(ValueError,'HTTP refusal'):probe.owned_wait()
        record=probe.receipt['owned_wait_requests'][0]
        self.assertEqual(record['outcome'],'error');self.assertNotIn('response',record)
        self.assertEqual(Path(record['response_raw_path']).read_bytes(),b'{"error":"context canceled"}')
        self.assertEqual(record['bytes'],len(b'{"error":"context canceled"}'))
        self.assertTrue(record['watchdog_joined']);self.thread.join(2)
        raw=b'{"error":"context canceled"}';probe=Probe(self.root,time.monotonic()+1)
        self.serve(raw,status=400,partial=True,partial_delay=0)
        with self.assertRaises(wait.http.client.IncompleteRead):probe.owned_wait()
        record=probe.receipt['owned_wait_requests'][0]
        self.assertEqual(record['outcome'],'error');self.assertNotIn('response',record)
        self.assertEqual(Path(record['response_raw_path']).read_bytes(),raw);self.thread.join(2)
        probe=Probe(self.root,time.monotonic()+1);self.serve(b' '*1048577,status=400)
        with self.assertRaisesRegex(ValueError,'exceeds1MiB'):probe.owned_wait()
        record=probe.receipt['owned_wait_requests'][0]
        self.assertEqual(record['outcome'],'error');self.assertNotIn('response',record)
        self.assertEqual(record['raw_capture_status'],'response-overflow-metadata-only')
        self.assertNotIn('response_raw_path',record);self.assertEqual(list(probe.evidence.iterdir()),[])
    def test_lost_wait_response_remains_failure_without_pending_or_second_request(self):
        import http.client
        probe=Probe(self.root,time.monotonic()+1);self.serve(b'',drop=True)
        with self.assertRaises(http.client.RemoteDisconnected):probe.owned_wait()
        self.assertEqual(len(self.requests),1)
        self.assertEqual(probe.receipt['owned_wait_requests'][0]['outcome'],'error')

    def test_foreign_source_plan_run_and_lifecycle_are_rejected(self):
        binding,value=fixture(time.monotonic()+1)
        for injury in ('source','plan','run','package','terminal','succeeded','extra'):
            damaged=copy.deepcopy(value)
            if injury=='source':damaged['workflow']['provenance']['source_digest']='0'*64
            if injury=='plan':damaged['plan_identity']='0'*64
            if injury=='run':damaged['workflow']['run_id']='b'*32
            if injury=='package':damaged['workflow']['package']['digest']='0'*64
            if injury=='terminal':damaged['terminal']=False
            if injury=='succeeded':damaged['succeeded']=False
            if injury=='extra':damaged['untrusted']=1
            with self.subTest(injury=injury),self.assertRaises(ValueError):wait.validate_status(damaged,binding)
    def test_malformed_duplicate_and_oversized_responses_fail_closed(self):
        for raw in (b'{"version":1,"version":1}',b'{"number":NaN}',b'{' ,b' '*1048577):
            with self.subTest(bytes=len(raw)):
                probe=Probe(self.root,time.monotonic()+2);self.serve(raw)
                with self.assertRaises(ValueError):probe.owned_wait()
                self.thread.join(2)
                if len(raw)>1048576:
                    self.assertEqual(list(probe.evidence.iterdir()),[])
                    self.assertEqual(probe.receipt['owned_wait_requests'][0]['raw_capture_status'],'response-overflow-metadata-only')
    def test_staged_binding_mutation_refuses_before_connection(self):
        probe=Probe(self.root,time.monotonic()+1);probe._original_wait['workflow']['expected_identity']='0'*64
        with self.assertRaisesRegex(ValueError,'binding changed'):probe.owned_wait()
        self.assertEqual(probe.identities,0)


class ExpiredWaitHandoff(unittest.TestCase):
    def test_expired_root_drains_imminent_and_pending_alarm_before_reporting_and_cleanup(self):
        for pending in (False, True):
            with self.subTest(pending=pending):
                previous_handler=signal.getsignal(signal.SIGALRM)
                previous_alarm=signal.getitimer(signal.ITIMER_REAL)
                previous_mask=None
                alarms=[];cleaned=[]
                def expired(_signum,_frame):
                    alarms.append('duplicate alarm')
                    raise TimeoutError('alarm interrupted failure reporting')
                class SlowResult(unittest.TestResult):
                    def addError(inner,test,error):
                        time.sleep(.02)
                        super().addError(test,error)
                # The root was clipped slightly earlier than the component
                # alarm. The original root timeout remains the actual failure.
                owner=type('Owner',(),{})();owner.work_alarm_handler=expired
                owner.deadline=time.monotonic()+.005
                original_end=time.monotonic()-.001
                def work():
                    if pending:
                        signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGALRM})
                        if signal.SIGALRM not in signal.sigpending():signal.raise_signal(signal.SIGALRM)
                    try:
                        wait._handoff_expired_wait(owner,original_end)
                        raise TimeoutError('original wait absolute end')
                    finally:
                        signal.pthread_sigmask(signal.SIG_SETMASK,previous_mask)
                failed=unittest.FunctionTestCase(work)
                failed.addCleanup(lambda:cleaned.append('owned cleanup ran'))
                try:
                    previous_mask=signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGALRM})
                    signal.signal(signal.SIGALRM,expired)
                    signal.setitimer(signal.ITIMER_REAL,.005)
                    result=SlowResult();failed.run(result)
                    self.assertEqual(alarms,[]);self.assertEqual(cleaned,['owned cleanup ran'])
                    self.assertEqual(len(result.errors),1)
                    self.assertIn('original wait absolute end',result.errors[0][1])
                    self.assertEqual(signal.getitimer(signal.ITIMER_REAL),(0.0,0.0))
                    self.assertIs(signal.getsignal(signal.SIGALRM),expired)
                    self.assertNotIn(signal.SIGALRM,signal.sigpending())
                    self.assertGreater(owner.deadline,original_end)
                finally:
                    if previous_mask is not None:
                        signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGALRM})
                        signal.setitimer(signal.ITIMER_REAL,0)
                        if signal.SIGALRM in signal.sigpending():signal.sigwait({signal.SIGALRM})
                        signal.signal(signal.SIGALRM,previous_handler)
                        signal.setitimer(signal.ITIMER_REAL,*previous_alarm)
                        signal.pthread_sigmask(signal.SIG_SETMASK,previous_mask)

    def test_nonexpired_wait_and_foreign_timer_are_untouched(self):
        previous_handler=signal.getsignal(signal.SIGALRM)
        previous_alarm=signal.getitimer(signal.ITIMER_REAL)
        own=lambda _s,_f:None;foreign=lambda _s,_f:None
        owner=type('Owner',(),{})();owner.work_alarm_handler=own
        try:
            for current,end in ((own,time.monotonic()+3),(foreign,time.monotonic()-.001)):
                with self.subTest(foreign=current is foreign):
                    signal.signal(signal.SIGALRM,current);signal.setitimer(signal.ITIMER_REAL,2)
                    wait._handoff_expired_wait(owner,end)
                    self.assertIs(signal.getsignal(signal.SIGALRM),current)
                    self.assertGreater(signal.getitimer(signal.ITIMER_REAL)[0],1)
        finally:
            signal.setitimer(signal.ITIMER_REAL,0)
            signal.signal(signal.SIGALRM,previous_handler)
            signal.setitimer(signal.ITIMER_REAL,*previous_alarm)

    def test_elapsed_original_end_uses_handoff_before_connection(self):
        # An already-expired staged root cannot connect or return a status.
        with tempfile.TemporaryDirectory() as directory:
            probe=Probe(Path(directory),time.monotonic()+1)
            listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            self.addCleanup(listener.close);listener.bind(probe.address)
            probe.budget=lambda limit:limit
            original_end=time.monotonic()-.001
            probe._original_wait['deadline']['end_ns']=int(original_end*1_000_000_000)
            probe._original_wait_digest=admission.digest(probe._original_wait)
            with patch.object(wait,'_handoff_expired_wait') as handoff:
                with self.assertRaisesRegex(TimeoutError,'original wait end elapsed'):
                    probe.owned_wait()
            handoff.assert_called_once_with(probe,probe._original_wait['deadline']['end_ns']/1_000_000_000)
            self.assertNotIn('owned_wait_requests',probe.receipt)


class OriginalWaitPreparation(unittest.TestCase):
    def test_original_finite_source_binding_and_limits(self):
        value=wait.source_binding()
        self.assertEqual(value['original_plan_sha256'],'90e950d42c3b661eca94b4a6a8cbf31cf16980c206f1f760e359b6b3ba9a2128')
        self.assertEqual(value['engine_tuple']['engine_identity']['commit'], '5522b98b4cd79b1a5e26eab1bb3e6ba5ac641a81')
        self.assertFalse(value['runtime_qualified'])
        changed=copy.deepcopy(value);changed['source_files'][next(iter(changed['source_files']))]='0'*64
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'manifest.json';p.write_bytes(admission.canonical(changed))
            with patch.object(wait,'MANIFEST',p),patch.object(wait,'MANIFEST_SHA256',hashlib.sha256(p.read_bytes()).hexdigest()):
                with self.assertRaisesRegex(ValueError,'source or contract'):wait.source_binding()

    def test_actual_sqlite_original_deadline_scope_and_public_status_are_bound(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);probe=Probe(root,time.monotonic()+3);binding=probe._original_wait;value=probe.response
            probe.workspace=root;probe.public_fixture=lambda:type('Fixture',(),{'WORKFLOW':'workflows/ci.yml'})
            probe.require_materials=lambda:{'workflow':binding['workflow'],'binding':{'identity':binding['identity']}}
            probe.receipt['caller_deadline_cli_ingresses']=[{'end_ns':binding['deadline']['end_ns'], 'boot_id':binding['deadline']['boot_id']}]
            path=root/'.agent-workflow/state.db';path.parent.mkdir()
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE runs(id TEXT,snapshot BLOB,record BLOB,origin_id TEXT,generation INTEGER)')
                record={'native_plan_sha':'e'*64,'workflow_ref':'workflows/ci.yml'}
                db.execute('INSERT INTO runs VALUES(?,?,?,?,?)',('a'*32,json.dumps({'caller_deadline':binding['deadline']}),json.dumps(record),'a'*32,1))
            first={'run_id':'a'*32,'engine_status':value};probe.stage_original_wait(first)
            self.assertEqual(probe._original_wait,binding)
            retained=Path(probe.receipt['owned_wait_original_binding_path'])
            self.assertEqual(json.loads(retained.read_bytes()),{'binding':binding,
                'caller_deadline_cli_ingresses':probe.receipt['caller_deadline_cli_ingresses']})
            self.assertEqual(retained.stat().st_mode&0o777,0o400)
            self.assertEqual(retained.stat().st_nlink,1)
            self.assertEqual(probe.receipt['owned_wait_raw_evidence']['retained_bytes'],retained.stat().st_size)
            with self.assertRaises(FileExistsError):probe.stage_original_wait(first)
            self.assertEqual(probe.receipt['owned_wait_raw_evidence']['retained_bytes'],retained.stat().st_size)
            self.assertEqual(json.loads(retained.read_bytes())['binding'],binding)
            for injury in ('origin','renewed-end','boot','missing'):
                deadline=copy.deepcopy(binding['deadline'])
                origin='b'*32 if injury=='origin' else 'a'*32
                if injury=='renewed-end':deadline['end_ns']+=1
                if injury=='boot':deadline['boot_id']='foreign'
                snap={} if injury=='missing' else {'caller_deadline':deadline}
                with sqlite3.connect(path) as db:
                    db.execute('UPDATE runs SET origin_id=?,snapshot=?',(origin,json.dumps(snap)))
                with self.subTest(injury=injury),self.assertRaises(ValueError):probe.stage_original_wait(first)
    def test_default_component_get_loop_and_reader_bytecode_stay_original(self):
        from tests.current_ci_5522_original_component import CIRuntimeBoundary
        from tests.current_ci_5522_component import CurrentCIRuntimeBoundary
        self.assertIs(CurrentCIRuntimeBoundary.owned_get,FeedbackBoundary.owned_get)
        self.assertEqual(wait.CurrentCIWaitBoundary.owned_get.__code__.co_code,FeedbackBoundary.owned_get.__code__.co_code)
        component=CIRuntimeBoundary.__new__(CIRuntimeBoundary);states=iter(['running','succeeded']);calls=[]
        component.observe_root=lambda first:(calls.append('GET') or {'status':next(states)})
        component.budget=lambda limit:limit
        with patch('tests.current_ci_5522_original_component.time.sleep') as sleep:
            self.assertEqual(component._root_until_settled({}),{'status':'succeeded'})
        self.assertEqual(calls,['GET','GET']);sleep.assert_called_once_with(.05)

    def test_actual_changed_waits_keep_end_then_independent_final_get(self):
        component=wait.OwnedWorkflowWait();component.receipt={};events=[]
        component.stage_original_wait=lambda first:events.append('stage-original')
        statuses=iter(['running','running','succeeded'])
        component.owned_wait=lambda:{'workflow':{'status':next(statuses)}}
        component.observe_root=lambda first:(events.append('independent-final-GET') or {'status':'succeeded'})
        self.assertEqual(component._root_until_settled({}),{'status':'succeeded'})
        self.assertEqual(events,['stage-original','independent-final-GET'])


def __getattr__(name):
    """Resolve shared engine fixtures at their integration location."""
    if name.startswith("__") or name == "load_tests":
        raise AttributeError(name)
    from importlib import import_module
    return getattr(import_module(__name__ + "_runtime"), name)
