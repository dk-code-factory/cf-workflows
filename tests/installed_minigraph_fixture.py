"""Pure fixture staging for the explicitly selected installed minigraph.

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

FIXTURE = Path(__file__).parent / 'fixtures/f03c_minigraph'
PARENT = 'sha256:7b6270cb36db1c0cf3b18f091eb961e5baff8bcefd5248cad0e330a2f67a3501'
PARENT_DIGEST = 'localhost/prfix-trial-svasw3nz-tools@sha256:9947bf68492f83d3294e23c6533209bf4c9f1eeabf1d41e7dd28f01393226869'
SKILL = 'f03c-native-accept'
PR = 'https://github.com/fixture/one-leaf/pull/17'
ORIGINALS = ('helper.yml', 'group.yml', 'stage.yml', 'task.yml', 'native.yml')
REQUEST = {'pr': PR, 'logical_run': 'f03c-native-accept',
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


def service(commits):
    """All reachable service routes for the unchanged capture.GitHub."""
    prefix = 'repos/fixture/one-leaf'
    pull = prefix + '/pulls/17'
    repository = {'id': 101, 'full_name': 'fixture/one-leaf'}
    metadata = {'html_url': PR, 'number': 17, 'state': 'open', 'merged': False,
        'draft': False, 'title': 'One fixture change', 'body': 'Synthetic read-only fixture.',
        'updated_at': '2000-01-01T00:00:00Z', 'user': {'id': 1, 'login': 'fixture'},
        'head': {'sha': commits['head'], 'ref': 'fixture-change', 'repo': repository},
        'base': {'sha': commits['base'], 'ref': 'main', 'repo': repository}}
    query = ('query($owner:String!,$name:String!,$number:Int!,$cursor:String){'
        'repository(owner:$owner,name:$name){pullRequest(number:$number){'
        'reviewThreads(first:100,after:$cursor){totalCount '
        'nodes{id isResolved isOutdated comments(first:1){nodes{id databaseId}}} '
        'pageInfo{hasNextPage endCursor}}}}}')
    return {'schema_version': 1, 'fixture': 'f03c-one-leaf', 'commits': commits,
        'get': {pull: metadata, 'user': {'id': 1, 'login': 'fixture'},
            prefix + '/issues/17/comments?per_page=100&page=1': [],
            pull + '/reviews?per_page=100&page=1': [],
            pull + '/comments?per_page=100&page=1': [],
            prefix + '/git/ref/pull/17/head': {'ref': 'refs/pull/17/head',
                'object': {'type': 'commit', 'sha': commits['head']}}},
        'graphql': {'input': {'query': query, 'variables': {'owner': 'fixture',
            'name': 'one-leaf', 'number': 17, 'cursor': None}},
            'result': {'data': {'repository': {'pullRequest': {'reviewThreads': {
                'totalCount': 0, 'nodes': [], 'pageInfo': {'hasNextPage': False, 'endCursor': None}}}}}}}}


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
        'original_source': originals, 'execute_operations': ['snapshot_request', 'prepare',
            'claim', 'native_accept'], 'native_turns': 1,
        'work_seconds': 45, 'component_seconds': 60}


def check_contract():
    frozen = json.loads((FIXTURE / 'manifest.json').read_bytes())
    if identity() != frozen:
        raise ValueError('fixture or unchanged original source differs from frozen manifest')
    root = yaml.safe_load((FIXTURE / 'minigraph.yml').read_text())
    assert list(root['jobs']) == ['snapshot', 'prepare', 'stage']
    controls = root['jobs']['prepare']['with']['payload']['controls']
    assert controls['adapters'] == {'assess-scope': admission.BASELINE_ADAPTERS['assess-scope']}
    assert controls['tasks'] == ['assess-scope'] and controls['finalizers'] == controls['reviewers'] == []
    assert controls['permissions'] == {} and controls['mode'] == 'fix'
    assert root['jobs']['stage']['uses'] == 'workflows/f03c-stage.yml'
    assert root['jobs']['stage']['for-each']['items'] == '${{ needs.prepare.outputs.result.stages }}'
    stage = yaml.safe_load((FIXTURE / 'stage.yml').read_text())['jobs']['group']
    assert stage['uses'] == 'workflows/f03c-group.yml'
    assert stage['for-each']['items'] == '${{ inputs.stage.groups }}'
    group = yaml.safe_load((FIXTURE / 'group.yml').read_text())['jobs']['task']
    assert group['uses'] == 'workflows/f03c-task.yml'
    assert group['for-each']['items'] == '${{ inputs.group.tasks }}'
    assert group['with']['task'] == '${{ item.id }}'
    task = yaml.safe_load((FIXTURE / 'task.yml').read_text())['jobs']
    assert list(task) == ['claim', 'native']
    assert task['claim']['with']['operation'] == 'claim'
    assert task['claim']['with']['payload']['task'] == '${{ inputs.task }}'
    assert task['claim']['with']['payload']['turns'] == '${{ inputs.turns }}'
    assert task['native']['uses'] == 'workflows/native.yml'
    assert task['native']['if'] == '${{ needs.claim.outputs.result.invoke }}'
    for name in ('claim', 'definition', 'prompt', 'task_input'):
        assert task['native']['with'][name] == '${{ needs.claim.outputs.result.' + name + ' }}'
    assert frozen['execute_operations'] == ['snapshot_request', 'prepare', 'claim', 'native_accept']
    catalog = json.loads((Path(__file__).parent / 'pieces.json').read_bytes())['pieces']
    [piece] = [row for row in catalog if row['id'] == 'installed-native-accept-codex-four-helper']
    assert piece['timeout_seconds'] == 60 and piece['requires_engine'] is True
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
    shutil.copyfile(FIXTURE / 'minigraph.yml', target / 'f03c-minigraph.yml')
    for name in ('stage', 'group', 'task'):
        shutil.copyfile(FIXTURE / (name + '.yml'), target / ('f03c-' + name + '.yml'))
    host = destination / 'host'
    host.mkdir()
    shutil.copyfile(FIXTURE / 'host.py', host / 'main.py')
    data = admission.canonical(REQUEST)
    reference = 'requests/' + digest(data) + '.json'
    dk_pr_fix.stage_request({'state': {'namespace': str(namespace), 'request': reference,
                                      'request_document': REQUEST}})
    (host / 'fixed-input.json').write_bytes(canonical({'request_reference': reference}))
    skill = destination / 'skills/f03c-native-accept'
    skill.mkdir(parents=True)
    (skill / 'SKILL.md').write_text('---\nname: f03c-native-accept\ndescription: Internal fixed component fixture.\n---\nRun the fixed fixture.\n')
    (destination / 'plugin.yaml').write_text('schema-version: 1\nname: cf-workflows\nversion: 0.1.1\n'
        'engine-version: 0.2.15\nhosts: [codex]\nskills:\n  - name: f03c-native-accept\n'
        '    path: skills/f03c-native-accept/SKILL.md\n    workflow: workflows/f03c-minigraph.yml\n'
        '    host-dispatcher:\n      protocol-version: 1\n      entrypoint: host/main.py\n'
        '      dependencies: [host/fixed-input.json]\nresources:\n  - workflows/helpers/\n  - workflows/agents/\n')
    return destination
