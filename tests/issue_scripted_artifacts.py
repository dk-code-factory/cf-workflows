"""Temporary SCRIPTED artifact bytes for unit tests; never engine acceptance.

These files only exercise the real closed artifact readers. They are not
executables, receipts from a build, or usable configured engine authority.
No test patches a strict reader or invokes a binary.
"""
from contextlib import contextmanager,ExitStack
import copy,hashlib,json,tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

@contextmanager
def fixture(module,*,derivative=False):
    original_parent=module.PROFILE.parent
    profile=copy.deepcopy(json.loads(module.PROFILE.read_bytes()))
    if not derivative:
        # Only the temporary UNIT profile follows current source bytes. Keep
        # its original membership so the unchanged reader still rejects gaps.
        profile['source_files']={name:sha(module.SOURCE/name)for name in profile['source_files']}
    # Deny all original retained artifact paths independently of replacement.
    # A later descriptor accidentally escaping the temp fixture must fail here,
    # even on the developer machine where the genuine binary actually exists.
    retained={Path(value['path']).absolute()for group in ('common_artifacts','disposition_artifacts')
        for value in (profile.get(group)or {}).values()}
    original_open,original_stat,original_lstat=Path.open,Path.stat,Path.lstat
    def deny(path):
        if Path(path).absolute()in retained:
            raise AssertionError('SCRIPTED unit touched retained machine artifact: '+str(path))
    def opened(path,*args,**kwargs):
        deny(path);return original_open(path,*args,**kwargs)
    def stated(path,*args,**kwargs):
        deny(path);return original_stat(path,*args,**kwargs)
    def lstated(path,*args,**kwargs):
        deny(path);return original_lstat(path,*args,**kwargs)
    with tempfile.TemporaryDirectory(prefix='SCRIPTED-issue-artifacts-')as temporary:
        root=Path(temporary)
        def emit(name,value):
            path=root/name
            path.write_bytes(value if type(value)is bytes else(json.dumps(value,sort_keys=True,indent=2)+'\n').encode())
            path.chmod(0o400)
            return {'path':str(path),'sha256':sha(path)}
        cli=emit('SCRIPTED-CLI-NOT-EXECUTABLE',b'SCRIPTED unit CLI bytes; never execute\n')
        controller=emit('SCRIPTED-AUTH-NOT-EXECUTABLE',b'SCRIPTED unit AUTH bytes; never execute\n')
        expected=(profile['engine_commit'],profile['engine_source_fingerprint'])
        if derivative:
            producer={name:sha(module.ROOT/name)for name in ('controller.go','controller_test.go','bridge.go','helper.py','provider.py','reports.py','lost_ack.py')}
            producer['runtime_test.py']=sha(module.ROOT/'original_engine.py')
        else:producer=copy.deepcopy(profile['producer_sources'])
        receipt={'commit':expected[0],'source_fingerprint':expected[1],'fixture_sources':producer,
            'cli_sha256':cli['sha256'],'binary_sha256':controller['sha256'],'compiler':{'kind':'SCRIPTED-NOT-A-COMPILER'},
            'flags':['SCRIPTED-NOT-A-BUILD'],'environment_sha256':hashlib.sha256(b'SCRIPTED').hexdigest()}
        auth_receipt=emit('SCRIPTED-AUTH-receipt.json',receipt)
        hashes={item['path']:item['sha256']for item in(cli,controller,auth_receipt)}
        record={'commit':expected[0],'source_fingerprint':expected[1],'version_output':{
            'commit':expected[0],'source_fingerprint':expected[1],'dirty':'false','version':'0.2.20'},
            'cli':cli['path'],'sha256':hashes}
        tuple_file=emit('SCRIPTED-common-tuple.json',record)
        proof=emit('SCRIPTED-root-proof.json',{'kind':'SCRIPTED-unit-only-no-build-or-runtime'})
        common={'tuple':tuple_file,'cli':cli,'controller':controller,'controller_receipt':auth_receipt,'coordinator_verification':proof}
        if not derivative:
            common['six_tuple']=emit('SCRIPTED-six-tuple.json',{**record,'authenticated_controller':controller['path']})
        profile['common_artifacts']=common
        if derivative:
            binary=emit('SCRIPTED-DERIVATIVE-NOT-EXECUTABLE',b'SCRIPTED unit derivative bytes; never execute\n')
            sources={name:sha(module.ROOT.parent/'f4_disposition'/name)for name in('controller.go','controller_test.go','bridge.go')}
            sources.update({name:sha(module.ROOT/name)for name in('helper.py','provider.py','reports.py','lost_ack.py')})
            sources['runtime_test.py']=sha(module.ROOT/'original_engine.py')
            derivative_receipt=emit('SCRIPTED-derivative-receipt.json',{**receipt,'fixture_sources':sources,'binary_sha256':binary['sha256']})
            derivative_tuple=emit('SCRIPTED-derivative-tuple.json',{'kind':'issue-f4-three-docker-controller-v1',
                'commit':expected[0],'source_fingerprint':expected[1],'common_tuple':tuple_file['path'],
                'common_tuple_sha256':tuple_file['sha256'],'sha256':{
                    binary['path']:binary['sha256'],derivative_receipt['path']:derivative_receipt['sha256']}})
            profile['disposition_artifacts']={'tuple':derivative_tuple,'controller':binary,'controller_receipt':derivative_receipt,'coordinator_verification':proof}
        profile_path=root/'SCRIPTED-profile.json';profile_path.write_text(json.dumps(profile,sort_keys=True,indent=2)+'\n')
        with ExitStack()as stack:
            stack.enter_context(patch.object(module,'PROFILE',SimpleNamespace(
                parent=original_parent,read_bytes=profile_path.read_bytes)))
            stack.enter_context(patch.object(Path,'open',opened))
            stack.enter_context(patch.object(Path,'stat',stated))
            stack.enter_context(patch.object(Path,'lstat',lstated))
            yield profile
