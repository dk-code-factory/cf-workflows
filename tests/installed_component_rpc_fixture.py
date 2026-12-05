"""Pure staging for the fixed no-native installed helper RPC fixture.

This module never starts an engine, builds an image, or launches a container.
Its only subprocesses create an independent deterministic local Git repository.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import yaml

from cf_workflows import admission, dk_pr_fix, package

FIXTURE = Path(__file__).parent / 'fixtures/f04g2c_component_rpc'
PARENT = 'sha256:7b6270cb36db1c0cf3b18f091eb961e5baff8bcefd5248cad0e330a2f67a3501'
PARENT_DIGEST = 'localhost/prfix-trial-svasw3nz-tools@sha256:9947bf68492f83d3294e23c6533209bf4c9f1eeabf1d41e7dd28f01393226869'
SKILL = 'f04g2c-component-rpc'
PR = 'https://github.com/fixture/one-leaf/pull/17'
ORIGINALS = ('helper.yml', 'group.yml', 'task.yml', 'native.yml')
REQUEST = {'pr': PR, 'logical_run': SKILL,
           'instructions': 'Assess the single fixture source change. Do not publish or change files.',
           'authorizations': {}}
IGNORE = '.agent-workflow/\nagents.yml\nbridge/\n.fixture-observations/\n'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def seed(workspace):
    """No remote, alternates, worktree attachment, hooks or contributor config."""
    workspace = Path(workspace)
    workspace.mkdir(exist_ok=True)
    environment = {'PATH': os.defpath, 'HOME': str(workspace.parent / 'git-home'),
        'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_COUNT': '0',
        'GIT_CONFIG_PARAMETERS': '', 'GIT_TEMPLATE_DIR': '', 'LANG': 'C.UTF-8',
        'GIT_AUTHOR_NAME': 'F03c Fixture', 'GIT_AUTHOR_EMAIL': 'fixture@example.invalid',
        'GIT_COMMITTER_NAME': 'F03c Fixture', 'GIT_COMMITTER_EMAIL': 'fixture@example.invalid',
        'GIT_AUTHOR_DATE': '2000-01-01T00:00:00+0000', 'GIT_COMMITTER_DATE': '2000-01-01T00:00:00+0000'}
    def git(*args):
        return subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull,
            '-c', 'init.templateDir=', '-c', 'commit.gpgsign=false', *args],
            cwd=workspace, env=environment, check=True, capture_output=True,
            text=True, timeout=2).stdout.strip()
    git('init', '-b', 'main')
    (workspace / '.gitignore').write_text(IGNORE)
    (workspace / 'source.txt').write_text('baseline\n')
    git('add', '.gitignore', 'source.txt')
    git('commit', '-m', 'Fixture baseline')
    base = git('rev-parse', 'HEAD')
    git('switch', '-c', 'fixture-change')
    (workspace / 'source.txt').write_text('one fixture change\n')
    git('commit', '-am', 'Fixture source change')
    head = git('rev-parse', 'HEAD')
    assert git('status', '--porcelain') == ''
    assert (workspace / '.git').is_dir()
    assert not (workspace / '.git/objects/info/alternates').exists()
    return {'base': base, 'head': head, 'source_sha256': digest((workspace / 'source.txt').read_bytes())}


def identity():
    paths = sorted(path for path in FIXTURE.rglob('*') if path.is_file() and
                   path.name != 'manifest.json' and '__pycache__' not in path.parts)
    source = package.ROOT / 'workflows'
    originals = {str(path.relative_to(source)): digest(path.read_bytes())
        for path in sorted(source.rglob('*')) if path.is_file() and
        (path.name in ORIGINALS or path.is_relative_to(source / 'helpers') or
         path.is_relative_to(source / 'agents')) and '__pycache__' not in path.parts and
        path.suffix not in ('.pyc', '.pyo')}
    return {'schema_version': 1, 'fixture': SKILL, 'parent_id': PARENT,
        'parent_digest': PARENT_DIGEST,
        'files': {str(path.relative_to(FIXTURE)): digest(path.read_bytes()) for path in paths},
        'original_source': originals, 'execute_operations': ['snapshot_request', 'prepare', 'claim'], 'native_turns': 0,
        'work_seconds': 45, 'component_seconds': 60}


def check_contract():
    frozen = json.loads((FIXTURE / 'manifest.json').read_bytes())
    if identity() != frozen:
        raise ValueError('fixture or unchanged original source differs from frozen manifest')
    root = yaml.safe_load((FIXTURE / 'minigraph.yml').read_text())
    assert list(root['jobs']) == ['snapshot', 'prepare', 'stage', 'catalog']
    controls = root['jobs']['prepare']['with']['payload']['controls']
    assert controls['adapters'] == {'assess-scope': admission.BASELINE_ADAPTERS['assess-scope']}
    assert controls['tasks'] == ['assess-scope'] and controls['finalizers'] == controls['reviewers'] == []
    assert controls['assignment_contract'] == 'cf-initial-assignment-v1'
    assert controls['turns'] == 8 and controls['permissions'] == {} and controls['mode'] == 'fix'
    assert root['jobs']['stage']['uses'] == 'workflows/f04g2c-stage.yml'
    assert root['jobs']['stage']['for-each']['items'] == '${{ needs.prepare.outputs.result.stages }}'
    catalog = root['jobs']['catalog']
    assert catalog['if'] == '${{ false }}' and catalog['uses'] == 'workflows/task.yml'
    assert catalog['with'] == {'plan': '', 'task': '', 'cycle': 1, 'turns': 8}
    stage = yaml.safe_load((FIXTURE / 'stage.yml').read_text())
    assert stage['jobs']['group']['uses'] == 'workflows/f04g2c-group.yml'
    assert stage['jobs']['group']['for-each']['items'] == '${{ inputs.stage.groups }}'
    group = yaml.safe_load((FIXTURE / 'group.yml').read_text())
    assert list(group['jobs']) == ['task']
    assert group['jobs']['task']['uses'] == 'workflows/f04g2c-task.yml'
    assert group['jobs']['task']['for-each']['items'] == '${{ inputs.group.tasks }}'
    task = yaml.safe_load((FIXTURE / 'task.yml').read_text())
    assert list(task['jobs']) == ['claim', 'negative']
    assert task['jobs']['claim'] == {
        'uses': 'workflows/helper.yml', 'with': {'operation': 'claim', 'payload': {
            'plan': '${{ inputs.plan }}', 'task': '${{ inputs.task }}', 'cycle': 1,
            'turns': 8, 'publication': ''}}, 'secrets': {'github_token': '${{ secrets.github_token }}'}}
    assert task['jobs']['negative']['if'] == '${{ inputs.negative }}'
    assert task['jobs']['negative']['needs'] == 'claim'
    assert task['jobs']['negative']['uses'] == 'workflows/f04g2c-probe.yml'
    probe = yaml.safe_load((FIXTURE / 'probe.yml').read_text())
    assert list(probe['jobs']) == ['action']
    [hook] = probe['jobs']['action']['steps']
    assert hook['protocol'] == 'action-v1' and hook['effect'] == 'read_only'
    assert hook['argv'] == ['python3', '-B', '/actions/fixture_probe.py']
    assert probe['jobs']['action']['container']['files'] == ['helpers/', 'agents/', 'native.yml', 'fixture_probe.py']
    # The only runtime fixture sources containing agent/run are copied originals,
    # reachable solely behind the statically false catalog edge. Wrappers never
    # schedule a native job, spawn or message, and never accept a synthetic report.
    for name in ('minigraph.yml', 'stage.yml', 'group.yml', 'task.yml', 'probe.yml'):
        graph = yaml.safe_load((FIXTURE / name).read_text())
        for job in graph['jobs'].values():
            assert 'steps' not in job or name == 'probe.yml'
            assert job.get('uses') in (None, 'workflows/helper.yml', 'workflows/task.yml',
                'workflows/f04g2c-stage.yml', 'workflows/f04g2c-group.yml',
                'workflows/f04g2c-task.yml', 'workflows/f04g2c-probe.yml')
    return frozen


def stage(destination, namespace):
    """Stage only the fixed internal descriptor and original called sources."""
    check_contract()
    destination = Path(destination)
    destination.mkdir()
    original = package.ROOT / 'workflows'
    target = destination / 'workflows'
    target.mkdir()
    for name in ORIGINALS:
        shutil.copyfile(original / name, target / name)
    for name in ('helpers', 'agents'):
        shutil.copytree(original / name, target / name,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo'))
    for name in ('minigraph', 'stage', 'group', 'task', 'probe'):
        shutil.copyfile(FIXTURE / (name + '.yml'), target / ('f04g2c-' + name + '.yml'))
    shutil.copyfile(FIXTURE / 'probe.py', target / 'fixture_probe.py')
    host = destination / 'host'
    host.mkdir()
    shutil.copyfile(FIXTURE / 'host.py', host / 'main.py')
    data = admission.canonical(REQUEST)
    reference = 'requests/' + digest(data) + '.json'
    dk_pr_fix.stage_request({'state': {'namespace': str(namespace), 'request': reference,
                                      'request_document': REQUEST}})
    (host / 'fixed-input.json').write_bytes(canonical({'request_reference': reference}))
    skill = destination / 'skills/f04g2c-component-rpc'
    skill.mkdir(parents=True)
    (skill / 'SKILL.md').write_text('---\nname: f04g2c-component-rpc\ndescription: Internal fixed component fixture.\n---\nRun the fixed fixture.\n')
    (destination / 'plugin.yaml').write_text('schema-version: 1\nname: cf-workflows\nversion: 0.1.1\n'
        'engine-version: 0.2.15\nhosts: [codex]\nskills:\n  - name: f04g2c-component-rpc\n'
        '    path: skills/f04g2c-component-rpc/SKILL.md\n    workflow: workflows/f04g2c-minigraph.yml\n'
        '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
        '      dependencies: [host/fixed-input.json]\nresources:\n  - workflows/helpers/\n  - workflows/agents/\n')
    return destination


def probe_module():
    """Load only the fixture's parser/validators; never execute its __main__."""
    import importlib.util
    import dk_pr_fix  # Register the unchanged helper import path for pure checks.
    spec = importlib.util.spec_from_file_location('f04g2c_probe', FIXTURE / 'probe.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
