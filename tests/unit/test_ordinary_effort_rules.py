"""Finite ordinary effort packet/runtime policy over literal source-codec and reader ports."""
import base64
import copy
import hashlib
import importlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from cf_workflows import admission, ordinary_effort_component as component

# The fixed production codec is imported before I/O guards, without fixture setup.
CONTROLS, CONTRACT, COMPILER = component._helpers()
APP = importlib.import_module(CONTROLS.__package__ + '.app')
ALTERNATIVES = importlib.import_module(CONTROLS.__package__ + '.alternatives')
INITIAL_CANDIDATE = importlib.import_module(CONTROLS.__package__ + '.initial_candidate')
RUNTIME_CONTROLS = importlib.import_module(CONTROLS.__package__ + '.runtime_controls')


def literal_packet():
    def definition(name, effort):
        return ''.join(key + ': ' + json.dumps(value) + '\n' for key, value in {
            'name': name, 'description': 'Literal role.', 'instructions': 'Inspect only the assignment.',
            'reasoning-effort': effort}.items()).encode()
    original = {'workflows/agents/' + role + '.yaml': (0o644, definition(role, 'high'))
                for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}
    original['workflows/native.yml'] = (0o644, b'literal qualified original native graph\n')
    files = {**original, 'workflows/agents/controlled_low.yaml': (0o644, definition('controlled-low', 'low'))}
    tasks = [{'id': 'task_' + admission.digest(label)[:24] if label != 'verifier' else 'finding_verification',
              'skill': 'review' if label != 'verifier' else 'finding_verification',
              'kind': 'review' if label != 'verifier' else 'verification', 'writes': False,
              'definition': 'reviewer' if label != 'verifier' else 'verifier', 'assignment': 'Inspect ' + label + '.',
              **({'agent': {'reasoning_effort': 'high'}} if label == 'high' else
                 {'agent': {'model': 'gpt-5.4-mini', 'reasoning_effort': 'low'}} if label == 'low' else {})}
             for label in component.LABELS]
    manifest = {'schema_version': 2, 'key': 'a' * 64, 'prepared_digest': 'b' * 64,
                'source_files': CONTROLS.records(original), 'bindings': [], 'components': []}
    base_sha = hashlib.sha256(original['workflows/agents/reviewer.yaml'][1]).hexdigest()
    for label, task in zip(component.LABELS, tasks):
        task['definition_digest'] = hashlib.sha256(original['workflows/agents/' + task['definition'] + '.yaml'][1]).hexdigest()
        if label not in ('high', 'low'): continue
        requested = task['agent']
        full = admission.digest({'base_role': 'reviewer', 'base_sha256': base_sha, 'requested': requested})
        selector = 'reviewer' if label == 'high' else 'controlled_' + full[:20]
        path = 'workflows/agents/' + selector + '.yaml'
        if label == 'low': files[path] = files.pop('workflows/agents/controlled_low.yaml')
        control = {'version': 1, 'binding': full, 'base_role': 'reviewer', 'base_sha256': base_sha,
            'requested': requested, 'selector': selector, 'definition_path': path,
            'definition_sha256': hashlib.sha256(files[path][1]).hexdigest()}
        manifest['bindings'].append({'task': label, 'occurrence': task['id'], 'adapter': 'review',
            'assignment_sha256': hashlib.sha256(task['assignment'].encode()).hexdigest(), 'native_control': control})
        manifest['components'].append({'occurrence': task['id'], 'workflow': 'workflows/native.yml',
            'job': 'initial_' + admission.digest(task['id'])[:20] if label == 'low' else 'initial',
            'step': 1, 'model': requested.get('model')})
        task['native_control'] = CONTROLS._project_task(task, requested, manifest)
    manifest['source_closure_sha256'] = 'c' * 64
    contract_raw = CONTRACT.build(manifest, {'on': {'workflow_call': {'inputs': {}}},
        'schemas': {'task-report': {}}}, files['workflows/native.yml'][1])
    manifest['controlled_contract'] = {'version': 1, 'path': CONTRACT.PATH, 'sha256': hashlib.sha256(contract_raw).hexdigest()}
    files[CONTRACT.PATH] = (0o644, contract_raw)
    files[CONTROLS.MANIFEST] = (0o644, admission.canonical(manifest))
    plan = {'format': 'literal-plan', 'turns': 8, 'tasks': tasks, 'instructions': 'Exact original instructions.',
            'definitions': {role: hashlib.sha256(original['workflows/agents/' + role + '.yaml'][1]).hexdigest()
                            for role in ('leaf', 'reviewer', 'verifier', 'fixer', 'audience')}}
    plan_ref = 'artifacts/' + admission.digest(plan) + '.json'
    calls = {}
    for label, task in zip(component.LABELS, tasks):
        assignment = {'format': plan['format'], 'claim': 'literal-' + label, 'task': copy.deepcopy(task),
            'snapshot': 'artifacts/' + 'e' * 64 + '.json', 'instructions': plan['instructions'], 'settings': {},
            'findings': [], 'verified_existing_fixes': [], 'payload': {}, 'invocation': 0,
            'authorization': {}, 'report_contract': {}}
        inputs = {'task': task['id'], 'plan': plan_ref, 'turns': 8}
        call = {'plan': plan_ref, 'claim': assignment['claim'], 'mode': 'initial',
            'definition': task['definition'], 'agent': '', 'prompt': task['assignment'] + '\nReturn the exact structured report contract and checklist.',
            'task_input': copy.deepcopy(assignment), 'round': 0, 'publication': '', 'turns': 8}
        delivered = {**copy.deepcopy(call), 'definition': task['native_control']['selector'] if label in ('high', 'low') else task['definition']}
        coordinate = {'workflow': 'workflows/native.yml', 'job': 'initial_' + admission.digest(task['id'])[:20] if label == 'low' else 'initial', 'step': 1}
        calls[label] = {'task': task, 'assignment': assignment, 'inputs': inputs, 'call': call,
            'delivery_call': delivered, 'component': coordinate, 'call_sha256': admission.digest(call),
            'assignment_sha256': admission.digest(assignment)}
    request = {'native_role': 'coder', 'workflow': 'workflows/main.yml', 'config': 'workspace-agents.yml',
        'sources': [{'classification': 'nonsecret', 'input': {'Path': name, 'Mode': mode,
                     'Data': base64.b64encode(raw).decode()}} for name, (mode, raw) in files.items()] + [
                    {'classification': 'nonsecret', 'input': {'Path': 'workspace-agents.yml', 'Mode': 0o644, 'Data': 'bGl0ZXJhbA=='}}],
        'inputs': copy.deepcopy(calls['high']['delivery_call'])}
    packet = {'version': 1, 'kind': component.KIND, 'execution_authority': 'none', 'request': request,
        'source_native_sha256': hashlib.sha256(files['workflows/native.yml'][1]).hexdigest(),
        'source_manifest_key': manifest['key'], 'prepared_digest': manifest['prepared_digest'], 'plan': plan,
        'plan_reference': plan_ref, 'calls': calls, 'repository_bundle': 'literal-bundle',
        'local_head': 'c' * 40, 'local_tree': 'd' * 40, 'claims': 0, 'accepted_reports': 0,
        'cf_source_commit': 'e' * 40, 'cf_source_dirty': False, 'semantic_assessment': 'scripted-fixture-only',
        'remote_observation': 'scripted-original-compiler-snapshot'}
    return packet, original, manifest


class MemoryPacketPath:
    def __init__(self, raw): self.raw = raw
    def is_absolute(self): return True
    def resolve(self, *, strict): return self
    def is_symlink(self): return False
    def open(self, mode):
        if mode != 'rb': raise AssertionError('packet reader requested a write')
        return io.BytesIO(self.raw)


class RuleCase(unittest.TestCase):
    def setUp(self):
        for target in ('pathlib.Path.read_text', 'pathlib.Path.read_bytes', 'subprocess.Popen', 'sqlite3.connect'):
            self.enterContext(patch(target, side_effect=AssertionError('ordinary effort rule attempted I/O: ' + target)))
        self.packet, original, manifest = literal_packet()
        self.manifest = manifest
        # The full original-source reconstruction is the integration boundary.
        # Feed its literal manifest and independent original file-read results;
        # packet policy, call association/projection, source-contract parsing
        # and canonical role parsing all remain the real production functions.
        self.enterContext(patch.object(CONTROLS, '_validate_v2', return_value=manifest))
        self.enterContext(patch.object(CONTROLS, '_files', return_value=original))

    def validate_packet(self, value): return component.validate_packet(value)

    def check_runtime(self, report):
        return component.validate_runtime(self.packet, report, engine_commit='fixture-engine',
            engine_fingerprint='fixture-fingerprint', asset_sha256='fixture-assets')


class PacketRules(RuleCase):
    def test_rehashed_call_and_original_plan_injuries_cannot_borrow_source_controls(self):
        for injury in ('low-prompt', 'low-effort', 'low-model', 'sibling-control', 'verifier-control',
                       'foreign-assignment', 'wrong-coordinate', 'duplicate-occurrence', 'allowance',
                       'claim', 'extra-source', 'selected-skill', 'kind'):
            bad = copy.deepcopy(self.packet)
            low = bad['calls']['low']
            if injury == 'low-prompt':
                low['call']['prompt'] += ' foreign'
                low['delivery_call']['prompt'] = low['call']['prompt']
                low['call_sha256'] = admission.digest(low['call'])
            elif injury == 'low-effort': low['task']['agent']['reasoning_effort'] = 'high'
            elif injury == 'low-model': low['task']['agent']['model'] = 'gpt-5.4'
            elif injury == 'sibling-control': bad['calls']['sibling']['delivery_call']['definition'] = low['delivery_call']['definition']
            elif injury == 'verifier-control': bad['calls']['verifier']['task']['agent'] = {'reasoning_effort': 'low'}
            elif injury == 'foreign-assignment':
                low['assignment']['task']['assignment'] += ' foreign'
                low['call']['task_input'] = copy.deepcopy(low['assignment'])
                low['delivery_call']['task_input'] = copy.deepcopy(low['assignment'])
                low['assignment_sha256'] = admission.digest(low['assignment'])
                low['call_sha256'] = admission.digest(low['call'])
            elif injury == 'wrong-coordinate': low['component']['job'] = bad['calls']['high']['component']['job']
            elif injury == 'duplicate-occurrence': bad['calls']['sibling'] = copy.deepcopy(low)
            elif injury == 'allowance': bad['plan']['turns'] = 9
            elif injury == 'claim': bad['claims'] = 1
            elif injury == 'extra-source': bad['request']['sources'].append(copy.deepcopy(bad['request']['sources'][0]))
            elif injury == 'selected-skill': bad['request']['skills'] = []
            else: bad['kind'] = 'cf-selected-stock-native-packet-v1'
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                self.validate_packet(bad)

    def test_packet_header_and_fixed_source_inputs_are_closed_and_typed(self):
        self.assertEqual(self.validate_packet(self.packet)['expected_controls'], component.EXPECTED)
        for field, value in (('version', True), ('claims', True), ('accepted_reports', 1),
                             ('execution_authority', 'start'), ('cf_source_dirty', 0),
                             ('semantic_assessment', 'live'), ('remote_observation', 'live'), ('extra', True)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.validate_packet({**self.packet, field: value})
        for field in self.packet:
            with self.subTest(missing=field), self.assertRaises(ValueError):
                self.validate_packet({key: value for key, value in self.packet.items() if key != field})


class RuntimeRules(RuleCase):
    def runtime_record(self):
        # Synthetic guard input only: this never grants native qualification.
        calls = self.packet['calls']
        workers = [{'id':label, 'session_id':'session-'+label, 'remaining_turns':6 if label=='high' else 7,
                    'task_turns':8, 'status':'closed',
                    'agent_definition':{'model_reasoning_effort':component.EXPECTED[label][1]}}
                   for label in component.LABELS]
        messages = {label:[{'id':label+'-'+str(i), 'worker_id':label, 'status':'succeeded',
            'task_attempt_id':label+'-attempt-'+str(i), 'execution_generation':1 if label=='high' and i==0 else 2,
            'input':{'task':calls[label]['task']}} for i in range(2 if label=='high' else 1)]
            for label in component.LABELS}
        return {'kind':'cf-ordinary-effort-applied-result-v1', 'packet_sha256':admission.digest(self.packet),
            'execution_authority':'none','application_acceptance':'not_executed','actual_container':False,
            'live_provider_calls':0,'native_component_limit_seconds':45,
            'engine':{'commit':'fixture-engine','source_fingerprint':'fixture-fingerprint','dirty':'false'},
            'asset_manifest_sha256':'fixture-assets',
            'gateway':{'requests':[{'label':label, 'ordinal':1,
                'model':component.EXPECTED['high' if label=='continuation' else label][0],
                'effort':component.EXPECTED['high' if label=='continuation' else label][1]}
                for label in ('high','continuation','low','sibling','verifier')],
                'verifier_saw_original_finding':True},
            'workers_before':[{**workers[0], 'remaining_turns':7}], 'workers_after':workers,
            'all_native_messages':messages, 'usage':{'summary':{'complete':True}},
            'recovery':{'generation_before':1,'generation_after':2,'removed_mutable_sources':True,'fresh_store_verified':True,
                'original_message_id':'high-0','fresh_message_id':'high-0',
                'capture_identity_before':'captured-original','capture_identity_after':'captured-original',
                'native_plan_identity_before':'engine-original','native_plan_identity_after':'engine-original',
                'held_slots_after':0,'suspended_after':0}}
    def test_runtime_consumer_requires_exact_actual_wire_and_durable_recovery_contract(self):
        self.assertEqual(self.check_runtime(self.runtime_record())['status'], 'component_passed')
        for injury in ('wire-model','wire-effort','sibling-effort','continuation-effort','replay','missing-verifier',
                       'worker-replacement','session-replacement','replenished-budget','child','selected-skill',
                       'message-owner','message-generation','message-attempt','durable-effort','message-task',
                       'capture','engine','fresh-message','retained-bytes','fresh-store','held','usage','asset'):
            bad=self.runtime_record()
            if injury=='wire-model':bad['gateway']['requests'][2]['model']='gpt-5.4'
            elif injury=='wire-effort':bad['gateway']['requests'][2]['effort']='high'
            elif injury=='sibling-effort':bad['gateway']['requests'][3]['effort']='low'
            elif injury=='continuation-effort':bad['gateway']['requests'][1]['effort']='low'
            elif injury=='replay':bad['gateway']['requests'].append(copy.deepcopy(bad['gateway']['requests'][0]))
            elif injury=='missing-verifier':bad['gateway']['verifier_saw_original_finding']=False
            elif injury=='worker-replacement':bad['workers_after'][0]['id']='replacement'
            elif injury=='session-replacement':bad['workers_after'][0]['session_id']='replacement'
            elif injury=='replenished-budget':bad['workers_after'][0]['remaining_turns']=7
            elif injury=='child':bad['workers_after'][0]['skill_child_permits']=[{'unexpected':True}]
            elif injury=='selected-skill':bad['workers_after'][0]['skill']={'unexpected':True}
            elif injury=='message-owner':bad['all_native_messages']['high'][0]['worker_id']='replacement'
            elif injury=='message-generation':bad['all_native_messages']['high'][0]['execution_generation']=2
            elif injury=='message-attempt':bad['all_native_messages']['high'][0]['task_attempt_id']=''
            elif injury=='durable-effort':bad['workers_after'][1]['agent_definition']['model_reasoning_effort']='high'
            elif injury=='message-task':bad['all_native_messages']['low'][0]['input']['task']={'id':'foreign'}
            elif injury=='capture':bad['recovery']['capture_identity_after']='replacement'
            elif injury=='engine':bad['engine']['commit']='replacement'
            elif injury=='fresh-message':bad['recovery']['fresh_message_id']='replacement'
            elif injury=='retained-bytes':bad['recovery']['removed_mutable_sources']=False
            elif injury=='fresh-store':bad['recovery']['fresh_store_verified']=False
            elif injury=='held':bad['recovery']['held_slots_after']=1
            elif injury=='usage':bad['usage']['summary']['complete']=False
            else:bad['asset_manifest_sha256']='replacement'
            with self.subTest(injury=injury),self.assertRaises(ValueError):self.check_runtime(bad)


class ClaimReached(BaseException):
    pass


class HoldRules(RuleCase):
    def test_public_preclaim_hold_is_preserved(self):
        task = {'id': 'literal', 'kind': 'review', 'skill': 'review', 'writes': False,
                'definition': 'reviewer', 'assignment': 'Inspect.'}
        plan = {'tasks': [task]}
        with patch.object(CONTROLS, 'inspection_only', return_value=True), \
                self.assertRaisesRegex(ValueError, 'controlled execution remains HOLD'):
            APP.prepare_claim(Path('/literal/root'), object(), object(), plan, {'task': task['id']})
        selected = self.packet['calls']['low']['task']
        with patch.object(CONTROLS, 'inspection_only', return_value=True), \
                patch.object(CONTROLS, 'validate_task', side_effect=lambda task: CONTROLS._validate_task_manifest(task, self.manifest)), \
                self.assertRaisesRegex(ValueError, 'controlled execution remains HOLD'):
            APP.prepare_claim(Path('/literal/root'), object(), object(), self.packet['plan'], {'task': selected['id']})
        with patch.object(CONTROLS, 'inspection_only', return_value=False), \
                patch.object(APP, '_snapshot', side_effect=ClaimReached), self.assertRaises(ClaimReached):
            APP.prepare_claim(Path('/literal/root'), object(), object(), plan, {'task': task['id']})


class FrozenPacketRules(RuleCase):
    def read(self, raw, commit=None, *, sha=None):
        path = MemoryPacketPath(raw)
        with patch.object(component, 'Path', return_value=path):
            return component.read_frozen_packet({'path': '/literal/frozen.json',
                'sha256': hashlib.sha256(raw).hexdigest() if sha is None else sha},
                self.packet['cf_source_commit'] if commit is None else commit)

    def test_frozen_packet_hash_commit_dirty_kind_and_strict_json_refuse_before_dispatch(self):
        raw = admission.canonical(self.packet)
        self.assertEqual(self.read(raw), (raw, self.packet))
        for injury in ('sha', 'commit', 'dirty', 'kind', 'duplicate', 'nonfinite', 'overflow'):
            value = copy.deepcopy(self.packet)
            if injury == 'dirty': value['cf_source_dirty'] = True
            elif injury == 'kind': value['kind'] = 'cf-selected-stock-native-packet-v1'
            changed = admission.canonical(value)
            if injury == 'duplicate': changed = raw.replace(b'"kind":', b'"kind":"foreign","kind":', 1)
            elif injury == 'nonfinite': changed = raw.replace(b'"claims":0', b'"claims":NaN', 1)
            elif injury == 'overflow': changed = raw.replace(b'"claims":0', b'"claims":1e999', 1)
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                self.read(changed, commit='foreign' if injury == 'commit' else None,
                          sha='0' * 64 if injury == 'sha' else None)
