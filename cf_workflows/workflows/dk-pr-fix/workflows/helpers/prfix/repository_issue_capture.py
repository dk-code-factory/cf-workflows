"""Provider-bound repository issue drafting observations; data, never authority.

The caller must obtain its provider from the installed source and carry the
original caller end. Neither these observations nor a self-consistent capture
authorize a claim, native execution or an issue write.
"""
import copy
import json
import re

from . import drafting, repository_drafting
from .core import MAX_JSON, canonical

KIND = 'repository-issue-capture-v1'
_LOGIN = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})(?:\[bot\])?')


def _data(value):
    raw = canonical(value)
    if len(raw) > MAX_JSON:
        raise ValueError('repository issue observation exceeds JSON bound')
    return json.loads(raw)


def _positive(value, label):
    if type(value) is not int or value <= 0:
        raise ValueError('repository issue ' + label + ' unavailable')
    return value


def _identity(provider, repository):
    actor = _data(provider.request('GET', 'user'))
    remote = _data(provider.request('GET', 'repos/' + repository.split('/', 1)[1]))
    if (not isinstance(actor, dict) or not isinstance(remote, dict)
            or not isinstance(actor.get('login'), str) or not _LOGIN.fullmatch(actor['login'])
            or not isinstance(remote.get('full_name'), str)
            or remote['full_name'].lower() != repository.split('/', 1)[1]):
        raise ValueError('repository issue actor or repository association differs')
    return {'actor': {'id': _positive(actor.get('id'), 'actor'), 'login': actor['login']},
            'repository': {'id': _positive(remote.get('id'), 'repository'),
                           'name': repository}}


def _issue(value, repository, number):
    host, name = repository.split('/', 1)
    if (not isinstance(value, dict) or type(value.get('number')) is not int
            or value['number'] != number or 'pull_request' in value
            or not isinstance(value.get('title'), str)
            or value.get('body') is not None and not isinstance(value.get('body'), str)
            or not isinstance(value.get('html_url'), str)
            or value['html_url'].lower() != f'https://{host}/{name}/issues/{number}'):
        raise ValueError('repository issue update target differs or is a pull request')
    _positive(value.get('id'), 'issue')
    return value


def issue_semantics(value):
    """Original consumed draft fields plus immutable target/state/metadata leases.

    Other raw service fields remain in the observation. They are not silently
    promoted to native-input semantics (nor normalized as if the user wrote
    them); the fixed original context builder below owns that semantic boundary.
    """
    author = value.get('user')
    if (value.get('state') not in ('open', 'closed') or not isinstance(author, dict)
            or not isinstance(author.get('login'), str) or not _LOGIN.fullmatch(author['login'])
            or not isinstance(value.get('labels'), list) or not isinstance(value.get('assignees'), list)):
        raise ValueError('repository issue state, author or metadata unavailable')
    labels, assignees = [], []
    for label in value['labels']:
        if not isinstance(label, dict) or not isinstance(label.get('name'), str) or not label['name']:
            raise ValueError('repository issue existing label is malformed')
        labels.append(label['name'])
    for actor in value['assignees']:
        if not isinstance(actor, dict) or not isinstance(actor.get('login'), str) or not _LOGIN.fullmatch(actor['login']):
            raise ValueError('repository issue existing assignee is malformed')
        assignees.append({'id': _positive(actor.get('id'), 'assignee'), 'login': actor['login']})
    if len(set(labels)) != len(labels) or len({actor['id'] for actor in assignees}) != len(assignees):
        raise ValueError('repository issue existing metadata is duplicated')
    return {key: copy.deepcopy(value[key]) for key in ('id', 'number', 'html_url', 'state', 'title')} | {
        'body': value.get('body') or '',
        'user': {'id': _positive(author.get('id'), 'author'), 'login': author['login']},
        'labels': sorted(labels), 'assignees': sorted(assignees, key=lambda actor: actor['id']),
        # Additional fields are unchanged observation leases, not prompt inputs.
        # Exclude the service update timestamp from these leases; complete raw
        # responses still retain it separately.
        'observed_fields': {key: copy.deepcopy(item) for key, item in value.items() if key != 'updated_at'}}


class _Reads:
    """Only the finite original context reads, retaining their detached results."""
    def __init__(self, provider, repository, number):
        self.provider, self.repository, self.number = provider, repository, number
        self.repo = 'repos/' + repository.split('/', 1)[1]
        self.rows = []

    def pages(self, path):
        if path not in (self.repo + '/labels?per_page=100', self.repo + '/assignees?per_page=100'):
            raise ValueError('repository issue metadata read outside original routes')
        value = _data(self.provider.pages(path))
        field = 'name' if '/labels?' in path else 'login'
        if (not isinstance(value, list) or any(not isinstance(row, dict)
                or not isinstance(row.get(field), str) or not row[field]
                or '\0' in row[field] for row in value)):
            raise ValueError('repository issue metadata listing is malformed')
        self.rows.append({'method': 'GET', 'path': path, 'value': value})
        return copy.deepcopy(value)

    def request(self, method, path, payload=None):
        if (self.number is None or method != 'GET' or payload is not None
                or path != self.repo + '/issues/' + str(self.number)):
            raise ValueError('repository issue context cannot write or read another target')
        value = _issue(_data(self.provider.request(method, path)), self.repository, self.number)
        self.rows.append({'method': method, 'path': path, 'value': value})
        return copy.deepcopy(value)


def capture(root, provider, *, request, settings):
    """Capture original issue context with actual numeric remote and local identity.

    ``request`` is the exact repository/instructions/logical_run projection;
    ``settings`` is the original resolved drafting settings. The future typed
    subject must independently bind the complete request and authorizations.
    This function cannot replace that association or the publication journal.
    """
    request, settings = _data(request), _data(settings)
    repository_drafting.validate_request(request)
    if (not isinstance(settings, dict) or set(settings) - {'drafting'}
            or not isinstance(settings.get('drafting', {}), dict)
            or set(settings.get('drafting', {})) - {'dk-issue'}):
        raise ValueError('repository issue settings belong to dk-issue only')
    plan = {'pr': None, 'target': repository_drafting.target(request, entry='dk-issue'),
            'instructions': request['instructions'], 'settings': settings}
    _, requested = drafting.settings(plan, 'dk-issue')
    before = drafting.local_changes(root, retain_untracked=True)
    identity = _identity(provider, request['repository'])
    reads = _Reads(provider, request['repository'], requested['issue'])
    context = drafting.context(root, reads, plan, {'skill': 'draft-issue'}, {'paths': before['paths']})
    semantics = None
    if requested['issue'] is not None:
        original = next(row['value'] for row in reads.rows if row['path'].endswith('/issues/' + str(requested['issue'])))
        current = reads.request('GET', reads.repo + '/issues/' + str(requested['issue']))
        if current != original:
            raise ValueError('repository issue changed during capture')
        semantics = issue_semantics(current)
    if identity != _identity(provider, request['repository']):
        raise ValueError('repository issue actor or repository changed during capture')
    for row in tuple(reads.rows):
        if row['path'].endswith(('/labels?per_page=100', '/assignees?per_page=100')):
            if reads.pages(row['path']) != row['value']:
                raise ValueError('repository issue metadata changed during capture')
    original_reads = _Replay({'identity': identity, 'reads': reads.rows})
    if context != drafting.context(root, original_reads, plan, {'skill': 'draft-issue'},
                                   {'paths': before['paths']}):
        raise ValueError('repository issue local sources changed during capture')
    if before != drafting.local_changes(root, retain_untracked=True):
        raise ValueError('repository issue local sources changed during capture')
    return _data({'version': 1, 'kind': KIND, 'request': request, 'settings': settings,
                  'identity': identity, 'local': before, 'drafting': context, 'reads': reads.rows,
                  'issue': semantics})


class _Replay:
    """Exact finite DATA replay; obtaining this object proves no remote fact."""
    def __init__(self, value):
        self.value, self.position = _data(value), 0

    def request(self, method, path, payload=None):
        if method != 'GET' or payload is not None:
            raise ValueError('repository issue replay is read-only')
        identity = self.value['identity']
        if path == 'user':
            return copy.deepcopy(identity['actor'])
        if path == 'repos/' + identity['repository']['name'].split('/', 1)[1]:
            return {'id': identity['repository']['id'], 'full_name': identity['repository']['name'].split('/', 1)[1]}
        return self.pages(path)

    def pages(self, path):
        rows = self.value['reads']
        if self.position >= len(rows) or rows[self.position]['path'] != path or rows[self.position]['method'] != 'GET':
            raise ValueError('repository issue replay read sequence differs')
        value = copy.deepcopy(rows[self.position]['value'])
        self.position += 1
        return value


def replay(root, value):
    """Recompute original local/context semantics from captured DATA, not authority."""
    expected = {'version', 'kind', 'request', 'settings', 'identity', 'local', 'drafting', 'reads', 'issue'}
    if (not isinstance(value, dict) or set(value) != expected or type(value['version']) is not int
            or value['version'] != 1 or value['kind'] != KIND):
        raise ValueError('repository issue replay schema differs')
    provider = _Replay(value)
    observed = capture(root, provider, request=value['request'], settings=value['settings'])
    if observed != value or provider.position != len(value['reads']):
        raise ValueError('repository issue captured data or original local context differs')
    return observed
