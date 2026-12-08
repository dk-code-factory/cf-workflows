"""Finite held original issue component source; never a production loader.

No artifact is currently admitted. A later reviewed metadata-only source change
must bind the qualified common F4 tuple before these component selectors run.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest
from unittest.mock import patch

from cf_workflows import dk_pr_fix, runtime_package
from tests.test_installed_dispatch_engine_runtime import read_only

ROOT=Path(__file__).resolve().parent/'fixtures/issue_alternatives/f4_runtime'
PROFILE=ROOT/'profile.json'


def contract():
    value=json.loads(PROFILE.read_bytes())
    fields={'version','kind','status','engine_commit','engine_source_fingerprint','common_artifacts',
        'disposition_artifacts','original_caller_seconds','piece_seconds','authenticated_read_seconds',
        'transaction_hold_seconds','controller_ready_seconds','runtime_execution_authorized',
        'public_disposal','retained_sources'}
    if (type(value) is not dict or set(value)!=fields or type(value['version']) is not int or value['version']!=1 or
        value['kind']!='issue-f4-original-runtime-profile-v1' or value['status']!='source-only-artifacts-missing' or
        value['engine_commit']!='9a3f89010288cf56d74e2b8ba2daa11f13f06c96' or
        value['engine_source_fingerprint']!='1e1622a22bf3b49222125ca98a8310c62d64f9408d8cc6bb90bd778425123088' or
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


def original_source():
    """Load one fixed owned fixture; no caller path or provider selection."""
    contract()
    spec=importlib.util.spec_from_file_location('issue_f4_retained_original',ROOT/'original_engine.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def compatibility(case,host):
    """Exactly the existing full exercise, with its fixed compatibility entry."""
    if host not in ('codex','claude'):
        raise ValueError('fixed original compatibility host required')
    value,artifacts,receipt,version=require_artifacts()
    original=original_source()
    fixture=original.IssueAlternativesEngine(methodName='runTest')
    def identity(cli,binary):
        if (hashlib.sha256(Path(cli).read_bytes()).hexdigest(),hashlib.sha256(Path(binary).read_bytes()).hexdigest())!=(
            artifacts['cli']['sha256'],artifacts['controller']['sha256']):
            raise ValueError('supplied F4 execution artifacts differ')
        return {key:receipt[key] for key in ('commit','source_fingerprint','fixture_sources','cli_sha256','binary_sha256')}
    def installed(self,selected):
        staged=runtime_package.stage(self.base/('F4 staged '+selected))
        descriptor=staged/'plugin.yaml';text=descriptor.read_text()
        if text.count('engine-version: 0.2.15')!=1:
            raise ValueError('original suite engine pin differs')
        descriptor.write_text(text.replace('engine-version: 0.2.15','engine-version: '+version))
        path=staged/runtime_package.MODULES/'source-installation.json';record=json.loads(path.read_bytes())
        record['descriptor']=descriptor.read_text();path.write_text(json.dumps(record,sort_keys=True,indent=2)+'\n')
        dk_pr_fix.write_closure(staged);dk_pr_fix.verify_installation(staged)
        output=self.base/('F4 built '+selected)
        result=subprocess.run([self.cli,'plugin','build','--target',selected,'--output',str(output),str(staged)],
            capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        relocated=self.base/('F4 relocated '+selected)
        shutil.copytree(output/'cf-workflows/plugins/cf-workflows',relocated);read_only(relocated)
        return relocated
    def exercise():
        case.assertEqual(fixture.cli,artifacts['cli']['path'])
        case.assertEqual(str(fixture.controller),artifacts['controller']['path'])
        fixture.exercise(host,entry='dk-alternatives-review',lost_ack=True)
    fixture.runTest=exercise
    with patch.object(original,'COMMIT',value['engine_commit']),\
         patch.object(original,'FINGERPRINT',value['engine_source_fingerprint']),\
         patch.object(original,'FIXTURES',ROOT),patch.object(original,'identity',identity),\
         patch.object(original.IssueAlternativesEngine,'installed',installed):
        result=unittest.TestResult();fixture.run(result)
    case.assertTrue(result.wasSuccessful(),repr(result.errors+result.failures))
