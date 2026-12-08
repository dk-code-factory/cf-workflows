"""BASELINE-C1: actual embedded HOST caller, SCRIPTED cold ports only."""
import ast
import base64
import copy
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from tests.test_installed_default_preflight_engine_runtime import HOST


def actual_caller(namespace):
    tree = ast.parse(HOST)
    body = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                and node.name == ('_dispatch' if '_dispatch' in namespace else 'dispatch'))
    prefix = []
    for node in body.body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
                and target.id == 'scope' for target in node.targets):
            break
        prefix.append(copy.deepcopy(node))
    caller = ast.FunctionDef(name='actual_caller', args=ast.arguments(posonlyargs=[],
        args=[ast.arg(arg=name) for name in ('context', 'engine', 'capture')],
        kwonlyargs=[], kw_defaults=[], defaults=[]), body=prefix +
        [ast.Return(value=ast.Call(func=ast.Name(id='ColdOnly', ctx=ast.Load()), args=[], keywords=[]))],
        decorator_list=[])
    exec(compile(ast.fix_missing_locations(ast.Module(body=[caller], type_ignores=[])),
                 '<actual-baseline-caller>', 'exec'), namespace)
    return namespace['actual_caller']


class RawRetention(unittest.TestCase):
    def test_complete_calls_survive_first_repeat_later_and_engine_failures(self):
        for stage, count in (('first', 1), ('repeat', 2), ('later', 2), ('exception', 1)):
            with self.subTest(stage=stage):
                base = Path(tempfile.mkdtemp(prefix='baseline-raw-' + stage + '-',
                    dir=os.environ.get('CF_BASELINE_WITNESS_ROOT')))
                print('BASELINE_RAW_WITNESS', str(base), flush=True)
                namespace = {}
                exec(compile(HOST, '<actual-baseline-HOST>', 'exec'), namespace)
                caller = actual_caller(namespace)
                requests = [{'intent': {'scope': {'skill': 'dk-pr-fix'}},
                    'case': stage, 'ordinal': number, 'complete': ['raw', {'unicode': 'é'}]}
                    for number in range(count)]
                reports = [{'bound': True, 'identity': 'SCRIPTED identity',
                    'nested': {'complete': ['raw response', 'é']}} for _ in requests]
                if stage == 'first': reports[0]['bound'] = False
                if stage == 'repeat': reports[1]['identity'] = 'SCRIPTED different repeat'
                observed = []
                class ScriptedCold:
                    def inspect_workflow_pure_v1(self, *, workflow):
                        observed.append(copy.deepcopy(workflow))
                        if stage == 'exception': raise RuntimeError('SCRIPTED cold operation failure')
                        return copy.deepcopy(reports[len(observed)-1])
                    def __getattr__(self, name):
                        raise AssertionError('unexpected engine effect: ' + name)
                def stimulus(context, engine, capture=None):
                    port = caller(context, engine, capture)
                    first = port.inspect_workflow_pure_v1(workflow=requests[0])
                    assert first['bound'], 'SCRIPTED first report refusal'
                    repeated = port.inspect_workflow_pure_v1(workflow=requests[1])
                    assert repeated == first, 'SCRIPTED repeat mismatch'
                    raise AssertionError('SCRIPTED later preflight assertion')
                context = {'scope': {'original_root': str(base/'installed')}}
                expected = RuntimeError if stage == 'exception' else AssertionError
                output = io.StringIO()
                with redirect_stdout(output), self.assertRaises(expected):
                    if '_dispatch' in namespace:
                        namespace['_dispatch'] = stimulus
                        namespace['dispatch'](context, ScriptedCold())
                    else:
                        stimulus(context, ScriptedCold())
                self.assertEqual(output.getvalue(), '')
                self.assertEqual(observed, requests)
                path = base/'default-cold-operations.jsonl'
                self.assertTrue(path.is_file(), 'completed actual HOST calls were discarded')
                events = [json.loads(line) for line in path.read_bytes().splitlines()]
                self.assertEqual([event['phase'] for event in events], [phase for _ in requests
                    for phase in ('request', 'error' if stage == 'exception' else 'response')] + ['host_error'])
                self.assertEqual([event['request'] for event in events if event['phase']=='request'], requests)
                self.assertEqual([event['response'] for event in events if event['phase']=='response'],
                                 [] if stage == 'exception' else reports)
                self.assertTrue(all(event['operation']=='inspect_workflow_pure_v1' for event in events[:-1]))
                self.assertEqual([event['sequence'] for event in events[:-1]],
                                 [number for number in range(count) for _ in range(2)])
                self.assertEqual(events[-1]['error']['type'], expected.__name__)
                if stage == 'exception':
                    self.assertEqual(events[1]['error'],
                        {'type':'RuntimeError','message':'SCRIPTED cold operation failure'})
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(sorted(path.name for path in base.iterdir()), [path.name])

    def test_assets_identity_and_interrupted_call_retain_exact_frames_exclusively(self):
        base = Path(tempfile.mkdtemp(prefix='baseline-raw-ports-',
            dir=os.environ.get('CF_BASELINE_WITNESS_ROOT')))
        print('BASELINE_RAW_WITNESS', str(base), flush=True)
        namespace = {}
        exec(compile(HOST, '<actual-baseline-HOST>', 'exec'), namespace)
        caller = actual_caller(namespace)
        asset = b'\x00full raw asset\xff\n'
        identity = {'digest':'SCRIPTED opaque', 'nested':['complete', 17]}
        calls = []
        class ScriptedCold:
            def read_asset(self, name):
                calls.append(('read_asset', name)); return asset
            def package_identity(self, **request):
                calls.append(('package_identity', request)); return copy.deepcopy(identity)
            def inspect_workflow_pure_v1(self, *, workflow):
                calls.append(('inspect_workflow_pure_v1', workflow))
                raise TimeoutError('SCRIPTED interrupted operation')
        request = {'intent': {'scope': {'skill': 'dk-pr-fix'}}, 'SCRIPTED':'pending'}
        def stimulus(context, engine, capture):
            port = caller(context, engine, capture)
            self.assertEqual(port.read_asset('host/cf_workflows/source-installation.json'), asset)
            self.assertEqual(port.package_identity(root='SCRIPTED root'), identity)
            port.inspect_workflow_pure_v1(workflow=request)
        namespace['_dispatch'] = stimulus
        context = {'scope': {'original_root': str(base/'installed')}}
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaisesRegex(TimeoutError, 'SCRIPTED interrupted operation'):
            namespace['dispatch'](context, ScriptedCold())
        self.assertEqual(output.getvalue(), '')
        path = base/'default-cold-operations.jsonl'
        events = [json.loads(line) for line in path.read_bytes().splitlines()]
        self.assertEqual([event['phase'] for event in events],
            ['request','response','request','response','request','error','host_error'])
        self.assertEqual(base64.b64decode(events[1]['response']['base64']), asset)
        self.assertEqual(events[1]['response']['kind'], 'bytes')
        self.assertEqual(events[3]['response'], identity)
        self.assertEqual([event['request'] for event in events if event['phase']=='request'],
            [{'name':'host/cf_workflows/source-installation.json'}, {'root':'SCRIPTED root'}, request])
        self.assertEqual(events[5]['error'], {'type':'TimeoutError','message':'SCRIPTED interrupted operation'})
        self.assertEqual(events[6]['error'], events[5]['error'])
        self.assertEqual(len(calls), 3)
        before = path.read_bytes()
        with self.assertRaises(FileExistsError): namespace['dispatch'](context, ScriptedCold())
        self.assertEqual(len(calls), 3)
        self.assertEqual(path.read_bytes(), before)
