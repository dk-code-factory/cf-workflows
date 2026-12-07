"""Immutable publication from the exact canonical original Codex proof only."""
import copy
import hashlib
import importlib
import importlib.util
import os
from pathlib import Path
import sys
import tempfile

from . import admission, derived_package, dk_pr_fix, selected_control_component, skill_installation, skills
from .selected_claim_inputs import SelectedClaimTransport, SelectedClaimInputs


def _consumer():
    name = '_cf_selected_input_source'
    if name not in sys.modules:
        helper = dk_pr_fix.INSTALL / 'workflows/helpers/prfix'
        spec = importlib.util.spec_from_file_location(name, helper / '__init__.py',
            submodule_search_locations=[str(helper)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return importlib.import_module(name + '.selected_claim_inputs')


def _original_files(transport, proof, parent):
    """Existing compiler recipe, using ONLY independently verified retained skills."""
    admitted = proof['semantic']['admitted']
    source = transport.install
    source_files = dk_pr_fix.closure_digests(source)
    if (transport.verify_installation() != proof['projection']['manifest']['source_closure_digest'] or
            derived_package._records(derived_package._files(source)[0]) != proof['projection']['manifest']['source_files']):
        raise ValueError('selected original installation changed')
    prepared = transport._selected_prepared['prepared']
    wire = {**prepared, 'profiles':{name:sorted(value) for name,value in prepared['profiles'].items()}}
    if (wire != proof['prepared'] or skills.session_plan(admitted) != proof['sessions'] or
            dk_pr_fix.prepared_projection(prepared) != proof['workflow_projection']):
        raise ValueError('selected original compiler inputs differ')
    target = Path(proof['projection']['root'])
    sessions = skills.prepared_session_plan(prepared)
    if sessions != proof['sessions']:
        raise ValueError('selected original session controls differ')
    bindings = [row for row in sessions['occurrences'] if row['skills']]
    if len(bindings) != 1:
        raise ValueError('selected input capsule supports one original selected occurrence')
    assets, inputs, metadata, names, captured = skill_installation._materialization(bindings,
        admitted['snapshot']['resources']['skills'], admitted['snapshot']['adapters'], source,
        source_files, proof['workflow_projection']['inputs'], 'workflows/main.yml')
    # The original producer revalidated the target receipt/identity. Independently
    # compare each exact recipe output and every captured skill byte below.
    for path, raw in assets.items():
        if (target/path).read_bytes() != raw:
            raise ValueError('selected original materialized graph differs: '+path)
    for path, (_, _, expected) in captured.items():
        raw = admission.read_file(target, path, 'retained selected skill')
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError('selected retained skill differs')
        assets[path] = raw
    actual_metadata = {key:{name:value[name] for name in ('binding','sha256','name','definition_digest')}
                       for key,value in proof['projection']['manifest']['bindings'].items()}
    if metadata != actual_metadata:
        raise ValueError('selected original occurrence binding differs')
    assets['plugin.yaml'] = (source/'plugin.yaml').read_bytes() + b'  - skill-inputs/\n  - specialization.json\n'
    asset_hashes = {path:hashlib.sha256(raw).hexdigest() for path,raw in assets.items()}
    source_closure = dk_pr_fix.verify_installation(source)
    key = admission.digest({'source':source_closure,'admission':admitted['snapshot_digest'],
        'entry':'workflows/main.yml','inputs':inputs,'assets':asset_hashes})
    # Keep original canonical producer's exact admitted directory inputs. These
    # are source values, never reopened by the captured helper.
    for name in names:
        inputs[name] = copy.deepcopy(proof['projection']['inputs'][name])
    if inputs != proof['projection']['inputs']:
        raise ValueError('selected original complete input values differ')
    manifest = {'schema_version':1,'kind':'supplied_skill_specialization','source_closure':source_closure,
        'key':key,'entry':'workflows/main.yml','bindings':metadata,'source_files':source_files,'assets':asset_hashes}
    files, directories = derived_package._files(source)
    files.update({path:(0o644,raw) for path,raw in assets.items()})
    files['specialization.json'] = (0o644,skill_installation._json(manifest))
    with derived_package._tree(files,directories,parent) as base:
        specialization = {'root':str(base),'source_root':str(source),'manifest':manifest}
        owned = {**copy.deepcopy(admitted),'specialization':specialization,'inputs':inputs}
        with tempfile.TemporaryDirectory(prefix='.selected-source-',dir=parent) as temporary:
            output = Path(temporary)/'source'
            selected_control_component.stage(owned,output)
            return derived_package._files(output)[0]


def stage(transport):
    """Publish once; partial loss refuses BEFORE consulting mutable inputs."""
    if type(transport) is not SelectedClaimTransport:
        raise ValueError('selected capsule requires its exact canonical producer')
    consumer = _consumer()
    identity = {'scope':copy.deepcopy(transport.context['scope']),
                'raw_request':copy.deepcopy(transport.context['request'])}
    key = admission.digest(identity)
    parent = derived_package.safe_directory(transport.retained_root/'selected-inputs')
    destination, receipt, witness = parent/key,parent/(key+'.json'),parent/(key+'.reserved')
    with derived_package.lock(parent/(key+'.lock')):
        exists = [os.path.lexists(path) for path in (receipt,witness,destination)]
        if any(exists) and not all(exists):
            raise ValueError('partial original selected input publication; restore retained evidence')
        if all(exists):
            saved = derived_package.read(receipt)
            if (derived_package.read(witness) != identity or consumer.validate_package(destination)[1] != saved or
                    saved['original']['scope'] != identity['scope'] or saved['original']['raw_request'] != identity['raw_request']):
                raise ValueError('original selected input publication differs')
            proof = transport.original_claim_inputs()
            if type(proof) is not SelectedClaimInputs or proof.document() != saved['original']:
                raise ValueError('original selected semantic evidence differs')
            return {'root':str(destination),'capsule':saved,'execution_authority':'none'}
        # The stable first-input witness precedes every mutable package/config
        # or semantic observer. An interrupted first publication is never rebuilt.
        derived_package.write(witness,identity)
        proof = transport.original_claim_inputs()
        if type(proof) is not SelectedClaimInputs:
            raise ValueError('selected capsule lacks original semantic proof')
        original = proof.document()
        if original['scope'] != identity['scope'] or original['raw_request'] != identity['raw_request']:
            raise ValueError('selected original request changed during publication')
        files = _original_files(transport,original,parent)
        contract, _ = consumer.selected_source.validate(files)
        capsule = {'version':1,'kind':'cf-selected-input-capsule-v1','execution_authority':'none',
            'input_key':key,'original':original,'source_anchor':contract['anchor'],
            'original_closure':{'mode':files['closure.json'][0],
                'sha256':hashlib.sha256(files['closure.json'][1]).hexdigest()}}
        capsule['key'] = admission.digest(capsule)
        if len(admission.canonical(capsule)) > 1<<20:
            raise ValueError('selected input capsule exceeds original bound')
        if consumer.PATH in files or consumer.ORIGINAL_CLOSURE in files:
            raise ValueError('selected capsule source collision')
        changed = {**files,consumer.PATH:(0o644,admission.canonical(capsule)),
                   consumer.ORIGINAL_CLOSURE:files['closure.json']}
        with derived_package._tree(changed,{},parent) as temporary:
            if consumer.validate_package(temporary)[1] != capsule:
                raise ValueError('selected staged original input mismatch')
            # Original producer and complete target/source checks are repeated
            # after capture. No self-rehashed capsule can substitute for this.
            if transport.original_claim_inputs().content != proof.content:
                raise ValueError('selected original evidence changed during publication')
            os.rename(temporary,destination)
            derived_package.write(receipt,capsule)
        return {'root':str(destination),'capsule':capsule,'execution_authority':'none'}
