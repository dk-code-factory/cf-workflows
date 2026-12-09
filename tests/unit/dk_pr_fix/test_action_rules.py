"""Action routing, result and checkpoint decisions with literal read ports."""
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import tests.dk_pr_fix
import action
from prfix import app, publishing, native_controls
import prfix.prepare as prepare_module
from prfix.core import MAX_JSON, canonical, digest
from prfix.prepare import CHECKLIST
from .test_action import REVIEWER


def report_value(**values):
    value = dict(complete=True, checklist=[{'id': item['id'], 'status': 'completed', 'evidence': ['source']} for item in CHECKLIST],
        findings=[], evidence=[{'id': 'source', 'path': 'code.py', 'sha256': 'f' * 64}], blockers=[])
    value.update(values)
    return value


class NativeResultRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect', 'pathlib.Path.read_bytes', 'pathlib.Path.read_text'):
            guard = patch(target, side_effect=AssertionError('native result unit crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)

    def results(self, selected):
        return {name: {"status": "succeeded" if name == selected else "skipped",
                       "output": {"agent": REVIEWER, "report": {"complete": True},
                                  "status": "succeeded"} if name == selected else {}}
                for name in ("initial", "retry", "checklist")}

    def test_each_turn_mode_selects_one_original_result_and_acceptance_boundary(self):
        selections = [(mode, mode) for mode in ("initial", "retry", "checklist")]
        for mode, selected in selections:
            with self.subTest(mode=mode, selected=selected):
                results = self.results(selected)
                before = copy.deepcopy(results)
                result = action.native_result({"mode": mode, "definition": selected, "results": results})
                self.assertEqual(result, {**results[selected]["output"],
                    "accept_operation": "accept" if mode == "checklist" else "turn_result"})
                self.assertEqual(results, before)

    def test_ambiguous_missing_and_failed_branches_never_supply_an_accepted_result(self):
        valid = {"mode": "initial", "results": self.results("initial")}
        invalid = [{**valid, "mode": "unknown"}]
        for branch, status in (("initial", "skipped"), ("retry", "succeeded"),
                               ("initial", "failed"), ("initial", "needs_attention"),
                               ("initial", "canceled")):
            value = copy.deepcopy(valid)
            value["results"][branch]["status"] = status
            invalid.append(value)
        missing = copy.deepcopy(valid)
        del missing["results"]["checklist"]
        invalid.append(missing)
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                action.native_result(value)

    def test_retry_preserves_engine_failure_metadata_for_original_session_classification(self):
        results = self.results("retry")
        results["retry"]["output"] = {"agent": REVIEWER, "status": "failed",
            "failure_class": "provider_failure", "unsafe_failure_class": "permission_failure",
            "error": "Original engine diagnostic", "report": None}
        result = action.native_result({"mode": "retry", "results": results})
        self.assertEqual(result, {**results["retry"]["output"], "accept_operation": "turn_result"})

class ActionRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run', 'subprocess.Popen', 'sqlite3.connect',
                       'pathlib.Path.read_bytes', 'pathlib.Path.read_text', 'pathlib.Path.mkdir'):
            guard = patch(target, side_effect=AssertionError('action rule crossed I/O boundary: ' + target))
            guard.start(); self.addCleanup(guard.stop)
        self.root = Path('/unit/workspace')
        self.provider, self.ledger = object(), object()
        self.plan = dict(logical_run='fixture', fingerprint='plan-fingerprint', execution_fingerprint='execution',
                         helper_manifest={'prfix/core.py': 'a' * 64}, definitions={}, pr={'url': 'https://github.com/o/r/pull/7'})
        self.artifacts = {}
        def read(root, reference):
            self.assertEqual(root, self.root)
            return copy.deepcopy(self.artifacts[reference])
        guard = patch.object(action, 'read_artifact', side_effect=read)
        self.reader = guard.start(); self.addCleanup(guard.stop)

    def checkpoint(self, output):
        result = {'output': output, 'evidence': {'operation': 'operation', 'input': 'input-fingerprint'}}
        original = {'operation': 'operation', 'input': 'input-fingerprint', 'result': result}
        reference = 'artifacts/' + digest(original) + '.json'
        self.artifacts[reference] = copy.deepcopy(original)
        checkpoint = copy.deepcopy(result)
        checkpoint['evidence']['artifact'] = reference
        return checkpoint

    def validate(self, operation, inputs, checkpoint):
        return action._validate_checkpoint(operation, self.root, self.provider, self.ledger, self.plan,
            inputs, 'operation', 'input-fingerprint', checkpoint)

    def test_shared_helper_envelope_rejects_malformed_payload_and_operation_before_plan_read(self):
        request = dict(protocol='action-v1', phase='bindings', context={'operation_key': 'original', 'execution_fingerprint': 'execution'})
        with patch.object(Path, 'resolve', return_value=self.root), patch.object(app, 'load_plan') as plan_reader:
            for inputs in ({'operation': 'coverage', 'payload': []},
                           {'operation': 'coverage', 'payload': {}, 'plan': 'ambiguous'}):
                with self.subTest(inputs=inputs), self.assertRaisesRegex(ValueError, 'one object payload'):
                    action._handle('invoke', {**request, 'input': inputs}, self.root, self.provider)
            for operation in (None, True, 3, '', ' ', 'coverage\0other'):
                with self.subTest(operation=operation), self.assertRaisesRegex(ValueError, 'nonempty string without NUL'):
                    action._handle('invoke', {**request, 'input': {'operation': operation, 'payload': {}}}, self.root, self.provider)
            plan_reader.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'unknown portable application operation'):
            action.dispatch('unknown_operation', self.root, self.provider, self.ledger, self.plan, {})

    def test_valid_bindings_forward_exact_plan_and_compare_real_helper_manifest(self):
        reference = 'artifacts/' + 'a' * 64 + '.json'
        request = dict(protocol='action-v1', phase='bindings', input={'operation': 'coverage', 'payload': {'plan': reference}},
                       context={'operation_key': 'original', 'execution_fingerprint': 'execution'})
        provider = SimpleNamespace()
        def resolve(path, strict=False): return path
        with patch.object(Path, 'resolve', autospec=True, side_effect=resolve), \
             patch.object(app, 'load_plan', return_value=self.plan) as plan_reader, \
             patch.object(prepare_module, '_helper_manifest', return_value=self.plan['helper_manifest']) as manifest:
            result = action._handle('invoke', request, self.root, provider)
        self.assertEqual(result['bindings']['plan'], self.plan['fingerprint'])
        self.assertEqual(result['read_only_phases'], ['bindings', 'validate_checkpoint', 'reconcile'])
        self.assertTrue(provider.read_only)
        plan_reader.assert_called_once_with(self.root, reference)
        manifest.assert_called_once_with(Path(action.__file__).parent)

    def test_absent_original_operation_is_read_only_proof_of_no_effect(self):
        self.assertEqual(action._reconcile('coverage', self.root, self.provider, self.ledger, self.plan, {},
            'never-dispatched', 'fingerprint', None),
            {'outcome': 'no_effect', 'proof': {'absent_application_operation': 'never-dispatched'}})
        self.reader.assert_not_called()

    def test_selected_completion_is_distinct_from_merge_readiness(self):
        current = dict(complete=True, ready=False, head='a' * 40, target='b' * 40,
                       missing=[], unresolved=[], provisional={})
        with patch.object(publishing, 'readiness', return_value=current) as readiness:
            completed = action.dispatch('completion', self.root, self.provider, self.ledger, self.plan, {})
            self.assertTrue(completed['complete'])
            self.assertFalse(completed['ready'])
            checkpoint = self.checkpoint(completed)
            self.assertEqual(self.validate('completion', {}, checkpoint), {'valid': True})
            self.assertEqual(readiness.call_args_list, [unittest.mock.call(self.root, self.provider, self.ledger, self.plan, runtime_port=None)] * 2)

    def test_publication_record_checkpoint_invokes_service_receipt_validator(self):
        output = {'id': 'fixture-publication', 'receipt': {'id': 'fixture-publication'}}
        inputs = {'id': output['id'], 'receipt': output['receipt']}
        checkpoint = self.checkpoint(output)
        for valid in (False, True):
            with self.subTest(valid=valid), patch.object(publishing, 'validate_operation', return_value=valid) as validate:
                self.assertEqual(self.validate('publication_record', inputs, checkpoint), {'valid': valid})
                validate.assert_called_once_with(self.root, self.provider, self.ledger, self.plan, inputs, output)

    def test_invalid_encoded_fields_reject_and_correct_without_losing_findings(self):
        cases = [('deliverables', '[]'), ('deliverables', '{broken'), ('operations', ['null']), ('operations', ['{broken']),
                 ('deliverables', '{"same":1,"same":2}'), ('deliverables', '{"value":1e400}'),
                 ('operations', ['{"value":1e400}']), ('deliverables', json.dumps({'value': chr(0xD800)})),
                 ('operations', [json.dumps({'value': chr(0xD800)})]), ('deliverables', '[' * 1500 + ']' * 1500)]
        for field, value in cases:
            report = report_value(findings=[{'id': 'original', 'text': 'Keep the original finding', 'sources': ['source']}], **{field: value})
            original = copy.deepcopy(report)
            with self.subTest(field=field, value=str(value)[:50]), self.assertRaises(app.ReportContractError):
                app.decode_native_report(report)
            self.assertEqual(report, original)
            corrected = app.decode_native_report({**report, 'operations': [], 'deliverables': '{}'})
            self.assertEqual(corrected['deliverables'], {})
            self.assertEqual(corrected['findings'], original['findings'])

    def test_wire_error_does_not_hide_invalid_source_evidence(self):
        task = dict(id='review', kind='inspection', checklist=CHECKLIST)
        plan = {**self.plan, 'tasks': [task]}
        claim = dict(id='claim', task='review', state='claimed', agent=REVIEWER)
        assignment = {'task': task, 'snapshot': {}}
        report = report_value(deliverables='[]')
        report['evidence'][0]['sha256'] = '0' * 64
        with patch.object(app, '_claim', return_value=claim) as retained, \
             patch.object(app, '_assignment_contract', return_value=assignment) as assignment_reader, \
             patch.object(native_controls, 'inspection_only', return_value=False), \
             patch.object(app, 'source_file', return_value='f' * 64) as source:
            with self.assertRaisesRegex(ValueError, 'changed source evidence'):
                app.accept(self.root, self.provider, self.ledger, plan, {'claim': 'claim', 'agent': REVIEWER, 'report': report})
            retained.assert_called_once_with(self.ledger, 'claim')
            assignment_reader.assert_called_once_with(self.root, plan, task, claim)
            source.assert_called_once_with(self.root, 'code.py')

    def test_report_limit_counts_decoded_values_instead_of_wire_escaping(self):
        deliverables = {'quoted': '"' * (160 << 10)}
        report = report_value(deliverables=json.dumps(deliverables))
        self.assertGreater(len(canonical(report)), 512 << 10)
        self.assertLess(len(canonical({'report': report})), MAX_JSON)
        decoded = app.decode_native_report(report)
        with patch.object(app, 'source_file', return_value='f' * 64) as source:
            self.assertTrue(app.verify_report(self.root, {'checklist': CHECKLIST}, decoded))
            source.assert_called_once_with(self.root, 'code.py')
        self.assertEqual(decoded['deliverables'], deliverables)
