#!/usr/bin/env python3
"""Freeze original no-skill requested-effort calls; execute no native binary.

Only the remote observation is scripted. The original compiler, retained source
codec, SQLite plan and assignment/call readers produce every occurrence.
"""
import argparse
import base64
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
sys.dont_write_bytecode = True


def build(output):
    from cf_workflows import admission, ordinary_effort_component as component
    from test_native_control_delivery import DeliveryFixture
    from test_native_control_configured_component import CONFIG
    from test_dk_pr_fix import git
    fixture = DeliveryFixture('runTest')
    fixture.setUp()
    output = Path(output).absolute()
    if output.exists() or output.is_symlink():
        raise ValueError('ordinary effort packet output must be new')
    try:
        # Fix repository identity before the genuine original compiler captures it.
        for args in (('config', 'user.email', 'fixture@example.invalid'),
                     ('config', 'user.name', 'Fixture'), ('config', 'commit.gpgsign', 'false')):
            git(fixture.repo, *args)
        agents = [{'reasoning_effort': 'high'},
                  {'model': 'gpt-5.4-mini', 'reasoning_effort': 'low'}, None]
        staged, app, controls, _, core, plan, result, ledger = fixture.compiled(agents)
        tasks = [t for t in plan['tasks'] if t['kind'] == 'review']
        if len(tasks) != 3:
            raise ValueError('ordinary effort requires three original reviewer occurrences')
        rows = {}
        for label, task in zip(('high', 'low', 'sibling'), tasks):
            assignment, inputs, call = fixture.delivery(app, core, plan, result, ledger, task)
            call['prompt'] = __import__(controls.__package__ + '.initial_candidate',
                fromlist=['initial_candidate']).original_prompt(task)
            if 'native_control' in task:
                projection = controls.project_call(plan, task, assignment, call, original_inputs=inputs)
                delivery, coordinate = projection['delivery_call'], projection['prospective_component']
            else:
                delivery, coordinate = copy.deepcopy(call), {'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1}
            rows[label] = {'task': task, 'assignment': assignment, 'inputs': inputs, 'call': call,
                'delivery_call': delivery, 'component': coordinate,
                'call_sha256': core.digest(call), 'assignment_sha256': core.digest(assignment)}
        task = app._task(plan, 'finding_verification')
        assignment, inputs, call = fixture.delivery(app, core, plan, result, ledger, task)
        rows['verifier'] = {'task': task, 'assignment': assignment, 'inputs': inputs, 'call': call,
            'delivery_call': copy.deepcopy(call), 'component': {'workflow': 'workflows/native.yml', 'job': 'initial', 'step': 1},
            'call_sha256': core.digest(call), 'assignment_sha256': core.digest(assignment)}
        if any(ledger.db.execute('SELECT count(*) FROM ' + t).fetchone()[0]
               for t in ('claims', 'accepted_reports')):
            raise ValueError('packet preparation reserved application work')
        output.mkdir(parents=True)
        source = output / 'stage'
        shutil.copytree(staged['root'], source)
        bundle = output / 'repository.bundle'
        subprocess.run(['git', 'bundle', 'create', str(bundle), 'HEAD'], cwd=fixture.repo, check=True, timeout=5)
        files = controls._files(source)
        sources = [{'classification': 'nonsecret', 'input': {'Path': name, 'Mode': mode,
            'Data': base64.b64encode(raw).decode()}} for name, (mode, raw) in sorted(files.items())]
        sources.append({'classification': 'nonsecret', 'input': {'Path': 'workspace-agents.yml', 'Mode': 0o644,
            'Data': base64.b64encode(CONFIG).decode()}})
        request = {'schema_version': 1, 'config': 'workspace-agents.yml', 'workspace_classification': 'nonsecret',
            'workspace': '/virtual-workspace', 'workflow': 'workflows/main.yml', 'sources': sources,
            'inputs_classification': 'nonsecret', 'inputs': rows['high']['delivery_call'], 'native_role': 'coder',
            'envelope': {'version': 1, 'secret_refs': {'github_token': 'FIXTURE_GITHUB_TOKEN_REFERENCE'}}}
        packet = {'version': 1, 'kind': component.KIND, 'execution_authority': 'none', 'request': request,
            'source_native_sha256': hashlib.sha256(files['workflows/native.yml'][1]).hexdigest(),
            'source_manifest_key': staged['manifest']['key'], 'prepared_digest': staged['manifest']['prepared_digest'],
            'plan': plan, 'plan_reference': result['plan'], 'calls': rows,
            'repository_bundle': base64.b64encode(bundle.read_bytes()).decode(),
            'local_head': git(fixture.repo, 'rev-parse', 'HEAD'), 'local_tree': git(fixture.repo, 'rev-parse', 'HEAD^{tree}'),
            'claims': 0, 'accepted_reports': 0,
            'cf_source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
            'cf_source_dirty': bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT)),
            'semantic_assessment': 'scripted-fixture-only', 'remote_observation': 'scripted-original-compiler-snapshot'}
        component.validate_packet(packet)
        raw = admission.canonical(packet)
        if len(raw) > 16 << 20:
            raise ValueError('ordinary effort packet exceeds finite16MiB bound')
        (output / 'packet.json').write_bytes(raw)
        return {'kind': component.KIND, 'packet_sha256': hashlib.sha256(raw).hexdigest(),
                'source_native_sha256': packet['source_native_sha256'], 'execution_authority': 'none'}
    except BaseException:
        # Keep partial evidence, including a failing compiler/capture, for diagnosis.
        raise
    finally:
        fixture.doCleanups()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    print(json.dumps(build(parser.parse_args().out), sort_keys=True))
