"""Authenticated original ordinary control values; no claim/dispatch authority.

This typed capsule wraps, rather than extends, the strict version2 controlled
source. The original request and full control VALUES are captured as source;
schema facts and a prepared digest alone never bind them.
"""
from dataclasses import dataclass
import hashlib
from pathlib import Path

from . import native_controls, retained_source, runtime_controls as rc
from .core import digest

PATH = 'workflows/helpers/prfix/ordinary_input_capsule.json'
ORIGINAL_CLOSURE = '.ordinary-input-originals/closure.json'
_VALIDATED = object()
_FIELDS = {'version', 'kind', 'execution_authority', 'base_manifest', 'prepared_digest',
           'request', 'request_reference', 'controls', 'provenance', 'input_identity', 'occurrences', 'original_closure', 'key'}
_PROVENANCE = ('version', 'purpose', 'skill', 'request_id', 'request_digest',
               'source_digest', 'host_digest', 'workspace_digest')


def provenance(value):
    """Original dispatcher input/source identities, not local capsule authority."""
    rc._keys(value, _PROVENANCE)
    rc._require(type(value['version']) is int and value['version'] == 1 and
                value['purpose'] == 'workflow' and value['skill'] == 'dk-pr-fix')
    rc._text(value['request_id'], 128)
    for name in ('request_digest', 'source_digest', 'host_digest', 'workspace_digest'):
        rc._sha(value[name])


def validate(files):
    """Validate a complete source inventory; this alone grants no authority."""
    from . import ordinary_resources
    files = ordinary_resources.unwrap(files)
    capsule = native_controls._json(files[PATH][1])
    rc._require(set(capsule) == _FIELDS and type(capsule['version']) is int and capsule['version'] == 1 and
                capsule['kind'] == 'cf-ordinary-input-capsule-v1' and capsule['execution_authority'] == 'none')
    rc._require(files[PATH][0] == 0o644 and capsule['key'] == digest({k:v for k,v in capsule.items() if k!='key'}))
    rc._keys(capsule['original_closure'], ('mode', 'sha256'))
    original = files[ORIGINAL_CLOSURE]
    rc._require(type(capsule['original_closure']['mode']) is int and
        original[0] == capsule['original_closure']['mode'] and
        hashlib.sha256(original[1]).hexdigest() == capsule['original_closure']['sha256'])
    wrapper = native_controls._json(files['closure.json'][1])
    base_closure = native_controls._json(original[1])
    rc._require(wrapper == {**base_closure, 'files':{name:hashlib.sha256(raw).hexdigest()
        for name,(_,raw) in files.items() if name!='closure.json'}} and files['closure.json'][0] == original[0])
    base = {name:row for name,row in files.items() if name not in (PATH, ORIGINAL_CLOSURE)}
    base['closure.json'] = original
    # Ordinary v2 validation stays unchanged and rejects this wrapper directly.
    manifest = native_controls._validate_v2(base)
    rc._require(capsule['base_manifest'] == manifest['key'] and
        capsule['prepared_digest'] == manifest['prepared_digest'] and
        capsule['occurrences'] == manifest['bindings'] and bool(capsule['occurrences']) and
        len(capsule['occurrences']) <= 40)
    from .preparation import validate_request
    validate_request(capsule['request'])
    provenance(capsule['provenance'])
    rc._require(type(capsule['controls']) is dict and
        capsule['request_reference'] == 'requests/'+digest(capsule['request'])+'.json' and
        capsule['input_identity'] == digest({'request':capsule['request'],'controls':capsule['controls']}))
    # Supplied-skill graphs have a separate contract. This finite capsule never
    # turns a selected/custom child profile into ordinary control authority.
    rc._require('supplied_bindings' not in capsule['controls'])
    return base, capsule


def validate_package(root):
    return validate(native_controls._files(root))


@dataclass(frozen=True, init=False)
class OrdinaryInputContext:
    """One sealed original owner/read window; no reusable dispatch receipt."""
    source: retained_source.ControlledSourceContext
    capsule_json: bytes
    before_json: bytes
    mounted: tuple
    port: object
    actions_root: Path
    deadline: float

    def __init__(self, source, capsule, before, mounted, port, actions_root, deadline, *, _seal=None):
        rc._require(_seal is _VALIDATED and type(source) is retained_source.ControlledSourceContext)
        object.__setattr__(self,'source',source)
        for name,value in (('capsule_json',capsule),('before_json',before)):
            object.__setattr__(self,name,rc.go_json(value))
        object.__setattr__(self,'mounted',tuple((path,mode,raw) for path,(mode,raw) in sorted(mounted.items())))
        object.__setattr__(self,'port',port);object.__setattr__(self,'actions_root',actions_root)
        object.__setattr__(self,'deadline',deadline)

    def bound_inputs(self):
        rc._require(rc.time.monotonic() < self.deadline)
        capsule=rc.strict_json(self.capsule_json)
        return capsule['request'],capsule['controls']

    def compiler_inputs(self):
        """Original authored defaults, separately from unchanged capsule VALUES."""
        rc._require(rc.time.monotonic() < self.deadline)
        from . import ordinary_main_controls
        capsule=rc.strict_json(self.capsule_json)
        return capsule['request'],ordinary_main_controls.expand(
            {p:(m,b) for p,m,b in self.source.files},capsule)

    def receipt(self):
        rc._require(rc.time.monotonic() < self.deadline)
        capsule=rc.strict_json(self.capsule_json)
        return {key:capsule[key] for key in ('key','input_identity','base_manifest','prepared_digest','request_reference','provenance')}

    def occurrence(self, identifier):
        rc._require(rc.time.monotonic() < self.deadline)
        capsule=rc.strict_json(self.capsule_json)
        matches=[row for row in capsule['occurrences'] if row['occurrence']==identifier]
        rc._require(type(identifier) is str and len(matches)==1)
        return rc.strict_json(rc.go_json(matches[0]))

    def finish(self):
        """Fence compilation against the same owner, source and original end."""
        try:
            rc._require(rc.time.monotonic() < self.deadline)
            after=rc._rpc(self.port._descriptor,{'operation':'get_current_run'},self.deadline)
            retained_source.current(after,self.port)
            mounted={path:(mode,raw) for path,mode,raw in self.mounted}
            rc._require(rc.go_json(after)==self.before_json and rc.time.monotonic()<self.deadline and
                        native_controls._files(self.actions_root)==mounted and rc.time.monotonic()<self.deadline)
        except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
            raise rc.RuntimeUnavailable('ordinary original input capsule unavailable') from None


def preparation(port, request, controls, *, _actions_root=Path('/actions'), _timeout=2.0):
    """Bind exact original values before the existing compiler sees them.

    Only the original private prepare occurrence may consume this read. All
    source bytes come from the authenticated current capture and owned mount.
    """
    return _read(port, request, controls, operation='prepare', _actions_root=_actions_root, _timeout=_timeout)


def claim(port, request, controls, *, _actions_root=Path('/actions'), _timeout=2.0):
    """A separate finite current claim read; the preparation parser stays exact."""
    return _read(port, request, controls, operation='claim', _actions_root=_actions_root, _timeout=_timeout)


def preparation_original_main(port, request, controls, *, _actions_root=Path('/actions'), _timeout=2.0):
    """Separate exact actual main.prepare wire; the old capsule parser stays exact."""
    return _read(port, request, controls, operation='prepare', _actions_root=_actions_root,
                 _timeout=_timeout, _original_main=True)


def _read(port, request, controls, *, operation, _actions_root, _timeout, _original_main=False):
    try:
        rc._require(operation in ('prepare', 'claim') and type(port) is rc.RuntimeComponentPort and
                    port._phase=='execute' and port._operation==operation)
        deadline=port._inspection_deadline(_timeout,require_caller=True)
        owned=rc.strict_json(rc.go_json({'request':request,'controls':controls}))
        before=rc._rpc(port._descriptor,{'operation':'get_current_run'},deadline)
        retained_source.current(before,port)
        proof=rc._rpc(port._descriptor,{'operation':'get_current_source_closure_v1'},deadline)
        mounted=native_controls._files(_actions_root)
        files,association=retained_source._decode_owned(proof,before,port,mounted,PATH)
        base,capsule=validate(files)
        rc._require(capsule['provenance']=={key:before['provenance'][key] for key in _PROVENANCE})
        expected={'request':capsule['request'],'controls':capsule['controls']}
        rc._require(capsule['input_identity']==digest(expected))
        if _original_main:
            from . import ordinary_main_controls
            rc._require(operation=='prepare')
            expected['controls']=ordinary_main_controls.expand(base,capsule)
        rc._require((rc.go_json(owned)==rc.go_json(expected) if _original_main else owned==expected) and
                    rc.time.monotonic()<deadline)
        source=retained_source.ControlledSourceContext(base,association,deadline,_seal=retained_source._VALIDATED)
        result=OrdinaryInputContext(source,capsule,before,mounted,port,_actions_root,deadline,_seal=_VALIDATED)
        # Before compilation, a final fresh owner/mount check closes the source
        # read. The caller repeats finish after compilation under this same end.
        result.finish()
        return result
    except (OSError,ValueError,TypeError,KeyError,IndexError,AttributeError,rc.http.client.HTTPException):
        raise rc.RuntimeUnavailable('ordinary original input capsule unavailable') from None
