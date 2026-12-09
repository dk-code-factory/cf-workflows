"""Typed issue effect image inside the existing exact-intent receipt.

This DATA is produced only by the original Publication observer's actual issue
GET/list response. It neither dispatches a write nor replaces native-source,
independent audience, permission, intent or original-owner verification.
"""
import copy
import re

from . import repository_issue_capture as capture
from .core import ARTIFACT, digest

KIND = 'repository-issue-effect-image-v1'
FIELDS = frozenset({'title', 'body', 'labels', 'assignees'})


def _assignee_alias(raw):
    if 'assignee' in raw and (raw['assignee'] is not None or raw['assignees']):
        if not isinstance(raw['assignee'], dict) or raw['assignee'] not in raw['assignees']:
            raise ValueError('repository issue singular assignee differs from its actual array')


def data(plan, saved, actual):
    from .repository_issue import ACTIONS, validate_target
    selected = validate_target(plan.get('target'))
    intent = saved['intent']
    observed = plan['snapshot']['issue_observation']
    identity = observed['identity']
    kind = intent.get('kind')
    payload = intent.get('payload')
    if (kind not in ACTIONS or not isinstance(payload, dict)
            or intent.get('run') != plan['logical_run'] or intent.get('pr', 'missing') is not None
            or intent.get('repository') != selected['repository']
            or intent.get('authorization') != plan['authorizations'].get(kind)
            or plan['options']['permissions'].get(kind) is not True
            or intent.get('action') != kind or intent.get('permission') != kind
            or intent.get('actor_id') != identity['actor']['id']
            or intent.get('actor_login') != identity['actor']['login']
            or intent.get('repository_id') != identity['repository']['id']
            or not isinstance(intent.get('sources'), list) or len(intent['sources']) != 1
            or not isinstance(intent['sources'][0], str) or not ARTIFACT.fullmatch(intent['sources'][0])
            or saved.get('fingerprint') != digest(intent)):
        raise ValueError('repository issue effect has no exact original intent association')
    if (kind == 'create_issue' and set(payload) != FIELDS
            or kind == 'edit_issue' and (not {'number'} < set(payload)
                or set(payload) - FIELDS - {'number'})):
        raise ValueError('repository issue effect payload schema differs')
    number = payload.get('number', actual.get('number'))
    capture._positive(number, 'effect issue number')
    after_raw = capture._issue(capture._data(actual), selected['repository'], number)
    after = capture.issue_semantics(after_raw)
    before = observed['issue']
    before_rows = [row['value'] for row in observed['reads'] if '/issues/' in row['path']]
    before_raw = before_rows[-1] if before_rows else None
    if 'assignees' in payload:
        _assignee_alias(after_raw)
        if before is not None:
            _assignee_alias(before_raw)
    if kind == 'edit_issue':
        if (not isinstance(before, dict) or before['id'] != intent.get('issue_id')
                or before['number'] != number or after['id'] != before['id']):
            raise ValueError('repository issue effect target is not the captured original issue')
        for key in before:
            if key == 'observed_fields':
                before_fields, after_fields = before[key], after[key]
                written = set(payload) | ({'assignee'} if 'assignees' in payload else set())
                if ({name: item for name, item in before_fields.items() if name not in written}
                        != {name: item for name, item in after_fields.items() if name not in written}):
                    raise ValueError('repository issue untouched full semantic observation changed')
                continue
            if key not in FIELDS or key not in payload:
                if before[key] != after[key]:
                    raise ValueError('repository issue untouched semantic field changed: ' + key)
    elif before is not None or after['user']['id'] != intent['actor_id']:
        raise ValueError('repository issue creation did not observe its actual original actor')
    for key in FIELDS & set(payload):
        wanted = payload[key]
        actual_value = after[key]
        if key == 'labels':
            wanted = sorted(wanted)
        elif key == 'assignees':
            wanted, actual_value = sorted(wanted), sorted(actor['login'] for actor in actual_value)
        if actual_value != wanted:
            raise ValueError('repository issue effect does not match its written field: ' + key)
    response = saved.get('response')
    # Original _validate_receipt supplies its minimal retained result to
    # _observe. That is distinct from an actual full HTTP acknowledgement.
    receipt_image = response.get('repository_issue') if isinstance(response, dict) else None
    if response is not None and receipt_image is None and after_raw != response:
        raise ValueError('repository issue current full image differs from acknowledged response')
    previous = ((saved.get('receipt') or {}).get('result') or {}).get('repository_issue')
    if previous is not None:
        validate(previous)
        if previous['after'] != after_raw:
            raise ValueError('repository issue current full image differs from retained afterimage')
    image = {'version': 1, 'kind': KIND, 'target_digest': digest(selected),
             'plan_fingerprint': plan['fingerprint'], 'intent': saved['id'],
             'intent_fingerprint': saved['fingerprint'], 'source': intent['sources'][0],
             'actor': copy.deepcopy(identity['actor']), 'repository': copy.deepcopy(identity['repository']),
             'written_fields': sorted(FIELDS & set(payload)), 'before': copy.deepcopy(before_raw),
             'after': after_raw, 'before_semantics': copy.deepcopy(before), 'after_semantics': after}
    validate(image)
    if receipt_image is not None and receipt_image != image:
        raise ValueError('repository issue original receipt image differs from fresh regeneration')
    return image


def validate(image):
    fields = {'version', 'kind', 'target_digest', 'plan_fingerprint', 'intent', 'intent_fingerprint',
              'source', 'actor', 'repository', 'written_fields', 'before', 'after',
              'before_semantics', 'after_semantics'}
    if (not isinstance(image, dict) or set(image) != fields or type(image['version']) is not int
            or image['version'] != 1 or image['kind'] != KIND
            or any(not isinstance(image[key], str) or not re.fullmatch(r'[0-9a-f]{64}', image[key])
                   for key in ('target_digest', 'plan_fingerprint', 'intent_fingerprint'))
            or not isinstance(image['intent'], str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', image['intent'])
            or not isinstance(image['source'], str) or not ARTIFACT.fullmatch(image['source'])
            or not isinstance(image['actor'], dict) or set(image['actor']) != {'id', 'login'}
            or type(image['actor']['id']) is not int or image['actor']['id'] <= 0
            or not isinstance(image['actor']['login'], str) or not capture._LOGIN.fullmatch(image['actor']['login'])
            or not isinstance(image['repository'], dict) or set(image['repository']) != {'id', 'name'}
            or type(image['repository']['id']) is not int or image['repository']['id'] <= 0
            or not isinstance(image['repository']['name'], str)
            or not re.fullmatch(r'[a-z0-9.-]+/[a-z0-9_.-]+/[a-z0-9_.-]+', image['repository']['name'])
            or not isinstance(image['written_fields'], list)
            or image['written_fields'] != sorted(set(image['written_fields']))
            or not set(image['written_fields']) <= FIELDS
            or image['after_semantics'] != capture.issue_semantics(image['after'])
            or (image['before'] is None) != (image['before_semantics'] is None)
            or image['before'] is not None and image['before_semantics'] != capture.issue_semantics(image['before'])):
        raise ValueError('repository issue effect image schema or semantic projection differs')
    capture._issue(image['after'], image['repository']['name'], image['after']['number'])
    if image['before'] is not None:
        capture._issue(image['before'], image['repository']['name'], image['before']['number'])
    return image


def view(root, plan, fresh, saved):
    """Reuse native BEFORE semantics only after the caller verifies fresh effect.

    The complete actual AFTER observation is retained in ``issue_observation``;
    it is never overwritten with a fabricated pre-write HTTP response.
    """
    from .repository_issue import fingerprint
    receipt = saved['receipt']
    image = validate(receipt['result']['repository_issue'])
    if (image['plan_fingerprint'] != plan['fingerprint']
            or image['target_digest'] != digest(plan['target'])
            or image['intent'] != saved['id'] or image['intent_fingerprint'] != saved['fingerprint']
            or image['source'] not in saved['intent']['sources']
            or fresh['issue_observation']['identity'] != {'actor': image['actor'], 'repository': image['repository']}):
        raise ValueError('repository issue effect does not belong to this original capture')
    adjusted = copy.deepcopy(fresh)
    if saved['intent']['kind'] == 'edit_issue':
        rows = [row for row in fresh['issue_observation']['reads'] if '/issues/' in row['path']]
        if not rows or any(row['value'] != image['after'] for row in rows):
            raise ValueError('repository issue fresh full observation differs from retained afterimage')
        replay = copy.deepcopy(fresh['issue_observation'])
        for row in replay['reads']:
            if '/issues/' in row['path']:
                # Project admitted fields and their verified response alias.
                # Service timestamps/counters remain actual AFTER data.
                for key in image['written_fields']:
                    row['value'][key] = copy.deepcopy(image['before'].get(key))
                if 'assignees' in image['written_fields']:
                    _assignee_alias(image['after'])
                    _assignee_alias(image['before'])
                    if 'assignee' in image['before']:
                        row['value']['assignee'] = copy.deepcopy(image['before']['assignee'])
                    else:
                        row['value'].pop('assignee', None)
        provider = capture._Replay(replay)
        observed = capture.capture(root, provider, request=replay['request'], settings=replay['settings'])
        if provider.position != len(replay['reads']):
            raise ValueError('repository issue owned-view read sequence differs')
        adjusted['drafting'] = observed['drafting']
        adjusted['issue_semantics'] = observed['issue']
    adjusted['owned_issue_effect'] = {'intent': saved['id'], 'fingerprint': saved['fingerprint'],
                                    'image_digest': digest(image)}
    if fingerprint(adjusted, plan['tasks'][0]) != fingerprint(plan['snapshot'], plan['tasks'][0]):
        raise ValueError('repository issue inputs changed beyond the exact owned effect')
    return adjusted
