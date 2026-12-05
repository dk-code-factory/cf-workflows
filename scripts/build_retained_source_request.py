#!/usr/bin/env python3
"""Build a disposable, source-bound CF component request; no remote operations."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
sys.dont_write_bytecode = True


def build(output):
    # These are original producer fixtures: only the remote snapshot/semantic
    # boundary is scripted. No accepted SQL or native result is inserted.
    from test_native_control_delivery import DeliveryFixture
    from test_native_control_configured_component import CONFIG
    from scripts.check_controlled_component_contract import check
    output = Path(output).absolute()
    if output.exists():
        raise ValueError('retained source component output must be new')
    fixture = DeliveryFixture('runTest')
    fixture.setUp()
    try:
        staged, app, controls, _, core, plan, result, ledger = fixture.compiled([
            {'model': 'gpt-5.4-mini', 'reasoning_effort': 'low'}, None])
        task = next(task for task in plan['tasks'] if 'native_control' in task)
        assignment, inputs, call = fixture.delivery(app, core, plan, result, ledger, task)
        package = output / 'stage'
        output.mkdir(parents=True)
        shutil.copytree(staged['root'], package)
        independent = check(package)
        sources = [{'classification': 'nonsecret', 'input': {
            'Path': path.relative_to(package).as_posix(), 'Mode': path.stat().st_mode & 0o777,
            'Data': base64.b64encode(path.read_bytes()).decode()}}
            for path in sorted(package.rglob('*')) if path.is_file()]
        sources.append({'classification': 'nonsecret', 'input': {'Path': 'workspace-agents.yml',
            'Mode': 0o644, 'Data': base64.b64encode(CONFIG).decode()}})
        request = {'schema_version': 1, 'config': 'workspace-agents.yml',
            'workspace_classification': 'nonsecret', 'workspace': '/virtual-workspace',
            'workflow': 'workflows/main.yml', 'sources': sources, 'inputs_classification': 'nonsecret',
            'inputs': {'component': {'plan': plan, 'task': task, 'assignment': assignment,
                                     'call': call, 'inputs': inputs}}, 'native_role': 'coder',
            'envelope': {'version': 1, 'secret_refs': {'github_token': 'FIXTURE_GITHUB_TOKEN_REFERENCE'}}}
        raw = (json.dumps(request, ensure_ascii=False, separators=(',', ':')) + '\n').encode()
        (output / 'request.json').write_bytes(raw)
        tracked = subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT)
        record = {'schema_version': 1, 'kind': 'cf-retained-source-component-request-v1',
            'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
            'source_dirty': bool(tracked), 'generator_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'request_sha256': hashlib.sha256(raw).hexdigest(), 'execution_authority': 'none',
            'provider_calls': 0, 'independent_contract': independent,
            'files': {path.relative_to(package).as_posix(): {'mode': path.stat().st_mode & 0o777,
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                for path in sorted(package.rglob('*')) if path.is_file()}}
        (output / 'source.json').write_text(json.dumps(record, indent=2) + '\n')
        return record
    except BaseException:
        shutil.rmtree(output, ignore_errors=True)
        raise
    finally:
        fixture.doCleanups()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    record = build(args.out)
    print(json.dumps({key: record[key] for key in ('kind', 'source_commit', 'source_dirty',
          'request_sha256', 'execution_authority', 'provider_calls')}))


if __name__ == '__main__':
    main()
