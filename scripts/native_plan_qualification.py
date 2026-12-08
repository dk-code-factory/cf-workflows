#!/usr/bin/env python3
"""Reproduce the committed, source-bound native-plan compatibility fixture.

This builds a derived deterministic fixture. It does not repin the product or
qualify the unmodified consumer, historical missing graph, or a released engine.
"""
import argparse
from collections import Counter
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = 'tests/fixtures/native_plan_qualification/'
MANIFEST_SHA256 = 'b4c33055eab3d44a602946501b6db0827566abe5e5bebb3f8f7427b6888395a1'
REPEAT = '''import json, os, unittest
from pathlib import Path
from tests import test_package
gate = test_package.build_check
original = gate.main
def recorded(*args, **kwargs):
    result = original(*args, **kwargs)
    Path(os.environ['CF_QUALIFICATION_SUMMARY']).write_text(json.dumps(result, sort_keys=True, indent=2) + '\\n')
    return result
gate.main = recorded
suite = unittest.defaultTestLoader.loadTestsFromName(
    'tests.test_package.PackageBuild.test_pinned_unreleased_toolchain_builds_identical_packages')
raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
'''


class QualificationError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise QualificationError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args])


def entries(repo, commit):
    result = {}
    for entry in git(repo, 'ls-tree', '-r', '-z', commit).split(b'\0'):
        if entry:
            metadata, raw_name = entry.split(b'\t', 1)
            mode, kind, oid = metadata.split()
            name = raw_name.decode('utf-8')
            path = PurePosixPath(name)
            require(not path.is_absolute() and all(p not in ('.', '..') for p in path.parts),
                    'unsafe source path')
            require(kind == b'blob' and mode in (b'100644', b'100755'), 'unsupported source entry')
            result[name] = {'mode': mode.decode(), 'oid': oid.decode()}
    return result


def inventory(root):
    result = {}
    for path in sorted(root.rglob('*')):
        mode = path.lstat().st_mode
        require(not stat.S_ISLNK(mode), 'source symlink refused')
        if stat.S_ISDIR(mode):
            continue
        require(stat.S_ISREG(mode), 'source must contain only regular files')
        result[path.relative_to(root).as_posix()] = {
            'mode': '100755' if mode & 0o111 else '100644', 'sha256': digest(path.read_bytes())}
    return result


def archive(repo, commit, destination):
    raw = git(repo, 'archive', '--format=tar', commit)
    expected = entries(repo, commit)
    with tarfile.open(fileobj=io.BytesIO(raw)) as stream:
        stream.extractall(destination, filter='data')
    actual = inventory(destination)
    require(set(actual) == set(expected), 'archive paths differ from source tree')
    for name, value in expected.items():
        data = (destination / name).read_bytes()
        oid = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        require(oid == value['oid'] and actual[name]['mode'] == value['mode'],
                'archive bytes or modes differ from source tree')
    return actual


def validate_consumer(repo, commit, spec):
    require(re.fullmatch('[0-9a-f]{40}', commit) is not None, 'consumer commit must be a full SHA')
    require(git(repo, 'rev-parse', 'HEAD').decode().strip() == commit, 'consumer HEAD differs')
    require(not git(repo, 'status', '--porcelain', '--untracked-files=all'), 'consumer must be clean')
    base = spec['consumer_base']
    require(git(repo, 'rev-parse', base + '^{tree}').decode().strip() == spec['consumer_base_tree'],
            'consumer base tree differs')
    require(subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', base, commit],
                           capture_output=True).returncode == 0, 'foreign consumer base')
    before, current = entries(repo, base), entries(repo, commit)
    tooling = spec.get('tooling_files', {})
    require(all(current.get(path) == value for path, value in before.items() if path not in tooling),
            'consumer source differs from reviewed base')
    for path, hashes in tooling.items():
        require(path in before and path in current and before[path]['mode'] == current[path]['mode'] and
                digest(git(repo, 'show', base + ':' + path)) == hashes['before_sha256'] and
                digest(git(repo, 'show', commit + ':' + path)) == hashes['after_sha256'],
                'qualification tooling differs: ' + path)
    require(set(current) - set(before) == set(spec['added_paths']), 'unexpected consumer additions')
    return current


def validate_engine(repo, expected):
    commit = expected['commit']
    require(git(repo, 'rev-parse', commit + '^{tree}').decode().strip() == expected['tree'],
            'engine tree differs')
    indexed = entries(repo, commit)
    value = hashlib.sha256()
    ordered = sorted((v['mode'] + ' ' + v['oid'] + ' 0\t' + p, p, v) for p, v in indexed.items())
    for _, path, item in ordered:
        data = git(repo, 'cat-file', 'blob', item['oid'])
        value.update(item['mode'].encode() + b'\0' + path.encode() + b'\0' + data + b'\0')
    require(value.hexdigest() == expected['source_fingerprint'], 'engine fingerprint differs')
    version = git(repo, 'show', commit + ':internal/buildinfo/info.go').decode()
    require(re.findall(r'^const Version = "([^"]+)"$', version, re.M) == [expected['version']],
            'engine version differs')


def project(source, patch, spec):
    require(digest(patch) == spec['patch_sha256'], 'compatibility patch differs')
    before = inventory(source)
    for path, hashes in spec['files'].items():
        require(path in before and before[path]['sha256'] == hashes['before_sha256'],
                'compatibility input differs: ' + path)
    subprocess.run(['git', 'apply', '--check', '--unidiff-zero', '--whitespace=error-all', '-'], cwd=source,
                   input=patch, capture_output=True, check=True)
    subprocess.run(['git', 'apply', '--unidiff-zero', '--whitespace=error-all', '-'], cwd=source,
                   input=patch, capture_output=True, check=True)
    after = inventory(source)
    changed = {p for p in set(before) | set(after) if before.get(p) != after.get(p)}
    require(changed == set(spec['files']), 'compatibility projection changes unexpected paths')
    for path, hashes in spec['files'].items():
        require(after[path]['sha256'] == hashes['after_sha256'] and
                after[path]['mode'] == before[path]['mode'], 'compatibility output differs: ' + path)
    return before, after


def audit_roots(root, engine):
    proofs, cleanups = [], []
    for path in sorted(root.glob('main */qualification *.json')):
        value = json.loads(path.read_bytes())
        require(value['source_commit'] == engine['commit'] and
                value['source_fingerprint'] == engine['source_fingerprint'], 'root engine differs')
        require(value['native_sessions'] == 11 and value['helper_executions'] == 57,
                'root invocation counts differ')
        require(value['application_completion']['complete'] is True and
                value['application_completion']['ready'] is True, 'root completion differs')
        proofs.append({'host': path.stem.split()[-1], 'root': value['root'],
                       'path': str(path), 'sha256': digest(path.read_bytes())})
    for path in sorted(root.glob('main */cleanup *.json')):
        values = json.loads(path.read_bytes())
        require(values and all(not v['errors'] and not v['survivors'] for v in values),
                'controller cleanup failed')
        require(any(any(' 200 ' in s.get('stop_response', '') for s in v['stages']) for v in values),
                'controller graceful stop missing')
        cleanups.append({'path': str(path), 'sha256': digest(path.read_bytes())})
    require(Counter(p['host'] for p in proofs) == {'codex': 1, 'claude': 1}, 'two host roots required')
    require(len({p['root'] for p in proofs}) == 2 and len(cleanups) == 4, 'fresh roots/cleanups differ')
    return {'roots': proofs, 'cleanups': cleanups}


def evidence_destination(repo, engine, output):
    require(not output.resolve().is_relative_to(repo.resolve()), 'evidence must be outside consumer checkout')
    require(not output.resolve().is_relative_to(engine.resolve()), 'evidence must be outside engine checkout')


def run(repo, engine, output, gate, scratch_parent=None):
    commit = git(repo, 'rev-parse', 'HEAD').decode().strip()
    spec_bytes = (repo / (FIXTURE + 'manifest.json')).read_bytes()
    require(digest(spec_bytes) == MANIFEST_SHA256, 'qualification manifest differs')
    spec = json.loads(spec_bytes)
    require(spec['schema_version'] == 1, 'unsupported fixture manifest')
    validate_consumer(repo, commit, spec)
    validate_engine(engine, spec['engine'])
    patch = (repo / (FIXTURE + 'compatibility.patch')).read_bytes()
    require(digest(patch) == spec['patch_sha256'], 'compatibility patch differs')
    evidence_destination(repo, engine, output)
    output.mkdir()  # Existing outputs and their failed evidence are never reused.
    source = output / 'derived-consumer'
    archive(repo, commit, source)
    for path in spec['added_paths']:
        require((repo / path).read_bytes() == (source / path).read_bytes(),
                'executed qualification tooling differs from committed source')
    before, after = project(source, patch, spec)
    (output / 'raw-files.json').write_bytes(canonical(before) + b'\n')
    (output / 'derived-files.json').write_bytes(canonical(after) + b'\n')
    report = {'schema_version': 1, 'kind': 'derived-native-plan-qualification',
        'consumer_commit': commit, 'consumer_tree': git(repo, 'rev-parse', commit + '^{tree}').decode().strip(),
        'consumer_base': spec['consumer_base'], 'engine': spec['engine'], 'gate': gate,
        'engine_source': 'selected-git-object-archive', 'engine_checkout_used': False,
        'manifest_sha256': digest(spec_bytes), 'patch_sha256': digest(patch),
        'runner_sha256': digest((repo / 'scripts/native_plan_qualification.py').read_bytes()),
        'raw_inventory_sha256': digest(canonical(before)), 'derived_inventory_sha256': digest(canonical(after)),
        'fixture_projection': spec['files'], 'status': 'prepared',
        'historical_fixture_qualified': False, 'unmodified_consumer_qualified': False}
    def save():
        (output / 'report.json').write_text(json.dumps(report, sort_keys=True, indent=2) + '\n')
    save()
    if gate == 'prepare':
        return report
    started = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix='cf480-', dir=scratch_parent) as scratch:
            original_home = Path(os.environ.get('HOME', str(output)))
            environment = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': str(original_home),
                'TMPDIR': scratch, 'GOTMPDIR': scratch, 'GOTOOLCHAIN': 'local',
                'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1',
                'CF_AGENT_WORKFLOW': str(engine), 'CF_MAIN_ARTIFACTS': str(output / 'roots'),
                'CF_QUALIFICATION_SUMMARY': str(output / 'summary.json')}
            command = ([sys.executable, '-B', 'scripts/check_package_build.py', '--agent-workflow', str(engine),
                        '--output', str(output / 'packages')] if gate == 'package'
                       else [sys.executable, '-B', '-c', REPEAT])
            report.update(status='running', command=command, scratch=scratch,
                          environment={key: environment[key] for key in ('PATH', 'TMPDIR', 'GOTOOLCHAIN', 'LANG')})
            save()
            with (output / 'gate.log').open('wb') as log:
                completed = subprocess.run(command, cwd=source, env=environment, stdout=log,
                                           stderr=subprocess.STDOUT)
            report['returncode'] = completed.returncode
            require(completed.returncode == 0, 'deterministic package gate failed; retain gate.log')
            require(inventory(source) == after, 'derived fixture source changed during gate')
            report.update(audit_roots(output / 'roots', spec['engine']))
            if gate == 'package':
                summary = json.loads((output / 'gate.log').read_text())
                (output / 'summary.json').write_text(json.dumps(summary, sort_keys=True, indent=2) + '\n')
                report['package_files'] = inventory(output / 'packages')
            else:
                summary = json.loads((output / 'summary.json').read_bytes())
            require(summary['toolchain_commit'] == spec['engine']['commit'] and
                    summary['engine_version'] == spec['engine']['version'], 'gate summary engine differs')
            require(summary['installed_main_tests'] == 2 and summary['installed_main_report_tests'] == 1,
                    'complete main gate summary required')
            report.update(package_digest=summary['package_digest'],
                          source_digest=summary['source_digest'])
        report['status'] = 'passed'
    except BaseException as error:
        report.update(status='failed', error={'type': type(error).__name__, 'message': str(error)})
        raise
    finally:
        report['elapsed_seconds'] = time.monotonic() - started
        save()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--agent-workflow', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--gate', required=True, choices=('prepare', 'package', 'repeat'))
    parser.add_argument('--scratch-parent', type=Path)
    args = parser.parse_args()
    try:
        report = run(ROOT, args.agent_workflow.resolve(), args.output.absolute(), args.gate, args.scratch_parent)
        print(json.dumps({'status': report['status'], 'report': str(args.output.absolute() / 'report.json')}))
    except (QualificationError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
