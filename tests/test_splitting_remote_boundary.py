"""Closed fake remote controls for the native splitting recovery fixture."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401 (the original installed helper imports)
import git_fixture

ROOT=Path(__file__).resolve().parent
FIXTURE=ROOT/'fixtures/splitting_remote'


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ClosedRemote(unittest.TestCase):
    def setUp(self):
        git_fixture.isolate(self)
        temporary=tempfile.TemporaryDirectory(prefix='closed split remote ')
        self.addCleanup(temporary.cleanup)
        self.base=Path(temporary.name)
        self.workspace=self.base/'target'
        self.workspace.mkdir()
        self.git('init','-q','-b','main')
        self.git('config','user.name','Fixture');self.git('config','user.email','fixture@example.invalid')
        (self.workspace/'value.py').write_text('value=1\n')
        self.git('add','.');self.git('commit','-qm','Original target')
        self.target=self.git('rev-parse','HEAD')
        self.git('checkout','-qb','fix')
        (self.workspace/'notes.md').write_text('notes\n')
        self.git('add','.');self.git('commit','-qm','Independent notes')
        self.head=self.git('rev-parse','HEAD')
        self.remote=self.base/'closed remote.git'
        self.git('clone','-q','--bare',str(self.workspace),str(self.remote))
        self.git('--git-dir',str(self.remote),'update-ref','refs/heads/split/notes',self.head)
        state=self.workspace/'.git/cf-fixture';state.mkdir()
        self.world=state/'world.json'
        self.initial={'pulls':[],'writes':0,'pushes':[],'lost_response':False,'hold_observation':True}
        self.world.write_text(json.dumps(self.initial))
        self.spec={'workspace':str(self.workspace),'world':str(self.world),'remote':str(self.remote),
            'pr':'https://github.com/fixture/repository/pull/7',
            'evidence':{'metadata':{'number':7,'head':{'sha':self.head},
                'base':{'sha':self.target,'ref':'main','repo':{'full_name':'fixture/repository'}}},
                'viewer':{'id':1,'login':'fixture'}}}
        github=load('closed_fixture_github',ROOT/'fixtures/main_workflow/github.py')
        with patch.dict(sys.modules,{'github':github}):
            self.boundary=load('closed_fixture_world',FIXTURE/'world.py')
        self.provider=self.boundary.GitHub(self.spec)

    def git(self,*args):
        result=subprocess.run(git_fixture.command(*args),cwd=self.workspace,
            env=git_fixture.environment(),capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        return result.stdout.strip()

    def test_lost_split_response_keeps_one_actual_fake_identity_and_original_remote_refs(self):
        body={'title':'Independent notes','body':'Moved from source PR.','head':'fixture:split/notes',
              'base':'main','draft':True}
        with self.assertRaisesRegex(OSError,'after effect'):
            self.provider.request('POST','repos/fixture/repository/pulls',body)
        after=json.loads(self.world.read_text())
        self.assertEqual(after['writes'],1)
        [created]=after['pulls']
        self.assertEqual(created['number'],8)
        self.assertEqual(created['head']['sha'],self.head)
        self.assertEqual(created['base']['sha'],self.target)
        self.assertEqual(self.git('--git-dir',str(self.remote),'rev-parse','refs/heads/fix'),self.head)
        with self.assertRaisesRegex(OSError,'uncertain'):
            self.provider.pages('repos/fixture/repository/pulls?state=all&per_page=100')
        with self.assertRaises(AssertionError):
            self.provider.request('POST','repos/fixture/repository/pulls',body)
        self.assertEqual(json.loads(self.world.read_text()),after)
        after['hold_observation']=False;self.world.write_text(json.dumps(after))
        self.assertEqual(self.provider.pages('repos/fixture/repository/pulls?state=all&per_page=100'),
                         [{'number':7},created])
        self.assertEqual(json.loads(self.world.read_text())['writes'],1)

    def test_foreign_routes_and_git_destinations_refuse_without_effect(self):
        before=self.world.read_bytes()
        for method,path,body in [('POST','repos/foreign/repository/pulls',{}),
            ('PATCH','repos/fixture/repository/pulls/7',{}),('POST','repos/fixture/repository/issues',{})]:
            with self.subTest(path=path),self.assertRaises(AssertionError):
                self.provider.request(method,path,body)
        with self.assertRaises(AssertionError):
            self.provider.pages('repos/foreign/repository/pulls?state=all&per_page=100')
        changed=copy.deepcopy(self.spec);changed['remote']=str(self.base/'foreign.git')
        with self.assertRaises(AssertionError):
            self.boundary.GitHub(changed)
        self.assertEqual(self.world.read_bytes(),before)
