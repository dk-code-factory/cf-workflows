"""One checked original-main control expansion; no caller-selected renderer.

The ordinary capsule retains only original admitted VALUES. The actual authored
main helper receives defaults too. This finite projection binds both without
changing the capsule or accepting extras through its historical parser.
"""
import copy
import hashlib

from . import native_controls, runtime_controls as rc
from .core import digest

_MAIN = 'workflows/main.yml'
_MAIN_SHA = '532f0f8302c0c1a22f6da662095581476f73936ba6485bdf88a32c55fcbe9948'
_DECLARATION_SHA = '1b1413105c8945b012d014c380b947d9bcd36620b26f5c8c7e901dc9ad54b960'
_TYPES = {'request':'string','assignment_contract':'string','tasks':'array','finalizers':'array',
    'reviewers':'array','adapters':'object','limits':'object','permissions':'object','ci':'object',
    'merge_method':'string','accounts':'array','settings':'object','resources':'array','turns':'number',
    'prompts':'array','policy':'object','mode':'string','validation_commands':'array','entry':'string'}
_REQUIRED = frozenset(('tasks','finalizers','reviewers','adapters','limits','permissions','ci',
                      'merge_method','accounts','settings','resources','turns'))
_OPTIONAL = frozenset(('assignment_contract','prompts','policy'))


def expand(files, capsule):
    """Derive precisely original main.prepare's controls from owned source.

    Source authentication is the enclosing reader's responsibility; these
    source/declaration pins close this fixed renderer's interpretation. This
    function alone grants no preparation, claim or native authority.
    """
    raw = files[_MAIN][1]
    row = native_controls._json(files['skill-graph.json'][1])[_MAIN]
    rc._keys(row, ('sha256','document'))
    rc._require(hashlib.sha256(raw).hexdigest() == row['sha256'] == _MAIN_SHA)
    document = row['document']
    declarations = document['on']['workflow_call']['inputs']
    jobs = document['jobs']
    rc._require(digest({'inputs':declarations,'request':jobs['request'],'prepare':jobs['prepare']}) ==
                _DECLARATION_SHA and set(declarations) == set(_TYPES))
    projected = capsule['controls']
    rc._require(type(projected) is dict and _REQUIRED <= set(projected) <= _REQUIRED | _OPTIONAL and
        capsule['request_reference'] == 'requests/'+digest(capsule['request'])+'.json')
    inputs = {}
    for name, definition in declarations.items():
        rc._require(definition['type'] == _TYPES[name])
        if name == 'request':
            rc._require(definition == {'type':'string','required':True})
            value = capsule['request_reference']
        else:
            rc._require(set(definition) == {'type','default'})
            value = projected[name] if name in projected else definition['default']
        expected = {'string':str,'array':list,'object':dict,'number':int}[_TYPES[name]]
        rc._require(type(value) is expected)
        inputs[name] = copy.deepcopy(value)
    payload = jobs['prepare']['with']['payload']
    rc._require(payload['snapshot'] == '${{ needs.request.outputs.result.snapshot }}' and
        payload['controls'] == {name:'${{ inputs.'+name+' }}' for name in _TYPES if name != 'request'})
    controls = {name:inputs[name] for name in payload['controls']}
    rc._require(controls['mode'] == 'fix' and controls['entry'] == '' and
                controls['validation_commands'] == [])
    return controls
