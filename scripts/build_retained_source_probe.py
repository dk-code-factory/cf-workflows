#!/usr/bin/env python3
"""Build the engine-owned deterministic authenticated CF source test artifact."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

try:
    from scripts.build_native_control_probe import recorded_source
except ModuleNotFoundError:
    from build_native_control_probe import recorded_source


def build(engine_source, output, go='go'):
    engine_source, commit, fingerprint, module = recorded_source(engine_source)
    output = Path(output).absolute()
    report_path = output.with_name(output.name + '-build.json')
    if output.exists() or report_path.exists():
        raise ValueError('probe outputs must be new')
    prefix = 'github.com/dk-code-factory/agent-workflow/internal/buildinfo.'
    flags = ' '.join('-X ' + prefix + key + '=' + value for key, value in (
        ('Commit', commit), ('SourceFingerprint', fingerprint), ('Dirty', 'false')))
    command = [str(go), 'test', '-c', '-trimpath', '-ldflags', flags,
               '-o', str(output), './pkg/workflows']
    output.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    subprocess.run(command, cwd=engine_source, env={**os.environ, 'GOTOOLCHAIN': 'local',
                   'GOPROXY': 'off', 'GOSUMDB': 'off'}, check=True, timeout=180)
    if (subprocess.check_output(['git', 'status', '--porcelain'], cwd=engine_source).strip() or
            module.source_fingerprint(engine_source) != fingerprint):
        output.unlink(missing_ok=True)
        raise ValueError('source changed while building probe')
    report = {'schema_version': 1, 'kind': 'cf-authenticated-source-component-probe-build-v1',
        'engine_commit': commit, 'engine_source_fingerprint': fingerprint, 'engine_dirty': False,
        'binary_sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
        'command': command, 'duration_seconds': time.monotonic() - started,
        'execution_authority': 'none', 'provider_calls': 0, 'runtime_qualified': False,
        'required_test': 'TestAuthenticatedRetainedSourceCFConsumer'}
    report_path.write_text(json.dumps(report, indent=2) + '\n')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine-source', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--go', default='go')
    args = parser.parse_args()
    print(json.dumps(build(args.engine_source, args.out, args.go), sort_keys=True))


if __name__ == '__main__':
    main()
