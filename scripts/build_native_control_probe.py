#!/usr/bin/env python3
"""Build the deterministic configured-inspector fixture from clean recorded engine source."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests/fixtures/native_control_component_probe.go'
ENGINE_COMMIT = '2adef81a57d550185b9daa20971c719c81b0b1fd'
ENGINE_SOURCE_FINGERPRINT = '4be953d20110528792a159a400d8862bca25a4b7d7b7e7ea5c2611aac4d5f6e7'


def recorded_source(engine_source):
    engine_source = Path(engine_source).resolve()
    if subprocess.check_output(['git', 'status', '--porcelain'], cwd=engine_source).strip():
        raise ValueError('engine source must be clean')
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=engine_source, text=True).strip()
    if commit != ENGINE_COMMIT:
        raise ValueError('configured inspector fixture needs its qualified engine commit')
    spec = importlib.util.spec_from_file_location('_probe_engine_release_lib', engine_source / 'scripts/release_lib.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fingerprint = module.source_fingerprint(engine_source)
    if fingerprint != ENGINE_SOURCE_FINGERPRINT:
        raise ValueError('qualified engine source fingerprint differs')
    return engine_source, commit, fingerprint, module


def build(engine_source, output, go='go'):
    engine_source, commit, fingerprint, module = recorded_source(engine_source)
    output = Path(output).absolute()
    if output.exists() or output.with_name(output.name + '-build.json').exists():
        raise ValueError('probe outputs must be new')
    source_hash = hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    prefix = 'github.com/dk-code-factory/agent-workflow/internal/buildinfo.'
    flags = ' '.join('-X ' + prefix + key + '=' + value for key, value in (
        ('Commit', commit), ('SourceFingerprint', fingerprint), ('Dirty', 'false'))) + ' -X main.SourceSHA=' + source_hash
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [str(go), 'build', '-trimpath', '-ldflags', flags, '-o', str(output), str(FIXTURE)]
    started = time.monotonic()
    subprocess.run(command, cwd=engine_source, env={**os.environ, 'GOTOOLCHAIN': 'local', 'GOPROXY': 'off', 'GOSUMDB': 'off'}, check=True, timeout=180)
    if (subprocess.check_output(['git', 'status', '--porcelain'], cwd=engine_source).strip() or
            module.source_fingerprint(engine_source) != fingerprint or
            hashlib.sha256(FIXTURE.read_bytes()).hexdigest() != source_hash):
        output.unlink(missing_ok=True)
        raise ValueError('source changed while building probe')
    report = {'schema_version': 1, 'kind': 'cf-native-control-component-probe-build-v1',
              'engine_commit': commit, 'engine_source_fingerprint': fingerprint, 'engine_dirty': False,
              'fixture_sha256': source_hash, 'binary_sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
              'command': command, 'build_environment': {'GOTOOLCHAIN': 'local',
                  'GOPROXY': 'off', 'GOSUMDB': 'off'}, 'duration_seconds': time.monotonic() - started,
              'execution_authority': 'none', 'provider_calls': 0, 'runtime_qualified': False}
    output.with_name(output.name + '-build.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine-source', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--go', default='go', help='existing Go compiler matching the engine go.mod')
    args = parser.parse_args()
    print(json.dumps(build(args.engine_source, args.out, args.go), sort_keys=True))


if __name__ == '__main__':
    main()
