"""Run only under the frozen released source; no target code is imported."""
import copy
import json
import os
from pathlib import Path
import sys

old,home,namespace,workspace,receipt=map(Path,sys.argv[1:])
sys.path.insert(0,str(old/'cf_workflows/workflows/dk-pr-fix/workflows/helpers'))
sys.path.insert(0,str(old))
os.environ['CF_WORKFLOWS_STATE']=str(namespace)
from prfix.core import Ledger
from prfix.publication import Publication,UncertainEffect
from cf_workflows import recovery

pr={'host':'github.com','owner':'fixture','name':'repository','number':7,
    'url':'https://github.com/fixture/repository/pull/7'}
authority={'request_id':'original-edit','instruction':'Publish only the exact requested title.','source':'fixture-user:original'}
plan={'logical_run':'released-original','pr':pr,'authorizations':{'edit_pr':authority},
      'options':{'permissions':{'edit_pr':True}}}


class Provider:
    writes=0
    uncertain=False
    evidence={'metadata':{'id':117,'number':7,'html_url':pr['url'],'state':'open','merged':False,
        'draft':False,'title':'Original title','body':'Original body',
        'head':{'sha':'a'*40,'ref':'fix','repo':{'full_name':'fixture/repository'}},
        'base':{'sha':'b'*40,'ref':'main','repo':{'full_name':'fixture/repository'}}},
        'viewer':{'id':1,'login':'fixture'},'comments':[],'reviews':[],'inline':[],'threads':[]}
    def capture(self,requested):
        assert requested==pr
        return copy.deepcopy(self.evidence)
    def request(self,method,path,payload=None):
        assert (method,path)==('PATCH','repos/fixture/repository/pulls/7')
        self.writes+=1
        if self.uncertain:raise OSError('released helper response was lost; no completion can be inferred')
        self.evidence['metadata'].update(payload)
        return copy.deepcopy(self.evidence['metadata'])


provider=Provider()
with Ledger(workspace,plan['logical_run'],pr['url']) as ledger:
    ledger.reserve('review_cycles','original-review',1)
    ledger.deadline('ci:original',120,start=100)
    grant={'request_id':'original-extra','instruction':'Allow exactly one additional review.','source':'fixture-user:original'}
    ledger.extend(grant['request_id'],'review_cycles',1,grant)
    publisher=Publication(ledger,provider,workspace,plan,source_validator=lambda source:source=='original-accepted-evidence')
    def proposal(title):return {'kind':'edit_pr','head':'a'*40,'target':'b'*40,
        'payload':{'title':title},'sources':['original-accepted-evidence']}
    def audience(intent):return {'fingerprint':intent['fingerprint'],'suitable':True,
        'audience':'PR participants','evidence':['original-accepted-evidence']}
    first=publisher.prepare(proposal('Completed original title'))
    publisher.execute(first['id'],audience(first))
    provider.uncertain=True
    second=publisher.prepare(proposal('Uncertain original title'))
    try:publisher.execute(second['id'],audience(second))
    except (UncertainEffect,OSError):pass
    else:raise AssertionError('lost response must remain pending')
    assert ledger.db.execute('PRAGMA user_version').fetchone()[0]==3
    assert [row[0] for row in ledger.db.execute('SELECT state FROM publication_intents ORDER BY rowid')]==['applied','pending']
# Establish the actual old release identity through its original upgrade API.
journal=recovery.upgrade(home)
assert journal['status']=='applied' and journal['to']['version']=='0.1.0-dev'
receipt.write_text(json.dumps({'source_schema_version':3,'journal':journal,'dispatched':provider.writes,
    'completed_intent':first['id'],'uncertain_intent':second['id'],'native_evidence':'scripted accepted source boundary',
    'live_effects':False},indent=2)+'\n')
