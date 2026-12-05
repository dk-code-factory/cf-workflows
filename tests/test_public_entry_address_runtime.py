"""Original address helper contracts; actual generated-host cases are opt-in."""
from contextlib import closing
import copy
import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from cf_workflows import admission, package
from tests import dk_pr_fix as _helpers  # noqa: F401
from tests import installed_feedback_fixture as original
from tests import public_entry_address_fixture as fixture
from tests import public_entry_read_fixture as read
from tests.installed_feedback_evidence import Closure

import action
from prfix import capture, decisions
from prfix.core import STATE_ENV, read_artifact, state_directory


def endpoint_module():
    def load(name, path):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        return module
    with tempfile.TemporaryDirectory(prefix='address-model-source-') as directory:
        staged = Path(directory)
        for name, source in fixture.provider_files().items():
            (staged / name).write_bytes(source.read_bytes())
        hold = load('hold_protocol', staged / 'hold_protocol.py')
        with patch.dict(sys.modules, {'hold_protocol': hold}):
            terminal = load('read_terminal', staged / 'read_terminal.py')
        with patch.dict(sys.modules, {'hold_protocol': hold, 'read_terminal': terminal}):
            address = load('address_terminal', staged / 'hold_codex.py')
    return address, terminal, hold


class HelperFixture:
    """Real installed action protocol and SQLite; only gh command bytes are scripted."""
    def __init__(self, root):
        self.base = Path(root); self.workspace = self.base / 'workspace'; self.workspace.mkdir()
        fixture.seed(self.workspace)
        for key, value in (('user.name','F03c Fixture'),('user.email','fixture@example.invalid'),('commit.gpgsign','false')):
            subprocess.run(['git','config','--local',key,value],cwd=self.workspace,check=True,timeout=2)
        (self.workspace / '.fixture-observations').mkdir(mode=0o700)
        self.namespace = self.base / 'state'; self.namespace.mkdir()
        self.environment = patch.dict(os.environ, {STATE_ENV: str(self.namespace)})
        self.environment.start()
        state_directory(self.workspace, create=True)
        self.provider = capture.GitHub(self.workspace); self.actions = []; self.number = 0
        self.service = json.loads((original.FIXTURE / 'image/service.json').read_bytes())
        self.protocol, self.read_protocol, self.hold = endpoint_module()
        self.modules = patch.dict(sys.modules, {'hold_protocol': self.hold, 'read_terminal': self.read_protocol})
        self.modules.start()
        self.original_run = capture.run
        self.port = patch.object(capture, 'run', side_effect=self.command); self.port.start()
        request = {**fixture.REQUEST, 'logical_run': 'address-contract'}
        raw = admission.canonical(request); ref = 'requests/' + fixture.digest(raw) + '.json'
        (self.namespace / 'requests').mkdir(); (self.namespace / ref).write_bytes(raw)
        snap = self.operation('snapshot_request', {'request': ref})
        self.prepared = self.operation('prepare', {'snapshot': snap['snapshot'], 'controls': {
            'tasks': fixture.SKILLS, 'finalizers': [], 'reviewers': [],
            'adapters': self.protocol.CONTRACT['adapters'], 'turns': 8}})
        self.plan_ref = self.prepared['plan']; self.plan = read_artifact(self.workspace, self.plan_ref)
        self.ledger = self.namespace / 'runs' / (fixture.digest(b'address-contract') + '.sqlite')

    def close(self):
        self.port.stop(); self.modules.stop(); self.environment.stop()

    def command(self, root, argv, data=None, *, env=None, **bounds):
        if argv[:1] == ['git']:
            return self.original_run(root, argv, data, env=env, **bounds)
        if root != self.workspace or argv[:5] != ['gh','api','--hostname','github.com','--method']:
            raise AssertionError('unexpected command port')
        if argv[5] == 'GET' and argv[6:] and len(argv) == 7 and data is None:
            return admission.canonical(self.service['get'][argv[6]])
        if argv[5:] == ['POST','graphql','--include','--input','-'] and json.loads(data) == self.service['graphql']['input']:
            return b'HTTP/1.1 200 OK\r\n\r\n' + admission.canonical(self.service['graphql']['result'])
        if (argv[5:] == ['POST','graphql','--include','--input','-'] and json.loads(data) == {
                'query': decisions.ISSUE_QUERY,
                'variables': {'owner': 'fixture', 'name': 'one-leaf', 'number': 17}}):
            repo = {'id': 'R_fixture', 'nameWithOwner': 'fixture/one-leaf',
                    'url': 'https://github.com/fixture/one-leaf'}
            value = {'data': {'repository': {**repo, 'pullRequest': {
                'id': 'PR_fixture', 'fullDatabaseId': '117', 'number': 17,
                'url': 'https://github.com/fixture/one-leaf/pull/17',
                'headRefOid': self.service['commits']['head'], 'repository': repo,
                'closingIssuesReferences': {'totalCount': 0, 'nodes': [], 'pageInfo': {
                    'hasNextPage': False, 'hasPreviousPage': False, 'startCursor': None, 'endCursor': None}}}}}}
            return b'HTTP/1.1 200 OK\r\n\r\n' + admission.canonical(value)
        raise AssertionError('unlisted immutable fixture command')

    def operation(self, name, payload):
        self.number += 1
        inputs = {'operation': name, 'payload': payload}
        result = action.handle('invoke', {'protocol':'action-v1','phase':'execute','input':inputs,
            'context':{'operation_key':'address-' + str(self.number), 'execution_fingerprint':'f' * 64}},
            self.workspace, self.provider)['result']
        self.actions.append({'state':'completed', 'input':inputs, 'result':result})
        return result['output']

    def claim(self, index):
        return self.operation('claim', {'plan':self.plan_ref,'task':self.plan['tasks'][index]['id'],'cycle':1,'turns':8})

    def emit(self, claim):
        endpoint = self.protocol.Endpoint(self.workspace); endpoint.state = 'turn'
        frame = {'id':9,'method':'turn/start','params':{'threadId':endpoint.thread,
            'input':[{'type':'text','text':self.protocol.full_prompt(claim['task_input'])}],
            'outputSchema':copy.deepcopy(self.read_protocol.CONTRACT['schema'])}}
        frames = endpoint.handle(frame)
        return json.loads(frames[1]['params']['item']['text']), frame

    def accept(self, claim, report, index):
        return self.operation('native_accept', {'plan':self.plan_ref,'claim':claim['claim'],'round':0,'mode':'initial',
            'results':{'initial':{'status':'succeeded','output':{'status':'succeeded',
              'agent':'agent_' + str(index + 1) * 32,'report':report}},
              'retry':{'status':'skipped'},'checklist':{'status':'skipped'}}})

    def complete(self):
        self.operation('alignment_gate', {'plan':self.plan_ref})
        accepted = []
        for index in range(3):
            claim = self.claim(index); report, _ = self.emit(claim)
            accepted.append(self.accept(claim, report, index))
            self.operation('task_status', {'plan':self.plan_ref,'claim':claim['claim']})
            if index == 1:
                self.gate = self.operation('decisions_gate', {'plan':self.plan_ref,'task':self.plan['tasks'][index]['id']})
                self.status = self.operation('decisions_status', {'plan':self.plan_ref})
        self.operation('coverage', {'plan':self.plan_ref})
        self.completion = self.operation('completion', {'plan':self.plan_ref})
        return accepted

    def engine_scaffolding(self):
        """Only Closure's linkage scaffold; NEVER an engine acceptance/result claim."""
        path = self.workspace / '.agent-workflow/state.db'; path.parent.mkdir(exist_ok=True)
        root = 'a' * 32; child = 'b' * 32
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE runs(id TEXT,origin_id TEXT,record TEXT)')
            for ident, workflow in ((root,fixture.WORKFLOW),(child,'workflows/helper.yml')):
                db.execute('INSERT INTO runs VALUES(?,?,?)',(ident,root,json.dumps({'id':ident,'workflow_ref':workflow,'status':'succeeded'})))
            db.execute('CREATE TABLE admission_requests(run_id TEXT)'); db.execute('INSERT INTO admission_requests VALUES(?)',(root,))
            db.execute('CREATE TABLE attempts(id TEXT,run_id TEXT,record TEXT)')
            db.execute('CREATE TABLE action_attempts(attempt_id TEXT,record TEXT)')
            for n, record in enumerate(self.actions):
                ident = str(n); db.execute('INSERT INTO attempts VALUES(?,?,?)',(ident,child,'{}'))
                db.execute('INSERT INTO action_attempts VALUES(?,?)',(ident,json.dumps(record)))
            for sql in ('CREATE TABLE workers(id TEXT,run_id TEXT,record TEXT)',
                        'CREATE TABLE messages(worker_id TEXT,record TEXT)', 'CREATE TABLE invocations(run_id TEXT,record TEXT)'):
                db.execute(sql)
        return path, root


class AddressCase(unittest.TestCase):
    def helper(self):
        temp = tempfile.TemporaryDirectory(prefix='address-pure-'); self.addCleanup(temp.cleanup)
        helper = HelperFixture(temp.name); self.addCleanup(helper.close)
        return helper


class AddressFixtureContract(AddressCase):
    def test_original_three_roles_schema_and_default_options_are_frozen(self):
        import yaml
        h = self.helper(); self.assertEqual(fixture.check_contract()['skills'], fixture.SKILLS)
        wrapper = yaml.safe_load((package.ROOT / fixture.WORKFLOW).read_bytes())
        self.assertEqual(wrapper['jobs']['feedback']['with']['tasks'], fixture.SKILLS)
        self.assertEqual(wrapper['jobs']['feedback']['with']['validation_commands'], '${{ inputs.validation_commands }}')
        self.assertEqual(h.plan.get('validation_commands', []), [])
        from cf_workflows import dk_pr_feedback
        self.assertEqual(dk_pr_feedback.check_options(fixture.ENTRY,None)['additional_validation_commands'],
                         {'value':[],'source':'default'})
        self.assertEqual([(t['skill'],t['kind'],t['writes'],t['definition']) for t in h.plan['tasks']],
            [('read-feedback','inspection',False,'leaf'),('reconcile-decisions','decisions',False,'leaf'),('address-feedback','fix',True,'leaf')])

    def test_closed_three_turn_protocol_preserves_exact_prompts_and_inputs(self):
        h = self.helper(); accepted = h.complete()
        rows = [json.loads(x) for x in (h.workspace / '.fixture-observations/codex-terminal.jsonl').read_bytes().splitlines()]
        self.assertEqual([r['assignment']['task']['skill'] for r in rows], fixture.SKILLS)
        self.assertTrue(all(r['report_emitted'] for r in rows))
        for row, result in zip(rows, accepted):
            self.assertEqual(h.protocol.validate(row['prompt'],row['schema']), row['assignment'])
            self.assertTrue(result['complete']); self.assertFalse(result['retry']); self.assertFalse(result['checklist'])
        self.assertEqual(rows[2]['assignment']['decisions']['result'], accepted[1]['report'])

    def test_wrong_role_order_context_schema_authority_or_extra_turn_never_emit(self):
        h = self.helper(); claim = h.claim(0); assignment = claim['task_input']
        for mutate in (lambda a:a['task'].update(skill='address-feedback'),lambda a:a.update(authorization={'write':True}),
                       lambda a:a['task'].update(checklist=[]),lambda a:a['snapshot'].update(head='0'*40)):
            value = copy.deepcopy(assignment); mutate(value)
            with self.subTest(value=value['task']['skill']), self.assertRaises((ValueError,KeyError)):
                h.protocol.validate(h.protocol.full_prompt(value), h.read_protocol.CONTRACT['schema'])
        report, frame = h.emit(claim)
        with self.assertRaises(ValueError): h.emit(claim)
        with self.assertRaises(ValueError): h.protocol.validate(frame['params']['input'][0]['text'], {})
        self.assertEqual(len((h.workspace / '.fixture-observations/codex-terminal.jsonl').read_bytes().splitlines()),1)
        h2=self.helper();first=h2.claim(0);candidate,_=h2.emit(first);h2.accept(first,candidate,0)
        second=h2.claim(1)
        for key in ('role_prompt','language_review_passes'):
            value=copy.deepcopy(second['task_input']);value['decisions'][key]='changed'
            with self.subTest(context=key),self.assertRaises(ValueError):
                h2.protocol.validate(h2.protocol.full_prompt(value),h2.read_protocol.CONTRACT['schema'])


class AddressHelperContract(AddressCase):
    def test_real_three_claims_accept_decisions_release_and_no_change_coverage(self):
        from collections import Counter
        h = self.helper(); before = (h.workspace / 'source.txt').read_bytes(); accepted = h.complete()
        self.assertEqual(Counter(a['input']['operation'] for a in h.actions),Counter(fixture.OPERATIONS))
        self.assertTrue(h.completion['complete']); self.assertEqual(h.gate['ask'],False); self.assertEqual(h.gate['refresh'],False)
        self.assertEqual(h.status['dependent_work'],'released'); self.assertEqual((h.workspace / 'source.txt').read_bytes(),before)
        with sqlite3.connect(h.ledger) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0],3)
            self.assertEqual(db.execute('SELECT count(*) FROM claims WHERE state="complete"').fetchone()[0],3)
            for table in ('report_rejections','native_failures','local_commits','publication_intents','publication_events','publication_effects'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
        path = decisions.ledger_path(h.namespace,'address-contract')
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute('SELECT report FROM results').fetchall(),[(accepted[1]['report'],)])
            self.assertEqual(db.execute('SELECT count(*) FROM answers').fetchone()[0],0)

    def test_invalid_decision_or_handoff_cannot_complete_original_coverage(self):
        h = self.helper(); first = h.claim(0); report,_=h.emit(first);h.accept(first,report,0)
        claim = h.claim(1); report,_=h.emit(claim); report['deliverables']='{}'
        refused = h.accept(claim,report,1);self.assertFalse(refused['complete'])
        self.assertFalse(h.operation('coverage',{'plan':h.plan_ref})['complete'])
        with self.assertRaises(ValueError): h.operation('decisions_status',{'plan':h.plan_ref})
        h2 = self.helper(); h2.complete(); rows=[json.loads(x) for x in (h2.workspace/'.fixture-observations/codex-terminal.jsonl').read_bytes().splitlines()]
        value=copy.deepcopy(rows[2]['assignment']);value['decisions']['dependent_work']='blocked'
        with self.assertRaises(ValueError): h2.protocol.validate(h2.protocol.full_prompt(value),rows[2]['schema'])

    def test_terminal_three_way_association_rejects_missing_duplicate_or_cross_claim_rows(self):
        from tests.public_entry_address_component import verify_claims
        h=self.helper();accepted=h.complete()
        with sqlite3.connect(h.ledger) as db:
            db.row_factory=sqlite3.Row
            claims=[dict(r) for r in db.execute('SELECT * FROM claims')]
            reports=[dict(r) for r in db.execute('SELECT * FROM accepted_reports')]
        turns=[json.loads(x) for x in (h.workspace/'.fixture-observations/codex-terminal.jsonl').read_bytes().splitlines()]
        verify_claims(self,claims,reports,turns)
        for corrupt in ('missing','duplicate','cross-claim'):
            bad=copy.deepcopy(claims)
            if corrupt=='missing':bad.pop()
            elif corrupt=='duplicate':bad[1]=bad[0]
            else:bad[0]['report']=accepted[2]['report']
            with self.subTest(corrupt=corrupt),self.assertRaises(AssertionError):verify_claims(self,bad,reports,turns)

    def test_terminal_actual_worker_joins_reject_foreign_helper_and_accept_output(self):
        """Real helper acceptance versus explicit SCRIPTED engine IDs, never runtime evidence."""
        from tests.public_entry_address_component import AddressCodexTerminal
        leaf=(package.ROOT/'workflows/agents/leaf.yaml').read_text()
        for injury in (None,'foreign-helper-agent','accept-agent','accept-claim','accept-report'):
            with self.subTest(injury=injury):
                h=self.helper()
                if injury=='foreign-helper-agent':
                    # Feed a foreign opaque ID through genuine native_accept; do not edit its SQL/artifacts.
                    original_accept=h.accept
                    with patch.object(h,'accept',side_effect=lambda claim,report,index:
                            original_accept(claim,report,8 if index==0 else index)):
                        h.complete()
                else:
                    h.complete()
                turns=[json.loads(line) for line in (h.workspace/'.fixture-observations/codex-terminal.jsonl').read_bytes().splitlines()]
                # Only engine-side linkage is scripted. The helper claims, reports, submission,
                # immutable wrapper and operation outputs above are real unchanged helper results.
                engine,root=h.engine_scaffolding()
                with sqlite3.connect(engine) as db:
                    for index,turn in enumerate(turns):
                        worker='agent_'+str(index+1)*32
                        native_run='c'*31+str(index+1);attempt_id='scripted-native-'+str(index)
                        attempt={'id':attempt_id,'status':'succeeded','agent_task':{'input':{
                            'turns':8,'input':turn['assignment'],
                            'prompt':turn['prompt'].rsplit(h.protocol.MARKER,1)[0],
                            'output':{'format':'json','schema':turn['schema'],'repair_attempts':0}}},
                            'result':{'outputs':{'agent':worker,'structured':turn['report']}}}
                        worker_row={'id':worker,'session_id':turn['session'],'agent_definition':{'bytes':leaf}}
                        message={'worker_id':worker,'task_attempt_id':attempt_id,'status':'succeeded',
                            'result':{'session_id':turn['session'],'outputs':{'response':json.dumps(turn['report'])}}}
                        run={'id':native_run,'workflow_ref':'workflows/native.yml','status':'succeeded',
                            'jobs':{name:{'status':'skipped'} for name in ('retry','checklist','prepare')}}
                        db.execute('INSERT INTO runs VALUES(?,?,?)',(native_run,root,json.dumps(run)))
                        db.execute('INSERT INTO attempts VALUES(?,?,?)',(attempt_id,native_run,json.dumps(attempt)))
                        db.execute('INSERT INTO workers VALUES(?,?,?)',(worker,native_run,json.dumps(worker_row)))
                        db.execute('INSERT INTO messages VALUES(?,?)',(worker,json.dumps(message)))
                    if injury and injury.startswith('accept-'):
                        # Deliberately corrupt only SCRIPTED engine action metadata, never helper rows.
                        for rowid,raw in db.execute('SELECT rowid,record FROM action_attempts').fetchall():
                            record=json.loads(raw)
                            if record['input']['operation']=='native_accept':
                                output=record['result']['output'];field=injury.removeprefix('accept-')
                                output[field]={'agent':'agent_'+'9'*32,
                                    'claim':turns[1]['assignment']['claim'],
                                    'report':next(a['result']['output']['report'] for a in h.actions
                                        if a['input']['operation']=='native_accept' and
                                           a['input']['payload']['claim']==turns[1]['assignment']['claim'])}[field]
                                db.execute('UPDATE action_attempts SET record=? WHERE rowid=?',(json.dumps(record),rowid))
                                break
                component=AddressCodexTerminal.__new__(AddressCodexTerminal)
                component.case=self;component.base=h.base;component.workspace=h.workspace
                component.namespace=h.namespace;component.evidence=h.base/'evidence';component.evidence.mkdir(mode=0o700)
                component.installed=h.base/'scripted-install';role=component.installed/'workflows/agents/leaf.yaml'
                role.parent.mkdir(parents=True);role.write_text(leaf)
                git=Path(shutil.which('git')).resolve(strict=True)
                component.receipt={'host_tools':{'git':{'path':str(git),'sha256':fixture.digest(git.read_bytes())}}}
                component.deadline=time.monotonic()+5;component.environment=dict(os.environ)
                component.initial_repository_state=component.repository_state()
                if injury is None:
                    component.terminal_evidence('same-shared-terminal-proof',root)
                else:
                    with self.assertRaises(AssertionError):
                        component.terminal_evidence('same-shared-terminal-proof',root)


class AddressCaptureContract(AddressCase):
    def test_repository_state_uses_bound_host_git_with_inherited_forbidden_path(self):
        from tests.public_entry_address_component import AddressCodexTerminal
        h=self.helper();component=AddressCodexTerminal.__new__(AddressCodexTerminal)
        git=Path(shutil.which('git')).resolve(strict=True)
        component.case=self;component.workspace=h.workspace;component.deadline=time.monotonic()+5
        component.receipt={'host_tools':{'git':{'path':str(git),'sha256':fixture.digest(git.read_bytes())}}}
        tools=h.base/'forbidden-tools';tools.mkdir()
        marker=h.base/'forbidden-git-called'
        forbidden=tools/'git';forbidden.write_text('#!/bin/sh\n: > "'+str(marker)+'"\nexit 97\n');forbidden.chmod(0o700)
        component.environment={**os.environ,'PATH':str(tools)}
        inherited=dict(component.environment)
        with patch('tests.public_entry_address_component.subprocess.run',wraps=subprocess.run) as run:
            state=component.repository_state()
        self.assertEqual(len(state),2);self.assertFalse(marker.exists())
        self.assertEqual(component.environment,inherited)
        self.assertEqual([call.args[0] for call in run.call_args_list],
            [[str(git),'rev-parse','HEAD','HEAD^{tree}'],[str(git),'status','--porcelain']])
        component.receipt['host_tools']['git']['sha256']='0'*64
        with patch('tests.public_entry_address_component.subprocess.run') as run:
            with self.assertRaises(AssertionError):component.repository_state()
            run.assert_not_called()

    def test_orphan_known_reconciliation_sidecars_require_owned_private_regular_files(self):
        for injury in (None,'symlink','hardlink','fifo','mode'):
            with self.subTest(injury=injury):
                h=self.helper();h.complete();engine,root=h.engine_scaffolding()
                main=decisions.ledger_path(h.namespace,'address-contract')
                with sqlite3.connect(main) as db:
                    self.assertEqual(db.execute('PRAGMA journal_mode').fetchone()[0],'delete')
                # A real DELETE-mode Record ignores this known-run orphan; the collector must still inspect it.
                sidecar=main.with_name(main.name+'-shm');other=h.base/'unrelated-sidecar'
                other.write_bytes(b'unchanged orphan sidecar');other.chmod(0o600)
                if injury=='symlink':sidecar.symlink_to(other)
                elif injury=='hardlink':os.link(other,sidecar)
                elif injury=='fifo':os.mkfifo(sidecar,0o600)
                else:sidecar.write_bytes(other.read_bytes());sidecar.chmod(0o644 if injury=='mode' else 0o600)
                before=sidecar.lstat();other_before=other.read_bytes()
                collector=Closure(h.base,h.namespace,h.base/'sidecar-capture',time.monotonic()+2)
                if injury is None:collector.capture(engine,root)
                else:
                    with self.assertRaises((ValueError,OSError)):collector.capture(engine,root)
                after=sidecar.lstat()
                self.assertEqual((after.st_dev,after.st_ino,after.st_mode,after.st_nlink),
                                 (before.st_dev,before.st_ino,before.st_mode,before.st_nlink))
                self.assertEqual(other.read_bytes(),other_before)

    def test_real_reconciliation_store_captures_with_original_claim_ledger(self):
        h=self.helper();h.complete();engine,root=h.engine_scaffolding()
        closure=Closure(h.base,h.namespace,h.base/'captured',time.monotonic()+2).capture(engine,root)
        [name]=closure['reconciliations']
        with sqlite3.connect(h.base/'captured'/('reconciliation-'+name)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM results').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM answers').fetchone()[0],0)
        self.assertEqual(closure['ledgers'],[h.ledger.name])

    def test_reconciliation_path_schema_wal_and_bounds_fail_closed(self):
        # Directly exercise the new narrow source-defined reader on genuine stores.
        h=self.helper();h.complete();path=decisions.ledger_path(h.namespace,'address-contract')
        original_bytes=path.read_bytes()
        for injury in ('schema','coordinate','oversized','symlink','deadline'):
            path.write_bytes(original_bytes)
            target=h.base/('captured-'+injury);collector=Closure(h.base,h.namespace,target,time.monotonic()+1)
            with self.subTest(injury=injury):
                if injury=='schema':
                    with sqlite3.connect(path) as db:db.execute('PRAGMA user_version=99')
                elif injury=='oversized':
                    with sqlite3.connect(path) as db:db.execute('UPDATE results SET value=?',('x'*(1048577),))
                elif injury=='symlink':path.rename(path.with_suffix('.saved'));path.symlink_to(path.with_suffix('.saved'))
                elif injury=='deadline':collector.deadline=time.monotonic()-1
                try:
                    with self.assertRaises((ValueError,TimeoutError)):
                        collector.reconciliation(path, set() if injury=='coordinate' else {h.ledger.name})
                finally:
                    if path.is_symlink():path.unlink();path.with_suffix('.saved').rename(path)
        engine,root=h.engine_scaffolding()
        for name in ('f'*64+'.reconciliation.sqlite-wal',path.stem+'.unknown.sqlite'):
            extra=path.with_name(name);extra.write_bytes(b'closed sibling negative')
            try:
                with self.subTest(sibling=name),self.assertRaises(ValueError):
                    Closure(h.base,h.namespace,h.base/('sibling-'+name),time.monotonic()+1).capture(engine,root)
            finally:
                extra.unlink()
        h2=self.helper()
        path=decisions.ledger_path(h2.namespace,'address-contract')
        record=decisions.Record(path,logical_run='address-contract',pr=h2.plan['pr'])
        try:
            record.db.execute('PRAGMA journal_mode=WAL')
            record.db.execute('BEGIN')
            record.db.execute('SELECT * FROM results').fetchall()  # Pin the genuine pre-acceptance reader.
            h2.complete()  # All accepted result bytes are genuinely committed into WAL.
            self.assertGreater(path.with_name(path.name+'-wal').stat().st_size,32)
            with sqlite3.connect(path) as writer:
                writer.execute('BEGIN IMMEDIATE')
                writer.execute('INSERT INTO meta VALUES("uncommitted","not-visible")')
                collector=Closure(h2.base,h2.namespace,h2.base/'wal',time.monotonic()+1)
                saved=collector.reconciliation(path,{h2.ledger.name})
                with sqlite3.connect(saved) as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM results').fetchone()[0],1)
                    self.assertIsNone(db.execute('SELECT value FROM meta WHERE key="uncommitted"').fetchone())
                writer.rollback()
        finally:
            record.close()

    def test_address_witness_failure_is_retained_without_replacing_primary_error(self):
        from tests.public_entry_address_component import AddressCodexTerminal
        h=self.helper();h.complete();component=AddressCodexTerminal.__new__(AddressCodexTerminal)
        component.base=h.base;component.workspace=h.workspace;component.evidence=h.base/'witness';component.evidence.mkdir(mode=0o700)
        component.receipt={}
        captured=component.capture_provider_witness('pure-proof');self.assertTrue(captured['complete'])
        raw=Path(captured['path']).read_bytes();self.assertEqual(len(raw.splitlines()),3)
        from tests.installed_feedback_component import FeedbackBoundary
        from tests.public_entry_read_component import ReadCodexTerminal
        component.case=self
        with patch.object(FeedbackBoundary,'dispatch_public',side_effect=RuntimeError('primary original failure')), \
                patch.object(component,'capture_provider_witness',return_value={'status':'missing'}) as witness:
            with self.assertRaisesRegex(RuntimeError,'primary original failure'):
                ReadCodexTerminal.dispatch_public(component,'failure')
            witness.assert_called_once_with('dispatch-failure')
        self.assertEqual(Path(captured['path']).read_bytes(),raw)


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES')=='1',
                     'explicit reviewed public-boundary authorization required')
class InstalledPublicAddressRuntime(unittest.TestCase):
    def test_codex_original_three_task_terminal_and_lookup_reentry(self):
        from tests.public_entry_address_component import AddressCodexTerminal
        component=AddressCodexTerminal(self);component.prepare();component.execute()

    def test_claude_original_address_ingress_and_lookup_reentry(self):
        from tests.public_entry_address_component import AddressClaudeIngress
        component=AddressClaudeIngress(self);component.prepare();component.execute()
