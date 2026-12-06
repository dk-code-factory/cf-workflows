#!/usr/bin/env python3
"""Seal an original dispatcher request before deriving its capsule source.

This deterministic component has a scripted remote PR response, and neither
provider execution nor public semantic/claim authority.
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

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
sys.dont_write_bytecode=True


def build(output):
    from cf_workflows import admission,dk_pr_fix,ordinary_inputs
    from test_dk_pr_fix import PreflightFixture,git
    from test_native_control_projection import ProjectionSource
    from test_native_control_configured_component import CONFIG
    output=Path(output).absolute()
    if output.exists() or output.is_symlink():raise ValueError('capsule component output must be new')
    fixture=PreflightFixture('runTest');fixture.setUp()
    try:
        invocation={'options':{'tasks':[{'stage':'reviews'}],'finalizers':[],
            'reviewers':[{'task':'review','agent':{'reasoning_effort':'high'}},
                {'task':'review','agent':{'model':'gpt-5.4-mini','reasoning_effort':'low'}},'review']}}
        # The original outer request exists before ANY derived capsule/source.
        outer={'version':1,'request_id':'ordinary-capsule-original-request','skill':'dk-pr-fix',
            'inputs':{'kind':'cf-workflows-admission','request':copy.deepcopy(fixture.request),
                'configuration':None,'invocation':invocation,'deployment':copy.deepcopy(fixture.deployment)}}
        original_raw=admission.canonical(outer)
        output.mkdir(parents=True)
        (output/'original-request.json').write_bytes(original_raw)
        workspace=output/'workspace'
        subprocess.run(['git','clone','-q',str(fixture.repo),str(workspace)],check=True,timeout=2)
        prepared=admission.prepare(request=outer['inputs']['request'],configuration=None,
            invocation=invocation,deployment=outer['inputs']['deployment'],roles=dk_pr_fix.role_catalog(fixture.clean),
            roots={'repository':workspace,dk_pr_fix.INSTALL_ROOT:fixture.clean})
        if prepared['preflight']!='prepared':raise ValueError('original capsule fixture preparation refused')
        base_digest=dk_pr_fix.verify_installation(fixture.clean)
        scope={'version':1,'request_id':outer['request_id'],'skill':outer['skill'],
            'request_digest':hashlib.sha256(original_raw).hexdigest(),'workspace':str(workspace),
            'original_root':str(fixture.clean),'original_digest':base_digest,
            'host_digest':hashlib.sha256(b'ordinary-capsule-explicit-test-host-v1').hexdigest()}
        staged=ordinary_inputs.stage(prepared,fixture.clean,fixture.home,original_scope=scope)
        shutil.copytree(staged['root'],output/'stage')
        capsule=staged['capsule']
        source=Path(staged['root'])
        _,_,controls,_=ProjectionSource.helpers(fixture,source)
        parser=__import__(controls.__package__+'.ordinary_inputs',fromlist=['ordinary_inputs'])
        base,checked=parser.validate_package(output/'stage')
        if checked!=capsule:raise ValueError('retained capsule changed')
        main_controls=__import__(controls.__package__+'.ordinary_main_controls',fromlist=['ordinary_main_controls'])
        snapshot={'head':git(workspace,'rev-parse','HEAD'),'local_tree':git(workspace,'rev-parse','HEAD^{tree}'),
            'paths':['AGENTS.md']}
        component={'request':capsule['request'],'controls':main_controls.expand(base,checked),'snapshot':snapshot,
            'snapshot_reference':'artifacts/'+admission.digest(capsule['request'])+'.json',
            'capsule_receipt':{key:capsule[key] for key in ('key','input_identity','base_manifest','prepared_digest',
                'request_reference','provenance')}}
        sources=[{'classification':'nonsecret','input':{'Path':name,'Mode':mode,
            'Data':base64.b64encode(raw).decode()}} for name,(mode,raw) in sorted(controls._files(output/'stage').items())]
        sources.append({'classification':'nonsecret','input':{'Path':'workspace-agents.yml','Mode':0o644,
            'Data':base64.b64encode(CONFIG).decode()}})
        request={'schema_version':1,'config':'workspace-agents.yml','workspace_classification':'nonsecret',
            'workspace':str(workspace),'workflow':'workflows/main.yml','sources':sources,
            'inputs_classification':'nonsecret','inputs':{'component':component},'native_role':'coder',
            'envelope':{'version':1,'secret_refs':{'github_token':'FIXTURE_GITHUB_TOKEN_REFERENCE'}}}
        packet={'version':1,'kind':'cf-ordinary-input-capsule-helper-packet-v1','execution_authority':'none',
            'original_request':outer,'original_request_sha256':scope['request_digest'],
            'original_scope':scope,'base_closure_sha256':hashlib.sha256(base['closure.json'][1]).hexdigest(),
            'capsule_key':capsule['key'],'request':request}
        raw=admission.canonical(packet);(output/'packet.json').write_bytes(raw)
        return {'version':1,'kind':'cf-ordinary-input-capsule-component-source-v1',
            'cf_source_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
            'cf_source_dirty':bool(subprocess.check_output(['git','status','--porcelain'],cwd=ROOT)),
            'packet_sha256':hashlib.sha256(raw).hexdigest(),'original_request_sha256':scope['request_digest'],
            'capsule_key':capsule['key'],'capsule_receipt':component['capsule_receipt'],
            'execution_authority':'none','provider_calls':0,'actual_container':False}
    except BaseException:
        # Source failures stay visible to the caller; no partial packet is used.
        raise
    finally:fixture.doCleanups()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args();print(json.dumps(build(args.out),sort_keys=True))
