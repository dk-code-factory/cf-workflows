"""Portable fixed Address recorder/codec controls; no application runtime authority."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import itertools
import json
import threading
import time
import unittest
from unittest.mock import patch
from cf_workflows import admission
from tests import public_entry_address_phase_certificate as cert
from tests.test_public_entry_address_phase_capture import PhaseCapture, envelope
from tests.test_public_entry_address_phase_terminal import scripted_files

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
        fixture=PhaseCapture('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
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

    def test_same_complete_codec_pairs_out_of_order_responses_without_raw_rewrite(self):
        original=scripted_files();files=interleaved_files();raw=files['journal.jsonl']
        hooks,gh=cert.parse(files);serial_hooks,serial_gh=cert.parse(original)
        self.assertEqual((len(hooks),len(gh)),(500,237));self.assertEqual(hooks,serial_hooks);self.assertEqual(gh,serial_gh)
        self.assertEqual(files['journal.jsonl'],raw);self.assertNotEqual(raw,original['journal.jsonl'])
        self.assertEqual(len(raw.splitlines()),1974);self.assertEqual(set(files),set(original))

    def test_fixed237language_full_responses_brackets_and_pending_injuries(self):
        from tests.ci_grant_witness import closed_schedule
        commands=cert.commands();schedule=cert.witness_schedule()
        self.assertEqual([s['capture']['prefix'][0] for s in schedule if 'capture' in s],STARTS)
        self.assertEqual(len(commands),237);files=scripted_files();_,rows=cert.parse(files)
        cert.finite_gh(rows)
        for start in STARTS:
            for permutation in itertools.permutations(range(start+2,start+6)):
                order=list(range(237));order[start+2:start+6]=permutation
                changed=[deepcopy(rows[i]) for i in order]
                closed_schedule([commands[i] for i in order],list(commands),schedule)
                cert.finite_gh(changed)
            for a,b in [(start,start+1),(start+5,start+6)]:
                changed=list(commands);changed[a],changed[b]=changed[b],changed[a]
                with self.assertRaises(ValueError):closed_schedule(changed,list(commands),schedule)
        changed=deepcopy(rows);changed[2]['stdout']=b'foreign response'
        with self.assertRaises(ValueError):cert.finite_gh(changed)
        base=interleaved_files();parsed=[json.loads(r) for r in base['journal.jsonl'].splitlines()]
        index=next(i for i,r in enumerate(parsed) if r['kind']=='gh_response' and r['data']['ordinal']==6)
        for value in (False,True,0,-1,238,3):
            changed=deepcopy(parsed);changed[index]['data']['ordinal']=value
            if value==3:
                # Duplicate response to3 followed by its genuine response.
                pass
            with self.subTest(ordinal=value),self.assertRaises(ValueError):
                cert.parse({**base,'journal.jsonl':b''.join(admission.canonical(r)+b'\n' for r in changed)})
        changed=deepcopy(parsed);changed[index]['hook']+=1
        with self.assertRaises(ValueError):cert.parse({**base,'journal.jsonl':b''.join(admission.canonical(r)+b'\n' for r in changed)})

    def test_transaction_deadline_release_and_original_primary_preservation(self):
        fixture=PhaseCapture('runTest');fixture.setUp();self.addCleanup(fixture.doCleanups)
        observer=fixture.observer;journal=observer.Journal(fixture.workspace)
        try:
            end=journal.deadline;journal.thread_lock.acquire();journal.deadline=time.monotonic()+.02
            with self.assertRaises(observer.Refused):
                with journal.transaction():self.fail('expired lock acquired')
            self.assertLess(journal.deadline,end);journal.thread_lock.release()
            journal.deadline=time.monotonic()-1
            with self.assertRaises(observer.Refused):
                with journal.transaction():self.fail('expired transaction entered')
            self.assertFalse(journal.thread_lock.locked())
            journal.deadline=end
            with self.assertRaisesRegex(RuntimeError,'^primary$'):
                with journal.transaction():raise RuntimeError('primary')
            self.assertFalse(journal.thread_lock.locked())
        finally:journal.close()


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

    def test_actual_full_typed_replay_and_physical_hook_spans_accept_only_fixed_epochs(self):
        files=scripted_files();hooks,rows=cert.parse(files);frozen=cert.replay()
        action_ids=['SCRIPTED-physical-action-'+str(i) for i in range(1,17)]
        projected=[{'request':{'request':{'phase':source['phase'],
            'context':{'attempt_id':action_ids[source['action']-1]}}},
            'GH_start':actual['GH_start'],'GH_end':actual['GH_end']}
            for actual,source in zip(hooks,frozen['hooks'])]
        order=[0,1,5,4,3,2,6,*range(7,237)];changed=[deepcopy(rows[i]) for i in order]
        for index,row in enumerate(changed):row['ordinal']=index+1
        cert.gh_evidence(projected,changed,action_ids,frozen)
        injury=deepcopy(changed);injury[2]['stdout']=b'foreign complete response'
        with self.assertRaises(ValueError):cert.gh_evidence(projected,injury,action_ids,frozen)
        injury=deepcopy(projected);source=next(h for h in injury if h['GH_end']>h['GH_start']);source['GH_end']-=1
        with self.assertRaisesRegex(ValueError,'GH span differs'):
            cert.gh_evidence(injury,changed,action_ids,frozen)


if __name__=='__main__':unittest.main()
