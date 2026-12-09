"""Bounded selected-skill source capsule for private component qualification.

The original admitted specialization remains immutable. This creates a new
derived component with an original-deadline opt-in and independently retained
source bytes; it grants no execution or public admission authority.
"""
from . import persistence
import copy
import hashlib
import json
from pathlib import Path
import shutil

from . import admission, dk_pr_fix, skill_installation, skills

CONTRACT = 'workflows/helpers/prfix/selected_control_contract.json'
ORIGINALS = '.selected-control-originals/'


def stage(prepared, output):
    specialization = prepared['specialization']
    skill_installation.verify(specialization)
    original = Path(specialization['source_root'])
    admission.require(dk_pr_fix.verify_installation(original) == specialization['manifest']['source_closure'],
                      'selected_component', 'original source closure differs')
    base = Path(specialization['root'])
    output = Path(output)
    admission.require(not output.exists() and not output.is_symlink(), 'selected_component', 'output must be new')
    source = {name: (original / name).read_bytes() for name in
              [*specialization['manifest']['source_files'], 'closure.json']}
    files = dk_pr_fix._files(base)
    admission.require(CONTRACT not in files and not any(name.startswith(ORIGINALS) for name in files),
                      'selected_component', 'source is already controlled')
    contract = {'version': 1, 'kind': 'cf-selected-source-contract-v1', 'execution_authority': 'none',
        'admission_digest': prepared['snapshot_digest'], 'specialization': copy.deepcopy(specialization['manifest']),
        'source_files': {name: hashlib.sha256(raw).hexdigest() for name, raw in sorted(source.items())},
        'specialized_files': {name: {'mode': (base / name).stat().st_mode & 0o777, 'sha256': sha}
                              for name, sha in sorted(files.items())},
        'sessions': skills.session_plan(prepared), 'inputs': copy.deepcopy(prepared['inputs']),
        'resolved_skills': copy.deepcopy(prepared['snapshot']['resources']['skills'])}
    contract['anchor'] = admission.digest(contract)
    raw = admission.canonical(contract)
    admission.require(len(raw) <= 1 << 20, 'selected_component', 'source contract bound exceeded')
    shutil.copytree(base, output)
    try:
        for name, data in source.items():
            if (base / name).read_bytes() != data:
                target = output / ORIGINALS / 'source' / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data); target.chmod(0o644)
        for name in ('closure.json', 'workflows/helper.yml'):
            target = output / ORIGINALS / 'specialized' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((base / name).read_bytes()); target.chmod(0o644)
        graph = persistence.loads(source['skill-graph.json'])
        helper = copy.deepcopy(graph['workflows/helper.yml']['document'])
        helper['jobs']['action']['steps'][0]['caller-deadline'] = 'original-context-v1'
        native = persistence.loads((base / 'workflows/native.yml').read_bytes())
        native['step-definitions']['retained-helper']['step']['caller-deadline'] = 'original-context-v1'
        for name, document in (('workflows/helper.yml', helper), ('workflows/native.yml', native)):
            (output / name).write_bytes(skill_installation._json(document)); (output / name).chmod(0o644)
        (output / CONTRACT).write_bytes(raw); (output / CONTRACT).chmod(0o644)
        dk_pr_fix.write_closure(output)
        dk_pr_fix.verify_installation(output)
        return {'root': str(output), 'contract': admission.digest(contract), 'execution_authority': 'none'}
    except BaseException:
        shutil.rmtree(output)
        raise
