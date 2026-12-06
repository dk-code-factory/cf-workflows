"""Finite descriptor wrapper for a complete ordinary capsule, never authority.

The original descriptor and closure are restored before either strict inner
validator runs. Resource declarations are derived from that complete inventory;
they do not select a workflow or confer permission to execute it.
"""
import hashlib
import json
import re

from . import native_controls, runtime_controls as rc
from .core import digest

PATH = 'workflows/helpers/prfix/ordinary_resources.json'
PREFIX = '.ordinary-resource-originals/'
ORIGINALS = {name: PREFIX + name for name in ('plugin.yaml', 'closure.json')}
CAPSULE = 'workflows/helpers/prfix/ordinary_input_capsule.json'
KIND = 'cf-ordinary-descriptor-resources-v1'


def _require(value):
    if not value:
        raise ValueError('ordinary descriptor resources differ')


def descriptor(original, paths):
    """Append literal resources to the existing authored/generated block list.

    Only this suite's block descriptor is supported. All original bytes and
    their order remain intact, including host dispatcher and skill bindings.
    No YAML interpretation, hidden-directory scan or caller path is introduced.
    """
    _require(type(original) is bytes and len(original) <= 1 << 20 and original.endswith(b'\n'))
    lines = original.decode('utf-8').splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line == 'resources:\n']
    _require(len(starts) == 1)
    start = starts[0] + 1
    end = next((i for i in range(start, len(lines))
                if lines[i].strip() and not lines[i].startswith((' ', '#', '\n'))), len(lines))
    indent = None
    for line in lines[start:end]:
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        match = re.fullmatch(r'(  |    )- (.+)\n', line)
        _require(match is not None and indent in (None, match[1]))
        indent = match[1]
    _require(indent is not None and type(paths) is list and paths == sorted(set(paths)))
    for name in paths:
        _require(rc._local_ref(name) and '${{' not in name and len(name.encode()) <= 4096)
    additions = [indent + '- ' + json.dumps(name, ensure_ascii=False) + '\n' for name in paths]
    raw = ''.join(lines[:end] + additions + lines[end:]).encode('utf-8')
    _require(len(raw) <= 1 << 20)
    return raw


def unwrap(files):
    """Return the exact original capsule inventory or refuse a partial wrapper.

    This codec validates bytes only. The caller must run the original capsule
    and strict v2 validators and authenticate their source/current owner.
    """
    reserved = {name for name in files if name == PATH or name.startswith(PREFIX)}
    if not reserved:
        return files
    _require(reserved == {PATH, *ORIGINALS.values()} and files[PATH][0] == 0o644)
    manifest = native_controls._json(files[PATH][1])
    rc._keys(manifest, ('version', 'kind', 'execution_authority', 'capsule_key',
                       'base_manifest', 'input_identity', 'provenance', 'files', 'key'))
    _require(type(manifest['version']) is int and manifest['version'] == 1 and
             manifest['kind'] == KIND and manifest['execution_authority'] == 'none' and
             manifest['key'] == digest({k:v for k,v in manifest.items() if k != 'key'}))
    records = manifest['files']
    _require(type(records) is dict and 0 < len(records) <= 4096 and
             set(files) == set(records) | reserved and not set(records) & reserved)
    base = {name:row for name,row in files.items() if name not in reserved}
    for name, archived in ORIGINALS.items():
        base[name] = files[archived]
    _require(native_controls.records(base) == records and
             sum(len(raw) for _,raw in files.values()) <= 32 << 20)
    for name in records:
        _require(rc._local_ref(name) and '${{' not in name and len(name.encode()) <= 4096)
    capsule = native_controls._json(base[CAPSULE][1])
    _require(all(manifest[key] == capsule[key] for key in
                 ('base_manifest', 'input_identity', 'provenance')) and manifest['capsule_key'] == capsule['key'])
    resources = sorted((set(base) | reserved) - {'plugin.yaml'})
    _require(files['plugin.yaml'] == (base['plugin.yaml'][0], descriptor(base['plugin.yaml'][1], resources)))
    original = native_controls._json(base['closure.json'][1])
    closure = native_controls._json(files['closure.json'][1])
    _require(files['closure.json'][0] == base['closure.json'][0] and
             closure == {**original, 'files':{name:hashlib.sha256(raw).hexdigest()
                 for name,(_,raw) in files.items() if name != 'closure.json'}})
    return base
