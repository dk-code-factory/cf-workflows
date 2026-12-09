"""Closed provider-bound issue subject, separate from read-only repository drafts.

Subjects and captures are data. Only the original compiler/claim and guarded
Publication transaction may grant their respective execution/write authority.
"""
import copy
from pathlib import Path
import re
from contextlib import contextmanager

from . import drafting, repository_drafting, repository_issue_capture
from .core import MAX_JSON, FORMAT, auth, bounded_json, canonical, digest, read_artifact, text

KIND = 'repository_issue'
ACTIONS = frozenset({'create_issue', 'edit_issue'})
# The fixed x86_64 reader receives its ABI through signed 64-bit ctypes.c_long.
READER_ABI_MAX = (1 << 63) - 1


@contextmanager
def preparation_source(root, provider, envelope, request):
    """Original engine caller end, read-only provider, and one observation scope."""
    import math
    from .capture import GitHub
    from . import issue_deadline
    from .runtime_controls import _caller_deadline_end
    original = math.nextafter(_caller_deadline_end(envelope, required=True) / 1_000_000_000, -math.inf)
    validate_request(request)
    host = request['repository'].split('/', 1)[0]
    source = provider if provider is not None else GitHub(root, host=host, original_end=original)
    source.read_only = True
    previous = issue_deadline.end()
    original = min(original, previous) if previous is not None else original
    token = issue_deadline._END.set(original)
    try:
        issue_deadline.remaining(60)
        yield source
        issue_deadline.remaining(60)
    finally:
        issue_deadline._END.reset(token)


def request_projection(request):
    """The original local context's exact input, not a replacement authorization."""
    if (not isinstance(request, dict) or not {'repository', 'instructions'} <= set(request)
            or set(request) - {'repository', 'instructions', 'logical_run', 'authorizations'}):
        raise ValueError('repository issue request has unsupported fields')
    projected = {key: copy.deepcopy(value) for key, value in request.items() if key != 'authorizations'}
    repository_drafting.validate_request(projected)
    grants = request.get('authorizations', {})
    if not isinstance(grants, dict) or set(grants) - ACTIONS:
        raise ValueError('repository issue authorizations support create_issue and edit_issue only')
    for value in grants.values():
        auth(value)
    return projected


def target(request):
    request_projection(request)
    return {'version': 1, 'kind': KIND, 'entry': 'dk-issue', 'repository': request['repository'],
            'request': copy.deepcopy(request), 'request_digest': digest(request)}


def validate_request(request):
    request_projection(request)
    return request


def applies(request, controls):
    """Fixed issue entry selection from actual prepared inputs, never a flag."""
    if not isinstance(controls, dict) or controls.get('entry') != 'dk-issue':
        return False
    validate_request(request)
    _controls(controls, request)
    options, selected = drafting.settings({'settings': controls.get('settings', {})}, 'dk-issue')
    return bool(request.get('authorizations') or any(controls.get('permissions', {}).values())
                or selected['issue'] is not None or selected['metadata'] is not None
                or options['labels'] or options['assignees'])


def validate_target(value):
    if (not isinstance(value, dict) or set(value) != {'version', 'kind', 'entry', 'repository',
            'request', 'request_digest'} or type(value['version']) is not int
            or value != target(value['request'])):
        raise ValueError('closed provider-bound repository issue target differs')
    return value


def _controls(controls, request):
    allowed = {'tasks', 'finalizers', 'reviewers', 'limits', 'permissions', 'accounts', 'ci',
               'merge_method', 'settings', 'resources', 'adapters', 'turns', 'mode',
               'validation_commands', 'entry', 'prompts', 'policy', 'supplied_bindings', 'assignment_contract'}
    if not isinstance(controls, dict) or set(controls) - allowed:
        raise ValueError('repository issue controls must be the original issue preset')
    permissions = controls.get('permissions', {})
    if (not isinstance(permissions, dict) or set(permissions) - ACTIONS
            or any(type(value) is not bool for value in permissions.values())):
        raise ValueError('repository issue enables only boolean issue permissions')
    if any(permissions.get(action) is not True for action in request.get('authorizations', {})):
        raise ValueError('repository issue authorization lacks its enabled configured permission')
    settings = controls.get('settings', {})
    if (not isinstance(settings, dict) or set(settings) - {'drafting'}
            or not isinstance(settings.get('drafting', {}), dict)
            or set(settings.get('drafting', {})) - {'dk-issue'}):
        raise ValueError('repository issue settings belong to dk-issue only')
    drafting.settings({'settings': settings}, 'dk-issue')
    # Validate the unchanged original preset on a closed read-only projection.
    # The complete original controls and grants are independently retained below;
    # this projection is never sent to a worker or treated as admitted authority.
    plain = copy.deepcopy(controls)
    plain['permissions'] = {key: False for key in permissions}
    scoped = plain.setdefault('settings', {}).setdefault('drafting', {}).setdefault('dk-issue', {})
    scoped.pop('metadata', None)
    scoped.pop('issue', None)
    scoped['labels'], scoped['assignees'] = [], []
    return plain


def subject(root, provider, request, controls, execution):
    """Observe an issue subject using only the source-owned provider and original end.

    A scripted unit provider can exercise this boundary, but this function does
    not admit that provider or establish any engine/GitHub conformance.
    """
    request, controls = copy.deepcopy(request), copy.deepcopy(controls)
    selected = target(request)
    projected = request_projection(request)
    plain = _controls(controls, request)
    execution = text(execution, 'admitted repository issue execution fingerprint')
    original = repository_drafting.subject(root, projected, plain, execution, entry='dk-issue')
    snapshot = capture(root, provider, {'target': selected, 'settings': controls.get('settings', {}),
                                       '_resources': controls.get('resources', [])})
    old = original['capture']
    if (old['repository_changes'] != snapshot['repository_changes']
            or old['definitions'] != snapshot['definitions']
            or old['resource_digests'] != snapshot['resource_digests']):
        raise ValueError('repository issue local sources changed across preset validation')
    return {'version': 1, 'kind': 'repository-issue-subject-v1',
            'root': str(Path(root).resolve(strict=True)), 'target': selected,
            'controls': copy.deepcopy(controls), 'execution_fingerprint': execution, 'capture': snapshot}


def validate_subject(root, provider, request, controls, execution, value):
    if not isinstance(value, dict) or value != subject(root, provider, request, controls, execution):
        raise ValueError('provider-bound repository issue subject association differs')
    return value


def capture(root, provider, plan):
    """Fresh fixed-family observation for the original claim/checkpoint boundaries."""
    from .capture import resource_digests
    selected = validate_target(copy.deepcopy(plan.get('target')))
    settings = copy.deepcopy(plan.get('settings', {}))
    observed = repository_issue_capture.capture(root, provider,
        request=request_projection(selected['request']), settings=settings)
    changes = observed['local']
    resources = resource_digests(root, plan.get('_resources', []))
    definitions = repository_drafting._definitions()
    if changes != drafting.local_changes(root, retain_untracked=True):
        raise ValueError('repository issue local inputs changed during resource capture')
    result = {'version': 1, 'kind': 'repository_issue_snapshot', 'target': copy.deepcopy(selected),
            'head': changes['head'], 'local_head': changes['head'], 'local_tree': changes['content'],
            'paths': changes['paths'], 'instructions': selected['request']['instructions'],
            'settings': settings, 'resource_digests': resources, 'definitions': definitions,
            'repository_changes': changes, 'drafting': observed['drafting'], 'issue_observation': observed,
            'issue_semantics': observed['issue'], 'owned_issue_effect': None,
            'identities': {'kind': 'repository_issue', 'current': True,
                           'repository_id': observed['identity']['repository']['id'],
                           'actor_id': observed['identity']['actor']['id']}}
    return _owned_view(root, provider, plan, result) if 'snapshot' in plan else result


def logical_run(selected, execution):
    validate_target(selected)
    return selected['request'].get('logical_run', 'issue_drafting_' + digest([selected, execution])[:64])


def _validate_immutable(root, plan, execution):
    """Validate the new identity and the exact original fixed compiler shape."""
    if (isinstance(plan, dict) and isinstance(plan.get('tasks'), list) and len(plan['tasks']) == 1
            and plan['tasks'][0].get('kind') == 'publication_audience'):
        _audience_parent(root, plan, execution)
        return plan
    if (not isinstance(plan, dict) or plan.get('format') != FORMAT or plan.get('pr', 'missing') is not None
            or plan.get('fingerprint') != digest({key: value for key, value in plan.items() if key != 'fingerprint'})
            or plan.get('execution_fingerprint') != execution):
        raise ValueError('provider-bound repository issue plan identity differs')
    selected = validate_target(plan.get('target'))
    host, owner, name = selected['repository'].split('/')
    permissions = plan.get('options', {}).get('permissions', {})
    if (plan.get('repository') != {'host': host, 'owner': owner, 'name': name}
            or plan.get('logical_run') != logical_run(selected, execution)
            or plan.get('authorizations') != {key: auth(value) for key, value in selected['request'].get('authorizations', {}).items()}
            or not isinstance(permissions, dict) or set(permissions) - ACTIONS
            or any(type(value) is not bool for value in permissions.values())
            or any(permissions.get(action) is not True for action in plan['authorizations'])):
        raise ValueError('repository issue original request, permissions or repository differs')
    # The original validator still checks the leaf, definitions, helper manifest,
    # runtime, stages, instruction and all read-only task properties. Validate its
    # closed projection only AFTER checking every new authority field above.
    projected = copy.deepcopy(plan)
    request = request_projection(selected['request'])
    request['logical_run'] = plan['logical_run']
    projected['target'] = repository_drafting.target(request, entry='dk-issue')
    projected['authorizations'] = {}
    projected['options']['permissions'] = {key: False for key in permissions}
    projected['fingerprint'] = digest({key: value for key, value in projected.items() if key != 'fingerprint'})
    repository_drafting._validate_immutable(root, projected, execution)
    return plan


def validate_plan(root, provider, plan, execution):
    _validate_immutable(root, plan, execution)
    current = capture(root, provider, {**plan, '_resources': list(plan.get('resources', {}))})
    same_snapshot = (plan.get('snapshot') == current if current['owned_issue_effect'] is None else
        fingerprint(plan['snapshot'], plan['tasks'][0]) == fingerprint(current, plan['tasks'][0]))
    if not same_snapshot or plan.get('resources') != current['resource_digests']:
        raise ValueError('provider-bound repository issue inputs changed or capture differs')
    return plan


def prepare_issue(root, provider, request, controls, execution):
    from .prepare import prepare
    value = subject(root, provider, request, controls, execution)
    return prepare(root, request, controls, execution, provider=provider, repository_issue_subject=value)


def _owner(ledger, plan, reference):
    from .core import read_artifact
    ident = digest(['repository_issue_prepare_binding', plan['logical_run']])
    row = ledger.db.execute('SELECT * FROM operations WHERE id=?', (ident,)).fetchone()
    if row is not None and (dict(row) != {'id': ident, 'kind': 'repository_issue_prepare_binding',
            'input': plan['fingerprint'], 'state': 'complete', 'result': reference}
            or read_artifact(ledger.root, row['result']) != plan
            or ledger.db.execute('SELECT 1 FROM groups LIMIT 1').fetchone()):
        raise ValueError('logical run already initialized for another repository issue plan')
    return ident, row


def bind(ledger, plan, reference, *, existed):
    with ledger.transaction():
        ident, row = _owner(ledger, plan, reference)
        if row is not None:
            return
        if existed or any(ledger.db.execute('SELECT 1 FROM ' + table + ' LIMIT 1').fetchone()
                          for table in repository_drafting._TABLES):
            raise ValueError('unbound existing logical run cannot become a repository issue plan')
        ledger.db.execute('INSERT INTO operations(id,kind,input,state,result) VALUES(?,?,?,?,?)',
                         (ident, 'repository_issue_prepare_binding', plan['fingerprint'], 'complete', reference))


def verify_binding(root, plan, reference):
    from .core import Ledger
    with Ledger(root, plan['logical_run'], None, read_only=True) as ledger:
        if _owner(ledger, plan, reference)[1] is None:
            raise ValueError('repository issue ownership missing')


def bound_plan(ledger):
    row = ledger.db.execute('SELECT * FROM operations WHERE id=?',
        (digest(['repository_issue_prepare_binding', ledger.logical_run]),)).fetchone()
    if row is None:
        raise ValueError('repository issue owner is unavailable')
    plan = read_artifact(ledger.root, row['result'])
    _validate_immutable(ledger.root, plan, plan.get('execution_fingerprint'))
    if _owner(ledger, plan, row['result'])[1] is None:
        raise ValueError('repository issue owner is unavailable')
    return plan


def _audience_parent(root, active, execution):
    """One original parent and one actual retained intent; no task override API."""
    from .core import Ledger, ledger_path, state_directory
    from .publication import Publication
    from .publishing import audience_task
    directory = state_directory(root, missing_ok=True)
    if directory is None or not ledger_path(directory, active['logical_run']).is_file():
        raise ValueError('repository issue audience original owner is unavailable')
    with Ledger(root, active['logical_run'], None, read_only=True) as ledger:
        original = bound_plan(ledger)
        if original['execution_fingerprint'] != execution:
            raise ValueError('repository issue audience execution differs')
        task = active['tasks'][0]
        publication = task.get('publication')
        if not isinstance(publication, dict) or set(publication) != {'id', 'fingerprint'}:
            raise ValueError('repository issue audience intent differs')
        saved = Publication(ledger, None, root, original)._load(publication['id'])
        if saved['intent']['kind'] not in ACTIONS or active != {**original, 'tasks': [audience_task(original, saved)]}:
            raise ValueError('repository issue audience is not the original derived task')
        return original


def fingerprint(snapshot, task):
    if snapshot.get('kind') != 'repository_issue_snapshot':
        raise ValueError('repository issue snapshot kind differs')
    validate_target(snapshot.get('target'))
    # Raw service observations and owned-effect proof remain distinct data.
    # Native semantics are exactly the original context, actual identity and
    # typed leases. A timestamp/counter is never treated as a user-written field.
    fields = {'version', 'kind', 'target', 'head', 'local_head', 'local_tree', 'paths', 'instructions',
              'settings', 'resource_digests', 'definitions', 'repository_changes', 'drafting',
              'issue_observation', 'issue_semantics', 'owned_issue_effect', 'identities'}
    if set(snapshot) != fields:
        raise ValueError('repository issue snapshot semantic schema differs')
    return digest([{key: value for key, value in snapshot.items()
                    if key not in {'issue_observation', 'owned_issue_effect'}}, task])


def input_digest(snapshot):
    """Native semantic input plus separate exact owned-effect proof, not raw noise."""
    fingerprint(snapshot, {})  # Validate the complete closed snapshot schema.
    return digest({key: value for key, value in snapshot.items() if key != 'issue_observation'})


def _owned_view(root, provider, plan, fresh):
    from .core import Ledger, ledger_path, state_directory
    from .publication import Publication
    from .repository_issue_effect import view
    if 'fingerprint' not in plan:
        return fresh
    # _resources is the original observation-only resource-name carrier; it is
    # not a field of the immutable compiler plan or its owner receipt.
    plan = {key: value for key, value in plan.items() if key != '_resources'}
    if (isinstance(plan.get('tasks'), list) and len(plan['tasks']) == 1
            and plan['tasks'][0].get('kind') == 'publication_audience'):
        plan = _audience_parent(root, plan, plan['execution_fingerprint'])
    directory = state_directory(root, missing_ok=True)
    if directory is None or not ledger_path(directory, plan['logical_run']).exists():
        return fresh
    with Ledger(root, plan['logical_run'], None, read_only=True) as ledger:
        if _owner(ledger, plan, read_artifact_owner(ledger, plan))[1] is None:
            return fresh
        rows = ledger.db.execute("SELECT id FROM publication_intents WHERE state='applied' ORDER BY rowid").fetchall()
        if len(rows) > 1:
            raise ValueError('repository issue has more than one applied original publication')
        if not rows:
            return fresh
        saved = Publication(ledger, provider, root, plan)._load(rows[0]['id'])
        # This is fresh original read-only exact-effect observation, not an
        # inference from an applied marker or a receipt alone.
        if not Publication(ledger, provider, root, plan).validate(saved['id'], saved['receipt']):
            raise ValueError('repository issue applied effect no longer matches its full afterimage')
        source = current(ledger, plan['snapshot'], plan['tasks'][0])
        if source is None or saved['intent']['sources'] != [source['report']]:
            raise ValueError('repository issue effect lacks the original accepted native source')
        from .publishing import _retained_audience
        _retained_audience(root, ledger, saved)
        return view(root, plan, fresh, saved)


def read_artifact_owner(ledger, plan):
    row = ledger.db.execute('SELECT result FROM operations WHERE id=?',
        (digest(['repository_issue_prepare_binding', plan['logical_run']]),)).fetchone()
    return row['result'] if row is not None else ''


def alignment(plan, snapshot):
    validate_target(plan.get('target'))
    return repository_drafting.alignment(plan, snapshot)


def guard(plan, operation, inputs, *, native_delivery=False):
    """Only original drafting, exact issue publication and its derived audience."""
    selected = validate_target(plan.get('target'))
    if not isinstance(inputs, dict):
        raise ValueError('repository issue operation inputs must be an object')
    common = {'plan', '_operation'}
    publication = inputs.get('publication')
    if publication:
        allowed = {'claim': {'task', 'payload', 'turns', 'cycle'},
                   'native_accept': {'claim', 'mode', 'round', 'results'},
                   'check_prepare': {'claim', 'agent', 'round'}, 'task_status': {'claim'}}
        if native_delivery and operation in {'accept', 'turn_result'}:
            return  # Only original action.dispatch's native wire supplies this bit.
        if (operation not in allowed or set(inputs) - common - {'publication'} - allowed[operation]
                or operation == 'claim' and (inputs.get('task') != 'publication_audience'
                    or inputs.get('payload', {}) != {})):
            raise ValueError('repository issue audience controls differ from the original fixed stage')
        return  # audience_scope subsequently verifies the actual retained intent/task/source.
    allowed = {'publication_list': {'kind'}, 'publication_prepare': {'proposal'},
               'publication_execute': {'id', 'agent', 'report'}, 'publication_recover': {'id'},
               'publication_record': {'id', 'receipt'}}
    if operation in allowed:
        if set(inputs) - common - allowed[operation] or operation == 'publication_list' and inputs.get('kind', 'ordinary') != 'ordinary':
            raise ValueError('repository issue publication controls are outside its original stage')
        return
    projected = {**plan, 'target': repository_drafting.target(request_projection(selected['request']), entry='dk-issue')}
    repository_drafting.guard(projected, operation, inputs, native_delivery=native_delivery)


def publications(root, provider, ledger, plan, inputs):
    """One exact current draft proposal; this listing never grants publication."""
    if inputs.get('kind', 'ordinary') not in {'ordinary', 'all'}:
        raise ValueError('repository issue permits only its original publication stage')
    _validate_immutable(root, plan, plan.get('execution_fingerprint'))
    if bound_plan(ledger) != plan:
        raise ValueError('repository issue publication parent differs')
    snapshot = capture(root, provider, {**plan, '_resources': list(plan['resources'])})
    planned = drafting.proposal(root, provider, ledger, plan, plan['tasks'][0], snapshot)
    return {'items': [planned['proposal']] if planned['status'] == 'proposed' else []}


def publication_prepare(root, provider, ledger, plan, inputs):
    """Applied/pending originals are only observed, never made fresh attempts."""
    from . import publishing
    from .publication import PublicationError
    proposal = inputs.get('proposal')
    if not isinstance(proposal, dict) or set(proposal) != {'id', 'kind', 'payload', 'sources'} or proposal['kind'] not in ACTIONS:
        raise ValueError('repository issue requires the exact accepted draft proposal')
    if bound_plan(ledger) != plan:
        raise ValueError('repository issue publication parent differs')
    publisher = publishing._publication(root, provider, ledger, plan)
    try:
        saved = publisher._load(proposal['id'])
    except PublicationError:
        saved = None
    if saved is not None and saved['state'] in {'pending', 'applied'}:
        original = saved['intent']
        if proposal != {'id': saved['id'], **{key: original[key] for key in ('kind', 'payload', 'sources')}}:
            raise ValueError('repository issue proposal differs from its retained original')
        return {**{key: saved[key] for key in ('id', 'fingerprint', 'intent')}, 'invoke': False}
    return publishing.publication_prepare(root, provider, ledger, plan, inputs)


def _publication_rows(root, ledger, plan):
    from .publication import FRESH_ATTEMPTS, Publication
    from .repository_issue_effect import data, validate
    publisher = Publication(ledger, None, root, plan)
    rows = ledger.db.execute('SELECT id FROM publication_intents ORDER BY rowid').fetchall()
    if len(rows) > FRESH_ATTEMPTS + 1:
        raise ValueError('repository issue publication history exceeds the original attempt bound')
    result = []
    for row in rows:
        saved = publisher._load(row['id'])
        if saved['intent']['kind'] not in ACTIONS:
            raise ValueError('repository issue contains a foreign publication kind')
        receipt = saved['receipt']
        image = None
        if saved['state'] == 'applied':
            if not isinstance(receipt, dict):
                raise ValueError('repository issue applied receipt is missing')
            image = validate(receipt['result']['repository_issue'])
            if (image['plan_fingerprint'] != plan['fingerprint']
                    or image['intent'] != saved['id'] or image['intent_fingerprint'] != saved['fingerprint']):
                raise ValueError('repository issue applied image association differs')
            if data(plan, saved, image['after']) != image:
                raise ValueError('repository issue retained image does not replay its original effect')
            from .publishing import _retained_audience
            audience = _retained_audience(root, ledger, saved)
            from . import app
            from .core import bounded_json
            from .prepare import CHECKLIST
            report = bounded_json(audience['report'])
            identities = app.verify_evidence(root, report)
            app.verify_findings(report, identities)
            if (not app.verify_report(root, {'checklist': CHECKLIST}, report)
                    or report.get('findings') or report.get('blockers')
                    or not report['audience'].get('evidence')
                    or any(key not in identities for key in report['audience']['evidence'])):
                raise ValueError('repository issue retained audience evidence differs')
        result.append({'id': saved['id'], 'state': saved['state'], 'fingerprint': saved['fingerprint'],
                       'receipt_digest': digest(receipt) if receipt is not None else None,
                       'image_digest': digest(image) if image is not None else None})
    return result


def covered(root, provider, ledger, plan):
    """Current native coverage and original issue effects, under the same end."""
    if bound_plan(ledger) != plan:
        raise ValueError('repository issue coverage parent differs')
    snapshot = capture(root, provider, {**plan, '_resources': list(plan['resources'])})
    retained = current(ledger, snapshot, plan['tasks'][0])
    rows = _publication_rows(root, ledger, plan)
    missing = [] if retained is not None else [plan['tasks'][0]['id']]
    unsettled = [row['id'] for row in rows if row['state'] in {'prepared', 'pending'}]
    if rows and rows[-1]['state'] != 'applied':
        unsettled.append(rows[-1]['id'])
    if retained is not None and not rows:
        proposed = drafting.proposal(root, provider, ledger, plan, plan['tasks'][0], snapshot)
        if proposed['status'] == 'stale':
            raise ValueError('repository issue current draft is stale')
        if proposed['status'] == 'proposed':
            unsettled.append(proposed['proposal']['id'])
    complete = not missing and not unsettled
    return {'target': plan['target'], 'complete': complete, 'missing': missing,
            'reports': [retained['report']] if retained is not None else [],
            'input_digest': input_digest(snapshot), 'publications': rows, 'unsettled': sorted(set(unsettled)),
            'waiting': bool(unsettled), 'settled': complete}


def public_proof(value):
    from .core import ARTIFACT
    fields = {'version', 'kind', 'plan', 'completion_operation', 'plan_fingerprint',
              'logical_run', 'target_digest', 'input_digest', 'reports', 'publications'}
    if (not isinstance(value, dict) or set(value) != fields or type(value['version']) is not int
            or value['version'] != 1 or value['kind'] != 'repository-issue-public-proof-v1'
            or not isinstance(value['plan'], str) or not ARTIFACT.fullmatch(value['plan'])
            or any(not isinstance(value[key], str) or not re.fullmatch(r'[0-9a-f]{64}', value[key])
                   for key in ('completion_operation', 'plan_fingerprint', 'target_digest', 'input_digest'))
            or not isinstance(value['logical_run'], str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value['logical_run'])
            or not isinstance(value['reports'], list) or len(value['reports']) != 1
            or any(not isinstance(row, str) or not ARTIFACT.fullmatch(row) for row in value['reports'])
            or not isinstance(value['publications'], list) or len(value['publications']) > 4):
        raise ValueError('closed original repository issue proof differs')
    for row in value['publications']:
        if (not isinstance(row, dict) or set(row) != {'id', 'state', 'fingerprint', 'receipt_digest', 'image_digest'}
                or row['state'] not in {'applied', 'not_applied', 'blocked'} or not isinstance(row['id'], str)
                or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', row['id'])
                or not isinstance(row['fingerprint'], str) or not re.fullmatch(r'[0-9a-f]{64}', row['fingerprint'])
                or any((row[key] is None and row['state'] == 'applied') or row[key] is not None
                       and (not isinstance(row[key], str) or not re.fullmatch(r'[0-9a-f]{64}', row[key]))
                       for key in ('receipt_digest', 'image_digest'))):
            raise ValueError('repository issue proof contains an unsettled or malformed effect')
    if value['publications'] and value['publications'][-1]['state'] != 'applied':
        raise ValueError('repository issue proof has no completed final publication')
    return value


def retained_snapshot(root, ledger, plan):
    """Rebuild original verified semantics from owned canonical history, no RPC."""
    from .publication import Publication
    from .repository_issue_effect import view
    if bound_plan(ledger) != plan:
        raise ValueError('repository issue retained plan owner differs')
    observed = repository_issue_capture.replay(root, plan['snapshot']['issue_observation'])
    provider = repository_issue_capture._Replay(observed)
    snapshot = capture(root, provider, {'target': plan['target'], 'settings': plan['settings'],
                                       '_resources': list(plan['resources'])})
    if snapshot != plan['snapshot'] or provider.position != len(observed['reads']):
        raise ValueError('repository issue original retained source changed')
    rows = ledger.db.execute("SELECT id FROM publication_intents WHERE state='applied' ORDER BY rowid").fetchall()
    if len(rows) > 1:
        raise ValueError('repository issue retained history contains multiple applied effects')
    if not rows:
        return snapshot
    saved = Publication(ledger, None, root, plan)._load(rows[0]['id'])
    from .repository_issue_effect import validate
    image = validate(saved['receipt']['result']['repository_issue'])
    replay = copy.deepcopy(observed)
    if saved['intent']['kind'] == 'edit_issue':
        for row in replay['reads']:
            if '/issues/' in row['path']:
                row['value'] = copy.deepcopy(image['after'])
    provider = repository_issue_capture._Replay(replay)
    fresh = capture(root, provider, {'target': plan['target'], 'settings': plan['settings'],
                                    '_resources': list(plan['resources'])})
    if provider.position != len(replay['reads']):
        raise ValueError('repository issue retained afterimage sequence differs')
    return view(root, plan, fresh, saved)


def retained_covered(root, ledger, plan):
    """Completed native/receipt history; never a fresh service-state assertion."""
    snapshot = retained_snapshot(root, ledger, plan)
    retained = current(ledger, snapshot, plan['tasks'][0])
    rows = _publication_rows(root, ledger, plan)
    unsettled = [row['id'] for row in rows if row['state'] in {'prepared', 'pending'}]
    if rows and rows[-1]['state'] != 'applied':
        unsettled.append(rows[-1]['id'])
    # A supplied proof must still match its durable original completion below;
    # this read cannot newly complete an authorized but unexecuted publication.
    action = 'edit_issue' if snapshot['drafting']['evidence']['number'] is not None else 'create_issue'
    if not rows and plan['authorizations'].get(action) and plan['options']['permissions'].get(action) is True:
        value = drafting.current(root, ledger, plan, plan['tasks'][0], snapshot)
        final = value[1]['draft'] if value is not None else None
        unchanged = (action == 'edit_issue' and final is not None
            and all((snapshot['drafting']['evidence']['current'].get(key) or '') == final[key]
                    for key in ('title', 'body')) and not any(key in final for key in ('labels', 'assignees')))
        if not unchanged:
            raise ValueError('repository issue authorized publication has no retained completed effect')
    if retained is not None:
        from .publication import Publication
        publisher = Publication(ledger, None, root, plan)
        if any(publisher._load(row['id'])['intent']['sources'] != [retained['report']]
               for row in rows if row['state'] == 'applied'):
            raise ValueError('repository issue applied effect does not own its original accepted native source')
    complete = retained is not None and not unsettled
    return {'target': plan['target'], 'complete': complete,
            'missing': [] if retained is not None else [plan['tasks'][0]['id']],
            'reports': [retained['report']] if retained is not None else [],
            'input_digest': input_digest(snapshot), 'publications': rows,
            'unsettled': sorted(set(unsettled)), 'waiting': bool(unsettled), 'settled': complete}


def completion(root, provider, ledger, plan, *, plan_reference=None, operation=None):
    return _completion(root, ledger, plan, covered(root, provider, ledger, plan), plan_reference, operation)


def retained_completion(root, ledger, plan, *, plan_reference, operation):
    return _completion(root, ledger, plan, retained_covered(root, ledger, plan), plan_reference, operation)


def _completion(root, ledger, plan, result, plan_reference, operation):
    value = {**result, 'kind': 'repository_issue_completion', 'ready': False, 'clean_review': False,
             'verified': False, 'provisional': {'provisional': False, 'kind': 'not_applicable_repository'},
             'unresolved': [], 'withheld': result['unsettled']}
    if plan_reference is not None or operation is not None:
        if (read_artifact(root, plan_reference) != plan or _owner(ledger, plan, plan_reference)[1] is None
                or not isinstance(operation, str) or not re.fullmatch(r'[0-9a-f]{64}', operation)):
            raise ValueError('repository issue original completion plan or operation differs')
        value['repository_drafting'] = public_proof({
            'version': 1, 'kind': 'repository-issue-public-proof-v1', 'plan': plan_reference,
            'completion_operation': operation, 'plan_fingerprint': plan['fingerprint'],
            'logical_run': plan['logical_run'], 'target_digest': digest(plan['target']),
            'input_digest': result['input_digest'], 'reports': result['reports'],
            'publications': result['publications']}) if result['complete'] else None
        if value['repository_drafting'] is not None:
            reader_output(readback_payload(root, ledger, plan, value['repository_drafting']))
    return value


def readback_payload(root, ledger, plan, proof):
    """The original reader's complete DATA result, before protocol encoding."""
    public_proof(proof)
    wrapper = read_artifact(root, proof['reports'][0])
    publications = []
    for item in proof['publications']:
        row = ledger.db.execute('SELECT receipt FROM publication_intents WHERE id=?', (item['id'],)).fetchone()
        receipt = bounded_json(row['receipt']) if row and row['receipt'] else None
        publications.append({'id': item['id'], 'state': item['state'], 'receipt': receipt})
    return {'complete': True, 'ready': False, 'clean_review': False, 'provisional': False,
            'local_draft': wrapper['report']['deliverables']['draft'], 'repository': plan['target']['repository'],
            'logical_run': plan['logical_run'], 'plan': proof['plan'], 'reports': proof['reports'], 'proof': proof,
            'publications': publications, 'remote_observation': 'retained-original-completion'}


def reader_output(result, *, landlock_abi=READER_ABI_MAX):
    """Bound the full wire encoding; default reserves the ABI's largest field."""
    if type(landlock_abi) is not int or not 3 <= landlock_abi <= READER_ABI_MAX:
        raise ValueError('original reader ABI field differs')
    output = canonical({'version': 1, 'kind': 'repository-issue-reader-v1',
                        'result': result, 'landlock_abi': landlock_abi}) + b'\n'
    if len(output) > MAX_JSON:
        raise ValueError('original reader response exceeds byte bound')
    return output


def assignment(ledger, plan, task, claim, value):
    """Join original delivery to the original route, rather than another valid graph."""
    from . import app
    audience = task.get('kind') == 'publication_audience'
    if audience:
        _audience_parent(ledger.root, plan, plan['execution_fingerprint'])
    snapshot = value.get('snapshot', {})
    invocation = value.get('invocation')
    if (value.get('format') != FORMAT or value.get('claim') != claim['id'] or value.get('task') != task
            or value.get('instructions') != plan['instructions'] or value.get('settings') != plan['settings']
            or snapshot.get('kind') != 'repository_issue_snapshot' or snapshot.get('target') != plan['target']
            or snapshot.get('instructions') != plan['instructions'] or snapshot.get('settings') != plan['settings']
            or snapshot.get('definitions') != plan['definitions'] or snapshot.get('resource_digests') != plan['resources']
            or (not audience and value.get('drafting') != snapshot.get('drafting'))
            or (audience and 'drafting' in value) or value.get('authorization') != plan['authorizations']
            or value.get('findings') != [] or value.get('verified_existing_fixes') != {}
            or type(invocation) is not int or invocation < 0 or not isinstance(value.get('payload'), dict)
            or claim['task'] != task['id'] or task != plan['tasks'][0]):
        raise ValueError('repository drafting original assignment association differs')
    fingerprint = app._fingerprint(snapshot, task)
    if value['payload']:
        fingerprint = digest([fingerprint, value['payload']])
    fingerprint = digest([fingerprint, invocation])
    key = 'claim_' + digest([plan['logical_run'], task['id'], fingerprint, invocation])
    if claim['fingerprint'] != fingerprint or claim['id'] != key:
        raise ValueError('repository drafting original claim route differs')
    expected = app._initial_assignment(ledger.root, None, ledger, plan, task, snapshot,
                                       value['payload'], key, invocation)
    if not audience:
        expected['drafting'] = snapshot['drafting']
    if value != expected:
        raise ValueError('repository drafting complete original assignment differs')
    return value


def current(ledger, snapshot, task, *, claim_id=None):
    """One canonical accepted chain, with original native evidence and current inputs."""
    from . import app
    plan = bound_plan(ledger)
    audience = task.get('kind') == 'publication_audience'
    if audience:
        active = {**plan, 'tasks': [task]}
        _audience_parent(ledger.root, active, plan['execution_fingerprint'])
        plan = active
    wanted = app._fingerprint(snapshot, task)
    if claim_id is None:
        rows = ledger.db.execute("SELECT * FROM claims WHERE task=? AND state='complete' AND coverage=? ORDER BY rowid DESC",
                                 (task['id'], wanted)).fetchall()
        if not rows:
            return None
        claim = dict(rows[0])
    else:
        claim = app._claim(ledger, claim_id)
        if claim['task'] != task['id'] or claim['state'] != 'complete' or claim['coverage'] != wanted:
            return None
    delivered = assignment(ledger, plan, task, claim, read_artifact(ledger.root, claim['assignment']))
    wrapper = read_artifact(ledger.root, claim['report'])
    accepted = ledger.db.execute('SELECT * FROM accepted_reports WHERE reference=?', (claim['report'],)).fetchone()
    if not isinstance(wrapper, dict) or set(wrapper) != {'claim', 'agent', 'round', 'report'}:
        raise ValueError('repository drafting native report wrapper differs')
    submission = ledger.db.execute('SELECT * FROM submissions WHERE claim_id=? AND round=?',
                                    (claim['id'], wrapper['round'])).fetchone()
    latest = ledger.db.execute('SELECT max(round) FROM submissions WHERE claim_id=?', (claim['id'],)).fetchone()[0]
    if (type(wrapper['round']) is not int or not 0 <= wrapper['round'] <= 3 or wrapper['round'] != latest
            or wrapper['claim'] != claim['id'] or wrapper['agent'] != claim['agent'] or not accepted or not submission
            or not re.fullmatch(r'agent_[a-f0-9]{32}', claim['agent'])
            or accepted['task'] != task['id'] or accepted['kind'] != task['kind']
            or accepted['fingerprint'] != claim['coverage'] or accepted['agent'] != claim['agent']
            or submission['agent'] != claim['agent'] or submission['report'] != accepted['report']
            or app.bounded_json(accepted['report']) != wrapper['report']):
        raise ValueError('repository drafting accepted native association differs')
    app.verify_evidence(ledger.root, wrapper['report'])
    app.verify_findings(wrapper['report'], {row['id'] for row in wrapper['report']['evidence']})
    if not app.verify_report(ledger.root, task, wrapper['report']):
        raise ValueError('repository drafting accepted report is incomplete')
    if not audience:
        drafting.check(ledger.root, plan, wrapper['report'], delivered)
    return claim



def checkpoint(operation, root, provider, ledger, plan, inputs, output):
    """Validate current claims/effects or the original prepared intent."""
    from . import app
    if operation in {'publication_prepare', 'publication_execute', 'publication_recover', 'publication_record'}:
        from .publishing import _publication, validate_operation
        if operation == 'publication_prepare':
            saved = _publication(root, provider, ledger, plan)._load(output['id'])
            return (output.get('fingerprint') == saved['fingerprint'] and output.get('intent') == saved['intent']
                    and (not output.get('invoke') or saved['state'] == 'prepared'))
        return bool(validate_operation(root, provider, ledger, plan, inputs, output))
    if inputs.get('publication'):
        from .publishing import audience_scope
        plan, inputs = audience_scope(root, provider, ledger, plan, operation, inputs)
    if operation == 'publication_list':
        return output == publications(root, provider, ledger, plan, inputs)
    if operation in {'coverage', 'completion'}:
        expected = (covered(root, provider, ledger, plan) if operation == 'coverage' else
                    completion(root, provider, ledger, plan, plan_reference=inputs['plan'], operation=inputs['_operation']))
        return canonical(output) == canonical(expected) if operation == 'completion' else output == expected
    snapshot = app._snapshot(root, provider, plan)
    if operation == 'alignment_gate':
        return output == alignment(plan, snapshot)
    ident = output.get('claim') if operation == 'claim' else inputs['claim']
    claim = app._claim(ledger, ident)
    task = app._task(plan, claim['task'])
    delivered = assignment(ledger, plan, task, claim, read_artifact(root, claim['assignment']))
    if claim['state'] == 'complete':
        retained = current(ledger, snapshot, task, claim_id=ident)
        if retained is None:
            return False
        if operation == 'check_prepare' or operation == 'native_accept' and not output.get('complete'):
            return False  # A completed session never authorizes an old continuation.
        if operation in {'native_accept', 'task_status'} or operation == 'claim' and not output.get('invoke'):
            if output.get('report') != claim['report'] or output.get('claim') != claim['id']:
                return False
        if operation == 'native_accept':
            from action import native_acceptance
            selected, delivered_inputs = native_acceptance(inputs)
            wrapper = read_artifact(root, claim['report'])
            return (selected['agent'] == wrapper['agent'] and app.decode_native_report(selected.get('report')) == wrapper['report']
                    and delivered_inputs.get('round', 0) == wrapper['round'] and output.get('agent') == wrapper['agent'])
        return True
    if claim['state'] not in {'claimed', 'incomplete'} or not app.continuation_current(root, provider, ledger, plan, claim, delivered):
        return False
    if operation == 'claim':
        return output.get('invoke') is True and output.get('task_input') == delivered
    if operation == 'check_prepare':
        if claim['state'] != 'incomplete' or claim['agent'] != inputs['agent']:
            return False
        from .checklist import prepare
        return output == prepare(root, provider, ledger, plan, inputs)
    if operation == 'native_accept':
        from action import native_acceptance
        selected, delivered_inputs = native_acceptance(inputs)
        if claim['agent'] != selected['agent'] or output.get('agent') != claim['agent']:
            return False
        if output.get('retry'):
            failure = ledger.db.execute('SELECT * FROM native_failures WHERE claim_id=? AND round=?',
                (claim['id'], int(inputs.get('mode', 'initial') == 'retry'))).fetchone()
            reservation = ledger.db.execute('SELECT * FROM reservations WHERE name=? AND operation=?',
                ('native-retry:' + claim['id'], 'original-session-retry')).fetchone()
            return bool(failure and reservation and reservation['amount'] == 1
                and failure['agent'] == selected['agent'] and failure['classification'] == selected.get('failure_class')
                and failure['unsafe'] == selected.get('unsafe_failure_class', '')
                and failure['diagnostic'] == selected.get('error', '')
                and output.get('task_input', {}).get('assignment_reference') == claim['assignment'])
        wrapper = read_artifact(root, claim['report'])
        round_number = delivered_inputs.get('round', 0)
        submission = ledger.db.execute('SELECT * FROM submissions WHERE claim_id=? AND round=?',
            (claim['id'], round_number)).fetchone()
        rejection = ledger.db.execute('SELECT * FROM report_rejections WHERE claim_id=? AND round=?',
            (claim['id'], round_number)).fetchone()
        raw_report = selected.get('report')
        report = app.decode_native_report(raw_report)
        retained_report = wrapper.get('report')
        return bool(output.get('report') == claim['report'] and wrapper.get('claim') == claim['id']
            and wrapper.get('agent') == claim['agent'] and wrapper.get('round') == round_number
            and retained_report == report
            and (submission and submission['agent'] == claim['agent'] and app.bounded_json(submission['report']) == report
                 or rejection and rejection['agent'] == claim['agent'] and app.bounded_json(rejection['report']) == raw_report)
            and output.get('complete') is False)
    return False
