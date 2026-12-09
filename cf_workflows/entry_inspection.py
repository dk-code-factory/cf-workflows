"""Cross-entry structural diagnostics, with no execution or capability grant."""
from . import persistence
import copy
import hashlib
import json

from . import admission, installed_plans, scoped_admission

DOMAIN = b'dispatcher-entry-plan-pure-v1\0'


def _digest(value):
    # Struct field order is intentional; nested maps are constructed in their
    # pinned Go JSON wire order below, rather than alphabetically sorted.
    raw = persistence.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    for char, escaped in (('&', '\\u0026'), ('<', '\\u003c'), ('>', '\\u003e'),
                          ('\u2028', '\\u2028'), ('\u2029', '\\u2029')):
        raw = raw.replace(char, escaped)
    return hashlib.sha256(DOMAIN + raw.encode()).hexdigest()


def caller_digest(scope):
    return _digest({'version': scope['version'], 'request_id': scope['request_id'],
        'request_digest': scope['request_digest'],
        'workspace_digest': hashlib.sha256(scope['workspace'].encode()).hexdigest(),
        'source_digest': scope['original_digest'], 'host_digest': scope['host_digest'], 'skill': scope['skill']})


def catalog_digest(skills):
    catalog = []
    for skill in skills:
        item = {key: skill[key] for key in ('name', 'path', 'workflow')}
        if 'host-dispatcher' in skill:
            dispatcher = skill['host-dispatcher']
            item['host-dispatcher'] = {key: dispatcher[key] for key in ('protocol-version', 'entrypoint')}
            if dispatcher.get('dependencies'):
                item['host-dispatcher']['dependencies'] = dispatcher['dependencies']
        catalog.append(item)
    return _digest(catalog)


def evidence(report, *, caller_scope, catalog, entry, **arguments):
    """Validate the exact caller, complete catalog, projected inputs and plan.

    The engine establishes transitive target closure equality. Its opaque target
    digest is retained as evidence, not claimed as a consumer-computed closure.
    A transport repeats this operation with expected_identity before the write.
    """
    at = 'prospective_entry'
    admission.fields(report, at, ('version', 'kind', 'identity', 'status', 'caller_digest',
        'caller_skill', 'entry', 'target_digest', 'catalog_digest', 'plan'))
    admission.require(type(report['version']) is int and report['version'] == 1 and
        report['kind'] == 'dispatcher-entry-plan-pure-v1' and
        report['caller_skill'] == caller_scope['skill'] and report['entry'] == entry and
        report['caller_digest'] == caller_digest(caller_scope) and
        report['catalog_digest'] == catalog_digest(catalog), at,
        'cross-entry capture differs from the original caller or complete catalog')
    for key in ('identity', 'caller_digest', 'target_digest', 'catalog_digest'):
        scoped_admission._sha(report[key], at + '.' + key)
    selected = [item for item in catalog if item['name'] == entry]
    admission.require(len(selected) == 1 and selected[0]['workflow'] == arguments['workflow'],
        at + '.entry', 'prospective entry is outside the declared target catalog')
    plan = installed_plans._evidence(report['plan'], **arguments, cross_entry=True)
    status = ('structurally_admitted' if plan['admitted'] else
              'pending' if plan['bound'] and plan['pending'] else 'unsupported')
    admission.require(report['status'] == status, at + '.status', 'inconsistent diagnostic plan state')
    return copy.deepcopy(report)
