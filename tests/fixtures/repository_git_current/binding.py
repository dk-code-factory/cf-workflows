"""Closed tuple and original source preparation; never starts a controller."""
import hashlib
import json
import os
from pathlib import Path

from cf_workflows import dk_pr_fix, package, runtime_package
from tests.fixtures.iter.projection import helper_opt_in

FIXTURE = Path(__file__).resolve().parent
ROOT = FIXTURE.parents[2]
PROFILE = 'codex-commit-f4-v1'
LIMITS = {'root': 180, 'piece': 240, 'ready': 30, 'dispatch': 45, 'build': 60}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def manifest():
    value = json.loads((FIXTURE / 'manifest.json').read_bytes())
    if value['limits'] != LIMITS or value['profile'] != PROFILE:
        raise ValueError('repository commit original limits/profile differ')
    for name, expected in value['sources'].items():
        if digest(ROOT / name) != expected:
            raise ValueError('repository commit consumed source differs: ' + name)
    return value


def closed_inputs(environment):
    """No arbitrary tuple override, historical source identity or producer fallback."""
    value = manifest()
    exact = value['engine_tuple']
    if exact is None:
        raise ValueError('repository commit F4 tuple is not frozen')
    if exact['commit'] != '9a3f89010288cf56d74e2b8ba2daa11f13f06c96':
        raise ValueError('repository commit requires the reviewed F4 source')
    raw = (FIXTURE / 'engine-tuple.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != exact['sha256'] or Path(exact['path']).read_bytes() != raw:
        raise ValueError('repository commit tuple differs')
    actual = json.loads(raw)
    if (actual['commit'], actual['source_fingerprint'], actual['version_output']['version']) != (
            exact['commit'], exact['source_fingerprint'], exact['version']):
        raise ValueError('repository commit actual source identity differs')
    if (actual['version_output']['commit'], actual['version_output']['source_fingerprint'], actual['version_output']['dirty']) != (
            exact['commit'], exact['source_fingerprint'], 'false'):
        raise ValueError('repository commit nested version identity differs')
    if actual['cli'] != exact['cli'] or actual['authenticated_controller'] != exact['controller']:
        raise ValueError('repository commit nested artifact paths differ')
    for path, expected_hash in [(exact['cli'],exact['cli_sha256']),
            (exact['controller'],exact['controller_sha256']),
            (str(Path(exact['controller']).with_suffix('.json')),exact['controller_receipt_sha256'])]:
        if actual['sha256'][path] != expected_hash:
            raise ValueError('repository commit nested artifact hash differs')
    cli_receipt_path=Path(exact['cli']).with_suffix('.json')
    if digest(cli_receipt_path) != actual['sha256'][str(cli_receipt_path)]:
        raise ValueError('repository commit CLI receipt differs')
    cli_receipt=json.loads(cli_receipt_path.read_bytes())
    if (cli_receipt['commit'],cli_receipt['source_fingerprint'],cli_receipt['binary_sha256'],cli_receipt['compiler']) != (
            exact['commit'],exact['source_fingerprint'],exact['cli_sha256'],actual['compiler']):
        raise ValueError('repository commit nested CLI build identity differs')
    if not (actual['archive_verified_before_after'] and actual['producer_source_unchanged'] and
            actual['owned_overlays_removed'] and actual['no_private_diagnostic_overlay']):
        raise ValueError('repository commit producer qualification differs')
    for key, variable in [('cli', 'CF_PLAN_ENGINE'), ('controller', 'CF_MAIN_CONTROLLER')]:
        path = Path(exact[key])
        if Path(environment[variable]).resolve() != path.resolve() or digest(path) != exact[key + '_sha256']:
            raise ValueError('repository commit executable differs: ' + key)
        if not path.is_file() or not os.access(path, os.X_OK) or path.stat().st_mode & 0o222:
            raise ValueError('repository commit executable must be immutable and executable')
    receipt_raw = (FIXTURE / 'controller-receipt.json').read_bytes()
    if (hashlib.sha256(receipt_raw).hexdigest() != exact['controller_receipt_sha256'] or
            environment['CF_MAIN_CONTROLLER_RECEIPT_SHA256'] != exact['controller_receipt_sha256'] or
            Path(exact['controller']).with_suffix('.json').read_bytes() != receipt_raw):
        raise ValueError('repository commit controller receipt differs')
    receipt = json.loads(receipt_raw)
    expected = {'commit': exact['commit'], 'source_fingerprint': exact['source_fingerprint'],
        'fixture_sources': value['producer_sources'], 'cli_sha256': exact['cli_sha256'],
        'binary_sha256': exact['controller_sha256']}
    if ({key: receipt[key] for key in expected} != expected or receipt['compiler'] != actual['compiler'] or
            set(receipt) != set(expected) | {'compiler', 'flags', 'environment_sha256'}):
        raise ValueError('repository commit complete producer identity differs')
    retained = Path(environment['CF_REPOSITORY_COMMIT_ARTIFACTS'])
    if not retained.is_absolute() or not retained.is_dir() or retained.is_symlink() or retained.stat().st_uid != os.getuid():
        raise ValueError('repository commit owned artifact directory required')
    if not os.access(retained, os.W_OK | os.X_OK):
        raise ValueError('repository commit artifact directory permissions differ')
    return value, expected, retained


def stage(destination, evidence):
    value = manifest()
    if value['engine_tuple'] is None:
        raise ValueError('repository commit tuple is not frozen before staging')
    staged = runtime_package.stage(destination)
    evidence = Path(evidence); evidence.mkdir()
    descriptor = staged / 'plugin.yaml'; original = descriptor.read_bytes()
    marker = b'engine-version: 0.2.15'
    if original.count(marker) != 1:
        raise ValueError('repository commit original descriptor changed')
    (evidence / 'original-plugin.yaml').write_bytes(original)
    descriptor.write_bytes(original.replace(marker, ('engine-version: ' + value['engine_tuple']['version']).encode()))
    record_path = staged / runtime_package.MODULES / 'source-installation.json'
    record = json.loads(record_path.read_bytes()); record['descriptor'] = descriptor.read_text()
    for name in ('helper.yml', 'native.yml'):
        path = staged / 'workflows' / name; original = path.read_bytes(); projected = helper_opt_in(original)
        if hashlib.sha256(projected).hexdigest() != value['helper_deadline_projections'][name]:
            raise ValueError('repository commit deadline asset changed')
        (evidence / ('original-' + name)).write_bytes(original); path.write_bytes(projected)
        record['files']['workflows/' + name] = hashlib.sha256(projected).hexdigest()
    record_path.write_text(json.dumps(record, sort_keys=True, indent=2) + '\n')
    dk_pr_fix.write_closure(staged); package.check(staged)
    receipt = {'version': 1, 'engine_tuple_sha256': value['engine_tuple']['sha256'],
        'closure_sha256': digest(staged / 'closure.json'), 'source_installation_sha256': digest(record_path),
        'archived_originals': {p.name: digest(p) for p in evidence.iterdir()}}
    (evidence / 'candidate-stage.json').write_text(json.dumps(receipt, indent=2) + '\n')
    return staged, receipt
