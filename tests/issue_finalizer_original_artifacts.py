"""Closed I3 common-AUTH artifact fit; the profile grants no runtime authority."""
import hashlib
import json
from pathlib import Path
import re
from cf_workflows import package

SOURCE=Path(__file__).resolve().parents[1]
ROOT=Path(__file__).parent/'fixtures/issue_alternatives/f4_runtime'
PROFILE=ROOT.parent/'original_finalizer/profile.json'
COMMIT='e6130f84ef893bff105eed467641ff18b46e50af'
FINGERPRINT='dd287d8f114b29f004fe0724ca7c51f67b7b697adfdbd83dd067345d05f82127'
ACTIVE='f84074c7860c5c66d92a8d8f790e6b17da3241bb70eee4bd135693c19e7d6876'
BOUNDS={'original_caller_seconds':180,'piece_seconds':240,'authenticated_read_seconds':2,
        'controller_ready_seconds':30,'dispatch_seconds':45,'plugin_build_seconds':60}
PRODUCER=('controller.go','controller_test.go','bridge.go','helper.py','provider.py','reports.py','lost_ack.py','runtime_test.py')
SOURCES = (
    'cf_workflows/workflows/dk-pr-fix/workflows/issue-alternatives-repository.yml',
    'cf_workflows/workflows/dk-pr-fix/skill-graph.json',
    'cf_workflows/workflows/dk-pr-fix/closure.json',
    'tests/issue_finalizer_source.py',
    'tests/issue_finalizer_original_artifacts.py',
    'tests/issue_finalizer_original_observer.py',
    'tests/issue_finalizer_original_runtime.py',
    'tests/unit/test_issue_finalizer_original_engine.py',
    'tests/issue_uncertain_absent_runtime.py',
    'cf_workflows/issue_assessment_recovery.py',
    'tests/issue_f4_runtime.py',
    'tests/issue_uncertain_absent_artifacts.py',
    'tests/unit/test_installed_main_engine.py',
    'tests/unit/test_installed_dispatch_engine.py',
    'cf_workflows/runtime_package.py',
    'cf_workflows/dk_pr_fix.py',
    'cf_workflows/package.py',
    'cf_workflows/recovery.py',
    'tests/integration/test_issue_finalizer_original_engine_runtime.py',
    'tests/integration/test_installed_main_engine_runtime.py',
    'tests/integration/test_installed_dispatch_engine_runtime.py',
)

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def require(value,message):
    if not value:raise ValueError(message)

def contract():
    value=json.loads(PROFILE.read_bytes())
    require(type(value)is dict and set(value)=={'version','kind','engine_commit','engine_source_fingerprint',
        'common_artifacts','source_files','producer_sources','bounds','runtime_execution_authorized',
        'public_disposal','stock_image_consumed','declared_fixture_image'},'original I3 profile fields differ')
    require(type(value['version'])is int and value['version']==1 and value['kind']=='issue-original-authored-finalizer-v1' and
        value['engine_commit']==COMMIT and value['engine_source_fingerprint']==FINGERPRINT and
        value['runtime_execution_authorized']is False and value['public_disposal']=='held-unregistered' and
        value['stock_image_consumed']is False and value['declared_fixture_image']=='ghcr.io/fixture/helper@sha256:'+'a'*64,
        'original I3 source hold differs')
    require(type(value['bounds'])is dict and value['bounds']==BOUNDS and
        all(type(value['bounds'][k])is int for k in BOUNDS),'original I3 bounds differ')
    require(type(value['source_files'])is dict and set(value['source_files'])==set(SOURCES) and
        value['source_files']=={p:sha(SOURCE/p)for p in SOURCES},'original I3 current source differs')
    require(sha(package.ROOT/'workflows/issue-alternatives-repository.yml')==ACTIVE,'original I3 authored root differs')
    expected={p:sha(ROOT/('original_engine.py'if p=='runtime_test.py'else p))for p in PRODUCER}
    require(value['producer_sources']==expected,'original I3 producer source differs')
    return value

def artifact(value):
    require(type(value)is dict and set(value)=={'path','sha256'} and type(value['path'])is str and
        Path(value['path']).is_absolute() and type(value['sha256'])is str and
        re.fullmatch('[0-9a-f]{64}',value['sha256'])is not None,'original I3 artifact descriptor differs')
    require(sha(value['path'])==value['sha256'],'original I3 artifact bytes differ')
    return Path(value['path'])

def require_artifacts():
    value=contract();items=value['common_artifacts']
    require(items is not None,'qualified original I3 common artifacts missing; runtime held')
    require(type(items)is dict and set(items)=={'six_tuple','tuple','cli','controller','controller_receipt',
        'coordinator_verification'},'original I3 artifact closure differs')
    paths={k:artifact(v)for k,v in items.items()}
    six=json.loads(paths['six_tuple'].read_bytes());source=json.loads(paths['tuple'].read_bytes())
    receipt=json.loads(paths['controller_receipt'].read_bytes());expected=(COMMIT,FINGERPRINT)
    require((six['commit'],six['source_fingerprint'])==expected and
        (source['commit'],source['source_fingerprint'])==expected and
        (receipt['commit'],receipt['source_fingerprint'])==expected and
        (source['version_output']['commit'],source['version_output']['source_fingerprint'])==expected and
        source['version_output']['dirty']=='false','original I3 artifact source identity differs')
    require((six['cli'],six['authenticated_controller'])==(str(paths['cli']),str(paths['controller'])),
        'original I3 common executable paths differ')
    for key in ('cli','controller','controller_receipt'):
        require(six['sha256'].get(str(paths[key]))==items[key]['sha256'] and
            source['sha256'].get(str(paths[key]))==items[key]['sha256'],'original I3 tuple association differs')
    require((receipt['cli_sha256'],receipt['binary_sha256'])==(items['cli']['sha256'],items['controller']['sha256']) and
        receipt['fixture_sources']==value['producer_sources'],'original I3 AUTH receipt association differs')
    version=source['version_output']['version']
    require(type(version)is str and re.fullmatch(r'\d+\.\d+\.\d+',version)is not None,'original I3 actual version missing')
    return value,items,receipt,version
