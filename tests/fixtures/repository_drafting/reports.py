"""Synthetic native reports; original engine/acceptance validates the lifecycle."""
import hashlib
import json


def report(assignment, workspace):
    context = assignment['drafting']
    assert assignment['snapshot'].get('pr') is None
    assert assignment['snapshot']['target']['entry'] == context['entry']
    if context['entry'] == 'dk-commit-message':
        value = {'message':'Describe the local changes\n\nRetain the original local input.\n',
            'scope':{'included':['code.py','new.txt'],'excluded':[]},
            'claims':[{'text':'The code changes.','sources':['diff:unstaged']}],
            'questions':[], 'summary':'Drafted from local changes.'}
    elif context['entry'] == 'dk-issue':
        value = {'title':'Request the missing test',
            'body':'## Problem\n\nA test is missing.\n\n## Expected behavior\n\nThe missing test is added.\n',
            'template':'.github/issue_template.md','omitted':[],
            'claims':[{'text':'A test is missing.','sources':['instruction:request']}],
            'questions':[],'summary':'Drafted from the exact ask.'}
    else:
        raise AssertionError('unconfigured repository entry')
    return {'complete':True,'checklist':[{'id':item['id'],'status':'completed','evidence':['source']}
        for item in assignment['task']['checklist']], 'findings':[], 'evidence':[{'id':'source',
        'path':'AGENTS.md','sha256':hashlib.sha256((workspace/'AGENTS.md').read_bytes()).hexdigest()}],
        'blockers':[],'dispositions':[],'changes':[],'commit_message':None,'operations':[],
        'audience':None,'deliverables':json.dumps({'draft':value})}
