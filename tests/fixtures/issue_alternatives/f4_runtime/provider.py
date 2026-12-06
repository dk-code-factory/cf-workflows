"""Synthetic Codex app-server protocol: actual runner controls, no provider SDK."""
import json
import os
from pathlib import Path
import sys
import time

from reports import report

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
        assignment = task  # Original alternatives native input is already the stage assignment.
        assert 'mode' in assignment, 'issue fixture requires one original stage assignment'
        if assignment['mode']=='inventory' and (workspace/'.git/cf-fixture/pause-inventory').exists():
            (workspace/'.git/cf-fixture/native paused.json').write_text(json.dumps({'mode':assignment['mode'],'thread':thread,'claim':assignment['claim']}))
            bound=time.monotonic()+60
            while (workspace/'.git/cf-fixture/pause-inventory').exists():
                assert time.monotonic()<bound,'bounded partial restore fixture wait expired'
                time.sleep(.02)
        value = report(assignment, workspace)
        send({'id': frame['id'], 'result': {'turn': {'id': 'turn-1'}}})
        send({'method': 'item/completed', 'params': {'threadId': thread, 'turnId': 'turn-1',
            'item': {'type': 'agentMessage', 'text': json.dumps(value)}}})
        send({'method': 'turn/completed', 'params': {'threadId': thread,
            'turn': {'id': 'turn-1', 'status': 'completed'}}})
        continue
    else:
        raise AssertionError('unconfigured provider method: ' + method)
    send({'id': frame['id'], 'result': result})
