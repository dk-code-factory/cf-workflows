#!/usr/bin/env python3
"""Local boundary fixture: real private socket, captured helpers, no container.

The engine fixture supplies the actual owned bundle directory and host socket
mapping as separate arguments. The original envelope and token stay unchanged.
This wrapper is not a public helper entry or a source-authority API.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--actions-root', type=Path, required=True)
    parser.add_argument('--socket', required=True)
    parser.add_argument('--mode', choices=('source', 'controlled'), required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.actions_root / 'helpers'))
    from prfix import controlled_runtime, native_controls, retained_source, runtime_controls as rc
    envelope = rc.strict_json(sys.stdin.buffer.read(rc.MAX_BYTES + 1))
    port = rc.RuntimeComponentPort.from_engine_envelope(envelope)
    # This maps the engine-owned host endpoint to its original mounted alias.
    # It grants no new capability; the real original token/context are retained.
    port._descriptor = {**port._descriptor, 'socket': args.socket}
    if args.mode == 'controlled':
        value = envelope['input']['payload']['component']
        rc._keys(value, ('plan', 'task', 'assignment', 'call', 'inputs'))
        evidence = controlled_runtime.inspect_retained(port, value['plan'], value['task'], value['assignment'],
            value['call'], original_inputs=value['inputs'], _actions_root=args.actions_root)
        source = rc.strict_json(evidence.source_json)
        controls = rc.strict_json(evidence.evidence_json)['controls']
        output = {'kind': 'cf-retained-controlled-component-fixture-v1', 'execution_authority': 'none',
            'source': source['authenticated_source'], 'definition_sha256': controls['definition_sha256'],
            'model': controls['effective_controls']['model'], 'effort': controls['effective_controls']['effort'],
            'turns': controls['effective_controls']['turns'], 'skill_status': controls['scoped']['skill_status']}
    else:
        end = port._inspection_deadline(require_caller=True)
        before = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, end)
        retained_source.current(before, port)
        files, mounted, association = retained_source.read(port, before, end, _actions_root=args.actions_root)
        after = rc._rpc(port._descriptor, {'operation': 'get_current_run'}, end)
        retained_source.current(after, port)
        rc._require(rc.go_json(before) == rc.go_json(after) and rc.time.monotonic() < end and
                    native_controls._files(args.actions_root) == mounted)
        output = {'kind': 'cf-retained-source-component-fixture-v1', 'execution_authority': 'none',
            'source': association, 'file_count': len(files),
            'manifest_sha256': hashlib.sha256(files['native-controls.json'][1]).hexdigest(),
            'native_sha256': hashlib.sha256(files['workflows/native.yml'][1]).hexdigest()}
    print(json.dumps(output, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
