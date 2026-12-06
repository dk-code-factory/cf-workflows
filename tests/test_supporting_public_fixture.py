"""Pure/local controls for prepared supporting genuine fixtures; no engine starts."""
import copy
import hashlib
import importlib.util
import json
import sqlite3
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import dk_pr_fix  # noqa: F401 (installed helper source imports)
from cf_workflows import dk_pr_fix as installed, runtime_package
from tests import test_supporting_entry_runtime as fixture


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


class SourceControls(unittest.TestCase):
    def test_frozen_sources_bind_closed_producer_and_no_runtime_claim(self):
        manifest=json.loads((fixture.FIXTURES/'manifest.json').read_text())
        self.assertFalse(manifest['runtime_qualified'])
        self.assertEqual(manifest['engine']['commit'],fixture.COMMIT)
        self.assertEqual(manifest['controller']['binary_sha256'],'fc55e53522cbaaa6ee18bb2fdac976983ba5e30494a12434181fab21e260cadf')
        for path,digest in manifest['sources'].items():
            self.assertEqual(hashlib.sha256((Path(__file__).resolve().parents[1]/path).read_bytes()).hexdigest(),digest,path)

    def test_authored_deadline_projection_preserves_originals_and_updates_source_derivative(self):
        class BeforeBuild(Exception):pass
        case=fixture.SupportingEngine()
        with tempfile.TemporaryDirectory() as temporary:
            case.base=Path(temporary);case.cli='/must-not-run'
            def stop(argv,**kwargs):
                self.assertEqual(argv[:3],['/must-not-run','plugin','build']);raise BeforeBuild()
            with patch.object(fixture.subprocess,'run',side_effect=stop),self.assertRaises(BeforeBuild):
                case.installed('codex')
            staged=case.base/'staged codex'
            installed.verify_installation(staged)
            source=json.loads((staged/runtime_package.MODULES/'source-installation.json').read_text())
            self.assertIn('engine-version: 0.2.19',source['descriptor'])
            for name in ('helper.yml','native.yml','publication.yml'):
                original=(case.base/('codex original '+name)).read_bytes()
                projected=(case.base/('codex projected '+name)).read_bytes()
                self.assertEqual(original,(installed.INSTALL/'workflows'/name).read_bytes())
                self.assertEqual(projected.count(b'caller-deadline: original-context-v1'),original.count(b'protocol: action-v1'))
                self.assertEqual(projected.replace(b'      caller-deadline: original-context-v1\n',b''),original)
                self.assertEqual(source['files']['workflows/'+name],hashlib.sha256(projected).hexdigest())

    def test_carrier_binds_original_declared_context_and_redacts_capability(self):
        carrier=load('supporting_fixture_carrier',fixture.FIXTURES/'carrier.py')
        request={'phase':'execute','context':{name:index for index,name in enumerate(carrier.CONTEXT)},
            'runtime_owner':{'run_id':'original-root','generation':1},
            'task_state':{'socket':'/engine-task-state/rpc.sock','token':'must-stay-private'}}
        request['caller_deadline']={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':123,
            'scope':{'phase':'execute','context':copy.deepcopy(request['context']),'runtime_owner':copy.deepcopy(request['runtime_owner'])}}
        request['context'].update(execution_fingerprint='original-fingerprint',credential_refs={'GH_TOKEN':'secret-reference'})
        record=carrier.retained(request,'publication_execute')
        self.assertNotIn('must-stay-private',json.dumps(record))
        self.assertNotIn('secret-reference',json.dumps(record))
        self.assertEqual(record['context']['credential_refs'],{'GH_TOKEN':'present'})
        for mutate in (lambda v:v['caller_deadline']['scope'].update(phase='reconcile'),
            lambda v:v['caller_deadline']['scope']['context'].update(operation_key='foreign'),
            lambda v:v['caller_deadline']['scope']['runtime_owner'].update(generation=2)):
            changed=copy.deepcopy(request);mutate(changed)
            with self.assertRaises(AssertionError):carrier.retained(changed,'publication_execute')
        with self.assertRaises(AssertionError):carrier.retained(request,'arbitrary-command')

    def test_completed_observation_has_new_bounded_caller_and_unchanged_original_deadline(self):
        original={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':17,'boot_id':'original-boot'}
        captured={'caller_deadline':copy.deepcopy(original)}
        end=fixture.completed_observation_end({'status':'succeeded'},captured,original,1_000_000_000)
        self.assertGreater(int(end*1e9),1_000_000_000)
        self.assertLessEqual(int(end*1e9),31_000_000_000)
        self.assertEqual(captured['caller_deadline'],original)
        for status in ('running','waiting','failed','canceled','needs_attention','skipped'):
            with self.subTest(status=status),self.assertRaisesRegex(AssertionError,'durably succeeded'):
                fixture.completed_observation_end({'status':status},captured,original,1_000_000_000)
        changed=copy.deepcopy(captured);changed['caller_deadline']['end_ns']+=1
        with self.assertRaisesRegex(AssertionError,'deadline changed'):
            fixture.completed_observation_end({'status':'succeeded'},changed,original,1_000_000_000)
        with self.assertRaisesRegex(AssertionError,'expired incomplete'):
            fixture.incomplete_observation_end({'status':'waiting'},captured,original,1_000_000_000)
        self.assertLessEqual(int(fixture.incomplete_observation_end({'status':'waiting'},captured,original,1)*1e9),17)

    def test_completed_observation_retains_real_family_logs_claims_and_effect_rows(self):
        from contextlib import closing
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);workspace=root/'target';engine=workspace/'.agent-workflow';engine.mkdir(parents=True)
            state=root/'state';state.mkdir();private=workspace/'.git/cf-fixture';private.mkdir(parents=True)
            helpers=root/'helpers.jsonl';helpers.write_text('original helper\n')
            native=private/'native.jsonl';native.write_text('original native\n')
            world=private/'world.json';world.write_text('original closed effect\n')
            spec=root/'spec.json';spec.write_text(json.dumps({'state':str(state),'log':str(helpers),'world':str(world)}))
            original={'version':1,'clock':'linux-clock-monotonic-v1','end_ns':1,'boot_id':'original-boot'}
            dbpath=engine/'state.db';journal=state/'run.sqlite'
            with closing(sqlite3.connect(dbpath)) as db,db:
                db.execute('CREATE TABLE runs(id,status,record,snapshot,origin_id,generation)')
                for ident in ('original-root','original-child'):
                    db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?)',(ident,'succeeded',json.dumps({'status':'succeeded'}),json.dumps({'caller_deadline':original}),'original-root',1))
            with closing(sqlite3.connect(journal)) as db,db:
                db.execute('CREATE TABLE claims(id,state,agent)');db.execute("INSERT INTO claims VALUES('original','complete','agent-original')")
                db.execute('CREATE TABLE publication_intents(id,state)');db.execute("INSERT INTO publication_intents VALUES('effect-original','applied')")
            case=fixture.SupportingEngine();case.original=Mock(return_value={'original':'reservation'})
            result={'run_id':'original-root','status':'complete'}
            _,_,family=case.durable_original(workspace,'original-root');execution=case.retained_execution(workspace,spec)
            case.dispatch=Mock(return_value=result)
            end=case.completed_observation(Path('/install'),workspace,spec,'request',result,original,family,execution)
            self.assertGreater(end,1);case.dispatch.assert_called_once()
            def mutate_database(path,statement):
                with closing(sqlite3.connect(path)) as db,db:db.execute(statement)
                return result
            for name,mutation in [
                ('family',lambda:mutate_database(dbpath,"UPDATE runs SET generation=2 WHERE id='original-child'")),
                ('helper',lambda:(helpers.write_text('replayed helper'),result)[1]),
                ('native',lambda:(native.write_text('replayed native'),result)[1]),
                ('claim',lambda:mutate_database(journal,"UPDATE claims SET agent='replacement'")),
                ('effect',lambda:mutate_database(journal,"INSERT INTO publication_intents VALUES('duplicate','applied')")),
            ]:
                dbbytes=dbpath.read_bytes();journalbytes=journal.read_bytes()
                helperbytes=helpers.read_bytes();nativebytes=native.read_bytes()
                case.dispatch=Mock(side_effect=lambda *args,**kwargs:mutation())
                with self.subTest(injury=name),self.assertRaises(AssertionError):
                    case.completed_observation(Path('/install'),workspace,spec,'request',result,original,family,execution)
                dbpath.write_bytes(dbbytes);journal.write_bytes(journalbytes);helpers.write_bytes(helperbytes);native.write_bytes(nativebytes)
            mutate_database(dbpath,"UPDATE runs SET status='waiting',record='{\"status\":\"waiting\"}' WHERE id='original-root'")
            _,_,incomplete_family=case.durable_original(workspace,'original-root')
            case.dispatch=Mock(side_effect=AssertionError('must not dispatch expired incomplete work'))
            with self.assertRaisesRegex(AssertionError,'durably succeeded'):
                case.completed_observation(Path('/install'),workspace,spec,'request',result,original,incomplete_family,execution)
            case.dispatch.assert_not_called()

    def report(self,assignment,root):
        baseline=load('supporting_base_reports',fixture.main.FIXTURES/'reports.py')
        with patch.dict(sys.modules,{'base_reports':baseline}):
            return load('supporting_reports',fixture.FIXTURES/'reports.py').report(assignment,root)

    def test_native_wire_uses_original_operation_strings_and_exact_independent_audience(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);(root/'AGENTS.md').write_text('Original source.\n')
            task={'kind':'task','skill':'prepare-publication','checklist':[]}
            assignment={'task':task,'authorization':{'edit_pr':{}},'snapshot':{'head':'a'*40,'target':'b'*40}}
            result=self.report(assignment,root)
            self.assertIsInstance(result['operations'][0],str)
            operation=json.loads(result['operations'][0]);self.assertEqual(operation['kind'],'edit_pr')
            audience=self.report({'task':{'kind':'publication_audience','checklist':[]},
                'payload':{'fingerprint':'c'*64,'intent':operation}},root)
            self.assertEqual(audience['audience']['fingerprint'],'c'*64)
            self.assertEqual(audience['operations'],[])
            self.assertFalse(audience['changes'])

    def test_flakes_native_report_cannot_invent_linkage_or_waiver(self):
        assignment={'repository':'github.com/fixture/repository','options':{'lookback_days':30,'max_runs':100,'max_issues':500},
            'tests':[{'workflow':'unit.yml','job':'Unit','test':name,'status':status,'observations':['91/2/92'],
                'links':[{'issue':'https://github.com/fixture/repository/issues/9'}] if status=='linked' else []}
                for name,status in [('TestFlaky','linked'),('TestBroken','candidate')]],'gaps':['retained gap']}
        result=self.report(assignment,Path('/unused'))
        self.assertEqual({item['test']:item['status'] for item in result['tests']},{'TestFlaky':'linked','TestBroken':'candidate'})
        self.assertIsNone(result['tests'][1]['issue']);self.assertEqual(result['gaps'],['retained gap'])
        self.assertEqual(set(result),{'summary','tests','gaps'})


class ClosedWorld(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.workspace=Path(temporary.name)/'target';private=self.workspace/'.git/cf-fixture';private.mkdir(parents=True)
        self.path=private/'world.json'
        self.world={'evidence':{'metadata':{'title':'Original title'},'viewer':{'id':2,'login':'maintainer'}},'writes':[],
            'run':{'id':41,'run_attempt':1,'status':'action_required','conclusion':'action_required'}}
        self.path.write_text(json.dumps(self.world))
        self.spec={'workspace':str(self.workspace),'world':str(self.path),'profile':'publish','head':'a'*40,
                   'pr':'https://github.com/fixture/repository/pull/7'}
        github=load('supporting_read_github',fixture.main.FIXTURES/'github.py')
        with patch.dict(sys.modules,{'github':github}):self.module=load('supporting_world',fixture.FIXTURES/'world.py')

    def test_exact_edit_and_fork_attempt_apply_once_and_every_foreign_effect_refuses(self):
        provider=self.module.GitHub(self.spec);payload={'title':'Set fixture value to 2 from verified sources'}
        provider.request('PATCH','repos/fixture/repository/pulls/7',payload)
        self.assertEqual(len(provider.world()['writes']),1)
        with self.assertRaises(AssertionError):provider.request('PATCH','repos/fixture/repository/pulls/7',payload)
        for method,path in [('PATCH','repos/foreign/repository/pulls/7'),('POST','repos/fixture/repository/issues')]:
            with self.assertRaises(AssertionError):provider.request(method,path,{})
        self.path.write_text(json.dumps(self.world));self.spec['profile']='ci-approve';provider=self.module.GitHub(self.spec)
        provider.request('POST','repos/fixture/repository/actions/runs/41/approve',{})
        self.assertEqual(provider.world()['run']['status'],'queued')
        with self.assertRaises(AssertionError):provider.request('POST','repos/fixture/repository/actions/runs/42/approve',{})
        with self.assertRaises(AssertionError):provider.request('POST','repos/fixture/repository/actions/runs/41/approve',{})
