#!/usr/bin/python3
"""Three literal original address MODEL candidates; helpers own acceptance."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from hold_protocol import decode
from read_terminal import APPENDIX, MARKER, Endpoint as ReadEndpoint, full_prompt as read_prompt, report as common_report

CONTRACT = decode(Path(__file__).with_name('address-contract.json').read_bytes())
SKILLS = ('read-feedback', 'reconcile-decisions', 'address-feedback')


def full_prompt(assignment):
    # The formatting is shared; only the frozen original adapter assignment differs.
    value = read_prompt(assignment)
    from read_terminal import CONTRACT as read
    return CONTRACT['adapters'][assignment['task']['skill']]['assignment'] + value[len(read['adapter']['assignment']):]


def validate(prompt, schema):
    from read_terminal import CONTRACT as read
    if schema != read['schema'] or MARKER not in prompt:
        raise ValueError('original address schema/input required')
    assignment = decode(prompt.rsplit(MARKER, 1)[1]); task = assignment['task']
    skill = task.get('skill')
    if skill not in SKILLS or prompt.rsplit(MARKER, 1)[0] != full_prompt(assignment).rsplit(MARKER, 1)[0]:
        raise ValueError('fixed original address prompt required')
    expected = {**CONTRACT['adapters'][skill], 'assignment': CONTRACT['adapters'][skill]['assignment'] + '\n',
                'checklist': CONTRACT['checklist'], 'definition_digest': CONTRACT['definition_digest']}
    if (any(type(task.get(k)) is not type(v) or task[k] != v for k, v in expected.items())
            or task.get('supplied_skill') or task.get('assignment_contract', 'legacy') != 'legacy'
            or not re.fullmatch('task_[0-9a-f]{24}', task['id'])
            or not re.fullmatch('claim_[0-9a-f]{64}', assignment['claim'])
            or assignment['instructions'] != CONTRACT['instructions'] or assignment['authorization'] != {}
            or assignment['findings'] != [] or type(assignment['invocation']) is not int or assignment['invocation'] != 0
            or assignment['snapshot']['head'] != CONTRACT['commits']['head']
            or assignment['snapshot']['base'] != CONTRACT['commits']['base']):
        raise ValueError('fixed original address assignment required')
    if skill == 'read-feedback':
        if assignment['feedback'] != {'sources': []}: raise ValueError('empty feedback required')
    elif skill == 'reconcile-decisions':
        ctx = assignment['decisions']; prompts = CONTRACT['decisions_prompts']
        expected = {'schema_version': 1, 'kind': 'decisions_context', 'skill': 'cf-workflows:dk-pr-decisions',
            'role_prompt': prompts['ROLE_PROMPT'], 'reconciliation_prompt': prompts['RECONCILIATION_PROMPT'],
            'language_prompt': prompts['LANGUAGE_PROMPT'], 'contract': prompts['CONTRACT'],
            'language_review_passes': 3, 'section_heading': 'Decisions', 'history': None, 'answers': [],
            'previous_report': None, 'retained': {'decisions': [], 'contradictions': []},
            'published': {'present': False, 'entries': []}}
        sources = ctx['sources']
        if (any(ctx.get(k) != v for k, v in expected.items()) or len(sources) != 2
                or [(s['id'], s['text'], s['authority'], s['order']) for s in sources] !=
                   [('pr-body', 'Synthetic read-only fixture.', 'participant', 0),
                    ('instruction:request', CONTRACT['instructions'], 'user', 1)]
                or any(s['sha256'] != hashlib.sha256(s['text'].encode()).hexdigest() for s in sources)
                or ctx['subjects'] != {'sources': ['instruction:request', 'pr-body'], 'removed': [],
                                      'decisions': [], 'contradictions': [], 'full': True}
                or ctx['changed'] != ['instruction:request', 'pr-body']):
            raise ValueError('original initial decisions context required')
    else:
        handoff = assignment['decisions']
        if (assignment['feedback'] != {'sources': [], 'fixes': [], 'unbacked': []}
                or set(handoff) != {'result','commitments','exceptions','proposals','contested','unresolved','questions','dependent_work'}
                or handoff['dependent_work'] != 'released'
                or any(handoff[k] != [] for k in ('commitments','exceptions','proposals','contested','unresolved','questions'))
                or not re.fullmatch('artifacts/[0-9a-f]{64}\.json', handoff['result'])
                or assignment.get('validation_commands')):
            raise ValueError('original released empty address handoff required')
    return assignment


def report(workspace, skill):
    result = common_report(workspace)
    if skill == 'reconcile-decisions':
        result['deliverables'] = json.dumps({'decisions': {'summary': 'The fixture contains no settled design choices.',
            'decisions': [], 'contradictions': [], 'questions': [],
            'language_review': {'passes': 1, 'changed': [False], 'ambiguities': []}}})
    elif skill == 'address-feedback':
        result['deliverables'] = json.dumps({'feedback': {'assessments': []}})
    return result


def append(workspace, observation):
    parent = workspace / '.fixture-observations'
    info = parent.lstat()
    if parent != parent.resolve() or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError('private original observation directory required')
    directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        flags = os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            fd = os.open('codex-terminal.jsonl', flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        except FileExistsError:
            fd = os.open('codex-terminal.jsonl', flags, dir_fd=directory)
        with os.fdopen(fd, 'r+b') as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_nlink != 1 or stat.S_IMODE(before.st_mode) != 0o600:
                raise ValueError('one private observation inode required')
            raw = stream.read((1 << 20) + 1)
            prior = [decode(line) for line in raw.splitlines()]
            entry = json.dumps(observation, sort_keys=True).encode() + b'\n'
            if (len(raw) + len(entry) > 1 << 20 or raw and not raw.endswith(b'\n') or len(prior) >= 3
                    or [x['assignment']['task']['skill'] for x in prior] != list(SKILLS[:len(prior)])
                    or observation['assignment']['task']['skill'] != SKILLS[len(prior)]):
                raise ValueError('three ordered original observations required')
            stream.write(entry); stream.flush(); os.fsync(stream.fileno())
            current = os.stat('codex-terminal.jsonl', dir_fd=directory, follow_symlinks=False)
            after = os.fstat(stream.fileno()); parent_after = parent.lstat()
            fields = ('st_dev','st_ino','st_mode','st_uid','st_nlink','st_size','st_mtime_ns')
            if (tuple(getattr(after,k) for k in fields) != tuple(getattr(current,k) for k in fields)
                    or after.st_nlink != 1 or stat.S_IMODE(after.st_mode) != 0o600 or after.st_uid != os.getuid()
                    or (info.st_dev,info.st_ino,info.st_mode,info.st_uid) !=
                       (parent_after.st_dev,parent_after.st_ino,parent_after.st_mode,parent_after.st_uid)
                    or parent != parent.resolve()):
                raise ValueError('observation authority changed')
    finally:
        os.close(directory)


class Endpoint(ReadEndpoint):
    def handle(self, frame):
        if not isinstance(frame, dict) or frame.get('method') != 'turn/start':
            return super().handle(frame)
        value = frame.get('params')
        if (self.state != 'turn' or set(frame) != {'id','method','params'} or type(frame['id']) is not int
                or frame['id'] <= 0 or not isinstance(value, dict) or set(value) != {'threadId','input','outputSchema'}
                or value['threadId'] != self.thread or not isinstance(value['input'],list) or len(value['input']) != 1
                or set(value['input'][0]) != {'type','text'} or value['input'][0]['type'] != 'text'):
            raise ValueError('one original initial address turn required')
        assignment = validate(value['input'][0]['text'], value['outputSchema'])
        result = report(self.workspace, assignment['task']['skill']); self.events.append('turn/start')
        append(self.workspace, {'session': self.thread, 'turn': self.turn, 'assignment': assignment,
            'prompt': value['input'][0]['text'], 'schema': value['outputSchema'], 'report': result,
            'report_emitted': True, 'methods': self.events, 'transport': 'SCRIPTED MODEL output, not helper acceptance'})
        self.state, self.complete = 'complete', True
        return [{'id':frame['id'],'result':{'turn':{'id':self.turn}}},
            {'method':'item/completed','params':{'threadId':self.thread,'turnId':self.turn,
             'item':{'type':'agentMessage','text':json.dumps(result)}}},
            {'method':'turn/completed','params':{'threadId':self.thread,'turn':{'id':self.turn,'status':'completed'}}}]


if __name__ == '__main__':
    import read_terminal
    read_terminal.Endpoint = Endpoint
    raise SystemExit(read_terminal.main())
