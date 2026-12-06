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
    parser.add_argument('--mode', choices=('selected',), required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.actions_root / 'helpers'))
    from prfix import runtime_controls as rc, selected_runtime
    envelope = rc.strict_json(sys.stdin.buffer.read(rc.MAX_BYTES + 1))
    port = rc.RuntimeComponentPort.from_engine_envelope(envelope)
    port._descriptor = {**port._descriptor, 'socket': args.socket}
    value = envelope['input']['payload']['component']
    rc._keys(value, ('plan', 'task', 'assignment', 'call', 'inputs'))
    result = selected_runtime.inspect_retained(port, value['plan'], value['task'], value['assignment'], value['call'],
        original_inputs=value['inputs'], _actions_root=args.actions_root)
    evidence = rc.strict_json(result.evidence_json)
    projection = rc.strict_json(result.projection_json)
    print(json.dumps({'kind': 'cf-retained-selected-component-fixture-v1', 'execution_authority': 'none',
        'source': rc.strict_json(result.source_json), 'task': projection['task'], 'binding': projection['binding'],
        'definition_sha256': evidence['controls']['definition_sha256'], 'coordinate': evidence['coordinate'],
        'controls': evidence['controls']}, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__': main()
