"""Private ISSUE original journal predecessor. No public factory or owner bind."""
import copy
import hashlib
import os
from . import persistence
from pathlib import Path
import secrets
import types

from . import admission, derived_package, dk_pr_fix, installed_workflow_state, helper_sources

_MODULE = Path(__file__).resolve()
# Same fixed source/generated-host layout as admission._ci_policy; no search or fallback.
_ROOT = (_MODULE.parents[2] if _MODULE.parent.name == 'cf_workflows' and
         _MODULE.parent.parent.name == 'host' else _MODULE.parent / 'workflows/dk-pr-fix')
_RELATIVE = 'workflows/helpers/prfix/issue_original.py'
_SOURCE = _ROOT / _RELATIVE
_H = types.ModuleType('cf_workflows._issue_original_records')
_H.__file__ = str(_SOURCE)
_H._PERSISTENCE = persistence
# Fixed installed closure source only; no caller path, callback, search or import hook.
exec(compile(helper_sources.read('issue_original', _ROOT), str(_SOURCE), 'exec'), _H.__dict__)
ENTRIES = _H.ENTRIES


def applicable(context):
    """Only repository targets use O1; the original PR presets retain PR state."""
    return context.get('skill') in ENTRIES and admission.resolve_request(
        context['request']['inputs']['request'])['pr'] is None


def _publish(root, relative, value, *, previous=None):
    """Durable compare-and-publish under the caller's original workflows lock."""
    raw = _H.canonical(value)
    _H.require(len(raw) <= _H.LIMIT, 'record exceeds original byte bound')
    # Only the last fixed parent is created here; canonical namespace marker is
    # already staged and all ancestry is held/revalidated during publication.
    parent = Path(root) / relative.rsplit('/', 1)[0]
    if not os.path.lexists(parent):
        parent.mkdir(mode=0o700)
    with _H.parent(root, relative) as (directory, name, associated):
        present = os.path.lexists(Path(root) / relative)
        if previous is None:
            _H.require(not present, 'refusing replacement of an original record')
        else:
            _H.require(present and _H.read(root, relative) == previous, 'original transition source differs')
        temporary = '.pending-' + secrets.token_hex(16)
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600, dir_fd=directory)
        try:
            with os.fdopen(descriptor, 'wb') as stream:
                stream.write(raw); stream.flush(); os.fsync(stream.fileno())
            associated()
            # The original workflow lock serializes the only supported writer.
            # Revalidate the old coordinate immediately before its named replace.
            if previous is not None:
                _H.require(_H.read(root, relative) == previous, 'original changed before publication')
            else:
                _H.require(not os.path.lexists(Path(root) / relative), 'original appeared before publication')
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory); associated()
            _H.require(_H.read(root, relative) == value, 'durable original publication differs')
        finally:
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass


def _index_relative(transport):
    return 'workflows/' + transport.request_key + '.json'


def _read(transport):
    _H.require(os.path.lexists(transport.enclosing_root / 'outer-request.json'),
               'original ISSUE outer guard missing; restore original state')
    relative = _index_relative(transport)
    pointer = _H.index(_H.read(transport.retained_root, relative))
    _H.require(pointer['scope'] == transport.context['scope'], 'foreign original scope')
    expected = (transport.retained_root.parents[2] / 'agent-workflow/plugin-state/repositories' /
        hashlib.sha256(transport.context['scope']['workspace'].encode('utf-8')).hexdigest() / 'cf-workflows/ledger')
    _H.require(pointer['namespace'] == str(expected), 'original journal left its original host state root')
    original = _H.read(pointer['namespace'], pointer['attempt_ref'])
    _H.associated(pointer, original)
    stored_scope = _H.journal(original)
    digest = original['binding']['request_inputs_digest'] if original['attempted'] else original['request_inputs_digest']
    _H.require(stored_scope == transport.context['scope'] and
        digest == admission.digest(transport.context['request']['inputs']), 'original raw request differs')
    if original['attempted']:
        installed_workflow_state._issue_attempt(original, transport.retained_root, stored_scope)
        part = original['issue']
        _H.require(_H.request_digest(pointer['namespace'], part['request_reference']) ==
            part['request_document_sha256'], 'original retained request missing or changed')
    return pointer, original


def reserve(transport, projection):
    """Allocate one nonce before pure capture. Inspect-only never stages ownership."""
    _H.require(not transport.inspect_only and transport.contract.entry in ENTRIES,
               'issue original reservation is private and execution-only')
    # Create the original owned root itself before mkdir(parents=True) can
    # create it at a default mode. Existing unsafe roots are never chmod-adopted.
    derived_package.safe_directory(transport.retained_root)
    directory = derived_package.safe_directory(transport.retained_root / 'workflows')
    path = directory / (transport.request_key + '.json')
    with derived_package.lock(directory / (transport.request_key + '.lock')):
        if os.path.lexists(path):
            _, saved = _read(transport)
            _H.require(not saved['attempted'], 'attempted original requires original-first lookup')
            part = saved['issue']
            _H.require(part['request_reference'] == projection['request_reference'] and
                part['request_document_sha256'] == admission.digest(projection['request_document']) and
                part['logical_run'] == projection['request_document']['logical_run'], 'original proposal changed')
            return saved
        # An existing outer guard with no exact index is an interrupted/missing
        # original, never permission to remint. First allocation creates it here.
        _H.require(not os.path.lexists(transport.retained_root / 'outer-request.json'),
                   'original ISSUE index missing; restore original state')
        transport.check_enclosing_scope(reserve=True)
        namespace = dk_pr_fix.state_namespace(dk_pr_fix.state_home(), transport.context['scope']['workspace'])
        _H.require(namespace == transport.retained_root.parents[2] / 'agent-workflow/plugin-state/repositories' /
            hashlib.sha256(transport.context['scope']['workspace'].encode('utf-8')).hexdigest() / 'cf-workflows/ledger',
            'ISSUE original state home differs from retained request home')
        dk_pr_fix._stage_namespace(namespace)
        # Orphan originals are never adopted or repaired after partial publication.
        for path in sorted((namespace / 'issue-original-attempts').glob('*.json')):
            value = _H.read(namespace, 'issue-original-attempts/' + path.name)
            _H.require(_H.journal(value) != transport.context['scope'], 'original journal has no exact index')
        part = {'nonce': secrets.token_hex(32), 'namespace': str(namespace),
                'request_reference': projection['request_reference'],
                'request_document_sha256': admission.digest(projection['request_document']),
                'logical_run': projection['request_document']['logical_run']}
        saved = {'schema_version': 1, 'kind': 'installed_issue_workflow_request',
            'scope': copy.deepcopy(transport.context['scope']),
            'request_inputs_digest': admission.digest(transport.context['request']['inputs']),
            'issue': part, 'attempted': False}
        _H.journal(saved); pointer = _H.pointer(saved)
        _publish(namespace, pointer['attempt_ref'], saved)
        _publish(transport.retained_root, _index_relative(transport), pointer)
        return saved


def _lookup(transport, saved):
    workflow = saved['workflow']
    transport.identity = copy.deepcopy(saved['binding']['identity'])
    _H.require(transport.engine.package_identity(root=workflow['intent']['derived_root']) == transport.identity,
               'original retained ISSUE package changed')
    return transport.lookup(workflow)


def resume(transport):
    directory = transport.retained_root / 'workflows'
    derived_package.safe_directory(directory)
    with derived_package.lock(directory / (transport.request_key + '.lock')):
        _, saved = _read(transport)
        if not saved['attempted']:
            return None
        return _lookup(transport, saved)


def for_execute(transport, binding):
    _, saved = _read(transport)
    if saved['attempted']:
        return saved
    inputs = binding['workflow']['intent']['inputs']
    _H.require(inputs['owner_nonce'] == saved['issue']['nonce'] and
        inputs['request'] == saved['issue']['request_reference'], 'capture lost original ISSUE nonce/request')
    return {'schema_version': 1, 'kind': 'installed_issue_workflow_request',
            'binding': copy.deepcopy(binding), 'workflow': copy.deepcopy(binding['workflow']),
            'issue': copy.deepcopy(saved['issue']), 'attempted': False}


def check_request(transport, prepared):
    _, saved = _read(transport)
    _H.require(not saved['attempted'], 'attempted original cannot stage another request')
    part = saved['issue']; state = prepared['state']
    _H.require(state['namespace'] == part['namespace'] and state['request'] == part['request_reference'] and
        admission.digest(state['request_document']) == part['request_document_sha256'] and
        state['request_document']['logical_run'] == part['logical_run'], 'original staged request association differs')


def commit(transport, attempted):
    pointer, saved = _read(transport)
    _H.require(not saved['attempted'] and attempted['issue'] == saved['issue'] and
        attempted['binding']['scope'] == saved['scope'] and
        attempted['binding']['request_inputs_digest'] == saved['request_inputs_digest'],
        'invalid original ISSUE attempted transition')
    installed_workflow_state._issue_attempt(attempted, transport.retained_root, transport.context['scope'])
    _H.require(_H.request_digest(pointer['namespace'], saved['issue']['request_reference']) ==
        saved['issue']['request_document_sha256'], 'original staged request differs')
    _publish(pointer['namespace'], pointer['attempt_ref'], attempted, previous=saved)
    _publish(transport.retained_root, _index_relative(transport), _H.pointer(attempted), previous=pointer)


def audit_index(pointer, root, stored_scope, namespaces, *, archive=False):
    _H.index(pointer)
    _H.require(pointer['scope'] == stored_scope and _H.key(stored_scope) == root.name,
               'recovery scope/index differs')
    ident = hashlib.sha256(stored_scope['workspace'].encode('utf-8')).hexdigest()
    _H.require(ident in namespaces, 'original mounted namespace missing')
    namespace = namespaces[ident]
    original = _H.read(namespace, pointer['attempt_ref'])
    _H.associated(pointer, original)
    if original['attempted']:
        key, owned = installed_workflow_state._issue_attempt(original, root, stored_scope, archive=archive)
        part = original['issue']
        _H.require(_H.request_digest(namespace, part['request_reference']) == part['request_document_sha256'],
                   'retained original request missing or changed')
        return key, owned, original['binding']['identity']
    return None


def audit_graph(requests, namespaces, *, archive=False):
    expected = set()
    for root in sorted(requests.glob('*')):
        for path in sorted((root / 'workflows').glob('*.json')):
            value = derived_package.read(path)
            if not isinstance(value, dict) or value.get('kind') != 'installed_issue_workflow_index':
                continue
            _H.index(value)
            scope = value['scope']; ident = hashlib.sha256(scope['workspace'].encode('utf-8')).hexdigest()
            coordinate = (ident, value['attempt_ref'])
            _H.require(coordinate not in expected, 'original journal has multiple indices')
            expected.add(coordinate)
            audit_index(value, root, scope, namespaces, archive=archive)
    actual = set()
    for ident, namespace in namespaces.items():
        for path in sorted((namespace / 'issue-original-attempts').glob('*.json')):
            relative = 'issue-original-attempts/' + path.name
            value = _H.read(namespace, relative); stored_scope = _H.journal(value)
            _H.require(path.stem == value['issue']['nonce'] and
                hashlib.sha256(stored_scope['workspace'].encode('utf-8')).hexdigest() == ident,
                'original journal coordinate differs')
            actual.add((ident, relative))
    _H.require(expected == actual, 'missing, orphan or foreign original journal; restore original state')
