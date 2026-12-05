"""Original three-task address boundary; all native output is scripted MODEL data."""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import time

from cf_workflows import admission
from tests import installed_feedback_fixture as original
from tests import public_entry_address_fixture as fixture
from tests.installed_feedback_component import FeedbackBoundary
from tests.installed_feedback_evidence import Closure, owned_file
from tests.installed_minigraph_component import verify_report_association
from tests.public_entry_read_component import ReadClaudeIngress, ReadCodexTerminal, verify_native_input


def decoded_report(report):
    value = {k:v for k,v in report.items() if k not in ('commit_message','audience') or v is not None}
    if isinstance(value.get('deliverables'),str): value['deliverables']=json.loads(value['deliverables'])
    return value


def verify_claims(case, claims, reports, turns):
    case.assertEqual(len(claims),3);case.assertEqual(len(reports),3);case.assertEqual(len(turns),3)
    case.assertEqual([t['assignment']['task']['skill'] for t in turns],fixture.SKILLS)
    by_claim={r['id']:r for r in claims};by_report={r['reference']:r for r in reports}
    case.assertEqual(len(by_claim),3);case.assertEqual(len(by_report),3)
    for turn in turns:
        assignment=turn['assignment'];case.assertIn(assignment['claim'],by_claim)
        claim=by_claim[assignment['claim']];case.assertEqual(claim['state'],'complete')
        case.assertEqual(claim['task'],assignment['task']['id']);case.assertIn(claim['report'],by_report)
        accepted=by_report[claim['report']]
        case.assertEqual((accepted['task'],accepted['agent']),(claim['task'],claim['agent']))
        case.assertEqual(json.loads(accepted['report']),decoded_report(turn['report']))


class AddressClaudeIngress(ReadClaudeIngress):
    def public_fixture(self):
        return fixture

    def require_materials(self):
        saved=super().require_materials()
        self.case.assertEqual(saved['workflow']['intent']['inputs']['validation_commands'],[])
        return saved

    def __init__(self,case):
        FeedbackBoundary.__init__(self,case,'pending-reentry')
        self.receipt.update(address_runtime_contract=fixture.check_contract(),
            qualification='Claude generated address ingress/lookup; original read HOLD, not Claude SDK')

    def execute(self):
        super().execute()
        self.receipt['qualification']='Claude generated address ingress/lookup; original read HOLD, not Claude SDK'


class AddressCodexTerminal(ReadCodexTerminal):
    def public_fixture(self):
        return fixture

    def require_materials(self):
        saved=super().require_materials()
        self.case.assertEqual(saved['workflow']['intent']['inputs']['validation_commands'],[])
        return saved

    def __init__(self,case):
        FeedbackBoundary.__init__(self,case,'pending-reentry')
        self.receipt.update(address_runtime_contract=fixture.check_contract(),
            transport='SCRIPTED Codex MODEL three original address candidates; helpers alone accept')

    def provider_fixture(self):
        return fixture.ROOT / 'terminal_codex.py'

    def prepare_provider(self):
        bridge=self.workspace/'bridge';bridge.mkdir()
        (self.workspace/'.fixture-observations').chmod(0o700)
        for name,source in fixture.provider_files().items():
            (bridge/name).write_bytes(source.read_bytes())
        executable=bridge/'hold_codex.py';executable.chmod(0o700)
        return executable

    def repository_state(self):
        binding=self.receipt['host_tools']['git'];git=Path(binding['path'])
        self.case.assertEqual(git,git.resolve(strict=True))
        self.case.assertTrue(git.is_file())
        self.case.assertEqual(original.digest(git.read_bytes()),binding['sha256'])
        result=subprocess.run([str(git),'rev-parse','HEAD','HEAD^{tree}'],cwd=self.workspace,
            env=self.environment,capture_output=True,timeout=self.budget(1),check=True)
        status=subprocess.run([str(git),'status','--porcelain'],cwd=self.workspace,
            env=self.environment,capture_output=True,timeout=self.budget(1),check=True)
        self.case.assertLessEqual(len(result.stdout)+len(status.stdout),4096)
        self.case.assertEqual(status.stdout,b'')
        self.case.assertEqual(original.digest((self.workspace/'source.txt').read_bytes()),
                              json.loads((fixture.ROOT/'contract.json').read_bytes())['source_sha256'])
        return result.stdout.decode().splitlines()

    def prepare(self):
        super().prepare()
        self.initial_repository_state=self.repository_state()
        self.case.assertEqual(self.initial_repository_state[0],self.receipt['git']['head'])

    def terminal_evidence(self,label,run_id):
        witness=self.capture_provider_witness('proof-'+label)
        self.case.assertEqual(witness['status'],'captured',witness);self.case.assertIs(witness['complete'],True,witness)
        source=owned_file(Path(witness['path']),self.evidence)
        raw=source.read_bytes();self.case.assertLessEqual(len(raw),1048576)
        self.case.assertEqual(original.digest(raw),witness['sha256'])
        turns=[admission.load_json(line) for line in raw.splitlines()]
        self.case.assertEqual(len(turns),3)
        capture=Closure(self.base,self.namespace,self.evidence/label,time.monotonic()+self.budget(1.5))
        preserved=capture.capture(self.workspace/'.agent-workflow/state.db',run_id)
        self.receipt.setdefault('terminal_closures',[]).append(preserved);root=Path(preserved['directory'])
        def rows(path,table):
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=0)) as db:
                db.row_factory=sqlite3.Row
                return [dict(row) for row in capture.query(db,'SELECT * FROM '+table)]
        engine_rows={table:rows(root/'engine.sqlite',table) for table in
            ('runs','attempts','action_attempts','workers','messages','invocations','admission_requests')}
        records=lambda table:[admission.load_json(r['record']) for r in engine_rows[table]]
        workers=records('workers');messages=records('messages')
        native=[r for r in records('attempts') if r.get('agent_task')]
        self.case.assertEqual(len(workers),3);self.case.assertEqual(len(messages),3);self.case.assertEqual(len(native),3)
        self.case.assertEqual(len({w['id'] for w in workers}),3)
        worker_by_id={w['id']:w for w in workers};message_by_worker={m['worker_id']:m for m in messages}
        native_by_claim={r['agent_task']['input']['input']['claim']:r for r in native}
        self.case.assertEqual(len(native_by_claim),3)
        self.case.assertEqual(len(message_by_worker),3)
        worker_by_claim={}
        for turn in turns:
            attempt=native_by_claim[turn['assignment']['claim']]
            worker=worker_by_id[attempt['result']['outputs']['agent']]
            worker_by_claim[turn['assignment']['claim']]=worker
            verify_report_association(self.case,worker,message_by_worker[worker['id']],attempt,turn)
            verify_native_input(self.case,attempt['agent_task']['input'],turn)
            self.case.assertEqual(worker['agent_definition']['bytes'],(self.installed/'workflows/agents/leaf.yaml').read_text())
        native_runs=[r for r in records('runs') if r['workflow_ref']=='workflows/native.yml']
        self.case.assertEqual(len(native_runs),3)
        for run in native_runs:
            for name in ('retry','checklist','prepare'):self.case.assertEqual(run['jobs'][name]['status'],'skipped')
        actions=records('action_attempts')
        self.case.assertEqual(Counter(a['input'].get('operation','native_accept') for a in actions),Counter(fixture.OPERATIONS))
        self.case.assertTrue(all(a['state']=='completed' for a in actions))
        for action in actions:
            operation=action['input'].get('operation','native_accept');output=action['result']['output']
            if operation=='native_accept':
                for key,expected in {'complete':True,'settled':True,'retry':False,'checklist':False}.items():
                    self.case.assertIs(output[key],expected)
            elif operation=='decisions_gate':self.case.assertEqual((output['ask'],output['refresh']),(False,False))
            elif operation=='decisions_status':self.case.assertEqual(output['dependent_work'],'released')
        self.case.assertEqual(len(preserved['ledgers']),1)
        ledger=root/('ledger-'+preserved['ledgers'][0])
        ledger_rows={t:rows(ledger,t) for t in ('claims','submissions','accepted_reports','operations')}
        verify_claims(self.case,ledger_rows['claims'],ledger_rows['accepted_reports'],turns)
        self.case.assertEqual(len(ledger_rows['submissions']),3)
        accept_by_claim={a['input']['payload']['claim']:a['result']['output'] for a in actions
                         if a['input'].get('operation','native_accept')=='native_accept'}
        self.case.assertEqual(set(accept_by_claim),set(worker_by_claim))
        for turn in turns:
            [claim]=[c for c in ledger_rows['claims'] if c['id']==turn['assignment']['claim']]
            [submission]=[r for r in ledger_rows['submissions'] if r['claim_id']==claim['id']]
            [accepted]=[r for r in ledger_rows['accepted_reports'] if r['reference']==claim['report']]
            worker=worker_by_claim[claim['id']]
            wrapper=admission.load_json((root/claim['report'].replace('/','-')).read_bytes())
            self.case.assertEqual((claim['agent'],accepted['agent'],submission['agent'],wrapper['agent']),
                                  (worker['id'],)*4)
            output=accept_by_claim[claim['id']]
            self.case.assertEqual((output['claim'],output['agent'],output['report']),
                                  (claim['id'],worker['id'],claim['report']))
            self.case.assertEqual((wrapper['agent'],wrapper['claim']),(claim['agent'],claim['id']))
            self.case.assertEqual(wrapper['report'],decoded_report(turn['report']))
            self.case.assertEqual((submission['agent'],submission['round']),(claim['agent'],0))
        self.case.assertEqual(len(preserved['reconciliations']),1)
        reconciliation=root/('reconciliation-'+preserved['reconciliations'][0])
        [decision]=rows(reconciliation,'results');self.case.assertEqual(rows(reconciliation,'answers'),[])
        [turn]=[t for t in turns if t['assignment']['task']['skill']=='reconcile-decisions']
        [claim]=[c for c in ledger_rows['claims'] if c['id']==turn['assignment']['claim']]
        context=turn['assignment']['decisions']
        self.case.assertEqual((decision['claim'],decision['report'],decision['context']),
                             (claim['id'],claim['report'],context['governing']))
        self.case.assertEqual(json.loads(decision['sources']),context['bound'])
        self.case.assertEqual(json.loads(decision['value']),decoded_report(turn['report'])['deliverables']['decisions'])
        self.case.assertEqual(turns[2]['assignment']['decisions']['result'],claim['report'])
        for table in ('publication_intents','publication_events','publication_effects','local_commits','report_rejections','native_failures'):
            self.case.assertEqual(rows(ledger,table),[])
        (root/'provider.json').write_bytes(admission.canonical(turns))
        repository=self.repository_state()
        self.case.assertEqual(repository,self.initial_repository_state)
        return {'repository':repository,'engine':engine_rows,'ledger':ledger_rows,'decisions':decision,
            'artifacts':{r:preserved['files'][r.replace('/','-')]['sha256'] for r in preserved['references']},
            'provider_sha256':original.digest(raw)}

    def execute(self):
        super().execute()
        self.receipt['qualification']='original address three-task terminal/helper acceptance/public result; SCRIPTED MODEL only'
