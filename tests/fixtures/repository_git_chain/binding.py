"""One existing qualified generated package; no builder or runtime fallback."""
import hashlib
import json
from pathlib import Path

from cf_workflows import admission
from tests.fixtures.repository_commit import binding as original
from tests.test_installed_dispatch_engine import snapshot

FIXTURE = Path(__file__).resolve().parent
ROOT = original.ROOT
PROFILE = 'codex-inspect-prefix-a039-v1'


def manifest():
    value = json.loads((FIXTURE / 'manifest.json').read_bytes())
    if value['profile'] != PROFILE or value['caller_seconds'] != {'original': 180, 'shorter': 2}:
        raise ValueError('closed chain profile/deadline changed')
    for path, expected in value['sources'].items():
        if original.digest(ROOT / path) != expected:
            raise ValueError('chain consumed source changed: ' + path)
    return value


def source_bytes(archive, expected):
    result = {}
    for path, digest in expected.items():
        data = (Path(archive) / path).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('qualified engine launch source changed: ' + path)
        result[path] = data
    return result


def inputs(environment):
    value = manifest()
    record, expected, artifacts = original.closed_inputs({**environment,
        'CF_REPOSITORY_COMMIT_ARTIFACTS': environment['CF_REPOSITORY_CHAIN_ARTIFACTS']})
    if record['engine_tuple'] != value['engine_tuple']:
        raise ValueError('chain exact engine tuple differs')
    tuple_value = json.loads((original.FIXTURE / 'engine-tuple.json').read_bytes())
    launch = source_bytes(tuple_value['archive'], value['engine_sources'])
    qualification = Path(value['generated_package']['qualification'])
    if original.digest(qualification) != value['generated_package']['qualification_sha256']:
        raise ValueError('original generated Codex qualification changed')
    qualified = json.loads(qualification.read_bytes())
    package = Path(value['generated_package']['root'])
    actual = json.loads(json.dumps(snapshot(package)))
    if (actual != qualified['package_snapshot'] or admission.digest(actual) != value['generated_package']['snapshot_sha256']
            or not (package / '.codex-plugin/plugin.json').is_file() or
            qualified['engine_commit'] != value['engine_tuple']['commit']):
        raise ValueError('original generated Codex source/host changed')
    return value, expected, artifacts, package, launch['pkg/plugins/dispatcher_runner.py'].decode()
