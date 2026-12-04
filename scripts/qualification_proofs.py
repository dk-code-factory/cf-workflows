"""Pure consistency checks for future independent qualification lane claims.

``aggregate(lanes, expected)`` checks four complete ordinary/repeat × host
documents against a caller-established contract. It performs no I/O. In
particular, digest references are structurally checked, never opened or
authenticated. Even a consistent external document is not qualification.

A future producer adapter must independently verify the source/engine/build
identities, scenario's exact helper/native sets, every referenced raw artifact,
test outcomes (including nested skips), clocks and process cleanup. It must
also map its settled receipt schema to this seam. No current engine or S02
producer emits this schema. The tests use explicitly synthetic claims only.
"""
import hashlib
import json
from pathlib import PurePosixPath
import re


LANES = frozenset((phase, host) for phase in ('ordinary', 'repeat')
                  for host in ('codex', 'claude'))
REPEAT_MODULES = ('tests.test_package', 'tests.test_validator_binding',
                  'tests.test_recovery', 'tests.test_dk_pr_fix')
ISOLATION_FIELDS = ('build', 'package', 'workspace', 'configuration', 'state', 'target', 'events', 'artifacts')
CHECKS = frozenset(('package_preflight_no_skips', 'fresh_build', 'full_default_plan',
                    'helper_ledger', 'native_ledger', 'original_bindings',
                    'discovery_isolation', 'independent_verifier', 'target_diff',
                    'relocated_package_unchanged', 'bounded_observation', 'bounded_cleanup'))


class ProofError(ValueError):
    """A claim document is missing, inconsistent or unsupported."""


def require(condition, message):
    if not condition:
        raise ProofError(message)


def fields(value, names, where):
    require(type(value) is dict and value.keys() == set(names), where + ': unexpected or missing fields')


def text(value, where):
    require(type(value) is str and value == value.strip() and 0 < len(value) <= 512,
            where + ': expected nonempty text')


def hex_digest(value, length, where):
    require(type(value) is str and re.fullmatch('[0-9a-f]{' + str(length) + '}', value) is not None,
            where + ': invalid digest')


def identities(values, count, where):
    require(type(values) is list and len(values) == count, where + ': wrong count')
    for value in values:
        text(value, where)
    require(len(set(values)) == count, where + ': duplicate identity')


def contract_digest(expected):
    """Validate and hash expectations obtained independently by the caller.

    The scenario digest must bind its exact 57 helper and 11 native identities.
    This function cannot establish that those expectations describe real source.
    """
    fields(expected, ('schema_version', 'cohort', 'source', 'engine', 'toolchain', 'scenario'), 'contract')
    require(type(expected['schema_version']) is int and expected['schema_version'] == 1,
            'contract: unsupported schema')
    text(expected['cohort'], 'contract cohort')
    fields(expected['source'], ('commit', 'tree', 'manifest_sha256'), 'source')
    for key, length in (('commit', 40), ('tree', 40), ('manifest_sha256', 64)):
        hex_digest(expected['source'][key], length, 'source ' + key)
    fields(expected['engine'], ('commit', 'fingerprint', 'version'), 'engine')
    hex_digest(expected['engine']['commit'], 40, 'engine commit')
    hex_digest(expected['engine']['fingerprint'], 64, 'engine fingerprint')
    text(expected['engine']['version'], 'engine version')
    fields(expected['toolchain'], ('cli_sha256', 'controller_sha256', 'harness_sha256'), 'toolchain')
    for value in expected['toolchain'].values():
        hex_digest(value, 64, 'toolchain')
    fields(expected['scenario'], ('sha256', 'helper_ids', 'native_ids'), 'scenario')
    hex_digest(expected['scenario']['sha256'], 64, 'scenario')
    identities(expected['scenario']['helper_ids'], 57, 'expected helpers')
    identities(expected['scenario']['native_ids'], 11, 'expected native tasks')
    return digest(expected)


def digest(document):
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def reference(value):
    fields(value, ('path', 'sha256', 'verification'), 'external evidence reference')
    text(value['path'], 'evidence path')
    path = PurePosixPath(value['path'])
    require(not path.is_absolute() and '..' not in path.parts and path.parts
            and '\\' not in value['path'] and '\0' not in value['path'], 'invalid evidence path')
    hex_digest(value['sha256'], 64, 'evidence')
    require(value['verification'] == 'external_unverified', 'evidence verification cannot be asserted here')


def passed_check(value):
    fields(value, ('outcome', 'evidence'), 'check')
    require(value['outcome'] == 'passed', 'required check did not pass')
    reference(value['evidence'])


def elapsed(value, bound, where):
    require(type(value) in (int, float) and 0 <= value < bound,
            where + ': outside original observation bound')


def validate_lane(lane, expected):
    """Validate one claim document; return its lane key, without verifying evidence."""
    binding = contract_digest(expected)
    fields(lane, ('schema_version', 'kind', 'provenance', 'contract_sha256', 'phase', 'host',
                  'outcome', 'isolation', 'root', 'helpers', 'native', 'checks', 'cleanup',
                  'repeat_modules'), 'lane')
    require(type(lane['schema_version']) is int and lane['schema_version'] == 1
            and lane['kind'] == 'qualification_lane_claims', 'unsupported lane schema')
    require(lane['provenance'] in ('synthetic', 'external'), 'unknown claim provenance')
    require(lane['contract_sha256'] == binding, 'stale or mismatched source/engine/toolchain/scenario/cohort')
    require(type(lane['phase']) is str and type(lane['host']) is str
            and (lane['phase'], lane['host']) in LANES, 'unknown lane')
    require(lane['outcome'] == 'passed', 'lane did not pass')
    fields(lane['isolation'], ISOLATION_FIELDS, 'isolation')
    for value in lane['isolation'].values():
        text(value, 'isolation identity')
    root = lane['root']
    fields(root, ('id', 'reentry', 'lookup', 'restart', 'engine_status', 'terminal',
                  'application_complete', 'ready', 'root_elapsed_seconds', 'host_elapsed_seconds'), 'root')
    text(root['id'], 'original root')
    require(all(root[key] == root['id'] for key in ('reentry', 'lookup', 'restart')),
            'reentry/lookup/completed restart changed the original root')
    require(root['engine_status'] == 'succeeded' and root['terminal'] is True
            and root['application_complete'] is True and root['ready'] is True,
            'engine/application completion or readiness missing')
    elapsed(root['root_elapsed_seconds'], 3600, 'root')
    elapsed(root['host_elapsed_seconds'], 3780, 'host')
    require(root['root_elapsed_seconds'] <= root['host_elapsed_seconds'], 'inconsistent observation durations')
    require(type(lane['helpers']) is list and len(lane['helpers']) == 57, 'wrong helper count')
    helper_ids, keys = [], []
    for helper in lane['helpers']:
        fields(helper, ('identity', 'execution_key'), 'helper')
        text(helper['identity'], 'helper identity')
        text(helper['execution_key'], 'helper execution key')
        helper_ids.append(helper['identity'])
        keys.append(helper['execution_key'])
    require(set(helper_ids) == set(expected['scenario']['helper_ids']) and len(set(keys)) == 57,
            'missing/extra helper identity or repeated execution key')
    require(type(lane['native']) is list and len(lane['native']) == 11, 'wrong native count')
    native_ids, claims, agents, sessions = [], [], [], []
    for native in lane['native']:
        fields(native, ('identity', 'claim', 'agent', 'session', 'state'), 'native')
        for key in ('identity', 'claim', 'agent', 'session'):
            text(native[key], 'native ' + key)
        require(native['state'] == 'complete', 'native claim incomplete')
        native_ids.append(native['identity'])
        claims.append(native['claim'])
        agents.append(native['agent'])
        sessions.append(native['session'])
    require(set(native_ids) == set(expected['scenario']['native_ids'])
            and all(len(set(values)) == 11 for values in (claims, agents, sessions)),
            'missing/extra native identity or repeated claim/agent/session')
    fields(lane['checks'], CHECKS, 'checks')
    for check in lane['checks'].values():
        passed_check(check)
    fields(lane['cleanup'], ('outcome', 'errors', 'survivors', 'evidence'), 'cleanup')
    require(lane['cleanup']['outcome'] == 'passed' and lane['cleanup']['errors'] == []
            and lane['cleanup']['survivors'] == [], 'cleanup lost or failed')
    reference(lane['cleanup']['evidence'])
    modules = lane['repeat_modules']
    fields(modules, REPEAT_MODULES if lane['phase'] == 'repeat' else (), 'repeat modules')
    for check in modules.values():
        passed_check(check)
    return lane['phase'], lane['host']


def aggregate(lanes, expected):
    """Compose all four consistent lane claims, preserving each document digest.

    No individual obligation is satisfied by another lane. The returned status
    says only that the supplied claims agree; it cannot promote qualification,
    release, live-provider or enforced-read-only-mount acceptance.
    """
    binding = contract_digest(expected)
    require(type(lanes) is list and len(lanes) == 4, 'exactly four independent lanes required')
    seen, roots, isolation, provenances, summaries = set(), set(), set(), set(), []
    executions = {field: set() for field in ('execution_key', 'claim', 'agent', 'session')}
    for lane in lanes:
        key = validate_lane(lane, expected)
        require(key not in seen, 'duplicate lane')
        seen.add(key)
        require(lane['root']['id'] not in roots, 'original root reused across lanes')
        roots.add(lane['root']['id'])
        for category, value in lane['isolation'].items():
            require((category, value) not in isolation, 'lane isolation identity reused: ' + category)
            isolation.add((category, value))
        for collection, field in (('helpers', 'execution_key'), ('native', 'claim'),
                                  ('native', 'agent'), ('native', 'session')):
            values = {row[field] for row in lane[collection]}
            require(not executions[field].intersection(values), 'execution identity reused across lanes: ' + field)
            executions[field].update(values)
        provenances.add(lane['provenance'])
        summaries.append({'phase': key[0], 'host': key[1], 'root': lane['root']['id'],
                          'claims_sha256': digest(lane)})
    require(seen == LANES, 'missing host or independent repeat')
    require(len(provenances) == 1, 'synthetic and external claims cannot be mixed')
    return {'schema_version': 1, 'kind': 'qualification_claim_aggregate', 'status': 'consistent',
            'contract_sha256': binding, 'provenance': provenances.pop(),
            'evidence_verification': 'not_performed',
            'lanes': sorted(summaries, key=lambda row: (row['phase'], row['host']))}
