#!/usr/local/bin/python3
"""Exact original responder plus a completed independent audience MODEL fixture."""
import json
import os
from pathlib import Path
import signal
import sys
import reply_held as original


def audience_report(workspace, assignment):
    original.validate(original.full_prompt(assignment), original.CONTRACT['schema'])
    if original.role(assignment) != 'audience':
        raise ValueError('original publication audience required')
    report = original.report(workspace)
    report['deliverables'] = json.dumps({'assessment':
        'Independently inspected the exact original comment:400 reply and current source.'})
    report['audience'] = {'fingerprint':assignment['payload']['fingerprint'],'suitable':True,
                          'audience':'PR participants','evidence':['source']}
    return report


class Endpoint(original.Endpoint):
    def handle(self, frame):
        # Original strict protocol/role validation still owns responder and setup.
        if not isinstance(frame,dict) or frame.get('method') != 'turn/start' or self.fixed_role != 'audience':
            return super().handle(frame)
        params=frame.get('params')
        if (self.state != 'turn' or set(frame) != {'id','method','params'} or type(frame['id']) is not int
                or frame['id'] <= 0 or type(params) is not dict
                or set(params) != {'threadId','input','outputSchema'} or params['threadId'] != self.thread
                or type(params['input']) is not list or len(params['input']) != 1
                or set(params['input'][0]) != {'type','text'} or params['input'][0]['type'] != 'text'):
            raise ValueError('one original independent audience turn required')
        assignment=original.validate(params['input'][0]['text'],params['outputSchema'])
        result=audience_report(self.workspace,assignment)
        self.events.append('turn/start')
        original.record(self.workspace,'reply-audience.jsonl',{'session':self.thread,'turn':self.turn,
            'assignment':assignment,'prompt':params['input'][0]['text'],'schema':params['outputSchema'],
            'methods':self.events,'report_emitted':True,'report':result})
        self.state='complete';self.complete=True
        return [{'id':frame['id'],'result':{'turn':{'id':self.turn}}},
            {'method':'item/completed','params':{'threadId':self.thread,'turnId':self.turn,
                'item':{'type':'agentMessage','text':json.dumps(result)}}},
            {'method':'turn/completed','params':{'threadId':self.thread,'turn':{'id':self.turn,'status':'completed'}}}]


def main():
    signal.signal(signal.SIGALRM,lambda *_:os._exit(72));signal.alarm(10)
    if sys.argv[1:] == ['--version']:print('codex-cli '+original.VERSION);return 0
    if sys.argv[1:] != original.ARGS:return 71
    endpoint,total=Endpoint(Path.cwd()),0
    try:
        for _ in range(16):
            raw=sys.stdin.buffer.readline(original.LIMIT+1);total+=len(raw)
            if not raw.endswith(b'\n') or total > 2*original.LIMIT:raise ValueError('bounded original protocol required')
            for frame in endpoint.handle(original.decode(raw)):print(json.dumps(frame,separators=(',',':')),flush=True)
            if endpoint.complete:return 0
    except (OSError,ValueError,KeyError,TypeError):sys.stderr.write('full Reply MODEL fixture refused protocol\n')
    return 71


if __name__ == '__main__':sys.exit(main())
