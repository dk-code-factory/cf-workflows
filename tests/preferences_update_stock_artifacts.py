"""One fixed stock CLI binding; reading these bytes grants no runtime authority."""
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import tarfile

PROFILE = Path(__file__).resolve().parent/'fixtures/preferences_update/stock-artifacts.json'
PROFILE_RECORD = {'sha256': 'e096895a68122ab4db12edff68096f9e36601b47c4bd6a1af1b89097d07a3a6d', 'size': 4086, 'mode': 420, 'uid': 1000, 'gid': 1000, 'nlink': 1}
VERSION_FIELDS = {'version','commit','dirty','source_fingerprint','go','os','arch'}
RECEIPT_FIELDS = {'commit','source_fingerprint','compiler','flags','environment_sha256',
                  'binary_sha256','producer_commit','producer_sha256','archive_verified_before_after'}
ROLES = {'cli','receipt','tuple','source_archive','source_inventory','output_packet',
         'output_verification','independent_review','common_returncode','completed'}


def _json(raw):
    def pairs(values):
        result={}
        for key,value in values:
            assert key not in result,'duplicate artifact field'
            result[key]=value
        return result
    return json.loads(raw,object_pairs_hook=pairs)


def _read(record):
    assert set(record)=={'path','sha256','size','mode','uid','gid','nlink'}
    path=Path(record['path'])
    assert path.is_absolute() and path==path.resolve() and str(path)==record['path']
    assert type(record['size']) is int and 0<=record['size']<=128<<20
    for field in ('mode','uid','gid','nlink'):assert type(record[field]) is int
    assert record['nlink']==1
    def coordinate(value):
        return (value.st_dev,value.st_ino,value.st_mode,value.st_uid,value.st_gid,
                value.st_nlink,value.st_size,value.st_mtime_ns,value.st_ctime_ns)
    descriptor=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(descriptor,'rb') as stream:
        before=os.fstat(stream.fileno())
        assert stat.S_ISREG(before.st_mode)
        assert (stat.S_IMODE(before.st_mode),before.st_uid,before.st_gid,before.st_nlink,before.st_size)==tuple(
            record[field] for field in ('mode','uid','gid','nlink','size')),'artifact physical identity differs'
        raw=stream.read(record['size']+1)
        assert coordinate(before)==coordinate(os.fstat(stream.fileno()))==coordinate(path.lstat()),'artifact changed'
    assert len(raw)==record['size'] and hashlib.sha256(raw).hexdigest()==record['sha256'],'artifact bytes differ'
    return raw


def profile():
    return _json(_read({'path':str(PROFILE),**PROFILE_RECORD}))


def qualified_inputs(environment):
    """Read-only qualification for this component, with no subprocess or discovery."""
    value=profile()
    assert set(value)=={'format','engine','inputs','source','runtime_approved','runtime_qualified','release_qualified'}
    assert value['format']=='cf-preferences-update-stock-binding-v1'
    assert value['runtime_approved'] is value['runtime_qualified'] is value['release_qualified'] is False
    engine=value['engine'];assert set(engine)==VERSION_FIELDS and all(type(v) is str for v in engine.values())
    assert engine['version']=='0.2.20' and engine['dirty']=='false' and engine['go']=='go1.27.3'
    assert engine['os']=='linux' and engine['arch']=='amd64'
    inputs=value['inputs'];assert set(inputs)==ROLES
    assert environment.get('CF_PREFERENCES_UPDATE_STOCK_COMPONENT')=='1','explicit original component required'
    assert environment.get('CF_PLAN_ENGINE')==inputs['cli']['path'],'fixed stock CLI required'
    raw={name:_read(record) for name,record in inputs.items()}
    binary=raw['cli'];assert inputs['cli']['mode']==0o555
    assert len(binary)>=64 and binary[:6]==b'\x7fELF\x02\x01' and struct.unpack_from('<H',binary,18)[0]==62
    offset=struct.unpack_from('<Q',binary,32)[0]
    width,count=struct.unpack_from('<HH',binary,54)
    assert width>=56 and count>0 and offset+width*count<=len(binary)
    assert all(struct.unpack_from('<I',binary,offset+index*width)[0]!=3 for index in range(count)), 'dynamic CLI refused'
    receipt=_json(raw['receipt']);assert set(receipt)==RECEIPT_FIELDS
    assert receipt['commit']==engine['commit'] and receipt['source_fingerprint']==engine['source_fingerprint']
    assert receipt['binary_sha256']==inputs['cli']['sha256'] and receipt['archive_verified_before_after'] is True
    compiler=receipt['compiler'];assert set(compiler)=={'settings','tools'}
    assert compiler['settings']['GOVERSION']==engine['go']
    assert set(compiler['tools'])=={'go','compile','link'}
    metadata='github.com/dk-code-factory/agent-workflow/internal/buildinfo.'
    assert receipt['flags']==f'-X {metadata}Commit={engine["commit"]} -X {metadata}Dirty=false -X {metadata}SourceFingerprint={engine["source_fingerprint"]}'
    tuple_=_json(raw['tuple'])
    assert tuple_['format']=='cf-f4-common-six-artifact-tuple-v1'
    assert tuple_['cli']==inputs['cli']['path'] and tuple_['commit']==engine['commit']
    assert tuple_['source_fingerprint']==engine['source_fingerprint'] and tuple_['same_frozen_archive_all_six'] is True
    assert tuple_['runtime_authorized'] is tuple_['release_qualified'] is False
    assert tuple_['sha256'][inputs['cli']['path']]==inputs['cli']['sha256']
    assert tuple_['sha256'][inputs['receipt']['path']]==inputs['receipt']['sha256']
    source=value['source'];assert set(source)=={'commit','tree','fingerprint','archive_sha256','inventory_sha256','files'}
    assert source['commit']==engine['commit'] and source['fingerprint']==engine['source_fingerprint']
    assert source['archive_sha256']==inputs['source_archive']['sha256']
    assert source['inventory_sha256']==inputs['source_inventory']['sha256']
    inventory = _json(raw['source_inventory'])
    assert type(inventory) is dict and len(inventory) == source['files']
    with tarfile.open(fileobj=io.BytesIO(raw['source_archive']), mode='r:') as archive:
        entries = archive.getmembers()
        assert len({member.name for member in entries}) == len(entries)
        members = [member for member in entries if member.isfile()]
        assert {member.name for member in members} == set(inventory)
        directories = {str(parent) for name in inventory for parent in Path(name).parents if str(parent) != '.'}
        assert {member.name for member in entries if member.isdir()} == directories
        assert all(member.isfile() or member.isdir() for member in entries)
        # The exact authenticated producer archive uses canonical root headers;
        # live source ownership remains in its separately authenticated inventory.
        assert all(member.uid == 0 and member.gid == 0 for member in entries)
        for member in members:
            row = inventory[member.name]
            relative = Path(member.name)
            assert not relative.is_absolute() and relative.as_posix() == member.name
            assert all(part not in ('.', '..', '.git') for part in relative.parts)
            assert member.isfile() and member.mode == row['mode'] and member.size == row['size']
            assert row['nlink'] == 1
            assert hashlib.sha256(archive.extractfile(member).read()).hexdigest() == row['sha256']
    packet=_json(raw['output_packet'])
    assert packet['format']=='cf-current-common-six-built-output-packet-v1' and packet['compile_completed'] is True
    assert packet['runtime_authorized'] is packet['release_qualified'] is packet['consumer_qualification'] is False
    for key,expected in (('commit',source['commit']),('tree',source['tree']),('fingerprint',source['fingerprint']),('files',source['files'])):
        assert packet['source'][key]==expected,'source provenance differs'
    for role,field in (('source_archive','archive'),('source_inventory','inventory')):
        assert packet['source'][field]['path']==inputs[role]['path']
        assert packet['source'][field]['sha256']==inputs[role]['sha256']
    assert packet['tuple']['path']==inputs['tuple']['path'] and packet['tuple']['sha256']==inputs['tuple']['sha256']
    assert packet['actual_artifact_sha256'][inputs['cli']['path']]==inputs['cli']['sha256']
    assert packet['files']['verification.json']['sha256']==inputs['output_verification']['sha256']
    proof=_json(raw['output_verification'])
    common=[stage for stage in proof['stages'] if stage['name']=='common']
    assert len(common)==1 and common[0]['receipt']['path']==inputs['common_returncode']['path']
    assert common[0]['receipt']['sha256']==inputs['common_returncode']['sha256']
    result=_json(raw['common_returncode'])
    assert result==common[0]['value'] and type(result['returncode']) is int and result['returncode']==0
    assert result['timed_out'] is False and result['cleanup']==[] and result['timeout_seconds']==2460
    completed=_json(raw['completed'])
    assert completed['compilation_only'] is True and completed['runtime_authorized'] is False
    assert completed['source']==engine['commit'] and completed['six_tuple_sha256']==inputs['tuple']['sha256']
    review=_json(raw['independent_review'])
    assert review['format']=='support-current-common-six-actual-output-review-v1'
    assert type(review['finding_count']) is int and review['finding_count']==0 and review['findings']==[]
    assert review['release_or_runtime_authority'] is False
    assert review['packet_sha256']==inputs['output_packet']['sha256'] and review['tuple_sha256']==inputs['tuple']['sha256']
    assert review['source_commit']==engine['commit'] and review['source_fingerprint']==engine['source_fingerprint']
    assert review['artifact_sha256'][inputs['cli']['path']]==inputs['cli']['sha256']
    assert profile()==value,'stock binding profile changed during qualification'
    for name,record in inputs.items():
        assert _read(record)==raw[name],'stock input changed during qualification'
    return {'engine':engine,'cli':inputs['cli']['path'],'tuple':inputs['tuple']['path'],
            'receipt':inputs['receipt']['path'],'source':source,'runtime_approved':False}
