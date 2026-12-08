"""Immutable publication of a canonical current initial selected proof only."""
import copy
import hashlib
import importlib
import importlib.util
import os
from pathlib import Path
import sys
import tempfile

from . import admission, derived_package, dk_pr_fix, selected_control_component, skill_installation, skills
from .selected_current_inputs import CurrentInitialSelectedTransport, CurrentInitialSelectedInputs
from .selected_input_capsule import _original_files


def _consumer():
    name = '_cf_selected_current_input_source'
    if name not in sys.modules:
        helper = dk_pr_fix.INSTALL / 'workflows/helpers/prfix'
        spec = importlib.util.spec_from_file_location(name, helper / '__init__.py',
            submodule_search_locations=[str(helper)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return importlib.import_module(name + '.selected_current_claim_inputs')


def stage(transport):
    """Publish once; partial loss refuses BEFORE consulting mutable inputs."""
    if type(transport) is not CurrentInitialSelectedTransport:
        raise ValueError('selected capsule requires its exact canonical producer')
    consumer = _consumer()
    identity = {'scope':copy.deepcopy(transport.context['scope']),
                'raw_request':copy.deepcopy(transport.context['request'])}
    key = admission.digest(identity)
    parent = derived_package.safe_directory(transport.retained_root/'selected-current-inputs')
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
            proof = transport.current_initial_inputs()
            if type(proof) is not CurrentInitialSelectedInputs or proof.document() != saved['original']:
                raise ValueError('original selected semantic evidence differs')
            return {'root':str(destination),'capsule':saved,'execution_authority':'none'}
        # The stable first-input witness precedes every mutable package/config
        # or semantic observer. An interrupted first publication is never rebuilt.
        derived_package.write(witness,identity)
        proof = transport.current_initial_inputs()
        if type(proof) is not CurrentInitialSelectedInputs:
            raise ValueError('selected capsule lacks original semantic proof')
        original = proof.document()
        if original['scope'] != identity['scope'] or original['raw_request'] != identity['raw_request']:
            raise ValueError('selected original request changed during publication')
        files = _original_files(transport,original,parent)
        contract, _ = consumer.selected_source.validate(files)
        capsule = {'version':1,'kind':'cf-selected-current-input-capsule-v1','execution_authority':'none',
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
            if transport.current_initial_inputs().content != proof.content:
                raise ValueError('selected original evidence changed during publication')
            os.rename(temporary,destination)
            derived_package.write(receipt,capsule)
        return {'root':str(destination),'capsule':capsule,'execution_authority':'none'}
