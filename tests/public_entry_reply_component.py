"""Genuine granted reply reaches an independent audience HOLD, never publication."""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import signal
import stat
import time
from cf_workflows import admission
from tests import public_entry_reply_fixture as fixture
from tests.ci_grant_image_prerequisite import content_prerequisite
from tests.ci_grant_witness import WitnessBoundary, identity
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_feedback_evidence import Closure
from tests.installed_minigraph_component import verify_report_association
from tests.public_entry_read_component import verify_native_input
from tests.public_entry_address_component import AddressCodexTerminal


class ReplyCodexAudienceHeld(WitnessBoundary):
    def public_fixture(self):
        return fixture

    def witness_schedule(self):
        return fixture.witness_schedule()

    def __init__(self, case):
        super().__init__(case)
        self.receipt['reply_contract'] = fixture.check_contract()
        self.receipt['qualification'] = 'unexecuted granted reply audience HOLD; SCRIPTED MODEL only'

    def image_prerequisite(self):
        path = Path(os.environ['CF_F03F_IMAGE_RECEIPT'])
        if path.name != 'phase-B-receipt.json':
            raise ValueError('original P1 phase-B receipt required')
        facts = content_prerequisite(path.parent, Path(__file__).parents[1])
        self.case.assertEqual((facts['image_id'], facts['reference']), (fixture.IMAGE_ID, fixture.IMAGE))
        self.image = facts['reference']
        self.receipt['image_prerequisite'] = facts
        return facts, {'commits': facts['commits']}

    def prepare_provider(self):
        bridge = self.workspace / 'bridge'
        bridge.mkdir(mode=0o700, exist_ok=True)
        for name, source in fixture.provider_files().items(): (bridge / name).write_bytes(source.read_bytes())
        (bridge / 'hold_codex.py').chmod(0o700)
        parent = self.workspace / '.fixture-observations';parent.mkdir(mode=0o700)
        descriptor = parent / 'scenario.json'
        descriptor.write_bytes((Path(__file__).parent / 'fixtures/ci_grant/reply-held-v1.descriptor.json').read_bytes())
        descriptor.chmod(0o444)
        return bridge / 'hold_codex.py'

    def prepare(self):
        fixture.check_contract()
        if fixture.RUNTIME_BINDING is None:
            raise ValueError('separately reviewed current-pin runtime binding required')
        FeedbackBoundary.prepare(self)
        self.reserve_fixture_witness('reply-held-v1', fixture.expected_commands())
        self.initial_repository_state = AddressCodexTerminal.repository_state(self)

    def capture_provider_witness(self, label):
        try:
            now = time.monotonic();remaining = signal.getitimer(signal.ITIMER_REAL)[0]
            if self.cleanup_end is not None and not remaining:
                raise ValueError('original provider evidence timer missing')
            end = min(self.cleanup_end or self.deadline, now+.25,
                      now+remaining if remaining else self.deadline)
            with self.bounded(end):
                return self._capture_provider_witness(label)
        except Exception as error:
            self.deny('reply-provider-capture-'+type(error).__name__)
            record = {'label':label,'status':'error','error_type':type(error).__name__}
            self.receipt.setdefault('reply_provider_capture_errors',[]).append(record)
            return [record]

    def _capture_provider_witness(self, label):
        """D2 anchored stable fd reader + immutable raw copies, before any JSON parse."""
        records = self.receipt.setdefault('reply_provider_witnesses', [])
        current = []
        for name in ('reply-responder.jsonl','reply-audience.jsonl'):
            record = {'label':label,'name':name,'status':'error'}
            if len(records) >= 32: return current
            records.append(record);current.append(record)
            try:
                raw, _, info = self.read(self.workspace / '.fixture-observations' / name, 1048576)
                record.update(bytes=len(raw),sha256=fixture.digest(raw),complete=len(raw)==info.st_size and len(raw)<=1048576)
                # Even malformed/partial diagnostic bytes are retained before assertion.
                target = 'reply-provider-' + format(len(records),'02') + '.raw'
                self.immutable(target,raw[:1048576]);record.update(status='captured',path=str(self.evidence / target))
            except Exception as error:
                record.update(status='missing' if isinstance(error,FileNotFoundError) else 'error',error_type=type(error).__name__)
        return current

    def dispatch_public(self, label):
        try: return super().dispatch_public(label)
        finally: self.capture_provider_witness('dispatch-'+label)

    def capture_failure_evidence(self):
        self.capture_provider_witness('failure-before-cleanup')
        return super().capture_failure_evidence()

    def provider_turns(self, records):
        names=('reply-responder.jsonl','reply-audience.jsonl')
        if (len(records)!=2 or tuple(r.get('name') for r in records)!=names
                or any(r['status']!='captured' or not r.get('complete') for r in records)):
            raise ValueError('complete fixed provider captures required')
        turns=[]
        with self.bounded(self.phase_end()):
            directory=self.directory(self.evidence)
            try:
                if identity(os.fstat(directory))!=self.evidence_identity:
                    raise ValueError('provider evidence destination changed')
                for record in records:
                    path=Path(record['path'])
                    if path.parent!=self.evidence or not path.name.startswith('reply-provider-') or not path.name.endswith('.raw'):
                        raise ValueError('fixed private provider copy required')
                    fd=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
                    with os.fdopen(fd,'rb') as stream:
                        before=os.fstat(stream.fileno());raw=stream.read(1048577);after=os.fstat(stream.fileno())
                    if (not stat.S_ISREG(before.st_mode) or before.st_nlink!=1
                            or identity(before)[2:]!=(os.getuid(),os.getgid(),0o400)
                            or (identity(before),before.st_nlink,before.st_size,before.st_mtime_ns,before.st_ctime_ns)
                               !=(identity(after),after.st_nlink,after.st_size,after.st_mtime_ns,after.st_ctime_ns)
                            or len(raw)!=record['bytes'] or fixture.digest(raw)!=record['sha256']
                            or len(raw)>1048576 or not raw.endswith(b'\n') or len(raw.splitlines())!=1):
                        raise ValueError('immutable complete provider JSON record required')
                    turns.append(admission.load_json(raw))
                if identity(os.stat(self.evidence,follow_symlinks=False))!=self.evidence_identity:
                    raise ValueError('provider evidence detached')
            finally:os.close(directory)
        return turns

    def capture_stable(self, label):
        try: return super().capture_stable(label)
        finally:
            records=self.capture_provider_witness('poststop-'+label)
            validation={'label':label,'status':'error'}
            self.receipt.setdefault('reply_poststop_validations',[]).append(validation)
            try:
                turns=self.provider_turns(records)
                expected=self.reply_barrier_provider
                if (set(expected)!={'reply-responder.jsonl','reply-audience.jsonl'}
                        or any(turn!=expected[record['name']] for record,turn in zip(records,turns))
                        or turns[0]['report_emitted'] is not True or turns[1]['report_emitted'] is not False
                        or turns[1]['report'] is not None):
                    raise ValueError('provider role/claim/turn/report differs from accepted barrier')
                validation.update(status='validated',sha256=[record['sha256'] for record in records])
            except Exception as error:
                validation['error_type']=type(error).__name__
                self.deny('reply-poststop-provider-witness-invalid')

    def require_one_root(self, snapshot, run_id):
        self.case.assertEqual([r['id'] for r in snapshot['roots']],[run_id])
        self.case.assertEqual(snapshot['roots'][0]['workflow_ref'],fixture.WORKFLOW)
        self.case.assertEqual(snapshot['admission_root_ids'],[run_id])

    def barrier_evidence(self, label, run_id):
        turns = self.provider_turns(self.capture_provider_witness('barrier-'+label))
        responder,audience = turns
        self.case.assertIs(responder['report_emitted'],True);self.case.assertIs(audience['report_emitted'],False)
        self.case.assertIsNone(audience['report'])
        collector = Closure(self.base,self.namespace,self.evidence / label,time.monotonic()+self.budget(1.5))
        captured = collector.capture(self.workspace / '.agent-workflow/state.db',run_id)
        self.receipt.setdefault('reply_closures',[]).append(captured);root = Path(captured['directory'])
        def rows(path, table):
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=0)) as db:
                db.row_factory=sqlite3.Row
                return [dict(row) for row in collector.query(db,'SELECT * FROM '+table)]
        engine = {t:[admission.load_json(r['record']) for r in rows(root / 'engine.sqlite',t)]
                  for t in ('attempts','action_attempts','workers','messages','runs')}
        actions = engine['action_attempts']
        self.case.assertEqual(Counter(a['input'].get('operation','native_accept') for a in actions),Counter(fixture.OPERATIONS))
        self.case.assertTrue(all(a['state']=='completed' for a in actions))
        self.case.assertEqual(len(engine['workers']),2);self.case.assertEqual(len(engine['messages']),2)
        native = [a for a in engine['attempts'] if a.get('agent_task')]
        self.case.assertEqual(len(native),2)
        workers = {w['id']:w for w in engine['workers']};messages={m['worker_id']:m for m in engine['messages']}
        self.case.assertEqual(len(workers),2);self.case.assertEqual(set(workers),set(messages))
        by_claim = {}
        for turn in turns:
            [attempt] = [a for a in native if a['agent_task']['input']['input']['claim']==turn['assignment']['claim']]
            [message] = [m for m in messages.values() if m['task_attempt_id']==attempt['id']]
            worker = workers[message['worker_id']];by_claim[turn['assignment']['claim']]=worker['id']
            verify_native_input(self.case,attempt['agent_task']['input'],turn)
            self.case.assertEqual(worker['session_id'],turn['session'])
            definition = 'leaf' if turn['report_emitted'] else 'audience'
            self.case.assertEqual(worker['agent_definition']['bytes'],(self.installed / f'workflows/agents/{definition}.yaml').read_text())
            if turn['report_emitted']: verify_report_association(self.case,worker,message,attempt,turn)
            else:
                self.case.assertNotEqual(message['status'],'succeeded');self.case.assertNotEqual(attempt['status'],'succeeded')
        self.case.assertEqual(len(set(by_claim.values())),2)
        [name] = captured['ledgers'];ledger = root / ('ledger-'+name)
        claims = rows(ledger,'claims');reports = rows(ledger,'accepted_reports');intents = rows(ledger,'publication_intents')
        self.case.assertEqual(len(claims),2);self.case.assertEqual(len(reports),1);self.case.assertEqual(len(intents),1)
        by_id={c['id']:c for c in claims};done=by_id[responder['assignment']['claim']];held=by_id[audience['assignment']['claim']]
        self.case.assertEqual((done['state'],done['agent']),('complete',by_claim[done['id']]))
        self.case.assertEqual((held['state'],held['agent'],held['report']),('claimed','',''))
        self.case.assertEqual((reports[0]['reference'],reports[0]['agent']),(done['report'],done['agent']))
        intent=intents[0];self.case.assertEqual((intent['state'],intent['receipt']),('prepared',''))
        self.case.assertEqual(audience['assignment']['task']['publication'],{'id':intent['id'],'fingerprint':intent['fingerprint']})
        self.case.assertEqual(audience['assignment']['payload'],{'intent':json.loads(intent['value']),'fingerprint':intent['fingerprint']})
        for table in ('publication_effects','publication_lock'):
            self.case.assertEqual(rows(ledger,table),[])
        self.case.assertEqual(len(rows(ledger,'submissions')),1)
        self.snapshot_witness('live')
        # Pin only after genuine engine/helper/claim/intent associations passed.
        self.reply_barrier_provider={name:admission.load_json(admission.canonical(turn))
            for name,turn in zip(('reply-responder.jsonl','reply-audience.jsonl'),turns)}
        return {'claims':claims,'reports':reports,'intents':intents,'workers':sorted(workers),'messages':sorted(m['id'] for m in messages.values()),
                'operations':Counter(a['input'].get('operation','native_accept') for a in actions)}

    def execute(self):
        try:
            self.start_controller();first=self.dispatch_public('first-start');saved=self.require_materials()
            run_id=self.require_pending(first);self.receipt['original_root']=run_id
            while not (self.workspace / '.fixture-observations/reply-audience.jsonl').exists():
                self.observe_root(first);time.sleep(self.budget(.05))
            before=self.barrier_evidence('reply-held-before',run_id)
            second=self.dispatch_public('held-lookup');self.require_pending(second,run_id)
            self.case.assertEqual(self.require_materials(),saved)
            after=self.barrier_evidence('reply-held-after',run_id);self.case.assertEqual(before,after)
            self.require_one_root(self.runtime_snapshot('reply-held-root'),run_id)
            self.case.assertEqual(AddressCodexTerminal.repository_state(self),self.initial_repository_state)
            self.case.assertFalse(self.forbidden.exists());self.completed=True
            self.receipt.update(result=second,qualification='granted original reply: responder accepted, independent audience held; no publication or completion')
        except BaseException:
            self.work_failed=True;self.deny('reply-work-failed')
            raise
