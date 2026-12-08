"""Tests that require the real agent-workflow engine."""
from test_installed_selected_profile_cold_engine import *
import base64
import copy
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
import unittest
from cf_workflows import admission, dk_pr_fix, package, runtime_package
from tests.selected_cold_fixture import cold_fixture, digest, snapshot
from scripts.check_package_build import TOOLCHAIN_COMMIT as ENGINE_COMMIT
from tests.test_plan_admission_engine_runtime import SOURCE_FINGERPRINT
import test_installed_selected_profile_cold_engine as _offline


def retained_files(root):
    """Retain complete noncredential cold source bytes before successful fixture disposal."""
    result = {}
    for name, (mode, expected) in snapshot(root).items():
        if expected is None:
            result[name] = {'mode': mode, 'kind': 'directory'}
        else:
            data = (root / name).read_bytes()
            if digest(data) != expected:
                raise ValueError('cold source changed during capture')
            result[name] = {'mode': mode, 'kind': 'file', 'sha256': expected,
                            'base64': base64.b64encode(data).decode()}
    return result


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE'), 'requires a ROOT-approved exact cold artifact proposal')
class ClaudeProfileCold(unittest.TestCase):
    def _case(self, host, child):
        destination = Path(os.environ['CF_PROFILE_COLD_RECEIPT'])
        with cold_fixture(self, prefix='profile-cold-' + host + '-', receipt={'host': host,
                'child': child, 'commands': [], 'qualification': 'PRE-P1-cold-only',
                'native_consumption': None, 'runtime_qualification': False}, directory=destination.parent) as owned:
            base, receipt, command = owned['base'], owned['receipt'], owned['command']
            binding_path = Path(os.environ['CF_PROFILE_COLD_BINDING'])
            self.assertTrue(binding_path.is_absolute())
            binding = json.loads(binding_path.read_bytes())
            self.assertEqual(set(binding), {'engine_commit','source_fingerprint','engine_sha256','consumer_tree',
                'test_source_sha256','utility_source_sha256','claude_assets'})
            self.assertEqual(binding['engine_commit'], ENGINE_COMMIT)
            self.assertEqual(binding['source_fingerprint'], SOURCE_FINGERPRINT)
            for key in ('source_fingerprint','engine_sha256','test_source_sha256','utility_source_sha256'):
                self.assertRegex(binding[key], r'^[0-9a-f]{64}$')
            self.assertEqual(binding['test_source_sha256'], digest(Path(__file__).read_bytes()))
            self.assertEqual(binding['utility_source_sha256'], digest((Path(__file__).parents[1]/'selected_cold_fixture.py').read_bytes()))
            cli = Path(os.environ['CF_PLAN_ENGINE']).resolve(strict=True)
            self.assertEqual(digest(cli.read_bytes()), binding['engine_sha256'])
            self.assertTrue(destination.is_absolute() and not destination.exists())
            self.assertFalse(destination.resolve().is_relative_to(Path(__file__).resolve().parents[2]))
            owned['destination'] = destination
            self.assertEqual(set(binding['claude_assets']), set(BRIDGE_ASSETS)|{'sdk-package.json'})
            source_assets = {}
            for name, asset in binding['claude_assets'].items():
                self.assertEqual(set(asset), {'path','sha256'})
                path = Path(asset['path'])
                self.assertTrue(path.is_absolute() and path.resolve(strict=True)==path)
                self.assertTrue(stat.S_ISREG(path.lstat().st_mode) and path.stat().st_nlink==1)
                data = path.read_bytes()
                self.assertLessEqual(len(data), 1<<20)
                self.assertEqual(digest(data), asset['sha256'])
                if name in BRIDGE_ASSETS:self.assertEqual(asset['sha256'], BRIDGE_ASSETS[name])
                source_assets[name] = data
            self.assertEqual(json.loads(source_assets['sdk-package.json'])['version'], '0.3.332')
            tools = base/'forbidden processes';tools.mkdir();marker=base/'unexpected effect'
            for name in ('probe','codex','claude','node','gh','podman','docker','curl','wget'):
                path=tools/name;path.write_text('#!/bin/sh\nprintf invoked >> '+repr(str(marker))+'\nexit 91\n');path.chmod(0o700)
            owned['environment'] = {'PATH':str(tools),'HOME':str(base/'absent home'),
                'XDG_CONFIG_HOME':str(base/'absent config'),'XDG_STATE_HOME':str(base/'owned state'),
                'TMPDIR':str(base),'LANG':'C.UTF-8','PYTHONDONTWRITEBYTECODE':'1',
                'AGENT_WORKFLOW_DISPATCH_PYTHON':sys.executable}
            source_root=Path(__file__).resolve().parents[2]
            git_environment={key:value for key,value in os.environ.items() if not key.startswith('GIT_')}
            git_environment.update(GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1')
            for argv, expected in ((['git','rev-parse','HEAD^{tree}'],binding['consumer_tree']),
                                   (['git','status','--porcelain=v1'],'')):
                observed=subprocess.run(argv,cwd=source_root,env=git_environment,capture_output=True,check=True,text=True,
                    timeout=min(2,owned['work_end']-time.monotonic())).stdout.strip()
                self.assertEqual(observed,expected)
            metadata=json.loads(command([str(cli),'version'],base,2))
            self.assertEqual((metadata['commit'],metadata['source_fingerprint'],metadata['dirty']),
                (ENGINE_COMMIT,binding['source_fingerprint'],'false'))
            source=runtime_package.stage(base/'source');(source/'host/main.py').write_text(HOST);dk_pr_fix.write_closure(source)
            staged=snapshot(source);output=base/'generated'
            command([str(cli),'plugin','build','--target',host,'--output',str(output),str(source)],base,12)
            self.assertEqual(snapshot(source),staged)
            install=base/'relocated installed';shutil.copytree(output/'cf-workflows/plugins/cf-workflows',install)
            descriptor=package.parse_descriptor((source/'plugin.yaml').read_bytes())
            public=next(item for item in descriptor['skills'] if item['name']=='dk-pr-fix')
            manifest=package.dispatcher_manifest(source,public,build_modes=True)
            self.assertEqual(json.loads((install/'dispatchers/dk-pr-fix.json').read_bytes()),manifest)
            repository=base/'repository';skill_root=repository/'supplied/lint';(skill_root/'refs').mkdir(parents=True)
            (skill_root/'SKILL.md').write_text('---\nname: lint\ndescription: Review captured fixture material.\n---\nUse [rules](refs/rules.md).\n')
            (skill_root/'refs/rules.md').write_text('Only review; never change or publish.\n')
            files={str(path.relative_to(skill_root)):digest(path.read_bytes()) for path in sorted(skill_root.rglob('*')) if path.is_file()}
            bridge=repository/'bridge';bridge.mkdir()
            for name,data in source_assets.items():
                target=bridge/name if name!='sdk-package.json' else bridge/'node_modules/@anthropic-ai/claude-agent-sdk/package.json'
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
            config=('agent-runtime: task\nagents:\n  task:\n    provider: claude-sdk\n    model: claude-sonnet-4-6\n'
                '    bridge: bridge/bridge.mjs\n    tools: [Read]\n    limits: {max-turns: 8}\n'
                '    execution: {mode: local}\n    authentication: {mode: native, credential-env: CF_COLD_PROFILE_TOKEN}\n'
                '  configuration-validator:\n    provider: claude-sdk\n    model: validator-model\n'
                '    bridge: bridge/bridge.mjs\n    tools: []\n    limits: {max-turns: 8}\n'
                '    authentication: {mode: native, credential-env: CF_COLD_PROFILE_TOKEN}\n')
            (repository/'agents.yml').write_text(config)
            selected={'id':'lint-skill','name':'lint','root':'repository','path':'supplied/lint',
                'model':'claude-sonnet-4-6','sha256':admission.skill_digest(files),
                'files':[{'path':name,'sha256':value} for name,value in sorted(files.items())],
                'arguments':'Inspect only the retained rules.'}
            if child:selected['children']=[{'name':'review','prompt':'Inspect the retained rules.',
                'description':'Inspect retained rules','resources':['refs/rules.md']}]
            request={'inputs':{'schema_version':1,'kind':'cf-workflows-admission','phase':'inspect',
                'request':{'pr':'https://github.com/fixture/one-leaf/pull/17',
                    'instructions':'Capture the declared Claude profile controls only.','authorizations':{}},
                'configuration':None,'deployment':{'execution':{'mode':'container',
                    'image':'ghcr.io/fixture/helper@sha256:'+'a'*64},'agents':{'task':{
                    'provider':admission.CLAUDE_PROVIDER,'execution':{'mode':'local'}}}},
                'invocation':{'skills':[selected],'options':{'tasks':[{'stage':'reviews',
                    'reviewers':[[{'task':'review','skill':'lint-skill'},'review']]}],'finalizers':[]}}}}
            document=base/'request.json';document.write_text(json.dumps(request))
            before=[snapshot(install),snapshot(repository)]
            actual=json.loads(command([str(cli),'plugin','dispatch','--plugin-root',str(install),'--workspace',str(repository),
                '--request-id','profile-cold-'+host+('-child' if child else '-local'),
                '--request-file',str(document),'dk-pr-fix'],repository,45))
            self.assertEqual(actual['qualification'],'cold-source-controls-only')
            self.assertEqual(actual['target_execution'],'not_requested')
            self.assertFalse(actual['installed_admission_created']);self.assertFalse(actual['semantic_or_target_journal_created'])
            self.assertEqual(len(actual['skill']['children']),1 if child else 0)
            if child:
                declaration=actual['skill']['children'][0]
                self.assertEqual({key:declaration[key] for key in ('tools','model','max_turns','max_calls','background')},
                    {'tools':['Read'],'model':'inherit','max_turns':2,'max_calls':1,'background':False})
            self.assertEqual(actual['components'][0]['response'],actual['components'][1]['response'])
            self.assertEqual(actual['components'][1]['request']['expected_identity'],actual['components'][0]['response']['identity'])
            self.assertEqual([item['binding']['definition'] for item in actual['plain']],['reviewer','verifier'])
            self.assertTrue(all(item['report']['scoped']['skill_status']=='none' for item in actual['plain']))
            expected_negatives={'foreign_skill_directory','wrong_component_source',
                'changed_configuration_expected_identity','undeclared_native_tool','broker_grant','authored_effort'}
            if child:expected_negatives.update({'child_parent_missing_Read','duplicate_children','foreign_resource',
                'extra_child_control','unsupported_child_model'})
            self.assertEqual({item['name'] for item in actual['negatives']},expected_negatives)
            self.assertEqual({call['operation'] for call in actual['calls']},
                {'read_asset','package_identity','inspect_component_controls_v1'})
            self.assertEqual(before,[snapshot(install),snapshot(repository)])
            self.assertFalse(marker.exists());self.assertFalse((repository/'.agent-workflow').exists())
            self.assertFalse((base/'absent home').exists());self.assertFalse((base/'absent config').exists())
            self.assertFalse((base/'owned state').exists())
            derivative=Path(actual['target']['root'])
            self.assertEqual(derivative,install.parent/'profile cold derivative')
            retained={'installed':retained_files(install),'derived':retained_files(derivative),
                'workspace':retained_files(repository)}
            total=sum(len(base64.b64decode(row['base64'])) for files in retained.values() for row in files.values() if row['kind']=='file')
            self.assertLessEqual(total,8<<20)
            journal=base/'profile-cold-operations.jsonl';raw_journal=journal.read_bytes()
            self.assertTrue(stat.S_ISREG(journal.lstat().st_mode) and journal.stat().st_nlink==1)
            self.assertEqual(journal.stat().st_mode & 0o777,0o600)
            receipt.update(binding=binding,engine_metadata=metadata,request=request,actual=actual,
                operation_journal={'relative':journal.name,'sha256':digest(raw_journal),
                    'base64':base64.b64encode(raw_journal).decode()},
                staged_source=staged,generated_manifest=manifest,before=before,retained_source_bytes=retained,
                source_workspace_unchanged=True,forbidden_processes=False,controller_state_created=False,success=True)

    def test_codex_host_local_genuine_transcript(self):
        self._case('codex',False)

    def test_codex_host_one_read_child_genuine_transcript(self):
        self._case('codex',True)

    def test_claude_host_local_genuine_transcript(self):
        self._case('claude',False)

    def test_claude_host_one_read_child_genuine_transcript(self):
        self._case('claude',True)
