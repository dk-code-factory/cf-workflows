"""Original source/call contracts only; no engine/native/runtime credit."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from cf_workflows import admission, ordinary_effort_component as component
from scripts.build_ordinary_effort_packet import build


class OrdinaryEffortSource(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='ordinary-effort-source-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.output = Path(cls.temporary.name) / 'packet'
        cls.result = build(cls.output)
        cls.packet = json.loads((cls.output / 'packet.json').read_bytes())

    def test_original_high_low_and_model_control_have_distinct_source_bound_occurrences(self):
        packet = self.packet
        value = component.validate_packet(packet)
        self.assertEqual(value['execution_authority'], 'none')
        self.assertEqual(value['expected_controls'], component.EXPECTED)
        self.assertEqual(self.result['packet_sha256'], admission.digest(packet))
        high, low, sibling = (packet['calls'][label] for label in ('high', 'low', 'sibling'))
        self.assertEqual(len({row['task']['id'] for row in (high, low, sibling)}), 3)
        self.assertEqual(high['delivery_call']['definition'], 'reviewer')
        self.assertNotEqual(low['delivery_call']['definition'], 'reviewer')
        self.assertEqual(sibling['delivery_call'], sibling['call'])
        self.assertEqual(packet['claims'], 0)
        self.assertEqual(packet['accepted_reports'], 0)

    def test_rehashed_call_and_original_plan_injuries_cannot_borrow_source_controls(self):
        for injury in ('low-prompt', 'low-effort', 'low-model', 'sibling-control', 'verifier-control',
                       'foreign-assignment', 'wrong-coordinate', 'duplicate-occurrence', 'allowance',
                       'claim', 'source-body', 'extra-source', 'selected-skill', 'kind'):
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
            elif injury == 'source-body':
                row = next(r for r in bad['request']['sources'] if r['input']['Path'] == 'workflows/agents/reviewer.yaml')
                row['input']['Data'] += 'Zg=='
            elif injury == 'extra-source': bad['request']['sources'].append(copy.deepcopy(bad['request']['sources'][0]))
            elif injury == 'selected-skill': bad['request']['skills'] = []
            else: bad['kind'] = 'cf-selected-stock-native-packet-v1'
            with self.subTest(injury=injury), self.assertRaises(ValueError):
                component.validate_packet(bad)

    def test_public_preclaim_hold_is_preserved(self):
        controls, _, _ = component._helpers()
        app = __import__(controls.__package__ + '.app', fromlist=['app'])
        task = self.packet['calls']['low']['task']
        # Stop at the original held path; no external snapshot/claim is allowed.
        from unittest.mock import patch
        with patch.object(controls, 'inspection_only', return_value=True), \
                patch.object(controls, 'validate_task'), \
                self.assertRaisesRegex(ValueError, 'controlled execution remains HOLD'):
            app.prepare_claim(self.output, object(), object(), self.packet['plan'], {'task': task['id']})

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

    def check_runtime(self, report):
        return component.validate_runtime(self.packet, report, engine_commit='fixture-engine',
            engine_fingerprint='fixture-fingerprint', asset_sha256='fixture-assets')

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

    def test_frozen_component_packet_identity_is_checked_before_dispatch(self):
        raw = admission.canonical({**self.packet, 'cf_source_dirty':False})
        path = Path(self.temporary.name) / 'frozen.json'
        path.write_bytes(raw)
        import hashlib
        reference = {'path':str(path), 'sha256':hashlib.sha256(raw).hexdigest()}
        actual, packet = component.read_frozen_packet(reference, self.packet['cf_source_commit'])
        self.assertEqual(actual, raw)
        self.assertEqual(packet['calls'], self.packet['calls'])
        for injury in ('sha', 'commit', 'dirty', 'kind'):
            value = {**self.packet, 'cf_source_dirty':False}
            commit = self.packet['cf_source_commit']
            if injury == 'commit': commit = 'foreign'
            elif injury == 'dirty': value['cf_source_dirty'] = True
            elif injury == 'kind': value['kind'] = 'cf-selected-stock-native-packet-v1'
            changed = admission.canonical(value); path.write_bytes(changed)
            current = {'path':str(path), 'sha256':hashlib.sha256(changed).hexdigest()}
            if injury == 'sha':current['sha256'] = '0'*64
            with self.subTest(injury=injury),self.assertRaises(ValueError):
                component.read_frozen_packet(current,commit)

        for injury in ('duplicate','nonfinite','overflow'):
            if injury == 'duplicate': changed = raw.replace(b'"kind":',b'"kind":"foreign","kind":',1)
            elif injury == 'nonfinite': changed = raw.replace(b'"claims":0',b'"claims":NaN',1)
            else: changed = raw.replace(b'"claims":0',b'"claims":1e999',1)
            path.write_bytes(changed)
            current = {'path':str(path), 'sha256':hashlib.sha256(changed).hexdigest()}
            with self.subTest(injury=injury),self.assertRaises(ValueError):
                component.read_frozen_packet(current,self.packet['cf_source_commit'])
