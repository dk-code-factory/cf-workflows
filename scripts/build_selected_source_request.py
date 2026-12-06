#!/usr/bin/env python3
"""Generate one immutable selected component packet; no provider operations."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
sys.dont_write_bytecode = True


def build(output, *, child=False, prepare=False):
    from cf_workflows import selected_control_component
    from test_selected_source import SelectedSource
    from test_selected_configured_component import SelectedConfigured
    from test_dk_pr_fix import git
    from scripts.check_selected_component_contract import check
    class SourceFixture(SelectedSource):
        fixture = SelectedConfigured.fixture
        delivery = SelectedConfigured.delivery
    output = Path(output).absolute()
    if output.exists() or output.is_symlink(): raise ValueError('selected source output must be new')
    fixture = SourceFixture('runTest'); fixture.setUp()
    try:
        for args in (('config', 'user.email', 'fixture@example.invalid'), ('config', 'user.name', 'Fixture'),
                     ('config', 'commit.gpgsign', 'false'), ('add', '.'), ('commit', '-q', '-m', 'Guidance')):
            git(fixture.repo, *args)
        children = [{'name': 'review', 'prompt': 'Inspect rules.', 'description': 'Inspect rules',
                     'resources': ['refs/rules.md']}] if child else None
        prepared, root, app, controls, core, plan, result, ledger, _, request = fixture.fixture(
            provider='claude-sdk' if child else 'codex-app-server', children=children)
        output.mkdir(parents=True)
        stage = output / 'stage'
        selected_control_component.stage(prepared, stage)
        independent = check(stage)
        import importlib
        parser = importlib.import_module(controls.__package__ + '.selected_source')
        parser.validate(controls._files(stage))
        task = next(task for task in plan['tasks'] if 'supplied_skill' in task)
        assignment, inputs, call = fixture.delivery(app, core, plan, result, ledger, task)
        original_paths = {path.relative_to(root).as_posix() for path in root.rglob('*') if path.is_file()}
        workspace = [source for source in request['sources'] if source['input']['Path'] not in original_paths]
        request['sources'] = [{'classification': 'nonsecret', 'input': {'Path': path.relative_to(stage).as_posix(),
            'Mode': path.stat().st_mode & 0o777, 'Data': base64.b64encode(path.read_bytes()).decode()}}
            for path in sorted(stage.rglob('*')) if path.is_file()] + workspace
        request['inputs'] = {key: value for key, value in request['inputs'].items() if key.startswith('supplied_')}
        request['inputs']['component'] = {'plan': plan, 'task': task, 'assignment': assignment,
                                          'call': call, 'inputs': inputs}
        if prepare:
            bundle=output/'repository.bundle'
            subprocess.run(['git','bundle','create',str(bundle),'HEAD'],cwd=fixture.repo,check=True,timeout=5)
            request['inputs']['component']['preparation']={'request':prepared['state']['request_document'],
                'controls':{key:value for key,value in prepared['inputs'].items() if key!='request' and
                    (not key.startswith('supplied_') or key=='supplied_bindings')},
                'task':task['id'],'payload':inputs['payload'],'snapshot':plan['snapshot'],
                'repository_bundle':base64.b64encode(bundle.read_bytes()).decode()}
        raw = (json.dumps(request, ensure_ascii=False, separators=(',', ':')) + '\n').encode()
        (output / 'request.json').write_bytes(raw)
        record = {'schema_version': 1, 'kind': 'cf-selected-source-component-request-v1',
            'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
            'source_dirty': bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT)),
            'request_sha256': hashlib.sha256(raw).hexdigest(),
            'generator_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'execution_authority': 'none', 'provider_calls': 0, 'required_child': child,
            'independent_contract': independent,
            'files': {path.relative_to(stage).as_posix(): {'mode': path.stat().st_mode & 0o777,
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                for path in sorted(stage.rglob('*')) if path.is_file()}}
        (output / 'source.json').write_text(json.dumps(record, indent=2) + '\n')
        return record
    except BaseException:
        shutil.rmtree(output, ignore_errors=True)
        raise
    finally: fixture.doCleanups()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--required-child', action='store_true')
    parser.add_argument('--prepare',action='store_true',help='include bounded original compiler fixture inputs')
    args = parser.parse_args()
    result = build(args.out, child=args.required_child, prepare=args.prepare)
    print(json.dumps({key: result[key] for key in ('kind', 'request_sha256', 'source_commit', 'source_dirty')}))
