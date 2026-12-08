"""Authenticated selected native observation; the DATA decoder grants no permit."""
from dataclasses import dataclass
import hashlib

from . import (native_controls, prepare, runtime_controls as rc, selected_applied_data as data,
               selected_native_accept_source as source)

_SEAL = object()


def _typed(value):
    return b'{' + b','.join(rc.go_json(k) + b':' + rc.go_json(v) for k, v in value.items()) + b'}'


def _digest(field, raw):
    return hashlib.sha256(('helper-selected-native-dependency-' + field + '-v1').encode() + b'\0' + raw).hexdigest()


def _asset_basis(context, projection, contract):
    """Exact captured skill tree -> original typed retained-asset source digest."""
    selected = projection['selection']; name = selected['input']
    [binding] = [row for row in contract['sessions']['occurrences'] if row['occurrence'] == projection['task']]
    [loaded] = binding['skills']; skill = contract['resolved_skills'][loaded['id']]
    association = rc.strict_json(context.association_json)
    prefix = association['package_prefix'] + 'skill-inputs/' + name + '/'
    inventory = rc.strict_json(context.inventory_json)
    full = {p: (m, b) for p, m, b in context.full}
    entries = []; actual = {}
    for path, entry in sorted(inventory.items()):
        if not path.startswith(prefix): continue
        relative = path[len(prefix):]
        row = {'path': 'skills/' + skill['name'] + '/' + relative, 'kind': entry['kind'],
               'mode': entry['mode'], 'size': entry['size']}
        if entry['kind'] == 'file':
            mode, raw = full[path]
            rc._require(mode == entry['mode'] and hashlib.sha256(raw).hexdigest() == entry['sha256'])
            row['sha256'] = entry['sha256']; actual[relative] = row['sha256']
        else: rc._require(entry['kind'] == 'directory' and entry['size'] == 0)
        entries.append(_typed(row))
    rc._require(entries and actual == loaded['files'] and loaded['entry'] == 'SKILL.md')
    raw = b'[' + b','.join(entries) + b']'
    source_digest = hashlib.sha256(b'{"version":1,"entries":' + raw + b'}').hexdigest()
    return source_digest, actual['SKILL.md']


def _expected(context, claim_record, contract, inputs, raw_report, value):
    # Called only after the fixed capability read and independent current
    # source/claim joins. Opaque native correlations are facts of that endpoint,
    # not user-known hashes or an authority supplied by an expected dictionary.
    rc._require(type(context) is source.CurrentSelectedNativeAcceptContext)
    projection = claim_record['projection']; selection = projection['selection']
    files = {p: (m, b) for p, m, b in context.files}
    before = rc.strict_json(context.before_json)
    capsule = context.original_inputs(); role, provider = next(iter(capsule['prepared']['runtime']['providers'].items()))
    [profile] = capsule['prepared']['profiles'][role]
    structural = capsule['source_proposal']['structural']['component_report']
    runtime = {'codex-app-server': 'codex-app-server@0.173.0', 'claude-sdk': 'claude-sdk@0.3.334'}.get(provider)
    children = bool(selection['children'])
    expected_profile = (data._CODEX if provider == 'codex-app-server' else data._CHILD if children else data._LOCAL)
    rc._require(runtime is not None and structural['selected_role'] == role and
        structural['selected_runtime'] == runtime and profile == expected_profile and
        (provider != 'codex-app-server' or not children and selection['arguments'] == ''))
    raw_definition = files[projection['definition_path']][1]
    definition = prepare.agent_definition(raw_definition)
    rc._require(definition.get('reasoning-effort', '') == '' and
        definition.get('model') == projection['model'])
    source_digest, entry = _asset_basis(context, projection, contract)
    child_rows = []
    for child in selection['children']:
        child_rows.append(_typed({'name': child['name'], 'type': 'aw-child-' + child['name'],
            'prompt': child['prompt'], 'description': child['description'], 'tools': child['tools'],
            'resources': child['resources'], 'model': projection['model'], 'effort': 'high',
            'max_turns': child['max-turns'], 'max_calls': child['max-calls'], 'background': child['background']}))
    if children:
        rc._require(len(child_rows) == 1 and projection['model'] == 'claude-sonnet-4-6' and
            selection['children'][0]['tools'] == ['Read'] and
            selection['children'][0]['max-turns'] == 2 and selection['children'][0]['max-calls'] == 1 and
            selection['children'][0]['background'] is False)
    dependency = value['dependency']; skill = value['skill']
    return {'current_run': before, 'capture_identity': rc.strict_json(context.association_json)['capture_identity'],
        'coordinate': rc.strict_json(context.association_json)['package_prefix'] + projection['component']['workflow'] +
            '/jobs/' + projection['component']['job'] + '/steps/task',
        'agent': inputs['agent'], 'operation_digest': dependency['operation_digest'],
        'dispatch_input_digest': dependency['dispatch_input_digest'],
        'definition_sha256': hashlib.sha256(raw_definition).hexdigest(),
        'definition_identity': dependency['definition_identity'],
        'delivery': {'model': projection['model'], 'effort': '', 'turns': projection['original_call']['turns']},
        'call': {k: projection['original_call'][k] for k in ('prompt', 'task_input')},
        'schema': native_controls._json(files['workflows/native.yml'][1])['schemas']['task-report'],
        'report_json': raw_report,
        'skill': {'binding_identity': skill['binding_identity'], 'source_digest': source_digest, 'profile': profile,
            'entry_content_sha256': entry, 'manifest_sha256': skill['manifest_sha256'],
            'occurrence_sha256': skill['occurrence_sha256'],
            'arguments_sha256': _digest('arguments', selection['arguments'].encode()),
            'resources_sha256': _digest('resources', rc.go_json(selection['resources'])),
            'effective_tools_sha256': _digest('effective-tools', rc.go_json(['Read'] if children else None)),
            'children_contract_sha256': _digest('children-contract', b'[' + b','.join(child_rows) + b']' if children else b'null'),
            'resolved_effort': 'high' if children else ''}}


@dataclass(frozen=True, init=False)
class _ObservedSelectedNative:
    evidence_json: bytes
    context: object

    def __init__(self, value, context, *, _seal=None):
        rc._require(_seal is _SEAL and type(context) is source.CurrentSelectedNativeAcceptContext)
        object.__setattr__(self, 'context', context)
        object.__setattr__(self, 'evidence_json', rc.go_json(value))


def observe(context, claim_record, contract, inputs, raw_report):
    rc._require(type(context) is source.CurrentSelectedNativeAcceptContext and
        type(context.port) is source.native.NativeAcceptPort and
        context.port._caller_end_ns == context.caller_end_ns)
    source.mount._live(context.deadline)
    value = rc._rpc(context.port._descriptor, {'operation': 'get_current_selected_native_dependency_v1'}, context.deadline)
    rc._require(type(value) is dict and type(value.get('dependency')) is dict and type(value.get('skill')) is dict)
    source.native.current(value['dependency']['current_run'], context.port)
    rc._require(rc.go_json(value['dependency']['current_run']) == context.before_json and
        value['capture_identity'] == rc.strict_json(context.association_json)['capture_identity'])
    expected = _expected(context, claim_record, contract, inputs, raw_report, value)
    validated = data.validate(value, expected=expected)
    context.finish(); source.mount._live(context.deadline)
    return _ObservedSelectedNative(validated, context, _seal=_SEAL)
