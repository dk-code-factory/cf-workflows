"""Closed mutable GitHub fixture; every unlisted route refuses without fallback."""
import copy
import json
from pathlib import Path
import re

from github import GitHub as ReadGitHub
from prfix.publication import Publication


class GitHub(ReadGitHub):
    def __init__(self,spec):
        super().__init__(spec)
        self.path=Path(spec['world'])
        assert self.path==Path(spec['workspace'])/'.git/cf-fixture/world.json'
        assert self.path.is_file() and not self.path.is_symlink()

    def world(self):
        return json.loads(self.path.read_text())

    def save(self,value):
        temporary=self.path.with_suffix('.pending')
        temporary.write_text(json.dumps(value));temporary.replace(self.path)

    def capture(self,pr):
        assert pr['url']==self.spec['pr']
        self.last_capture=copy.deepcopy(self.world()['evidence'])
        assert self.last_capture['metadata']['base']['repo']['full_name']=='fixture/repository', 'foreign original repository identity'
        return self.last_capture

    def pages(self,path,key=None):
        if self.spec['profile']=='ci-approve':
            assert path=='repos/fixture/repository/actions/runs?event=pull_request&head_sha='+self.spec['head']
            assert key=='workflow_runs'
            return [copy.deepcopy(self.world()['run'])]
        raise AssertionError(('unconfigured pages',path,key))

    def request(self,method,path,body=None):
        world=self.world()
        if self.spec['profile']=='publish' and (method,path)==('PATCH','repos/fixture/repository/pulls/7'):
            assert body=={'title':'Set fixture value to 2 from verified sources'}
            assert not world['writes'],'exact original edit must be applied at most once'
            world['evidence']['metadata'].update(body);world['writes'].append({'method':method,'path':path,'body':body})
            self.save(world)
            return copy.deepcopy(world['evidence']['metadata'])
        if self.spec['profile']=='ci-approve':
            match=re.fullmatch(r'repos/fixture/repository/actions/runs/41(/approve|/attempts/1/jobs\?per_page=100|/pending_deployments)?',path)
            if match:
                if method=='POST' and match[1]=='/approve':
                    assert body in (None,{}) and not world['writes']
                    world['writes'].append({'method':method,'path':path,'body':body})
                    world['run'].update(status='queued',conclusion=None)
                    self.save(world);return {}
                assert method=='GET'
                if match[1] is None:return copy.deepcopy(world['run'])
                if match[1]=='/pending_deployments':return []
                if match[1]=='/attempts/1/jobs?per_page=100':
                    return {'total_count':2 if world['writes'] else 0,'jobs':[]}
                raise AssertionError(('unconfigured run read',path))
        if self.spec['profile']=='flakes':
            assert method=='GET','flakes may only read'
            if re.fullmatch(r'repos/fixture/repository/actions/runs\?status=failure&created=>=\d{4}-\d\d-\d\d&per_page=100&page=1',path):
                return {'total_count':1,'workflow_runs':[{'id':91,'run_attempt':2,'head_sha':self.spec['head'],
                    'path':'.github/workflows/unit.yml@refs/heads/main'}]}
            if path=='repos/fixture/repository/actions/runs/91/attempts/2/jobs?per_page=100':
                return {'total_count':1,'jobs':[{'id':92,'name':'Unit','conclusion':'failure'}]}
            if path=='repos/fixture/repository/issues?state=open&per_page=100&page=1':
                return [{'number':9,'state':'open','title':'Tracked flaky test',
                    'html_url':'https://github.com/fixture/repository/issues/9',
                    'body':'```dk-flaky\n'+json.dumps({'flaky':True,'workflow':'.github/workflows/unit.yml',
                        'job':'Unit','test':'TestFlaky','signature':'intermittent gateway timeout'})+'\n```'}]
            raise AssertionError(('unconfigured flakes read',path))
        if (method,path)==('POST','graphql'):
            return super().request(method,path,body)
        raise AssertionError(('unconfigured effect',method,path))

    def failure_logs(self,target,run,job,attempt):
        assert self.spec['profile']=='flakes' and target['repository']=='github.com/fixture/repository'
        assert (run,job,attempt)==('91','92',2)
        return '    client.go:17: intermittent gateway timeout\n--- FAIL: TestFlaky (0.1s)\n--- FAIL: TestBroken (0.2s)'


class LocalPublication(Publication):
    def _git_remote(self,intent):
        # These entries currently request only exact PR edit or fork approval.
        # A Git publication would need its own original fixture and authority.
        raise AssertionError('this finite fixture admits no Git publication')
