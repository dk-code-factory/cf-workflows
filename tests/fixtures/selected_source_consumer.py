#!/usr/bin/env python3
"""Explicit host socket/mount boundary for authenticated selected component."""
import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--actions-root', type=Path, required=True)
    parser.add_argument('--socket', required=True)
    parser.add_argument('--mode', choices=('selected', 'selected-stale-owner', 'selected-expired',
                        'selected-remap', 'selected-final-revoked'), required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.actions_root / 'helpers'))
    from prfix import runtime_controls as rc, selected_runtime
    envelope = rc.strict_json(sys.stdin.buffer.read(rc.MAX_BYTES + 1))
    port = rc.RuntimeComponentPort.from_engine_envelope(envelope)
    port._descriptor = {**port._descriptor, 'socket': args.socket}
    started_ns = rc.time.monotonic_ns()
    original_deadline, read_end = port._inspection_deadline, []
    def inspection_deadline(*args, **kwargs):
        nonlocal started_ns
        end = original_deadline(*args, **kwargs)
        started_ns = rc.time.monotonic_ns()
        read_end.append(end)
        return end
    port._inspection_deadline = inspection_deadline
    value = envelope['input']['payload']['component']
    rc._keys(value, ('plan', 'task', 'assignment', 'call', 'inputs'))
    if args.mode == 'selected-stale-owner': port._owner = {**port._owner, 'generation': port._owner['generation'] + 1}
    if args.mode == 'selected-expired': port._caller_end_ns = 1
    original_rpc, operations = rc._rpc, []
    def rpc(descriptor, query, end):
        operations.append(query['operation'])
        if args.mode == 'selected-remap' and query['operation'] == 'inspect_selected_component_controls_v1':
            query = rc.strict_json(rc.go_json(query))
            inputs = query['component']['inputs']
            [name] = [key for key in inputs if key.startswith('supplied_') and key != 'supplied_bindings']
            inputs[name] = {'directory': '/foreign/selected-skill'}
        return original_rpc(descriptor, query, end)
    rc._rpc = rpc
    try:
        result = selected_runtime.inspect_retained(port, value['plan'], value['task'], value['assignment'], value['call'],
            original_inputs=value['inputs'], _actions_root=args.actions_root)
    except rc.RuntimeUnavailable:
        if args.mode == 'selected': raise
        expected = {'selected-expired': [], 'selected-stale-owner': ['get_current_run'],
            'selected-remap': ['get_current_run', 'get_current_source_closure_v1', 'inspect_selected_component_controls_v1'],
            'selected-final-revoked': ['get_current_run', 'get_current_source_closure_v1',
                'inspect_selected_component_controls_v1', 'get_current_run']}
        rc._require(operations == expected[args.mode])
        print(json.dumps({'kind': 'cf-retained-selected-refusal-fixture-v1', 'execution_authority': 'none',
            'injury': args.mode, 'refused': True, 'operations': operations,
            'caller_end_ns': envelope['caller_deadline']['end_ns']}, sort_keys=True))
        return
    rc._require(args.mode == 'selected' and operations == ['get_current_run', 'get_current_source_closure_v1',
                'inspect_selected_component_controls_v1', 'get_current_run'])
    evidence = rc.strict_json(result.evidence_json)
    projection = rc.strict_json(result.projection_json)
    print(json.dumps({'kind': 'cf-retained-selected-component-fixture-v1', 'execution_authority': 'none',
        'source': rc.strict_json(result.source_json), 'task': projection['task'], 'binding': projection['binding'],
        'definition_sha256': evidence['controls']['definition_sha256'], 'coordinate': evidence['coordinate'],
        'controls': evidence['controls'], 'reader': {'started_ns': started_ns,
            'finished_ns': rc.time.monotonic_ns(), 'end_ns': int(read_end[0] * 1_000_000_000),
            'caller_end_ns': envelope['caller_deadline']['end_ns'], 'cap_ns': 2_000_000_000}},
        ensure_ascii=False, sort_keys=True))


if __name__ == '__main__': main()
