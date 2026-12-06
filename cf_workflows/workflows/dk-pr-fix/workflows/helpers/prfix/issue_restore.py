"""Closed suite-restore authority chain for original issue assessment directories.

Only the verified, empty-target suite restore writer issues these operations.
Helpers consume them under the authenticated original owner; this decoder cannot
create authority or change the historical scratch marker.
"""
import hashlib
import json
import re

KIND = 'issue_assessment_restore'
PROOF = 'issue-assessment-restore-v1'
FORMAT = 'cf-workflows-state-backup-v3'


def require(value, message):
    if not value:
        raise ValueError('issue restore: ' + message)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def fields(value, names):
    require(type(value) is dict and set(value) == set(names), 'closed fields differ')


def sha(value):
    require(type(value) is str and re.fullmatch('[0-9a-f]{64}', value), 'invalid digest')


def physical(value):
    require(type(value) is list and len(value) == 4 and all(type(v) is int and v >= 0 for v in value)
            and value[-1] == 0o700, 'unsafe physical directory identity')


def operation(key, proof):
    return digest([KIND, key, digest(proof)])


def chain(rows, *, owner, marker, marker_reference, namespace, read):
    """Validate every retained restore event and return the single complete tip."""
    key = digest(owner)
    fields(marker, ('version', 'kind', 'owner', 'key', 'path', 'parent', 'directory'))
    physical(marker['parent']); physical(marker['directory'])
    require(marker['key'] == key and marker['path'] == 'issue-assessments/' + key, 'original marker differs')
    by_reference, previous = {}, set()
    require(len(rows) <= 128, 'restore history exceeds its bounded reader')
    for row in rows:
        fields(row, ('id', 'kind', 'input', 'state', 'result'))
        proof = read(row['result'])
        fields(proof, ('version', 'kind', 'key', 'owner', 'marker', 'namespace', 'backup',
                       'previous', 'parent', 'directory', 'run_sha256', 'assessment_sha256'))
        require(type(proof['version']) is int and proof['version'] == 1 and proof['kind'] == PROOF
            and proof['key'] == key and proof['owner'] == marker['owner'] and proof['marker'] == marker_reference
            and proof['namespace'] == str(namespace) and row['id'] == operation(key, proof)
            and row['kind'] == KIND and row['input'] == digest(proof) and row['state'] == 'complete',
            'restored ownership operation association differs')
        physical(proof['parent']); physical(proof['directory'])
        sha(proof['run_sha256']); sha(proof['assessment_sha256'])
        manifest = read(proof['backup'])
        fields(manifest, ('format', 'suite', 'installation', 'engine', 'configuration', 'stores', 'files', 'directories'))
        require(manifest['format'] == FORMAT and manifest['suite'] == 'cf-workflows'
            and isinstance(manifest['stores'], dict) and isinstance(manifest['files'], dict)
            and isinstance(manifest['directories'], dict), 'backup authority differs')
        prefix = 'mounted/' + owner['provenance']['workspace_digest'] + '/'
        run = 'runs/' + hashlib.sha256(owner['logical_run'].encode()).hexdigest() + '.sqlite'
        assessment = marker['path'] + '/issue.alignment.sqlite'
        require(manifest['stores'].get(prefix + run) == {'store': 'run', 'schema_version': 3,
                'sha256': proof['run_sha256']} and
            manifest['stores'].get(prefix + assessment) == {'store': 'issue_assessment', 'schema_version': 1,
                'sha256': proof['assessment_sha256']} and
            all(manifest['files'].get(prefix + reference) == {'file': 'artifact',
                'sha256': reference.removeprefix('artifacts/').removesuffix('.json')}
                for reference in (marker_reference, marker['owner'])) and
            all(manifest['directories'].get(prefix + path) == 0o700 for path in ('issue-assessments', marker['path'])),
            'verified backup does not contain this original owner and both stores')
        require(row['result'] not in by_reference, 'duplicate restore reference')
        by_reference[row['result']] = proof
        if proof['previous'] is not None:
            require(type(proof['previous']) is str, 'invalid previous restore reference')
            require(manifest['files'].get(prefix + proof['previous']) == {'file': 'artifact',
                'sha256': proof['previous'].removeprefix('artifacts/').removesuffix('.json')},
                'verified backup does not retain the previous restore authority')
            previous.add(proof['previous'])
    if not by_reference:
        return None
    require(previous <= set(by_reference), 'restore predecessor missing')
    tips = set(by_reference) - previous
    require(len(tips) == 1, 'restored ownership history forks or cycles')
    tip = next(iter(tips)); visited = set(); current = tip
    while current is not None:
        require(current not in visited and current in by_reference, 'restore predecessor cycle')
        visited.add(current); current = by_reference[current]['previous']
    require(visited == set(by_reference), 'disconnected restore history')
    return tip, by_reference[tip]


def current(rows, *, owner, marker, marker_reference, namespace, parent, directory, read):
    tip = chain(rows, owner=owner, marker=marker, marker_reference=marker_reference, namespace=namespace, read=read)
    require(tip is not None and tip[1]['parent'] == list(parent) and tip[1]['directory'] == list(directory),
            'current physical directories lack verified suite restore authority')
    return tip
