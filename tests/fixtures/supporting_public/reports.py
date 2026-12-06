"""Finite scripted outputs, consumed through actual native runner/schema checks."""
import json
from base_reports import report as ordinary


def report(assignment,workspace):
    if 'task' not in assignment:
        assert assignment['repository']=='github.com/fixture/repository'
        assert set(assignment['options'])=={'lookback_days','max_runs','max_issues'}
        assert {item['test'] for item in assignment['tests']}=={'TestFlaky','TestBroken'}
        return {'summary':'Exact failed-attempt evidence; no waiver.',
            'tests':[{**{key:item[key] for key in ('workflow','job','test','status','observations')},
                'issue':item['links'][0]['issue'] if item['status']=='linked' else None,
                'note':'Verified only against the collected exact-attempt evidence.'}
                for item in assignment['tests']], 'gaps':list(assignment['gaps'])}
    output=ordinary(assignment,workspace)
    kind=assignment['task']['kind']
    if assignment['task'].get('skill')=='prepare-publication':
        assert set(assignment['authorization'])=={'edit_pr'}
        output['operations']=[json.dumps({'kind':'edit_pr','head':assignment['snapshot']['head'],
            'target':assignment['snapshot']['target'],'payload':{'title':'Set fixture value to 2 from verified sources'}})]
    elif kind=='publication_audience':
        payload=assignment['payload']
        assert payload['intent']['kind'] in ('edit_pr','approve_fork_ci','push','create_pr')
        output['audience']={'fingerprint':payload['fingerprint'],'suitable':True,
                           'audience':'PR participants','evidence':['source']}
    return output
