"""Qualification matrix, evidence and workflow scanning rules with literal inputs and read ports."""
import copy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import qualification
from scripts import check_acceptance as checker

PLUGIN = Path('/unit/plugin')
ENGINE = '9.8.7'
CLOSURE = 'a' * 64
DESCRIPTOR = {'version': '1.2.3'}
CHECKED = {'closure_digest': CLOSURE}
RECORD_PATH = 'baselines/evidence/live-provider-codex.json'
NAMES = ('dk-pr-iter', 'dk-pr-fix', 'dk-pr-review', 'dk-repo-onboard', 'dk-config', 'dk-preferences', 'dk-issue-alternatives', 'dk-pr-alternatives', 'dk-alternatives-review', 'dk-pr-review-alternatives', 'dk-plain-english', 'dk-asd-ste100', 'dk-code-simplify', 'dk-pr-reviewers-run', 'dk-pr-approvers', 'dk-pr-feedback-read', 'dk-pr-feedback-address', 'dk-pr-feedback-reply', 'dk-pr-review-post', 'dk-pr-description', 'dk-pr-decisions', 'dk-commit-split', 'dk-pr-split', 'dk-pr-publish', 'dk-ci-approve', 'dk-ci', 'dk-ci-flakes', 'dk-commit-message', 'dk-issue')
LISTED = set(NAMES)
CONFIGURATION_ROWS = ('dk-repo-onboard', 'dk-config', 'dk-preferences')
WORKFLOWS = {name: 'workflows/' + name + '.yml' for name in NAMES}
INVENTORY = {'skills': [{'name': name, 'delivery_issue': 1, 'intentional_differences': ['Live evidence pending.'],
                         'parity_status': 'not_implemented'} for name in NAMES]}


def matrix():
    return {'schema_version': 1, 'kind': 'acceptance_matrix', 'suite': 'cf-workflows',
        'rows': [{'skill': name, 'delivery_issues': [1], 'behavior': ['cf_workflows/qualification.py'],
                  'documentation': 'docs/qualification.md', 'composition': 'boundary' if name == 'dk-ci-flakes' else 'shared_workflow',
                  'direct': [f'test_fixture.Row{n}.test_direct', f'test_fixture.Row{n}.test_other'], 'composed': ['test_fixture.Common.test_composed'],
                  'recovery': ['test_fixture.Common.test_recovery'],
                  'status': {'parity': 'not_implemented', 'deterministic': 'fixture_verified',
                             'installed_workflow': True, 'native_execution': 'pending', 'live_acceptance': 'pending'},
                  'remaining': 'no release contains this evidence; ' + '; '.join(
                      f'Agent Workflow #{number}' for number in qualification.HOST_BLOCKERS)}
                 for n, name in enumerate(NAMES)],
        'defects': [{'upstream': f'dk-code-factory/dk-workflows#{number}', 'required_behavior': 'Preserve exact evidence.',
                     'delivery': [1], 'provenance': [{'pr': 1, 'merge_commit': 'b' * 40}],
                     'tests': [f'test_fixture.PendingReviews.test_defect_{number}'], 'live_acceptance': ['live_provider']}
                    for number in qualification.DEFECTS],
        'configuration_admission': [{'case': name, 'tests': ['test_fixture.Common.test_admission']}
                                    for name in qualification.ADMISSION_CASES],
        'live_acceptance': {name: {'status': 'pending_authorization', 'records': []} for name in qualification.PROCEDURES},
        'verified_combinations': []}


MATRIX = matrix()
TESTS = {}
for reference in qualification.references(MATRIX):
    module, cls, method = reference.rsplit('.', 2)
    TESTS[reference] = {'path': 'tests/' + module + '.py', 'class': cls, 'name': method,
                        'source': 'def ' + method + '(self): pass', 'module_doc': '', 'class_doc': ''}
for number in qualification.DEFECTS:
    TESTS[f'test_fixture.PendingReviews.test_defect_{number}']['source'] += f' # dk-workflows#{number}'
TESTS['test_routing.Routing.test_own_pr_routes_to_fixing_and_another_authors_to_review'] = {
    'path': 'tests/unit/test_routing.py', 'class': 'Routing', 'name': 'test_own_pr_routes_to_fixing_and_another_authors_to_review',
    'source': 'def test_own_pr_routes_to_fixing_and_another_authors_to_review(self): pass', 'module_doc': '', 'class_doc': ''}
GUIDE = '\n'.join(f'| `cf-workflows:{item["skill"]}` | {item["composition"]} | pending |' for item in MATRIX['rows']) + '\n'


def _test_index():
    return TESTS


def validate(value, records=None, tests=TESTS, closure_digest=CLOSURE):
    return qualification.validate(value, INVENTORY, descriptor_skills=LISTED, tests=tests, records=records,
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


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            guard = patch(target, side_effect=AssertionError('qualification rule attempted I/O: ' + target))
            guard.start()
            self.addCleanup(guard.stop)
        self.enterContext(patch.object(Path, 'resolve', lambda path, *args, **kwargs: Path(os.path.normpath(path))))


class SourceRules(RuleCase):
    def setUp(self):
        super().setUp()
        self.sources = {}
        def read(path, *args, **kwargs):
            if path not in self.sources:
                raise AssertionError('unexpected qualification source read: ' + str(path))
            return self.sources[path]
        self.enterContext(patch.object(Path, 'read_text', read))


class MatrixRows(RuleCase):
    def rejects(self, matrix, message, **extra):
        with self.assertRaisesRegex(qualification.MatrixError, message):
            validate(matrix, **extra)

    def test_missing_duplicate_and_alias_rows_reject(self):
        missing = copy.deepcopy(MATRIX)
        missing['rows'] = [item for item in missing['rows'] if item['skill'] != 'dk-ci-flakes']
        self.rejects(missing, "missing inventory row\\(s\\) \\['dk-ci-flakes'\\]")
        duplicate = copy.deepcopy(MATRIX)
        duplicate['rows'].append(copy.deepcopy(duplicate['rows'][0]))
        self.rejects(duplicate, 'appears twice')
        for alias in ('cf-workflows:dk-ci-flakes', 'dk-ci-*', 'dk-ci-flake', 'all'):
            with self.subTest(alias=alias):
                aliased = copy.deepcopy(MATRIX)
                row(aliased, 'dk-ci-flakes')['skill'] = alias
                self.rejects(aliased, 'not an inventory row')

    def test_a_row_cannot_point_at_another_row(self):
        for field, value in (('same_as', 'dk-ci'), ('alias_of', 'dk-ci'), ('covered_by', ['dk-ci'])):
            with self.subTest(field=field):
                aliased = copy.deepcopy(MATRIX)
                row(aliased, 'dk-ci-flakes')[field] = value
                self.rejects(aliased, 'unexpected field')

    def test_aggregate_or_empty_references_reject(self):
        for kind in ('direct', 'composed', 'recovery'):
            for aggregate in ('test_ci_skills', 'test_ci_skills.FlakeDiscovery', 'tests', '*', 'all tests passed', 'test_ci_skills.FlakeDiscovery.*', 'test_ci_skills.FlakeDiscovery.test_*'):
                with self.subTest(kind=kind, aggregate=aggregate):
                    matrix = copy.deepcopy(MATRIX)
                    row(matrix, 'dk-ci-flakes')[kind] = [aggregate]
                    self.rejects(matrix, 'not a single test method')
            with self.subTest(kind=kind, empty=True):
                matrix = copy.deepcopy(MATRIX)
                row(matrix, 'dk-ci-flakes')[kind] = []
                self.rejects(matrix, 'needs at least one scenario')

    def test_a_row_cannot_borrow_all_of_its_direct_evidence(self):
        matrix = copy.deepcopy(MATRIX)
        row(matrix, 'dk-ci-flakes')['direct'] = list(row(matrix, 'dk-ci')['direct'][:1])
        self.rejects(matrix, 'dk-ci-flakes: every direct scenario is shared with another row')

    def test_dangling_references_reject(self):
        for path in (('rows', 'direct'), ('rows', 'composed'), ('rows', 'recovery'), ('defects',), ('admission',)):
            with self.subTest(path=path):
                matrix = copy.deepcopy(MATRIX)
                ghost = 'test_ci_skills.FlakeDiscovery.test_that_does_not_exist'
                if path[0] == 'rows':
                    row(matrix, 'dk-ci-flakes')[path[1]].append(ghost)
                elif path[0] == 'defects':
                    matrix['defects'][0]['tests'].append(ghost)
                else:
                    matrix['configuration_admission'][0]['tests'].append(ghost)
                self.rejects(matrix, 'dangling test reference')

    def test_statuses_the_evidence_does_not_support_reject(self):
        cases = (({'parity': 'implemented'}, 'parity differs from the inventory'), ({'native_execution': 'verified'}, 'native_execution must be pending'), ({'live_acceptance': 'recorded'}, 'live_acceptance must be pending'), ({'installed_workflow': False}, 'installed_workflow must match'), ({'deterministic': 'live_verified'}, 'deterministic status'))
        for change, message in cases:
            with self.subTest(change=change):
                matrix = copy.deepcopy(MATRIX)
                row(matrix, 'dk-pr-alternatives')['status'].update(change)
                self.rejects(matrix, message)
        listed = copy.deepcopy(MATRIX)
        row(listed, 'dk-pr-fix')['status']['installed_workflow'] = False
        self.rejects(listed, 'installed_workflow must match')
        quiet = copy.deepcopy(MATRIX)
        row(quiet, 'dk-ci-flakes')['remaining'] = ' '
        self.rejects(quiet, 'must state what remains')

    def test_guide_table_must_match_the_matrix(self):
        text = GUIDE
        line = next((item for item in text.splitlines() if item.startswith('| `cf-workflows:dk-ci-flakes`')))
        for changed in (text.replace(line + '\n', ''), text.replace(line, line.replace('| pending |', '| verified |')), text.replace(line, line.replace('| boundary |', '| shared_workflow |'))):
            with self.assertRaises(qualification.MatrixError):
                checker.check_guide(MATRIX, changed)


class DefectRules(RuleCase):
    def test_exactly_the_nine_inherited_defects(self):
        missing = copy.deepcopy(MATRIX)
        missing['defects'] = missing['defects'][1:]
        extra = copy.deepcopy(MATRIX)
        extra['defects'].append({**copy.deepcopy(extra['defects'][0]), 'upstream': 'dk-code-factory/dk-workflows#999'})
        duplicate = copy.deepcopy(MATRIX)
        duplicate['defects'][1] = copy.deepcopy(duplicate['defects'][0])
        for matrix in (missing, extra, duplicate):
            with self.assertRaisesRegex(qualification.MatrixError, 'exactly the nine inherited defects'):
                validate(matrix)

    def test_defect_tests_must_name_their_defect(self):
        matrix = copy.deepcopy(MATRIX)
        defect = next((d for d in matrix['defects'] if d['upstream'].endswith('#240')))
        defect['tests'] = ['test_routing.Routing.test_own_pr_routes_to_fixing_and_another_authors_to_review']
        with self.assertRaisesRegex(qualification.MatrixError, 'does not name dk-workflows#240'):
            validate(matrix)

    def test_defects_need_provenance_and_live_procedures(self):
        for change, message in (({'provenance': []}, 'provenance missing'), ({'provenance': [{'pr': 1, 'merge_commit': 'main'}]}, 'full merge commit'), ({'live_acceptance': []}, 'live_acceptance'), ({'live_acceptance': ['manual_check']}, 'live_acceptance')):
            with self.subTest(change=change):
                matrix = copy.deepcopy(MATRIX)
                matrix['defects'][0].update(change)
                with self.assertRaisesRegex(qualification.MatrixError, message):
                    validate(matrix)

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
            return files[commit, path].encode()
        return (git, calls)

    def test_provenance_needs_an_ancestor_merge_commit_containing_the_test(self):
        defect = next((d for d in MATRIX['defects'] if d['upstream'].endswith('#260')))
        matrix = {**MATRIX, 'defects': [defect]}
        commit = defect['provenance'][0]['merge_commit']
        path = _test_index()[defect['tests'][0]]['path']
        body = 'class PendingReviews(Fixture):\n' + ''.join((f"    def {_test_index()[ref]['name']}(self):\n        pass\n" for ref in defect['tests']))
        git, calls = self.git({commit}, {(commit, path): body})
        qualification.check_provenance(matrix, _test_index(), git)
        self.assertIn(('merge-base', '--is-ancestor', commit, 'HEAD'), calls)
        git, _ = self.git(set(), {(commit, path): body})
        with self.assertRaisesRegex(qualification.MatrixError, 'is not in this history'):
            qualification.check_provenance(matrix, _test_index(), git)
        git, _ = self.git({commit}, {(commit, path): 'class PendingReviews(Fixture):\n    pass\n'})
        with self.assertRaisesRegex(qualification.MatrixError, 'not present in any listed merge commit'):
            qualification.check_provenance(matrix, _test_index(), git)
        elsewhere = 'class PendingReviews(Fixture):\n    pass\n\n\nclass Other(Fixture):\n' + ''.join((f"    def {_test_index()[ref]['name']}(self):\n        pass\n" for ref in defect['tests']))
        git, _ = self.git({commit}, {(commit, path): elsewhere})
        with self.assertRaisesRegex(qualification.MatrixError, 'not present in any listed merge commit'):
            qualification.check_provenance(matrix, _test_index(), git)


class AdmissionRules(RuleCase):
    def test_every_required_case_is_listed_once(self):
        missing = copy.deepcopy(MATRIX)
        missing['configuration_admission'] = missing['configuration_admission'][1:]
        renamed = copy.deepcopy(MATRIX)
        renamed['configuration_admission'][0]['case'] = 'admission'
        for matrix in (missing, renamed):
            with self.assertRaisesRegex(qualification.MatrixError, 'must list exactly'):
                validate(matrix)


class WorkflowRules(SourceRules):
    def test_blockers_follow_actual_declarations_through_calls_and_cycles(self):
        root = PLUGIN
        files = {'plain.yml': 'jobs:\n  session:\n    steps:\n    - uses: agent/run\n', 'helper.yml': "'on':\n  workflow_call:\n    secrets:\n      synthetic:\n        required: true\njobs:\n  action:\n    container:\n      files:\n      - helpers/\n", 'read-only.yml': 'jobs:\n  session:\n    steps:\n    - uses: agent/run\n      with:\n        agent: agents/ordinary.yaml\n', 'neutral.yml': 'jobs:\n  session:\n    steps:\n    - uses: agent/run\n      with:\n        agent: agents/neutral.yaml\n', 'catalog.yml': 'jobs:\n  session:\n    steps:\n    - uses: agent/run\n      with:\n        agent:\n          select: ordinary\n          definitions:\n            ordinary: agents/ordinary.yaml\n            guarded: agents/neutral.yaml\n', 'prose.yml': 'jobs:\n  session:\n    steps:\n    - uses: agent/run\n      with:\n        agent: agents/ordinary.yaml\n        prompt: |\n          with:\n            agent: agents/missing.yaml\n          definitions:\n            leaf: agents/missing.yaml\nschemas:\n  output:\n    properties:\n      definitions:\n        leaf: agents/missing.yaml\n      with:\n        agent: agents/missing.yaml\n      nested:\n        agent:\n          definitions:\n            leaf: agents/missing.yaml\n', 'non-native.yml': 'jobs:\n  session:\n    steps:\n    - uses: action/run\n      with:\n        agent: agents/missing.yaml\n', 'entry.yml': 'jobs:\n  help:\n    uses: workflows/helper.yml\n  run:\n    uses: workflows/neutral.yml\n', 'cycle.yml': 'jobs:\n  again:\n    uses: workflows/cycle.yml\n  help:\n    uses: workflows/helper.yml\n'}
        for name, text in files.items():
            self.sources[root / 'workflows' / name] = text
        self.sources[root / 'workflows' / 'agents' / 'ordinary.yaml'] = 'name: read-only\ninstructions: Inspect.\n'
        self.sources[root / 'workflows' / 'agents' / 'neutral.yaml'] = 'name: neutral\ntool-policy: read-only\n'
        for name, expected in (('plain.yml', set()), ('read-only.yml', set()), ('neutral.yml', {188}), ('catalog.yml', {188}), ('prose.yml', set()), ('non-native.yml', set()), ('entry.yml', {187, 188}), ('cycle.yml', {187})):
            with self.subTest(workflow=name):
                self.assertEqual(qualification.engine_requirements(root, 'workflows/' + name), expected)

    def test_schema_step_examples_never_open_agent_definitions(self):
        root = PLUGIN
        self.sources[root / 'workflows' / 'agents' / 'guarded.yaml'] = 'tool-policy: read-only\n'
        for path in ('agents/guarded.yaml', 'agents/nonexistent.yaml'):
            for example in ('    - uses: agent/run\n      with:\n        agent: ' + path + '\n', '    - with:\n        agent: ' + path + '\n      uses: agent/run\n'):
                with self.subTest(path=path, example=example):
                    self.sources[root / 'workflows' / 'entry.yml'] = 'schemas:\n  result:\n    type: object\n    enum:\n' + example + 'jobs:\n  check:\n    steps:\n    - run: echo ready\n'
                    self.assertEqual(qualification.engine_requirements(root, 'workflows/entry.yml'), set())

    def test_native_step_fields_are_unordered_and_never_borrow_from_a_sibling(self):
        root = PLUGIN
        self.sources[root / 'workflows' / 'agents' / 'guarded.yaml'] = 'tool-policy: read-only\n'
        self.sources[root / 'workflows' / 'agents' / 'ordinary.yaml'] = 'name: ordinary\n'
        for steps, expected in (('    - with:\n        agent: agents/guarded.yaml\n      uses: agent/run\n', {188}), ('    - with:\n        agent:\n          definitions:\n            leaf: agents/guarded.yaml\n          select: leaf\n      uses: agent/run\n', {188}), ('    - uses: agent/run\n      with:\n        agent: agents/ordinary.yaml\n    - uses: action/run\n      with:\n        agent: agents/guarded.yaml\n', set()), ('    - uses: action/run\n      with:\n        agent: agents/guarded.yaml\n    - with:\n        agent: agents/ordinary.yaml\n      uses: agent/run\n', set())):
            with self.subTest(steps=steps):
                self.sources[root / 'workflows' / 'entry.yml'] = 'jobs:\n  session:\n    steps:\n' + steps
                self.assertEqual(qualification.engine_requirements(root, 'workflows/entry.yml'), expected)

    def test_only_engine_control_and_lifecycle_lists_contain_nested_steps(self):
        root = PLUGIN
        self.sources[root / 'workflows' / 'agents' / 'guarded.yaml'] = 'tool-policy: read-only\n'
        self.sources[root / 'workflows' / 'agents' / 'ordinary.yaml'] = 'name: ordinary\n'
        for key in qualification.STEP_CHILDREN:
            with self.subTest(key=key):
                parent = '    - id: parent\n' if key in ('parallel', 'sequence') else '    - uses: agent/run\n      with:\n        agent: agents/ordinary.yaml\n'
                self.sources[root / 'workflows' / 'entry.yml'] = 'jobs:\n  session:\n    steps:\n' + parent + '      ' + key + ':\n      - with:\n          agent: agents/guarded.yaml\n        uses: agent/run\n'
                self.assertEqual(qualification.engine_requirements(root, 'workflows/entry.yml'), {188})
        self.sources[root / 'workflows' / 'entry.yml'] = 'jobs:\n  session:\n    steps:\n    - uses: agent/run\n      with:\n        agent: agents/ordinary.yaml\n        input:\n          sequence:\n          - uses: agent/run\n            with:\n              agent: agents/guarded.yaml\n'
        self.assertEqual(qualification.engine_requirements(root, 'workflows/entry.yml'), set())

    def test_local_workflow_edges_ignore_inert_examples_and_follow_real_calls(self):
        root = PLUGIN
        self.sources[root / 'workflows' / 'agents' / 'guarded.yaml'] = 'tool-policy: read-only\n'
        self.sources[root / 'workflows' / 'agents' / 'ordinary.yaml'] = 'name: ordinary\n'
        self.sources[root / 'workflows' / 'blocked.yml'] = 'on:\n  workflow_call:\n    secrets:\n      token:\n        required: true\njobs:\n  session:\n    steps:\n    - uses: agent/run\n      with:\n        agent: agents/guarded.yaml\n'
        for target in ('workflows/blocked.yml', 'workflows/nonexistent.yml'):
            with self.subTest(target=target):
                self.sources[root / 'workflows' / 'entry.yml'] = 'on:\n  workflow_call:\n    inputs:\n      payload:\n        type: object\n        default:\n          uses: ' + target + '\nschemas:\n  result:\n    type: object\n    enum:\n    - uses: ' + target + '\njobs:\n  session:\n    steps:\n    - uses: agent/run\n      with:\n        agent: agents/ordinary.yaml\n        prompt: |\n          uses: ' + target + '\n        input:\n          uses: ' + target + '\n'
                self.assertEqual(qualification.workflow_graph(root, 'workflows/entry.yml'), {'workflows/entry.yml'})
                self.assertEqual(qualification.engine_requirements(root, 'workflows/entry.yml'), set())
        self.sources[root / 'workflows' / 'entry.yml'] = 'jobs:\n  actual:\n    uses: workflows/blocked.yml\n'
        self.assertEqual(qualification.workflow_graph(root, 'workflows/entry.yml'), {'workflows/entry.yml', 'workflows/blocked.yml'})
        self.assertEqual(qualification.engine_requirements(root, 'workflows/entry.yml'), {187, 188})

    def test_invoked_step_definitions_project_literal_agents_and_nested_controls(self):
        root = PLUGIN
        self.sources[root / 'workflows' / 'agents' / 'configuration.yaml'] = 'tool-policy: read-only\n'
        definitions = 'step-definitions:\n  guarded:\n    step:\n      uses: agent/run\n      with:\n        agent: agents/configuration.yaml\n  wrapper:\n    step:\n      sequence:\n      - id: nested\n        use-definition: guarded\n  unused:\n    step:\n      uses: agent/run\n      with:\n        agent: agents/nonexistent.yaml\n'
        for steps, expected in (('    - run: echo ready\n', set()), ('    - id: session\n      use-definition: guarded\n', {188}), ('    - id: session\n      use-definition: wrapper\n', {188})):
            with self.subTest(steps=steps):
                self.sources[root / 'workflows' / 'entry.yml'] = definitions + 'jobs:\n  check:\n    steps:\n' + steps
                self.assertEqual(qualification.engine_requirements(root, 'workflows/entry.yml'), expected)

    def test_step_definition_projection_rejects_unresolved_paths_cycles_and_missing_uses(self):
        cases = (('', 'absent', 'unknown step definition absent'), ('step-definitions:\n  recursive:\n    step:\n      sequence:\n      - id: again\n        use-definition: recursive\n', 'recursive', 'recursive step definition recursive'), ('step-definitions:\n  guarded:\n    parameters:\n      path:\n        type: string\n    step:\n      uses: agent/run\n      with:\n        agent: ${{ parameters.path }}\n', 'guarded', 'agent/run agent: unresolved parameter'), ('step-definitions:\n  guarded:\n    parameters:\n      children:\n        type: array\n    step:\n      sequence: ${{ parameters.children }}\n', 'guarded', 'sequence step list: unresolved parameter'), ('step-definitions:\n  guarded:\n    step: {uses: agent/run}\n', 'guarded', 'qualification needs a block-form step'))
        root = PLUGIN
        for definitions, name, message in cases:
            with self.subTest(name=name, definitions=definitions):
                self.sources[root / 'workflows' / 'entry.yml'] = definitions + 'jobs:\n  check:\n    steps:\n    - id: session\n      use-definition: ' + name + '\n'
                with self.assertRaisesRegex(qualification.MatrixError, message):
                    qualification.engine_requirements(root, 'workflows/entry.yml')

    def test_step_definition_use_overrides_the_original_lifecycle_list(self):
        root = PLUGIN
        self.sources[root / 'workflows' / 'agents' / 'guarded.yaml'] = 'tool-policy: read-only\n'
        self.sources[root / 'workflows' / 'agents' / 'ordinary.yaml'] = 'name: ordinary\n'
        source = 'step-definitions:\n  lifecycle:\n    step:\n      uses: agent/run\n      with:\n        agent: agents/ordinary.yaml\n      onResult:\n      - uses: agent/run\n        with:\n          agent: agents/guarded.yaml\njobs:\n  check:\n    steps:\n    - id: session\n      use-definition: lifecycle\n'
        for override, expected in (('', {188}), ('      onResult: []\n', set())):
            with self.subTest(override=override):
                self.sources[root / 'workflows' / 'entry.yml'] = source + override
                self.assertEqual(qualification.engine_requirements(root, 'workflows/entry.yml'), expected)

    def test_required_secret_true_spellings_match_the_pinned_typed_yaml_decoder(self):
        legacy_true = ('y', 'Y', 'yes', 'Yes', 'YES', 'on', 'On', 'ON')
        legacy_false = ('n', 'N', 'no', 'No', 'NO', 'off', 'Off', 'OFF')
        positives = ['true', 'True', 'TRUE']
        negatives = ['false', 'False', 'FALSE', 'tRuE', 'yEs', 'oN', '1', 'null', '']
        for quote in ('', "'", '"'):
            positives.extend((quote + text + quote for text in legacy_true))
            negatives.extend((quote + text + quote for text in legacy_false))
        for quote in ("'", '"'):
            negatives.extend((quote + text + quote for text in ('true', 'True', 'TRUE', 'false', 'False', 'FALSE')))
        root = PLUGIN
        for values, expected in ((positives, {187}), (negatives, set())):
            for value in values:
                with self.subTest(required=value):
                    self.sources[root / 'workflows' / 'entry.yml'] = 'on:\n  workflow_call:\n    secrets:\n      token:\n        required: ' + value + '\n'
                    self.assertEqual(qualification.engine_requirements(root, 'workflows/entry.yml'), expected)

    def test_secret_binding_uses_only_direct_workflow_declarations(self):
        cases = (("'on':\n  workflow_call:\n    secrets:\n      token:\n        required: true\n", True), ('"on":\n    workflow_call:\n        secrets: # only synthetic fixture bindings\n            token:\n# A dedented comment does not terminate this declaration.\n                required: true # required by production\n', True), ('on:\n  workflow_call:\n    inputs:\n      request:\n        required: true\n    secrets:\n      token:\n        required: false\n', False), ('on:\n  workflow_call:\n    secrets:\n      token:\n        description: Optional.\njobs:\n  run:\n    secrets:\n      token: ${{ secrets.token }}\n', False), ('on:\n  workflow_call:\n    inputs:\n      payload:\n        secrets:\n          token:\n            required: true\n', False), ('schemas:\n  config:\n    properties:\n      secrets:\n        token:\n          required: true\n', False))
        root = PLUGIN
        for text, required in cases:
            with self.subTest(text=text):
                self.sources[root / 'workflows' / 'entry.yml'] = text
                self.assertEqual(qualification.engine_requirements(root, 'workflows/entry.yml'), {187} if required else set())

    def test_policy_is_a_root_definition_field_and_paths_stay_inside_plugin(self):
        root = PLUGIN
        workflow = root / 'workflows' / 'entry.yml'
        self.sources[workflow] = 'jobs:\n  run:\n    steps:\n    - uses: agent/run\n      with:\n        agent: agents/configuration.yaml\n'
        self.sources[workflow] = self.sources[workflow].replace('agent: agents/configuration.yaml', 'agent: "agents/configuration.yaml" # literal')
        definition = root / 'workflows' / 'agents' / 'configuration.yaml'
        for text, expected in (('name: config\nmetadata:\n  tool-policy: read-only\n', set()), ('name: config\ntool-policy: read-only # enforced grant\n', {188}), ('name: config\ntool-policy: "read-only" # quoted policy\n', {188}), ("name: config\ntool-policy: 'read-only'\n", {188})):
            with self.subTest(text=text):
                self.sources[definition] = text
                self.assertEqual(qualification.engine_requirements(root, 'workflows/entry.yml'), expected)
        self.sources[workflow] = self.sources[workflow].replace('agents/configuration.yaml', '../../outside.yaml')
        with self.assertRaisesRegex(qualification.MatrixError, 'outside the plugin root'):
            qualification.engine_requirements(root, 'workflows/entry.yml')


class EngineGapRules(SourceRules):
    def setUp(self):
        super().setUp()
        for name, workflow in WORKFLOWS.items():
            self.sources[PLUGIN / workflow] = (
                'jobs:\n  session:\n    steps:\n    - uses: agent/run\n      with:\n        agent: agents/guarded.yaml\n'
                if name in CONFIGURATION_ROWS else
                'on:\n  workflow_call:\n    secrets:\n      token:\n        required: true\n')
        self.sources[PLUGIN / 'workflows/agents/guarded.yaml'] = 'tool-policy: read-only\n'

    def rejects(self, matrix, message):
        with self.assertRaisesRegex(qualification.MatrixError, message):
            qualification.check_engine_blockers(matrix, PLUGIN, WORKFLOWS)

    def test_future_current_blockers_must_match_the_installed_graph(self):
        with patch.dict(qualification.ENGINE_BLOCKERS, {188: 'fixture policy unavailable'}), patch.object(qualification, 'DELIVERED_ENGINE_ISSUES', (149, 150, 151, 152, 187)):
            self.rejects(MATRIX, 'row dk-repo-onboard: remaining must cite Agent Workflow #188')
            matrix = copy.deepcopy(MATRIX)
            for name in CONFIGURATION_ROWS:
                row(matrix, name)['remaining'] += ' Needs Agent Workflow #188.'
            qualification.check_engine_blockers(matrix, PLUGIN, WORKFLOWS)
            row(matrix, 'dk-ci')['remaining'] += ' Needs Agent Workflow #188.'
            self.rejects(matrix, 'row dk-ci: remaining cites Agent Workflow #188, which')

    def test_delivered_features_are_not_current_missing_engine_capabilities(self):
        for number in (149, 150, 151, 152, 187, 188, 190):
            with self.subTest(number=number):
                matrix = copy.deepcopy(MATRIX)
                row(matrix, 'dk-ci')['remaining'] += f' Still needs Agent Workflow #{number}.'
                self.rejects(matrix, f'row dk-ci: remaining cites delivered engine capabilities Agent Workflow #{number}')

    def test_every_installed_entry_names_host_admission_and_dispatch_gaps(self):
        for name in WORKFLOWS:
            for number in qualification.HOST_BLOCKERS:
                with self.subTest(name=name, number=number):
                    matrix = {'rows': [copy.deepcopy(row(MATRIX, name))]}
                    text = row(matrix, name)['remaining']
                    self.assertIn(f'Agent Workflow #{number}', text)
                    row(matrix, name)['remaining'] = text.replace(f'Agent Workflow #{number}', 'an upstream issue')
                    self.rejects(matrix, f'row {name}: remaining must cite host admission/entry gaps Agent Workflow #{number} ')

    def test_a_row_must_name_the_missing_release(self):
        matrix = copy.deepcopy(MATRIX)
        for text in ('Blocked by Agent Workflow #187.', 'It has never run through a released engine; blocked by Agent Workflow #187.'):
            with self.subTest(text=text):
                row(matrix, 'dk-ci')['remaining'] = text
                self.rejects(matrix, 'row dk-ci: remaining must name the missing engine release')

    def test_an_implemented_row_has_no_release_gap_to_name(self):
        matrix = copy.deepcopy(MATRIX)
        row(matrix, 'dk-ci')['status']['parity'] = 'implemented'
        for remaining in (None, ''):
            with self.subTest(remaining=remaining):
                row(matrix, 'dk-ci')['remaining'] = remaining
                qualification.check_engine_blockers(matrix, PLUGIN, WORKFLOWS)


class EvidenceRules(RuleCase):
    def test_listed_records_must_exist_and_statuses_follow_them(self):
        recorded = copy.deepcopy(MATRIX)
        recorded['live_acceptance']['github_publication']['status'] = 'recorded'
        with self.assertRaisesRegex(qualification.MatrixError, 'pending_authorization until a record'):
            validate(recorded)
        listed = copy.deepcopy(MATRIX)
        listed['live_acceptance']['github_publication'] = {'status': 'recorded', 'records': ['baselines/evidence/x.json']}
        with self.assertRaisesRegex(qualification.MatrixError, 'record baselines/evidence/x.json is missing'):
            validate(listed)
        combination = copy.deepcopy(MATRIX)
        combination['verified_combinations'] = [{'host': 'codex', 'provider': 'p', 'engine_version': ENGINE, 'record': RECORD_PATH}]
        with self.assertRaisesRegex(qualification.MatrixError, 'needs an accepted live_provider record'):
            validate(combination)

    def test_incomplete_unauthorized_or_stale_records_reject(self):
        cases = ((lambda r: r['authorization'].update(granted_by=''), 'explicit authorization'), (lambda r: r.pop('authorization'), 'missing field'), (lambda r: r['plugin'].update(closure_digest='0' * 64), 'different plugin closure'), (lambda r: r['engine'].update(version='0.2.1'), 'exact pinned engine version'), (lambda r: r['engine'].update(release='https://example.invalid/engine'), 'exact pinned engine version'), (lambda r: r['engine'].update(release='https://github.com/dk-code-factory/agent-workflow/releases/tag/v0.2.1'), 'exact pinned engine version'), (lambda r: r['host'].update(name='vscode'), 'unknown host'), (lambda r: r['target'].update(disposable=False), 'disposable target'), (lambda r: r['scenarios'].pop(), 'must record exactly the scenarios'), (lambda r: r['scenarios'][0].update(result='failed'), 'needs a passing result'), (lambda r: r['scenarios'][0].update(evidence_refs=[]), 'needs a passing result'), (lambda r: r['cost'].update(complete=False, usd=None), 'complete measured dollar cost'), (lambda r: r.update(skill='dk-everything'), 'exactly one inventory row'), (lambda r: r.update(skill=['dk-pr-fix', 'dk-pr-review']), 'exactly one inventory row'), (lambda r: r['scenarios'][0].update(evidence_refs=['']), 'evidence references must be distinct'), (lambda r: r['scenarios'][0].update(evidence_refs=['   ']), 'evidence references must be distinct'), (lambda r: r['scenarios'][0].update(evidence_refs=['looked fine']), 'evidence references must be distinct'), (lambda r: r['scenarios'][0].update(evidence_refs=['session:1', 'session:1']), 'evidence references must be distinct'), (lambda r: r.update(procedure='github_publication'), 'procedure mismatch'), (lambda r: r.update(transcript='...'), 'unexpected field'), (lambda r: r['host'].update(version=None), 'unknown host'), (lambda r: r['host'].update(version=1), 'unknown host'), (lambda r: r['plugin'].update(version=''), 'plugin version required'), (lambda r: r['target'].update(repository=None), 'target repository required'), (lambda r: r.update(recorded_at=' '), 'recorded_at required'), (lambda r: r['cost'].update(usd=True), 'complete measured dollar cost'), (lambda r: r['cost'].update(usd=-1), 'complete measured dollar cost'), (lambda r: r['cost'].update(usd=float('nan')), 'complete measured dollar cost'), (lambda r: r['cost'].update(usd=float('inf')), 'complete measured dollar cost'), (lambda r: r['scenarios'][0].pop('id'), 'each scenario needs a string id'), (lambda r: r['scenarios'][0].update(id=['x']), 'each scenario needs a string id'), (lambda r: r['scenarios'].append('x'), 'each scenario needs a string id'))
        for change, message in cases:
            with self.subTest(message=message):
                document = record()
                change(document)
                with self.assertRaisesRegex(qualification.MatrixError, message):
                    qualification.validate_record(document, 'live_provider', inventory=INVENTORY, closure_digest=CHECKED['closure_digest'], engine_version=ENGINE)
        with self.assertRaisesRegex(qualification.MatrixError, 'different plugin closure'):
            qualification.validate_record(record(), 'live_provider', inventory=INVENTORY, closure_digest=None, engine_version=ENGINE)

    def test_malformed_record_listings_reject_as_matrix_errors(self):
        for name, change in (('unhashable record path', lambda m: m['live_acceptance']['live_provider'].update(status='recorded', records=[['x']])), ('unhashable combination record', lambda m: m.update(verified_combinations=[{'host': 'codex', 'provider': 'p', 'engine_version': ENGINE, 'record': ['x']}]))):
            with self.subTest(name):
                matrix = copy.deepcopy(MATRIX)
                change(matrix)
                with self.assertRaises(qualification.MatrixError):
                    validate(matrix, qualification.read_records(matrix, PLUGIN))

    def test_one_shared_run_cannot_verify_every_row(self):
        everything = [item['name'] for item in INVENTORY['skills']]
        aggregate = record()
        aggregate.pop('skill')
        aggregate['skills'] = everything
        with self.assertRaisesRegex(qualification.MatrixError, 'missing field|unexpected field'):
            validate(with_live_provider(MATRIX, {RECORD_PATH: {**aggregate, 'skill': 'dk-pr-fix'}}), records={RECORD_PATH: {**aggregate, 'skill': 'dk-pr-fix'}})
        shared = {f'baselines/evidence/{name}.json': {**record(), 'skill': name} for name in ('dk-pr-fix', 'dk-ci')}
        with self.assertRaisesRegex(qualification.MatrixError, 'each row needs its own observations'):
            validate(with_live_provider(MATRIX, shared), records=shared)
        own = {f'baselines/evidence/{name}.json': record(skill=name) for name in ('dk-pr-fix', 'dk-ci')}
        accepted = validate(with_live_provider(MATRIX, own), records=own)
        self.assertEqual(accepted['native_rows'], {'dk-pr-fix', 'dk-ci'})

    def test_each_procedure_has_its_own_scenarios(self):
        for procedure in qualification.PROCEDURES:
            with self.subTest(procedure=procedure):
                qualification.validate_record(record(procedure), procedure, inventory=INVENTORY, closure_digest=CHECKED['closure_digest'], engine_version=ENGINE)
                other = next((name for name in qualification.PROCEDURES if name != procedure))
                with self.assertRaisesRegex(qualification.MatrixError, 'must record exactly the scenarios'):
                    qualification.validate_record({**record(other), 'procedure': procedure}, procedure, inventory=INVENTORY, closure_digest=CHECKED['closure_digest'], engine_version=ENGINE)


    def test_accepted_evidence_verifies_only_its_own_row(self):
        document = record()
        matrix = with_live_provider(MATRIX, {RECORD_PATH: document})
        accepted = validate(matrix, records={RECORD_PATH: document})
        self.assertEqual((accepted['combinations'], accepted['native_rows']), (1, {'dk-pr-fix'}))
        self.assertEqual(row(matrix, 'dk-pr-fix')['status']['live_acceptance'], 'pending')
        unlisted = copy.deepcopy(matrix)
        row(unlisted, 'dk-pr-review')['status']['native_execution'] = 'verified'


class ReleaseRules(SourceRules):
    def test_a_matrix_that_is_not_an_object_is_a_release_blocker(self):
        for document in ([], 'matrix', 1, {'live_acceptance': []}, {'live_acceptance': {'x': {'records': 1}}}):
            with self.subTest(document=document):
                self.assertEqual(qualification.read_records(document, PLUGIN), {})
                self.sources[PLUGIN / qualification.MATRIX] = json.dumps(document)
                [blocker] = qualification.release_blockers(
                    PLUGIN, inventory=INVENTORY, descriptor_skills=LISTED,
                    closure_digest=CLOSURE, engine_version=ENGINE)
                self.assertEqual(blocker['prerequisite'], 'acceptance matrix')

    def test_valid_literal_matrix_and_evidence_have_exact_release_blockers(self):
        self.assertEqual(validate(MATRIX)['native_rows'], set())
        checker.check_guide(MATRIX, GUIDE)
        self.sources[PLUGIN / qualification.MATRIX] = json.dumps(MATRIX)
        with patch.object(Path, 'is_file', return_value=False):
            blockers = qualification.release_blockers(PLUGIN, inventory=INVENTORY, descriptor_skills=LISTED,
                                                      closure_digest=CLOSURE, engine_version=ENGINE)
        self.assertEqual([item['prerequisite'] for item in blockers],
                         ['live acceptance: ' + name for name in qualification.PROCEDURES] +
                         ['compatibility', 'acceptance matrix'])
        document = record()
        supplied = with_live_provider(MATRIX, {RECORD_PATH: document})
        self.sources[PLUGIN / qualification.MATRIX] = json.dumps(supplied)
        self.sources[PLUGIN / RECORD_PATH] = json.dumps(document)
        with patch.object(Path, 'is_file', lambda path: path in self.sources):
            blockers = qualification.release_blockers(PLUGIN, inventory=INVENTORY, descriptor_skills=LISTED,
                                                      closure_digest=CLOSURE, engine_version=ENGINE)
        self.assertEqual([item['prerequisite'] for item in blockers],
                         ['live acceptance: user_supplied_skill', 'live acceptance: github_publication', 'acceptance matrix'])
        self.assertEqual(blockers[-1]['missing'], '28 of 29 rows lack native-execution evidence on a verified combination')


class PathAndIndexRules(RuleCase):
    def test_implementations_and_guide_paths_are_relative_and_exist_inside_the_repository(self):
        document = {'rows': [{'skill': 'dk-ci', 'behavior': ['cf_workflows/qualification.py'],
                              'documentation': 'docs/qualification.md'}]}
        with patch.object(Path, 'exists', lambda path: path in (
                PLUGIN / 'cf_workflows/qualification.py', PLUGIN / 'docs/qualification.md')):
            qualification.check_paths(document, PLUGIN)
            for behavior, documentation in ((['/unit/plugin/README.md'], 'docs/qualification.md'),
                                             (['cf_workflows/qualification.py'], 'docs/../../outside.md'),
                                             (['cf_workflows/missing.py'], 'docs/qualification.md')):
                with self.subTest(behavior=behavior, documentation=documentation), self.assertRaises(qualification.MatrixError):
                    qualification.check_paths({'rows': [{**document['rows'][0], 'behavior': behavior,
                                                        'documentation': documentation}]}, PLUGIN)

    def test_source_index_uses_exact_methods_and_docstrings_from_the_reader(self):
        source = ('"""dk-workflows#244 module marker."""\nclass Fixture:\n    pass\n'
                  'class Example(Fixture):\n    """dk-workflows#255 class marker."""\n'
                  '    def test_exact(self):\n        """dk-workflows#260 method marker."""\n        pass\n'
                  '    def helper(self):\n        pass\n')
        path = PLUGIN / 'tests/nested/test_fixture.py'
        with patch.object(Path, 'rglob', return_value=iter([path])), \
                patch.object(Path, 'read_text', lambda value: source):
            indexed = qualification.index_tests(PLUGIN / 'tests')
        self.assertEqual(set(indexed), {'nested.test_fixture.Example.test_exact'})
        test = indexed['nested.test_fixture.Example.test_exact']
        self.assertEqual((test['path'], test['class'], test['name']),
                         ('tests/nested/test_fixture.py', 'Example', 'test_exact'))
        self.assertNotIn('def helper', test['source'])
        for number in (244, 255, 260):
            self.assertTrue(qualification._marked(test, number))
        self.assertFalse(qualification._marked(test, 24))
