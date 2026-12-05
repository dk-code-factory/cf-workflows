#!/usr/bin/python3
"""Closed read-feedback MODEL fixture; original helpers alone accept its report.

Handshake is the unchanged F03f HOLD protocol, staged as hold_protocol.py.
No SDK, subprocess, network, helper dispatch or SQLite access belongs here.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sys

from hold_protocol import ARGS, LIMIT, VERSION, Endpoint as Hold, decode

CONTRACT = decode(Path(__file__).with_name('contract.json').read_bytes())
# Exact AW8b910 agent_output.go Instruction(), followed by AgentTaskPrompt().
APPENDIX = ('Structured output contract:\n- Return only valid JSON.\n'
    '- Do not wrap the JSON in markdown.\n'
    '- Do not include prose before or after the JSON.\n'
    '- The JSON must match this schema:\n')
MARKER = '\n\nTask input (JSON):\n'


def full_prompt(assignment):
    schema = json.dumps(CONTRACT['schema'], sort_keys=True, indent=2, ensure_ascii=False)
    schema = schema.replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e')
    return (CONTRACT['adapter']['assignment'] + '\n\nReturn the exact structured report contract and checklist.'
            + '\n\n' + APPENDIX + schema + '\n' + MARKER
            + json.dumps(assignment, sort_keys=True, separators=(',', ':'), ensure_ascii=False))


def validate(prompt, schema):
    if schema != CONTRACT['schema'] or MARKER not in prompt:
        raise ValueError('original task-report schema and typed input required')
    base, raw = prompt.rsplit(MARKER, 1)
    assignment = decode(raw)
    # Compare the exact base/schema prose; JSON object key order is not authority.
    if base != full_prompt(assignment).rsplit(MARKER, 1)[0]:
        raise ValueError('original full prompt required')
    task = assignment['task']
    expected = {**CONTRACT['adapter'], 'assignment': CONTRACT['adapter']['assignment'] + '\n',
        'checklist': CONTRACT['checklist'], 'skill': 'read-feedback',
        'definition_digest': CONTRACT['definition_digest']}
    if (any(type(task.get(k)) is not type(v) or task[k] != v for k, v in expected.items())
            or task.get('supplied_skill') or task.get('assignment_contract', 'legacy') != 'legacy'
            or not re.fullmatch('task_[0-9a-f]{24}', task['id'])
            or not re.fullmatch('claim_[0-9a-f]{64}', assignment['claim'])
            or assignment['instructions'] != CONTRACT['instructions']
            or assignment['authorization'] != {} or assignment['findings'] != []
            or assignment['feedback'] != {'sources': []} or assignment['invocation'] != 0
            or assignment['snapshot']['head'] != CONTRACT['commits']['head']
            or assignment['snapshot']['base'] != CONTRACT['commits']['base']):
        raise ValueError('fixed original read-feedback assignment required')
    return assignment


def report(workspace):
    path = workspace / 'source.txt'
    if path.is_symlink() or not path.is_file():
        raise ValueError('original regular fixture source required')
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if sha != CONTRACT['source_sha256']:
        raise ValueError('frozen source differs')
    return {'complete': True, 'checklist': [{'id': item['id'], 'status': 'completed',
            'evidence': ['source']} for item in CONTRACT['checklist']], 'findings': [],
        'evidence': [{'id': 'source', 'path': 'source.txt', 'sha256': sha}], 'blockers': [],
        'dispositions': [], 'changes': [], 'commit_message': None, 'operations': [],
        'audience': None, 'deliverables': '{}'}


class Endpoint(Hold):
    def handle(self, frame):
        if not isinstance(frame, dict) or frame.get('method') != 'turn/start':
            return super().handle(frame)
        value = frame.get('params')
        if (self.state != 'turn' or set(frame) != {'id', 'method', 'params'}
                or type(frame['id']) is not int or frame['id'] <= 0 or not isinstance(value, dict)
                or set(value) != {'threadId', 'input', 'outputSchema'} or value['threadId'] != self.thread
                or not isinstance(value['input'], list) or len(value['input']) != 1
                or set(value['input'][0]) != {'type', 'text'} or value['input'][0]['type'] != 'text'):
            raise ValueError('one original read-feedback turn required')
        assignment = validate(value['input'][0]['text'], value['outputSchema'])
        result = report(self.workspace)
        self.events.append('turn/start')
        observation = {'session': self.thread, 'turn': self.turn, 'assignment': assignment,
            'prompt': value['input'][0]['text'], 'schema': value['outputSchema'], 'report': result,
            'report_emitted': True, 'methods': self.events,
            'transport': 'SCRIPTED MODEL output, not helper acceptance'}
        with (self.workspace / '.fixture-observations/codex-terminal.jsonl').open('x') as stream:
            stream.write(json.dumps(observation, sort_keys=True) + '\n')
        self.state, self.complete = 'complete', True
        return [{'id': frame['id'], 'result': {'turn': {'id': self.turn}}},
            {'method': 'item/completed', 'params': {'threadId': self.thread, 'turnId': self.turn,
                'item': {'type': 'agentMessage', 'text': json.dumps(result)}}},
            {'method': 'turn/completed', 'params': {'threadId': self.thread,
                'turn': {'id': self.turn, 'status': 'completed'}}}]


def main():
    signal.signal(signal.SIGALRM, lambda *_: os._exit(72))
    signal.alarm(10)
    if sys.argv[1:] == ['--version']:
        print('codex-cli ' + VERSION)
        return 0
    if sys.argv[1:] != ARGS:
        return 71
    endpoint, total = Endpoint(Path.cwd()), 0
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
        sys.stderr.write('read-feedback terminal fixture refused protocol\n')
    return 71


if __name__ == '__main__':
    sys.exit(main())
