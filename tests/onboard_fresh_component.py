"""Fixed source/provenance guards for one original fresh onboarding component."""
import hashlib
import json
import os
from pathlib import Path
import stat

FIXTURE=Path(__file__).resolve().parent/'fixtures/onboard_fresh/manifest.json'


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_manifest():
    value=json.loads(FIXTURE.read_bytes());root=Path(__file__).resolve().parents[1]
    assert value['format']=='cf-fresh-codex-onboard-source-proposal-v1'
    assert value['engine']['commit']=='a039ab9ab3115ba18822ecfed3f155339a53afff'
    assert value['engine']['source_fingerprint']=='a8d93dba9c7ed43ab06de6f76a73608aae822c4cdbb02a669fdd7b23a52f7fd3'
    assert value['engine']['version']=='0.2.20'and value['engine']['dirty']=='false'
    for name,expected in value['original_sources'].items():assert digest(root/name)==expected,name
    assert digest(FIXTURE.parent/'default-configuration.json')==value['effective_defaults_sha256']
    return value


def qualify(environment):
    """No command discovery, execution, credential lookup or runtime fallback."""
    value=source_manifest()
    assert environment.get('CF_ONBOARD_FRESH_COMPONENT')=='1','explicit component opt-in required'
    assert environment.get('CF_PLAN_ENGINE')==value['cli'],'fixed qualified CLI path required'
    for name,expected in ((value['tuple'],value['tuple_sha256']),
            (value['cli'],value['cli_sha256']),(value['cli']+'.json',value['cli_receipt_sha256']),
            (value['coordinator_receipt'],value['coordinator_receipt_sha256']),
            (value['node']['path'],value['node']['sha256'])):
        path=Path(name)
        assert path.is_absolute()and path==path.resolve()and path.is_file()
        assert digest(path)==expected,'closed component input changed: '+name
    cli=Path(value['cli']);assert stat.S_IMODE(cli.stat().st_mode)==0o555
    assert os.access(cli,os.X_OK)
    tuple_=json.loads(Path(value['tuple']).read_bytes())
    assert tuple_['version_output']==value['engine']
    assert tuple_['cli']==value['cli']and tuple_['sha256'][value['cli']]==value['cli_sha256']
    return value


def pin_staged(staged):
    """Only an owned staged descriptor/source record changes; no source pin edit."""
    from cf_workflows import runtime_package,dk_pr_fix
    staged=Path(staged);descriptor=staged/'plugin.yaml';raw=descriptor.read_text()
    assert raw.count('engine-version: 0.2.15')==1
    descriptor.write_text(raw.replace('engine-version: 0.2.15','engine-version: 0.2.20'))
    path=staged/runtime_package.MODULES/'source-installation.json';source=json.loads(path.read_bytes())
    assert source['descriptor']==raw
    source['descriptor']=descriptor.read_text()
    path.write_text(json.dumps(source,sort_keys=True,indent=2)+'\n')
    dk_pr_fix.write_closure(staged)
    return staged


def check_effective_defaults(observed, report):
    """Bind default inventory to the actual native input and returned public paths.

    This explicit original-default oracle is distinct from an absent settings
    file: effective values still exist and carry default/accumulated provenance.
    It grants no source inspection, saved configuration or provider authority.
    """
    source_manifest()
    expected=json.loads((FIXTURE.parent/'default-configuration.json').read_bytes())
    assert len(observed)==1,'one original onboarding provider record required'
    record=observed[0]
    assert record['task']['context']['configuration']==expected,'effective native default configuration differs'
    paths=[{'path':path,'status':'active'}for path in expected['paths']]
    assert len(paths)==25
    assert record['output']['configuration']==paths,'native configuration path result differs'
    assert report['configuration']==paths,'public configuration path result differs'
    return paths
