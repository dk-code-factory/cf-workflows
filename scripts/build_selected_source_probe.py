#!/usr/bin/env python3
"""Build the exact engine-owned selected authenticated fixture artifact."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from test_selected_authenticated_component import ENGINE_COMMIT, ENGINE_FINGERPRINT


def build(source, output, go):
    source, output = Path(source).absolute(), Path(output).absolute()
    record = output.with_name(output.name + '-build.json')
    if output.exists() or record.exists(): raise ValueError('selected probe outputs must be new')
    if subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=source, text=True).strip() != ENGINE_COMMIT or \
            subprocess.check_output(['git', 'status', '--porcelain'], cwd=source).strip():
        raise ValueError('selected probe requires the exact clean source')
    spec = importlib.util.spec_from_file_location('selected_engine_release', source / 'scripts/release_lib.py')
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    if module.source_fingerprint(source) != ENGINE_FINGERPRINT: raise ValueError('selected engine fingerprint differs')
    prefix = 'github.com/dk-code-factory/agent-workflow/internal/buildinfo.'
    flags = ' '.join('-X ' + prefix + key + '=' + value for key, value in
        (('Commit', ENGINE_COMMIT), ('SourceFingerprint', ENGINE_FINGERPRINT), ('Dirty', 'false')))
    command = [go, 'test', '-p=2', '-c', '-ldflags', flags, '-o', str(output), './pkg/workflows']
    output.parent.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    subprocess.run(command, cwd=source, env={**os.environ, 'GOTOOLCHAIN': 'local', 'GOPROXY': 'off', 'GOSUMDB': 'off'},
                   check=True, timeout=180)
    if subprocess.check_output(['git', 'status', '--porcelain'], cwd=source).strip() or \
            module.source_fingerprint(source) != ENGINE_FINGERPRINT:
        output.unlink(missing_ok=True); raise ValueError('selected source changed during build')
    result = {'kind': 'cf-selected-authenticated-probe-build-v1', 'engine_commit': ENGINE_COMMIT,
        'engine_source_fingerprint': ENGINE_FINGERPRINT, 'binary_sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
        'command': command, 'duration_seconds': time.monotonic() - start, 'provider_calls': 0,
        'actual_container': False, 'execution_authority': 'none'}
    record.write_text(json.dumps(result, indent=2) + '\n'); return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine-source', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--go', default='go')
    args = parser.parse_args()
    print(json.dumps(build(args.engine_source, args.out, args.go), sort_keys=True))
