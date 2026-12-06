"""Finite generated-host terminal drivers; qualification inputs are source-pending."""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time

from cf_workflows import admission
from tests import public_entry_reply_fixture as original_reply
from tests.ci_grant_witness import WitnessBoundary
from tests.installed_feedback_evidence import Closure
from tests.installed_minigraph_component import verify_report_association
from tests.public_entry_read_component import ReadCodexTerminal, verify_native_input
from tests.public_entry_reply_component import ReplyCodexAudienceHeld

ROOT = Path(__file__).parent/'fixtures/public_entry_reply_full'
BINDING = ROOT/'terminal-qualification.json'


def require_qualification(case):
    value=admission.load_json(BINDING.read_bytes())
    if case not in ('read-claude','reply-codex','reply-claude'):
        raise ValueError('one original generated-host terminal case required')
    if value['engine_tuple'] is None or value['cases'][case]['runtime_binding'] is None:
        raise ValueError('exact reviewed engine/image/package terminal qualification binding pending')
    # Source prep cannot accidentally become runnable through an environment override.
    raise ValueError('source-frozen terminal producer/consumer qualification remains pending')


class ReadClaudeTerminal(ReadCodexTerminal):
    host_target='claude'

    def prepare(self):
        require_qualification('read-claude')


class ReplyCodexTerminal(ReplyCodexAudienceHeld):
    host_target='codex'
    terminal_result=ReadCodexTerminal.terminal_result
    start_original=ReadCodexTerminal.start_original

    def prepare(self):
        require_qualification('reply-'+self.host_target)

    def execute(self):
        ReadCodexTerminal.execute(self)
        self.receipt['qualification']='original full Reply terminal/public lookup; SCRIPTED Codex MODEL only'

    def provider_fixture(self):
        return ROOT/'terminal_codex.py'

    def prepare_provider(self):
        directory=self.workspace/'bridge';directory.mkdir(mode=0o700)
        for name,source in original_reply.provider_files().items():
            (directory/name).write_bytes(source.read_bytes())
        bridge=directory/'hold_codex.py'
        descriptor=self.workspace/'.fixture-observations/scenario.json'
        descriptor.write_bytes((Path(__file__).parent/'fixtures/ci_grant/reply-held-v1.descriptor.json').read_bytes())
        descriptor.chmod(0o444)
        (bridge.parent/'reply_held.py').write_bytes((original_reply.ROOT/'terminal_codex.py').read_bytes())
        bridge.write_bytes((ROOT/'terminal_codex.py').read_bytes());bridge.chmod(0o700)
        descriptor=self.workspace/'.fixture-observations/reply-publication.json'
        descriptor.write_bytes(admission.canonical({'version':1,'case':'success'}));descriptor.chmod(0o444)
        return bridge

    def terminal_evidence(self,label,run_id):
        """Require original engine/report/claim/intent/effect associations, never HOLD credit."""
        turns=self.provider_turns(self.capture_provider_witness('terminal-'+label))
        self.case.assertEqual(len(turns),2)
        self.case.assertTrue(all(turn['report_emitted'] is True for turn in turns))
        collector=Closure(self.base,self.namespace,self.evidence/label,time.monotonic()+self.budget(1.5))
        captured=collector.capture(self.workspace/'.agent-workflow/state.db',run_id)
        self.receipt.setdefault('reply_closures',[]).append(captured);root=Path(captured['directory'])
        def rows(path,table):
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=0)) as db:
                db.row_factory=sqlite3.Row
                return [dict(row) for row in collector.query(db,'SELECT * FROM '+table)]
        engine={table:[admission.load_json(row['record']) for row in rows(root/'engine.sqlite',table)]
                for table in ('attempts','action_attempts','workers','messages','runs')}
        self.case.assertEqual(len(engine['workers']),2);self.case.assertEqual(len(engine['messages']),2)
        attempts=[a for a in engine['attempts'] if a.get('agent_task')]
        self.case.assertEqual(len(attempts),2)
        workers={w['id']:w for w in engine['workers']};by_claim={}
        for turn in turns:
            [attempt]=[a for a in attempts if a['agent_task']['input']['input']['claim']==turn['assignment']['claim']]
            [message]=[m for m in engine['messages'] if m['task_attempt_id']==attempt['id']]
            worker=workers[message['worker_id']]
            verify_native_input(self.case,attempt['agent_task']['input'],turn)
            verify_report_association(self.case,worker,message,attempt,turn)
            self.case.assertEqual(worker['session_id'],turn['session'])
            definition='audience' if turn['assignment']['task']['kind']=='publication_audience' else 'leaf'
            self.case.assertEqual(worker['agent_definition']['bytes'],(self.installed/f'workflows/agents/{definition}.yaml').read_text())
            by_claim[turn['assignment']['claim']]=worker['id']
        self.case.assertEqual(len(set(by_claim.values())),2)
        [name]=captured['ledgers'];ledger=root/('ledger-'+name)
        claims=rows(ledger,'claims');reports=rows(ledger,'accepted_reports');intents=rows(ledger,'publication_intents')
        self.case.assertEqual(len(claims),2);self.case.assertEqual(len(reports),3);self.case.assertEqual(len(intents),1)
        for turn in turns:
            [claim]=[claim for claim in claims if claim['id']==turn['assignment']['claim']]
            self.case.assertEqual((claim['state'],claim['agent']),('complete',by_claim[claim['id']]))
            self.case.assertTrue(any(report['reference']==claim['report'] and report['agent']==claim['agent'] for report in reports))
        intent=intents[0];self.case.assertEqual(intent['state'],'applied')
        self.case.assertTrue(intent['receipt']);self.case.assertEqual(rows(ledger,'publication_lock'),[])
        receipt=admission.load_json(intent['receipt']);contract=admission.load_json((ROOT/'contract.json').read_bytes())
        self.case.assertEqual(receipt['result'],contract['reply'])
        audience=turns[1];self.case.assertEqual(audience['report']['audience']['fingerprint'],intent['fingerprint'])
        self.case.assertEqual(audience['assignment']['payload'],{'intent':admission.load_json(intent['value']),'fingerprint':intent['fingerprint']})
        actions=engine['action_attempts'];self.case.assertTrue(all(a['state']=='completed' for a in actions))
        frozen=admission.load_json((ROOT/'expected-gh-full.json').read_bytes())['cases']['success']
        def operation(record):
            value=record['input']
            if value.get('operation') is not None:return value['operation']
            if 'results' in value:return 'native_accept'
            # These two direct action callsites are fixed in captured publication.yml.
            step=record['attempt']['step_id']
            if step=='published' and set(value)=={'plan','id','agent','report'}:return 'publication_execute'
            if step=='recorded' and set(value)=={'plan','id','receipt'}:return 'publication_record'
            raise ValueError('unknown original Reply action callsite')
        self.case.assertEqual(Counter(operation(a) for a in actions),Counter(frozen['successful_operations']))
        self.snapshot_witness('live')
        self.reply_terminal_provider={name:turn for name,turn in zip(('reply-responder.jsonl','reply-audience.jsonl'),turns)}
        return {'claims':claims,'reports':reports,'intents':intents,'workers':sorted(workers),
                'messages':sorted(m['id'] for m in engine['messages'])}

    def capture_stable(self,label):
        try:return WitnessBoundary.capture_stable(self,label)
        finally:
            records=self.capture_provider_witness('poststop-'+label)
            try:
                turns=self.provider_turns(records)
                expected=self.reply_terminal_provider
                if (any(turn!=expected[row['name']] for row,turn in zip(records,turns))
                        or len(turns)!=2 or not all(turn['report_emitted'] is True for turn in turns)):
                    raise ValueError('original completed Reply provider witness differs')
            except Exception:
                self.deny('reply-terminal-poststop-provider-witness-invalid')


class ReplyClaudeTerminal(ReplyCodexTerminal):
    host_target='claude'
