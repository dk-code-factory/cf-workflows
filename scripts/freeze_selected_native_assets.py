#!/usr/bin/env python3
"""Freeze the finite b31 stock Codex packages and existing offline SDK closure.

Only the two immutable tarball URLs/SRIs in the exact engine lock are fetched.
No installer, lifecycle script, native executable, login or provider is invoked.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import urllib.request

ENGINE='b31c75855c24af950fad5a962b643a348f7dec89'
PACKAGES=('node_modules/@openai/codex','node_modules/@openai/codex-linux-x64')


def sha(path):
    h=hashlib.sha256()
    with path.open('rb')as stream:
        while data:=stream.read(1<<20):h.update(data)
    return h.hexdigest()


def write(path,value):
    path.write_text(json.dumps(value,indent=2)+'\n');return sha(path)


def freeze(sdk_receipt,engine_source,output):
    sdk_receipt,engine_source,output=map(lambda p:Path(p).absolute(),(sdk_receipt,engine_source,output))
    if output.exists():raise ValueError('asset output must be new')
    sdk=json.loads(sdk_receipt.read_bytes());sdk_root=Path(sdk['root'])
    if sdk['kind']!='cf-selected-sdk-frozen-offline-closure-v1'or not sdk['closure_read_only']:
        raise ValueError('requires separately verified read-only SDK closure')
    for row in sdk['files']:
        p=sdk_root/row['path']
        if p.is_symlink()or sha(p)!=row['sha256']or p.stat().st_size!=row['size']or p.stat().st_mode&0o777!=row['mode']:
            raise ValueError('frozen SDK bytes or modes changed: '+row['path'])
    for row in sdk['links']:
        p=sdk_root/row['path']
        if not p.is_symlink()or os.readlink(p)!=row['target']or not p.resolve().is_relative_to(sdk_root):
            raise ValueError('frozen SDK link changed')
    source={name:subprocess.check_output(['git','show',ENGINE+':images/codex/'+name],cwd=engine_source)
            for name in ('package-lock.json','package.json')}
    lock=json.loads(source['package-lock.json'])
    if lock['packages'][PACKAGES[0]]['version']!='0.172.0'or lock['packages'][PACKAGES[1]]['version']!='0.172.0-linux-x64':
        raise ValueError('requires exact stock Codex0.172.0 linux-x64')
    rows=[]
    for name in PACKAGES:
        row=lock['packages'][name];url=row['resolved']
        if not url.startswith('https://registry.npmjs.org/@openai/codex/-/codex-0.172.0')or not url.endswith('.tgz')or not row['integrity'].startswith('sha512-'):
            raise ValueError('immutable dependency URL/SRI differs')
        digest=base64.b64decode(row['integrity'][7:],validate=True)
        if len(digest)!=64:raise ValueError('invalid SRI')
        old=Path('/home/dkropachev/.npm/_cacache/content-v2/sha512')/digest.hex()[:2]/digest.hex()[2:4]/digest.hex()[4:]
        rows.append({'package':name,'version':row['version'],'resolved':url,'integrity':row['integrity'],
                     'offline_cache_path':str(old),'offline_cache_present':old.exists()})
    output.mkdir(mode=0o700,parents=True)
    receipt={'kind':'cf-selected-native-dependency-fetch-inputs-v1','engine_source':ENGINE,
        'script_sha256':sha(Path(__file__)),'lock_sha256':hashlib.sha256(source['package-lock.json']).hexdigest(),
        'sdk_receipt_sha256':sha(sdk_receipt),'packages':rows,'provider_calls':0,'native_consumer_executed':False}
    # Freeze request inputs BEFORE any retrieval. A failed download leaves this
    # record plus partial bytes, never a completed asset manifest.
    fetch_sha=write(output/'fetch-inputs.json',receipt)
    root=output/'codex';root.mkdir();cache=output/'cache';cache.mkdir()
    for name,data in source.items():(root/name).write_bytes(data)
    files=[]
    for index,row in enumerate(rows):
        archive=cache/(str(index)+'.tgz');expected=base64.b64decode(row['integrity'][7:]);sri=hashlib.sha512();total=0
        request=urllib.request.Request(row['resolved'],headers={'User-Agent':'cf-workflows-locked-dependency-preparation'})
        # Redirects are refused: only the frozen exact immutable URL is allowed.
        class ExactURL(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):raise ValueError('dependency redirect refused')
        with urllib.request.build_opener(ExactURL).open(request,timeout=30)as response,archive.open('xb')as stream:
            while data:=response.read(1<<20):
                total+=len(data)
                if total>512<<20:raise ValueError('locked archive exceeds512MiB')
                sri.update(data);stream.write(data)
        if sri.digest()!=expected:raise ValueError('locked archive SRI differs')
        package=root/row['package'];package.mkdir(parents=True);expected_files=set()
        with tarfile.open(archive,'r:gz')as tar:
            for member in tar:
                rel=PurePosixPath(member.name)
                if rel.is_absolute()or '..'in rel.parts or not rel.parts or rel.parts[0]!='package':raise ValueError('tar path escapes package')
                if member.isdir():continue
                if not member.isfile():raise ValueError('locked tar has unsupported nonregular entry')
                rel=PurePosixPath(*rel.parts[1:]);target=package/str(rel)
                if str(rel)in expected_files:raise ValueError('duplicate tar file')
                expected_files.add(str(rel));target.parent.mkdir(parents=True,exist_ok=True)
                with tar.extractfile(member)as source_stream,target.open('xb')as target_stream:
                    while data:=source_stream.read(1<<20):target_stream.write(data)
                if target.stat().st_size!=member.size:raise ValueError('extracted size differs')
                target.chmod(0o555 if member.mode&0o111 else 0o444)
                files.append({'path':target.relative_to(root).as_posix(),'size':member.size,'mode':target.stat().st_mode&0o777,'sha256':sha(target)})
        installed=json.loads((package/'package.json').read_bytes())
        if installed['version']!=row['version']:raise ValueError('package version differs from lock')
        actual={p.relative_to(package).as_posix()for p in package.rglob('*')if p.is_file()}
        if actual!=expected_files:raise ValueError('installed inventory differs from verified archive')
        row.update({'archive':str(archive),'archive_sha256':sha(archive),'archive_bytes':total,'sri_verified':True,'installed_files':len(actual)})
    for name in source:
        p=root/name;p.chmod(0o444);files.append({'path':name,'size':p.stat().st_size,'mode':0o444,'sha256':sha(p)})
    directories=sorted((p for p in root.rglob('*')if p.is_dir()),key=lambda p:len(p.parts),reverse=True)
    for p in directories:p.chmod(0o555)
    root.chmod(0o555)
    native='node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/bin/codex'
    result={'version':1,'kind':'cf-selected-native-assets-v1','engine_source':ENGINE,'fetch_inputs_sha256':fetch_sha,
        'sdk_receipt':str(sdk_receipt),'sdk_receipt_sha256':sha(sdk_receipt),'sdk_root':str(sdk_root),
        'sdk_engine_source':sdk['engine_source'],'node':sdk['node'],'codex_root':str(root),'codex_binary':str(root/native),
        'codex_files':sorted(files,key=lambda r:r['path']),'packages':rows,'lock_sri_verified':True,
        'provider_calls':0,'native_consumer_executed':False,'closure_read_only':True}
    path=output/'assets.json';return {'path':str(path),'sha256':write(path,result)}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('sdk-receipt','engine-source','out'):parser.add_argument('--'+name,type=Path,required=True)
    a=parser.parse_args();print(json.dumps(freeze(a.sdk_receipt,a.engine_source,a.out),sort_keys=True))
