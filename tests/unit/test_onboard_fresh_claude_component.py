"""Host-only source controls; builds/controllers/providers remain fenced."""
import ast
from contextlib import contextmanager
import copy
import builtins
import dis
import hashlib
import inspect
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import textwrap
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import acceptance
from tests import onboard_fresh_claude_component as source
from tests import onboard_fresh_component as base
from tests import test_installed_onboard_fresh_claude_engine_runtime as consumer
from tests import test_installed_onboard_fresh_engine_runtime as original
from tests import test_installed_session_engine_runtime as sessions
from tests import test_installed_onboard_engine_runtime as onboard
from tests.test_onboard_fresh_component import scripted_source_manifest, historical_stage


class FreshClaudeOnboardSource(unittest.TestCase):
    def setUp(self):
        # Explicit CURRENT unit-input closure. Keep the historical E2E manifest
        # byte-exact: that old source closure must not silently accept changed
        # unit files or be relabeled as newly runtime-qualified.
        directory=Path(self.enterContext(tempfile.TemporaryDirectory()))
        raw=source.MANIFEST.read_bytes()
        assert hashlib.sha256(raw).hexdigest()=='f52c986ff38ff4023e4afe4e3755fee122de1de951fb5bcd0ceee84b3e04b3a2'
        value=json.loads(raw)
        value['original_manifest_sha256']=base.digest(base.FIXTURE)
        for name in value['sources']:
            value['sources'][name]=base.digest(source.ROOT/name)
        manifest=directory/'SCRIPTED-current-claude-unit-manifest.json'
        manifest.write_text(json.dumps(value))
        self.enterContext(patch.object(source,'MANIFEST',manifest))

    @contextmanager
    def local_inputs(self):
        value=copy.deepcopy(source.manifest());old=scripted_source_manifest()
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);cli=root/'agent-workflow';cli.write_text('SCRIPTED SOURCE ONLY');cli.chmod(0o555)
            receipt=root/'agent-workflow.json';receipt.write_text('SCRIPTED SOURCE ONLY')
            tuple_=root/'tuple.json';tuple_.write_text(json.dumps({'version_output':old['engine'],
                'cli':str(cli),'sha256':{str(cli):base.digest(cli)}}))
            coordinator=root/'coordinator.json';coordinator.write_text('SCRIPTED SOURCE ONLY')
            node=root/'node';node.write_text('SCRIPTED SOURCE ONLY')
            old.update(cli=str(cli),cli_sha256=base.digest(cli),cli_receipt_sha256=base.digest(receipt),
                tuple=str(tuple_),tuple_sha256=base.digest(tuple_),coordinator_receipt=str(coordinator),
                coordinator_receipt_sha256=base.digest(coordinator),node={'path':str(node),'sha256':base.digest(node)})
            original_manifest=root/'original.json';original_manifest.write_text(json.dumps(old))
            (root/'default-configuration.json').write_bytes((base.FIXTURE.parent/'default-configuration.json').read_bytes())
            value['original_manifest_sha256']=base.digest(original_manifest)
            manifest=root/'claude.json';manifest.write_text(json.dumps(value))
            with patch.object(base,'FIXTURE',original_manifest),patch.object(source,'MANIFEST',manifest):yield old

    def environment(self,artifacts=None):
        v=base.source_manifest()
        return {**os.environ,'CF_ONBOARD_FRESH_CLAUDE_COMPONENT':'1','CF_ONBOARD_FRESH_COMPONENT':'1',
            'CF_PLAN_ENGINE':v['cli'],**({'CF_ONBOARD_FRESH_ARTIFACTS':str(artifacts)}if artifacts is not None else{})}

    def test_original_full_exercise_and_installed_method_change_only_fixed_host_literals(self):
        for name in ('exercise_fresh','installed','dispatch'):
            method=getattr(consumer.InstalledFreshClaudeOnboardEngine,name)
            for instruction in dis.get_instructions(method):
                if instruction.opname=='LOAD_GLOBAL':
                    self.assertTrue(instruction.argval in method.__globals__ or hasattr(builtins,instruction.argval),
                        (name,instruction.argval))
        for name in ('exercise_fresh','installed'):
            before=ast.parse(textwrap.dedent(inspect.getsource(getattr(original.InstalledFreshCodexOnboardEngine,name))))
            after=ast.parse(textwrap.dedent(inspect.getsource(getattr(consumer.InstalledFreshClaudeOnboardEngine,name))))
            for node in ast.walk(after):
                if isinstance(node,ast.Constant)and isinstance(node.value,str):
                    node.value=node.value.replace('claude','codex')
            self.assertEqual(ast.dump(before,include_attributes=False),ast.dump(after,include_attributes=False),name)
        for name in ('request','settle','observed','evidence','workspace','stop_controller','retain'):
            self.assertIs(getattr(consumer.InstalledFreshClaudeOnboardEngine,name),getattr(original.InstalledFreshCodexOnboardEngine,name))
        before=ast.parse(textwrap.dedent(inspect.getsource(sessions.InstalledSessionEngine.dispatch)))
        after=ast.parse(textwrap.dedent(inspect.getsource(consumer.InstalledFreshClaudeOnboardEngine.dispatch)))
        class RemoveObserver(ast.NodeTransformer):
            def visit_Expr(self,node):
                if isinstance(node.value,ast.Call)and ast.unparse(node.value.func)=='fixed.retain_dispatch':return None
                return node
        self.assertEqual(ast.dump(before,include_attributes=False),ast.dump(RemoveObserver().visit(after),include_attributes=False))

    def test_new_optin_original_closed_inputs_and_foreign_bytes_refuse_without_commands(self):
        with self.local_inputs():
            env=self.environment()
            with patch('subprocess.Popen',side_effect=AssertionError('no command')):
                source.qualify(env)
                real=base.digest;tuple_path=base.source_manifest()['tuple']
                with patch.object(base,'digest',side_effect=lambda p:'0'*64 if str(p)==tuple_path else real(p)):
                    with self.assertRaises(AssertionError):source.qualify(env)

    def test_raw_dispatch_observer_preserves_actual_failure_before_assertions(self):
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder);package=root/'installed';package.mkdir();package.chmod(0o555)
            workspace=root/'workspace';workspace.mkdir();case=consumer.InstalledFreshClaudeOnboardEngine()
            case.base=root;case.cli='/not-invoked';case.environment={'INSTALLED_FIXTURE_TOKEN':'synthetic'};case.forbidden=root/'forbidden'
            response=subprocess.CompletedProcess(['actual','unchanged','argv'],1,'raw stdout\n','raw stderr\n')
            with patch.object(subprocess,'run',return_value=response)as command,self.assertRaises(AssertionError):
                case.dispatch(package,workspace,'original-claude')
            self.assertEqual(command.call_count,1)
            [path]=list((root/'original public responses').iterdir());self.assertEqual(json.loads(path.read_bytes()),
                {'argv':response.args,'returncode':1,'stdout':response.stdout,'stderr':response.stderr})

    def test_full_original_setup_claude_workspace_and_staging_fence_first_build(self):
        with self.local_inputs():
            manifest=base.source_manifest();actual_run=subprocess.run;before_timer=signal.getitimer(signal.ITIMER_REAL)
            with tempfile.TemporaryDirectory()as folder:
                artifacts=Path(folder)/'artifacts';artifacts.mkdir();case=consumer.InstalledFreshClaudeOnboardEngine(
                    'test_claude_fresh_incomplete_report_no_settings_and_original_suite_restore')
                seen=[]
                class BeforeBuild(Exception):pass
                def no_effect(argv,**kwargs):
                    seen.append(argv)
                    if argv==[manifest['cli'],'version']:return subprocess.CompletedProcess(argv,0,json.dumps(manifest['engine']),'')
                    if argv[:3]==[manifest['cli'],'plugin','build']:
                        self.assertEqual(argv[3:5],['--target','claude'])
                        staged=Path(argv[-1]);self.assertIn('engine-version: 0.2.20',(staged/'plugin.yaml').read_text())
                        raise BeforeBuild()
                    raise AssertionError(('unexpected command',argv))
                try:
                    stage=consumer.runtime_package.stage
                    with patch.object(consumer,'runtime_package',SimpleNamespace(stage=lambda path:historical_stage(stage,path))),\
                        patch.dict(os.environ,self.environment(artifacts),clear=True),patch.object(subprocess,'run',side_effect=no_effect),\
                        patch('subprocess.Popen',side_effect=AssertionError('no controller/provider')):
                        case.setUp();workspace=case.workspace('claude');case.incomplete=True
                        self.assertEqual(workspace.name,'target repository claude')
                        self.assertEqual((workspace/'bridge/bridge.mjs').read_text(),onboard.ONBOARD_BRIDGE)
                        self.assertEqual(case.request()['inputs']['input']['request']['instructions'],'ONBOARD_INCOMPLETE')
                        self.assertIsNone(case.request()['inputs']['input']['configuration'])
                        self.assertFalse(acceptance.locations(case.environment)['configuration'].exists())
                        self.assertFalse(acceptance.locations(case.environment)['ledger'].exists())
                        self.assertFalse((workspace/'.agent-workflow').exists());self.assertFalse(case.forbidden.exists())
                        with self.assertRaises(BeforeBuild):case.installed('claude')
                        self.assertEqual(len(seen),2)
                finally:case.doCleanups()
                self.assertEqual(signal.getitimer(signal.ITIMER_REAL),before_timer)
                [retained]=artifacts.iterdir();self.assertFalse(list(retained.rglob('state.db')))
                self.assertFalse(list(retained.rglob('onboard-provider.jsonl')))
            self.assertIs(subprocess.run,actual_run)
