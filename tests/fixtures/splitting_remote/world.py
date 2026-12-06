"""Closed fake GitHub and actual Git against one disposable bare repository.

No HTTP client exists here. Every unlisted API effect refuses. The original
production publisher still checks grants, permission, exact intent, leases,
source and independent audience; only its Git destination is fixture-owned.
"""
import copy
import json
from pathlib import Path
import subprocess

from github import GitHub as ReadGitHub
from prfix.publication import Publication


def git(spec,*args):
    result=subprocess.run(['git','-c','core.hooksPath=/dev/null','--git-dir',spec['remote'],*args],
        capture_output=True,text=True,timeout=15)
    assert result.returncode==0,(args,result.stderr)
    return result.stdout.strip()


class GitHub(ReadGitHub):
    def __init__(self,spec):
        super().__init__(spec)
        self.path=Path(spec['world'])
        expected=Path(spec['workspace'])/'.git/cf-fixture/world.json'
        assert self.path==expected and self.path.is_file() and not self.path.is_symlink()
        remote=Path(spec['remote'])
        assert remote==Path(spec['workspace']).parent/'closed remote.git'
        assert remote.is_dir() and not remote.is_symlink()
        assert git(spec,'rev-parse','--is-bare-repository')=='true'

    def world(self):
        return json.loads(self.path.read_text())

    def save(self,value):
        temporary=self.path.with_suffix('.pending')
        temporary.write_text(json.dumps(value))
        temporary.replace(self.path)

    def capture(self,pr):
        assert pr['url']==self.spec['pr'],pr
        evidence=copy.deepcopy(self.spec['evidence'])
        evidence['metadata']['head']['sha']=git(self.spec,'rev-parse','refs/heads/fix')
        self.last_capture=evidence
        return evidence

    def pages(self,path):
        assert path=='repos/fixture/repository/pulls?state=all&per_page=100',path
        world=self.world()
        if world['hold_observation'] and world['lost_response']:
            raise OSError('closed fixture retains uncertain split PR observation')
        return [{'number':7},*copy.deepcopy(world['pulls'])]

    def request(self,method,path,body):
        if method=='POST' and path=='repos/fixture/repository/pulls':
            world=self.world()
            assert set(body)=={'title','body','head','base','draft'},body
            assert body['head']=='fixture:split/notes' and body['base']=='main' and body['draft'] is True,body
            assert not world['pulls'],'a lost response cannot send another split PR'
            number=8+len(world['pulls'])
            created={'number':number,'state':'open','draft':True,'title':body['title'],'body':body['body'],
                'user':copy.deepcopy(self.spec['evidence']['viewer']),
                'head':{'sha':git(self.spec,'rev-parse','refs/heads/split/notes'),'ref':'split/notes',
                        'repo':{'full_name':'fixture/repository'}},
                'base':copy.deepcopy(self.spec['evidence']['metadata']['base'])}
            world['pulls'].append(created)
            world['writes']+=1
            world['lost_response']=True
            self.save(world)
            raise OSError('closed fixture lost split PR response after effect')
        return super().request(method,path,body)


class LocalPublication(Publication):
    def _git_remote(self,intent):
        assert intent['head_repository']=='fixture/repository'
        assert intent['pr']['host']=='github.com' and intent['pr']['owner']=='fixture' and intent['pr']['name']=='repository'
        assert isinstance(self.provider,GitHub)
        return self.provider.spec['remote']

    def _git(self,*args,input=None):
        result=super()._git(*args,input=input)
        if args and args[0]=='push':
            world=self.provider.world()
            world['pushes'].append(args[-1])
            self.provider.save(world)
        return result
