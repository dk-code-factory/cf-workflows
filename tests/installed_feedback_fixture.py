"""Pure original public feedback-read fixture staging and frozen identities."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

from cf_workflows import admission, dk_pr_fix, package, runtime_package

FIXTURE = Path(__file__).parent / 'fixtures/f03f_feedback_read'
ENTRY = 'dk-pr-feedback-read'
WORKFLOW = 'workflows/feedback-read.yml'
REQUEST = {'pr': 'https://github.com/fixture/one-leaf/pull/17',
    'instructions': 'Read the complete fixture feedback without changing or publishing anything.',
    'authorizations': {}}
IGNORE = '.agent-workflow/\nagents.yml\nbridge/\n.fixture-observations/\n'
IMAGE_ID = 'sha256:bc4e15946941744d1c0b9020d2a3a1d2c05f54799ae272c855c5ad7db30ab2df'
IMAGE = 'localhost/cf-f03c1-one-leaf@sha256:50b3c1198284df244323235e6db4b5c7e641d0d592f68ebc673e6baf461581f0'
ENGINE = '892388848493d3b76b6b58beb7bb285e7b3100c4'
ENGINE_FINGERPRINT = 'b0141e3b4871aacea41e3991c6d75676dabc114a52b608493617095286c9d697'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def deployment():
    return {'execution': {'mode': 'container', 'runtime': 'podman', 'image': IMAGE,
                         'network': 'none', 'writable': False},
            'agents': {'native': {'provider': 'codex-app-server', 'sandbox': 'read-only',
                                 'execution': {'mode': 'local'}}}}


def public_request():
    return {'inputs': {'schema_version': 1, 'kind': 'cf-workflows-admission',
        'phase': 'run', 'request': REQUEST, 'configuration': None, 'deployment': deployment()}}


def stage(destination):
    return runtime_package.stage(destination)


def source_files():
    result = {}
    for root, prefix in ((package.ROOT, 'project/'), (Path(admission.__file__).parent, 'runtime/')):
        paths = root.rglob('*') if prefix == 'project/' else [*root.glob('*.py'), *(root / 'bootstrap').iterdir()]
        for path in sorted(paths):
            if path.is_file() and '__pycache__' not in path.parts and path.suffix not in ('.pyc', '.pyo'):
                raw = path.read_bytes()
                if prefix == 'runtime/' and path.stem in ('selected_semantic_revised', 'selected_semantic_ledger'):
                    from tests.selected_revised_rules_inverse import restore
                    raw = restore(raw, path.stem)
                result[prefix + path.relative_to(root).as_posix()] = digest(raw)
    return result


def identity():
    return {'schema_version': 1, 'entry': ENTRY, 'workflow': WORKFLOW,
        'engine': ENGINE, 'source_fingerprint': ENGINE_FINGERPRINT, 'image': IMAGE,
        'image_id': IMAGE_ID, 'work_seconds': 45, 'cleanup_seconds': 15, 'cap_seconds': 60,
        'boundaries': ['pending-reentry', 'public-canceled-restart'], 'provider_completion': False,
        'files': {p.relative_to(FIXTURE).as_posix(): digest(p.read_bytes())
            for p in sorted(FIXTURE.rglob('*')) if p.is_file() and p.name != 'manifest.json'
            and '__pycache__' not in p.parts and p.suffix not in ('.pyc', '.pyo')},
        'original_sources': source_files()}


def check_contract():
    frozen = json.loads((FIXTURE / 'manifest.json').read_bytes())
    if identity() != frozen:
        raise ValueError('public fixture or original source differs from frozen identity')
    admission.resolve_deployment(deployment())
    assert public_request()['inputs']['phase'] == 'run'
    assert public_request()['inputs']['configuration'] is None
    return frozen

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
