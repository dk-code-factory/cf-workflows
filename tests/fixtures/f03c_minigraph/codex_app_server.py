#!/usr/bin/python3
"""SCRIPTED Codex app-server endpoint, never a launcher or real provider.

Protocol adapted from AW a9/27 pkg/clirunner/session_test.go:
TestCodexSessionFakeAppServer and TestNativeCodexDefinitionSettingsAndTypedInput.
Only Python stdlib; no network, SDK, credential-store or subprocess import.
"""
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import uuid

VERSION = '0.172.0'
LIMIT = 1 << 20
ARGS = ['app-server', '--config', 'project_doc_max_bytes=0', '--config',
        'cli_auth_credentials_store="file"', '--config', 'skills.bundled.enabled=false',
        '--config', 'skills.include_instructions=false', '--config', 'features.plugins=false']
INSTRUCTIONS = '632d72f711ae3840046a9f685b771796afa9bf7b1f6615621820b0b2e567af8c'


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate protocol key')
        result[key] = value
    return result


def decode(raw):
    if len(raw) > LIMIT:
        raise ValueError('bounded protocol frame required')
    return json.loads(raw, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite JSON')))


class Endpoint:
    def __init__(self, workspace):
        self.workspace = Path(workspace).resolve(strict=True)
        self.state = 'initialize'
        self.disabled = set()
        self.thread = 'f03c-thread-' + uuid.uuid4().hex
        self.turn = 'f03c-turn-' + uuid.uuid4().hex
        self.events = []
        self.complete = False

    def handle(self, frame):
        if (not isinstance(frame, dict) or set(frame) - {'id', 'method', 'params'} or
                not isinstance(frame.get('params'), dict)):
            raise ValueError('exact protocol request required')
        method, value = frame['method'], frame['params']
        if method == 'initialized':
            if self.state != 'initialized' or 'id' in frame or value != {}:
                raise ValueError('unexpected initialized notification')
            self.state = 'login'
            self.events.append(method)
            return []
        if type(frame.get('id')) is not int or frame['id'] <= 0:
            raise ValueError('request identity required')
        result = {}
        if method == 'initialize' and self.state == 'initialize':
            if (set(value) != {'clientInfo', 'capabilities'} or
                    value['clientInfo'].get('name') != 'agent-workflow' or
                    value['capabilities'] != {'experimentalApi': False}):
                raise ValueError('unsupported initialization')
            result = {'userAgent': 'codex_cli_rs/' + VERSION + ' (SCRIPTED F03c fixture)'}
            self.state = 'initialized'
        elif method == 'account/login/start' and self.state == 'login':
            if value != {'type': 'apiKey', 'apiKey': 'synthetic-private-value-no-live-credential'}:
                raise ValueError('synthetic credential only')
            self.state = 'skills-first'
        elif method == 'skills/list' and self.state in ('skills-first', 'skills-confirm'):
            if value != {'cwds': [str(self.workspace)], 'forceReload': True}:
                raise ValueError('exact fixture skill scope required')
            if self.state == 'skills-confirm' and len(self.disabled) != 2:
                raise ValueError('skill disable confirmation missing')
            result = {'data': [{'cwd': str(self.workspace), 'errors': [], 'skills': [
                {'path': str(self.workspace / 'bridge' / name / 'SKILL.md'),
                 'enabled': name not in self.disabled} for name in ('repo', 'user')]}]}
            self.state = 'skills-disable' if self.state == 'skills-first' else 'thread'
        elif method == 'skills/config/write' and self.state == 'skills-disable':
            candidates = {str(self.workspace / 'bridge' / name / 'SKILL.md'): name for name in ('repo', 'user')}
            if (set(value) != {'path', 'enabled'} or value['enabled'] is not False or
                    value['path'] not in candidates or candidates[value['path']] in self.disabled):
                raise ValueError('unknown or repeated skill control')
            self.disabled.add(candidates[value['path']])
            self.state = 'skills-confirm' if len(self.disabled) == 2 else self.state
            result = {'effectiveEnabled': False}
        elif method == 'thread/start' and self.state == 'thread':
            if (set(value) != {'cwd', 'approvalPolicy', 'sandbox', 'baseInstructions', 'model'} or
                    value['cwd'] != str(self.workspace) or value['approvalPolicy'] != 'never' or
                    value['sandbox'] != 'read-only' or value['model'] != 'configured-model' or
                    hashlib.sha256(value['baseInstructions'].removeprefix('\n\n').encode()).hexdigest() != INSTRUCTIONS):
                raise ValueError('original leaf instruction and read-only controls required')
            self.state = 'turn'
            result = {'thread': {'id': self.thread}}
        elif method == 'turn/start' and self.state == 'turn':
            if (set(value) != {'threadId', 'input', 'outputSchema'} or value['threadId'] != self.thread or
                    not isinstance(value['input'], list) or len(value['input']) != 1 or
                    set(value['input'][0]) != {'type', 'text'} or value['input'][0]['type'] != 'text'):
                raise ValueError('one original leaf turn required')
            schema = value['outputSchema']
            fields = {'complete', 'checklist', 'findings', 'evidence', 'blockers', 'dispositions',
                      'changes', 'commit_message', 'operations', 'audience', 'deliverables'}
            if set(schema['required']) != fields or schema.get('additionalProperties') is not False:
                raise ValueError('original strict task schema required')
            marker = '\n\nTask input (JSON):\n'
            prompt = value['input'][0]['text']
            if marker not in prompt:
                raise ValueError('typed assignment missing')
            assignment = decode(prompt.rsplit(marker, 1)[1])
            strict = assignment.get('payload_contract') == 'cf-initial-assignment-v1'
            if strict and ('claim' in assignment or 'invocation' in assignment):
                raise ValueError('strict delivery excludes routing identity')
            task = assignment['task']
            if (task['skill'] != 'assess-scope' or task['definition'] != 'leaf' or
                    task['kind'] != 'scope' or task['writes'] is not False or task.get('supplied_skill')):
                raise ValueError('fixed builtin leaf required')
            evidence = {'id': 'current-source', 'path': 'source.txt', 'sha256':
                hashlib.sha256((self.workspace / 'source.txt').read_bytes()).hexdigest()}
            report = {'complete': True, 'checklist': [{'id': item['id'], 'status': 'completed',
                'evidence': [evidence['id']]} for item in task['checklist']], 'findings': [],
                'evidence': [evidence], 'blockers': [], 'dispositions': [], 'changes': [],
                'commit_message': None, 'operations': [], 'audience': None,
                'deliverables': json.dumps({'scope': 'One fixture source change; no publication proposed.'})}
            self.events.append(method)
            observation = {'transport': 'SCRIPTED codex-app-server@' + VERSION,
                'session': self.thread, 'turn': self.turn,
                **({'payload_contract': assignment['payload_contract'],
                    'input_sha256': hashlib.sha256(json.dumps(assignment, sort_keys=True,
                        separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()}
                   if strict else {'claim': assignment['claim']}),
                'task': task['id'], 'definition': task['definition'], 'evidence': evidence,
                'report': report, 'methods': self.events, 'approval_policy': 'never',
                'sandbox': 'read-only', 'usage': {'inputTokens': 0, 'outputTokens': 0, 'totalTokens': 0}}
            path = self.workspace / '.fixture-observations/codex-turns.jsonl'
            with path.open('x') as stream:
                stream.write(json.dumps(observation, sort_keys=True) + '\n')
            self.state = 'complete'
            self.complete = True
            return [{'id': frame['id'], 'result': {'turn': {'id': self.turn}}},
                {'method': 'thread/tokenUsage/updated', 'params': {'threadId': self.thread,
                 'tokenUsage': {'total': observation['usage']}}},
                {'method': 'item/completed', 'params': {'threadId': self.thread, 'turnId': self.turn,
                 'item': {'type': 'agentMessage', 'text': json.dumps(report)}}},
                {'method': 'turn/completed', 'params': {'threadId': self.thread,
                 'turn': {'id': self.turn, 'status': 'completed'}}}]
        else:
            raise ValueError('unknown or out-of-order fixture method')
        self.events.append(method)
        return [{'id': frame['id'], 'result': result}]


def main():
    signal.signal(signal.SIGALRM, lambda *_: os._exit(72))
    signal.alarm(8)
    if sys.argv[1:] == ['--version']:
        print('codex-cli ' + VERSION)
        return 0
    if sys.argv[1:] != ARGS:
        return 71
    endpoint = Endpoint(Path.cwd())
    total = 0
    try:
        for _ in range(16):
            raw = sys.stdin.buffer.readline(LIMIT + 1)
            total += len(raw)
            if not raw.endswith(b'\n') or total > 2 * LIMIT:
                raise ValueError('bounded complete protocol required')
            for frame in endpoint.handle(decode(raw)):
                print(json.dumps(frame, separators=(',', ':')), flush=True)
            if endpoint.complete:
                return 0
    except (OSError, ValueError, KeyError, TypeError):
        sys.stderr.write('F03c scripted app-server refused protocol\n')
    return 71


if __name__ == '__main__':
    sys.exit(main())
