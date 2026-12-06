"""Separate E613 source-only artifact profile; no runtime permission."""
import hashlib
import json
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parent/'fixtures/issue_alternatives/f4_runtime'
PROFILE=ROOT.parent/'uncertain_absent/profile.json'


def contract():
    value=json.loads(PROFILE.read_bytes())
    fields={'version','kind','status','engine_commit','engine_source_fingerprint','common_artifacts',
        'disposition_artifacts','original_caller_seconds','piece_seconds','authenticated_read_seconds',
        'transaction_hold_seconds','controller_ready_seconds','runtime_execution_authorized',
        'public_disposal','retained_sources','fixed_fixture_sources'}
    if (type(value) is not dict or set(value)!=fields or type(value['version']) is not int or value['version']!=1 or
        value['kind']!='issue-f4-original-runtime-profile-v1' or value['status']!=('source-ready-awaiting-runtime-approval' if value['common_artifacts'] is not None and value['disposition_artifacts'] is not None else 'source-only-artifacts-missing') or
        value['engine_commit']!='e6130f84ef893bff105eed467641ff18b46e50af' or
        value['engine_source_fingerprint']!='dd287d8f114b29f004fe0724ca7c51f67b7b697adfdbd83dd067345d05f82127' or
        value['runtime_execution_authorized'] is not False or value['public_disposal']!='held-unregistered'):
        raise ValueError('original F4 runtime source hold differs')
    for key,expected in (('original_caller_seconds',180),('piece_seconds',240),
        ('authenticated_read_seconds',2),('controller_ready_seconds',30),('transaction_hold_seconds',.5)):
        if type(value[key]) is not type(expected) or value[key]!=expected:
            raise ValueError('original F4 component bounds differ')
    files={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in ROOT.iterdir()
           if p.is_file() and p.name!='profile.json'}
    if value['retained_sources']!=files:
        raise ValueError('retained original component source differs')
    fixed={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in PROFILE.parent.iterdir()
        if p.is_file() and p.name!='profile.json'}
    if value['fixed_fixture_sources']!=fixed:raise ValueError('fixed original injury source differs')
    return value

def _artifact(value):
    if (type(value) is not dict or set(value)!={'path','sha256'} or type(value['path']) is not str or
        not Path(value['path']).is_absolute() or type(value['sha256']) is not str or
        re.fullmatch('[0-9a-f]{64}',value['sha256']) is None):
        raise ValueError('fixed F4 artifact descriptor differs')
    if hashlib.sha256(Path(value['path']).read_bytes()).hexdigest()!=value['sha256']:
        raise ValueError('fixed F4 artifact bytes differ')
    return Path(value['path'])

def require_artifacts():
    value=contract();artifacts=value['common_artifacts']
    if artifacts is None:
        raise ValueError('qualified common F4 artifacts are missing; runtime remains held')
    keys={'tuple','cli','controller','controller_receipt','coordinator_verification'}
    if type(artifacts) is not dict or set(artifacts)!=keys:
        raise ValueError('fixed common F4 artifact closure differs')
    paths={key:_artifact(artifacts[key]) for key in keys}
    source=json.loads(paths['tuple'].read_bytes());receipt=json.loads(paths['controller_receipt'].read_bytes())
    expected=(value['engine_commit'],value['engine_source_fingerprint'])
    if ((source['commit'],source['source_fingerprint'])!=expected or
        (receipt['commit'],receipt['source_fingerprint'])!=expected or
        (source['version_output']['commit'],source['version_output']['source_fingerprint'])!=expected or
        source['version_output']['dirty']!='false'):
        raise ValueError('common F4 source identity differs')
    for key in ('cli','controller','controller_receipt'):
        if source['sha256'].get(str(paths[key]))!=artifacts[key]['sha256']:
            raise ValueError('common F4 tuple association differs')
    if (receipt['cli_sha256'],receipt['binary_sha256'])!=(artifacts['cli']['sha256'],artifacts['controller']['sha256']):
        raise ValueError('common F4 controller/CLI differs')
    expected_files={name:ROOT/name for name in ('controller.go','controller_test.go','bridge.go','helper.py','provider.py','reports.py','lost_ack.py')}
    expected_files['runtime_test.py']=ROOT/'original_engine.py'
    if receipt['fixture_sources']!={name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in expected_files.items()}:
        raise ValueError('common F4 producer source differs')
    version=source['version_output']['version']
    if type(version) is not str or re.fullmatch(r'\d+\.\d+\.\d+',version) is None:
        raise ValueError('actual F4 version absent')
    return value,artifacts,receipt,version


def require_disposition_artifacts():
    """Separate closed Docker controller; common AUTH is never broadened."""
    value,common,_,version=require_artifacts();artifacts=value['disposition_artifacts']
    if artifacts is None:raise ValueError('qualified separate F4 disposition controller is missing; runtime remains held')
    keys={'tuple','controller','controller_receipt','coordinator_verification'}
    if type(artifacts) is not dict or set(artifacts)!=keys:raise ValueError('separate disposition artifact closure differs')
    paths={key:_artifact(artifacts[key]) for key in keys}
    record=json.loads(paths['tuple'].read_bytes());receipt=json.loads(paths['controller_receipt'].read_bytes())
    expected=(value['engine_commit'],value['engine_source_fingerprint'])
    if record.get('kind')!='issue-f4-three-docker-controller-v1' or (record['commit'],record['source_fingerprint'])!=expected or (receipt['commit'],receipt['source_fingerprint'])!=expected:
        raise ValueError('separate controller source differs')
    common_path=Path(record['common_tuple'])
    if hashlib.sha256(common_path.read_bytes()).hexdigest()!=record['common_tuple_sha256']:
        raise ValueError('separate common tuple association differs')
    joined=json.loads(common_path.read_bytes())
    if (joined['commit'],joined['source_fingerprint'],joined['cli'])!=(*expected,common['cli']['path']):
        raise ValueError('separate/common source or CLI differs')
    for key in ('controller','controller_receipt'):
        if record['sha256'].get(str(paths[key]))!=artifacts[key]['sha256']:
            raise ValueError('separate controller tuple bytes differ')
    if (receipt['cli_sha256'],receipt['binary_sha256'])!=(common['cli']['sha256'],artifacts['controller']['sha256']):
        raise ValueError('separate controller/CLI association differs')
    expected_files={name:ROOT.parent/'f4_disposition'/name for name in ('controller.go','controller_test.go','bridge.go')}
    expected_files.update({name:ROOT/name for name in ('helper.py','provider.py','reports.py','lost_ack.py')});expected_files['runtime_test.py']=ROOT/'original_engine.py'
    if receipt['fixture_sources']!={name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in expected_files.items()}:
        raise ValueError('separate fixed producer bytes differ')
    return value,common,artifacts,receipt,version
