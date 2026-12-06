"""Finite original iter identity capture; no host, engine or live GitHub effects."""
from collections import Counter
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import dk_pr_fix  # noqa: F401 (loads the installed helper modules)
import git_fixture
from prfix import capture, core, runtime_controls
from prfix.iteration import capture_identity
from test_routing import GitHub, PR
from cf_workflows import dk_pr_fix as installed


class IterIdentity(unittest.TestCase):
    def setUp(self):
        git_fixture.isolate(self)
        temporary = tempfile.TemporaryDirectory(prefix='iter-identity-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.request = {'pr': PR.lower(), 'instructions': 'Keep the exact original instruction.'}
        self.path = git_fixture.stage_request(self, self.request)
        self.provider = GitHub({'id': 7, 'login': 'OriginalAuthor'}, {'id': 9, 'login': 'OriginalActor'})
        self.end = time.monotonic_ns() + 3_000_000_000

    def envelope(self, phase='execute'):
        context = {'run_id': 'a' * 32, 'job_id': 'capture', 'step_id': 'identity', 'iteration': 1,
            'attempt_id': 'original-attempt', 'attempt': 1, 'generation': 1, 'operation_key': 'original-identity',
            'execution_fingerprint': 'b' * 64, 'credential_refs': 'private-reference'}
        owner = {'run_id': 'c' * 32, 'generation': 1}
        return {'protocol': 'action-v1', 'phase': phase, 'context': context, 'runtime_owner': owner,
            'caller_deadline': {'version': 1, 'clock': 'linux-clock-monotonic-v1', 'end_ns': self.end,
                'scope': {'phase': phase, 'context': {key: value for key, value in context.items()
                    if key not in ('execution_fingerprint', 'credential_refs')}, 'runtime_owner': owner}},
            'input': {'request': self.path}}

    def handle(self, phase='execute', *, checkpoint=None, envelope=None):
        import action
        value = self.envelope(phase) if envelope is None else envelope
        if checkpoint is not None:
            value['checkpoint'] = {'result': checkpoint}
        return action.handle('iter_identity', value, self.root, self.provider)

    def test_two_original_reads_capture_only_positive_immutable_ids_without_authority(self):
        bindings = self.handle('bindings')
        self.assertEqual(self.provider.calls, Counter())
        self.assertEqual(bindings['read_only_phases'], ['bindings', 'validate_checkpoint', 'reconcile'])
        result = self.handle()['result']
        self.assertEqual(self.provider.calls, Counter(pull_request=1, viewer=1))
        self.assertEqual(result['output'], {'version': 1, 'pr': PR.lower(), 'number': 7,
            'author': {'id': 7, 'login': 'OriginalAuthor'}, 'actor': {'id': 9, 'login': 'OriginalActor'},
            'authority': 'none', 'reads': ['pull_request', 'viewer']})
        self.assertNotIn('private-reference', json.dumps(result))
        self.assertNotIn('caller_deadline', json.dumps(result))

    def test_lost_response_restart_and_current_source_loss_keep_original_receipt(self):
        result = self.handle()['result']
        self.provider.pull = AssertionError('fresh PR read forbidden')
        self.provider.user = AssertionError('fresh actor read forbidden')
        (Path(self.state_dir) / self.path).unlink()
        self.assertEqual(self.handle('reconcile')['result'], result)
        self.assertEqual(self.handle()['result'], result)
        self.assertTrue(self.handle('validate_checkpoint', checkpoint=result)['valid'])
        self.assertEqual(self.provider.calls, Counter(pull_request=1, viewer=1))
        changed = self.envelope()
        changed['input']['request'] = 'requests/' + 'd' * 64 + '.json'
        with self.assertRaisesRegex(ValueError, 'identity conflict'):
            self.handle(envelope=changed)

    def test_no_missing_or_foreign_deadline_scope_and_no_payload_identity_inference(self):
        for mutation in ('missing', 'expired', 'owner', 'action', 'payload'):
            value = self.envelope()
            if mutation == 'missing':
                value.pop('caller_deadline')
            elif mutation == 'expired':
                value['caller_deadline']['end_ns'] = time.monotonic_ns() - 1
            elif mutation == 'owner':
                value['runtime_owner'] = {**value['runtime_owner'], 'generation': 2}
            elif mutation == 'action':
                value['context']['operation_key'] = 'foreign'
            else:
                value['input']['identity'] = {'author': 7, 'actor': 9}
            with self.subTest(mutation=mutation), self.assertRaises((ValueError, runtime_controls.RuntimeUnavailable)):
                self.handle(envelope=value)
        self.assertEqual(self.provider.calls, Counter())

    def test_foreign_pr_or_invalid_account_never_becomes_identity(self):
        original = copy.deepcopy(self.provider.pull)
        for mutation in ('foreign', 'number', 'missing', 'zero', 'boolean', 'login'):
            self.provider.pull = copy.deepcopy(original)
            if mutation == 'foreign':
                self.provider.pull['html_url'] = 'https://github.com/foreign/repo/pull/7'
            elif mutation == 'number':
                self.provider.pull['number'] = 8
            elif mutation == 'missing':
                self.provider.pull['user'].pop('id')
            elif mutation == 'zero':
                self.provider.pull['user']['id'] = 0
            elif mutation == 'boolean':
                self.provider.pull['user']['id'] = True
            else:
                self.provider.pull['user']['login'] = ''
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                capture_identity(self.root, self.provider, self.request, self.envelope())

    def test_default_transport_reads_only_exact_pr_and_viewer_with_original_command_end(self):
        end = self.end
        records = []
        def run(root, args, data, **controls):
            records.append((root, args, data, controls))
            self.assertLessEqual(controls['original_end'], end / 1e9)
            self.assertTrue(controls['export_deadline'])
            if args[-1] == 'repos/owner/repo/pulls/7':
                return json.dumps(self.provider.pull).encode()
            self.assertEqual(args[-1], 'user')
            return json.dumps(self.provider.user).encode()
        with patch.object(capture, 'run', side_effect=run):
            result = capture_identity(self.root, None, self.request, self.envelope())
        self.assertEqual(result['actor']['id'], 9)
        self.assertEqual(len(records), 2)
        for root, args, data, controls in records:
            self.assertEqual(root, self.root)
            self.assertEqual(args[:6], ['gh', 'api', '--hostname', 'github.com', '--method', 'GET'])
            self.assertIsNone(data)

    def test_authored_target_has_only_one_read_only_capture_and_original_caller_optin(self):
        import yaml
        workflow = yaml.safe_load((installed.INSTALL / 'workflows/iter-identity.yml').read_text())
        self.assertEqual(set(workflow['on']['workflow_call']['inputs']), {'request'})
        self.assertEqual(set(workflow['jobs']), {'capture'})
        [step] = workflow['jobs']['capture']['steps']
        self.assertEqual(step['argv'], ['python3', '-B', '/actions/helpers/action.py', 'iter_identity'])
        self.assertEqual(step['caller-deadline'], 'original-context-v1')
        self.assertNotIn('agent', step)
        self.assertEqual(set(step['input']), {'request'})
        # completeAction exposes ActionValue.Output directly as step outputs.
        self.assertEqual(workflow['jobs']['capture']['outputs'],
                         {'identity': '${{ steps.identity.outputs }}'})
        self.assertEqual(workflow['on']['workflow_call']['outputs'],
                         {'identity': {'value': '${{ jobs.capture.outputs.identity }}'}})

    def test_git_hub_descendants_terminate_with_original_end_instead_of_fresh_sixty_seconds(self):
        pids = self.root / 'descendants'
        script = ('import os,time\nchild=os.fork()\n'
                  'open(' + repr(str(pids)) + ',"a").write(str(os.getpid())+"\\n")\n'
                  'time.sleep(30)\n')
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            capture.run(self.root, [sys.executable, '-c', script], timeout=60,
                        original_end=started + .25)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(len(pids.read_text().splitlines()), 2)
        for pid in pids.read_text().splitlines():
            # SIGKILL delivery need not be visible as a kernel exit immediately.
            # Join the same real Z/absent observation within the existing two
            # seconds; this observer sends no signal or new command allowance.
            status = Path('/proc') / pid / 'stat'
            while True:
                self.assertLess(time.monotonic() - started, 2,
                                'descendant stayed live past the original observation ceiling')
                try:
                    state = status.read_text().rsplit(')', 1)[1].split()[0]
                except FileNotFoundError:
                    break
                if state == 'Z':
                    break
                time.sleep(min(.005, max(0, started + 2 - time.monotonic())))
        self.assertLess(time.monotonic() - started, 2)
        with patch.object(capture.subprocess, 'Popen', side_effect=AssertionError('expired child spawn')):
            with self.assertRaises(TimeoutError):
                capture.run(self.root, [sys.executable, '-c', 'pass'], original_end=started)
