"""Retain exact original ordinary prepare values without execution authority."""
import copy
import hashlib
import importlib
import importlib.util
import os
from pathlib import Path
import sys

from . import admission, derived_package, dk_pr_fix


def _consumer():
    # The codec is fixed installation code, never a caller's captured module.
    name = '_cf_ordinary_input_source'
    if name not in sys.modules:
        helper = dk_pr_fix.INSTALL / 'workflows/helpers/prfix'
        spec = importlib.util.spec_from_file_location(name, helper / '__init__.py',
                                                     submodule_search_locations=[str(helper)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return importlib.import_module(name + '.ordinary_inputs')


def stage(prepared, source_root, retained_root, *, original_scope):
    """Wrap the original v2 source with one exact request/control capsule.

    This private retained source is still semantically/execution held. Reentry
    checks the originally stored bytes and never repairs missing retained data.
    original_scope belongs to the trusted dispatcher caller's existing engine
    package-identity fence; this stager cannot authenticate a caller dictionary
    or equate a local CF closure digest with the engine's package identity.
    """
    owned = copy.deepcopy(prepared)
    if (set(owned) != {'preflight', 'structural', 'semantic', 'prepared', 'prepared_digest'} or
            owned['preflight'] != 'prepared' or owned['structural'] != 'pending' or owned['semantic'] is not None):
        raise ValueError('ordinary inputs require original intact local preparation')
    record = owned['prepared']
    if admission.preparation_digest(record) != owned['prepared_digest'] or record['skills']:
        raise ValueError('ordinary input capsule requires intact no-skill preparation')
    consumer = _consumer()
    source, retained = Path(source_root), Path(retained_root)
    if (not source.is_absolute() or not retained.is_absolute() or
            str(source)!=os.path.normpath(str(source)) or str(retained)!=os.path.normpath(str(retained)) or
            source==retained or source in retained.parents or retained in source.parents):
        raise ValueError('ordinary input package paths must be canonical and separate')
    # The original engine-owned dispatcher scope is required independently of
    # the prepared values. Its original input hash is checked again against the
    # authenticated current run by the mounted consumer, never self-attested.
    scope = copy.deepcopy(original_scope)
    admission.fields(scope, 'ordinary_input_scope', ('version', 'skill', 'request_id', 'request_digest',
        'workspace', 'original_root', 'original_digest', 'host_digest'))
    if scope['original_root'] != str(source):
        raise ValueError('ordinary inputs require the original installation scope')
    workspace = scope['workspace']
    if (type(workspace) is not str or not workspace.startswith('/') or
            workspace != os.path.normpath(workspace) or '\\' in workspace or '\0' in workspace):
        raise ValueError('ordinary input workspace must be canonical and absolute')
    provenance = {key:scope[key] for key in ('version', 'skill', 'request_id', 'request_digest', 'host_digest')}
    provenance.update(purpose='workflow', source_digest=scope['original_digest'],
        workspace_digest=hashlib.sha256(workspace.encode()).hexdigest())
    consumer.provenance(provenance)
    projection = dk_pr_fix.prepared_projection(record)
    controls = copy.deepcopy(projection['inputs']); controls.pop('request')
    input_key=admission.digest({'prepared_digest':owned['prepared_digest'],
        'request':projection['request_document'],'controls':controls,'provenance':provenance})
    parent=derived_package.safe_directory(retained/'ordinary-inputs')
    receipt=parent/(input_key+'.json')
    # A stable destination is also the original input's reservation. Losing
    # only its receipt must not select a new tree after mutable source changes.
    destination=parent/input_key
    # Locate and validate the original complete retained bytes before consulting
    # a mutable installation; source removal never causes implicit restaging.
    with derived_package.lock(parent/(input_key+'.lock')):
        if os.path.lexists(receipt):
            saved=derived_package.read(receipt)
            consumer.rc._require(type(saved) is dict and set(saved)==consumer._FIELDS)
            consumer.rc._sha(saved['key'])
            consumer.rc._require(saved['key']==admission.digest({k:v for k,v in saved.items() if k!='key'}))
            if (saved['prepared_digest']!=owned['prepared_digest'] or
                    saved['request']!=projection['request_document'] or saved['controls']!=controls or
                    saved['provenance']!=provenance):
                raise ValueError('original ordinary input identity differs')
            if consumer.validate_package(destination)[1]!=saved:
                raise ValueError('original retained ordinary inputs differ')
            return {'root':str(destination),'capsule':saved,'base_manifest':saved['base_manifest']}
        if os.path.lexists(destination):
            raise ValueError('original ordinary input receipt is missing; restore retained evidence')
    base = derived_package.stage_native_controls(owned, source_root, retained_root)
    if base is None:
        raise ValueError('ordinary input capsule requires original requested controls')
    files = consumer.native_controls._files(Path(base['root']))
    manifest = consumer.native_controls._validate_v2(files)
    if any(name in files for name in (consumer.PATH, consumer.ORIGINAL_CLOSURE)) or any(
            name.startswith('.ordinary-input-originals/') for name in files):
        raise ValueError('ordinary input capsule collides with captured source')
    capsule = {'version':1, 'kind':'cf-ordinary-input-capsule-v1', 'execution_authority':'none',
        'base_manifest':manifest['key'], 'prepared_digest':owned['prepared_digest'],
        'request':projection['request_document'], 'request_reference':projection['request_reference'],
        'controls':controls, 'provenance':provenance, 'input_identity':admission.digest({'request':projection['request_document'],
                                                              'controls':controls}),
        'occurrences':copy.deepcopy(manifest['bindings']),
        'original_closure':{'mode':files['closure.json'][0],
                            'sha256':hashlib.sha256(files['closure.json'][1]).hexdigest()}}
    capsule['key'] = admission.digest(capsule)
    raw = admission.canonical(capsule)
    if len(raw) > 1 << 20:
        raise ValueError('ordinary input capsule exceeds 1MiB')
    changed = {**files, consumer.PATH:(0o644,raw), consumer.ORIGINAL_CLOSURE:files['closure.json']}
    if len(changed)>derived_package.MAX_FILES or sum(len(data) for _,data in changed.values())>derived_package.MAX_BYTES:
        raise ValueError('ordinary input source exceeds original package bounds')
    result={'root':str(destination),'capsule':capsule,'base_manifest':manifest['key']}
    with derived_package.lock(parent/(input_key+'.lock')):
        if os.path.lexists(receipt):
            if derived_package.read(receipt)!=capsule or consumer.validate_package(destination)[1]!=capsule:
                raise ValueError('original retained ordinary inputs differ')
            return result
        if os.path.lexists(destination):
            raise ValueError('unowned ordinary input package')
        with derived_package._tree(changed,{},parent) as temporary:
            if consumer.native_controls._files(Path(base['root']))!=files:
                raise ValueError('controlled source changed during ordinary input capture')
            if consumer.validate_package(temporary)[1]!=capsule:
                raise ValueError('staged original ordinary inputs differ')
            # The existing immutable rename/receipt discipline is reused. A
            # lost/missing destination is refused on reentry, never restaged.
            os.rename(temporary,destination)
            derived_package.write(receipt,capsule)
    return result
