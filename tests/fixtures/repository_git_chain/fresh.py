"""Closed fresh no-PR original-root derivative; no alternate builder or engine."""
import json
from pathlib import Path

from tests.fixtures.repository_git_current import binding as original

ROOT = original.ROOT
FIXTURE = Path(__file__).resolve().parent
PROFILE = 'codex-original-reader-git-f4-v1'
LIMITS = {'original_root': 180, 'shorter_reentry': 2, 'piece': 240, 'ready': 30, 'dispatch': 45, 'build': 60}


def manifest():
    value = json.loads((FIXTURE / 'fresh-manifest.json').read_bytes())
    if value['profile'] != PROFILE or value['limits'] != LIMITS:
        raise ValueError('fresh original-root profile or limits changed')
    for path, expected in value['sources'].items():
        if original.digest(ROOT / path) != expected:
            raise ValueError('fresh original-root source changed: ' + path)
    if value['engine_tuple'] != original.manifest()['engine_tuple']:
        raise ValueError('fresh original-root engine differs')
    return value


def inputs(environment):
    value = manifest()
    if original.digest(value['performance_tuple']['path']) != value['performance_tuple']['sha256']:
        raise ValueError('fixed performance tuple changed')
    performance = json.loads(Path(value['performance_tuple']['path']).read_bytes())
    if (performance['common_tuple'] != value['engine_tuple']['path'] or
            performance['common_tuple_sha256'] != value['engine_tuple']['sha256'] or
            performance['commit'] != value['engine_tuple']['commit'] or
            performance['source_fingerprint'] != value['engine_tuple']['source_fingerprint']):
        raise ValueError('performance/common source tuple differs')
    record, receipt, artifacts = original.closed_inputs({**environment,
        'CF_REPOSITORY_COMMIT_ARTIFACTS': environment['CF_REPOSITORY_GIT_ARTIFACTS']})
    if record['engine_tuple'] != value['engine_tuple']:
        raise ValueError('fresh original-root tuple differs')
    archive = Path(json.loads((original.FIXTURE / 'engine-tuple.json').read_bytes())['archive'])
    from tests.fixtures.repository_git_chain.binding import source_bytes
    launch = source_bytes(archive, value['engine_sources'])
    if original.digest(value['git']['path']) != value['git']['sha256']:
        raise ValueError('fresh original Git executable changed')
    return value, receipt, artifacts, launch['pkg/plugins/dispatcher_runner.py'].decode()


def observation_end(original_deadline, *, now_ns):
    if (type(now_ns) is not int or not isinstance(original_deadline, dict) or
            type(original_deadline.get('end_ns')) is not int or original_deadline['end_ns'] <= now_ns):
        raise ValueError('fresh original root already expired; no substitute allowance')
    return min(original_deadline['end_ns'], now_ns + 2_000_000_000)


def durable_unchanged(first, current, *, original_end_ns):
    if (type(first.get('end_ns')) is not int or type(current.get('end_ns')) is not int or
            type(original_end_ns) is not int or current != first or current['end_ns'] > original_end_ns):
        raise ValueError('original durable deadline changed')


def completed_family(tables, *, root, first_deadline):
    records = {row['id']: json.loads(row['record']) for row in tables['runs']}
    if (root not in records or any(row['id'] != key or row['origin_run_id'] != root or
            row['status'] != 'succeeded' for key, row in records.items())):
        raise ValueError('original family is foreign or incomplete')
    snapshots = {row['id']: json.loads(row['snapshot']) for row in tables['runs']}
    if snapshots[root]['caller_deadline'] != first_deadline:
        raise ValueError('original family deadline changed')
    if ({row['run_id'] for row in tables['executions']} != set(records) or
            any(row['status'] != 'succeeded' for row in tables['executions']) or
            len(tables['workers']) != 1 or any(row['run_id'] not in records or row['status'] != 'closed'
                for row in tables['workers']) or
            len(tables['messages']) != 1 or any(row['worker_id'] != tables['workers'][0]['id'] or
                row['status'] != 'succeeded' for row in tables['messages']) or
            any(row['run_id'] not in records or row['state'] != 'cleaned' for row in tables['invocations']) or
            any(row['closed'] != 1 for row in tables['task_groups'])):
        raise ValueError('original family still has active work')
