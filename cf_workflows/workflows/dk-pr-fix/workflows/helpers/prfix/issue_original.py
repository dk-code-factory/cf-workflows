"""Fixed ISSUE original journal bytes and closed shapes; no execution authority."""
try:
    from . import persistence
except ImportError:  # Source captured by the host loader.
    persistence = globals()['_PERSISTENCE']
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import stat

LIMIT = 1 << 20
ENTRIES = ('dk-issue-alternatives', 'dk-alternatives-review')
TARGET = 'workflows/issue-alternatives-repository.yml'
HEX = re.compile(r'[0-9a-f]{64}\Z')
REFERENCE = re.compile(r'requests/([0-9a-f]{64})\.json\Z')


def require(test, message):
    if not test:
        raise ValueError('issue original: ' + message)


canonical = persistence.canonical


digest = persistence.digest


def fields(value, names):
    require(type(value) is dict and set(value) == set(names), 'closed fields differ')
    return value


def text(value):
    require(type(value) is str and value.strip() and '\0' not in value, 'invalid text')
    value.encode('utf-8')
    return value


def sha(value):
    require(type(value) is str and HEX.fullmatch(value), 'invalid digest')
    return value


def absolute(value):
    text(value)
    require(value.startswith('/') and str(Path(value)) == value and '\\' not in value and
            all(part not in ('', '.', '..') for part in value.split('/')[1:]), 'noncanonical absolute path')
    return value


def scope(value):
    fields(value, ('version', 'skill', 'request_id', 'workspace', 'original_root',
                   'original_digest', 'host_digest', 'request_digest'))
    require(type(value['version']) is int and value['version'] == 1 and value['skill'] in ENTRIES,
            'foreign scope')
    for name in ('request_id',):
        text(value[name])
    for name in ('workspace', 'original_root'):
        absolute(value[name])
    for name in ('original_digest', 'host_digest', 'request_digest'):
        sha(value[name])
    return value


def key(value):
    scope(value)
    return digest({name: value[name] for name in ('workspace', 'request_id', 'skill')})


def namespace(value, stored_scope):
    absolute(value)
    suffix = '/agent-workflow/plugin-state/repositories/' + hashlib.sha256(
        stored_scope['workspace'].encode('utf-8')).hexdigest() + '/cf-workflows/ledger'
    require(value.endswith(suffix) and len(value) > len(suffix),
            'namespace is not the original workspace resource')
    return value


def issue(value, stored_scope):
    fields(value, ('nonce', 'namespace', 'request_reference', 'request_document_sha256', 'logical_run'))
    sha(value['nonce']); sha(value['request_document_sha256']); absolute(value['namespace'])
    match = REFERENCE.fullmatch(text(value['request_reference']))
    require(match is not None and match[1] == value['request_document_sha256'], 'request reference differs')
    text(value['logical_run'])
    require(re.fullmatch(r'[A-Za-z0-9_-]{1,100}', value['logical_run']), 'invalid logical run')
    namespace(value['namespace'], stored_scope)
    return value


def journal(value):
    require(len(canonical(value)) <= LIMIT, 'record exceeds original bound')
    attempted = value.get('attempted') if type(value) is dict else None
    require(type(attempted) is bool, 'attempt flag missing')
    if not attempted:
        fields(value, ('schema_version', 'kind', 'scope', 'request_inputs_digest', 'issue', 'attempted'))
        stored_scope = scope(value['scope']); sha(value['request_inputs_digest'])
    else:
        fields(value, ('schema_version', 'kind', 'binding', 'workflow', 'configured', 'issue', 'attempted'))
        binding = fields(value['binding'], ('scope', 'prepared_digest', 'workflow', 'pure',
                                          'request_inputs_digest', 'identity'))
        stored_scope = scope(binding['scope'])
        for name in ('prepared_digest', 'request_inputs_digest'):
            sha(binding[name])
        # Host state validation checks the full canonical native/pure/configured
        # evidence; O2 must independently join it to genuine current_run.
        require(all(type(value[name]) is dict for name in ('workflow', 'configured')) and
                all(type(binding[name]) is dict for name in ('workflow', 'pure', 'identity')),
                'original capture fields missing')
    require(type(value['schema_version']) is int and value['schema_version'] == 1 and
            value['kind'] == 'installed_issue_workflow_request', 'journal version or kind differs')
    issue(value['issue'], stored_scope)
    return stored_scope


def index(value):
    fields(value, ('schema_version', 'kind', 'scope', 'nonce', 'namespace', 'attempt_ref', 'attempt_sha256'))
    scope(value['scope']); sha(value['nonce']); sha(value['attempt_sha256']); absolute(value['namespace'])
    require(type(value['schema_version']) is int and value['schema_version'] == 1 and
            value['kind'] == 'installed_issue_workflow_index' and
            value['attempt_ref'] == 'issue-original-attempts/' + value['nonce'] + '.json', 'index coordinate differs')
    namespace(value['namespace'], value['scope'])
    return value


def pointer(value):
    stored_scope = journal(value)
    part = value['issue']
    return {'schema_version': 1, 'kind': 'installed_issue_workflow_index', 'scope': stored_scope,
            'nonce': part['nonce'], 'namespace': part['namespace'],
            'attempt_ref': 'issue-original-attempts/' + part['nonce'] + '.json',
            'attempt_sha256': digest(value)}


def associated(saved_index, original):
    index(saved_index); journal(original)
    require(saved_index == pointer(original), 'original journal and pointer differ; restore original state')
    return original


@contextlib.contextmanager
def parent(root, relative):
    """Hold fixed original-record ancestry; never follows saved absolute selectors."""
    root = Path(absolute(str(root)))
    require(type(relative) is str and (re.fullmatch(r'issue-original-attempts/[0-9a-f]{64}\.json', relative) or
            REFERENCE.fullmatch(relative) or re.fullmatch(r'workflows/[0-9a-f]{64}\.json', relative)),
            'reader coordinate is not a journal, pointer or request')
    names = (*root.parts[1:], *relative.split('/')[:-1])
    descriptors, identities = [], []
    identity = lambda s: (s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid)
    version = lambda s: (identity(s), s.st_nlink, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    def association():
        for number, descriptor in enumerate(descriptors):
            current = os.fstat(descriptor)
            require(identity(current) == identities[number][0], 'directory identity changed')
            if number:
                named = os.stat(names[number - 1], dir_fd=descriptors[number - 1], follow_symlinks=False)
                require(identity(named) == identity(current), 'directory association changed')
    try:
        descriptor = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        descriptors.append(descriptor)
        info = os.fstat(descriptor); identities.append((identity(info), (info.st_mtime_ns, info.st_ctime_ns)))
        for number, name in enumerate(names, 1):
            descriptor = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptors[-1])
            descriptors.append(descriptor); info = os.fstat(descriptor)
            require(number < len(root.parts) - 1 or info.st_uid == os.getuid() and
                    stat.S_IMODE(info.st_mode) == 0o700, 'owned directory mode or owner differs')
            identities.append((identity(info), (info.st_mtime_ns, info.st_ctime_ns)))
        association()
        yield descriptors[-1], relative.split('/')[-1], association
        association()
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def content(root, relative):
    identity = lambda s: (s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid)
    version = lambda s: (identity(s), s.st_nlink, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    with parent(root, relative) as (directory, name, association):
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(descriptor, 'rb') as stream:
            association(); before = os.fstat(stream.fileno())
            require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and before.st_uid == os.getuid() and
                    stat.S_IMODE(before.st_mode) == 0o600 and before.st_size <= LIMIT,
                    'unsafe original record mode, owner, links, type or bytes')
            raw = stream.read(LIMIT + 1)
            after = os.fstat(stream.fileno())
            named = os.stat(name, dir_fd=directory, follow_symlinks=False)
            require(len(raw) == before.st_size and version(before) == version(after) == version(named),
                    'original bytes or leaf association changed')
            association()
        return raw


def read(root, relative):
    raw = content(root, relative)
    def pairs(items):
        result = {}
        for name, value in items:
            require(name not in result, 'duplicate JSON field')
            result[name] = value
        return result
    value = persistence.loads(raw, object_pairs_hook=pairs,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite original value')))
    require(raw == canonical(value), 'original record is not canonical')
    return value


def request_digest(root, reference):
    require(type(reference) is str and REFERENCE.fullmatch(reference), 'foreign request reference')
    version = lambda s: (s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid,
                         s.st_nlink, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    with parent(root, reference) as (directory, name, association):
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(descriptor, 'rb') as stream:
            before = os.fstat(stream.fileno())
            require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and before.st_uid == os.getuid() and
                    stat.S_IMODE(before.st_mode) == 0o600, 'unsafe original request')
            hasher = hashlib.sha256(); size = 0
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                size += len(chunk); hasher.update(chunk)
            after = os.fstat(stream.fileno())
            named = os.stat(name, dir_fd=directory, follow_symlinks=False)
            require(size == before.st_size and version(before) == version(after) == version(named),
                    'original request changed')
            association()
            return hasher.hexdigest()
