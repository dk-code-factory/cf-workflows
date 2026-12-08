"""Committed qualification boundaries: source indexing, provenance, package graphs and staged evidence.

Rule and field permutations live in test_qualification_rules. These checks read
real committed documents, paths and Git provenance, stage release evidence and
load disposable tests through the acceptance runner. No provider or GitHub is contacted.
"""
import copy
from functools import cache
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from cf_workflows import package, qualification  # noqa: E402

SPEC = importlib.util.spec_from_file_location('check_acceptance', ROOT / 'scripts/check_acceptance.py')
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)

INVENTORY = json.loads((ROOT / 'baselines/inventory.json').read_text())
MATRIX = qualification.load(ROOT)
CHECKED = package.check(package.ROOT)
DESCRIPTOR = CHECKED['descriptor']
LISTED = {skill['name'] for skill in DESCRIPTOR['skills']}
ENGINE = DESCRIPTOR['engine-version']
_DEFAULT_TESTS = object()
RECORD_PATH = 'baselines/evidence/live-provider-codex.json'


@cache
def _test_index():
    return qualification.index_tests(ROOT / 'tests')


def validate(matrix, records=None, tests=_DEFAULT_TESTS, closure_digest=CHECKED['closure_digest']):
    if tests is _DEFAULT_TESTS:
        tests = _test_index()
    return qualification.validate(matrix, INVENTORY, descriptor_skills=LISTED, tests=tests, records=records,
                                  closure_digest=closure_digest, engine_version=ENGINE)


def row(matrix, name):
    return next(item for item in matrix['rows'] if item['skill'] == name)


def record(procedure='live_provider', skill='dk-pr-fix'):
    return {
        'schema_version': 1, 'kind': 'acceptance_evidence', 'suite': 'cf-workflows', 'procedure': procedure,
        'authorization': {'granted_by': 'owner', 'granted_at': '2027-01-01T00:00:00Z',
                          'reference': 'https://example.invalid/authorization', 'scope': 'disposable repo only'},
        'plugin': {'version': DESCRIPTOR['version'], 'closure_digest': CHECKED['closure_digest']},
        'engine': {'version': ENGINE,
                   'release': f'https://github.com/dk-code-factory/agent-workflow/releases/tag/v{ENGINE}'},
        'host': {'name': 'codex', 'version': '1.0.0'},
        'provider': {'name': 'provider', 'model': 'model', 'service_tier': 'default'},
        'target': {'repository': 'example/disposable', 'disposable': True},
        'recorded_at': '2027-01-01T01:00:00Z', 'skill': skill,
        'scenarios': [{'id': name, 'result': 'passed', 'evidence_refs': [f'session:{skill}-{procedure}-{name}']}
                      for name in qualification.PROCEDURES[procedure]],
        'cost': {'complete': True, 'usd': 1.25},
    }


def with_live_provider(matrix, documents):
    """List each {path: record} as live-provider evidence with its combination and verified row."""
    matrix = copy.deepcopy(matrix)
    matrix['live_acceptance']['live_provider'] = {'status': 'recorded', 'records': list(documents)}
    matrix['verified_combinations'] = [{'host': 'codex', 'provider': 'provider', 'engine_version': ENGINE,
                                        'record': path} for path in documents]
    for document in documents.values():
        row(matrix, document['skill'])['status']['native_execution'] = 'verified'
    return matrix


class CommittedMatrix(unittest.TestCase):
    def test_test_source_index_is_lazy_complete_and_cached(self):
        original = qualification.index_tests
        indexed = []

        def index(path):
            complete = original(path)
            indexed.append(complete)
            return complete

        spec = importlib.util.spec_from_file_location('qualification_lazy_contract', __file__)
        module = importlib.util.module_from_spec(spec)
        with patch.object(qualification, 'index_tests', side_effect=index) as read_index:
            spec.loader.exec_module(module)
            read_index.assert_not_called()
            complete = module._test_index()
            read_index.assert_called_once_with(ROOT / 'tests')
            self.assertIs(complete, indexed[0])
            self.assertIs(module._test_index(), complete)
            read_index.assert_called_once()
        for name in ('test_committed_matrix_traces_every_row_defect_and_case',
                     'test_test_source_index_is_lazy_complete_and_cached'):
            item = complete[f'test_qualification.CommittedMatrix.{name}']
            self.assertEqual(item['path'], 'tests/unit/test_qualification.py')
            self.assertIn('def ' + name + '(', item['source'])

    def test_default_and_explicit_test_indexes_preserve_reference_validation(self):
        matrix = copy.deepcopy(MATRIX)
        row(matrix, 'dk-ci-flakes')['direct'] = ['test_missing.Missing.test_missing']
        for options in ({}, {'tests': _test_index()}, {'tests': {}}):
            with self.subTest(explicit='tests' in options), self.assertRaisesRegex(
                    qualification.MatrixError, 'dangling test reference'):
                validate(matrix, **options)
        # Explicit None has always requested shape-only validation. It must
        # neither resolve the default index nor turn into an empty index.
        with patch(__name__ + '._test_index', side_effect=AssertionError('unexpected index')):
            accepted = validate(matrix, tests=None)
        self.assertEqual((accepted['combinations'], accepted['native_rows']), (0, set()))

    def test_committed_matrix_traces_every_row_defect_and_case(self):
        accepted = validate(MATRIX)
        qualification.check_paths(MATRIX, ROOT)
        checker.check_guide(MATRIX, (ROOT / checker.GUIDE).read_text())
        self.assertEqual([item['skill'] for item in MATRIX['rows']],
                         [item['name'] for item in INVENTORY['skills']])
        self.assertEqual(sorted(int(d['upstream'].rsplit('#', 1)[1]) for d in MATRIX['defects']),
                         sorted(qualification.DEFECTS))
        self.assertEqual((accepted['combinations'], accepted['native_rows']), (0, set()))
        for item in MATRIX['rows']:
            self.assertEqual((item['status']['native_execution'], item['status']['live_acceptance'],
                              item['status']['parity']), ('pending', 'pending', 'not_implemented'))

    def test_committed_defect_provenance_is_in_this_history(self):
        try:
            checker.git('rev-parse', '--verify', 'da21e12a93fa4aba85ebbc45af648fbb11f3eb19^{commit}')
        except Exception:  # noqa: BLE001 - a shallow or exported tree has no history to check
            self.skipTest('the provenance commits are not in this checkout')
        qualification.check_provenance(MATRIX, _test_index(), checker.git)

    def test_release_stays_blocked_on_every_unverified_capability(self):
        status = package.inventory_status(DESCRIPTOR, ROOT, closure_digest=CHECKED['closure_digest'])
        self.assertFalse(status['releasable'])
        blockers = [item['prerequisite'] for item in status['blockers']]
        for name in ('live acceptance: user_supplied_skill', 'live acceptance: live_provider',
                     'live acceptance: github_publication', 'compatibility', 'acceptance matrix'):
            self.assertIn(name, blockers)


class RowsCannotBeStoodInFor(unittest.TestCase):
    def rejects(self, matrix, message, **extra):
        with self.assertRaisesRegex(qualification.MatrixError, message):
            validate(matrix, **extra)


    def test_rows_must_name_existing_code_and_their_guide(self):
        matrix = copy.deepcopy(MATRIX)
        row(matrix, 'dk-ci-flakes')['behavior'] = ['cf_workflows/missing.py']
        with self.assertRaisesRegex(qualification.MatrixError, 'does not exist'):
            qualification.check_paths(matrix, ROOT)


class Defects(unittest.TestCase):


    def git(self, ancestors, files):
        calls = []

        def git(*args):
            calls.append(args)
            if args[0] == 'cat-file':
                return b''
            if args[0] == 'merge-base':
                if args[2] not in ancestors:
                    raise RuntimeError('not an ancestor')
                return b''
            commit, path = args[1].split(':', 1)
            if (commit, path) not in files:
                raise RuntimeError('missing')
            return files[(commit, path)].encode()
        return git, calls


WORKFLOWS = {skill['name']: skill['workflow'] for skill in DESCRIPTOR['skills']}
CONFIGURATION_ROWS = ('dk-repo-onboard', 'dk-config', 'dk-preferences')


class EngineBlockers(unittest.TestCase):
    """Each installed row names current fixture gaps and keeps the release evidence boundary."""

    def rejects(self, matrix, message):
        with self.assertRaisesRegex(qualification.MatrixError, message):
            qualification.check_engine_blockers(matrix, package.ROOT, WORKFLOWS)

    def test_committed_rows_cite_the_blockers_of_their_installed_graphs(self):
        qualification.check_engine_blockers(MATRIX, package.ROOT, WORKFLOWS)
        derived = {name: qualification.engine_blockers(package.ROOT, workflow) for name, workflow in WORKFLOWS.items()}
        self.assertEqual(set(derived), {item['skill'] for item in MATRIX['rows']})
        for name, needed in derived.items():
            self.assertEqual(needed, set(), name)
            self.assertEqual(qualification.engine_requirements(package.ROOT, WORKFLOWS[name]),
                             {188} if name in CONFIGURATION_ROWS else {187}, name)

    def test_package_lists_release_and_native_policy_fixture_gaps(self):
        blockers = dict(package.UPSTREAM_BLOCKERS)
        self.assertNotIn('plugin test secrets', blockers)
        self.assertIn('#149-#152', blockers['engine release'])
        self.assertFalse({'helper state mount', 'plugin test container jobs', 'native operation receipt'} & blockers.keys())
        status = package.inventory_status(DESCRIPTOR, ROOT, closure_digest=CHECKED['closure_digest'])
        self.assertNotIn('plugin test native policy', [item['prerequisite'] for item in status['blockers']])

    def test_delivered_secret_capability_matches_the_source_actually_built(self):
        from scripts import check_package_build
        self.assertEqual(qualification.DEVELOPMENT_ENGINE_COMMIT, check_package_build.TOOLCHAIN_COMMIT)
        self.assertTrue({187, 188} <= set(qualification.DELIVERED_ENGINE_ISSUES))
        self.assertFalse({187, 188} & set(qualification.ENGINE_BLOCKERS))
        for workflow in WORKFLOWS.values():
            required = qualification.engine_requirements(package.ROOT, workflow)
            self.assertEqual(qualification.engine_blockers(package.ROOT, workflow), required - {187, 188})


class LiveEvidence(unittest.TestCase):

    def test_an_accepted_record_verifies_only_its_rows_and_never_releases(self):
        document = record()
        matrix = with_live_provider(MATRIX, {RECORD_PATH: document})
        with tempfile.TemporaryDirectory() as temp:
            repository = Path(temp) / 'repo copy'
            (repository / 'baselines/evidence').mkdir(parents=True)
            for name in ('sources.json', 'inventory.json'):
                shutil.copy(ROOT / 'baselines' / name, repository / 'baselines' / name)
            (repository / qualification.MATRIX).write_text(json.dumps(matrix))
            (repository / RECORD_PATH).write_text(json.dumps(document))
            status = package.inventory_status(DESCRIPTOR, repository, closure_digest=CHECKED['closure_digest'])
            blockers = [item['prerequisite'] for item in status['blockers']]
            self.assertFalse(status['releasable'])
            self.assertNotIn('live acceptance: live_provider', blockers)
            self.assertNotIn('compatibility', blockers)
            self.assertIn('live acceptance: github_publication', blockers)
            self.assertIn('engine release', blockers)
            self.assertIn('28 of 29 rows lack native-execution evidence',
                          next(item['missing'] for item in status['blockers']
                               if item['prerequisite'] == 'acceptance matrix'))
            # The same record no longer counts for a different plugin closure.
            stale = package.inventory_status(DESCRIPTOR, repository, closure_digest='0' * 64)
            self.assertIn('recorded for a different plugin closure', stale['blockers'][-1]['missing'])


    def test_record_files_outside_the_repository_are_never_read(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / 'repo' / 'docs').mkdir(parents=True)
            (base / 'outside.json').write_text('{}')
            (base / 'repo' / 'docs' / 'inside.json').write_text('{}')
            (base / 'repo' / 'docs' / 'link.json').symlink_to(base / 'outside.json')
            listed = [str(base / 'outside.json'), '../outside.json', 'docs/../../outside.json', 'docs/link.json',
                      'docs/inside.json']
            matrix = {'live_acceptance': {'live_provider': {'records': listed}}}
            self.assertEqual(qualification.read_records(matrix, base / 'repo'), {'docs/inside.json': {}})


class RunReportsEachTest(unittest.TestCase):
    def test_skipped_failing_and_missing_tests_never_count_as_passing(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / 'test_fixture_outcomes.py').write_text(textwrap.dedent('''
                import unittest

                class Outcomes(unittest.TestCase):
                    def test_passes(self):
                        pass

                    def test_fails(self):
                        self.fail('no')

                    def test_errors(self):
                        raise RuntimeError('no')

                    @unittest.skip('not here')
                    def test_skipped(self):
                        pass

                    def test_subtest_fails(self):
                        with self.subTest(case=1):
                            self.fail('no')
            '''))
            sys.path.insert(0, temp)
            try:
                outcomes = checker.run([f'test_fixture_outcomes.Outcomes.{name}' for name in (
                    'test_passes', 'test_fails', 'test_errors', 'test_skipped', 'test_subtest_fails', 'test_absent')])
            finally:
                sys.path.remove(temp)
                sys.modules.pop('test_fixture_outcomes', None)
        prefix = 'test_fixture_outcomes.Outcomes.'
        self.assertEqual(outcomes[prefix + 'test_passes'], 'passed')
        self.assertEqual(outcomes[prefix + 'test_fails'], 'failed')
        self.assertEqual(outcomes[prefix + 'test_errors'], 'error')
        self.assertEqual(outcomes[prefix + 'test_skipped'], 'skipped')
        self.assertEqual(outcomes[prefix + 'test_subtest_fails'], 'failed')
        self.assertNotEqual(outcomes[prefix + 'test_absent'], 'passed')


if __name__ == '__main__':
    unittest.main()
