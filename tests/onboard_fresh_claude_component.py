"""One fixed host derivative; no command is run by source qualification."""
import json
from pathlib import Path

from tests import onboard_fresh_component as original

ROOT=Path(__file__).resolve().parents[1]
MANIFEST=ROOT/'tests/fixtures/onboard_fresh/claude-manifest.json'


def manifest():
    value=json.loads(MANIFEST.read_bytes())
    assert value['format']=='cf-fresh-claude-onboard-source-v1'
    assert value['runtime_qualified']is False
    assert value['original_consumer_head']=='78afa209b98f9ab1934b98a0bc26e15dbfb9103a'
    assert original.digest(original.FIXTURE)==value['original_manifest_sha256']
    for path,want in value['sources'].items():assert original.digest(ROOT/path)==want,path
    return value


def qualify(environment):
    value=manifest()
    assert environment.get('CF_ONBOARD_FRESH_CLAUDE_COMPONENT')=='1','fixed Claude component opt-in required'
    original.qualify(environment)
    return value


def retain_dispatch(base,result):
    """Retain actual argv/rc/stdout/stderr before original assertions, once."""
    directory=Path(base)/'original public responses';directory.mkdir(mode=0o700,exist_ok=True)
    sequence=len(list(directory.glob('*.json')))+1
    with(directory/(str(sequence).zfill(4)+'.json')).open('x')as stream:
        json.dump({'argv':result.args,'returncode':result.returncode,
            'stdout':result.stdout,'stderr':result.stderr},stream,sort_keys=True,indent=2)
        stream.write('\n')
