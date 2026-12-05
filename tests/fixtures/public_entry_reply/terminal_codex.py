#!/usr/bin/python3
"""Two closed MODEL roles; only original helpers accept the responder report."""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import sys
from hold_protocol import ARGS, LIMIT, VERSION, Endpoint as Hold, decode
from read_terminal import APPENDIX, MARKER

CONTRACT = decode(Path(__file__).with_name('reply-contract.json').read_bytes())
SUFFIX = '\nReturn the exact structured report contract and checklist.'


def role(assignment):
    return 'audience' if assignment['task']['kind'] == 'publication_audience' else 'leaf'


def full_prompt(assignment):
    instruction = CONTRACT['audience_assignment'] if role(assignment) == 'audience' else CONTRACT['adapter']['assignment'] + '\n'
    schema = json.dumps(CONTRACT['schema'],sort_keys=True,indent=2,ensure_ascii=False)
    schema = schema.replace('&','\\u0026').replace('<','\\u003c').replace('>','\\u003e')
    return instruction + SUFFIX + '\n\n' + APPENDIX + schema + '\n' + MARKER + json.dumps(
        assignment,sort_keys=True,separators=(',',':'),ensure_ascii=False)


def validate(prompt, schema):
    if schema != CONTRACT['schema'] or MARKER not in prompt:
        raise ValueError('original schema and typed assignment required')
    a = decode(prompt.rsplit(MARKER,1)[1]); t = a['task']; r = role(a)
    if (prompt.rsplit(MARKER,1)[0] != full_prompt(a).rsplit(MARKER,1)[0]
            or not re.fullmatch('claim_[a-f0-9]{64}',a['claim']) or type(a['invocation']) is not int
            or a['invocation'] != 0 or a['format'] != CONTRACT['assignment_format']
            or a['report_contract'] != CONTRACT['report_contract'] or a['verified_existing_fixes'] != {}
            or set(a) != {'format','claim','task','snapshot','instructions','settings','findings','verified_existing_fixes','payload','invocation','authorization','report_contract'} | ({'feedback'} if r == 'leaf' else set()) or a['instructions'] != CONTRACT['instructions']
            or a['authorization'] != CONTRACT['authorization'] or a['findings'] != []
            or a['snapshot']['head'] != CONTRACT['commits']['head']
            or a['snapshot']['base'] != CONTRACT['commits']['base']
            or t.get('supplied_skill') or t.get('assignment_contract','legacy') != 'legacy'
            or t['definition'] != r or t['definition_digest'] != CONTRACT['definitions'][r]
            or t['writes'] is not False or t['checklist'] != CONTRACT['checklist']):
        raise ValueError('fixed original reply assignment required')
    if r == 'leaf':
        expected = {**CONTRACT['adapter'],'assignment':CONTRACT['adapter']['assignment']+'\n','skill':'reply-feedback','required':True,'options':{},'resources':[],'history':False,'head_sensitive':False,'cacheable':True,'implementation':CONTRACT['implementation']}
        if (set(t) != set(expected) | {'id','definition_digest','checklist','runtime_fingerprint'} or any(t.get(k) != v or type(t.get(k)) is not type(v) for k,v in expected.items())
                or not re.fullmatch('task_[a-f0-9]{24}',t['id']) or a['feedback'] != CONTRACT['feedback']
                or a['payload'] != {} or not isinstance(t['runtime_fingerprint'],str) or not t['runtime_fingerprint']):
            raise ValueError('one original responder/source required')
    else:
        payload = a['payload']; intent = payload['intent']; fp = payload['fingerprint']
        canonical = lambda v: json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
        if (set(t) != {'id','kind','definition','definition_digest','implementation','required','writes','cacheable','head_sensitive','resources','checklist','publication','assignment'}
                or t['implementation'] != CONTRACT['implementation'] or t['required'] is not True
                or t['cacheable'] is not True or t['head_sensitive'] is not True or t['resources'] != []
                or set(payload) != {'intent','fingerprint'} or not re.fullmatch('[a-f0-9]{64}',fp)
                or t['assignment'] != CONTRACT['audience_assignment']
                or t['publication'] != {'id':t['publication']['id'],'fingerprint':fp}
                or t['id'] != 'publication_audience_' + hashlib.sha256(canonical([t['publication']['id'],fp])).hexdigest()
                or set(intent) != set(CONTRACT['intent_fields']) | {'run','sources'}
                or any(intent.get(k) != v for k,v in CONTRACT['intent_fields'].items())
                or t['publication']['id'] != 'response_' + hashlib.sha256(canonical([intent['run'],'comment:400',CONTRACT['feedback']['sources'][0]['fingerprint'],intent['payload']])).hexdigest()[:48]
                or hashlib.sha256(canonical(intent)).hexdigest() != fp or intent['kind'] != 'reply' or intent['payload'] != {'body':CONTRACT['source']['url']+'\n\n'+CONTRACT['draft']}
                or intent['authorization'] != CONTRACT['authorization']['reply']
                or intent['head'] != CONTRACT['commits']['head'] or intent['target'] != CONTRACT['commits']['base']
                or intent['pr_id'] != 117 or intent['actor_id'] != 1 or intent['permission'] != 'reply_to_feedback'
                or intent['source']['version'] != CONTRACT['feedback']['sources'][0]['fingerprint']
                or len(intent['sources']) != 1 or not re.fullmatch('artifacts/[a-f0-9]{64}\\.json',intent['sources'][0])):
            raise ValueError('exact prepared reply audience required')
    return a


def report(workspace):
    path = workspace / 'source.txt'
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != CONTRACT['source_sha256']:
        raise ValueError('fixed regular source required')
    return {'complete':True,'findings':[],'blockers':[], 'dispositions':[],'changes':[],
        'commit_message':None,'operations':[],'audience':None,
        'evidence':[{'id':'source','path':'source.txt','sha256':CONTRACT['source_sha256']}],
        'checklist':[{'id':c['id'],'status':'completed','evidence':['source']} for c in CONTRACT['checklist']],
        'deliverables':json.dumps({'feedback':{'assessments':[{'source':'comment:400',
            'fingerprint':CONTRACT['feedback']['sources'][0]['fingerprint'],'requests':[{'id':'explain',
            'excerpt':CONTRACT['source']['body'],'addressee':'author','implementation':'none',
            'response':{'disposition':'reply'}}]}],'replies':[{'source':'comment:400','body':CONTRACT['draft']}]}})}


def record(workspace, name, observation):
    parent = workspace / '.fixture-observations'
    info = parent.lstat()
    if parent != parent.resolve() or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError('private observation directory required')
    directory = os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fd = os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=directory)
        with os.fdopen(fd,'wb') as stream:
            os.fchmod(stream.fileno(),0o600);stream.write(json.dumps(observation,sort_keys=True).encode()+b'\n')
    finally:
        os.close(directory)


class Endpoint(Hold):
    complete = False
    def handle(self, frame):
        method = frame.get('method') if isinstance(frame,dict) else None
        if method == 'thread/start':
            v = frame['params']
            roles = [r for r,text in CONTRACT['role_instructions'].items() if isinstance(v.get('baseInstructions'),str) and v['baseInstructions'].removeprefix('\n\n') == text]
            if (self.state != 'thread' or set(frame) != {'id','method','params'} or type(frame['id']) is not int
                    or frame['id'] <= 0 or len(roles) != 1 or set(v) != {'cwd','approvalPolicy','sandbox','baseInstructions','model'}
                    or v['cwd'] != str(self.workspace) or v['approvalPolicy'] != 'never'
                    or v['sandbox'] != 'read-only' or v['model'] != 'configured-model'):
                raise ValueError('original fixed role and controls required')
            self.fixed_role = roles[0];self.state = 'turn';self.events.append(method)
            return [{'id':frame['id'],'result':{'thread':{'id':self.thread}}}]
        if method != 'turn/start': return super().handle(frame)
        v = frame['params']
        if (self.state != 'turn' or set(frame) != {'id','method','params'} or type(frame['id']) is not int
                or frame['id'] <= 0 or set(v) != {'threadId','input','outputSchema'} or v['threadId'] != self.thread
                or len(v['input']) != 1 or set(v['input'][0]) != {'type','text'} or v['input'][0]['type'] != 'text'):
            raise ValueError('one fixed original turn required')
        a = validate(v['input'][0]['text'],v['outputSchema']);r = role(a)
        if r != self.fixed_role: raise ValueError('role/assignment mismatch')
        emitted = r == 'leaf';result = report(self.workspace) if emitted else None
        self.events.append(method)
        record(self.workspace,'reply-responder.jsonl' if emitted else 'reply-audience.jsonl',
            {'session':self.thread,'turn':self.turn,'assignment':a,'prompt':v['input'][0]['text'],
             'schema':v['outputSchema'],'methods':self.events,'report_emitted':emitted,'report':result})
        self.state = 'complete' if emitted else 'held';self.complete = emitted
        frames = [{'id':frame['id'],'result':{'turn':{'id':self.turn}}}]
        if emitted:
            frames += [{'method':'item/completed','params':{'threadId':self.thread,'turnId':self.turn,
                'item':{'type':'agentMessage','text':json.dumps(result)}}},
                {'method':'turn/completed','params':{'threadId':self.thread,'turn':{'id':self.turn,'status':'completed'}}}]
        return frames


def main():
    signal.signal(signal.SIGALRM,lambda *_:os._exit(72));signal.alarm(10)
    if sys.argv[1:] == ['--version']: print('codex-cli '+VERSION);return 0
    if sys.argv[1:] != ARGS: return 71
    endpoint,total = Endpoint(Path.cwd()),0
    try:
        for _ in range(16):
            raw = sys.stdin.buffer.readline(LIMIT+1);total += len(raw)
            if not raw and endpoint.state == 'held': return 0
            if not raw.endswith(b'\n') or total > 2*LIMIT: raise ValueError('bounded protocol required')
            for frame in endpoint.handle(decode(raw)): print(json.dumps(frame,separators=(',',':')),flush=True)
            if endpoint.complete: return 0
    except (OSError,ValueError,KeyError,TypeError): sys.stderr.write('reply MODEL fixture refused protocol\n')
    return 71

if __name__ == '__main__': sys.exit(main())
