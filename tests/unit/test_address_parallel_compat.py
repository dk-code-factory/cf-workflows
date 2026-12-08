"""Portable fixed Address recorder/codec controls; no application runtime authority."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import unittest
from unittest.mock import patch
from cf_workflows import admission
from tests import public_entry_address_phase_certificate as cert
from tests import test_public_entry_address_phase_capture as phase_capture
from tests.test_public_entry_address_phase_capture import envelope
from tests.test_public_entry_address_phase_terminal_runtime import scripted_files

STARTS=[0,7,16,25,32,41,50,59,66,75,84,91,100,109,118,127,136,145,154,161,170,179,188,195,204,213,220,229]


def interleaved_files():
    files=scripted_files();rows=[json.loads(line) for line in files['journal.jsonl'].splitlines()]
    requests=[r for r in rows if r['kind']=='gh_request' and r['data']['ordinal'] in (3,4,5,6)]
    responses=[r for r in rows if r['kind']=='gh_response' and r['data']['ordinal'] in (3,4,5,6)]
    chosen=[r for r in rows if r in requests+responses];assert len(chosen)==8
    position=next(i for i,r in enumerate(rows) if r in chosen)
    rows=[r for r in rows if r not in chosen]
    rows[position:position]=requests+list(reversed(responses))
    return {**files,'journal.jsonl':b''.join(admission.canonical(r)+b'\n' for r in rows)}


class AddressParallel(unittest.TestCase):
    def test_same_real_atomic_recorder_unique_ordinals_and_complete_raw(self):
        fixture=phase_capture.PhaseCapture('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        observer=fixture.observer;first=threading.Event();second=threading.Event();barrier=threading.Barrier(4,timeout=1)
        original_append=observer.Journal.append;lock=threading.Lock();seen=[]
        def append(journal,hook,kind,data):
            if kind=='gh_request':
                with lock:index=len(seen);seen.append(data['ordinal'])
                if index==0:
                    first.set();second.wait(.05)
                elif index==1:second.set()
            return original_append(journal,hook,kind,data)
        def prior(root,argv,data=None,**bounds):return (argv[-1]+'\n').encode()
        commands=[['gh','api','--hostname','github.com','--method','GET','fixture/'+str(i)] for i in range(4)]
        def original(operation,request,root,provider):
            def call(argv):barrier.wait();return observer.capture.run(root,argv)
            with ThreadPoolExecutor(max_workers=4) as pool:
                values=list(pool.map(call,commands))
            self.assertEqual(values,[(argv[-1]+'\n').encode() for argv in commands]);return {'complete':True}
        with patch.object(observer.Journal,'append',append),patch.object(observer.capture,'run',prior):
            self.assertEqual(fixture.invoke(original),{'complete':True})
        rows=fixture.rows();requests=[r for r in rows if r['kind']=='gh_request'];responses=[r for r in rows if r['kind']=='gh_response']
        self.assertTrue(first.is_set());self.assertTrue(second.is_set())
        self.assertEqual([r['data']['ordinal'] for r in requests],[1,2,3,4])
        self.assertEqual({r['data']['ordinal'] for r in responses},{1,2,3,4});self.assertEqual(len(rows),11)
        self.assertEqual(len(fixture.cells()),len({r for row in rows for k,r in row['data'].items() if k in ('request','identity','stdout','response')}))
        fixture.assert_private()


    def test_real_Address_reservation_retains236accepted_one_refused_and_schedule_receipt(self):
        from tests.test_ci_grant_witness import Fixture as Owner
        from tests.public_entry_address_phase_component import AuthenticatedAddressCodex
        from tests.public_entry_address_image_component import CASE,FIXTURE,commands as original_commands
        from tests.test_public_entry_address_image import stub as address_stub
        from prfix.core import STATE_ENV,state_directory
        owner=Owner();owner.setUp();self.addCleanup(owner.doCleanups)
        c=AuthenticatedAddressCodex(unittest.TestCase());owner.components.append(c);c.completed=True
        c.namespace.mkdir(parents=True,mode=0o700)
        with patch.dict('os.environ',{STATE_ENV:str(c.namespace)}):state_directory(c.workspace,create=True)
        descriptor=c.workspace/'.fixture-observations/scenario.json';descriptor.parent.mkdir(mode=0o700)
        descriptor.write_bytes((FIXTURE/(CASE+'.descriptor.json')).read_bytes());descriptor.chmod(0o444)
        c.reserve_fixture_witness(CASE,original_commands())
        self.assertEqual(c.reservation['accepted'],(True,)*236+(False,))
        self.assertEqual(c.reservation['schedule'],cert.witness_schedule())
        self.assertEqual(c.receipt['fixture_witness_reservation']['schedule_sha256'],
            cert.sha(admission.canonical(c.reservation['schedule'])))
        frozen=cert.replay();order=[0,1,5,4,3,2,6,*range(7,237)]
        for index in order:
            original=frozen['gh'][index];request=cert.strict(frozen['cells'][original['request']].encode())
            data=b'' if request['stdin'] is None else request['stdin'].encode()
            if index==236:
                with self.assertRaises(address_stub.Refused):address_stub.execute(request['argv'][1:],data,
                    descriptor=descriptor,manifests=FIXTURE,log=c.reservation['log'])
            else:address_stub.execute(request['argv'][1:],data,descriptor=descriptor,manifests=FIXTURE,log=c.reservation['log'])
        raw=c.reservation['log'].read_bytes();record=c.snapshot_witness('live')
        self.assertEqual(c.verdict(record),raw);self.assertEqual(len(raw.splitlines()),237)
        for index,accepted in [(0,False),(236,True)]:
            rows=[cert.strict(r) for r in raw.splitlines()];rows[index]['accepted']=accepted
            changed=b''.join(admission.canonical(r)+b'\n' for r in rows)
            path=c.immutable('acceptance-injury-%d.jsonl'%index,changed)
            with self.assertRaises(ValueError):c.verdict({**record,'path':path,'sha256':cert.sha(changed)})


if __name__=='__main__':unittest.main()
