"""Finite scripted gh reads; real Git, capture, claims and reconciliation stores. No runtime."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import dk_pr_fix  # installs the original helper/test paths
import git_fixture
from test_capture import Fixture as GitFixture, PR, git
from test_dk_pr_fix_decisions import Fixture as DecisionsFixture, decision, result, PRODUCER
from prfix import app, capture, decisions
from prfix.core import Ledger, canonical, read_artifact

QUERY = 'query LinkedDecisionIssues($owner: String!, $name: String!, $number: Int!) {\n  repository(owner: $owner, name: $name, followRenames: false) {\n    id nameWithOwner url\n    pullRequest(number: $number) {\n      id fullDatabaseId number url headRefOid\n      repository { id nameWithOwner url }\n      closingIssuesReferences(first: 9, excludeUserLinked: false, userLinkedOnly: false,\n                              orderBy: {field: CREATED_AT, direction: ASC}) {\n        totalCount\n        pageInfo { hasNextPage hasPreviousPage startCursor endCursor }\n        nodes {\n          id fullDatabaseId number url\n          repository { id nameWithOwner url }\n          body author { ...DecisionIssueActor } authorAssociation createdAt updatedAt\n          comments(first: 100, orderBy: {field: UPDATED_AT, direction: ASC}) {\n            totalCount\n            pageInfo { hasNextPage hasPreviousPage startCursor endCursor }\n            nodes {\n              id fullDatabaseId url body\n              author { ...DecisionIssueActor } authorAssociation createdAt updatedAt\n              repository { id nameWithOwner url }\n              issue { id fullDatabaseId number url repository { id nameWithOwner url } }\n            }\n          }\n        }\n      }\n    }\n  }\n}\nfragment DecisionIssueActor on Actor {\n  __typename login url\n  ... on User { id databaseId }\n  ... on Bot { id databaseId }\n}\n'
AT = '2026-11-25T10:01:00Z'
REPO = {'id':'R_1','nameWithOwner':'owner/repo','url':'https://github.com/owner/repo'}
ACTOR = {'__typename':'User','id':'U_1','databaseId':1,'login':'owner','url':'https://github.com/owner'}


def connection(nodes):
    return {'nodes':nodes,'totalCount':len(nodes),'pageInfo':{'hasNextPage':False,'hasPreviousPage':False,
            'startCursor':'first' if nodes else None,'endCursor':'last' if nodes else None}}


def issue(number=3):
    parent={'id':f'I_{number}','fullDatabaseId':str(1000+number),'number':number,
            'url':f'https://github.com/owner/repo/issues/{number}','repository':copy.deepcopy(REPO)}
    comment={'id':f'C_{number}','fullDatabaseId':str(2000+number),'url':parent['url']+f'#issuecomment-{2000+number}',
             'body':'Keep the linked cache bounded.','author':copy.deepcopy(ACTOR),'authorAssociation':'OWNER',
             'createdAt':AT,'updatedAt':AT,'repository':copy.deepcopy(REPO),'issue':copy.deepcopy(parent)}
    return {**parent,'body':'Keep linked issue context.','author':copy.deepcopy(ACTOR),'authorAssociation':'OWNER',
            'createdAt':AT,'updatedAt':AT,'comments':connection([comment])}


class LinkedIssues(unittest.TestCase):
    def setUp(self):
        git_fixture.isolate(self)
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        self.seed=GitFixture(self.root);self.pr=PR
        self.plan={**self.seed.plan,'mode':'fix','format':'fixture','options':{'accounts':[{'host':'github.com','id':1}],
            'permissions':{}},'settings':{},'authorizations':{},'tasks':[DecisionsFixture.task('task_decisions','decisions')],
            'limits':{'retries_per_task':1,'review_cycles':5},'stages':[],'helper_manifest':{}}
        self.ledger=Ledger(self.root,'fixture',PR['url']);self.addCleanup(self.close)
        self.links=[issue()];self.calls=[];self.injury=None;self.query_reads=0
        self.comments=[{'id':50,'user':{'id':1,'login':'owner','type':'User'},'author_association':'OWNER',
            'created_at':AT,'html_url':PR['url']+'#issuecomment-50','body':'Keep cache A.'}]
        self.provider=capture.GitHub(self.root)
        original_run=capture.run
        def port(root,argv,data=None,**kwargs):
            if argv[0]!='gh':return original_run(root,argv,data,**kwargs)
            self.calls.append((argv,data));route=argv[6];method=argv[5]
            if method=='GET':
                if route=='repos/owner/repo/pulls/17':value=self.seed.metadata
                elif route=='user':value={'id':1,'login':'owner'}
                elif route=='repos/owner/repo/issues/17/comments?per_page=100&page=1':value=self.comments
                elif route in ('repos/owner/repo/pulls/17/reviews?per_page=100&page=1',
                               'repos/owner/repo/pulls/17/comments?per_page=100&page=1'):value=[]
                else:raise AssertionError('unlisted gh GET '+route)
                return canonical(value)
            self.assertEqual((method,route),('POST','graphql'))
            payload=json.loads(data)
            if 'reviewThreads' in payload['query']:
                value={'data':{'repository':{'pullRequest':{'reviewThreads':{'totalCount':0,'nodes':[],
                    'pageInfo':{'hasNextPage':False,'endCursor':None}}}}}}
            else:
                self.assertEqual(payload,{'query':QUERY,'variables':{'owner':'owner','name':'repo','number':17}})
                self.query_reads+=1
                value={'data':{'repository':{**copy.deepcopy(REPO),'pullRequest':{'id':'PR_17','fullDatabaseId':'117',
                    'number':17,'url':PR['url'],'headRefOid':self.seed.head,'repository':copy.deepcopy(REPO),
                    'closingIssuesReferences':connection(copy.deepcopy(self.links))}}}}
                if self.injury:self.injury(value,self.query_reads)
            return b'HTTP/2.0 200 OK\r\ncontent-type: application/json\r\n\r\n'+canonical(value)
        context=patch.object(capture,'run',side_effect=port);context.start();self.addCleanup(context.stop)

    def close(self):
        self.ledger.close()

    def reopen(self):
        self.ledger.close();self.ledger=Ledger(self.root,'fixture',PR['url'])

    def claim(self):
        return app.prepare_claim(self.root,self.provider,self.ledger,self.plan,{'task':'task_decisions'})

    def submit(self,claim,output):
        report={'complete':True,'findings':[],'blockers':[],'evidence':[{'id':'source','path':'file.txt',
            'sha256':hashlib.sha256((self.root/'file.txt').read_bytes()).hexdigest()}],
            'checklist':[{'id':c['id'],'status':'completed','evidence':['source']} for c in self.plan['tasks'][0]['checklist']],
            'deliverables':{'decisions':output}}
        accepted=app.accept(self.root,self.provider,self.ledger,self.plan,
            {'claim':claim['claim'],'agent':PRODUCER,'report':report,'round':0})
        self.assertTrue(accepted['complete'],accepted)
        return accepted

    def test_linked_issue_discussion_reaches_installed_claim_and_changed_source_refreshes(self):
        claim=self.claim();ctx=claim['task_input']['decisions'];sources={s['id']:s for s in ctx['sources']}
        print('CAUSAL_LINKED_SOURCE_IDS',sorted(sources))
        self.assertIn('issue:3',sources);self.assertIn('issue-comment:3:2003',sources)
        self.assertEqual(sources['issue:3']['authority'],'user')
        self.assertEqual(sources['issue-comment:3:2003']['text'],'Keep the linked cache bounded.')
        self.assertEqual(self.query_reads,2)
        self.submit(claim,result([decision('linked','settled',['issue:3','issue-comment:3:2003'])]))
        self.assertFalse(self.claim()['invoke'])

    def test_issue_only_edit_or_removal_blocks_reuse_and_preserves_unaffected_decisions(self):
        # Existing-source control reaches the restoration seam even on OLD without an issue collector.
        self.links=[]
        a=self.claim();ar=self.submit(a,result([decision('cache','settled',['comment:50'])]));self.reopen()
        self.assertEqual((self.claim()['invoke'],self.claim()['claim']),(False,a['claim']))
        self.comments[0]['body']='Keep cache B.'
        b=self.claim();self.assertTrue(b['invoke']);self.assertEqual(b['task_input']['decisions']['previous_report'],ar['report'])
        br=self.submit(b,result([{**decision('cache','settled',['comment:50']),'text':'Decision B.'}]))
        self.reopen();self.comments[0]['body']='Keep cache A.'
        c=self.claim();print('CAUSAL_ABA',json.dumps({'A':a['claim'],'B':b['claim'],'Aaccepted':ar['report'],
            'Baccepted':br['report'],'restored':c['claim'],'invoke':c['invoke']}))
        self.assertTrue(c['invoke'],'restored A must reconcile against accepted B, never reuse old A')
        self.assertEqual(c['task_input']['decisions']['previous_report'],br['report'])
        cr=self.submit(c,result([decision('cache','settled',['comment:50'])]));self.assertEqual(self.claim()['claim'],c['claim'])
        self.links=[issue()];a=self.claim();ar=self.submit(a,result([decision('linked','settled',['issue:3'])]))
        self.links=[];b=self.claim();self.assertTrue(b['invoke'])
        self.assertEqual(b['task_input']['decisions']['subjects']['removed'],['issue-comment:3:2003','issue:3'])
        br=self.submit(b,result([{**decision('linked','excluded',['instruction:request']),'text':'Link removed.'}]))
        self.reopen();self.links=[issue()];c=self.claim();self.assertTrue(c['invoke'])
        self.assertEqual(c['task_input']['decisions']['previous_report'],br['report'])
        self.assertNotEqual(c['claim'],a['claim']);self.assertEqual(c['task_input']['decisions']['history']['decisions'][-1]['text'],'Link removed.')
        self.submit(c,result([decision('linked','settled',['issue:3'])]));self.assertEqual(self.claim()['claim'],c['claim'])
        # Damage a genuine latest Record association; never manufacture accepted rows.
        record=decisions._open(self.root,self.plan,read_only=True);path=record.path;record.close()
        saved=path.with_suffix('.saved');path.rename(saved)
        try:
            with self.assertRaises(ValueError):self.claim()
        finally:saved.rename(path)

    def test_incomplete_or_foreign_issue_capture_refuses_before_claim_or_coverage(self):
        def injure(value,n):
            repo=value['data']['repository'];pr=repo['pullRequest'];links=pr['closingIssuesReferences'];i=links['nodes'][0];comments=i['comments'];c=comments['nodes'][0]
            name=self.bad
            if name=='errors':value['errors']=[{'message':'partial'}]
            elif name=='head':pr['headRefOid']='0'*40
            elif name=='repo':i['url']='https://github.com/foreign/repo/issues/3'
            elif name=='overflow':links['totalCount']=9
            elif name=='parent':c['issue']['fullDatabaseId']='9999'
            elif name=='shape':i['fullDatabaseId']=True
            elif name=='url':c['url']='https://github.com/owner/repo/issues/4#issuecomment-2003'
            elif name=='duplicate':comments.update(nodes=[c,copy.deepcopy(c)],totalCount=2)
            elif name=='incomplete':comments['totalCount']=100
            elif name=='body':i['body']='x'*65537
            elif name=='aggregate':i['body']='x'*65536;c['body']='y'*65536
            elif name=='window' and n%2==0:i['body']='changed during window'
            elif name=='account':i['author']['databaseId']=None
            elif name=='time':i['createdAt']='2026-11-25T10:01:00.1Z'
        self.injury=injure
        for name in ('errors','head','repo','overflow','parent','shape','url','duplicate','incomplete','body','aggregate','window','account','time'):
            with self.subTest(case=name):
                self.bad=name;self.query_reads=0
                with self.assertRaises(ValueError):self.claim()
                self.assertEqual(self.ledger.db.execute('SELECT count(*) FROM claims').fetchone()[0],0)

    def test_issue_change_during_turn_rejects_before_record_retention(self):
        a=self.claim();self.links[0]['body']='Changed after assignment.'
        with self.assertRaisesRegex(ValueError,'governing inputs changed'):
            self.submit(a,result([decision('linked','settled',['issue:3'])]))
        self.assertEqual(self.ledger.db.execute('SELECT count(*) FROM accepted_reports').fetchone()[0],0)
        self.assertIsNone(decisions._latest(self.root,self.ledger,self.plan))

    def test_linked_issue_sources_keep_authority_chronology_and_public_projection(self):
        self.links[0]['author']=None
        self.links[0]['comments']['nodes'][0]['author']={**ACTOR,'__typename':'Bot','id':'B_2','databaseId':2,'login':'lint[bot]'}
        a=self.claim();sources=a['task_input']['decisions']['sources'];by={s['id']:s for s in sources}
        self.assertEqual(by['issue:3']['authority'],'participant');self.assertEqual(by['issue-comment:3:2003']['authority'],'bot')
        self.assertEqual(by['issue:3']['url'],self.links[0]['url'])
        value=result([decision('linked','settled',['issue:3','comment:50'])])
        accepted=self.submit(a,value)
        draft=decisions.draft(value,'','Decisions',sources)
        self.assertIn(self.links[0]['url'],draft['body'])
        self.assertEqual(decisions.reference(self.ledger),accepted['report'])
        # Replay the same genuine acceptance; immutable accepted order must not move.
        self.assertEqual(self.submit(a,value)['report'],accepted['report'])
        self.links[0]['body']='New linked instruction before interrupted acceptance.'
        pending=self.claim();pending_output=result([decision('linked','settled',['issue:3','comment:50'])])
        # Crash at the real Ledger transaction AFTER genuine decisions.retain, before acceptance.
        with patch.object(self.ledger,'transaction',side_effect=RuntimeError('interrupted acceptance')):
            with self.assertRaisesRegex(RuntimeError,'interrupted acceptance'):
                self.submit(pending,pending_output)
        self.assertEqual(decisions._latest(self.root,self.ledger,self.plan)['report'],accepted['report'])
        record=decisions._open(self.root,self.plan,read_only=True)
        try:self.assertIsNotNone(record.result(pending['claim']))
        finally:record.close()

    def test_plan_without_decisions_keeps_exact_original_capture_and_empty_relationship_is_explicit(self):
        self.plan['tasks']=[]
        snapshot=app._snapshot(self.root,self.provider,self.plan)
        self.assertNotIn('decision_issues',snapshot);self.assertEqual(self.query_reads,0)
        self.plan['tasks']=[DecisionsFixture.task('task_decisions','decisions')]
        self.links=[];snapshot=app._snapshot(self.root,self.provider,self.plan)
        self.assertEqual(self.query_reads,2);self.assertEqual(snapshot['decision_issues']['issues'],[])
        bad=copy.deepcopy(snapshot);del bad['decision_issues']
        with self.assertRaises(ValueError):decisions.binding(bad,self.plan['tasks'][0],self.ledger)
        for count in (1,8):
            self.links=[issue(n+1) for n in range(count)];before=self.query_reads
            app._snapshot(self.root,self.provider,self.plan);self.assertEqual(self.query_reads-before,2)
