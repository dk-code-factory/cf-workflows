import importlib.util
import copy
import hashlib
import json
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from cf_workflows import package, qualification
from scripts import check_package_build as build_check
from tests.test_package_runtime import FAKE_TOOLCHAIN, policy_report_cases

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('release_gate', ROOT / 'scripts/release_gate.py')
release_gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_gate)

BLOCKER = {'prerequisite': 'agent-workflow', 'missing': 'no released engine'}


def report(version, releasable=False):
    return {'version': version, 'releasable': releasable, 'blockers': [] if releasable else [BLOCKER],
            'closure_digest': 'd' * 64, 'files': 3, 'engine_version': '0.2.2', 'hosts': ['codex', 'claude'],
            'listed': [], 'inventory_rows': 29}


def functional_fixture():
    """Synthetic evidence exercises admission only; no host or provider runs."""
    from tests.test_qualification import record
    inventory = json.loads((ROOT / 'baselines/inventory.json').read_text())
    matrix = qualification.load(ROOT)
    current = report('0.1.2', releasable=True)
    current['listed'] = [{'skill': row['entrypoint'], 'parity_status': 'implemented'}
                         for row in inventory['skills']]
    for row in inventory['skills']:
        row['parity_status'] = 'implemented'
    for row in matrix['rows']:
        row['status'].update(parity='implemented', native_execution='verified', live_acceptance='recorded')
    documents = {}
    for procedure in qualification.PROCEDURES:
        paths = []
        for row in inventory['skills']:
            for host in qualification.HOSTS:
                item = record(procedure, row['name'])
                item['host']['name'] = host
                item['plugin'] = {'version': current['version'], 'closure_digest': current['closure_digest']}
                item['engine'] = {'version': current['engine_version'], 'release':
                                  'https://github.com/dk-code-factory/agent-workflow/releases/tag/v'
                                  + current['engine_version']}
                for scenario in item['scenarios']:
                    scenario['evidence_refs'] = [ref + '-' + host for ref in scenario['evidence_refs']]
                path = f'baselines/evidence/{procedure}-{row["name"]}-{host}.json'
                documents[path] = item
                paths.append(path)
                if procedure == 'live_provider':
                    matrix['verified_combinations'].append({'host': host, 'provider': 'provider',
                        'engine_version': current['engine_version'], 'record': path})
        matrix['live_acceptance'][procedure] = {'status': 'recorded', 'records': paths}
    return current, inventory, matrix, documents


class Gate(unittest.TestCase):

    def test_current_tree_gates_as_a_numbered_package_with_runtime_gaps(self):
        from cf_workflows import package
        current = package.report()
        self.assertEqual(release_gate.gate(f'v{current["version"]}', current, packaged=True), ('0.1.1', False))
        if not current['releasable']:
            self.assertTrue(current['blockers'])
            with self.assertRaisesRegex(release_gate.ReleaseError, 'no runtime blockers'):
                release_gate.gate(f'v{current["version"]}', current, packaged=True, require_functional=True)


class ReleaseAssets(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='release assets ')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.addCleanup(build_check.writable, self.base)
        cli = self.base / 'toolchain'
        cli.write_text(FAKE_TOOLCHAIN.format(python=sys.executable, fault=None,
                                           log=str(self.base / 'calls.jsonl'), policy_cases=policy_report_cases(),
                                           runtime_source=str(ROOT)))
        cli.chmod(0o755)
        work = self.base / 'work'
        work.mkdir()
        self.built = self.base / 'packages'
        self.build_summary = build_check.verify(cli, work, output=self.built)
        self.version = package.report()['version']

    def assemble(self, out, package_dir=None, *, source_fault=None, **options):
        def git(argv, **kwargs):
            if argv[3] == 'rev-parse':
                return SimpleNamespace(stdout=b'a' * 40 + b'\n')
            if argv[3] == 'archive':
                return SimpleNamespace(stdout=b'tagged source archive')
            if argv[3] == 'diff':
                if source_fault == 'dirty':
                    raise subprocess.CalledProcessError(1, argv)
                return SimpleNamespace(stdout=b'')
            if argv[3] == 'ls-files':
                return SimpleNamespace(stdout=b'cf_workflows/untracked.py\n' if source_fault == 'untracked' else b'')
            self.fail(f'unconfigured git command: {argv}')
        with patch.object(release_gate.subprocess, 'run', side_effect=git):
            return release_gate.assemble(f'v{self.version}', out, package_dir=package_dir, **options)
    def test_functional_mode_rejects_unqualified_shipped_package_before_writing(self):
        out = self.base / 'functional'
        with self.assertRaisesRegex(release_gate.ReleaseError, 'no runtime blockers'):
            self.assemble(out, self.built, require_functional=True)
        self.assertFalse(out.exists())
    def test_functional_mode_qualifies_the_shipped_runtime_closure(self):
        developer = package.report()
        shipped = {**developer, 'closure_digest': self.build_summary['closure_digest'],
                   'releasable': True, 'blockers': [],
                   'listed': [{**item, 'parity_status': 'implemented'} for item in developer['listed']]}
        self.assertNotEqual(developer['closure_digest'], shipped['closure_digest'])
        with patch.object(release_gate.package, 'report', side_effect=[developer, shipped]), \
                patch.object(release_gate, 'functional_coverage') as coverage:
            summary = self.assemble(self.base / 'qualified-synthetic', self.built, require_functional=True)
        coverage.assert_called_once_with(shipped, release_gate.ROOT)
        self.assertTrue(summary['releasable'])
        self.assertTrue(summary['require_functional'])

    def test_verified_zip_and_report_join_source_assets_and_checksums(self):
        out = self.base / 'release'
        summary = self.assemble(out, self.built)
        archive = f'cf-workflows-{self.version}.zip'
        build_report = f'cf-workflows-{self.version}-build.json'
        self.assertEqual((out / archive).read_bytes(), (self.built / archive).read_bytes())
        self.assertEqual(json.loads((out / build_report).read_bytes()),
                         json.loads((self.built / 'build.json').read_bytes()))
        checked = json.loads((out / f'cf-workflows-{self.version}-package-check.json').read_bytes())
        self.assertEqual(checked['closure_digest'], self.build_summary['closure_digest'])
        sums = dict(line.split('  ')[::-1] for line in (out / 'SHA256SUMS').read_text().splitlines())
        self.assertEqual(set(sums), set(summary['assets']) - {'SHA256SUMS'})
        for name, digest in sums.items():
            self.assertEqual(hashlib.sha256((out / name).read_bytes()).hexdigest(), digest)
        self.assertFalse(summary['releasable'])
        self.assertFalse(summary['prerelease'])
        self.assertTrue(summary['distribution_ready'])
        self.assertIn('installable Codex/Claude marketplace', (out / 'release-notes.md').read_text())
    def test_corrupt_package_rejects_before_any_asset_is_written(self):
        archive = self.built / f'cf-workflows-{self.version}.zip'
        archive.write_bytes(archive.read_bytes() + b'corrupt')
        out = self.base / 'rejected'
        with self.assertRaisesRegex(build_check.BuildCheckError, 'checksum mismatch'):
            self.assemble(out, self.built)
        self.assertFalse(out.exists())
    def test_output_cannot_retain_assets_from_an_older_release(self):
        out = self.base / 'existing'
        out.mkdir()
        (out / 'old.zip').write_bytes(b'old release')
        with self.assertRaisesRegex(release_gate.ReleaseError, 'output must be empty'):
            self.assemble(out, self.built)
        self.assertEqual(list(out.iterdir()), [out / 'old.zip'])


if __name__ == '__main__':
    unittest.main()
