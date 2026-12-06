"""Source-only guard and closed original preparation; no engine is started."""
import copy
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import acceptance,configuration,runtime_package
from tests import onboard_fresh_component as source
from tests import test_installed_onboard_engine as original
from tests import test_installed_onboard_fresh_engine as prepared
from tests.test_installed_dispatch_engine import snapshot


class FreshOnboardSourceControls(unittest.TestCase):
    @contextmanager
    def local_inputs(self):
        # SCRIPTED source-control artifacts only. The genuine E2E qualifier and
        # its historical manifests stay strict and are never repinned here.
        value = copy.deepcopy(source.source_manifest())
        node = shutil.which('node')
        self.assertIsNotNone(node, 'the finite protocol oracle requires CI Node')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cli = root/'agent-workflow'; cli.write_text('SCRIPTED SOURCE ONLY'); cli.chmod(0o555)
            receipt = root/'agent-workflow.json'; receipt.write_text('SCRIPTED SOURCE ONLY')
            tuple_ = root/'tuple.json'; tuple_.write_text(json.dumps({'version_output':value['engine'],
                'cli':str(cli),'sha256':{str(cli):source.digest(cli)}}))
            coordinator = root/'coordinator.json'; coordinator.write_text('SCRIPTED SOURCE ONLY')
            value.update(cli=str(cli),cli_sha256=source.digest(cli),cli_receipt_sha256=source.digest(receipt),
                tuple=str(tuple_),tuple_sha256=source.digest(tuple_),coordinator_receipt=str(coordinator),
                coordinator_receipt_sha256=source.digest(coordinator),
                node={'path':str(Path(node).resolve()),'sha256':source.digest(node)})
            manifest=root/'manifest.json';manifest.write_text(json.dumps(value))
            (root/'default-configuration.json').write_bytes((source.FIXTURE.parent/'default-configuration.json').read_bytes())
            with patch.object(source,'FIXTURE',manifest):yield value

    def setUp(self):
        self.enterContext(self.local_inputs())

    def test_fixed_inputs_reject_optin_path_or_changed_tuple_before_any_command(self):
        manifest=source.source_manifest()
        env={'CF_ONBOARD_FRESH_COMPONENT':'1','CF_PLAN_ENGINE':manifest['cli']}
        with patch('subprocess.Popen',side_effect=AssertionError('no build/native allowed')):
            self.assertEqual(source.qualify(env)['engine'],manifest['engine'])
            for changed in ({'CF_ONBOARD_FRESH_COMPONENT':'0'},{'CF_PLAN_ENGINE':'/usr/bin/false'}):
                with self.assertRaises(AssertionError):source.qualify({**env,**changed})
            real=source.digest
            with patch.object(source,'digest',side_effect=lambda p:'0'*64 if str(p)==manifest['tuple']else real(p)):
                with self.assertRaisesRegex(AssertionError,'closed component input changed'):source.qualify(env)
            # Actual changed closed bytes, not a simulated digest result.
            path=Path(manifest['tuple']);path.write_bytes(path.read_bytes()+b' ')
            with self.assertRaisesRegex(AssertionError,'closed component input changed'):source.qualify(env)

    def test_exact_effective_defaults_native_input_and_public_paths_with_no_saved_settings(self):
        # The literal oracle is checked independently against the original
        # effective-configuration procedure, not inferred from its report output.
        expected=json.loads((source.FIXTURE.parent/'default-configuration.json').read_bytes())
        where={'repository':'github.com/fixture/repository','pr':None,'upstream':None}
        actual=configuration.view(None,where)
        self.assertEqual(actual,expected)
        self.assertEqual(len(actual['paths']),25)
        self.assertTrue(all(value['path']is None and value['source']in ('default','accumulated')
            for value in actual['values'].values()))
        paths=[{'path':p,'status':'active'}for p in actual['paths']]
        observed=[{'task':{'context':{'configuration':actual}},'output':{'configuration':paths}}]
        report={'configuration':copy.deepcopy(paths)}
        self.assertEqual(source.check_effective_defaults(observed,report),paths)
        for injury in ('missing-input-path','extra-input-path','foreign-value','saved-provenance',
                'missing-output-path','wrong-public-status','empty-public-report','extra-record'):
            with self.subTest(injury=injury):
                records=copy.deepcopy(observed);changed=copy.deepcopy(report)
                current=records[0]['task']['context']['configuration']
                if injury=='missing-input-path':current['paths'].pop()
                elif injury=='extra-input-path':current['paths'].append('permissions.foreign')
                elif injury=='foreign-value':current['values']['permissions.push']['value']=True
                elif injury=='saved-provenance':current['values']['options.turns']['source']='saved'
                elif injury=='missing-output-path':records[0]['output']['configuration'].pop()
                elif injury=='wrong-public-status':changed['configuration'][0]['status']='inactive'
                elif injury=='empty-public-report':changed['configuration']=[]
                else:records.append(copy.deepcopy(records[0]))
                with self.assertRaises(AssertionError):source.check_effective_defaults(records,changed)

    def test_staging_changes_only_owned_engine_descriptor_and_source_record(self):
        with tempfile.TemporaryDirectory()as temp:
            staged=runtime_package.stage(Path(temp)/'staged');before=snapshot(staged)
            with patch('subprocess.Popen',side_effect=AssertionError('no build allowed')):
                self.assertEqual(source.pin_staged(staged),staged)
            after=snapshot(staged)
            changed={p for p in before if before[p]!=after[p]}
            self.assertEqual(changed,{'plugin.yaml','closure.json',str(Path(runtime_package.MODULES)/'source-installation.json')})
            self.assertIn('engine-version: 0.2.20',(staged/'plugin.yaml').read_text())
            source_record=json.loads((staged/runtime_package.MODULES/'source-installation.json').read_bytes())
            self.assertEqual(source_record['descriptor'],(staged/'plugin.yaml').read_text())

    def test_real_fresh_report_stays_incomplete_and_never_upgrades_uninspected_source(self):
        # Use actual procedure's report merger with a fixed helper inventory;
        # changes to business output cannot grant source inspection authority.
        inventory={'sources':[{'path':'AGENTS.md','resolved':'AGENTS.md','status':'inspected','reason':None,'lines':1,'selection':'selected','scope':'.'},
            {'path':'sub/AGENTS.md','resolved':'sub/AGENTS.md','status':'inspected','reason':None,'lines':1,'selection':'unselected','scope':'sub'}], 'gaps':[]}
        output={'sources':[{'path':'AGENTS.md','status':'inspected'},{'path':'sub/AGENTS.md','status':'uninspected'}],
            'rules':[{'text':'Preserve original intent.','source':'AGENTS.md','line':1,'scope':'.','authority':'selected repository rule'}],
            'facts':[],'configuration':[],'conflicts':[],'gaps':[],'outcome':'Original sources inspected with one explicit gap.'}
        current={'valid':True,'paths':[],'preferences':[]}
        result=configuration.check_report(output,inventory,current)
        self.assertEqual(result['status'],'incomplete');self.assertTrue(any(g['subject']=='sub/AGENTS.md'for g in result['gaps']))
        for injury in ('foreign-config','uninspected-rule','governing-evidence','missing-source'):
            with self.subTest(injury=injury):
                changed=copy.deepcopy(output)
                if injury=='foreign-config':changed['configuration']=[{'path':'foreign','status':'active'}]
                elif injury=='uninspected-rule':changed['rules'][0].update(source='sub/AGENTS.md')
                elif injury=='governing-evidence':changed['sources'][1]['status']='inspected';changed['rules'][0].update(source='sub/AGENTS.md')
                else:changed['sources'].pop()
                with self.assertRaises(ValueError):configuration.check_report(changed,inventory,current)

    def test_unchanged_scripted_provider_returns_exact_incomplete_source_report(self):
        manifest=source.source_manifest();sources=[
            {'path':'AGENTS.md','resolved':'AGENTS.md','status':'inspected','reason':None,'lines':1,'selection':'selected','scope':'.'},
            {'path':'sub/AGENTS.md','resolved':'sub/AGENTS.md','status':'inspected','reason':None,'lines':1,'selection':'unselected','scope':'sub'}]
        files={'repository:AGENTS.md':original.ROOT_TEXT,'repository:sub/AGENTS.md':original.SUB_TEXT}
        task={'schema_version':1,'kind':'configuration_entry','mode':'onboard','skill':'cf-workflows:dk-repo-onboard',
            'agent':'native','provider':'claude-sdk','claim':'cfg-onboard-'+'a'*32,'instructions':'ONBOARD_INCOMPLETE',
            'skills':[],'writes':False,'publication':False,'readable':{k:hashlib.sha256(v.encode()).hexdigest()for k,v in files.items()},
            'context':{'configuration':{'valid':True,'paths':[]},'inventory':{'sources':sources}}}
        for injury in ('valid','foreign-entry','foreign-policy','foreign-source'):
            with self.subTest(injury=injury),tempfile.TemporaryDirectory()as temp:
                folder=Path(temp);bridge=folder/'bridge.mjs';bridge.write_text(original.ONBOARD_BRIDGE)
                changed=copy.deepcopy(task);texts=copy.deepcopy(files)
                request={'type':'turn_start','tools':[],'model':'configured-model','session_id':'original-oracle',
                    'schema':{'required':original.REQUIRED},'task_policy':{'mode':'read-only','native_tools':[],
                    'profile':'claude-sdk@0.3.332/native-task-read-only-v1'}}
                if injury=='foreign-entry':changed['skill']='cf-workflows:dk-preferences'
                elif injury=='foreign-policy':request['task_policy']['mode']='workspace-write'
                elif injury=='foreign-source':texts['repository:AGENTS.md']='foreign'
                request['prompt']='Original oracle\n\nTask input (JSON):\n'+json.dumps({'assignment':changed,'files':texts})
                result=subprocess.run([manifest['node']['path'],str(bridge)],input=json.dumps(request)+'\n',cwd=folder,
                    env={'PATH':'/usr/bin:/bin','HOME':temp,'LANG':'C.UTF-8'},capture_output=True,text=True,timeout=5)
                if injury=='valid':
                    self.assertEqual(result.returncode,0,result.stderr)
                    frames=[json.loads(line)for line in result.stdout.splitlines()]
                    output=frames[-1]['outputs']['structured']
                    self.assertEqual(configuration.check_report(output,{'sources':sources,'gaps':[]},
                        {'valid':True,'paths':[],'preferences':[]})['status'],'incomplete')
                    self.assertTrue((folder/'onboard-provider.jsonl').is_file())
                else:
                    self.assertIn(result.returncode,(71,72))
                    self.assertFalse((folder/'onboard-provider.jsonl').exists())
                    self.assertFalse(any(json.loads(line)['type']=='result'for line in result.stdout.splitlines()))

    def test_full_original_setup_and_installed_preparation_fence_before_any_build_or_controller(self):
        manifest=source.source_manifest()
        with tempfile.TemporaryDirectory()as temp:
            artifacts=Path(temp)/'artifacts';artifacts.mkdir()
            env={**os.environ,'CF_ONBOARD_FRESH_COMPONENT':'1','CF_ONBOARD_FRESH_ARTIFACTS':str(artifacts),'CF_PLAN_ENGINE':manifest['cli']}
            actual_run=subprocess.run;before_timer=signal.getitimer(signal.ITIMER_REAL)
            case=prepared.InstalledFreshCodexOnboardEngine('test_codex_fresh_incomplete_report_no_settings_and_original_suite_restore')
            seen=[]
            class BeforeBuild(Exception):pass
            def no_effect(argv,**kwargs):
                seen.append(list(argv))
                if argv==[manifest['cli'],'version']:
                    return subprocess.CompletedProcess(argv,0,json.dumps(manifest['engine']),'')
                if len(argv)>2 and argv[:3]==[manifest['cli'],'plugin','build']:
                    staged=Path(argv[-1]);self.assertIn('engine-version: 0.2.20',(staged/'plugin.yaml').read_text())
                    raise BeforeBuild()
                raise AssertionError('unexpected preparation command: '+repr(argv))
            try:
                with patch.dict(os.environ,env,clear=True),patch.object(subprocess,'run',side_effect=no_effect), \
                        patch('subprocess.Popen',side_effect=AssertionError('no engine/controller/provider allowed')):
                    case.setUp()
                    workspace=case.workspace('codex')
                    self.assertEqual((workspace/'bridge/bridge.mjs').read_text(),original.ONBOARD_BRIDGE)
                    self.assertFalse(acceptance.locations(case.environment)['configuration'].exists())
                    self.assertFalse(acceptance.locations(case.environment)['ledger'].exists())
                    self.assertFalse((workspace/'.agent-workflow').exists())
                    self.assertFalse(case.forbidden.exists())
                    self.assertEqual(case.request()['inputs']['mode'],'onboard')
                    self.assertEqual(case.request()['inputs']['input']['configuration'],None)
                    with self.assertRaises(BeforeBuild):case.installed('codex')
                    self.assertEqual(len(seen),2)
            finally:
                case.doCleanups()
            self.assertIs(subprocess.run,actual_run)
            self.assertEqual(signal.getitimer(signal.ITIMER_REAL),before_timer)
            [retained]=artifacts.iterdir()
            self.assertFalse(list(retained.rglob('state.db')))
            self.assertFalse(list(retained.rglob('onboard-provider.jsonl')))

    def test_all_original_controls_run_with_historical_artifact_paths_forbidden(self):
        historical='/extra/dkropachev/tmp/cf-engine-performance-a039-build-proposal-20261206'
        def guarded(original):
            def call(path,*args,**kwargs):
                self.assertFalse(str(path)==historical or str(path).startswith(historical+'/'),
                    'unit control tried a historical engine artifact: '+str(path))
                return original(path,*args,**kwargs)
            return call
        names=[name for name in unittest.defaultTestLoader.getTestCaseNames(type(self))
            if name!='test_all_original_controls_run_with_historical_artifact_paths_forbidden']
        self.assertEqual(len(names),6)
        from tests.test_onboard_fresh_claude_component import FreshClaudeOnboardSource
        claude=unittest.defaultTestLoader.loadTestsFromTestCase(FreshClaudeOnboardSource)
        suite=unittest.TestSuite([*(type(self)(name) for name in names),claude]);result=unittest.TestResult()
        with ExitStack() as stack:
            for name in ('open','stat','lstat','resolve'):
                stack.enter_context(patch.object(Path,name,guarded(getattr(Path,name))))
            suite.run(result)
        self.assertEqual(result.testsRun,10)
        self.assertEqual(result.errors,[]);self.assertEqual(result.failures,[])
        self.assertEqual(result.skipped,[])
