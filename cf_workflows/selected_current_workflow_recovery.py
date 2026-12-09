"""Read-only retention of the fixed current selected public workflow namespace.

Original paths are association data during archive verification, never IO
targets. Retention grants no start, semantic replacement or source repair.
"""
import os
from pathlib import Path

from . import admission, derived_package, installed_recovery
from . import selected_current_workflow_state as state


def _witness(value, root, scope):
    admission.fields(value, 'selected_public_recovery', ('scope', 'raw_request'))
    stored = installed_recovery.scope(value['scope'])
    state.require(stored['skill'] == 'dk-pr-fix' and stored == scope
        and installed_recovery.request_key(stored) == root.name,
        'selected public recovery belongs to another original request')
    context = {'skill': 'dk-pr-fix', 'scope': stored, 'request': value['raw_request']}
    state.require(state.witness(context) == value, 'selected public recovery witness differs')
    return context


def audit(root, scope, *, archive=False):
    """Verify complete captures; retain first-write/missing-tree uncertainty."""
    directory = root / state.DIRECTORY
    capsule_directory = root / 'selected-current-inputs'
    if not any(os.path.lexists(p) for p in (directory, capsule_directory)):
        return
    state.require(scope is not None, 'selected public recovery lacks original outer scope')
    journals = {path.stem: path for path in directory.glob('*.json')}
    witnesses = {path.stem: path for path in directory.glob('*.reserved')}
    state.require(set(journals) <= {root.name} and set(witnesses) <= {root.name}
        and set(journals) <= set(witnesses), 'unowned selected public workflow journal')
    contexts = {}
    for key, path in witnesses.items():
        context = _witness(derived_package.read(path), root, scope)
        contexts[admission.digest(state.witness(context))] = context
        if key in journals:
            record = derived_package.read(journals[key])
            state.require(record.get('witness') == state.witness(context),
                'selected public workflow journal witness differs')
            state._shape(record, context)
            # Missing capsule files remain uncertainty: the live reader still
            # refuses them before lookup. Validate the exact journal shape and
            # full evidence whenever the original tree/receipt are available.
            if record.get('state') in ('preparing', 'waiting'):
                state.validate(record, root, context, archive=archive)
            else:
                expected = capsule_directory / admission.digest(state.witness(context))
                original_path = Path(record.get('capsule_root', ''))
                state.require(record.get('state') in ('prepared', 'attempted')
                    and original_path.is_absolute() and '..' not in original_path.parts
                    and str(original_path) == record.get('capsule_root')
                    and original_path.parts[-4:] == expected.parts[-4:],
                    'selected public workflow capsule association differs')
                if expected.exists() and expected.with_suffix('.json').exists():
                    state.validate(record, root, context, archive=archive)
    capsule_witnesses = {path.stem: path for path in capsule_directory.glob('*.reserved')}
    receipts = {path.stem: path for path in capsule_directory.glob('*.json')}
    trees = {path.name: path for path in capsule_directory.glob('*') if path.is_dir()}
    state.require(set(capsule_witnesses) <= set(contexts)
        and set(receipts) | set(trees) <= set(capsule_witnesses),
        'unowned original current capsule data')
    from . import selected_current_capsule
    for key, path in capsule_witnesses.items():
        context = _witness(derived_package.read(path), root, scope)
        state.require(context == contexts[key] and admission.digest(state.witness(context)) == key,
            'original current capsule reservation differs')
        saved = derived_package.read(receipts[key]) if key in receipts else None
        if saved is not None:
            state.require(type(saved) is dict and saved.get('input_key') == key
                and saved.get('kind') == 'cf-selected-current-input-capsule-v1'
                and saved.get('execution_authority') == 'none'
                and saved.get('key') == admission.digest({k:v for k,v in saved.items() if k != 'key'})
                and saved.get('original', {}).get('scope') == scope
                and saved['original'].get('raw_request') == context['request'],
                'original current capsule receipt differs')
        if key in trees:
            capsule = selected_current_capsule._consumer().validate_package(trees[key])[1]
            state.require(capsule['input_key'] == key
                and capsule['original']['scope'] == scope
                and capsule['original']['raw_request'] == context['request']
                and (saved is None or saved == capsule),
                'original current capsule tree differs')
