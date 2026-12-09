"""The 29-row acceptance matrix, inherited-defect coverage and release evidence (#38).

`baselines/acceptance-matrix.json` traces every inventory row to its
implementing code, its own deterministic direct and composed scenarios, its
recovery or permission-denial scenarios and its honest compatibility status. It
maps the nine inherited dk-workflows defects to deterministic tests with merge
provenance, lists the configuration-admission cases, and records separately
authorized live acceptance and verified host/provider/engine combinations.

This module validates that document. It is standard-library only and runs
nothing: test references are resolved by parsing the test sources, and Git
provenance is checked through a caller-supplied `git` function. A missing row,
an alias, an aggregate reference (a module, a class, a whole suite or a count)
and a dangling test reference all reject. A live-evidence record counts only
when it is complete, authorized and bound to the current plugin closure and the
exact pinned engine release; deterministic success never promotes a capability.
"""
from . import persistence
import ast
import json
import math
from pathlib import Path, PurePosixPath
import re

SUITE = 'cf-workflows'
MATRIX = 'baselines/acceptance-matrix.json'
HOSTS = ('codex', 'claude')

# The nine inherited upstream defects of the suite tracker (#10, "Known defects").
DEFECTS = (244, 255, 253, 260, 254, 259, 239, 241, 240)

# Configuration-admission cases the parent issues (#2, #9, #10) require.
ADMISSION_CASES = (
    'default_plan_structural_only',
    'default_plan_loads_no_skills',
    'structural_rejection_before_engine',
    'semantic_verdicts',
    'clarification_and_reconciliation',
    'prohibitions_cannot_be_waived',
    'permission_denial',
    'unsupported_capability',
    'supplied_skills_rejected_until_supported',
    'selective_acceptance_reuse',
    'configuration_write_recovery',
    'no_import_of_prior_settings_or_state',
    'bootstrap_boundary',
    'unconfigured_fixture_fails_closed',
)

# Separately authorized live procedures and the scenarios each record must pass.
PROCEDURES = {
    'user_supplied_skill': (
        'admitted_by_content_digest',
        'loaded_only_into_selected_occurrence',
        'engine_observed_invocation',
        'declared_children_observed',
        'host_installed_skill_never_discovered',
        'report_only_claim_rejected',
        'default_plan_loads_no_skill',
    ),
    'live_provider': (
        'engine_managed_native_sessions',
        'independent_verification_session',
        'same_session_continuation',
        'claim_and_result_loss_reconciled',
        'capacity_one',
        'native_sessions_never_publish',
        'semantic_validator_session',
        'measured_dollar_cost',
    ),
    'github_publication': (
        'exact_intent_receipts_per_write_kind',
        'lost_response_reconciled_without_resend',
        'pending_review_rejection_settles_not_applied',
        'outstanding_review_requests_hold_merge',
        'body_only_findings_published',
        'replies_settled_before_review',
        'fork_ci_approval_per_attempt',
    ),
}

ROW_KEYS = {'skill', 'delivery_issues', 'behavior', 'documentation', 'composition', 'direct', 'composed',
            'recovery', 'status', 'remaining'}
STATUS_KEYS = {'parity', 'deterministic', 'installed_workflow', 'native_execution', 'live_acceptance'}
COMPOSITIONS = ('shared_workflow', 'delegate', 'boundary')
DEFECT_KEYS = {'upstream', 'required_behavior', 'delivery', 'provenance', 'tests', 'live_acceptance'}
TEST_ID = re.compile(r'(?:[a-z_][a-z0-9_]*\.)*test_[a-z0-9_]+\.[A-Z][A-Za-z0-9_]*\.test_[A-Za-z0-9_]+')
SHA = re.compile(r'[0-9a-f]{40}')
# An evidence reference names one original engine or GitHub observation, never free text.
EVIDENCE_REF = re.compile(r'(?:session|claim|receipt|intent|run|gate|usage):[A-Za-z0-9][A-Za-z0-9._:/#-]*')
RELEASE_URL = re.compile(r'https://github\.com/dk-code-factory/agent-workflow/releases/tag/v?([0-9][^/\s]*)')


# Current deterministic-fixture gaps, derived from the actual installed graph.
# Fixture capabilities #149-#152, #187, #188 and #190 are present in this exact source.
# Their release and integration evidence stay pending; they are not absent features.
DEVELOPMENT_ENGINE_COMMIT = '4a743e8143761ed683509c52527d52a9b6c97221'
ENGINE_REQUIREMENTS = {
    187: 'its workflow requires synthetic fixture secret bindings',
    188: 'its native definition requests controller-evidenced read-only policy',
}
ENGINE_BLOCKERS = {}
# These consumer gaps apply to every installed entry. The upstream APIs exist;
# this is not a list of missing engine features.
HOST_BLOCKERS = {
    191: 'the suite has not integrated exact native-plan admission and bound execution for its graphs',
    193: 'the suite runtime bundle is not wired through the dispatcher bridge with admission, results and gates',
}
# Fixture-only provenance may not be cited as a missing capability. The separately
# listed host issue numbers identify consumer integration of already delivered APIs.
DELIVERED_ENGINE_ISSUES = (149, 150, 151, 152, 187, 188, 190)
LOCAL_WORKFLOW = re.compile(r'workflows/[A-Za-z0-9_./-]+\.ya?ml')
CITED = re.compile(r'Agent Workflow #([0-9]+)')
# A release gap is stated as what must ship, not only as "never ran on a released engine".
RELEASE_GAP = re.compile(r'after a released engine ships|no release contains')
MAPPING_KEY = re.compile(r"(?P<key>[A-Za-z0-9_.-]+|'[^']+'|\"[^\"]+\"):\s*(?P<value>.*)")


class MatrixError(ValueError):
    """The matrix, a test reference or an evidence record cannot be accepted."""


def require(condition, message):
    if not condition:
        raise MatrixError(message)


def _keys(value, allowed, where, optional=()):
    require(isinstance(value, dict), f'{where}: must be an object')
    extra = set(value) - set(allowed)
    missing = set(allowed) - set(optional) - set(value)
    require(not extra, f'{where}: unexpected field(s) {sorted(extra)}; aliases and aggregates are not evidence')
    require(not missing, f'{where}: missing field(s) {sorted(missing)}')


def _refs(value, where, nonempty=True):
    require(isinstance(value, list), f'{where}: must be a list of test IDs')
    require(bool(value) or not nonempty, f'{where}: needs at least one scenario')
    for ref in value:
        require(isinstance(ref, str) and TEST_ID.fullmatch(ref),
                f'{where}: {ref!r} is not a single test method (module.Class.test_name); '
                'modules, classes, suites and counts are aggregates')
    require(len(set(value)) == len(value), f'{where}: duplicate test reference')
    return value


def index_tests(tests_root):
    """Map each test method ID (as unittest discovery names it) to its source and docstrings."""
    tests_root = Path(tests_root)
    found = {}
    for path in sorted(tests_root.rglob('test_*.py')):
        relative = path.relative_to(tests_root).with_suffix('')
        parts = relative.parts[1:] if relative.parts[0] in ('unit', 'integration') else relative.parts
        module = '.'.join(parts)
        source = path.read_text()
        tree = ast.parse(source)
        # AST columns count UTF-8 bytes. Build line offsets once per file;
        # get_source_segment would split the entire source for every method.
        encoded = source.encode()
        offsets = [0]
        for line in encoded.splitlines(keepends=True):
            offsets.append(offsets[-1] + len(line))
        module_doc = ast.get_docstring(tree) or ''
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            class_doc = ast.get_docstring(node) or ''
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name.startswith('test'):
                    found[f'{module}.{node.name}.{item.name}'] = {
                        'path': str(Path('tests') / path.relative_to(tests_root)), 'class': node.name,
                        'name': item.name, 'source': encoded[
                            offsets[item.lineno - 1] + item.col_offset:
                            offsets[item.end_lineno - 1] + item.end_col_offset].decode(),
                        'class_doc': class_doc, 'module_doc': module_doc}
    return found


def _marked(test, number):
    """The test names the defect it reproduces in its own name, body, class or module docstring."""
    pattern = re.compile(rf'dk-workflows#{number}(?![0-9])|dk_workflows_{number}(?![0-9])')
    return (re.match(rf'test_{number}_', test['name']) is not None
            or any(pattern.search(text) for text in (test['source'], test['class_doc'], test['module_doc'])))


def load(repository):
    return persistence.loads((Path(repository) / MATRIX).read_text())


def validate(matrix, inventory, *, descriptor_skills, tests=None, records=None, closure_digest=None,
             engine_version=None):
    """Check the matrix shape against the inventory; with `tests`, resolve every reference.

    `descriptor_skills` are the names the plugin descriptor lists (installed
    workflows). `records` maps a record path to its parsed document and is used
    to decide which live procedures and combinations are actually evidenced.
    Returns the accepted evidence summary.
    """
    _keys(matrix, {'schema_version', 'kind', 'suite', 'rows', 'defects', 'configuration_admission',
                   'live_acceptance', 'verified_combinations'}, 'matrix')
    require((matrix['schema_version'], matrix['kind'], matrix['suite']) == (1, 'acceptance_matrix', SUITE),
            'matrix: not a version 1 cf-workflows acceptance matrix')
    rows = {row['name']: row for row in inventory['skills']}
    require(len(rows) == len(inventory['skills']) == 29, 'inventory must contain exactly 29 distinct rows')
    require(isinstance(matrix['rows'], list), 'matrix.rows: must be a list')
    seen = []
    for index, row in enumerate(matrix['rows']):
        where = f'rows[{index}]'
        _keys(row, ROW_KEYS, where)
        name = row['skill']
        require(name in rows, f'{where}: {name!r} is not an inventory row (aliases are not rows)')
        require(name not in seen, f'{where}: {name} appears twice')
        seen.append(name)
    missing = [name for name in rows if name not in seen]
    require(not missing, f'matrix: missing inventory row(s) {missing}')

    accepted = accepted_evidence(matrix, records or {}, inventory=inventory, closure_digest=closure_digest,
                                 engine_version=engine_version)
    direct_owner = {}
    for row in matrix['rows']:
        name, where = row['skill'], f'row {row["skill"]}'
        inventory_row = rows[name]
        require(isinstance(row['delivery_issues'], list) and row['delivery_issues']
                and all(isinstance(n, int) for n in row['delivery_issues'])
                and inventory_row['delivery_issue'] in row['delivery_issues'],
                f'{where}: delivery issues must include the inventory delivery issue')
        require(isinstance(row['behavior'], list) and row['behavior']
                and all(isinstance(p, str) and p for p in row['behavior']), f'{where}: behavior paths required')
        require(isinstance(row['documentation'], str) and row['documentation'].startswith('docs/'),
                f'{where}: documentation must be a docs/ path')
        require(row['composition'] in COMPOSITIONS, f'{where}: composition must be one of {COMPOSITIONS}')
        for kind in ('direct', 'composed', 'recovery'):
            _refs(row[kind], f'{where}.{kind}')
        for ref in row['direct']:
            direct_owner.setdefault(ref, []).append(name)
        require(bool(inventory_row['intentional_differences']), f'{where}: inventory has no intentional differences')
        status = row['status']
        _keys(status, STATUS_KEYS, f'{where}.status')
        require(status['parity'] == inventory_row['parity_status'], f'{where}: parity differs from the inventory')
        require(status['deterministic'] == 'fixture_verified', f'{where}: deterministic status must be fixture_verified')
        require(status['installed_workflow'] is (name in descriptor_skills),
                f'{where}: installed_workflow must match the plugin descriptor')
        native = name in accepted['native_rows']
        require(status['native_execution'] == ('verified' if native else 'pending'),
                f'{where}: native_execution must be {"verified" if native else "pending"}; '
                'only an accepted live-provider record on a verified combination can verify it')
        live = all(name in accepted['procedures'][p] for p in PROCEDURES)
        require(status['live_acceptance'] == ('recorded' if live else 'pending'),
                f'{where}: live_acceptance must be {"recorded" if live else "pending"}')
        if status['parity'] == 'implemented':
            require(native and status['installed_workflow'], f'{where}: implemented parity needs native evidence')
        else:
            require(isinstance(row['remaining'], str) and row['remaining'].strip(),
                    f'{where}: unfinished rows must state what remains')
    for row in matrix['rows']:
        own = [ref for ref in row['direct'] if direct_owner[ref] == [row['skill']]]
        require(own, f'row {row["skill"]}: every direct scenario is shared with another row; '
                'a row needs at least one direct scenario of its own')

    _check_defects(matrix['defects'])
    _check_admission(matrix['configuration_admission'])
    if tests is not None:
        check_references(matrix, tests)
    return accepted


def _check_defects(defects):
    require(isinstance(defects, list), 'matrix.defects: must be a list')
    numbers = []
    for index, defect in enumerate(defects):
        where = f'defects[{index}]'
        _keys(defect, DEFECT_KEYS, where)
        match = re.fullmatch(r'dk-code-factory/dk-workflows#([0-9]+)', str(defect['upstream']))
        require(match is not None, f'{where}: upstream must be dk-code-factory/dk-workflows#N')
        number = int(match.group(1))
        numbers.append(number)
        require(isinstance(defect['required_behavior'], str) and defect['required_behavior'].strip(),
                f'{where}: required behavior missing')
        require(isinstance(defect['delivery'], list) and defect['delivery'], f'{where}: delivery issues missing')
        require(isinstance(defect['provenance'], list) and defect['provenance'], f'{where}: provenance missing')
        for item in defect['provenance']:
            _keys(item, {'pr', 'merge_commit'}, f'{where}.provenance')
            require(isinstance(item['pr'], int) and SHA.fullmatch(str(item['merge_commit'])),
                    f'{where}: provenance needs a PR number and a full merge commit')
        _refs(defect['tests'], f'{where}.tests')
        require(isinstance(defect['live_acceptance'], list) and defect['live_acceptance']
                and set(defect['live_acceptance']) <= set(PROCEDURES),
                f'{where}: live_acceptance must name the live procedures that remain separately required')
    require(sorted(numbers) == sorted(DEFECTS) and len(numbers) == len(set(numbers)),
            f'matrix.defects: must map exactly the nine inherited defects {sorted(DEFECTS)}')


def _check_admission(cases):
    require(isinstance(cases, list), 'matrix.configuration_admission: must be a list')
    names = []
    for index, case in enumerate(cases):
        _keys(case, {'case', 'tests'}, f'configuration_admission[{index}]')
        names.append(case['case'])
        _refs(case['tests'], f'configuration_admission[{case["case"]}]')
    require(sorted(names) == sorted(ADMISSION_CASES) and len(names) == len(set(names)),
            f'matrix.configuration_admission: must list exactly {sorted(ADMISSION_CASES)}')


def references(matrix):
    """Every referenced test ID with the (owner, role) pairs that cite it."""
    cited = {}
    for row in matrix['rows']:
        for kind in ('direct', 'composed', 'recovery'):
            for ref in row[kind]:
                cited.setdefault(ref, []).append((row['skill'], kind))
    for defect in matrix['defects']:
        for ref in defect['tests']:
            cited.setdefault(ref, []).append((defect['upstream'], 'defect'))
    for case in matrix['configuration_admission']:
        for ref in case['tests']:
            cited.setdefault(ref, []).append(('admission:' + case['case'], 'case'))
    return cited


def check_references(matrix, tests):
    """Every reference names an existing test method; defect tests name their defect."""
    dangling = sorted(ref for ref in references(matrix) if ref not in tests)
    require(not dangling, f'dangling test reference(s): {dangling}')
    for defect in matrix['defects']:
        number = int(defect['upstream'].rsplit('#', 1)[1])
        for ref in defect['tests']:
            require(_marked(tests[ref], number),
                    f'{defect["upstream"]}: {ref} does not name dk-workflows#{number} in its name, body or docstrings')


def check_paths(matrix, repository):
    """Each row's implementing paths and documentation exist in this repository."""
    root = Path(repository).resolve()
    for row in matrix['rows']:
        for path in [*row['behavior'], row['documentation']]:
            require(not Path(path).is_absolute() and '..' not in Path(path).parts,
                    f'row {row["skill"]}: {path} is not a path inside this repository')
            require((root / path).exists() and (root / path).resolve().is_relative_to(root),
                    f'row {row["skill"]}: {path} does not exist')


def workflow_graph(root, workflow):
    """The installed workflow files `workflow` reaches through local `uses:` calls, itself included."""
    root, seen, pending = Path(root), set(), [workflow]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        pending.extend(_workflow_calls((root / current).read_text().splitlines()))
    return seen


def _source_value(text):
    """Remove a trailing YAML comment without truncating a quoted scalar."""
    text = text.strip()
    if text.startswith('#'):
        return ''
    if text.startswith('"'):
        try:
            _, end = json.JSONDecoder().raw_decode(text)
            return text[:end] if not text[end:].strip() or text[end:].lstrip().startswith('#') else text
        except ValueError:
            return text  # Structural checking owns malformed YAML rejection.
    if text.startswith("'"):
        match = re.match(r"'(?:[^']|'')*'", text)
        if match and (not text[match.end():].strip() or text[match.end():].lstrip().startswith('#')):
            return match[0]
    return re.split(r'\s+#', text, maxsplit=1)[0].strip()


def _literal_scalar(value):
    """Decode the quoted literal paths and policy names in checked source."""
    if value.startswith('"'):
        return persistence.loads(value)
    if value.startswith("'") and value.endswith("'"):
        return value[1:-1].replace("''", "'")
    return value


def _mapping_items(lines, start=None):
    """Direct mapping entries in the checked block-form YAML used by this package.

    This is a source consistency scanner, not a general YAML parser. Package
    and engine structural checking own syntax admission. Comments do not end a
    block, and nested mappings cannot stand in for its direct fields.
    """
    indent = -1 if start is None else len(lines[start]) - len(lines[start].lstrip(' '))
    child_indent = None
    for number in range(0 if start is None else start + 1, len(lines)):
        line = lines[number]
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        depth = len(line) - len(line.lstrip(' '))
        if depth <= indent:
            break
        if child_indent is None:
            child_indent = depth
        if depth != child_indent:
            continue
        match = MAPPING_KEY.fullmatch(line.strip())
        if match:
            key = match['key'].strip("'\"")
            value = _source_value(match['value'])
            yield key, value, number


def _required_true(value):
    """yaml.v3 v3.0.1's resolved booleans and typed-bool legacy true strings.

    Quoted true/True/TRUE stay strings and are not accepted by its bool decoder.
    The legacy y/yes/on spellings are accepted as strings, including quotes.
    """
    return value in ('true', 'True', 'TRUE') or _literal_scalar(value) in {
        'y', 'Y', 'yes', 'Yes', 'YES', 'on', 'On', 'ON'}


def _required_secrets(lines):
    """Whether on.workflow_call declares a required secret, rather than forwarding one."""
    for key, value, on in _mapping_items(lines):
        if key != 'on' or value:
            continue
        for key, value, call in _mapping_items(lines, on):
            if key != 'workflow_call' or value:
                continue
            for key, value, secrets in _mapping_items(lines, call):
                if key != 'secrets' or value:
                    continue
                for _, value, declaration in _mapping_items(lines, secrets):
                    if not value and any(key == 'required' and _required_true(value)
                                         for key, value, _ in _mapping_items(lines, declaration)):
                        return True
    return False


def _step_sequence(lines, start):
    """Each complete mapping in a block-form executable step sequence.

    YAML permits an indentless sequence below `steps` (and control-step keys).
    Normalize its leading dash into mapping indentation so `_mapping_items`
    sees all of a step's fields, independently of their order.
    """
    parent_depth = len(lines[start]) - len(lines[start].lstrip(' '))
    sequence_depth, first = None, None
    for number in range(start + 1, len(lines)):
        line = lines[number]
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        depth = len(line) - len(line.lstrip(' '))
        item = line.strip() == '-' or line.lstrip().startswith('- ')
        if sequence_depth is None:
            if depth < parent_depth or not item:
                return
            sequence_depth = depth
        if depth < sequence_depth or (depth == sequence_depth and not item):
            if first is not None:
                yield _step_mapping(lines[first:number])
            return
        if depth == sequence_depth and item:
            if first is not None:
                yield _step_mapping(lines[first:number])
            first = number
    if first is not None:
        yield _step_mapping(lines[first:])


def _step_mapping(lines):
    lines = list(lines)
    first = lines[0]
    depth = len(first) - len(first.lstrip(' '))
    lines[0] = ' ' * (depth + 2) + first.lstrip()[1:].lstrip()
    return lines


# The nested Step lists at the pinned engine's pkg/workflows/types.go and
# lifecycle.go. Payload maps, defaults, schemas and prompts are never steps.
STEP_CHILDREN = {'onResult', 'onComplete', 'onIncomplete', 'onError', 'onFailure',
                 'finally', 'parallel', 'sequence'}


def _job_fields(lines):
    for key, value, jobs in _mapping_items(lines):
        if key == 'jobs' and not value:
            for _, value, job in _mapping_items(lines, jobs):
                if not value:
                    yield list(_mapping_items(lines, job))


def _literal_binding(value, where):
    value = _literal_scalar(value)
    require('${{' not in value, f'{where}: unresolved parameter or dynamic binding; '
            'qualification needs a literal source projection')
    return value


def _definition_steps(lines):
    definitions = {}
    for key, value, root in _mapping_items(lines):
        if key != 'step-definitions':
            continue
        require(not value, 'step-definitions: qualification needs a block-form mapping')
        for name, value, definition in _mapping_items(lines, root):
            require(not value, f'step definition {name}: qualification needs a block-form mapping')
            for key, value, body in _mapping_items(lines, definition):
                if key == 'step':
                    require(not value, f'step definition {name}: qualification needs a block-form step')
                    definitions[name] = _mapping_projection(lines, list(_mapping_items(lines, body)))
    return definitions


def _mapping_projection(lines, fields):
    """Direct field blocks, dedented for a bounded source-only definition projection."""
    result = {}
    for index, (key, _, start) in enumerate(fields):
        end = fields[index + 1][2] if index + 1 < len(fields) else len(lines)
        # Stop the last field at its containing mapping boundary.
        depth = len(lines[start]) - len(lines[start].lstrip(' '))
        for number in range(start + 1, end):
            if lines[number].strip() and not lines[number].lstrip().startswith('#'):
                if len(lines[number]) - len(lines[number].lstrip(' ')) < depth:
                    end = number
                    break
        result[key] = [line[depth:] if line.startswith(' ' * depth) else line
                       for line in lines[start:end]]
    return result


def _executable_steps(lines):
    """Actual steps with referenced literal definitions and lifecycle overrides projected.

    This is bounded source traversal, not scheduling or parameter evaluation.
    Only classification-relevant literals are consumed by callers; unresolved
    bindings there reject explicitly. Unused definition bodies are never walked.
    """
    definitions, count = _definition_steps(lines), 0

    def walk_step(step, stack):
        nonlocal count
        count += 1
        require(count <= 4096, 'qualification step projection exceeds 4096 steps')
        fields = list(_mapping_items(step))
        uses = [value for key, value, _ in fields if key == 'use-definition']
        if uses:
            name = _literal_binding(uses[0], 'use-definition')
            require(name not in stack, f'recursive step definition {name}')
            require(len(stack) < 16, 'qualification step definition nesting exceeds 16')
            require(name in definitions, f'unknown step definition {name}')
            body = dict(definitions[name])
            require('use-definition' not in body, f'step definition {name}: root aliases are unsupported')
            # expandUse overlays every authored use field except these three.
            body.update({key: block for key, block in _mapping_projection(step, fields).items()
                         if key not in ('id', 'with', 'use-definition')})
            yield from walk_step([line for block in body.values() for line in block], (*stack, name))
            return
        yield step, fields
        for key, value, number in fields:
            if key in STEP_CHILDREN:
                if value:
                    _literal_binding(value, f'{key} step list')
                    require(value in ('[]', 'null', '~'), f'{key}: qualification needs block-form steps')
                else:
                    for child in _step_sequence(step, number):
                        yield from walk_step(child, stack)

    for fields in _job_fields(lines):
        for key, value, steps in fields:
            if key == 'steps' and not value:
                for step in _step_sequence(lines, steps):
                    yield from walk_step(step, ())


def _workflow_calls(lines):
    """Local edges only from actual jobs and executable (including projected) steps."""
    mappings = [*_job_fields(lines), *(fields for _, fields in _executable_steps(lines))]
    for fields in mappings:
        for key, value, _ in fields:
            if key == 'uses':
                target = _literal_binding(value, 'uses')
                if LOCAL_WORKFLOW.fullmatch(target):
                    yield target


def _agent_definitions(lines):
    """Literal agent paths from complete executable agent/run step mappings."""
    for step, fields in _executable_steps(lines):
        if not any(key == 'uses' and _literal_binding(value, 'uses') == 'agent/run'
                   for key, value, _ in fields):
            continue
        for key, value, number in fields:
            if key != 'with':
                continue
            require(not value, 'agent/run with: qualification needs a literal block-form mapping')
            for key, value, agent in _mapping_items(step, number):
                if key != 'agent':
                    continue
                if value:
                    literal = _literal_scalar(value)
                    if '${{' in literal and not re.search(r'\$\{\{\s*parameters[.\[]', literal):
                        continue  # Runtime conversation references are not definition paths.
                    yield _literal_binding(value, 'agent/run agent')
                elif not value:
                    for key, value, definitions in _mapping_items(step, agent):
                        if key == 'definitions':
                            require(not value, 'agent catalog: qualification needs literal block-form definitions')
                            for _, path, _ in _mapping_items(step, definitions):
                                yield _literal_binding(path, 'agent catalog definition')


def engine_requirements(root, workflow):
    """Fixture capability issue numbers required by the installed graph of `workflow`.

    A required secret derives #187. A literal/catalog agent definition with the
    root `tool-policy: read-only` field derives #188. The latter follows actual
    definition bytes, never a workflow or role name. Optional supplied-skill
    specialization and runtime/live evidence are separate remaining criteria.
    A requirement stays present after its capability ships; it is not a blocker.
    """
    root, found = Path(root), set()
    for path in workflow_graph(root, workflow):
        lines = (root / path).read_text().splitlines()
        if _required_secrets(lines):
            found.add(187)
        for reference in _agent_definitions(lines):
            definition = root / PurePosixPath(path).parent / reference
            require(definition.resolve().is_relative_to(root.resolve()),
                    f'{path}: agent definition is outside the plugin root')
            if any(key == 'tool-policy' and _literal_scalar(value) == 'read-only'
                   for key, value, _ in _mapping_items(definition.read_text().splitlines())):
                found.add(188)
    return found


def engine_blockers(root, workflow):
    """Required fixture capabilities still absent from DEVELOPMENT_ENGINE_COMMIT.

    The pinned source and real package fixture check exercise #187's secret
    bindings and #188's synthetic read-only receipts through reusable calls and
    SQLite recovery. Those declarations remain graph requirements without
    implying a missing fixture API or native/live qualification.
    """
    return engine_requirements(root, workflow) & set(ENGINE_BLOCKERS)


def check_engine_blockers(matrix, root, workflows):
    """Unfinished installed rows name release, host entry and graph-derived fixture gaps.

    Delivered upstream features belong in source provenance, not a row's list
    of missing engine capabilities. Current fixture issues cannot be blamed on
    a row whose graph does not require them. This scanner proves no execution.
    """
    for row in matrix['rows']:
        workflow = workflows.get(row['skill'])
        if workflow is None or row['status']['parity'] == 'implemented':  # Implemented rows have no gap.
            continue
        where, text = f'row {row["skill"]}', row['remaining']
        require(RELEASE_GAP.search(text) is not None,
                f'{where}: remaining must name the missing engine release')
        needed = engine_blockers(root, workflow)
        cited = {int(number) for number in CITED.findall(text)}
        delivered = sorted(cited & set(DELIVERED_ENGINE_ISSUES))
        require(not delivered, f'{where}: remaining cites delivered engine capabilities '
                + ', '.join(f'Agent Workflow #{n}' for n in delivered)
                + '; record their source provenance separately from current gaps')
        missing = sorted(needed - cited)
        require(not missing, f'{where}: remaining must cite '
                + '; '.join(f'Agent Workflow #{n} ({ENGINE_BLOCKERS[n]})' for n in missing))
        missing_host = sorted(set(HOST_BLOCKERS) - cited)
        require(not missing_host, f'{where}: remaining must cite host admission/entry gaps '
                + '; '.join(f'Agent Workflow #{n} ({HOST_BLOCKERS[n]})' for n in missing_host))
        stray = sorted((cited & set(ENGINE_BLOCKERS)) - needed)
        require(not stray, f'{where}: remaining cites Agent Workflow '
                + ', '.join(f'#{n}' for n in stray) + ', which its installed workflow graph does not need')


def _defines(text, cls, name):
    """Whether the top-level class `cls` in `text` has a method `name` in its own body."""
    match = re.search(rf'^class {re.escape(cls)}\b.*$', text, re.M)
    if match is None:
        return False
    body = text[match.end():]
    end = re.search(r'^\S', body, re.M)  # The next nonblank line in column zero ends the class.
    body = body[:end.start()] if end else body
    return re.search(rf'^\s+def {re.escape(name)}\(', body, re.M) is not None


def check_provenance(matrix, tests, git):
    """Each defect test exists in a listed merge commit that is an ancestor of HEAD.

    `git(*args)` returns stdout bytes and raises on failure; `git('merge-base',
    '--is-ancestor', a, b)` must raise when `a` is not an ancestor of `b`.
    """
    for defect in matrix['defects']:
        commits = [item['merge_commit'] for item in defect['provenance']]
        for commit in commits:
            try:
                git('cat-file', '-e', commit + '^{commit}')
                git('merge-base', '--is-ancestor', commit, 'HEAD')
            except Exception:  # noqa: BLE001 - any git failure means unproven provenance
                raise MatrixError(f'{defect["upstream"]}: merge commit {commit} is not in this history') from None
        for ref in defect['tests']:
            test = tests[ref]
            found = False
            for commit in commits:
                paths = [test['path']]
                # Directory moves do not rewrite the historical merge that
                # introduced a regression. Check its original path as well.
                if test['path'].startswith('tests/unit/'):
                    paths.append(test['path'].replace('tests/unit/', 'tests/', 1))
                for path in paths:
                    try:
                        text = git('show', f'{commit}:{path}').decode()
                    except Exception:  # noqa: BLE001
                        continue
                    if _defines(text, test['class'], test['name']):
                        found = True
                        break
                if found:
                    break
            require(found, f'{defect["upstream"]}: {ref} is not present in any listed merge commit')


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def validate_record(record, procedure, *, inventory, closure_digest, engine_version):
    """A live acceptance record that is complete, authorized and bound to this exact release input."""
    where = f'{procedure} record'
    _keys(record, {'schema_version', 'kind', 'suite', 'procedure', 'authorization', 'plugin', 'engine', 'host',
                   'provider', 'target', 'recorded_at', 'skill', 'scenarios', 'cost'}, where)
    require((record['schema_version'], record['kind'], record['suite']) == (1, 'acceptance_evidence', SUITE),
            f'{where}: not a version 1 cf-workflows acceptance evidence record')
    require(record['procedure'] == procedure, f'{where}: procedure mismatch')
    authorization = record['authorization']
    _keys(authorization, {'granted_by', 'granted_at', 'reference', 'scope'}, f'{where}.authorization')
    require(all(isinstance(v, str) and v.strip() for v in authorization.values()),
            f'{where}: explicit authorization (who, when, where, scope) is required')
    _keys(record['plugin'], {'version', 'closure_digest'}, f'{where}.plugin')
    require(_text(record['plugin']['version']), f'{where}: plugin version required')
    require(closure_digest is not None and record['plugin']['closure_digest'] == closure_digest,
            f'{where}: recorded for a different plugin closure')
    _keys(record['engine'], {'version', 'release'}, f'{where}.engine')
    release = RELEASE_URL.fullmatch(str(record['engine']['release']))
    require(record['engine']['version'] == engine_version and release is not None
            and release.group(1) == engine_version,
            f'{where}: must name the exact pinned engine version and its published release')
    _keys(record['host'], {'name', 'version'}, f'{where}.host')
    require(record['host']['name'] in HOSTS and _text(record['host']['version']), f'{where}: unknown host')
    _keys(record['provider'], {'name', 'model', 'service_tier'}, f'{where}.provider')
    require(all(isinstance(v, str) and v.strip() for v in record['provider'].values()), f'{where}: provider identity')
    _keys(record['target'], {'repository', 'disposable'}, f'{where}.target')
    require(record['target']['disposable'] is True, f'{where}: live acceptance runs only on a disposable target')
    require(_text(record['target']['repository']), f'{where}: target repository required')
    require(_text(record['recorded_at']), f'{where}: recorded_at required')
    names = {row['name'] for row in inventory['skills']}
    # One record covers one row: a shared run cannot verify every row it touched at once.
    require(isinstance(record['skill'], str) and record['skill'] in names,
            f'{where}: skill must be exactly one inventory row')
    scenarios = record['scenarios']
    require(isinstance(scenarios, list), f'{where}: scenarios must be a list')
    require(all(isinstance(item, dict) and isinstance(item.get('id'), str) for item in scenarios),
            f'{where}: each scenario needs a string id')
    ids = [item['id'] for item in scenarios]
    require(sorted(ids) == sorted(PROCEDURES[procedure]) and len(ids) == len(scenarios),
            f'{where}: must record exactly the scenarios {list(PROCEDURES[procedure])}')
    for item in scenarios:
        _keys(item, {'id', 'result', 'evidence_refs'}, f'{where}.scenarios[{item["id"]}]')
        refs = item['evidence_refs']
        require(item['result'] == 'passed' and isinstance(refs, list) and refs,
                f'{where}: scenario {item["id"]} needs a passing result with evidence references')
        require(all(isinstance(ref, str) and EVIDENCE_REF.fullmatch(ref) for ref in refs)
                and len(set(refs)) == len(refs),
                f'{where}: scenario {item["id"]} evidence references must be distinct session, claim, '
                'receipt, intent, run, gate or usage IDs')
    _keys(record['cost'], {'complete', 'usd'}, f'{where}.cost')
    if procedure == 'live_provider':
        usd = record['cost']['usd']
        require(record['cost']['complete'] is True and isinstance(usd, (int, float)) and not isinstance(usd, bool)
                and math.isfinite(usd) and usd >= 0,
                f'{where}: a live-provider record needs complete measured dollar cost')
    return record


def accepted_evidence(matrix, records, *, inventory, closure_digest=None, engine_version=None):
    """Which procedures, combinations and rows the recorded live evidence actually covers.

    A record path that is listed but absent or invalid rejects the matrix; it is
    never silently ignored.
    """
    live = matrix['live_acceptance']
    _keys(live, set(PROCEDURES), 'matrix.live_acceptance')
    procedures = {name: set() for name in PROCEDURES}
    valid = {}
    cited = {}
    for name in PROCEDURES:
        entry = live[name]
        _keys(entry, {'status', 'records'}, f'live_acceptance.{name}')
        require(isinstance(entry['records'], list), f'live_acceptance.{name}.records: must be a list')
        require(entry['status'] == ('recorded' if entry['records'] else 'pending_authorization'),
                f'live_acceptance.{name}: status must be pending_authorization until a record is listed')
        for path in entry['records']:
            require(isinstance(path, str) and path in records, f'live_acceptance.{name}: record {path} is missing')
            record = validate_record(records[path], name, inventory=inventory,
                                     closure_digest=closure_digest, engine_version=engine_version)
            valid[path] = record
            procedures[name].add(record['skill'])
            for item in record['scenarios']:
                for ref in item['evidence_refs']:
                    owner = cited.setdefault(ref, record['skill'])
                    require(owner == record['skill'],
                            f'live_acceptance.{name}: evidence {ref} is cited for both {owner} and '
                            f'{record["skill"]}; each row needs its own observations')
    combinations = matrix['verified_combinations']
    require(isinstance(combinations, list), 'matrix.verified_combinations: must be a list')
    native_rows = set()
    for index, combination in enumerate(combinations):
        where = f'verified_combinations[{index}]'
        _keys(combination, {'host', 'provider', 'engine_version', 'record'}, where)
        record = valid.get(combination['record']) if isinstance(combination['record'], str) else None
        require(record is not None and record['procedure'] == 'live_provider',
                f'{where}: needs an accepted live_provider record')
        require((combination['host'], combination['provider'], combination['engine_version'])
                == (record['host']['name'], record['provider']['name'], record['engine']['version']),
                f'{where}: differs from its record')
        native_rows.add(record['skill'])
    return {'procedures': procedures, 'combinations': len(combinations), 'native_rows': native_rows}


def read_records(matrix, repository):
    """Parse every listed record file; a missing or outside file is left out so validation names it."""
    records, root = {}, Path(repository).resolve()
    live = matrix.get('live_acceptance') if isinstance(matrix, dict) else None
    for entry in live.values() if isinstance(live, dict) else []:
        listed = entry.get('records') if isinstance(entry, dict) else None
        for path in listed if isinstance(listed, list) else []:
            if (isinstance(path, str) and not Path(path).is_absolute() and '..' not in Path(path).parts
                    and (root / path).is_file() and (root / path).resolve().is_relative_to(root)):
                records[path] = persistence.loads((root / path).read_text())
    return records


def release_blockers(repository, *, inventory, descriptor_skills, closure_digest, engine_version):
    """Blockers derived from the matrix: pending live procedures, no verified combination, unverified rows."""
    try:
        matrix = load(repository)
        records = read_records(matrix, repository)
        accepted = validate(matrix, inventory, descriptor_skills=descriptor_skills, records=records,
                            closure_digest=closure_digest, engine_version=engine_version)
    except (OSError, ValueError, KeyError, TypeError) as error:
        return [{'prerequisite': 'acceptance matrix', 'missing': f'no valid acceptance matrix: {error}'}]
    blockers = [{'prerequisite': 'live acceptance: ' + name,
                 'missing': 'separately authorized evidence is pending'}
                for name in PROCEDURES if not accepted['procedures'][name]]
    if not accepted['combinations']:
        blockers.append({'prerequisite': 'compatibility',
                         'missing': 'no verified host/provider/engine combination'})
    unverified = [row['skill'] for row in matrix['rows'] if row['skill'] not in accepted['native_rows']]
    if unverified:
        blockers.append({'prerequisite': 'acceptance matrix',
                         'missing': f'{len(unverified)} of {len(matrix["rows"])} rows lack native-execution '
                                    'evidence on a verified combination'})
    return blockers
