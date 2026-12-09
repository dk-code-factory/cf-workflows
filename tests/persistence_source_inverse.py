"""Invert only the explicit persistence extraction when checking frozen policy guards."""
import ast
import copy


def restore(case, tree, original):
    originals = {node.name: node for node in original.body if isinstance(node, ast.FunctionDef)}
    classes = {node.name: node for node in original.body if isinstance(node, ast.ClassDef)}

    class Inverse(ast.NodeTransformer):
        def visit_ImportFrom(self, node):
            if node.level == 1 and node.module is None and len(node.names) == 1 and node.names[0].name == 'persistence':
                return None
            return node

        def visit_Assign(self, node):
            if (len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and
                    node.targets[0].id in ('canonical', 'digest') and
                    isinstance(node.value, ast.Attribute) and isinstance(node.value.value, ast.Name) and
                    node.value.value.id == 'persistence'):
                name = node.targets[0].id
                case.assertEqual(node.value.attr, name)
                return copy.deepcopy(originals[name])
            return self.generic_visit(node)

        def visit_FunctionDef(self, node):
            if node.name == 'load_json' and 'load_json' in originals:
                expected = ast.parse('''def load_json(raw):
    try:
        return persistence.loads(raw, limit=MAX_TEXT * 16)
    except ValueError as error:
        raise AdmissionError('$', str(error)) from None
''').body[0]
                case.assertEqual(ast.dump(node), ast.dump(expected))
                return copy.deepcopy(originals['load_json'])
            return self.generic_visit(node)

        def visit_ClassDef(self, node):
            if node.name == 'Ledger' and node.name in classes:
                old = {item.name: item for item in classes[node.name].body if isinstance(item, ast.FunctionDef)}
                for index, item in enumerate(node.body):
                    if isinstance(item, ast.FunctionDef) and item.name == 'transaction':
                        expected = ast.parse('def transaction(self):\n    return persistence.transaction(self.db)').body[0]
                        case.assertEqual(ast.dump(item), ast.dump(expected))
                        node.body[index] = copy.deepcopy(old['transaction'])
            return self.generic_visit(node)

        def visit_Call(self, node):
            if (isinstance(node.func, ast.Attribute) and node.func.attr == 'open' and
                    isinstance(node.func.value, ast.Call) and ast.unparse(node.func.value.func) == 'persistence.Database'):
                case.assertEqual(ast.unparse(node), 'persistence.Database(self.path).open()')
                return ast.parse('sqlite3.connect(self.path, isolation_level=None, timeout=30)').body[0].value
            return self.generic_visit(node)

        def visit_Attribute(self, node):
            if isinstance(node.value, ast.Name) and node.value.id == 'persistence':
                case.assertIn(node.attr, ('loads', 'dumps', 'connect'))
                return ast.Attribute(value=ast.Name(id='sqlite3' if node.attr == 'connect' else 'json', ctx=ast.Load()),
                                     attr=node.attr, ctx=node.ctx)
            return self.generic_visit(node)

    return Inverse().visit(copy.deepcopy(tree))
