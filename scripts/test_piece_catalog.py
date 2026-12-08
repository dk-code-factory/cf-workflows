#!/usr/bin/env python3
"""Plan explicit test pieces without importing or running test modules."""
import argparse
import ast
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / 'tests/pieces.json'
TIERS = ('unit', 'integration', 'component', 'e2e')
FIELDS = {'id', 'tier', 'selectors', 'timeout_seconds', 'requires_engine'}
BROAD_FIXTURE_OPT_INS = {'CF_ASSESS_ENGINE', 'CF_CONFIG_ENGINE', 'CF_REVIEW_SKILL_ENGINE', 'CF_SKILL_ENGINE'}
CLASS_HOOKS = ('setUp', 'setUpClass', 'asyncSetUp', 'tearDown', 'tearDownClass', 'asyncTearDown')
MODULE_HOOKS = ('setUpModule', 'tearDownModule')
SOURCE_ONLY = {'test_dk_pr_fix.PersistentState.test_pinned_engine_source_supports_declared_persistent_state',
               'test_validator_binding.EngineVocabulary'}
BUILTIN_BASES = {'object', 'BaseException'}
NON_CASE_HELPERS = {
    'prfix.publication.Publication': ('cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/publication.py', 'Publication'),
    'prfix.capture.GitHub': ('cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix/capture.py', 'GitHub'),
}
UNKNOWN_BINDING = object()


class CatalogError(ValueError):
    """A catalog cannot safely describe the current test sources."""


def require(condition, message):
    if not condition:
        raise CatalogError(message)


def _canonical(name):
    return name.removeprefix('tests.')


def _dotted_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _dotted_name(node.value)
        if parent is not None:
            return parent + '.' + node.attr
    return None


def _engine_names(nodes):
    names = set()
    for node in nodes:
        for item in ast.walk(node):
            if isinstance(item, ast.Call) and _dotted_name(item.func) in ('os.environ.get', 'os.getenv'):
                arg = item.args[0] if item.args else next((keyword.value for keyword in item.keywords if keyword.arg == 'key'), None)
            elif isinstance(item, ast.Subscript) and _dotted_name(item.value) == 'os.environ':
                arg = item.slice
            else:
                continue
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.startswith('CF_'):
                names.add(arg.value)
    return names


def _verify_non_case_helper(name):
    """Permit only the two audited plain helper classes, checking source drift."""
    source, class_name = NON_CASE_HELPERS[name]
    try:
        tree = ast.parse((ROOT / source).read_text())
    except (OSError, SyntaxError) as error:
        raise CatalogError(f'cannot verify non-TestCase helper: {name}') from error
    declarations = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name]
    require(len(declarations) == 1, f'changed non-TestCase helper declaration: {name}')
    node = declarations[0]
    require(not node.bases and not node.keywords and not node.decorator_list,
            f'non-TestCase helper gained ancestry or decorators: {name}')
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            require(not (item.name.startswith('test') or item.name == 'runTest' or item.name in CLASS_HOOKS),
                    f'non-TestCase helper gained test/lifecycle declaration: {name}.{item.name}')
        else:
            require(isinstance(item, ast.Pass) or (isinstance(item, ast.Expr)
                    and isinstance(item.value, ast.Constant) and isinstance(item.value.value, str)),
                    f'non-TestCase helper gained unsupported declaration: {name}')


def index_tests(tests_root):
    """Resolve local TestCase inheritance using ASTs, including inherited IDs.

    Test modules are never imported: environment-sensitive decorators and module
    initialization cannot execute while selecting a piece.
    """
    # Nodes are immutable for one indexing call. Inherited hooks and tests can
    # appear in many concrete classes; inspect each node once, without retaining
    # parsed sources or environment results across calls.
    environment_by_node = {}

    def engine_names(nodes):
        result = set()
        for node in nodes:
            if node not in environment_by_node:
                environment_by_node[node] = _engine_names([node])
            result.update(environment_by_node[node])
        return result

    classes, module_environment = {}, {}
    for path in sorted(Path(tests_root).rglob('test*.py')):
        relative = path.relative_to(tests_root)
        require(all((parent / '__init__.py').is_file() for parent in path.parents
                    if parent != Path(tests_root) and Path(tests_root) in parent.parents),
                f'unsupported test layout (nested directory needs __init__.py): {path}')
        module = '.'.join(relative.with_suffix('').parts)
        tree = ast.parse(path.read_text(), filename=str(path))
        hooks = []

        def reject_nested_declarations(item):
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                require(item.name not in MODULE_HOOKS, f'unsupported conditional module fixture: {path}:{item.lineno}')
                return  # Function-local classes are fixtures, not module test declarations.
            if isinstance(item, ast.ClassDef):
                raise CatalogError(f'unsupported nested module class: {path}:{item.lineno}')
            if isinstance(item, (ast.Import, ast.ImportFrom)):
                bound = {alias.asname or (alias.name.split('.')[0] if isinstance(item, ast.Import) else alias.name)
                         for alias in item.names}
                require(not bound.intersection(MODULE_HOOKS) and '*' not in bound,
                        f'unsupported module fixture import: {path}:{item.lineno}')
            if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store):
                require(item.id not in MODULE_HOOKS, f'unsupported module fixture binding: {path}:{item.lineno}')
            for child in ast.iter_child_nodes(item):
                reject_nested_declarations(child)

        for item in tree.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if item.name in MODULE_HOOKS:
                    hooks.append(item)
            elif not isinstance(item, ast.ClassDef):
                if isinstance(item, (ast.Assign, ast.AnnAssign)):
                    targets = item.targets if isinstance(item, ast.Assign) else [item.target]
                    names = {part.id for target in targets for part in ast.walk(target) if isinstance(part, ast.Name)}
                    require(not names.intersection(MODULE_HOOKS), f'unsupported module fixture binding: {path}:{item.lineno}')
                reject_nested_declarations(item)
        module_environment[module] = engine_names(hooks)

        def module_bindings(item):
            if isinstance(item, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                yield item.name
                return  # Their bodies have a separate binding scope.
            if isinstance(item, (ast.Import, ast.ImportFrom)):
                for alias in item.names:
                    yield alias.asname or (alias.name.split('.')[0] if isinstance(item, ast.Import) else alias.name)
                return
            if isinstance(item, ast.AnnAssign) and item.value is None:
                return
            if isinstance(item, ast.Name) and isinstance(item.ctx, (ast.Store, ast.Del)):
                yield item.id
            if isinstance(item, ast.ExceptHandler) and item.name:
                yield item.name
            for child in ast.iter_child_nodes(item):
                yield from module_bindings(child)

        bindings = {}
        critical = {item.name for item in tree.body if isinstance(item, ast.ClassDef)}
        for item in tree.body:
            if isinstance(item, ast.ClassDef):
                critical.update(ast.unparse(base).split('.')[0] for base in item.bases)
            for name in module_bindings(item):
                bindings[name] = bindings.get(name, 0) + 1
        for name in critical:
            require(bindings.get(name, 0) <= 1, f'rebound class/base name: {module}.{name}')
        require(not BUILTIN_BASES.intersection(bindings), f'shadowed builtin base name in {module}')
        imports = {}
        for item in tree.body:
            if isinstance(item, ast.Import):
                for alias in item.names:
                    imports[alias.asname or alias.name] = _canonical(alias.name)
            elif isinstance(item, ast.ImportFrom) and item.module:
                for alias in item.names:
                    imports[alias.asname or alias.name] = _canonical(item.module + '.' + alias.name)
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            def qualify(text):
                first, _, suffix = text.partition('.')
                return 'builtins.' + text if text in BUILTIN_BASES else imports.get(first, module + '.' + first) + ('.' + suffix if suffix else '')

            bases = [qualify(ast.unparse(base)) for base in node.bases]
            attributes = {}

            for statement in node.body:
                if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    attributes[statement.name] = statement
                elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
                    if statement.value is None:  # An annotation alone does not bind an attribute.
                        continue
                    targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                    if any(isinstance(target, (ast.Tuple, ast.List)) for target in targets):
                        names = {part.id for target in targets for part in ast.walk(target) if isinstance(part, ast.Name)}
                        require(not any(name.startswith('test') or name == 'runTest' or name in CLASS_HOOKS for name in names),
                                f'unsupported class assignment target: {path}:{statement.lineno}')
                        attributes.update((name, UNKNOWN_BINDING) for name in names)
                        continue  # Helpers are not test IDs; using one as a hook still fails closed.
                    require(all(isinstance(target, ast.Name) for target in targets),
                            f'unsupported class assignment target: {path}:{statement.lineno}')
                    value = None if isinstance(statement.value, (ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set)) else UNKNOWN_BINDING
                    if isinstance(statement.value, ast.Attribute):
                        value = (qualify(ast.unparse(statement.value.value)), statement.value.attr)
                    for target in targets:
                        attributes[target.id] = value
                else:
                    require(isinstance(statement, ast.Pass) or
                            (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant)
                             and isinstance(statement.value.value, str)),
                            f'unsupported class declaration: {path}:{statement.lineno}')
            classes[module + '.' + node.name] = (node, bases, attributes, path)

    def local_reference(name):
        if name == 'unittest.case.TestCase':
            return 'unittest.TestCase'
        if name in classes:
            return name
        matches = [candidate for candidate in classes if candidate.endswith('.' + name)]
        return matches[0] if len(matches) == 1 else name

    for _, bases, _, _ in classes.values():
        bases[:] = [local_reference(base) for base in bases]

    mros = {'builtins.object': ['builtins.object'],
            'builtins.BaseException': ['builtins.BaseException', 'builtins.object'],
            'unittest.TestCase': ['unittest.TestCase', 'builtins.object'],
            'unittest.case.TestCase': ['unittest.case.TestCase', 'builtins.object'],
            'unittest.IsolatedAsyncioTestCase': ['unittest.IsolatedAsyncioTestCase', 'unittest.TestCase', 'builtins.object']}
    known_external = set(mros)
    active = set()

    def linearize(name):
        if name in mros:
            return mros[name]
        if name not in classes:
            if name in NON_CASE_HELPERS:
                _verify_non_case_helper(name)
                known_external.add(name)
                mros[name] = [name, 'builtins.object']
                return mros[name]
            return [name, 'builtins.object']
        require(name not in active, f'cyclic test inheritance: {name}')
        active.add(name)
        bases = classes[name][1] or ['builtins.object']
        sequences = [list(linearize(base)) for base in bases] + [list(bases)]
        order = [name]
        while any(sequences):
            sequences = [sequence for sequence in sequences if sequence]
            candidate = next((sequence[0] for sequence in sequences
                              if not any(sequence[0] in other[1:] for other in sequences)), None)
            require(candidate is not None, f'inconsistent test class MRO: {name}')
            order.append(candidate)
            for sequence in sequences:
                if sequence[0] == candidate:
                    sequence.pop(0)
        active.remove(name)
        mros[name] = order
        return order

    def attribute(name, member, visiting=()):
        name = local_reference(name)
        require((name, member) not in visiting, f'cyclic attribute alias: {name}.{member}')
        if name not in classes:
            return UNKNOWN_BINDING
        for base in linearize(name):
            if base in classes and member in classes[base][2]:
                value = classes[base][2][member]
                return attribute(*value, visiting=(*visiting, (name, member))) if isinstance(value, tuple) else value
        return UNKNOWN_BINDING

    found = {}
    for name in classes:
        order = linearize(name)
        is_case = any(base in order for base in ('unittest.TestCase', 'unittest.case.TestCase'))
        attributes, environment = {}, set(module_environment[name.rsplit('.', 1)[0]])
        for base in reversed(order):
            if base in classes:
                node, _, own, _ = classes[base]
                attributes.update(own)
                environment.update(engine_names(node.decorator_list))
        unknown = [base for base in order if base not in classes and base not in known_external]
        require(not unknown, f'unresolved test ancestry for {name}: {unknown}')
        if not is_case:
            continue
        # Union all local hook bodies so cooperative super() calls cannot hide
        # a parent's requirement. This may conservatively defer an override.
        for base in order:
            if base not in classes:
                continue
            for hook in CLASS_HOOKS:
                if hook not in classes[base][2]:
                    continue
                hook_node = attribute(base, hook)
                require(hook_node is not UNKNOWN_BINDING, f'unresolved lifecycle binding: {base}.{hook}')
                if hook_node is not None:
                    environment.update(engine_names([hook_node]))
        full = any(base.rsplit('.', 1)[-1] in ('InstalledSessionEngine', 'InstalledSemanticEngine',
                   'InstalledConfigurationEngine', 'InstalledMainEngine', 'EngineIntegration') for base in order)
        test_methods = []
        for method in attributes:
            if not method.startswith('test'):
                continue
            node = attribute(name, method)
            require(node is not UNKNOWN_BINDING, f'unresolved test binding: {name}.{method}')
            if node is None:  # unittest ignores noncallable shadows of inherited tests.
                continue
            test_methods.append((method, node))
        if not test_methods and 'runTest' in attributes:
            node = attribute(name, 'runTest')
            require(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)), f'unsupported runTest binding: {name}')
            test_methods.append(('runTest', node))
        for method, node in test_methods:
            names = environment | engine_names([node])
            source_only = name in SOURCE_ONLY or name + '.' + method in SOURCE_ONLY
            engine = any(n.endswith('_ENGINE') for n in names) or ('CF_AGENT_WORKFLOW' in names and not source_only)
            tier = 'e2e' if full or 'CF_AGENT_WORKFLOW' in names or names & BROAD_FIXTURE_OPT_INS else 'component' if engine else 'unit'
            found[name + '.' + method] = {'tier': tier, 'requires_engine': engine or full,
                                         'source': str(classes[name][3])}
    # Engine availability does not distinguish unit tests from integration.
    # The repository's reviewed concrete unit IDs exercise isolated logic;
    # everything else without an engine belongs to integration by default.
    # Synthetic indexes without a unit inventory retain their declared test
    # fixture behavior. The real checkout must never silently lose its split.
    inventory = Path(tests_root) / 'unit-tests.json'
    require(inventory.is_file() or Path(tests_root).resolve() != (ROOT / 'tests').resolve(),
            'missing unit test inventory')
    if inventory.is_file():
        try:
            document = json.loads(inventory.read_text())
        except (OSError, ValueError) as error:
            raise CatalogError('cannot read unit test inventory') from error
        require(type(document) is dict and set(document) == {'schema_version', 'tests'} and
                type(document['schema_version']) is int and document['schema_version'] == 1,
                'invalid unit test inventory')
        units = document['tests']
        require(type(units) is list and all(type(test) is str for test in units) and
                len(units) == len(set(units)), 'unit test inventory needs unique concrete IDs')
        for test in units:
            require(test in found and found[test]['tier'] == 'unit' and not found[test]['requires_engine'],
                    f'unit inventory names a missing or engine test: {test}')
        unit_ids = set(units)
        for test, requirement in found.items():
            if requirement['tier'] == 'unit' and test not in unit_ids:
                requirement['tier'] = 'integration'
    return found


def validate(catalog, tests):
    """Require each concrete test ID exactly once and no lower-tier aliases."""
    require(isinstance(catalog, dict) and set(catalog) == {'schema_version', 'pieces'},
            'catalog must contain schema_version and pieces')
    require(type(catalog['schema_version']) is int and catalog['schema_version'] == 1,
            'unsupported catalog schema_version')
    pieces = catalog['pieces']
    require(isinstance(pieces, list) and bool(pieces), 'catalog needs at least one piece')
    # A selector names one concrete method or its immediate class, never a
    # module prefix. Preserve source order for overlap and tier diagnostics.
    by_selector = {}
    for test in tests:
        by_selector.setdefault(test, []).append(test)
        parent = test.rsplit('.', 1)[0]
        if parent != test:
            by_selector.setdefault(parent, []).append(test)
    ids, covered, selectors = set(), {}, set()
    for piece in pieces:
        require(isinstance(piece, dict) and set(piece) == FIELDS, 'invalid piece fields')
        name = piece['id']
        require(isinstance(name, str) and re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name), 'invalid piece id')
        require(name not in ids, f'duplicate piece: {name}')
        ids.add(name)
        require(piece['tier'] in TIERS, f'{name}: unknown tier')
        require(type(piece['timeout_seconds']) is int and piece['timeout_seconds'] > 0,
                f'{name}: timeout_seconds must be a positive integer')
        require(type(piece['requires_engine']) is bool, f'{name}: requires_engine must be boolean')
        items = piece['selectors']
        require(isinstance(items, list) and bool(items), f'{name}: selectors must not be empty')
        for selector in items:
            require(isinstance(selector, str) and re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+', selector),
                    f'{name}: invalid selector')
            selector = _canonical(selector)
            require(selector not in selectors, f'duplicate selector: {selector}')
            selectors.add(selector)
            matches = by_selector.get(selector, [])
            require(matches, f'{name}: missing selector: {selector}')
            for test in matches:
                require(test not in covered, f'test covered twice: {test}')
                require(tests[test]['tier'] == piece['tier'], f'{name}: {test} belongs to {tests[test]["tier"]}, not {piece["tier"]}')
                require(not tests[test]['requires_engine'] or piece['requires_engine'],
                        f'{name}: {test} needs an engine')
                covered[test] = name
    missing = sorted(set(tests) - set(covered))
    require(not missing, 'unassigned tests: ' + ', '.join(missing[:8]))
    return catalog


def load_with_index(path=CATALOG, *, root=ROOT):
    """Validate against one fresh source index and return both observations."""
    try:
        catalog = json.loads(Path(path).read_text())
    except (OSError, ValueError) as error:
        raise CatalogError(f'cannot read catalog: {error}') from error
    tests = index_tests(Path(root) / 'tests')
    return validate(catalog, tests), tests


def load(path=CATALOG, *, root=ROOT):
    return load_with_index(path, root=root)[0]


def select(catalog, *, ids=None, tier=None):
    """Default to unit; explicit IDs may select another tier deliberately."""
    ids = [] if ids is None else ids
    require(isinstance(ids, list) and all(isinstance(i, str) and i for i in ids), 'invalid piece selection')
    require(len(ids) == len(set(ids)), 'duplicate selected piece')
    require(tier is None or tier in TIERS, 'unknown tier')
    by_id = {p['id']: p for p in catalog['pieces']}
    require(not set(ids) - set(by_id), 'unknown piece: ' + ', '.join(sorted(set(ids) - set(by_id))))
    selected_tier = tier if tier is not None else None if ids else 'unit'
    pieces = [p for p in catalog['pieces'] if (not ids or p['id'] in ids)
              and (selected_tier is None or p['tier'] == selected_tier)]
    require(bool(pieces), 'selection contains no pieces')
    if ids:
        require({p['id'] for p in pieces} == set(ids), 'selected piece does not match tier')
    return {'schema_version': 1, 'pieces': pieces}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=Path, default=CATALOG)
    parser.add_argument('--piece', action='append', default=[])
    parser.add_argument('--tier', choices=TIERS)
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--list', action='store_true', help='list piece IDs, tiers and selectors')
    output.add_argument('--json', action='store_true', help='emit schema_version=1 execution plan')
    parser.add_argument('--check', action='store_true', help='validate complete catalog coverage only')
    args = parser.parse_args(argv)
    try:
        catalog, tests = load_with_index(args.catalog)
        if args.check:
            print(f'catalog covers {len(tests)} test IDs in {len(catalog["pieces"])} pieces')
            return 0
        plan = select(catalog, ids=args.piece, tier=args.tier)
        if args.json:
            print(json.dumps(plan, indent=2))
        else:
            for piece in plan['pieces']:
                print(f'{piece["id"]} [{piece["tier"]}, {piece["timeout_seconds"]}s] ' + ' '.join(piece['selectors']))
        return 0
    except CatalogError as error:
        print(f'test catalog rejected: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
