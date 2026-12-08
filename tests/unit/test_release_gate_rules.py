"""Release admission, notes and both-host evidence rules over literal read ports."""
import copy
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cf_workflows import qualification
from scripts import release_gate
from scripts import check_package_build as build_check

BLOCKER = {'prerequisite': 'agent-workflow', 'missing': 'no released engine'}
ROOT = Path('/literal/release')
NAMES = tuple('literal-' + str(number) for number in range(29))


def report(version, releasable=False):
    return {'version': version, 'releasable': releasable, 'blockers': [] if releasable else [BLOCKER],
            'closure_digest': 'd' * 64, 'files': 3, 'engine_version': '0.2.2', 'hosts': ['codex', 'claude'],
            'listed': [], 'inventory_rows': 29}


def functional_report():
    return {**report('0.1.2', True), 'listed': [{'skill': 'cf-workflows:' + name,
             'parity_status': 'implemented'} for name in NAMES]}


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('release rule attempted I/O: ' + target)))


class GateRules(RuleCase):
    def test_functional_mode_requires_package_readiness_and_both_hosts(self):
        current = functional_report()
        self.assertEqual(release_gate.gate('v0.1.2', current, packaged=True, require_functional=True),
                         ('0.1.2', False))
        for changes in ({'releasable': False}, {'releasable': 1}, {'blockers': [BLOCKER]},
                        {'hosts': ['codex']}, {'inventory_rows': 28}, {'listed': []}):
            with self.subTest(changes=changes), self.assertRaises(release_gate.ReleaseError):
                release_gate.gate('v0.1.2', {**current, **changes}, packaged=True, require_functional=True)
        with self.assertRaises(release_gate.ReleaseError):
            release_gate.gate('v0.1.2-dev', {**current, 'version': '0.1.2-dev'}, require_functional=True)

    def test_prerelease_is_a_snapshot_even_while_blocked(self):
        self.assertEqual(release_gate.gate('v0.1.0-dev', report('0.1.0-dev')), ('0.1.0-dev', True))

    def test_numbered_version_needs_a_verified_package_not_runtime_qualification(self):
        for qualified in (False, True):
            current = report('0.1.1', releasable=qualified)
            with self.subTest(qualified=qualified):
                with self.assertRaisesRegex(release_gate.ReleaseError, 'requires a verified plugin package'):
                    release_gate.gate('v0.1.1', current)
                self.assertEqual(release_gate.gate('v0.1.1', current, packaged=True), ('0.1.1', False))

    def test_build_metadata_is_not_a_prerelease(self):
        with self.assertRaisesRegex(release_gate.ReleaseError, 'numbered release'):
            release_gate.gate('v0.1.0+build-1', report('0.1.0+build-1'))

    def test_tag_must_be_the_plugin_version(self):
        for tag in ('0.1.0-dev', 'v0.1.0', 'v0.1.0-dev.1'):
            with self.subTest(tag=tag), self.assertRaisesRegex(release_gate.ReleaseError, 'does not match'):
                release_gate.gate(tag, report('0.1.0-dev'))

    def test_failed_package_check_rejects(self):
        with self.assertRaisesRegex(release_gate.ReleaseError, 'package check failed: plugin.yaml: bad'):
            release_gate.gate('v0.1.0-dev', {'error': {'path': 'plugin.yaml', 'message': 'bad'}})

    def test_snapshot_notes_list_every_blocker(self):
        text = release_gate.notes(report('0.1.0-dev'), True, 'abc')
        self.assertIn('Prerelease', text)
        self.assertIn('- `agent-workflow`: no released engine', text)
        self.assertIn('Runtime qualified (`package_check.releasable`): `false`', text)
        self.assertIn('https://github.com/dk-code-factory/cf-workflows/blob/abc/docs/packaging.md', text)

    def test_numbered_package_notes_keep_runtime_blockers(self):
        text = release_gate.notes(report('0.1.1'), False, 'abc', packaged=True)
        self.assertIn('installable Codex/Claude marketplace', text)
        self.assertIn('Installation does not enable workflow execution', text)
        self.assertIn('is not runnable', text)
        self.assertIn('- `agent-workflow`: no released engine', text)
        self.assertIn(build_check.TOOLCHAIN_COMMIT, text)
        self.assertIn('/docs/installation.md', text)
        self.assertIn('Runtime qualification pending', text)
        self.assertNotIn('Prerelease', text)

    def test_qualified_package_notes_do_not_invent_runtime_blockers(self):
        text = release_gate.notes(report('0.1.1', releasable=True), False, 'abc', packaged=True)
        self.assertIn('Runtime qualified (`package_check.releasable`): `true`', text)
        self.assertNotIn('is not runnable', text)
        self.assertNotIn('Runtime qualification blockers', text)

    def test_functional_gate_rejects_duplicate_nonimplemented_and_wrong_host_inventory(self):
        current = functional_report()
        self.assertEqual(release_gate.gate('v0.1.2', {**current, 'hosts': ['claude', 'codex']},
                                          packaged=True, require_functional=True), ('0.1.2', False))
        listed = current['listed']
        for changes in ({'hosts': ['codex', 'codex']}, {'hosts': ['codex', 'other']},
                        {'listed': [listed[0]] * 29},
                        {'listed': [{**item, 'parity_status': 'not_implemented'} for item in listed]}):
            with self.subTest(changes=changes), self.assertRaises(release_gate.ReleaseError):
                release_gate.gate('v0.1.2', {**current, **changes}, packaged=True, require_functional=True)


def functional_fixture():
    current = functional_report()
    inventory = {'skills': [{'name': name, 'delivery_issue': 1, 'intentional_differences': ['Literal delivery.'],
                            'parity_status': 'implemented'} for name in NAMES]}
    matrix = {'schema_version': 1, 'kind': 'acceptance_matrix', 'suite': 'cf-workflows',
        'rows': [{'skill': name, 'delivery_issues': [1], 'behavior': ['cf_workflows/literal.py'],
                  'documentation': 'docs/literal.md', 'composition': 'shared_workflow',
                  'direct': [f'test_literal.Row{number}.test_direct'],
                  'composed': ['test_literal.Common.test_composed'], 'recovery': ['test_literal.Common.test_recovery'],
                  'status': {'parity': 'implemented', 'deterministic': 'fixture_verified',
                             'installed_workflow': True, 'native_execution': 'verified', 'live_acceptance': 'recorded'},
                  'remaining': ''} for number, name in enumerate(NAMES)],
        'defects': [{'upstream': f'dk-code-factory/dk-workflows#{number}', 'required_behavior': 'Keep original evidence.',
                     'delivery': [1], 'provenance': [{'pr': 1, 'merge_commit': 'b' * 40}],
                     'tests': [f'test_literal.Defects.test_defect_{number}'], 'live_acceptance': ['live_provider']}
                    for number in qualification.DEFECTS],
        'configuration_admission': [{'case': name, 'tests': ['test_literal.Common.test_admission']}
                                    for name in qualification.ADMISSION_CASES],
        'live_acceptance': {}, 'verified_combinations': []}
    documents = {}
    for procedure in qualification.PROCEDURES:
        paths = []
        for name in NAMES:
            for host in qualification.HOSTS:
                path = f'baselines/evidence/{procedure}-{name}-{host}.json'
                documents[path] = {'schema_version': 1, 'kind': 'acceptance_evidence', 'suite': 'cf-workflows',
                    'procedure': procedure,
                    'authorization': {'granted_by': 'owner', 'granted_at': '2027-01-01T00:00:00Z',
                        'reference': 'literal authorization', 'scope': 'disposable target'},
                    'plugin': {'version': current['version'], 'closure_digest': current['closure_digest']},
                    'engine': {'version': current['engine_version'],
                        'release': 'https://github.com/dk-code-factory/agent-workflow/releases/tag/v' + current['engine_version']},
                    'host': {'name': host, 'version': '1.0.0'},
                    'provider': {'name': 'provider', 'model': 'model', 'service_tier': 'default'},
                    'target': {'repository': 'literal/disposable', 'disposable': True},
                    'recorded_at': '2027-01-01T01:00:00Z', 'skill': name,
                    'scenarios': [{'id': scenario, 'result': 'passed',
                        'evidence_refs': [f'session:{procedure}-{name}-{host}-{scenario}']}
                        for scenario in qualification.PROCEDURES[procedure]],
                    'cost': {'complete': True, 'usd': 1.25}}
                paths.append(path)
                if procedure == 'live_provider':
                    matrix['verified_combinations'].append({'host': host, 'provider': 'provider',
                        'engine_version': current['engine_version'], 'record': path})
        matrix['live_acceptance'][procedure] = {'status': 'recorded', 'records': paths}
    return current, inventory, matrix, documents


class FunctionalCoverageRules(RuleCase):
    def setUp(self):
        super().setUp()
        self.current, self.inventory, self.matrix, self.documents = functional_fixture()
        self.tests = {}
        for reference in qualification.references(self.matrix):
            module, cls, method = reference.rsplit('.', 2)
            self.tests[reference] = {'path': 'tests/' + module + '.py', 'class': cls, 'name': method,
                'source': 'def ' + method + '(self): pass', 'module_doc': '', 'class_doc': ''}
        for number in qualification.DEFECTS:
            self.tests[f'test_literal.Defects.test_defect_{number}']['source'] += f' # dk-workflows#{number}'
        self.historical_source = ('class Defects:\n' + ''.join(
            f'    def test_defect_{number}(self): pass\n' for number in qualification.DEFECTS)).encode()

    def check(self, candidate=None, records=None, current=None):
        candidate = self.matrix if candidate is None else candidate
        records = self.documents if records is None else records
        texts = {ROOT / qualification.MATRIX: json.dumps(candidate),
                 ROOT / 'baselines/inventory.json': json.dumps(self.inventory),
                 **{ROOT / path: json.dumps(value) for path, value in records.items()}}
        known = {ROOT / 'cf_workflows/literal.py', ROOT / 'docs/literal.md', *texts}
        def read(path, *args, **options):
            if path not in texts: raise AssertionError('unexpected release read: ' + str(path))
            return texts[path]
        def git(argv, **options):
            self.assertEqual(argv[:3], ['git', '-C', str(ROOT)])
            if argv[3] == 'show': return SimpleNamespace(stdout=self.historical_source)
            self.assertIn(argv[3], ('cat-file', 'merge-base'))
            return SimpleNamespace(stdout=b'')
        with patch.object(Path, 'read_text', read), patch.object(Path, 'resolve', lambda path: path), \
                patch.object(Path, 'is_file', lambda path: path in texts), \
                patch.object(Path, 'exists', lambda path: path in known), \
                patch.object(qualification, 'index_tests', return_value=self.tests), \
                patch.object(release_gate.subprocess, 'run', side_effect=git):
            return release_gate.functional_coverage(self.current if current is None else current, ROOT)
    def test_functional_coverage_rejects_missing_host_stale_evidence_and_unqualified_combinations(self):
        self.check()
        for procedure in qualification.PROCEDURES:
            candidate = copy.deepcopy(self.matrix)
            paths = candidate['live_acceptance'][procedure]['records']
            paths[:] = [path for path in paths if self.documents[path]['host']['name'] == 'codex']
            if procedure == 'live_provider':
                candidate['verified_combinations'][:] = [item for item in candidate['verified_combinations'] if item['host'] == 'codex']
            with self.subTest(procedure=procedure), self.assertRaisesRegex(release_gate.ReleaseError, 'lacks ' + procedure):
                self.check(candidate)
        candidate = copy.deepcopy(self.matrix)
        candidate['verified_combinations'][:] = [item for item in candidate['verified_combinations'] if item['host'] == 'codex']
        with self.assertRaisesRegex(release_gate.ReleaseError, 'verified host/engine'): self.check(candidate)
        for field, value, message in (('version', '0.1.1', 'different suite version'),
                                      ('closure_digest', 'e' * 64, 'different plugin closure')):
            records = copy.deepcopy(self.documents)
            next(iter(records.values()))['plugin'][field] = value
            with self.subTest(field=field), self.assertRaisesRegex((ValueError, release_gate.ReleaseError), message):
                self.check(records=records)
        records = copy.deepcopy(self.documents)
        next(iter(records.values()))['engine']['version'] = '0.0.1'
        with self.assertRaisesRegex(ValueError, 'exact pinned engine'): self.check(records=records)
    def test_functional_inventory_must_match_the_shipped_report(self):
        changed = {**self.current, 'listed': self.current['listed'][:-1]}
        with self.assertRaisesRegex(release_gate.ReleaseError, 'inventory differs'):
            self.check(current=changed)
        self.check()


class ArchiveReached(BaseException):
    pass


class AssemblyAdmissionRules(RuleCase):
    def test_functional_mode_rejects_source_changes_before_writing_assets(self):
        current = functional_report()
        def command(fault):
            def git(argv, **options):
                if argv[3] == 'rev-parse': return SimpleNamespace(stdout=b'a' * 40 + b'\n')
                if argv[3] == 'diff':
                    if fault == 'dirty': raise subprocess.CalledProcessError(1, argv)
                    return SimpleNamespace(stdout=b'')
                if argv[3] == 'ls-files':
                    return SimpleNamespace(stdout=b'cf_workflows/untracked.py\n' if fault == 'untracked' else b'')
                self.assertEqual(argv[3], 'archive')
                raise ArchiveReached
            return git
        with patch.object(release_gate.package, 'report', return_value=current):
            for fault, message in (('dirty', 'differs from the tagged commit'),
                                   ('untracked', 'untracked source or acceptance inputs')):
                with self.subTest(fault=fault), patch.object(release_gate.subprocess, 'run', side_effect=command(fault)), \
                        self.assertRaisesRegex(release_gate.ReleaseError, message):
                    release_gate.assemble('v0.1.2', '/literal/output', ROOT, package_dir='/literal/package', require_functional=True)
            with patch.object(release_gate.subprocess, 'run', side_effect=command(None)), self.assertRaises(ArchiveReached):
                release_gate.assemble('v0.1.2', '/literal/output', ROOT, package_dir='/literal/package', require_functional=True)
    def test_source_only_numbered_release_rejects_before_writing(self):
        with patch.object(release_gate.package, 'report', return_value=report('0.1.2')), \
                self.assertRaisesRegex(release_gate.ReleaseError, 'requires a verified plugin package'):
            release_gate.assemble('v0.1.2', '/literal/output', ROOT)
        self.assertEqual(release_gate.gate('v0.1.2', report('0.1.2'), packaged=True), ('0.1.2', False))
