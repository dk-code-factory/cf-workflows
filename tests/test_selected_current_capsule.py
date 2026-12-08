"""Portable original-source inverses and actual data-only current profile replay."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import unittest

ROOT=Path(__file__).parents[1]
FIXTURE=ROOT/'tests/fixtures/selected_current_inputs/inverses.json'


def functions(module):
    return {node.name:node for node in ast.walk(ast.parse((ROOT/'cf_workflows'/f'{module}.py').read_bytes()))
            if isinstance(node,ast.FunctionDef)}


def dump(node):return ast.dump(node,include_attributes=False)


def restore_current_semantic_guards(case, nodes):
    """Exact two-function inverse for the old real332 producer audit only."""
    witness=json.loads(FIXTURE.read_bytes());restored=copy.deepcopy(nodes)
    for name in ('assess','admit'):
        expected=witness['current_ledger_guard'][name]
        index=expected['index'];case.assertEqual(index,1)
        candidate=restored[name]
        case.assertEqual(candidate.name,name)
        removed=ast.Module(body=candidate.body[index:index+2],type_ignores=[])
        case.assertEqual(dump(removed),dump(ast.parse(expected['source'])),name+' exact current Ledger guard')
        del candidate.body[index:index+2]
        original=ast.parse(witness['functions']['semantic:'+name]['source']).body[0]
        case.assertEqual(dump(candidate),dump(original),name+' complete original statement order')
    return restored


def restore_current_q1_function(case, file, name, node):
    """Reconstruct only the two captured2208 functions for the old Q1 proof."""
    if (file,name) not in (('derived_package.py','_selected_profile'),
                           ('installed_selected_semantics.py','structural_admission')):
        return node
    witness=json.loads(FIXTURE.read_bytes());expected=witness['current_q1_reader']
    module=file.removesuffix('.py');original=ast.parse(witness['functions'][module+':'+name]['source']).body[0]
    rebuilt=copy.deepcopy(node)
    if file=='derived_package.py':
        case.assertEqual(dump(node),dump(ast.parse(expected['profile_wrapper']).body[0]),'exact fixed historical profile wrapper')
        shape=functions(module)['_selected_profile_shape']
        case.assertEqual(dump(shape),dump(ast.parse(expected['profile_shape']).body[0]),'exact shared profile shape')
        rebuilt.body=copy.deepcopy(shape.body[:-1]+node.body[1:])
    else:
        old={ast.unparse(n.targets[0]):n for n in ast.walk(original) if isinstance(n,ast.Assign) and isinstance(n.value,ast.Call)}
        found=[]
        class OriginalCompiler(ast.NodeTransformer):
            def visit_Assign(self, item):
                key=ast.unparse(item.targets[0])
                if key in expected['structural_assignments']:
                    case.assertEqual(dump(item),dump(ast.parse(expected['structural_assignments'][key]).body[0]),'exact initial compiler expression '+key)
                    found.append(key)
                    return copy.deepcopy(old[key])
                return self.generic_visit(item)
        rebuilt=OriginalCompiler().visit(rebuilt)
        case.assertCountEqual(found,['captured','target'])
    case.assertEqual(dump(rebuilt),dump(original),name+' complete captured2208 function order')
    return rebuilt


class Inverses(unittest.TestCase):
    def test_original_compiler_guards_demand_order_and_fact_drivers_have_exact_inverse(self):
        saved=json.loads(FIXTURE.read_bytes())['functions'];now=functions('admission')
        for name in ('_prepare_checks','_prepare_with_facts','_prepare_from_facts','skill_profiles'):
            original=ast.parse(saved['admission:'+name]['source']).body[0]
            rebuilt=copy.deepcopy(original)
            if name=='_prepare_checks':
                rebuilt.body=copy.deepcopy(now['_prepare_data_checks'].body)
                oldprofiles=next(n for n in original.body if isinstance(n,ast.Assign) and
                    any(isinstance(t,ast.Name) and t.id=='profiles' for t in n.targets))
                indexes=[i for i,n in enumerate(rebuilt.body) if isinstance(n,ast.Assign) and
                    any(isinstance(t,ast.Name) and t.id=='profiles' for t in n.targets)]
                self.assertEqual(len(indexes),1)
                self.assertIsInstance(rebuilt.body[indexes[0]].value,ast.IfExp)
                self.assertIsInstance(rebuilt.body[indexes[0]].value.body,ast.Yield)
                rebuilt.body[indexes[0]]=copy.deepcopy(oldprofiles)
            elif name=='_prepare_with_facts':
                rebuilt.body=copy.deepcopy(now[name].body[:-1]+now['_capture_preparation'].body)
            elif name=='_prepare_from_facts':
                rebuilt.body=copy.deepcopy(now[name].body[:-1]+now['_replay_preparation'].body)
            else:
                rebuilt.body=copy.deepcopy(now['_skill_profile_shape'].body[:-1])
                rebuilt.body[-1].body.append(copy.deepcopy(original.body[-2].body[-1]))
                rebuilt.body.append(copy.deepcopy(original.body[-1]))
            self.assertEqual(dump(rebuilt),dump(original),name)

    def test_original_shared_profile_claim_and_state_guards_have_exact_inverse(self):
        saved=json.loads(FIXTURE.read_bytes())['functions']
        for name in ('_selected_plan','stage_selected'):
            self.assertEqual(dump(functions('derived_package')[name]),dump(ast.parse(saved['derived_package:'+name]['source']).body[0]))
        old=ast.parse(saved['derived_package:_selected_profile']['source']).body[0]
        now=functions('derived_package');rebuilt=copy.deepcopy(old)
        rebuilt.body=copy.deepcopy(now['_selected_profile_shape'].body[:-1]+now['_selected_profile'].body[1:])
        self.assertEqual(dump(rebuilt),dump(old))
        old=ast.parse(saved['selected_claim_inputs:_original_acceptance']['source']).body[0]
        now=functions('selected_claim_inputs');rebuilt=copy.deepcopy(old)
        rebuilt.body=copy.deepcopy(now['_original_acceptance'].body[:-1]+now['_original_acceptance_data'].body[:-1]+old.body[-1:])
        self.assertEqual(dump(rebuilt),dump(old))
        for mod,name in (('installed_selected_semantics','selected_binding'),
                         ('installed_selected_semantics','_complete_selected_preparation'),
                         ('installed_selected_state','_structure_geometry'),('installed_selected_state','structure')):
            self.assertEqual(dump(functions(mod)[name]),dump(ast.parse(saved[mod+':'+name]['source']).body[0]))

    def test_original_canonical_structural_and_replay_statements_have_exact_inverse(self):
        saved=json.loads(FIXTURE.read_bytes())['functions']
        for mod,name in (('installed_selected_semantics','structural_admission'),('installed_selected_state','load')):
            old=ast.parse(saved[mod+':'+name]['source']).body[0]
            new=copy.deepcopy(functions(mod)[name]);old_calls={}
            for node in ast.walk(old):
                if isinstance(node,ast.Assign) and isinstance(node.value,ast.Call):
                    old_calls[ast.unparse(node.targets[0])]=node
            class Inverse(ast.NodeTransformer):
                def visit_Assign(self,node):
                    if mod=='installed_selected_semantics' and ast.unparse(node.targets[0]) in ('captured','target'):
                        return copy.deepcopy(old_calls[ast.unparse(node.targets[0])])
                    if mod=='installed_selected_state':
                        if ast.unparse(node.targets[0])=='replay':return None
                        if ast.unparse(node.targets[0])=='prepared' and isinstance(node.value,ast.Call) and isinstance(node.value.func,ast.Name) and node.value.func.id=='replay':
                            return copy.deepcopy(old_calls['prepared'])
                    return self.generic_visit(node)
            new=Inverse().visit(new)
            self.assertEqual(dump(new),dump(old),name)

    def test_original_semantic_plan_boundaries_have_exact_two_statement_inverse(self):
        saved=json.loads(FIXTURE.read_bytes())['functions']
        for name in ('assess','admit'):
            old=ast.parse(saved['semantic:'+name]['source']).body[0]
            new=copy.deepcopy(functions('semantic')[name])
            found=[]
            for index,node in enumerate(new.body):
                if isinstance(node,ast.ImportFrom) and node.module=='selected_current_inputs':found.append(index)
            self.assertEqual(len(found),1);index=found[0]
            guard=new.body[index+1];self.assertIsInstance(guard,ast.If)
            self.assertIn('CurrentInitialSelectedTransport',ast.unparse(guard.test))
            self.assertIn('ledger is not None',ast.unparse(guard.test))
            del new.body[index:index+2]
            self.assertEqual(dump(new),dump(old))

    def test_historical_capsule_parser_source_and_all_u0_u1_q1_q2_bytes_are_exact(self):
        value=json.loads(FIXTURE.read_bytes())
        for row in value['functions'].values():
            self.assertEqual(hashlib.sha256(row['source'].encode()).hexdigest(),row['sha256'])
        for path,expected in value['whole_sources'].items():
            raw=(ROOT/path).read_bytes()
            if path in ('cf_workflows/selected_semantic_revised.py','cf_workflows/selected_semantic_ledger.py'):
                from selected_revised_rules_inverse import restore
                raw=restore(raw,Path(path).stem)
            self.assertEqual(hashlib.sha256(raw).hexdigest(),expected,path)

    def test_historical_inverse_refuses_changed_guard_and_unrelated_statement(self):
        actual=functions('semantic')
        self.assertEqual(dump(restore_current_semantic_guards(self,actual)['assess']),
            dump(ast.parse(json.loads(FIXTURE.read_bytes())['functions']['semantic:assess']['source']).body[0]))
        changed=copy.deepcopy(actual)
        changed['assess'].body[2].test=ast.Constant(value=False)
        with self.assertRaises(AssertionError):restore_current_semantic_guards(self,changed)
        changed=copy.deepcopy(actual)
        changed['admit'].body.append(ast.Pass())
        with self.assertRaises(AssertionError):restore_current_semantic_guards(self,changed)
        profile=functions('derived_package')['_selected_profile']
        restored=restore_current_q1_function(self,'derived_package.py','_selected_profile',profile)
        self.assertEqual(dump(restored),dump(ast.parse(json.loads(FIXTURE.read_bytes())['functions']['derived_package:_selected_profile']['source']).body[0]))
        changed=copy.deepcopy(profile);changed.body[1].test=ast.Constant(value=False)
        with self.assertRaises(AssertionError):restore_current_q1_function(self,'derived_package.py','_selected_profile',changed)
        structural=functions('installed_selected_semantics')['structural_admission']
        restored=restore_current_q1_function(self,'installed_selected_semantics.py','structural_admission',structural)
        changed=copy.deepcopy(structural);changed.body.append(ast.Pass())
        with self.assertRaises(AssertionError):restore_current_q1_function(self,'installed_selected_semantics.py','structural_admission',changed)
