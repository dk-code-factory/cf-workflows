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
        bad = copy.deepcopy(self.packet)
        row = next(row for row in bad['request']['sources']
                   if row['input']['Path'] == 'workflows/agents/reviewer.yaml')
        row['input']['Data'] += 'Zg=='
        with self.assertRaises(ValueError):
            component.validate_packet(bad)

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


    def test_frozen_component_packet_identity_is_checked_before_dispatch(self):
        raw = admission.canonical({**self.packet, 'cf_source_dirty':False})
        path = Path(self.temporary.name) / 'frozen.json'
        path.write_bytes(raw)
        import hashlib
        reference = {'path':str(path), 'sha256':hashlib.sha256(raw).hexdigest()}
        actual, packet = component.read_frozen_packet(reference, self.packet['cf_source_commit'])
        self.assertEqual(actual, raw)
        self.assertEqual(packet['calls'], self.packet['calls'])
        linked = Path(self.temporary.name) / 'linked.json'
        linked.symlink_to(path)
        with self.assertRaises(ValueError):
            component.read_frozen_packet({**reference, 'path': str(linked)}, self.packet['cf_source_commit'])
