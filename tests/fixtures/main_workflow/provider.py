"""Synthetic Codex app-server protocol: actual runner controls, no provider SDK."""
import hashlib
import json
import os
from pathlib import Path
import sys

if sys.argv[1:] == ['--version']:
    print('codex-cli 0.172.0')
    raise SystemExit(0)
assert sys.argv[1:] == ['app-server', '--config', 'project_doc_max_bytes=0', '--config',
    'cli_auth_credentials_store="file"', '--config', 'skills.bundled.enabled=false',
    '--config', 'skills.include_instructions=false', '--config', 'features.plugins=false'], sys.argv[1:]

workspace = Path.cwd()
log = workspace / '.git/cf-fixture/native.jsonl'
disabled = set()
thread = 'fixture-' + str(os.getpid())


def send(value):
    print(json.dumps(value), flush=True)


def report(assignment):
    source = workspace / 'AGENTS.md'
    deliverables = {}
    if assignment['task']['kind'] == 'decisions':
        deliverables['decisions'] = {'summary': 'No conflicting decisions in fixture sources.',
            'decisions': [], 'contradictions': [], 'questions': [],
            'language_review': {'passes': 1, 'changed': [False], 'ambiguities': []}}
    if 'drafting' in assignment:
        context = assignment['drafting']
        assert context['entry'] == 'dk-pr-description'
        deliverables['draft'] = {'title': 'Set fixture value to 2',
            'body': '## Issue\n\nThe fixture value was stale.\n\n## Fix\n\nSet the fixture value to 2.\n',
            'template': None, 'omitted': [], 'claims': [{'text': 'The fixture value changes to 2.',
                'sources': ['diff']}], 'questions': [], 'summary': 'Drafted from the fixture diff.'}
    return {'complete': True, 'checklist': [{'id': item['id'], 'status': 'completed',
            'evidence': ['source']} for item in assignment['task']['checklist']],
        'findings': [], 'evidence': [{'id': 'source', 'path': 'AGENTS.md',
            'sha256': hashlib.sha256(source.read_bytes()).hexdigest()}], 'blockers': [],
        'dispositions': [], 'changes': [], 'commit_message': None, 'operations': [],
        'audience': None, 'deliverables': json.dumps(deliverables)}


for line in sys.stdin:
    frame = json.loads(line)
    method, params = frame['method'], frame.get('params', {})
    with log.open('a') as stream:
        stream.write(json.dumps({'pid': os.getpid(), **frame}) + '\n')
    result = {}
    if method == 'initialize':
        result = {'userAgent': 'codex_cli_rs/0.172.0 (deterministic-main-fixture)'}
    elif method in ('initialized',):
        continue
    elif method == 'account/login/start':
        pass
    elif method == 'skills/list':
        assert params == {'cwds': [str(workspace)], 'forceReload': True}, params
        result = {'data': [{'cwd': str(workspace), 'skills': [
            {'path': str(workspace / name / 'SKILL.md'), 'enabled': str(workspace / name / 'SKILL.md') not in disabled}
            for name in ('repo-skill', 'user-skill')], 'errors': []}]}
    elif method == 'skills/config/write':
        assert Path(params['path']).is_absolute() and params['enabled'] is False
        disabled.add(params['path'])
        result = {'effectiveEnabled': False}
    elif method in ('thread/start', 'thread/resume'):
        assert len(disabled) == 2 and params['approvalPolicy'] == 'never', params
        assert params.get('cwd', str(workspace)) == str(workspace), params
        if method == 'thread/resume':
            thread = params['threadId']
        result = {'thread': {'id': thread}}
    elif method == 'turn/start':
        assert params['threadId'] == thread
        assert all(item['type'] == 'text' for item in params['input']), params
        text = '\n'.join(item['text'] for item in params['input'])
        task = json.loads(text.split('\n\nTask input (JSON):\n', 1)[1])
        assignment = task.get('assignment', task)
        assert 'task' in assignment, 'fixture never substitutes checklist corrections for initial execution'
        value = report(assignment)
        send({'id': frame['id'], 'result': {'turn': {'id': 'turn-1'}}})
        send({'method': 'item/completed', 'params': {'threadId': thread, 'turnId': 'turn-1',
            'item': {'type': 'agentMessage', 'text': json.dumps(value)}}})
        send({'method': 'turn/completed', 'params': {'threadId': thread,
            'turn': {'id': 'turn-1', 'status': 'completed'}}})
        continue
    else:
        raise AssertionError('unconfigured provider method: ' + method)
    send({'id': frame['id'], 'result': result})
