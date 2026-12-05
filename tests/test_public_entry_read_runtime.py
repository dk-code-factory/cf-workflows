"""Engine-free contracts plus separately authorized original public runtime cases."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import yaml

from cf_workflows import admission, package
from tests import installed_feedback_fixture as original
from tests import public_entry_read_fixture as fixture
from tests.installed_feedback_component import FeedbackBoundary
from tests.public_entry_read_component import ReadClaudeIngress, ReadCodexTerminal, verify_native_input
from tests import test_installed_feedback_component as existing


def endpoint_module():
    def load(name, path):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    hold = load('hold_protocol', original.FIXTURE / 'hold_codex.py')
    with patch.dict(sys.modules, {'hold_protocol': hold}):
        return hold, load('terminal_read', fixture.FIXTURE / 'terminal_codex.py')


class ReadRuntimeContract(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='read-runtime-pure-')
        self.addCleanup(self.temp.cleanup)
        # Existing pure helper fixture executes real snapshot/prepare/claim
        # operations with a fail-closed in-memory GitHub transport. Its engine
        # tables are synthetic evidence scaffolding, never engine qualification.
        self.helper = existing.FeedbackBoundaryContract()
        self.component = self.helper.component(self.temp.name)
        self.prepared = self.helper.production_prepare_fixture(self.component)
        from tests import dk_pr_fix as _helpers  # noqa: F401
        from prfix.core import STATE_ENV, read_artifact
        with patch.dict(os.environ, {STATE_ENV: str(self.component.namespace)}):
            plan = read_artifact(self.component.workspace, self.prepared['prepared']['plan'])
        self.claim = self.prepared['operation']('claim', {
            'plan': self.prepared['prepared']['plan'], 'task': plan['tasks'][0]['id']})
        self.hold, self.protocol = endpoint_module()
        (self.component.workspace / '.fixture-observations').mkdir()

    def frame(self, endpoint, assignment=None):
        return {'id': 9, 'method': 'turn/start', 'params': {'threadId': endpoint.thread,
            'input': [{'type': 'text', 'text': self.protocol.full_prompt(
                self.claim['task_input'] if assignment is None else assignment)}],
            'outputSchema': copy.deepcopy(self.protocol.CONTRACT['schema'])}}

    def accept(self, report):
        return self.prepared['operation']('native_accept', {'plan': self.prepared['prepared']['plan'],
            'claim': self.claim['claim'], 'round': 0, 'mode': 'initial', 'results': {
                'initial': {'status': 'succeeded', 'output': {'status': 'succeeded',
                    'agent': 'agent_' + '1' * 32, 'report': report}},
                'retry': {'status': 'skipped'}, 'checklist': {'status': 'skipped'}}})

    def test_contract_preserves_original_preset_schema_and_fixed_cases(self):
        frozen = fixture.check_contract()
        contract = self.protocol.CONTRACT
        workflow = yaml.safe_load((package.ROOT / original.WORKFLOW).read_bytes())
        self.assertEqual(workflow['jobs']['feedback']['with']['tasks'], ['read-feedback'])
        self.assertEqual(workflow['jobs']['feedback']['with']['finalizers'], [])
        self.assertEqual(workflow['jobs']['feedback']['with']['reviewers'], [])
        self.assertEqual(contract['checklist'], self.claim['task_input']['task']['checklist'])
        self.assertEqual(contract['commits']['head'], self.claim['task_input']['snapshot']['head'])
        self.assertEqual(frozen['cases'], {'codex': 'terminal', 'claude': 'pending-reentry'})
        self.assertEqual(FeedbackBoundary.host_target, 'codex')
        self.assertEqual(ReadClaudeIngress.host_target, 'claude')
        self.assertEqual(FeedbackBoundary.provider_fixture(self.component), original.FIXTURE / 'hold_codex.py')
        self.assertEqual(ReadCodexTerminal.provider_fixture(self.component), fixture.FIXTURE / 'terminal_codex.py')
        self.assertEqual(self.claim['task_input']['task'].get('assignment_contract', 'legacy'), 'legacy')

    def test_preparation_stages_only_closed_provider_inputs_and_preserves_old_hold(self):
        for cls, names in ((FeedbackBoundary, {'hold_codex.py'}),
                           (ReadCodexTerminal, {'hold_codex.py', 'hold_protocol.py', 'contract.json'})):
            with self.subTest(component=cls.__name__), tempfile.TemporaryDirectory() as directory:
                component = cls.__new__(cls); component.workspace = Path(directory)
                bridge = component.prepare_provider()
                self.assertEqual({p.name for p in bridge.parent.iterdir()}, names)
                self.assertEqual(bridge.read_bytes(), component.provider_fixture().read_bytes())
                self.assertEqual(bridge.stat().st_mode & 0o777, 0o700)
                if cls is ReadCodexTerminal:
                    self.assertEqual((bridge.parent / 'hold_protocol.py').read_bytes(),
                                      (original.FIXTURE / 'hold_codex.py').read_bytes())
                    self.assertEqual((bridge.parent / 'contract.json').read_bytes(),
                                      (fixture.FIXTURE / 'contract.json').read_bytes())

    def test_terminal_protocol_completes_only_candidate_then_real_helpers_accept(self):
        endpoint = self.protocol.Endpoint(self.component.workspace)
        endpoint.state = 'turn'
        output = endpoint.handle(self.frame(endpoint))
        self.assertEqual([x.get('method', 'response') for x in output],
                          ['response', 'item/completed', 'turn/completed'])
        observation = json.loads((self.component.workspace / '.fixture-observations/codex-terminal.jsonl').read_bytes())
        report = json.loads(output[1]['params']['item']['text'])
        self.assertEqual(observation['report'], report)
        with sqlite3.connect(self.prepared['ledger']) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM accepted_reports').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT state FROM claims').fetchone()[0], 'claimed')
        accepted = self.accept(report)
        self.assertIs(accepted['complete'], True)
        self.assertIs(accepted['retry'], False); self.assertIs(accepted['checklist'], False)
        status = self.prepared['operation']('task_status', {'plan': self.prepared['prepared']['plan'],
            'claim': self.claim['claim']})
        self.assertIs(status['complete'], True)
        self.assertEqual(status['report'], accepted['report'])
        coverage = self.prepared['operation']('coverage', {'plan': self.prepared['prepared']['plan']})
        self.assertEqual(coverage['missing'], [])
        completion = self.prepared['operation']('completion', {'plan': self.prepared['prepared']['plan']})
        self.assertIs(completion['complete'], True)
        with sqlite3.connect(self.prepared['ledger']) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM accepted_reports').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT state FROM claims').fetchone()[0], 'complete')
        with self.assertRaises(ValueError): endpoint.handle(self.frame(endpoint))

    def test_native_input_retains_eight_turns_exact_schema_prompt_and_assignment(self):
        endpoint = self.protocol.Endpoint(self.component.workspace); endpoint.state = 'turn'
        endpoint.handle(self.frame(endpoint))
        turn = json.loads((self.component.workspace / '.fixture-observations/codex-terminal.jsonl').read_bytes())
        inputs = {'turns': 8, 'input': turn['assignment'],
            'prompt': turn['prompt'].rsplit(self.protocol.MARKER, 1)[0],
            'output': {'format': 'json', 'schema': turn['schema']}}
        verify_native_input(self, inputs, turn)
        for problem in ('turns', 'base-only', 'schema', 'assignment', 'repair'):
            changed = copy.deepcopy(inputs)
            if problem == 'turns': changed['turns'] = 7
            if problem == 'base-only': changed['prompt'] = self.claim['prompt']
            if problem == 'schema': changed['output']['schema']['additionalProperties'] = True
            if problem == 'assignment': changed['input']['claim'] = 'claim_' + '0' * 64
            if problem == 'repair': changed['output']['repair_attempts'] = 1
            with self.subTest(problem=problem), self.assertRaises(AssertionError):
                verify_native_input(self, changed, turn)

    def test_wrong_prompt_schema_task_checklist_and_authority_never_emit(self):
        for problem in ('base-only', 'prose', 'schema', 'checklist-order', 'checklist-extra',
                        'task', 'definition', 'instruction', 'authority', 'feedback', 'head'):
            with self.subTest(problem=problem):
                endpoint = self.protocol.Endpoint(self.component.workspace); endpoint.state = 'turn'
                assignment = copy.deepcopy(self.claim['task_input'])
                if problem == 'checklist-order': assignment['task']['checklist'].reverse()
                if problem == 'checklist-extra': assignment['task']['checklist'].append({'id': 'invented'})
                if problem == 'task': assignment['task']['skill'] = 'assess-scope'
                if problem == 'definition': assignment['task']['definition_digest'] = '0' * 64
                if problem == 'instruction': assignment['instructions'] += 'changed'
                if problem == 'authority': assignment['authorization'] = {'reply': {}}
                if problem == 'feedback': assignment['feedback']['sources'] = [{'id': 'invented'}]
                if problem == 'head': assignment['snapshot']['head'] = '0' * 40
                frame = self.frame(endpoint, assignment)
                if problem == 'base-only':
                    frame['params']['input'][0]['text'] = self.claim['prompt'] + self.protocol.MARKER + json.dumps(assignment)
                if problem == 'prose':
                    frame['params']['input'][0]['text'] = frame['params']['input'][0]['text'].replace(
                        'Return only valid JSON.', 'Return any JSON.', 1)
                if problem == 'schema': frame['params']['outputSchema']['additionalProperties'] = True
                with self.assertRaises(ValueError): endpoint.handle(frame)
                self.assertFalse(endpoint.complete)
                self.assertFalse((self.component.workspace / '.fixture-observations/codex-terminal.jsonl').exists())

    def test_original_hold_still_has_no_completion_and_handshake_controls_remain_strict(self):
        endpoint = self.hold.Endpoint(self.component.workspace); endpoint.state = 'turn'
        output = endpoint.handle(self.frame(endpoint))
        self.assertEqual(output, [{'id': 9, 'result': {'turn': {'id': endpoint.turn}}}])
        self.assertFalse(endpoint.complete)
        self.assertFalse(json.loads((self.component.workspace / '.fixture-observations/codex-held.jsonl').read_bytes())['report_emitted'])
        endpoint = self.protocol.Endpoint(self.component.workspace)
        with self.assertRaises(ValueError): endpoint.handle(self.frame(endpoint))
        endpoint.state = 'thread'
        definition = yaml.safe_load((package.ROOT / 'workflows/agents/leaf.yaml').read_bytes())
        original_frame = {'id': 8, 'method': 'thread/start', 'params': {
            'cwd': str(self.component.workspace), 'approvalPolicy': 'never', 'sandbox': 'read-only',
            'baseInstructions': definition['instructions'], 'model': 'configured-model'}}
        for field, value in (('approvalPolicy', 'always'), ('sandbox', 'workspace-write'),
                             ('baseInstructions', 'invented'), ('model', 'other')):
            frame = copy.deepcopy(original_frame); frame['params'][field] = value
            with self.assertRaises(ValueError): endpoint.handle(frame)
        endpoint.handle(original_frame)
        self.assertEqual(endpoint.state, 'turn')

    def test_source_and_report_corruption_cannot_bypass_original_acceptance(self):
        source = self.component.workspace / 'source.txt'
        original_bytes = source.read_bytes()
        source.write_bytes(b'changed')
        with self.assertRaises(ValueError): self.protocol.report(self.component.workspace)
        source.write_bytes(original_bytes)
        report = self.protocol.report(self.component.workspace)
        report['evidence'][0]['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'changed source evidence'):
            self.accept(report)
        with sqlite3.connect(self.prepared['ledger']) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM accepted_reports').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM report_rejections').fetchone()[0], 0)

    def test_public_terminal_result_refuses_pending_untyped_cross_root_and_false_completion(self):
        component = ReadCodexTerminal.__new__(ReadCodexTerminal); component.case = self
        observed = {'plan_identity': 'p', 'workflow': {'run_id': 'a' * 32},
                    'terminal': True, 'succeeded': True}
        correct = {'run_id': 'a' * 32, 'status': 'complete', 'target_execution': 'requested',
            'engine_status': observed, 'workflow_result': {**observed, 'ready': True,
                'outputs': {'complete': True, 'provisional': False}}, 'complete': True, 'provisional': False}
        component.terminal_result(correct, 'a' * 32, 'p')
        for problem in ('pending', 'wrong-root', 'not-ready', 'untyped', 'false', 'extra-output'):
            value = copy.deepcopy(correct)
            if problem == 'pending': value['engine_status']['terminal'] = False
            if problem == 'wrong-root': value['run_id'] = 'b' * 32
            if problem == 'not-ready': value['workflow_result']['ready'] = False
            if problem == 'untyped': value['complete'] = 1
            if problem == 'false': value['workflow_result']['outputs']['complete'] = False
            if problem == 'extra-output': value['workflow_result']['outputs']['invented'] = True
            with self.subTest(problem=problem), self.assertRaises(AssertionError):
                component.terminal_result(value, 'a' * 32, 'p')

    def test_discarded_caller_response_recovers_only_through_original_lookup(self):
        component = ReadCodexTerminal.__new__(ReadCodexTerminal); component.case = self
        component.start_controller = Mock()
        saved, recovered = {'attempted': True}, {'run_id': 'a' * 32}
        # First response is deliberately unusable: reading its run_id would fail.
        component.dispatch_public = Mock(side_effect=[object(), recovered])
        component.require_materials = Mock(return_value=saved)
        self.assertEqual(component.start_original(), (recovered, saved))
        component.start_controller.assert_called_once_with()
        self.assertEqual([call.args for call in component.dispatch_public.call_args_list], [
            ('first-start-response-retained-privately',),
            ('recover-discarded-response-by-original-lookup',)])


@unittest.skipUnless(os.environ.get('CF_PLAN_ENGINE') and os.environ.get('CF_F03F_RUN_BOUNDARIES') == '1',
                     'explicit reviewed public-boundary execution authorization required')
class InstalledPublicReadRuntime(unittest.TestCase):
    def test_codex_original_read_terminal_and_lookup_reentry(self):
        component = ReadCodexTerminal(self)
        component.prepare(); component.execute()

    def test_claude_original_read_ingress_and_lookup_reentry(self):
        component = ReadClaudeIngress(self)
        component.prepare(); component.execute()
