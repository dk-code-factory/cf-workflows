"""Closed whole-function inverse of the five-path current claim factor."""
import ast
import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFIX = ROOT / 'cf_workflows/workflows/dk-pr-fix/workflows/helpers/prfix'
FIXTURE = ROOT / 'tests/fixtures/selected_current_claim/inverses.json'


def dump(node): return ast.dump(node, include_attributes=False)
def module(text): return ast.parse(text)
def nodes(tree): return {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}


def check(case):
    saved = json.loads(FIXTURE.read_bytes())
    for filename, text in saved['originals'].items():
        from selected_current_action_inverse import restore
        path = PREFIX / filename
        relative = path.relative_to(ROOT).as_posix()
        try: raw = restore(relative, path.read_text().encode())
        except ValueError as error: case.fail(str(error))
        old = module(text); now = module(raw); current = nodes(now)
        if filename == 'selected_mounted_inputs.py':
            read = copy.deepcopy(current['_read']); read.name = 'read'
            original = nodes(old)['read']; read.args = copy.deepcopy(original.args)
            read.body[1].body.pop(0)  # exact closed family guard
            class ReadInverse(ast.NodeTransformer):
                def visit_Assign(self, item):
                    if isinstance(item.value, ast.Call) and ast.unparse(item.value.func) == '_parse_family':
                        case.assertEqual(ast.unparse(item.value), '_parse_family(_family, package)')
                        item.value = module('original.validate(package)').body[0].value
                    return self.generic_visit(item)
                def visit_If(self, item):
                    if ast.unparse(item.test) == '_family is _LEGACY':
                        case.assertEqual(len(item.body), 1); case.assertEqual(len(item.orelse), 2)
                        return copy.deepcopy(item.body)
                    return self.generic_visit(item)
            current['read'] = ReadInverse().visit(read)
            finish = copy.deepcopy(current['_finish']); finish.name = 'finish'
            case.assertEqual(ast.unparse(finish.body[1].body[0]), '_family(self)'); finish.body[1].body.pop(0)
            class FinishInverse(ast.NodeTransformer):
                def visit_Assign(self, item):
                    if isinstance(item.value, ast.Call) and ast.unparse(item.value.func) == '_parse':
                        case.assertEqual(ast.unparse(item.value), '_parse(self, package)')
                        item.value = module('original.validate(package)').body[0].value
                    return self.generic_visit(item)
            cls = copy.deepcopy(current['SelectedMountedInputContext'])
            cls.body = [FinishInverse().visit(finish) if isinstance(n, ast.FunctionDef) and n.name == 'finish' else n for n in cls.body]
            current['SelectedMountedInputContext'] = cls
        elif filename == 'selected_runtime.py':
            inspector = copy.deepcopy(current['_inspect_mounted']); inspector.name = 'inspect_mounted'
            original = nodes(old)['inspect_mounted']
            inspector.body[1:3] = copy.deepcopy(original.body[1:2])
            # Restore the exact old type requirement, remove ONLY new tuple guard.
            inspector.body[2] = copy.deepcopy(original.body[2])
            guards = [i for i, n in enumerate(inspector.body) if isinstance(n, ast.If) and
                      ast.unparse(n.test) == 'source._family(context) is source._CURRENT']
            case.assertEqual(len(guards), 1)
            case.assertEqual(ast.unparse(inspector.body[guards[0]].body[0]), "_current_tuple(context, evidence['controls'])")
            inspector.body.pop(guards[0]); current['inspect_mounted'] = inspector
        else:
            class ClaimInverse(ast.NodeTransformer):
                def visit_Call(self, item):
                    text = ast.unparse(item)
                    replacements = {
                        '_context(context)': 'type(context) is selected_mounted_inputs.SelectedMountedInputContext',
                        '_names(self.context)[1]': '_KIND',
                    }
                    if text in replacements: return module(replacements[text]).body[0].value
                    if isinstance(item.func, ast.Name) and item.func.id == '_inspect':
                        item.func = module('selected_runtime.inspect_mounted').body[0].value
                    if isinstance(item.func, ast.Name) and item.func.id == '_data':
                        case.assertEqual(ast.unparse(item.args[0]), 'context')
                        item = module('SelectedClaim(record, ' + ast.unparse(item.args[2]) + ', _seal=_SEAL)').body[0].value
                    return self.generic_visit(item)
                def visit_Subscript(self, item):
                    text = ast.unparse(item)
                    replacements = {"_names(self.context)[1]": '_KIND', "_names(context)[0]": "'selected_claim_'",
                        "_names(context)[1]": '_KIND', "_names(context)[2]": "'cf-selected-claimed-delivery-v1'"}
                    if text in replacements: return module(replacements[text]).body[0].value
                    return self.generic_visit(item)
            for name in ('_Intent', '_bound', '_record', '_historical'):
                current[name] = ClaimInverse().visit(copy.deepcopy(current[name]))
            for name in ('claim', 'checkpoint'):
                original = nodes(old)[name]; wrapper = copy.deepcopy(current[name]); kernel = current['_' + name + '_context']
                wrapper.body = copy.deepcopy(original.body[:1]) + wrapper.body  # old docstring
                statements = wrapper.body[1].body
                if name == 'claim':
                    case.assertEqual(ast.unparse(statements[0]), 'plan, inputs = _preclaim(root, port, ledger, plan, inputs, provider)')
                    statements[:1] = copy.deepcopy(current['_preclaim'].body[:-1])
                else:
                    case.assertEqual(ast.unparse(statements[-1]), 'return _checkpoint_context(context, port, root, plan, inputs)')
                    case.assertEqual([arg.arg for arg in kernel.args.args], ['context', 'port', 'root', 'plan', 'inputs'])
                case.assertIsInstance(statements[-1], ast.Return)
                if name == 'claim':
                    guard = kernel.body[1].body[0]
                    case.assertEqual(ast.unparse(guard.test), 'selected_mounted_inputs._family(context) is selected_mounted_inputs._CURRENT')
                    case.assertEqual(ast.unparse(guard.body[0]), '_ledger_target(root, ledger, plan)')
                    body = kernel.body[1].body[1:]
                else: body = kernel.body[1].body
                statements[-1:] = copy.deepcopy(body)
                current[name] = ClaimInverse().visit(wrapper)
        # Recompose the WHOLE original module, preserving every original node,
        # class method and statement order; new closed helpers stay additional.
        rebuilt = copy.deepcopy(old)
        for index, node in enumerate(old.body):
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                case.assertIn(node.name, current)
                rebuilt.body[index] = current[node.name]
        case.assertEqual(dump(rebuilt), dump(old), filename)
