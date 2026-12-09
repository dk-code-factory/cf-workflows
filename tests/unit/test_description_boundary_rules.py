"""Direct original description observation and carrier rules with literal values."""
import copy
import runpy
import unittest
from tests import test_installed_description_engine_runtime as original

completed_observation_end = original.completed_observation_end
check_scope = runpy.run_path(str(original.DESCRIPTION_FIXTURES / 'helper.py'))['check_scope']


class DescriptionBoundaryRules(unittest.TestCase):
    def test_completed_observation_is_new_bounded_action_without_incomplete_resume(self):
        original = {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': 100, 'boot_id': 'original-boot'}
        snapshot = {'caller_deadline': original}
        end = completed_observation_end({'status': 'succeeded'}, snapshot, original, 1000)
        self.assertGreater(end, 1e-6)
        self.assertLessEqual(int(end * 1e9), 30_000_001_000)
        self.assertEqual(snapshot['caller_deadline'], original)
        for status in ('running', 'needs_attention', 'queued', 'failed', 'canceled'):
            with self.subTest(status=status), self.assertRaises(AssertionError):
                completed_observation_end({'status': status}, snapshot, original, 1000)
        with self.assertRaises(AssertionError):
            completed_observation_end({'status': 'succeeded'}, {'caller_deadline': {
                **original, 'end_ns': 101}}, original, 1000)

    def test_carrier_scope_joins_only_original_action_identity_and_owner(self):
        check = check_scope
        context = {'run_id': 'a' * 32, 'job_id': 'action', 'step_id': 'action',
            'iteration': 1, 'attempt_id': 'attempt', 'attempt': 1, 'generation': 1,
            'operation_key': 'original', 'execution_fingerprint': 'b' * 64, 'credential_refs': 'private'}
        owner = {'run_id': 'c' * 32, 'generation': 1}
        request = {'phase': 'bindings', 'context': context, 'runtime_owner': owner,
            'caller_deadline': {'scope': {'phase': 'bindings', 'context': {
                key: value for key, value in context.items()
                if key not in ('execution_fingerprint', 'credential_refs')}, 'runtime_owner': owner}}}
        check(request)
        for mutation in ('credential', 'action', 'phase', 'owner'):
            injured = copy.deepcopy(request)
            scope = injured['caller_deadline']['scope']
            if mutation == 'credential':
                scope['context']['credential_refs'] = context['credential_refs']
            elif mutation == 'action':
                scope['context']['operation_key'] = 'foreign'
            elif mutation == 'phase':
                scope['phase'] = 'execute'
            else:
                scope['runtime_owner'] = {**owner, 'generation': 2}
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                check(injured)

