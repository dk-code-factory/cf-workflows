"""Private source producer for the ordinary capsule's descriptor closure.

No public dispatch activation, engine inspection, admission or execution occurs.
The enclosing authenticated original-main capture remains a separate prerequisite.
"""
import copy
import importlib
import os
from pathlib import Path

from . import admission, derived_package, ordinary_inputs, package


def stage(staged, retained_root):
    """Retain one finite descriptor wrapper around already validated originals.

    The stable input reservation is checked before reading the mutable source.
    Missing receipts or retained bytes require restore; they are never repaired.
    """
    owned = copy.deepcopy(staged)
    admission.fields(owned, 'ordinary.resources.stage', ('root', 'capsule', 'base_manifest'))
    consumer = ordinary_inputs._consumer()
    codec = importlib.import_module(consumer.__package__ + '.ordinary_resources')
    capsule = owned['capsule']
    consumer.rc._require(type(capsule) is dict and set(capsule) == consumer._FIELDS and
        capsule['key'] == admission.digest({k:v for k,v in capsule.items() if k != 'key'}) and
        owned['base_manifest'] == capsule['base_manifest'])
    consumer.provenance(capsule['provenance'])
    source, retained = Path(owned['root']), Path(retained_root)
    consumer.rc._require(source.is_absolute() and retained.is_absolute() and
        str(source) == os.path.normpath(str(source)) and str(retained) == os.path.normpath(str(retained)) and
        source != retained and source not in retained.parents and retained not in source.parents)
    key = admission.digest({name:capsule[name] for name in
        ('input_identity', 'prepared_digest', 'provenance')})
    parent = derived_package.safe_directory(retained / 'ordinary-resource-packages')
    receipt, destination = parent / (key + '.json'), parent / key
    def result(manifest):
        return {'root':str(destination), 'capsule':copy.deepcopy(capsule), 'base_manifest':owned['base_manifest'],
                'resources_key':manifest['key'], 'execution_authority':'none', 'public_execution':'HOLD'}
    with derived_package.lock(parent / (key + '.lock')):
        if os.path.lexists(receipt):
            saved = derived_package.read(receipt)
            files = consumer.native_controls._files(destination)
            consumer.rc._require(consumer.native_controls._json(files[codec.PATH][1]) == saved and
                consumer.validate(files)[1] == capsule)
            package.check(destination)
            return result(saved)
        consumer.rc._require(not os.path.lexists(destination))
        files = consumer.native_controls._files(source)
        _, captured = consumer.validate(files)
        consumer.rc._require(captured == capsule and
            not any(name == codec.PATH or name.startswith(codec.PREFIX) for name in files))
        # This complete validated manifest, including future original helper
        # files, fixes the resources. No maintained helper-name list is used.
        manifest = {'version':1, 'kind':codec.KIND, 'execution_authority':'none',
            'capsule_key':capsule['key'], 'base_manifest':capsule['base_manifest'],
            'input_identity':capsule['input_identity'], 'provenance':copy.deepcopy(capsule['provenance']),
            'files':consumer.native_controls.records(files)}
        manifest['key'] = admission.digest(manifest)
        raw = admission.canonical(manifest)
        consumer.rc._require(len(raw) <= 1 << 20)
        changed = {**files, codec.PATH:(0o644,raw),
                   **{archived:files[name] for name,archived in codec.ORIGINALS.items()}}
        resources = sorted(set(changed) - {'plugin.yaml'})
        changed['plugin.yaml'] = files['plugin.yaml'][0], codec.descriptor(files['plugin.yaml'][1], resources)
        entries = set(changed)
        for name in changed:
            parts = name.split('/')
            entries.update('/'.join(parts[:i]) for i in range(1, len(parts)))
        consumer.rc._require(len(entries) <= 4096 and sum(len(raw) for _,raw in changed.values()) <= 32 << 20)
        # The original reader's source capture is descriptor/nofollow bound.
        # Directory modes are metadata copied only after that complete capture.
        _, directories = derived_package._files(source)
        with derived_package._tree(changed, directories, parent) as temporary:
            actual = consumer.native_controls._files(temporary)
            consumer.rc._require(consumer.validate(actual)[1] == capsule and
                codec.unwrap(actual) == files and consumer.native_controls._files(source) == files)
            package.check(temporary)
            os.rename(temporary, destination)
            derived_package.write(receipt, manifest)
        return result(manifest)
