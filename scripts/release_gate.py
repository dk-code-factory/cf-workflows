#!/usr/bin/env python3
"""Check a release tag against the suite identity and assemble the release assets.

The tag must be `v` plus the plugin version, which is also the suite version in
baselines/sources.json. A numbered release requires a toolchain build checked
against the tagged plugin closure before its dual-host ZIP and build report
are added. With --require-functional, runtime qualification and both-host,
per-entry acceptance must also pass for the shipped closure. Prereleases may
also publish source-only snapshots.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cf_workflows import package, qualification, runtime_package  # noqa: E402
from scripts import check_package_build as build_check  # noqa: E402


class ReleaseError(Exception):
    pass


RELEASE_INPUTS = ('.github', 'baselines', 'cf_workflows', 'docs', 'scripts', 'tests')


def gate(tag, report, *, packaged=False, require_functional=False):
    """Return (version, prerelease) for `tag`, or raise ReleaseError when it may not be released."""
    if 'error' in report:
        raise ReleaseError(f'package check failed: {report["error"]["path"]}: {report["error"]["message"]}')
    version = report['version']
    if tag != f'v{version}':
        raise ReleaseError(f'tag {tag} does not match the plugin version v{version}')
    prerelease = '-' in version.split('+', 1)[0]
    if not prerelease and not packaged:
        raise ReleaseError(f'{version} is a numbered release and requires a verified plugin package '
                           '(--package-dir)')
    if require_functional:
        if not packaged:
            raise ReleaseError('functional release requires a verified dual-host plugin package (--package-dir)')
        if report.get('releasable') is not True or report.get('blockers') != []:
            raise ReleaseError('functional release requires releasable: true and no runtime blockers')
        if (report.get('hosts') not in (['codex', 'claude'], ['claude', 'codex'])
                or report.get('inventory_rows') != 29 or len(report.get('listed', [])) != 29
                or len({item['skill'] for item in report['listed']}) != 29
                or any(item['parity_status'] != 'implemented' for item in report['listed'])):
            raise ReleaseError('functional release requires all 29 implemented entries on Codex and Claude')
    return version, prerelease


def functional_coverage(report, repository):
    """Require current, per-entry evidence for both hosts, using the existing matrix protocol.

    The ordinary package report accepts a verified combination for one host.
    Functional publication requires every procedure and every native row on
    both hosts. A record's claimed version must match the actual release too.
    This reads evidence; it never authorizes or runs a conformance scenario.
    """
    matrix = qualification.load(repository)
    inventory = json.loads((Path(repository) / 'baselines/inventory.json').read_text())
    records = qualification.read_records(matrix, repository)
    names = {row['name'] for row in inventory['skills']}
    tests = qualification.index_tests(Path(repository) / 'tests')
    qualification.validate(matrix, inventory, descriptor_skills=names, records=records,
                           tests=tests, closure_digest=report['closure_digest'],
                           engine_version=report['engine_version'])
    qualification.check_paths(matrix, repository)
    qualification.check_provenance(matrix, tests, lambda *args: subprocess.run(
        ['git', '-C', str(repository), *args], check=True, capture_output=True).stdout)
    if names != {item['skill'].removeprefix('cf-workflows:') for item in report['listed']}:
        raise ReleaseError('functional release inventory differs from the verified package')
    for procedure in qualification.PROCEDURES:
        covered = set()
        for path in matrix['live_acceptance'][procedure]['records']:
            record = records[path]
            if record['plugin']['version'] != report['version']:
                raise ReleaseError(f'functional evidence {path} names a different suite version')
            covered.add((record['skill'], record['host']['name']))
        missing = sorted((name, host) for name in names for host in qualification.HOSTS
                         if (name, host) not in covered)
        if missing:
            raise ReleaseError(f'functional release lacks {procedure} evidence for '
                               + ', '.join(f'{name}/{host}' for name, host in missing))
    native = {(records[item['record']]['skill'], item['host']) for item in matrix['verified_combinations']}
    missing = sorted((name, host) for name in names for host in qualification.HOSTS
                     if (name, host) not in native)
    if missing:
        raise ReleaseError('functional release lacks verified host/engine combinations for '
                           + ', '.join(f'{name}/{host}' for name, host in missing))


def notes(report, prerelease, commit, repository='dk-code-factory/cf-workflows', packaged=False):
    docs = f'https://github.com/{repository}/blob/{commit}/docs'
    lines = [f'cf-workflows {report["version"]} (`{commit}`).', '']
    if prerelease:
        lines += ['**Prerelease.**', '']
    if packaged:
        lines += ['The ZIP contains an installable Codex/Claude marketplace built from pinned '
                  'toolchain source.', '']
    else:
        lines += ['Source only: no plugin package is included.', '']
    if not report['releasable']:
        lines += ['**Runtime qualification pending.** Installation does not enable workflow execution. The suite '
                  'is not runnable, and no host/provider/engine combination is verified. See '
                  f'[packaging]({docs}/packaging.md#what-remains-blocked) and the '
                  f'[acceptance matrix]({docs}/qualification.md).', '']
    if packaged:
        lines += [f'Installation: [package instructions]({docs}/installation.md).',
                  f'Toolchain source: `{build_check.TOOLCHAIN_COMMIT}`.', '']
    lines += [f'- Plugin closure digest: `{report["closure_digest"]}` ({report["files"]} files)',
              f'- Pinned engine version: `{report["engine_version"]}`',
              f'- Hosts: {", ".join(report["hosts"])}',
              f'- Listed skills: {len(report["listed"])} of {report["inventory_rows"]} inventory rows',
              f'- Runtime qualified (`package_check.releasable`): `{str(report["releasable"]).lower()}`']
    if report['blockers']:
        lines += ['', f'## Runtime qualification blockers ({len(report["blockers"])})', '']
        lines += [f'- `{item["prerequisite"]}`: {item["missing"]}' for item in report['blockers']]
    return '\n'.join(lines) + '\n'


def assemble(tag, out, repository=ROOT, package_dir=None, *, require_functional=False):
    """Gate `tag` at HEAD and write the release assets into `out`; returns the summary."""
    try:
        report = package.report(repository=repository)
    except package.PackageError as error:
        report = {'error': {'path': error.path, 'message': error.message}}
    # A supplied distribution is qualified below against the staged closure;
    # the developer-only closure cannot carry its runtime evidence.
    version, prerelease = gate(tag, report, packaged=package_dir is not None,
                              require_functional=require_functional and package_dir is None)

    def git(*args):
        return subprocess.run(['git', '-C', str(repository), *args], check=True, capture_output=True).stdout

    commit = git('rev-parse', 'HEAD').decode().strip()
    tagged = git('rev-parse', f'{tag}^{{commit}}').decode().strip()
    if tagged != commit:
        raise ReleaseError(f'tag {tag} points at {tagged}, not the checked-out HEAD {commit}')
    def frozen_source():
        try:
            git('diff', '--exit-code', commit, '--')
        except subprocess.CalledProcessError as error:
            raise ReleaseError('functional release source differs from the tagged commit') from error
        if git('ls-files', '--others', '--', *RELEASE_INPUTS).strip():
            raise ReleaseError('functional release has untracked source or acceptance inputs')

    if require_functional:
        frozen_source()
    name = f'cf-workflows-{version}'
    assets = {
        f'{name}.tar.gz': git('archive', '--format=tar.gz', f'--prefix={name}/', commit),
        f'{name}-package-check.json': (json.dumps(report, indent=2) + '\n').encode(),
    }
    if package_dir is not None:
        # Compare the distribution with the same canonical runtime staging that
        # the builder used, rather than the workflow-only developer project.
        with tempfile.TemporaryDirectory(prefix='cf release source ') as temporary:
            source = runtime_package.stage(Path(temporary) / 'project',
                                           source=Path(repository) / package.ROOT.relative_to(ROOT),
                                           modules=Path(repository) / 'cf_workflows')
            checked = package.check(source)
            built, _ = build_check.check_output(Path(package_dir), checked['descriptor'], source)
            report = package.report(root=source, repository=repository)
            # Staging adds canonical runtime files to the closure. Evidence for
            # the developer-only closure cannot qualify these shipped bytes.
            gate(tag, report, packaged=True, require_functional=require_functional)
            if require_functional:
                functional_coverage(report, repository)
                frozen_source()
        assets[built['archive']] = (Path(package_dir) / built['archive']).read_bytes()
        assets[f'{name}-build.json'] = (Path(package_dir) / 'build.json').read_bytes()
        assets[f'{name}-package-check.json'] = (json.dumps(report, indent=2) + '\n').encode()
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise ReleaseError(f'{out}: release output must be empty')
    out.mkdir(parents=True, exist_ok=True)
    for asset, data in assets.items():
        (out / asset).write_bytes(data)
    sums = ''.join(f'{hashlib.sha256(data).hexdigest()}  {asset}\n' for asset, data in sorted(assets.items()))
    (out / 'SHA256SUMS').write_text(sums)
    (out / 'release-notes.md').write_text(
        notes(report, prerelease, commit, os.environ.get('GITHUB_REPOSITORY', 'dk-code-factory/cf-workflows'),
              packaged=package_dir is not None))
    return {'tag': tag, 'version': version, 'prerelease': prerelease, 'commit': commit,
            'distribution_ready': package_dir is not None,
            'require_functional': require_functional,
            'releasable': report['releasable'], 'assets': sorted(assets) + ['SHA256SUMS']}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--tag', required=True, help='release tag, v<plugin version>')
    parser.add_argument('--out', required=True, help='directory for the release assets and notes')
    parser.add_argument('--package-dir', type=Path, help='verified dual-host toolchain build to publish')
    parser.add_argument('--require-functional', action='store_true',
                        help='require runtime qualification and current acceptance for all entries on both hosts')
    args = parser.parse_args(argv)
    try:
        summary = assemble(args.tag, args.out, package_dir=args.package_dir,
                           require_functional=args.require_functional)
    except (ReleaseError, subprocess.CalledProcessError, build_check.BuildCheckError, package.PackageError,
            OSError, ValueError, KeyError) as error:
        print(f'release gate: {error}', file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
