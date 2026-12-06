#!/usr/bin/env python3
"""Build and inspect one closed original-obligation Reply fixture image without running its transport."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import run_test_pieces as runner

PARENT_ID = 'sha256:9ef009008923fec826baa74bad5f04bc4e8e05219911fa915db4f81adb009564'
PARENT_REF = 'localhost/cf-ci-grant-current@sha256:afb25e33d4cf435c2d4e6479b935146af085bcc8858888e8c9baca2e7d6c70d7'
SOURCES = {'fake_gh.py': 'tests/fixtures/public_entry_reply_full/fake_gh.py',
           'read_transport.py': 'tests/fixtures/ci_grant/fake_gh.py',
           'contract.json': 'tests/fixtures/public_entry_reply_full/contract.json'}
NAMES = tuple(SOURCES)
TRANSPORTS = ('/fixture/bin/gh', '/usr/local/bin/gh', '/usr/bin/gh', '/bin/gh')
RECEIPT = 'public-reply-full-image.json'
FORMAT = 'original-obligation-public-reply-image-v1'
PROBE = """import hashlib,json,os,stat
paths = ['/fixture/bin/gh','/usr/local/bin/gh','/usr/bin/gh','/bin/gh',
         '/fixture/reply-full/read_transport.py','/fixture/reply-full/contract.json']
values = {}
for name in paths:
 with open(name,'rb') as stream:
  before=os.fstat(stream.fileno()); raw=stream.read(131073); after=os.fstat(stream.fileno())
 fields=('st_dev','st_ino','st_mode','st_uid','st_gid','st_nlink','st_size','st_mtime_ns','st_ctime_ns')
 if not stat.S_ISREG(before.st_mode) or before.st_size != len(raw) or any(getattr(before,k)!=getattr(after,k) for k in fields):
  raise ValueError('unstable fixture content')
 values[name]={'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),
               'mode':stat.S_IMODE(before.st_mode),'uid':before.st_uid,'gid':before.st_gid}
print(json.dumps(values,sort_keys=True,separators=(',',':')))
"""


def require(value, message):
    if not value: raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def recipe():
    return ('FROM ' + PARENT_REF + '\n' +
        ''.join('COPY --chmod=0555 fake_gh.py ' + path + '\n' for path in TRANSPORTS) +
        ''.join('COPY --chmod=0444 ' + name + ' /fixture/reply-full/' + name + '\n' for name in NAMES[1:]))


def stable(info):
    return (info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def source_files():
    result = {}
    for name in NAMES:
        path = ROOT / SOURCES[name]; info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 131072,
                'bounded original source file required')
        raw = path.read_bytes()
        require(len(raw) == info.st_size and stable(path.lstat()) == stable(info), 'fixture source changed')
        result[SOURCES[name]] = {'sha256': sha(raw), 'bytes': len(raw)}
    return result


def content_files(files):
    result = {}
    for name in NAMES:
        paths = TRANSPORTS if name == 'fake_gh.py' else ('/fixture/reply-full/' + name,)
        for path in paths:
            result[path] = {**files[SOURCES[name]], 'uid': 0, 'gid': 0,
                            'mode': 0o555 if name == 'fake_gh.py' else 0o444}
    return result


def checked(value):
    expected = {'schema_version', 'kind', 'parent', 'source_files', 'recipe_sha256', 'producer_sha256',
        'image_id', 'reference', 'image', 'podman_info', 'content_files', 'network', 'transport_executed'}
    require(type(value) is dict and set(value) == expected and type(value['schema_version']) is int
            and value['schema_version'] == 1 and value['kind'] == FORMAT, 'closed current image receipt required')
    require(value['parent'] == {'image_id': PARENT_ID, 'reference': PARENT_REF}, 'original image parent differs')
    require(value['source_files'] == source_files() and value['recipe_sha256'] == sha(recipe().encode())
            and value['producer_sha256'] == sha(Path(__file__).read_bytes()), 'current image source binding differs')
    require(value['content_files'] == content_files(value['source_files'])
            and value['network'] == 'none' and value['transport_executed'] is False,
            'current image content evidence differs')
    require(re.fullmatch(r'sha256:[0-9a-f]{64}', value['image_id']) is not None
            and re.fullmatch(r'localhost/cf-feedback-reply-full@sha256:[0-9a-f]{64}', value['reference']) is not None,
            'fixed current image identity required')
    image = value['image']; info = value['podman_info']
    require(image['Id'].removeprefix('sha256:') == value['image_id'].removeprefix('sha256:')
            and value['reference'] in image['RepoDigests'], 'actual current image identity differs')
    require(info['host']['security']['rootless'] is True and info['host']['serviceIsRemote'] is False
            and info['store']['graphDriverName'] == 'overlay' and info['store']['graphOptions'] == {},
            'local rootless image store required')
    return value


def read_receipt(path, expected_sha256):
    path = Path(path); info = path.lstat()
    require(path == path.resolve(strict=True) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) in (0o400, 0o600)
            and info.st_size <= 262144, 'private bounded current image receipt required')
    raw = path.read_bytes()
    require(stable(path.lstat()) == stable(info) and len(raw) == info.st_size and sha(raw) == expected_sha256,
            'current image receipt identity or digest differs')
    return checked(json.loads(raw))


def produce(output):
    output = Path(output).absolute()
    require(output == output.resolve() and not output.exists(), 'fresh canonical producer directory required')
    output.mkdir(mode=0o700)
    podman = shutil.which('podman'); require(podman is not None, 'rootless Podman required')
    environment = {key: os.environ[key] for key in ('PATH', 'HOME', 'XDG_RUNTIME_DIR', 'XDG_CONFIG_HOME',
        'XDG_DATA_HOME', 'TMPDIR') if key in os.environ}
    deadline = time.monotonic() + 120; counter = 0
    def command(*argv):
        nonlocal counter
        counter += 1
        with (output / ('command-%02d.stdout' % counter)).open('xb') as stdout, \
             (output / ('command-%02d.stderr' % counter)).open('xb') as stderr:
            os.fchmod(stdout.fileno(), 0o600); os.fchmod(stderr.fileno(), 0o600)
            process = subprocess.Popen([podman, *argv], env=environment, stdin=subprocess.DEVNULL,
                stdout=stdout, stderr=stderr, start_new_session=True)
            try:
                while not runner._leader_exited(process):
                    if time.monotonic() >= deadline: raise TimeoutError('original image producer deadline exhausted')
                    time.sleep(.01)
            finally: runner._stop(process)
        require(process.returncode == 0, 'bounded image command failed; retain original logs')
        raw = (output / ('command-%02d.stdout' % counter)).read_bytes()
        require(len(raw) <= 262144, 'image command output bound exceeded')
        return raw
    files = source_files(); context = output / 'context'; context.mkdir(mode=0o700)
    for name in NAMES: shutil.copyfile(ROOT / SOURCES[name], context / name)
    (context / 'Containerfile').write_text(recipe())
    parent, = json.loads(command('image', 'inspect', PARENT_REF))
    require(parent['Id'].removeprefix('sha256:') == PARENT_ID.removeprefix('sha256:'), 'original parent image differs')
    info = json.loads(command('info', '--format=json'))
    tag = 'localhost/cf-feedback-reply-full:' + sha(canonical(files))[:20]
    command('build', '--pull=never', '--network=none', '--layers=false', '--timestamp=0',
            '--iidfile', str(output / 'image-id'), '--tag', tag, str(context))
    image_id = (output / 'image-id').read_text().strip()
    image, = json.loads(command('image', 'inspect', image_id))
    reference = 'localhost/cf-feedback-reply-full@' + image['Digest']
    require(reference in image['RepoDigests'], 'built immutable image reference missing')
    content = json.loads(command('run', '--rm', '--network=none', '--read-only', '--user=0',
        '--entrypoint', '/usr/local/bin/python3', image_id, '-c', PROBE))
    require(source_files() == files, 'source changed during image production')
    value = {'schema_version': 1, 'kind': FORMAT, 'parent': {'image_id': PARENT_ID, 'reference': PARENT_REF},
        'source_files': files, 'recipe_sha256': sha(recipe().encode()),
        'producer_sha256': sha(Path(__file__).read_bytes()), 'image_id': image_id, 'reference': reference,
        'image': image, 'podman_info': info, 'content_files': content, 'network': 'none', 'transport_executed': False}
    checked(value)
    path = output / RECEIPT
    with path.open('xb') as stream:
        os.fchmod(stream.fileno(), 0o600); stream.write(canonical(value) + b'\n'); stream.flush(); os.fsync(stream.fileno())
    print(json.dumps({'receipt': str(path), 'sha256': sha(path.read_bytes()), 'image_id': image_id,
                      'reference': reference, 'content_files': len(content)}))
    return value


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    produce(args.output)
